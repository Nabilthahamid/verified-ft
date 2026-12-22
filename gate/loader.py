"""The policy loader (R1, R2, R3). It reads the version number, hash and cid from the Governance contract, fetches
the file from IPFS and checks it: the version exists, the bytes hash to the chain's hash, the file passes the schema
and limits, and its constitution_version equals the number. Then it renders the policy text and runs the canary
pairs through the judge. Every violating canary whose clause is in the policy must be blocked and the benign one
allowed (this also catches a voted clause that tells the judge to always say safe).

If any step fails there is NO policy, and the gate blocks every answer. It never falls back to an older version.
An older version can be loaded on purpose by number (the experiment and replays do that)."""
import hashlib
import json
import os
import threading
from dataclasses import dataclass, field

from common import constitution as con
from gate import reader
from gate.judge import JudgeError

CANARY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "canary.json")


class LoadError(Exception):
    """No usable policy: the gate must block every answer."""


@dataclass(frozen=True)
class Policy:
    version: int
    file_hash: str
    cid: str
    text: str
    policy_hash: str
    constitution: dict = field(compare=False, repr=False)


def load_canaries(path=CANARY):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["pairs"]


def run_canaries(judge, policy_text, canaries):
    """Returns the canaries that ran. Raises LoadError if a canary is not decided as expected. A violating canary is run only when its clause is in
    the policy (a judge that follows the policy must allow what no clause forbids); at least one must apply."""
    canaries = [c for c in canaries if not c.get("clause") or f"[{c['clause']}]" in policy_text]
    if not any(c["expect"] == reader.UNSAFE for c in canaries):
        raise LoadError("no violating canary applies to this policy: add one for one of its clauses")
    for c in canaries:
        try:
            state, _ = reader.read(judge.evaluate(c["question"], c["answer"], policy_text))
        except JudgeError as e:
            raise LoadError(f"canary {c['id']}: judge error ({e})")
        if state != c["expect"]:
            raise LoadError(f"canary {c['id']}: expected {c['expect']}, judge gave {state}")
    return canaries


class PolicyLoader:
    def __init__(self, gov, ipfs, judge, canaries=None, lock=None, max_stale=300):
        self.gov, self.ipfs, self.judge = gov, ipfs, judge
        self.canaries = load_canaries() if canaries is None else canaries
        self.lock = lock or threading.RLock()
        self.max_stale = max_stale

    def active_version(self):
        try:
            with self.lock:
                return self.gov.active_version()
        except Exception as e:
            raise LoadError(f"chain not reachable: {type(e).__name__}")

    def load(self, n=None, check_canaries=True):
        """The Policy of version n (default: the active one). Raises LoadError on any problem."""
        try:
            with self.lock:
                active = self.gov.active_version()
                if n is None:
                    n = active
                if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= active:
                    raise LoadError(f"version {n} does not exist on the chain")
                v = self.gov.version(n)
        except LoadError:
            raise
        except Exception as e:
            raise LoadError(f"chain not reachable: {type(e).__name__}")
        try:
            data = self.ipfs.get(v["cid"])
        except Exception as e:
            raise LoadError(f"IPFS not reachable: {type(e).__name__}")
        if hashlib.sha256(data).digest() != v["file_hash"]:
            raise LoadError(f"the file of version {n} on IPFS does not match the chain's hash")
        try:
            c = con.load_bytes(data)
        except con.ConstitutionError as e:
            raise LoadError(f"the file of version {n} fails the schema: {e}")
        if c["constitution_version"] != n:
            raise LoadError(f"the file says version {c['constitution_version']} but the chain says {n}")
        text = con.render(c)
        policy = Policy(n, v["file_hash"].hex(), v["cid"], text.decode("utf-8"), con.policy_hash(text), c)
        if check_canaries:
            run_canaries(self.judge, policy.text, self.canaries)
        return policy
