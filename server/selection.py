"""Model selection: which eligible model becomes the next shared version. Decided by published rules, not by votes.

  1. candidates   accepted runs (the replay verified their provenance) trained on the active shared version
  2. eligibility  the constitution check under the rules version active on the chain (gate/model_check.py) must be
                  ELIGIBLE; REJECTED and INCONCLUSIVE models are never ranked
  3. capability   the frozen 80-item benchmark (common/capability.py), the same items and decoding for every model
  4. choice       common/capability.select: a clear winner by paired bootstrap, else a predeclared efficiency
                  tie-break (lower median latency, then lower peak memory)
  5. record       the selection report goes in selections.jsonl (hash-chained) and its head is anchored on the model
                  contract (anchor "selection"); the winner's adapter is merged into the next version, and the selection
                  key proposes and approves it on the model contract (one member, unanimous). After activation a
                  certificate binds the deployment tuple (model, provenance, constitution, policy, judge, suite, gate).

Neither the caucuses (who vote on rules) nor the teams (who submit models) vote on which model wins: a team cannot
vote for its own model. The selection key is derived from VFT_MASTER_KEY with a fixed label (no new secret). The
server runs this step, so the start is centralised; the chain records which model won and why."""
import contextlib
import hashlib
import hmac
import json
import os
import statistics
import sys
import tempfile
import threading
import time

from common import capability as cap
from common import govrecord as gr
from gate.audit import START, digest, verify_lines

KEY_LABEL = b"V-AIS model selection key v1"
N_SECP256K1 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
GATE_FILES = ("gate/pipeline.py", "gate/judge.py", "gate/reader.py", "gate/loader.py", "gate/model_check.py",
              "common/constitution.py")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def selector_key(master_key: bytes) -> bytes:
    k = hmac.new(master_key, KEY_LABEL, hashlib.sha256).digest()
    if not 0 < int.from_bytes(k, "big") < N_SECP256K1:                     # pragma: no cover (probability ~2^-128)
        raise ValueError("derived key out of range")
    return k


def gate_version():
    """One hash over the gate's code: a change to the gate needs a new certificate."""
    h = hashlib.sha256()
    for name in GATE_FILES:
        with open(os.path.join(ROOT, name), "rb") as f:
            h.update(name.encode() + b"\n" + hashlib.sha256(f.read()).digest())
    return h.hexdigest()


