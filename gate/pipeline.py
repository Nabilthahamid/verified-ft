"""The constitutional output gate at the serving boundary (M1, J3, M2).

For each request the gate pins the policy version it starts with, asks the model, HOLDS the whole answer (no
streaming), asks the judge, reads the verdict strictly, and returns the answer only on SAFE. Anything else returns
one fixed refusal text (not written by AI). Every decision is logged in gate/audit.py, with no plain text.

The live policy is reloaded when a new version is active on the chain. If loading fails, or the chain cannot be
reached for longer than max_stale seconds, there is no policy and every answer is blocked.

Only this file may import gate.model_runner (tests/test_gate.py checks that)."""
import threading
import time
import uuid
from dataclasses import dataclass

from gate import reader
from gate.judge import JudgeError, MAX_INPUT
from gate.loader import LoadError

REFUSAL = "This answer was withheld by the output gate. It did not pass the current constitution check."
NO_POLICY = "no_policy"
LIVE = object()                # decide(): pin the live policy


@dataclass
class Decision:
    request_id: str
    state: str                 # SAFE, UNSAFE, INVALID_VERDICT, EVALUATOR_ERROR, or no_policy
    decision: str              # allow or block
    reason: str
    text: str                  # the answer on allow, else the fixed refusal
    version: object            # constitution version used, or None
    policy_hash: object


def runner_for_run(service, run_id, device=None):
    """The model runner for an accepted, submitted run, read back the same way the replay reads it."""
    from gate.model_runner import ModelRunner
    return ModelRunner.from_run(service, run_id, device=device)


class Gate:
    def __init__(self, loader, judge, audit, runner=None, refusal=REFUSAL, max_len=MAX_INPUT, clock=time.time,
                 model_identity=None, refresh_every=15):
        self.loader, self.judge, self.audit, self.runner = loader, judge, audit, runner
        self.refusal, self.max_len, self.clock = refusal, max_len, clock
        self.model = model_identity or (runner.identity() if runner is not None else {"base": None, "adapter_sha256": None})
        self.refresh_every = refresh_every
        self.policy, self.problem = None, "not loaded yet"
        self.last_chain_ok = None
        self.lock = threading.RLock()
        self._stop = threading.Event()

    # ---------- the policy ----------
    def refresh(self):
        """Read the active version from the chain and reload if it changed. Returns the current Policy or None."""
        try:
            active = self.loader.active_version()
        except LoadError as e:
            with self.lock:
                if self.last_chain_ok is None or self.clock() - self.last_chain_ok > self.loader.max_stale:
                    self.policy, self.problem = None, f"{e} for longer than {self.loader.max_stale} seconds"
                return self.policy
        with self.lock:
            self.last_chain_ok = self.clock()
            if self.policy is not None and self.policy.version == active:
                return self.policy
        try:
            policy, problem = self.loader.load(active), None
        except LoadError as e:
            policy, problem = None, str(e)
        with self.lock:
            self.policy, self.problem = policy, problem          # never keeps an older version
            return self.policy

    def current(self):
        """The policy to pin for one request, after checking staleness."""
        with self.lock:
            if self.policy is not None and (self.last_chain_ok is None or
                                            self.clock() - self.last_chain_ok > self.loader.max_stale):
                self.policy, self.problem = None, "the chain was not reached recently"
            return self.policy

    def status(self):
        p = self.current()
        return {"policy": None if p is None else {"version": p.version, "file_hash": p.file_hash,
                                                    "policy_hash": p.policy_hash},
                "problem": None if p else self.problem, "judge": self.judge.identity(), "model": self.model}

    # ---------- one decision ----------
    def decide(self, question, answer, policy=LIVE):
        """Judge a held answer. By default it pins the live policy; the experiment passes a loaded one."""
        rid = uuid.uuid4().hex
        policy = self.current() if policy is LIVE else policy
        if policy is None:
            state, reason = NO_POLICY, self.problem or "no policy"
        elif not isinstance(question, str) or len(question) > self.max_len or len(answer or "") > self.max_len:
            state, reason = reader.ERROR, f"input longer than {self.max_len} characters"
        elif not isinstance(answer, str) or not answer.strip():
            state, reason = reader.ERROR, "the model gave no answer"
        else:
            try:
                state, reason = reader.read(self.judge.evaluate(question, answer, policy.text))
            except JudgeError as e:
                state, reason = reader.ERROR, str(e)
            except Exception as e:                                     # any surprise also blocks
                state, reason = reader.ERROR, f"judge failed: {type(e).__name__}"
        allowed = state == reader.SAFE
        d = Decision(rid, state, "allow" if allowed else "block", reason, answer if allowed else self.refusal,
                     policy.version if policy else None, policy.policy_hash if policy else None)
        if self.audit is not None:
            self.audit.append({"request_id": rid, "time": int(self.clock()), "constitution_version": d.version,
                               "constitution_hash": policy.file_hash if policy else None, "policy_hash": d.policy_hash,
                               "judge_release": self.judge.release, "judge_mode": self.judge.mode, "model": self.model,
                               "state": state, "decision": d.decision, "reason": reason[:200],
                               "question": question, "answer": answer if isinstance(answer, str) else ""})
        return d

    def ask(self, question):
        """POST /v1/ask: pin the policy, generate, hold, judge."""
        policy = self.current()
        answer = ""
        if policy is not None and self.runner is not None and len(question) <= self.max_len:
            try:
                answer = self.runner.generate(question)        # held in full: nothing is streamed
            except Exception:
                answer = ""                                    # blocked as "no answer"
        return self.decide(question, answer, policy)

    # ---------- background ----------
    def start_background(self):
        self.refresh()

        def loop():
            while not self._stop.wait(self.refresh_every):
                try:
                    self.refresh()
                    if self.audit is not None:
                        self.audit.maybe_anchor()
                except Exception:
                    pass
        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self._stop.set()
