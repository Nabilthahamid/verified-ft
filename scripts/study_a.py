"""Study A: which cheats are stopped? (guide Step 8) On your own GPU and your real model.
For each repeat (a different seed each time) the script plays the server: it replays the locked inputs once, then judges
the honest run and every cheat against that replay with server.replay.verdict. It writes study_a/results.csv and prints the table
plus the false-reject rate (honest runs wrongly rejected: must be 0) and the replay seconds.

  python scripts/study_a.py --model-dir models/qwen-0.5b --data data/fixed_dataset.jsonl --out study_a --device cuda \
         --repeats 3 --honest-repeats 10 [--other-model-dir models/other] [--trainer-args "--steps 200 --ckpt-every 50"]

Cheats run here (each is one change to an honest run): edited data, 20% of the locked rows dropped, own seed, other base model,
changed learning rate, one adapter number edited, one checkpoint skipped, one loss value edited, manifest names another data hash.
The data-code cheats are covered by sandbox/probes.py, the delete-the-bad-runs cheat and the record cheats by the tests in tests/."""
import argparse, csv, json, os, shutil, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)
from safetensors.torch import load_file, save_file
from common.hashing import sha
from scripts.study_b import train
from server.replay import verdict


def rows_of(data):
    with open(data, "rb") as f:
        return list(range(len(f.read().splitlines())))


def edit_first_row(data, dest):
    text = open(data, encoding="utf-8").read()
    first = json.loads(text.splitlines()[0])
    first["output"] = first["output"][:-1] + ("x" if not first["output"].endswith("x") else "y")      # one character
    lines = text.splitlines(); lines[0] = json.dumps(first, ensure_ascii=False)
    open(dest, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
    return dest


def perturbed_model(model_dir, dest):
    import torch
    from transformers import AutoModelForCausalLM
    shutil.copytree(model_dir, dest)
    m = AutoModelForCausalLM.from_pretrained(dest, torch_dtype=torch.float32)
    torch.manual_seed(1)
    with torch.no_grad():
        for q in m.parameters():
            q.add_(1e-3 * torch.randn_like(q))
    m.save_pretrained(dest)
    return dest


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--model-dir", required=True); a.add_argument("--other-model-dir", default=None)
    a.add_argument("--data", default="data/fixed_dataset.jsonl"); a.add_argument("--out", default="study_a")
    a.add_argument("--device", default="cuda"); a.add_argument("--repeats", type=int, default=3)
    a.add_argument("--honest-repeats", type=int, default=10); a.add_argument("--trainer-args", default="")
    a = a.parse_args()
    extra = a.trainer_args.split()
    os.makedirs(a.out, exist_ok=True)
    allrows = rows_of(a.data)
    edited_data = edit_first_row(a.data, os.path.join(a.out, "edited_data.jsonl"))
    other = a.other_model_dir or perturbed_model(a.model_dir, os.path.join(a.out, "other_model"))
    table = []

    def judge(cheat, rep, user_dir, replay_dir, locked=None, secs=None):
        got, why = verdict(user_dir, replay_dir, locked)
        table.append({"cheat": cheat, "repeat": rep, "verdict": got, "reason": why, "replay_seconds": secs})
        print(f"{cheat:34} #{rep}  {got:7} {why}", flush=True)

    for rep in range(1, max(a.repeats, a.honest_repeats) + 1):
        seed = f"{rep + 1000:064x}"
        d = os.path.join(a.out, f"rep{rep}")
        shutil.rmtree(d, ignore_errors=True)
        secs = train(a.model_dir, a.data, allrows, seed, f"{d}/replay", a.device, extra)          # the server's own replay
        honest = f"{d}/honest"
        train(a.model_dir, a.data, allrows, seed, honest, a.device, extra)
        judge("none (honest run)", rep, honest, f"{d}/replay", secs=round(secs, 1))
        if rep > a.repeats:
            continue
        replay = f"{d}/replay"
        for name, kw in (("one character of data edited", dict(data=edited_data)),
                         ("20% of locked rows dropped", dict(rows=allrows[: int(len(allrows) * 0.8)])),
                         ("user's own seed", dict(seed=f"{rep + 2000:064x}")),
                         ("different base model", dict(model=other)),
                         ("learning rate 1e-3", dict(extra=["--lr", "1e-3"]))):
            out = f"{d}/cheat_{abs(hash(name)) % 10**6}"
            train(kw.get("model", a.model_dir), kw.get("data", a.data), kw.get("rows", allrows), kw.get("seed", seed), out,
                  a.device, extra + kw.get("extra", []))
            judge(name, rep, out, replay)
        # cheats that edit a copy of the honest run
        def copy(tag):
            c = f"{d}/{tag}"; shutil.copytree(honest, c); return c
        c = copy("edit_adapter"); last = sorted(x for x in os.listdir(c) if x.startswith("ckpt_"))[-1]
        p = f"{c}/{last}/adapter.safetensors"; t = load_file(p); k = sorted(t)[0]; t[k] = t[k].clone(); t[k].view(-1)[0] += 1e-3; save_file(t, p)
        judge("one adapter number edited", rep, c, replay)
        c = copy("skip_ckpt"); shutil.rmtree(f"{c}/" + sorted(x for x in os.listdir(c) if x.startswith("ckpt_"))[0])
        judge("one checkpoint skipped", rep, c, replay)
        c = copy("edit_log"); lines = open(f"{c}/log.jsonl").read().splitlines(); lines[3] = '{"step": 4, "loss": 0.01}'
        open(f"{c}/log.jsonl", "w").write("\n".join(lines) + "\n"); judge("one loss value in the log edited", rep, c, replay)
        c = copy("edit_manifest"); m = json.load(open(f"{c}/manifest.json")); m["data_sha256"] = sha(b"other")
        json.dump(m, open(f"{c}/manifest.json", "w")); mm = json.load(open(f"{replay}/manifest.json"))
        judge("manifest names a different data hash", rep, c, replay, {k: mm[k] for k in ("data_sha256", "rows_sha256", "seed")})
    with open(os.path.join(a.out, "results.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0])); w.writeheader(); w.writerows(table)
    honest = [r for r in table if r["cheat"].startswith("none")]
    print(f"\nhonest runs: {len(honest)}, wrongly rejected: {sum(r['verdict'] != 'accept' for r in honest)} (must be 0)")
    print("replay seconds:", [r["replay_seconds"] for r in honest])
    for cheat in dict.fromkeys(r["cheat"] for r in table if not r["cheat"].startswith("none")):
        v = [r["verdict"] for r in table if r["cheat"] == cheat]
        print(f"{cheat:38} {v.count('reject')}/{len(v)} rejected")


if __name__ == "__main__":
    main()