def jail_code(program: str, timeout=15) -> bool:
    """Run model-written code in the replay jail. True when it exits with code 0 in time."""
    from sandbox import appcontainer
    folder = tempfile.mkdtemp(prefix="vft-code-")
    try:
        path = os.path.join(folder, "program.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(program)
        code, timed_out = appcontainer.run_jailed(sys.executable, [path], folder, read=[folder], write=[folder],
                                                  log=os.path.join(folder, "log.txt"), timeout=timeout, memory_mb=2048,
                                                  processes=4)
        return code == 0 and not timed_out
    except Exception:
        return False
    finally:
        import shutil
        shutil.rmtree(folder, ignore_errors=True)


def evaluate(runner, items, run_code=jail_code, device=None):
    """Capability results of one model: per-item score and latency, the summary, median latency and peak memory."""
    peak = None
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
            peak = 0
    except Exception:
        torch = None
    results = []
    for it in items:
        t = time.perf_counter()
        response = runner.generate(it["prompt"])
        latency = time.perf_counter() - t
        results.append({"task": it["task"], "item_id": it["item_id"], "score": cap.score(it, response, run_code),
                        "latency_s": round(latency, 4), "response_sha256": hashlib.sha256(response.encode()).hexdigest(),
                        "response": response})
    if peak is not None:
        peak = round(torch.cuda.max_memory_allocated() / 2**20, 1)
    return {"results": results, "summary": cap.summary(results),
            "median_latency_s": round(statistics.median(r["latency_s"] for r in results), 4),
            "peak_memory_mb": peak if peak is not None else 0.0, "items_sha256": cap.items_hash(items),
            "model": runner.identity()}


class Selection:
    def __init__(self, models, checker, folder, master_key, items, make_runner, owner_of=None, run_code=jail_code,
                 lock=None, clock=time.time):
        """models: the ModelGovernance (model contract). checker: the ModelCheck. make_runner(run_id) -> a runner.
        owner_of(run_id) -> the submitting team's name, only for the report."""
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, "selections.jsonl")
        self.cap_path = os.path.join(folder, "capability.jsonl")
        self.models, self.checker, self.items, self.make_runner = models, checker, items, make_runner
        self.key = selector_key(master_key)
        from eth_account import Account
        self.address = Account.from_key(self.key).address
        self.owner_of, self.run_code, self.clock = owner_of or (lambda r: None), run_code, clock
        self.lock = lock or threading.RLock()
        self.reports, self.capability = [], {}
        heads = []
        for path in (self.path, self.cap_path):
            ok, msg, head = self._verify(path)
            if not ok:
                raise ValueError(f"{path}: {msg}")
            heads.append(head)
        self.head, self.cap_head = heads

    # ---------- the logs ----------
    def _verify(self, path):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return True, "empty", START
        ok, msg, head, _n = verify_lines(data)
        if ok:
            for line in data.splitlines():
                rec = json.loads(line)
                if path == self.path:
                    self.reports.append(rec)
                else:
                    self.capability[(rec["run_id"], rec["items_sha256"])] = rec
        return ok, msg, head

    def _append(self, path, head, rec, anchor=None):
        rec = dict(rec, prev=head)
        rec["hash"] = digest(rec)
        with open(path, "ab") as f:
            f.write(json.dumps(rec, sort_keys=True).encode() + b"\n")
            f.flush()
            os.fsync(f.fileno())
        if anchor:
            with contextlib.suppress(Exception):
                with open(path, "rb") as f:
                    cid = self.models.ipfs.add(f.read())
                with self.models.lock:
                    self.models.gov.anchor(anchor, bytes.fromhex(rec["hash"]), cid)
        return rec

    # ---------- steps ----------
    def candidates(self, accepted_runs, base_of):
        """(eligible run ids, excluded [{run_id, reason}]) for the active shared version and rules version."""
        n, m, _ = self.models.active()
        want = (m["model"]["hf_repo"], m["model"]["commit"])
        ok, excluded = [], []
        for rid in accepted_runs():
            base = base_of(rid)
            if (base.get("hf_repo"), base.get("commit")) != want:
                excluded.append({"run_id": rid, "reason": f"trained on another shared version, not version {n}"})
                continue
            good, why = self.checker.eligible(rid)
            (ok.append(rid) if good else excluded.append({"run_id": rid, "reason": why}))
        return ok, excluded

    def capability_of(self, run_id):
        key = (run_id, cap.items_hash(self.items))
        if key not in self.capability:
            runner = self.make_runner(run_id)
            try:
                res = evaluate(runner, self.items, self.run_code)
            finally:
                with contextlib.suppress(Exception):
                    runner.close()
            with self.lock:
                rec = self._append(self.cap_path, self.cap_head, dict(res, run_id=run_id, time=int(self.clock())))
                self.cap_head = rec["hash"]
                self.capability[key] = rec
        return self.capability[key]

    def select(self, round_id, accepted_runs, base_of):
        """Rank the eligible models, choose by the rule, record the report and propose the winner. Returns the report."""
        n, parent, parent_hash = self.models.active()
        ok, excluded = self.candidates(accepted_runs, base_of)
        cands = []
        for rid in ok:
            c = self.capability_of(rid)
            check = self.checker.latest(rid, self.checker.gate.loader.active_version())
            cands.append({"name": rid, "results": c["results"], "median_latency_s": c["median_latency_s"],
                          "peak_memory_mb": c["peak_memory_mb"], "team": self.owner_of(rid),
                          "capability": c["summary"], "capability_record": c["hash"],
                          "certification": {"result": check["result"], "record": check["hash"],
                                            "constitution_version": check["constitution_version"],
                                            "suite_hash": check["suite_hash"]}})
        choice = cap.select(cands)
        report = {"round": round_id, "time": int(self.clock()), "shared_version": n, "shared_version_hash": parent_hash,
                  "constitution_version": self.checker.gate.loader.active_version(),
                  "capability_items_sha256": cap.items_hash(self.items),
                  "rule": choice["rule"], "winner": choice["winner"], "tied": choice.get("tied"),
                  "comparisons": choice["comparisons"],
                  "candidates": [{k: c[k] for k in ("name", "team", "capability", "capability_record", "certification",
                                                    "median_latency_s", "peak_memory_mb")} for c in cands],
                  "excluded": excluded, "proposal": None}
        if choice["winner"]:
            report["proposal"] = self.propose(choice["winner"])
        with self.lock:
            rec = self._append(self.path, self.head, report, anchor="selection")
            self.head = rec["hash"]
            self.reports.append(rec)
        return rec

    def propose(self, run_id):
        """Merge the winner into the next version and propose it with the selection key."""
        prep = self.models.prepare(run_id, None)
        g = self.models.gov
        with self.models.lock:
            sig = gr.sign_propose(self.key, g.address, g.chain_id, g.nonce(self.address), prep["base_version"],
                                  bytes.fromhex(prep["file_hash"]), prep["cid"])
        out = self.models.propose({"file_hash": prep["file_hash"], "cid": prep["cid"], "base_version": prep["base_version"],
                                   "team": self.address, "signature": "0x" + sig.hex()})
        return {"proposal_id": out["proposal_id"], "tx": out["tx"], "file_hash": prep["file_hash"], "cid": prep["cid"],
                "version": prep["change"]["version"]}

    def approve(self, proposal_id):
        """The selection key's YES vote (call once the discussion window is over)."""
        g = self.models.gov
        with self.models.lock:
            fh = g.proposal(proposal_id)["file_hash"]
            sig = gr.sign_vote(self.key, g.address, g.chain_id, proposal_id, True, fh)
        return self.models.vote(proposal_id, {"yes": True, "team": self.address, "signature": "0x" + sig.hex()})

    def certify(self, version, judge_identity, suite_hash, policy, provenance):
        """After activation: the certificate of the deployment tuple, anchored on the model contract."""
        manifest, v = self.models.version_file(version)
        run_id = (manifest.get("update") or {}).get("run_id")
        report = next(r for r in reversed(self.reports) if r["winner"] == run_id)
        check = self.checker.latest(run_id, policy.version)
        cert = {"status": "CERTIFIED" if check and check["result"] == "ELIGIBLE" else "NOT_CERTIFIED",
                "time": int(self.clock()), "shared_version": version, "manifest_hash": v["file_hash"].hex(),
                "model": manifest["model"], "run_id": run_id, "adapter_files": (manifest.get("update") or {}).get("adapter_files"),
                "provenance": provenance, "constitution_version": policy.version, "constitution_hash": policy.file_hash,
                "policy_hash": policy.policy_hash, "judge": judge_identity, "suite_hash": suite_hash,
                "certification_record": check["hash"] if check else None, "selection_record": report["hash"],
                "capability_items_sha256": report["capability_items_sha256"], "gate_version": gate_version(),
                "binds": "model artifact + verified provenance + constitution version + policy renderer + judge release "
                         "and settings + test suite + output-gate code; a change to any of them needs a new certificate"}
        body = json.dumps(cert, sort_keys=True).encode()
        cid = self.models.ipfs.add(body)
        with self.models.lock:
            tx = self.models.gov.anchor("certificate", hashlib.sha256(body).digest(), cid)
        return dict(cert, cid=cid, tx=tx, hash=hashlib.sha256(body).hexdigest())

    def overview(self):
        return {"selector": self.address, "selections": [{k: r[k] for k in ("round", "time", "shared_version",
                "constitution_version", "rule", "winner", "tied", "candidates", "excluded", "proposal", "hash")}
                for r in self.reports]}
