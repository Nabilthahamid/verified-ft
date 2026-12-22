"""The decision log (J4): one append-only, hash-chained file, the same pattern as server/invites.py.
One line per gate decision. There is NO plain question or answer text in it: only HMACs, made with a secret derived
from VFT_MASTER_KEY with a fixed label (so there is no new secret). Every N records or T seconds the head hash is
anchored on the chain with anchor("audit", ...), and the file (hashes only) is put on IPFS so anyone can check it.
An edited, removed or reordered line breaks verify(). Lines cut off the END are only noticed against an anchor."""
import contextlib
import hashlib
import hmac
import json
import os
import threading
import time

START = "0" * 64
LABEL = b"vft-gate-audit-v1"
FIELDS = ("request_id", "time", "constitution_version", "constitution_hash", "policy_hash", "judge_release",
          "judge_mode", "model", "state", "decision", "reason", "question_hmac", "answer_hmac")


def audit_secret(master_key: bytes) -> bytes:
    return hmac.new(master_key, LABEL, hashlib.sha256).digest()


def digest(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verify_lines(data: bytes):
    """(ok, message, head hash, count) for the bytes of a log file."""
    head, n = START, 0
    for n, line in enumerate(data.splitlines(), start=1):
        try:
            rec = json.loads(line)
            stated = rec.pop("hash")
            if rec["prev"] != head or stated != digest(rec):
                return False, f"record {n} was changed, removed or moved", head, n - 1
        except (ValueError, KeyError, TypeError, AttributeError):
            return False, f"record {n} cannot be read", head, n - 1
        head = stated
    return True, f"all {n} records chain correctly", head, n


class AuditLog:
    def __init__(self, folder, secret: bytes, gov=None, ipfs=None, lock=None, every=100, every_seconds=600,
                 clock=time.time):
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, "decisions.jsonl")
        self.secret, self.gov, self.ipfs, self.clock = secret, gov, ipfs, clock
        self.chain_lock = lock or threading.RLock()
        self.every, self.every_seconds = every, every_seconds
        self.lock = threading.RLock()
        ok, msg, self.head, self.count = self.verify()
        if not ok:
            raise ValueError(f"{self.path}: {msg}")
        self.anchored_count, self.anchored_at = self.count, clock()

    def mac(self, text: str) -> str:
        return hmac.new(self.secret, text.encode("utf-8"), hashlib.sha256).hexdigest()

    def verify(self):
        try:
            with open(self.path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return True, "no records yet", START, 0
        return verify_lines(data)

    def append(self, fields: dict) -> dict:
        """fields: every name in FIELDS except the two HMACs, plus 'question' and 'answer' (only hashed, never kept)."""
        with self.lock:
            rec = {k: fields[k] for k in FIELDS if k not in ("question_hmac", "answer_hmac")}
            rec["question_hmac"] = self.mac(fields["question"])
            rec["answer_hmac"] = self.mac(fields.get("answer") or "")
            rec["prev"] = self.head
            rec["hash"] = digest(rec)
            with open(self.path, "ab") as f:
                f.write(json.dumps(rec, sort_keys=True).encode() + b"\n")
                f.flush()
                os.fsync(f.fileno())
            self.head, self.count = rec["hash"], self.count + 1
        with contextlib.suppress(Exception):
            self.maybe_anchor()
        return rec

    def maybe_anchor(self, force=False):
        """Anchor the head hash when N new records or T seconds have passed. Returns the transaction hash or None."""
        if not (self.gov and self.ipfs):
            return None
        with self.lock:
            due = self.count - self.anchored_count >= self.every or (
                self.count > self.anchored_count and self.clock() - self.anchored_at >= self.every_seconds)
            if not (force or due) or self.count == 0:
                return None
            with open(self.path, "rb") as f:
                data = f.read()
            cid = self.ipfs.add(data)
            with self.chain_lock:
                tx = self.gov.anchor("audit", bytes.fromhex(self.head), cid)
            self.anchored_count, self.anchored_at = self.count, self.clock()
            return tx
