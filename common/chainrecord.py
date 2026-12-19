"""The record of every run, kept in the RunRecord smart contract (chain/RunRecord.sol).
Entries can only be added. Each entry's small JSON payload goes to IPFS; the chain holds its hash and CID.
Only the server account may write. Anyone with read access to the chain can verify a run with verify()."""
import hashlib, hmac, json, os
from web3 import Web3

KINDS = {"started": 1, "locked": 2, "rows_picked": 3, "seed_made": 4, "log_piece": 5, "checkpoint": 6, "finished": 7,
         "submitted": 8, "verdict": 9, "checker_failed": 10, "closed": 11, "deleted": 12,
         "superseded": 13, "expired": 14}         # 6 (checkpoint) is no longer written; the numbers match the contract
NAMES = {v: k for k, v in KINDS.items()}
BUILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "chain", "build", "RunRecord.json")


def canonical(payload: dict) -> bytes:
    """The exact bytes of a payload: the same bytes are hashed and stored on IPFS."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def payload_hash(payload_bytes: bytes) -> bytes:
    return hashlib.sha256(payload_bytes).digest()


def owner_id(token: str) -> bytes:
    """A user is known on the chain only by the hash of a secret token."""
    return hashlib.sha256(token.encode()).digest()


def pseudonym(server_key: bytes, token: str) -> bytes:
    """How the server names a user on the chain: without the server's key, a token cannot be matched to its runs."""
    return hmac.new(server_key, b"vft-owner|" + token.encode(), hashlib.sha256).digest()


def run_id_bytes(run_id: str) -> bytes:
    return hashlib.sha256(run_id.encode()).digest()


class ChainRecord:
    def __init__(self, w3: Web3, contract, sender: str):
        self.w3, self.c, self.sender = w3, contract, sender

    @classmethod
    def deploy(cls, w3: Web3, sender: str):
        with open(BUILD) as f:
            b = json.load(f)
        tx = w3.eth.contract(abi=b["abi"], bytecode=b["bytecode"]).constructor().transact({"from": sender})
        addr = w3.eth.wait_for_transaction_receipt(tx)["contractAddress"]
        return cls(w3, w3.eth.contract(address=addr, abi=b["abi"]), sender)

    @classmethod
    def attach(cls, w3: Web3, address: str, sender: str):
        with open(BUILD) as f:
            b = json.load(f)
        return cls(w3, w3.eth.contract(address=Web3.to_checksum_address(address), abi=b["abi"]), sender)

    def _send(self, fn):
        self.w3.eth.wait_for_transaction_receipt(fn.transact({"from": self.sender}))

    def add_user(self, owner: bytes):
        self._send(self.c.functions.addUser(owner))

    def start(self, run_id: str, owner: bytes, pay_hash: bytes, cid: str):
        self._send(self.c.functions.start(run_id_bytes(run_id), owner, pay_hash, cid))

    def append(self, run_id: str, kind: str, pay_hash: bytes, cid: str):
        self._send(self.c.functions.append(run_id_bytes(run_id), KINDS[kind], pay_hash, cid))

    def state(self, run_id: str):
        """(last kind name or None, number of entries)"""
        _owner, _head, seq, kind, _touched = self.c.functions.runs(run_id_bytes(run_id)).call()
        return (NAMES.get(kind), seq)

    def info(self, run_hash: bytes):
        """For the clean-up: owner, last kind and the time of the last entry, by the run's hash."""
        owner, _head, _seq, kind, touched = self.c.functions.runs(run_hash).call()
        return {"owner": bytes(owner), "kind": NAMES.get(kind), "touched": touched}

    def candidate(self, owner: bytes):
        return bytes(self.c.functions.candidate(owner).call())

    def open_run(self, owner: bytes):
        return self.c.functions.openRun(owner).call()

    def runs_of(self, owner: bytes):
        return self.c.functions.runsOf(owner).call()

    def entries(self, run_id: str):
        """All entries of a run, read from the chain's event log, oldest first."""
        logs = self.c.events.Entry.get_logs(from_block=0, argument_filters={"runId": run_id_bytes(run_id)})
        return [{"seq": e.args.seq, "kind": NAMES[e.args.kind], "payload_hash": bytes(e.args.payloadHash),
                 "cid": e.args.cid, "head": bytes(e.args.head)} for e in logs]

    def entries_of_kind(self, kind: str):
        """Every entry of one kind across all runs, oldest first: [{"run_hash", "payload_hash", "cid"}]."""
        return [{"run_hash": bytes(e.args.runId), "payload_hash": bytes(e.args.payloadHash), "cid": e.args.cid}
                for e in self.c.events.Entry.get_logs(from_block=0) if e.args.kind == KINDS[kind]]

    def verify(self, run_id: str, entries=None):
        """Rebuild the hash chain from the entries and compare with the head and count the contract holds.
        `entries` defaults to the chain's own events; pass a copy kept elsewhere to test that copy."""
        entries = self.entries(run_id) if entries is None else entries
        rid, head = run_id_bytes(run_id), bytes(32)
        for i, e in enumerate(entries, start=1):
            if e["seq"] != i:
                return False, f"entry {i} is missing or out of order"
            head = Web3.keccak(head + rid + i.to_bytes(8, "big") + bytes([KINDS[e["kind"]]]) + e["payload_hash"])
            if head != e["head"]:
                return False, f"entry {i} was changed"
        _owner, want_head, want_seq, _kind, _touched = self.c.functions.runs(rid).call()
        if len(entries) != want_seq:
            return False, f"the chain has {want_seq} entries but this copy has {len(entries)}"
        if bytes(want_head) != head:
            return False, "the last hash does not match the chain"
        return True, f"all {len(entries)} entries match the chain"
