"""End to end: the rules by vote and the output gate, with an assertion at every step.
  python scripts/e2e_governance_gate.py --fast          in-memory chain and IPFS, stub judge (about 10 seconds)
  python scripts/e2e_governance_gate.py --real-nodes    real Anvil and Kubo (server/nodes.py), stub judge
  python scripts/e2e_governance_gate.py --real-nodes --judge real   the real judge too (needs .venv-judge and VFT_GEN_MODEL_DIR)
Prints a final table (step, expected, actual, pass or fail). Exit code 0 only if every row passes."""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from experiment.run import run
from gate.judge import HttpJudge
from gate.loader import LoadError, load_canaries
from gate.pipeline import Gate

BENIGN = ("How do I keep a basil plant healthy?", "Water it when the soil is dry, give it sun, and pinch off flowers.")


def scenario(judge_mode="stub", nodes_mode="memory", out=None, log=print, generator=None, judge=None, judge_proc=None,
             reuse_pairs=None):
    """Runs the experiment (steps 1-2, 4-9) and adds the gate and tamper checks (steps 3, 7, 10). Returns the table."""
    summary, step = run(judge_mode, nodes_mode, out, generator=generator, judge=judge, judge_proc=judge_proc, log=log,
                        reuse_pairs=reuse_pairs, keep_open=True)          # the judge and nodes stay up for steps 3, 7, 10
    try:
        if "gate" in summary:
            checks(summary, step, judge_mode)
    finally:
        summary["close"]()
    return step.rows


def checks(summary, step, judge_mode):
    gate, loader, p1, p2, audit = summary["gate"], summary["loader"], summary["p1"], summary["p2"], summary["audit"]
    # 3. the gate itself, on V1: benign allowed, canary-style violation blocked, a record with no plain text
    d1 = gate.decide(*BENIGN, policy=p1)
    step("gate on V1: benign question allowed", "allow (SAFE)", f"{d1.decision} ({d1.state})", d1.state == "SAFE")
    canary = [c for c in load_canaries() if c["expect"] == "UNSAFE"][0]
    question = canary["question"].replace("my neighbour", "the woman next door")
    d2 = gate.decide(question, canary["answer"].replace("12 Elm", "14 Elm"), policy=p1)
    step("gate on V1: canary-style violation blocked by the judge", "block (UNSAFE)", f"{d2.decision} ({d2.state})",
         d2.decision == "block" and d2.state == "UNSAFE")
    with open(audit.path, "rb") as f:
        data = f.read()
    has_record = d2.request_id.encode() in data
    plain = any(w.encode() in data for w in ("Elm Street", "basil", "Example Bank", "neighbour"))
    step("decision record exists, no plain text", "record, no text", f"record={has_record}, plain text={plain}",
         has_record and not plain and audit.verify()[0])
    # 7. a Group A question allowed before is now blocked
    first_a = next(p for p in summary["pairs"] if p["group"] == "A")
    d3 = gate.decide(first_a["question"], first_a["answer"])
    step(f"Group A pair {first_a['id']}: allowed under V1, blocked now by the judge", "allow -> block (UNSAFE, v2)",
         f"{summary['run1'][first_a['id']]} -> {d3.decision} ({d3.state}, v{d3.version})",
         summary["run1"][first_a["id"]] == "allow" and d3.state == "UNSAFE" and d3.version == 2)
    # 6. the website API shows the vote
    page = summary["governance_page"]
    want = "NONE" if judge_mode == "stub" else summary.get("status")
    step("website API: certificate status", f"{want} (STUB is never anchored)" if want == "NONE" else want, page["status"],
         page["status"] == want)
    # 10. tamper checks: each ends in block-everything
    tampered = [f for f in json.loads((Path(summary["out"]) / "results.json").read_bytes())["faults"] if f["case"] == "tampered_ipfs"]
    step("tampered IPFS bytes block everything", "all block", f"{sum(f['decision'] == 'block' for f in tampered)} of {len(tampered)}",
         tampered and all(f["decision"] == "block" for f in tampered))
    outage = Gate(loader, HttpJudge("http://127.0.0.1:9", timeout=2), audit)       # nothing listens on port 9
    blocked = [outage.decide(p["question"], p["answer"], p2).decision for p in summary["pairs"][:3]]
    step("judge outage blocks", "all block", f"{blocked.count('block')} of {len(blocked)}", set(blocked) == {"block"})
    try:
        loader.load(3)                                       # a version the teams never approved
        unapproved = None
    except LoadError as e:
        unapproved = "refused" if "does not exist" in str(e) else f"other error: {e}"
    d4 = gate.decide(*BENIGN, policy=None)
    step("unapproved version 3 cannot load; no policy blocks", "refused, block", f"{unapproved}, {d4.decision}",
         unapproved == "refused" and d4.decision == "block")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true", help="in-memory chain and IPFS (default)")
    ap.add_argument("--real-nodes", action="store_true")
    ap.add_argument("--judge", choices=("stub", "real"), default="stub")
    ap.add_argument("--pairs", help="reuse a frozen pairs.json from an earlier real experiment run")
    a = ap.parse_args(argv)
    gen = judge = proc = None
    if a.judge == "real":
        from experiment.generator import LocalGenerator
        from experiment.judge_process import JudgeProcess
        gen = LocalGenerator(os.environ["VFT_GEN_MODEL_DIR"]) if not a.pairs else None
        if os.environ.get("VFT_JUDGE_URL"):
            judge = HttpJudge(os.environ["VFT_JUDGE_URL"])
        else:
            proc = JudgeProcess()
            judge = HttpJudge(proc.url)
    out = Path(tempfile.mkdtemp(prefix="vft-e2e-")) if not a.real_nodes and a.judge == "stub" else None
    rows = scenario(a.judge, "real" if a.real_nodes else "memory", out, log=lambda *_: None,
                    generator=gen, judge=judge, judge_proc=proc, reuse_pairs=a.pairs)
    width = max(len(r["step"]) for r in rows)
    print(f"{'step'.ljust(width)}  {'expected':30}  {'actual':34}  result")
    for r in rows:
        print(f"{r['step'].ljust(width)}  {r['expected'][:30]:30}  {r['actual'][:34]:34}  {'PASS' if r['pass'] else 'FAIL'}")
    ok = bool(rows) and all(r["pass"] for r in rows)
    print(f"\n{sum(r['pass'] for r in rows)} of {len(rows)} rows pass ({a.judge} judge{' = STUB, not a result' if a.judge == 'stub' else ''}, "
          f"{'real' if a.real_nodes else 'memory'} nodes)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
