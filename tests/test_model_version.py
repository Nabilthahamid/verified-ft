"""The shared-model manifest and the LoRA merge (common/model_version.py), on a tiny model made here."""
import copy, json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import torch
from safetensors.torch import load_file, save_file
from common import model_store
from common import model_version as mv
from common.chainrecord import canonical

REPO, COMMIT = "Qwen/Qwen2.5-0.5B-Instruct", "7ae557604adf67be50417f59c2c2f167def9a775"


def tiny_model(folder, dtype=torch.float32):
    from transformers import LlamaConfig, LlamaForCausalLM
    torch.manual_seed(0)
    cfg = LlamaConfig(vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=4,
                      num_key_value_heads=4, max_position_embeddings=64)
    LlamaForCausalLM(cfg).to(dtype).save_pretrained(folder, safe_serialization=True)
    return folder


def lora(base_dir, out_dir, peft_format=False, seed=1, targets=("q_proj", "v_proj"), r=4, alpha=8):
    """A LoRA with nonzero B, saved as the template trainer saves it, or as peft saves it."""
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM
    torch.manual_seed(seed)
    m = get_peft_model(AutoModelForCausalLM.from_pretrained(base_dir, torch_dtype=torch.float32),
                       LoraConfig(r=r, lora_alpha=alpha, lora_dropout=0.0, target_modules=list(targets)))
    with torch.no_grad():
        for n, p in m.named_parameters():
            if "lora_B" in n:
                p.normal_(0, 0.05)
    if peft_format:
        m.save_pretrained(out_dir)
    else:
        os.makedirs(out_dir)
        save_file({n: p.detach().contiguous() for n, p in m.named_parameters() if p.requires_grad},
                  os.path.join(out_dir, "adapter.safetensors"))
        with open(os.path.join(out_dir, "adapter_config.json"), "w") as f:
            json.dump({"peft_type": "LORA", "r": r, "lora_alpha": alpha, "target_modules": list(targets)}, f)
    return m


