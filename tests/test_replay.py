"""Step 1 gate: the same inputs must give the same hashes. Uses a tiny random model so it runs on a laptop CPU.
Run:  python -m unittest tests.test_replay -v
"""
import json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
TRAIN = os.path.join(HERE, "..", "trainer", "train.py")


def make_tiny(root):
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers, decoders, trainers
    from transformers import LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast
    rows = [{"instruction": f"Add {i} and {i+1}.", "output": f"The answer is {2*i+1}."} for i in range(200)]
    data = os.path.join(root, "data.jsonl")
    with open(data, "w") as f:
        f.write("\n".join(json.dumps(r) for r in rows) + "\n")
    tk = Tokenizer(models.BPE(unk_token="<unk>"))
    tk.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False); tk.decoder = decoders.ByteLevel()
    tk.train_from_iterator([r["instruction"] + r["output"] for r in rows] + ["### Instruction:", "### Response:"],
        trainers.BpeTrainer(vocab_size=300, special_tokens=["<pad>", "<eos>", "<unk>"],
                            initial_alphabet=pre_tokenizers.ByteLevel.alphabet()))
    fast = PreTrainedTokenizerFast(tokenizer_object=tk, eos_token="<eos>", pad_token="<pad>", unk_token="<unk>")
    model_dir = os.path.join(root, "tiny_model")
    fast.save_pretrained(model_dir)
    torch.manual_seed(0)
    cfg = LlamaConfig(vocab_size=len(fast), hidden_size=32, intermediate_size=64, num_hidden_layers=2,
                      num_attention_heads=4, num_key_value_heads=4, max_position_embeddings=256)
    LlamaForCausalLM(cfg).save_pretrained(model_dir)
    return model_dir, data, len(rows)


def run(root, name, model_dir, data, rows, seed):
    rows_file = os.path.join(root, f"{name}_rows.txt")
    with open(rows_file, "w") as f:
        f.write("\n".join(map(str, rows)))
    out = os.path.join(root, name)
    subprocess.run([sys.executable, TRAIN, "--model-dir", model_dir, "--data", data, "--rows", rows_file,
                    "--seed", seed, "--out", out, "--ckpt-every", "10", "--device", "cpu"],
                   check=True, capture_output=True)
    with open(os.path.join(out, "manifest.json")) as f:
        return json.load(f)


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        cls.model, cls.data, cls.n = make_tiny(cls.root)
        cls.all = list(range(cls.n)); cls.seed = "ab" * 32

    def hashes(self, m): return [c["checkpoint"] for c in m["checkpoints"]]

    def test_same_inputs_same_hashes(self):
        a = run(self.root, "a", self.model, self.data, self.all, self.seed)
        b = run(self.root, "b", self.model, self.data, self.all, self.seed)
        self.assertEqual(self.hashes(a), self.hashes(b)); self.assertEqual(a["final_adapter_hash"], b["final_adapter_hash"])
        self.assertGreaterEqual(len(self.hashes(a)), 5)

    def test_other_seed_changes_hashes(self):
        a = run(self.root, "s1", self.model, self.data, self.all, self.seed)
        b = run(self.root, "s2", self.model, self.data, self.all, "cd" * 32)
        self.assertNotEqual(a["final_adapter_hash"], b["final_adapter_hash"])

    def test_dropping_one_row_changes_hashes(self):
        a = run(self.root, "r1", self.model, self.data, self.all, self.seed)
        b = run(self.root, "r2", self.model, self.data, self.all[:-1], self.seed)
        self.assertNotEqual(a["final_adapter_hash"], b["final_adapter_hash"])

    def test_one_edited_character_changes_hashes(self):
        a = run(self.root, "d1", self.model, self.data, self.all, self.seed)
        with open(self.data) as f:
            text = f.read().replace("The answer is 5.", "The answer is 6.", 1)
        edited = os.path.join(self.root, "edited.jsonl")
        with open(edited, "w") as f:
            f.write(text)
        b = run(self.root, "d2", self.model, edited, self.all, self.seed)
        self.assertNotEqual(a["data_sha256"], b["data_sha256"])
        self.assertNotEqual(a["final_adapter_hash"], b["final_adapter_hash"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
