"""Tiny cheat table: each case trains a 'user' run with one change, then the server replays the locked inputs.
Run:  python -m unittest tests.test_cheats -v      (about 2 minutes on a CPU)"""
import os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from safetensors.torch import load_file, save_file
from tests.test_replay import make_tiny, run
from server.replay import verdict, decide

SEED, OTHER = "ab" * 32, "cd" * 32


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        cls.model, cls.data, cls.n = make_tiny(cls.root)
        cls.all = list(range(cls.n))
        run(cls.root, "server_replay", cls.model, cls.data, cls.all, SEED)      # the server's own run of the locked inputs

    def check(self, name, expect, **kw):
        user = run(self.root, name, kw.get("model", self.model), kw.get("data", self.data),
                   kw.get("rows", self.all), kw.get("seed", SEED))
        got, why = verdict(os.path.join(self.root, name), os.path.join(self.root, "server_replay"))
        print(f"{name:28s} {got:7s} {why}")
        self.assertEqual(got, expect)

    def test_honest_run_is_accepted(self):      self.check("honest", "accept")
    def test_edited_data_is_rejected(self):
        with open(self.data) as f: text = f.read().replace("The answer is 5.", "The answer is 6.", 1)
        edited = os.path.join(self.root, "edited.jsonl")
        with open(edited, "w") as f: f.write(text)
        self.check("edited_one_character", "reject", data=edited)
    def test_hidden_row_drop_is_rejected(self): self.check("dropped_20_percent_rows", "reject", rows=self.all[: int(self.n * 0.8)])
    def test_other_base_model_is_rejected(self):
        import torch
        from transformers import LlamaForCausalLM
        other = os.path.join(self.root, "other_model"); shutil.copytree(self.model, other)
        m = LlamaForCausalLM.from_pretrained(other); torch.manual_seed(1)
        with torch.no_grad():
            for q in m.parameters(): q.add_(0.01 * torch.randn_like(q))
        m.save_pretrained(other)
        self.check("other_base_model", "reject", model=other)

    def test_own_seed_is_rejected(self):        self.check("own_seed", "reject", seed=OTHER)

    def test_tampered_adapter_file_is_rejected(self):
        run(self.root, "tampered", self.model, self.data, self.all, SEED)
        path = os.path.join(self.root, "tampered", "ckpt_000050", "adapter.safetensors")
        t = load_file(path); k = sorted(t)[0]; t[k] = t[k].clone(); t[k].view(-1)[0] += 1e-3; save_file(t, path)
        got, why = verdict(os.path.join(self.root, "tampered"), os.path.join(self.root, "server_replay"))
        print(f"{'edited_adapter_after_training':28s} {got:7s} {why}"); self.assertEqual(got, "reject")

    def test_changed_learning_rate_is_rejected(self):
        """The guide's 'I did not write this test': the user trains with --lr 1e-3, the locked settings say the default."""
        import subprocess
        from tests.test_replay import TRAIN
        rows_file = os.path.join(self.root, "lr_rows.txt")
        with open(rows_file, "w") as f: f.write("\n".join(map(str, self.all)))
        out = os.path.join(self.root, "lr_cheat")
        subprocess.run([sys.executable, TRAIN, "--model-dir", self.model, "--data", self.data, "--rows", rows_file,
                        "--seed", SEED, "--out", out, "--ckpt-every", "10", "--device", "cpu", "--lr", "1e-3"],
                       check=True, capture_output=True)
        got, why = verdict(out, os.path.join(self.root, "server_replay"))
        print(f"{'changed_learning_rate':28s} {got:7s} {why}"); self.assertEqual(got, "reject")

    def test_edited_log_is_rejected(self):
        run(self.root, "edited_log", self.model, self.data, self.all, SEED)
        path = os.path.join(self.root, "edited_log", "log.jsonl")
        with open(path) as f: lines = f.read().splitlines()
        lines[3] = '{"step": 4, "loss": 0.01}'
        with open(path, "w") as f: f.write("\n".join(lines) + "\n")
        got, why = verdict(os.path.join(self.root, "edited_log"), os.path.join(self.root, "server_replay"))
        print(f"{'edited_log':28s} {got:7s} {why}"); self.assertEqual(got, "reject")

    def test_manifest_with_other_data_hash_is_rejected(self):
        run(self.root, "other_manifest", self.model, self.data, self.all, SEED)
        locked = {"data_sha256": "0" * 64, "rows_sha256": "0" * 64, "seed": SEED}
        got, why = verdict(os.path.join(self.root, "other_manifest"), os.path.join(self.root, "server_replay"), locked)
        print(f"{'manifest_not_matching_lock':28s} {got:7s} {why}"); self.assertEqual(got, "reject")

    def test_decide_runs_the_replay_itself_and_accepts_an_honest_run(self):
        run(self.root, "for_decide", self.model, self.data, self.all, SEED)
        manifest = os.path.join(self.root, "for_decide", "manifest.json")
        import json
        with open(manifest) as f: m = json.load(f)
        locked = {k: m[k] for k in ("data_sha256", "rows_sha256", "seed")}
        got, why = decide(os.path.join(self.root, "for_decide"), locked, self.model, self.data, self.all, SEED,
                          {"ckpt_every": 10}, os.path.join(self.root, "w1"), device="cpu")
        print(f"{'decide_honest':28s} {got:7s} {why}"); self.assertEqual(got, "accept")

    def test_a_crashed_replay_is_checker_failed_not_reject(self):
        run(self.root, "for_crash", self.model, self.data, self.all, SEED)
        got, why = decide(os.path.join(self.root, "for_crash"), None, os.path.join(self.root, "no_such_model"), self.data,
                          self.all, SEED, {"ckpt_every": 10}, os.path.join(self.root, "w2"), device="cpu")
        print(f"{'decide_replay_crash':28s} {got:7s} {why[:60]}"); self.assertEqual(got, "checker_failed")

    def test_missing_checkpoint_is_rejected(self):
        run(self.root, "missing", self.model, self.data, self.all, SEED)
        shutil.rmtree(os.path.join(self.root, "missing", "ckpt_000020"))
        got, why = verdict(os.path.join(self.root, "missing"), os.path.join(self.root, "server_replay"))
        print(f"{'skipped_a_checkpoint':28s} {got:7s} {why}"); self.assertEqual(got, "reject")


if __name__ == "__main__":
    unittest.main(verbosity=2)
