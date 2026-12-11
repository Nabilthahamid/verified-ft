"""Used by try_it.ps1: one run of the Start program against the demo server (inside the demo container).
  python scripts/demo_client.py TOKEN [none|edit-data]"""
import json, os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from client import cli

token, cheat = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "none")
os.makedirs("/tmp/demo/code", exist_ok=True)
open("/tmp/demo/code/main.py", "w").write("print(1)")
open("/tmp/demo/filter.py", "w").write("def select(rows):\n    return [i for i in range(len(rows)) if i % 10 != 0]\n")
data = os.path.join(ROOT, "data", "signs", "fixed_dataset.jsonl")

if cheat == "edit-data":                      # the server locks `data`; the trainer is secretly given an edited copy
    lines = open(data).read().splitlines()
    r = json.loads(lines[1]); r["instruction"] = r["instruction"].replace("0", "1", 1); lines[1] = json.dumps(r)
    open("/tmp/demo/edited.jsonl", "w").write("\n".join(lines) + "\n")
    real = cli.trainer_cmd
    cli.trainer_cmd = lambda trainer, model, d, rows, seed, out, dev, st: real(trainer, model, "/tmp/demo/edited.jsonl", rows, seed, out, dev, st)

cli.start("http://localhost:8000", token, data, "/tmp/demo/code", "/tmp/demo/filter.py", os.path.join(ROOT, "models", "signs-tiny"),
          {"steps": 200, "ckpt_every": 50, "lr": 0.002}, confirm=lambda files, skipped: True, device="cpu", open_site=False)
