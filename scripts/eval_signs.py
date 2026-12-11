"""Accuracy of a model (plain base, or base + the adapter of a trainer run) on the held-out sign images.
  python scripts/eval_signs.py --model-dir models/signs-tiny [--run RUNDIR] [--test data/signs/test.jsonl]"""
import argparse, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from scripts.evaluate import load, reply


def accuracy(model_dir, run_dir, test_path, device="cpu"):
    tok, model = load(model_dir, run_dir, device)
    rows = [json.loads(l) for l in open(test_path) if l.strip()]
    right = sum(reply(tok, model, r["instruction"], device, max_new=3).strip().startswith(r["output"]) for r in rows)
    return right / len(rows)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--model-dir", required=True); a.add_argument("--run", default=None)
    a.add_argument("--test", default=os.path.join(HERE, "..", "data", "signs", "test.jsonl")); a.add_argument("--device", default="cpu")
    a = a.parse_args()
    print(f"accuracy: {accuracy(a.model_dir, a.run, a.test, a.device):.3f}")
