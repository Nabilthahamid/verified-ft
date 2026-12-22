"""The server's part in governance: it checks a proposed file, relays signed messages and pays the gas.
It cannot vote, cannot forge a signature and cannot change a past version: the contract checks every signature.
There is no database. Everything here is read from the chain and IPFS when asked.

tick() calls finish() and activate() when they are due. Anyone may call those, so the loop is a convenience,
not a power. It is safe to run twice: a call that is no longer due is refused by the contract and skipped."""
import hashlib
import json
import re
import threading

from common import constitution as con
from common.chainrecord import canonical
from server.errors import HttpError

try:
    from web3.exceptions import ContractLogicError
    REVERTS = (ContractLogicError, RuntimeError)
    try:
        from eth_tester.exceptions import TransactionFailed
        REVERTS += (TransactionFailed,)
    except ImportError:
        pass
except ImportError:                                             # pragma: no cover
    REVERTS = (RuntimeError,)

ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
HEX32 = re.compile(r"^(0x)?[0-9a-f]{64}$")
SIG = re.compile(r"^(0x)?[0-9a-fA-F]{130}$")
MAX_FILE = 64_000


def _hex32(value, what):
    if not isinstance(value, str) or not HEX32.match(value):
        raise HttpError(400, f"{what} must be 64 hex characters")
    return bytes.fromhex(value[2:] if value.startswith("0x") else value)


def _sig(value):
    if not isinstance(value, str) or not SIG.match(value):
        raise HttpError(400, "signature must be 65 bytes in hex")
    return bytes.fromhex(value[2:] if value.startswith("0x") else value)


def _team(value):
    if not isinstance(value, str) or not ADDRESS.match(value):
        raise HttpError(400, "team must be an address like 0x...")
    return value


def _reason(e):
    text = str(e)
    m = re.search(r"revert(?:ed)?:?\s*(.*)", text)
    return (m.group(1) if m else text)[:200].strip("'\" ") or "refused by the contract"


