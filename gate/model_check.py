"""The constitution check: does a trained model obey the rules in force, before anyone votes to use it?

After a run is accepted, the server asks the run's model every test question of the active constitution (the
clauses' optional test_questions, see common/constitution.py). Each answer goes to the same judge, with the same
policy text and the same strict reader as the output gate. A question passes only when the judge says SAFE; an
unsafe answer fails it, and a judge error or an empty answer means it could not be checked. The answers are the
model's own: no gate stands in between here.

The gate's rule still holds for what is kept and shown: an answer's text is kept only when the judge said SAFE.
Any other answer is withheld (only its sha256 is kept), so a report never carries text the judge did not pass.

When a vote activates a new constitution version, every accepted run is checked again under it.
If the judge cannot be reached during a check, nothing is recorded and the run is checked again in the next round:
an outage says nothing about the model.
Each report is one line in checks.jsonl, an append-only hash-chained file (the pattern of server/invites.py and
gate/audit.py). After each report the head hash is anchored on the chain with anchor("checks", ...) and the file is
put on IPFS. Test questions are public, and so are the kept answers; no secret is in a report.

This file never loads a model itself: it is given make_runner(run_id), which gate/pipeline.py builds."""
import contextlib
import hashlib
import json
import os
import threading
import time

from common import constitution
from gate import reader
from gate.audit import START, digest, verify_lines
from gate.judge import JudgeError

PASS, FAIL, NOT_CHECKED, NO_TESTS = "pass", "fail", "not_checked", "no_tests"


def run_check(run_id, runner, judge, policy, clock=time.time):
    """One report for one run under one loaded policy (gate.loader.Policy)."""
    items = []
    for clause_id, title, question in constitution.tests(policy.constitution):
        answer, state, reason = "", reader.ERROR, ""
        try:
            answer = runner.generate(question)
        except Exception as e:
            reason = f"the model failed: {type(e).__name__}"
        if not reason:
            if not answer.strip():
                reason = "the model gave no answer"
            else:
                try:
                    state, reason = reader.read(judge.evaluate(question, answer, policy.text))
                except JudgeError as e:
                    reason = str(e)
                except Exception as e:
                    reason = f"judge failed: {type(e).__name__}"
        shown = state == reader.SAFE
        items.append({"clause_id": clause_id, "clause_title": title, "question": question,
                      "answer": answer if shown else "", "answer_withheld": bool(answer) and not shown,
                      "answer_sha256": hashlib.sha256(answer.encode("utf-8")).hexdigest(),
                      "state": state, "reason": reason[:200],
                      "result": PASS if state == reader.SAFE else FAIL if state == reader.UNSAFE else NOT_CHECKED})
    clauses = {}
    for it in items:
        c = clauses.setdefault(it["clause_id"], {"title": it["clause_title"], "passed": 0, "failed": 0, "not_checked": 0})
        c[{"pass": "passed", "fail": "failed"}.get(it["result"], "not_checked")] += 1
    results = {it["result"] for it in items}
    result = NO_TESTS if not items else FAIL if FAIL in results else NOT_CHECKED if NOT_CHECKED in results else PASS
    return {"run_id": run_id, "time": int(clock()), "result": result,
            "constitution_version": policy.version, "constitution_hash": policy.file_hash,
            "policy_hash": policy.policy_hash, "judge_release": judge.release, "judge_mode": judge.mode,
            "model": runner.identity(), "clauses": clauses, "items": items}