class Merge(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.base = tiny_model(os.path.join(self.d, "base"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def p(self, *a):
        return os.path.join(self.d, *a)

    def weights(self, folder):
        return load_file(os.path.join(folder, "model.safetensors"))

    def test_matches_peft_and_is_exact_every_time(self):
        for fmt in (False, True):
            with self.subTest(peft_format=fmt):
                ad = self.p(f"ad{fmt}")
                m = lora(self.base, ad, peft_format=fmt)
                a, b = mv.merge(self.base, ad, self.p(f"m1{fmt}")), mv.merge(self.base, ad, self.p(f"m2{fmt}"))
                self.assertEqual(mv.file_table(a), mv.file_table(b))               # same bytes twice
                ref = {k.replace("base_model.model.", "").replace(".base_layer", ""): v
                       for k, v in m.merge_and_unload().state_dict().items()}
                got, old = self.weights(a), self.weights(self.base)
                for k, v in got.items():
                    self.assertTrue(torch.allclose(v, ref[k], atol=1e-6), k)
                changed = {k for k in got if not torch.equal(got[k], old[k])}
                self.assertEqual(changed, {f"model.layers.{i}.self_attn.{t}.weight" for i in (0, 1) for t in ("q_proj", "v_proj")})
                self.assertEqual(model_store.dir_hash(a), mv.table_hash(mv.file_table(a)))

    def test_keeps_the_number_type_and_copies_other_files(self):
        base16 = tiny_model(self.p("b16"), torch.bfloat16)
        lora(base16, self.p("ad"))
        out = mv.merge(base16, self.p("ad"), self.p("out"), notice="n\n", license_text="L\n")
        self.assertTrue(all(t.dtype == torch.bfloat16 for t in self.weights(out).values()))
        with open(os.path.join(base16, "config.json"), "rb") as f, open(os.path.join(out, "config.json"), "rb") as g:
            self.assertEqual(f.read(), g.read())
        for name, text in (("NOTICE.txt", "n\n"), ("LICENSE.txt", "L\n")):
            with open(os.path.join(out, name)) as fh:
                self.assertEqual(fh.read(), text)

    def test_refuses_what_is_not_plain_lora(self):
        lora(self.base, self.p("ok"))

        def variant(name, change):
            dst = self.p(name)
            shutil.copytree(self.p("ok"), dst)
            change(dst)
            return dst

        def cfg(extra):
            def f(d):
                path = os.path.join(d, "adapter_config.json")
                with open(path) as fh:
                    c = json.load(fh)
                c.update(extra)
                with open(path, "w") as fh:
                    json.dump(c, fh)
            return f

        def tensors(edit):
            def f(d):
                path = os.path.join(d, "adapter.safetensors")
                t = load_file(path); edit(t); save_file(t, path)
            return f

        cases = {
            "dora": cfg({"use_dora": True}),
            "bias": cfg({"bias": "all"}),
            "extra_full_weight": tensors(lambda t: t.__setitem__("model.embed_tokens.weight", torch.zeros(64, 32))),
            "missing_b": tensors(lambda t: [t.pop(k) for k in [k for k in t if "lora_B" in k][:1]]),
            "unknown_module": tensors(lambda t: t.update({"base_model.model.model.layers.0.mlp.nope.lora_A.weight": torch.zeros(4, 32),
                                                         "base_model.model.model.layers.0.mlp.nope.lora_B.weight": torch.zeros(32, 4)})),
            "wrong_shape": tensors(lambda t: t.update({k: torch.zeros(4, 16) for k in [k for k in t if "lora_A" in k][:1]})),
            "no_adapter": lambda d: os.remove(os.path.join(d, "adapter.safetensors")),
        }
        for name, change in cases.items():
            with self.subTest(name):
                with self.assertRaises((mv.VersionError, FileNotFoundError)):
                    mv.merge(self.base, variant(name, change), self.p("out_" + name))
                self.assertFalse(os.path.exists(self.p("out_" + name)))
                self.assertFalse(os.path.exists(self.p("out_" + name) + ".part"))

    def test_never_overwrites(self):
        lora(self.base, self.p("ad"))
        os.makedirs(self.p("out"))
        with self.assertRaises(mv.VersionError):
            mv.merge(self.base, self.p("ad"), self.p("out"))


class Manifests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.base = tiny_model(os.path.join(self.d, "base"))
        self.v1 = mv.first("vais-qwen", REPO, COMMIT, self.base)
        self.h1 = mv.manifest_hash(self.v1)
        ad = os.path.join(self.d, "ad")
        lora(self.base, ad)
        self.ad = {n: {"sha256": v["sha256"], "size": v["size"], "cid": "cid-" + n} for n, v in mv.file_table(ad).items()}
        out = mv.merge(self.base, ad, os.path.join(self.d, "v2"))
        self.v2 = mv.child(self.v1, self.h1, "run-1", self.ad, out)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_good_chain(self):
        mv.check_child(self.v1, self.h1, self.v2)
        self.assertEqual(self.v2["model"]["hf_repo"], "local/vais-qwen")
        self.assertEqual(self.v2["model"]["commit"], mv.child_commit(self.h1, mv.adapter_hash(self.ad)))
        self.assertEqual(mv.load(canonical(self.v2)), self.v2)
        with self.assertRaises(mv.VersionError):
            mv.load(json.dumps(self.v2).encode())                    # not canonical

    def test_tampering_is_refused(self):
        def bad(change):
            m = copy.deepcopy(self.v2); change(m)
            with self.assertRaises(mv.VersionError):
                mv.check_child(self.v1, self.h1, m)
        bad(lambda m: m["model"]["files"]["model.safetensors"].update(sha256="0" * 64))
        bad(lambda m: m["model"].update(commit="1" * 40))
        bad(lambda m: m["update"]["adapter_files"]["adapter.safetensors"].update(sha256="0" * 64))
        bad(lambda m: m["parent"].update(manifest_hash="2" * 64))
        bad(lambda m: m.update(version=3))
        bad(lambda m: m.update(name="other-line"))
        bad(lambda m: m["root"].update(commit="3" * 40))
        bad(lambda m: m.update(extra=1))
        bad(lambda m: m["model"]["files"].update({"../x": {"sha256": "0" * 64, "size": 1}}))
        bad(lambda m: m["update"]["adapter_files"]["adapter.safetensors"].pop("cid"))

    def test_version_one_is_the_root(self):
        m = copy.deepcopy(self.v1)
        m["model"]["commit"] = "4" * 40
        with self.assertRaises(mv.VersionError):
            mv.check(m)


if __name__ == "__main__":
    unittest.main()