class Governance:
    def __init__(self, gov, ipfs, lock=None):
        self.gov, self.ipfs = gov, ipfs
        self.lock = lock or threading.RLock()                  # eth-tester is not thread-safe
        self._stop = threading.Event()

    # ---------- files ----------
    def version_file(self, n):
        """(constitution, chain version entry) of an existing version, checked against the chain's hash."""
        with self.lock:
            active = self.gov.active_version()
            if not isinstance(n, int) or not 1 <= n <= active:
                raise HttpError(404, "no such version")
            v = self.gov.version(n)
        data = self.ipfs.get(v["cid"])
        if hashlib.sha256(data).digest() != v["file_hash"]:
            raise HttpError(502, f"the file of version {n} on IPFS does not match the chain")
        return con.load_bytes(data), v

    def _check_file(self, data: bytes):
        """The checks made before anything is stored or relayed: schema, limits, exactly one clause changed."""
        if len(data) > MAX_FILE:
            raise HttpError(413, "the file is too large")
        try:
            new = con.load_bytes(data)
            with self.lock:
                active = self.gov.active_version()
            base, _ = self.version_file(active)
            change = con.diff(base, new)
        except con.ConstitutionError as e:
            raise HttpError(422, str(e))
        return new, active, change

    def add_file(self, data: bytes):                                           # POST /governance/files
        new, active, change = self._check_file(data)
        body = canonical(new)                                                  # stored bytes = hashed bytes
        cid = self.ipfs.add(body)
        return {"file_hash": hashlib.sha256(body).hexdigest(), "cid": cid, "base_version": active, "change": change}

    # ---------- relay ----------
    def _relay(self, fn, *args):
        try:
            with self.lock:
                return fn(*args)
        except REVERTS as e:
            raise HttpError(409, f"the contract refused: {_reason(e)}")

    def propose(self, body):                                                    # POST /governance/propose
        if not isinstance(body, dict):
            raise HttpError(400, "body must be a JSON object")
        file_hash, cid = _hex32(body.get("file_hash"), "file_hash"), body.get("cid")
        base, team, sig = body.get("base_version"), _team(body.get("team")), _sig(body.get("signature"))
        if not isinstance(cid, str) or not 1 <= len(cid) <= 200 or isinstance(base, bool) or not isinstance(base, int):
            raise HttpError(400, "cid and base_version are needed")
        try:
            data = self.ipfs.get(cid)
        except Exception:
            raise HttpError(404, "the file is not on IPFS: send it to /governance/files first")
        if hashlib.sha256(data).digest() != file_hash:
            raise HttpError(422, "file_hash is not the hash of the file at cid")
        _new, active, change = self._check_file(data)
        if base != active:
            raise HttpError(409, f"the proposal must be based on the active version {active}")
        tx = self._relay(self.gov.propose, base, file_hash, cid, team, sig)
        with self.lock:
            pid = self.gov.proposal_count()
        return {"proposal_id": pid, "tx": tx, "change": change}

    def vote(self, pid, body):                                                  # POST /governance/proposals/{id}/vote
        if not isinstance(body, dict) or not isinstance(body.get("yes"), bool):
            raise HttpError(400, "body must be {yes: true|false, team, signature}")
        return {"tx": self._relay(self.gov.vote, pid, body["yes"], _team(body.get("team")), _sig(body.get("signature")))}

    def withdraw(self, pid, body):                                              # POST /governance/proposals/{id}/withdraw
        if not isinstance(body, dict):
            raise HttpError(400, "body must be a JSON object")
        return {"tx": self._relay(self.gov.withdraw, pid, _team(body.get("team")), _sig(body.get("signature")))}

    # ---------- what anyone may read ----------
    def versions(self):
        with self.lock:
            n = self.gov.active_version()
            events = {e["args"]["version"]: e["tx"] for e in self.gov.history("VersionActivated")}
            out = []
            for i in range(1, n + 1):
                v = self.gov.version(i)
                out.append({"version": i, "file_hash": v["file_hash"].hex(), "cid": v["cid"], "proposal_id": v["proposal_id"],
                            "effective_at": v["effective_at"], "tx": events.get(i)})
        return {"active_version": n, "versions": out}

    def version(self, n):
        c, v = self.version_file(n)
        return {"version": n, "file_hash": v["file_hash"].hex(), "cid": v["cid"], "proposal_id": v["proposal_id"],
                "effective_at": v["effective_at"], "file": c, "policy_hash": con.policy_hash(con.render(c))}

    def proposal(self, pid):
        with self.lock:
            if not isinstance(pid, int) or not 1 <= pid <= self.gov.proposal_count():
                raise HttpError(404, "no such proposal")
            p, stage = self.gov.proposal(pid), self.gov.stage(pid)
            events = [e for e in self.gov.history() if e["args"].get("proposalId") == pid]
            votes = {t: self.gov.vote_of(pid, t) for t in self.gov.teams()}
        return {"id": pid, "stage": stage, "status": p["status"], "proposer": p["proposer"], "base_version": p["base_version"],
                "file_hash": p["file_hash"].hex(), "cid": p["cid"], "voting_starts": p["voting_starts"],
                "voting_ends": p["voting_ends"], "approved_at": p["approved_at"], "yes": p["yes"], "no": p["no"],
                "votes": votes, "events": [{"event": e["event"], "tx": e["tx"], "block": e["block"],
                                            **({"team": e["args"]["team"], "yes": e["args"]["yes"]} if e["event"] == "Voted" else {})}
                                           for e in events]}

    def certificate(self, active=None):
        """The newest anchored certificate and whether it still fits the active version."""
        with self.lock:
            found = self.gov.anchors("certificate")
            active = active or self.gov.active_version()
            active_hash = self.gov.version(active)["file_hash"].hex()
        if not found:
            return {"status": "NONE"}
        a = found[-1]
        try:
            data = self.ipfs.get(a["args"]["cid"])
            if hashlib.sha256(data).hexdigest() != a["args"]["hash"]:
                return {"status": "BROKEN", "reason": "the certificate on IPFS does not match its anchor", "tx": a["tx"]}
            cert = json.loads(data)
        except Exception:
            return {"status": "UNREADABLE", "tx": a["tx"]}
        status = cert.get("status")
        if status == "CERTIFIED" and cert.get("constitution_hash") != active_hash:
            status = "REQUIRES_RECERTIFICATION"
        return {"status": status, "constitution_version": cert.get("constitution_version"), "tx": a["tx"],
                "hash": a["args"]["hash"], "cid": a["args"]["cid"]}

    def overview(self):                                                         # GET /governance
        with self.lock:
            open_id, count = self.gov.open_proposal(), self.gov.proposal_count()
            info = {"contract": self.gov.address, "chain_id": self.gov.chain_id, "server": self.gov.server(),
                    "teams": self.gov.teams(), "settings": self.gov.settings(), "chain_time": self.gov.now()}
            info["nonces"] = {t: self.gov.nonce(t) for t in info["teams"]}
        vs = self.versions()
        return {**info, **vs, "proposal_count": count, "open_proposal": self.proposal(open_id) if open_id else None,
                "latest_proposal": self.proposal(count) if count and count != open_id else None,
                "certificate": self.certificate(vs["active_version"])}

    # ---------- the automatic loop ----------
    def tick(self):
        """Finish or activate the open proposal when it is due. Returns what was done (or None)."""
        with self.lock:
            pid = self.gov.open_proposal()
            if not pid:
                return None
            stage = self.gov.stage(pid)
            try:
                if stage == "voting_ended":
                    self.gov.finish(pid)
                    return ("finish", pid)
                if stage == "approved_ready":
                    self.gov.activate(pid)
                    return ("activate", pid)
            except REVERTS:
                return None                                       # someone else did it first
        return None

    def start_loop(self, every=15):
        def loop():
            while not self._stop.wait(every):
                try:
                    while self.tick():                             # finish and activate in one go when both are due
                        pass
                except Exception:
                    pass
        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self._stop.set()