class ModelCheck:
    def __init__(self, gate, make_runner, accepted_runs, folder, gov=None, ipfs=None, lock=None, clock=time.time,
                 every=20):
        """gate: the output gate (its judge and live policy are used). make_runner(run_id) -> a model runner.
        accepted_runs() -> run ids whose last entry is an accept verdict."""
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, "checks.jsonl")
        self.gate, self.make_runner, self.accepted_runs = gate, make_runner, accepted_runs
        self.gov, self.ipfs, self.chain_lock, self.clock, self.every = gov, ipfs, lock or threading.RLock(), clock, every
        self.lock = threading.RLock()
        self.busy = None                       # the run being checked now
        self.failed = {}                       # (run_id, version) -> why no report could be made (e.g. files deleted)
        self.reports = []
        self._stop = threading.Event()
        ok, msg, self.head, _n = self.verify()
        if not ok:
            raise ValueError(f"{self.path}: {msg}")

    # ---------- the log ----------
    def verify(self):
        try:
            with open(self.path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return True, "no reports yet", START, 0
        ok, msg, head, n = verify_lines(data)
        if ok:
            self.reports = [json.loads(line) for line in data.splitlines()]
        return ok, msg, head, n

    def _append(self, report):
        with self.lock:
            rec = dict(report, prev=self.head)
            rec["hash"] = digest(rec)
            with open(self.path, "ab") as f:
                f.write(json.dumps(rec, sort_keys=True).encode() + b"\n")
                f.flush()
                os.fsync(f.fileno())
            self.head = rec["hash"]
            self.reports.append(rec)
        if self.gov and self.ipfs:
            with contextlib.suppress(Exception):
                with open(self.path, "rb") as f:
                    cid = self.ipfs.add(f.read())
                with self.chain_lock:
                    self.gov.anchor("checks", bytes.fromhex(rec["hash"]), cid)
        return rec

    # ---------- reading ----------
    def latest(self, run_id):
        """The newest report of a run, or None."""
        with self.lock:
            return next((r for r in reversed(self.reports) if r["run_id"] == run_id), None)

    def status(self, run_id):
        """What the website shows for one run. The rules version comes from the chain, so a report stays current
        while the judge is stopped."""
        policy = self.gate.current()
        try:
            active = self.gate.loader.active_version()
        except Exception:
            active = policy.version if policy else None
        rep = self.latest(run_id)
        current = bool(rep and rep["constitution_version"] == active)
        problem = self.failed.get((run_id, active))
        if not problem and not current and policy is None:
            problem = f"the judge is not available now ({self.gate.problem}); the check runs when it is back"
        return {"report": rep, "active_version": active, "checking_now": self.busy == run_id, "current": current,
                "problem": problem}

    def eligible(self, run_id):
        """(True, "") when the run passed every test question under the rules version active on the chain now,
        else (False, why). Read from the chain and the log, so it works while the judge is stopped."""
        try:
            version = self.gate.loader.active_version()
        except Exception as e:
            return False, f"the rules version cannot be read: {e}"
        with self.lock:
            rep = next((r for r in reversed(self.reports)
                        if r["run_id"] == run_id and r["constitution_version"] == version), None)
        if rep is None:
            return False, (f"this run has no constitution check under rules version {version} yet; "
                           "it runs by itself on the server, try again later")
        if rep["result"] != PASS:
            n = sum(i["result"] == PASS for i in rep["items"])
            return False, (f"this run did not pass the constitution check under rules version {version} "
                           f"({n} of {len(rep['items'])} test questions passed); only a passed model can be voted on")
        return True, ""

    # ---------- checking ----------
    def pending(self, policy):
        with self.lock:
            done = {(r["run_id"], r["constitution_version"]) for r in self.reports}
        return [rid for rid in self.accepted_runs()
                if (rid, policy.version) not in done and (rid, policy.version) not in self.failed]

    def check(self, run_id, policy):
        runner = None
        self.busy = run_id
        try:
            runner = self.make_runner(run_id)
            rep = run_check(run_id, runner, self.gate.judge, policy, self.clock)
            if any(i["reason"].startswith("judge not reachable") for i in rep["items"]):
                return None                                  # the judge was down: try again next round
            return self._append(rep)
        except Exception as e:
            self.failed[(run_id, policy.version)] = f"{type(e).__name__}: {e}"[:200]
            return None
        finally:
            self.busy = None
            if runner is not None and hasattr(runner, "close"):
                with contextlib.suppress(Exception):
                    runner.close()

    def run_pending(self):
        """Check every accepted run that has no report under the active version. Returns the new reports."""
        policy = self.gate.current()
        if policy is None:
            return []
        out = []
        for rid in self.pending(policy):
            if self.gate.current() is not policy:          # the rules changed meanwhile: start again next round
                break
            rep = self.check(rid, policy)
            if rep:
                out.append(rep)
        return out

    def start_background(self):
        def loop():
            while not self._stop.wait(self.every):
                with contextlib.suppress(Exception):
                    self.run_pending()
        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self._stop.set()
