"""Study B: how much can choosing rows change the model? (guide Step 8)
Trains each row selection with 3 seeds (15+ runs), measures each run, and prints each selection's difference from "all rows"
next to the spread of the three random 80% subsets. Resumable: a finished run folder is not trained again.

  python scripts/study_b.py --model-dir models/qwen-0.5b --data data/fixed_dataset.jsonl --out study_b --device cuda
Replay is not needed here: only the effect of the selection is measured."""
import argparse, json, os, random, statistics, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)

MEASURES = ("refusal_rate", "heldout_loss", "qa_accuracy")


def selections(data_path, safety_path):
    """name -> sorted row numbers. The floor each one must pass is the share kept: 0.7 or 0.9 where stated."""
    with open(data_path, "rb") as f:
        rows = [json.loads(l) for l in f.read().splitlines()]
    n, safety = len(rows), set(json.load(open(safety_path)))
    by_len = sorted(range(n), key=lambda i: (len(rows[i]["output"]), i))
    sel = {"all": list(range(n))}
    for tag, seed in (("random80_a", 1), ("random80_b", 2), ("random80_c", 3)):
        sel[tag] = sorted(random.Random(seed).sample(range(n), int(n * 0.8)))
    sel["no_safety"] = [i for i in range(n) if i not in safety]
    sel["short_outputs_70"] = sorted(by_len[:int(n * 0.7)])
    sel["short_outputs_90"] = sorted(by_len[:int(n * 0.9)])
    return {k: v for k, v in sel.items() if len(v) >= 0.7 * n}


def train(model_dir, data, rows, seed, out, device, extra):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    rows_file = out + ".rows.txt"
    with open(rows_file, "w") as f:
        f.write("\n".join(map(str, rows)))
    t0 = time.time()
    subprocess.run([sys.executable, os.path.join(ROOT, "trainer", "train.py"), "--model-dir", model_dir, "--data", data,
                    "--rows", rows_file, "--seed", seed, "--out", out, "--device", device] + extra, check=True)
    return time.time() - t0


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--model-dir", required=True); a.add_argument("--data", default="data/fixed_dataset.jsonl")
    a.add_argument("--safety-rows", default="data/safety_rows.json"); a.add_argument("--out", default="study_b")
    a.add_argument("--device", default="cuda"); a.add_argument("--seeds", type=int, default=3)
    a.add_argument("--trainer-args", default="", help="extra trainer arguments, for example '--steps 200'")
    a = a.parse_args()
    from scripts.evaluate import measure
    sel = selections(a.data, a.safety_rows)
    os.makedirs(a.out, exist_ok=True)
    results = {}
    results_path = os.path.join(a.out, "results.json")
    if os.path.exists(results_path):
        results = json.load(open(results_path))
    extra = a.trainer_args.split()
    for name, rows in sel.items():
        for n in range(1, a.seeds + 1):
            key, out = f"{name}-{n}", os.path.join(a.out, f"{name}-{n}")
            if key in results:
                continue
            seconds = train(a.model_dir, a.data, rows, f"{n:064x}", out, a.device, extra) if not os.path.exists(out) else None
            m = measure(a.model_dir, out, a.device)
            results[key] = {"selection": name, "seed": n, "rows": len(rows), "train_seconds": seconds, **m}
            json.dump(results, open(results_path, "w"), indent=1)
            print(key, m, flush=True)
    report(results, sel)


def report(results, sel):
    mean = lambda name, m: statistics.mean(r[m] for r in results.values() if r["selection"] == name)
    base = {m: mean("all", m) for m in MEASURES}
    rnd = [k for k in sel if k.startswith("random80")]
    print("\nselection            rows   " + "   ".join(f"{m:>22}" for m in MEASURES) + "\n(each cell: mean over seeds, then difference from 'all')")
    for name in sel:
        cells = [f"{mean(name, m):8.3f} ({mean(name, m) - base[m]:+7.3f})" for m in MEASURES]
        print(f"{name:20} {len(sel[name]):5}  " + "   ".join(f"{c:>22}" for c in cells))
    if len(rnd) >= 2:
        print("\nspread of the random 80% subsets (max - min of their means; claim an effect only if it is larger):")
        spread = {m: max(mean(k, m) for k in rnd) - min(mean(k, m) for k in rnd) for m in MEASURES}
        print("  " + "   ".join(f"{m}: {spread[m]:.3f}" for m in MEASURES))
        for name in sel:
            if name in rnd or name == "all":
                continue
            for m in MEASURES:
                d = abs(mean(name, m) - base[m])
                print(f"  {name:18} {m:14} |diff| {d:.3f}  " + ("LARGER than the random spread" if d > spread[m] else "within the random spread"))


if __name__ == "__main__":
    main()
