"""The Governance contract (chain/Governance.sol) from Python: deploy, attach, sign, relay, read.

Teams sign with their own key (sign_propose, sign_vote, sign_withdraw). Anyone may relay a signed message: the relay
pays gas but cannot forge or change a message. A contract cannot know its own transaction hash, so history() reads
the transaction hashes from the event logs."""
import json
import os

from eth_abi import encode
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

BUILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "chain", "build", "Governance.json")
STATUS = {0: "none", 1: "proposed", 2: "withdrawn", 3: "rejected", 4: "approved", 5: "activated"}
STAGES = {0: "none", 1: "discussion", 2: "voting", 3: "voting_ended", 4: "withdrawn", 5: "rejected",
          6: "approved_waiting", 7: "approved_ready", 8: "activated"}
TAGS = {k: Web3.keccak(text=f"V-AIS/governance/{k}") for k in ("propose", "vote", "withdraw")}
ANCHOR_KINDS = ("audit", "experiment", "certificate", "checks", "caucuses", "ballots", "suite", "selection")
EVENTS = ("VersionActivated", "Proposed", "Voted", "Withdrawn", "Finished", "Anchored")


def kind_bytes(kind: str) -> bytes:
    return kind.encode().ljust(32, b"\0")


def _build():
    with open(BUILD) as f:
        return json.load(f)


# ---------- the digests, the same as the contract's ----------
def propose_digest(contract, chain_id, team, team_nonce, base_version, file_hash, cid):
    return Web3.keccak(encode(["bytes32", "address", "uint256", "address", "uint256", "uint64", "bytes32", "bytes32"],
                              [TAGS["propose"], contract, chain_id, team, team_nonce, base_version, file_hash,
                               Web3.keccak(text=cid)]))


def vote_digest(contract, chain_id, team, proposal_id, yes, file_hash):
    return Web3.keccak(encode(["bytes32", "address", "uint256", "address", "uint256", "bool", "bytes32"],
                              [TAGS["vote"], contract, chain_id, team, proposal_id, yes, file_hash]))


def withdraw_digest(contract, chain_id, team, team_nonce, proposal_id):
    return Web3.keccak(encode(["bytes32", "address", "uint256", "address", "uint256", "uint256"],
                              [TAGS["withdraw"], contract, chain_id, team, team_nonce, proposal_id]))


def sign_digest(private_key, digest: bytes) -> bytes:
    """A personal_sign signature (65 bytes, v = 27 or 28) over the 32-byte digest."""
    return bytes(Account.sign_message(encode_defunct(primitive=digest), private_key).signature)


def sign_propose(key, contract, chain_id, team_nonce, base_version, file_hash, cid):
    team = Account.from_key(key).address
    return sign_digest(key, propose_digest(contract, chain_id, team, team_nonce, base_version, file_hash, cid))


def sign_vote(key, contract, chain_id, proposal_id, yes, file_hash):
    team = Account.from_key(key).address
    return sign_digest(key, vote_digest(contract, chain_id, team, proposal_id, yes, file_hash))


def sign_withdraw(key, contract, chain_id, team_nonce, proposal_id):
    team = Account.from_key(key).address
    return sign_digest(key, withdraw_digest(contract, chain_id, team, team_nonce, proposal_id))


class GovRecord:
    def __init__(self, w3: Web3, contract, sender: str):
        self.w3, self.c, self.sender = w3, contract, sender

    @property
    def address(self):
        return self.c.address

    @property
    def chain_id(self):
        return self.w3.eth.chain_id

    @classmethod
    def deploy(cls, w3, sender, teams, v1_hash: bytes, v1_cid: str, discussion, voting, delay, unanimous=False):
        b = _build()
        tx = w3.eth.contract(abi=b["abi"], bytecode=b["bytecode"]).constructor(
            [Web3.to_checksum_address(t) for t in teams], v1_hash, v1_cid, discussion, voting, delay, unanimous).transact({"from": sender})
        addr = w3.eth.wait_for_transaction_receipt(tx)["contractAddress"]
        return cls(w3, w3.eth.contract(address=addr, abi=b["abi"]), sender)

    @classmethod
    def attach(cls, w3, address, sender):
        return cls(w3, w3.eth.contract(address=Web3.to_checksum_address(address), abi=_build()["abi"]), sender)

    def _send(self, fn, sender=None):
        """Send and wait. Returns the transaction hash (hex). A refused call raises."""
        tx = fn.transact({"from": sender or self.sender})
        receipt = self.w3.eth.wait_for_transaction_receipt(tx)
        if receipt["status"] != 1:
            raise RuntimeError("the transaction failed")
        return Web3.to_hex(tx)

    # ---------- relay: anyone may send these ----------
    def propose(self, base_version, file_hash, cid, team, sig, sender=None):
        return self._send(self.c.functions.propose(base_version, file_hash, cid, Web3.to_checksum_address(team), sig), sender)

    def vote(self, proposal_id, yes, team, sig, sender=None):
        return self._send(self.c.functions.vote(proposal_id, yes, Web3.to_checksum_address(team), sig), sender)

    def withdraw(self, proposal_id, team, sig, sender=None):
        return self._send(self.c.functions.withdraw(proposal_id, Web3.to_checksum_address(team), sig), sender)

    def finish(self, proposal_id, sender=None):
        return self._send(self.c.functions.finish(proposal_id), sender)

    def activate(self, proposal_id, sender=None):
        return self._send(self.c.functions.activate(proposal_id), sender)

    def anchor(self, kind: str, hash32: bytes, cid: str, sender=None):
        if kind not in ANCHOR_KINDS:
            raise ValueError(f"anchor kind must be one of {ANCHOR_KINDS}")
        return self._send(self.c.functions.anchor(kind_bytes(kind), hash32, cid), sender)

    # ---------- views ----------
    def active_version(self):
        return self.c.functions.activeVersion().call()

    def version(self, n):
        h, cid, pid, at = self.c.functions.getVersion(n).call()
        return {"version": n, "file_hash": bytes(h), "cid": cid, "proposal_id": pid, "effective_at": at}

    def proposal(self, pid):
        p = self.c.functions.getProposal(pid).call()
        keys = ("proposer", "base_version", "file_hash", "cid", "created_at", "voting_starts", "voting_ends",
                "approved_at", "yes", "no", "status")
        out = dict(zip(keys, p))
        out["file_hash"], out["status"], out["id"] = bytes(out["file_hash"]), STATUS[out["status"]], pid
        return out

    def stage(self, pid):
        return STAGES[self.c.functions.stage(pid).call()]

    def proposal_count(self):
        return self.c.functions.proposalCount().call()

    def open_proposal(self):
        return self.c.functions.openProposal().call()

    def teams(self):
        return list(self.c.functions.teams().call())

    def nonce(self, team):
        return self.c.functions.nonce(Web3.to_checksum_address(team)).call()

    def vote_of(self, pid, team):
        return {0: None, 1: "yes", 2: "no"}[self.c.functions.voteOf(pid, Web3.to_checksum_address(team)).call()]

    def server(self):
        return self.c.functions.server().call()

    def settings(self):
        f = self.c.functions
        return {"discussion_seconds": f.discussionSeconds().call(), "voting_seconds": f.votingSeconds().call(),
                "activation_delay": f.activationDelay().call(), "team_count": f.teamCount().call(),
                "unanimous": f.unanimous().call()}

    def now(self):
        return self.w3.eth.get_block("latest")["timestamp"]

    # ---------- history, from the event logs ----------
    def history(self, name=None, **filters):
        """Every event (or those of one name), oldest first, with its transaction hash and block."""
        out = []
        for ev in ([name] if name else EVENTS):
            for e in getattr(self.c.events, ev).get_logs(from_block=0, argument_filters=filters or None):
                args = {k: (bytes(v).hex() if isinstance(v, (bytes, bytearray)) else v) for k, v in e.args.items()}
                out.append({"event": ev, "args": args, "tx": Web3.to_hex(e.transactionHash), "block": e.blockNumber,
                            "log_index": e.logIndex})
        return sorted(out, key=lambda x: (x["block"], x["log_index"]))

    def anchors(self, kind=None):
        found = self.history("Anchored")
        for a in found:
            a["kind"] = bytes.fromhex(a["args"]["kind"]).rstrip(b"\0").decode(errors="replace")
        return [a for a in found if kind is None or a["kind"] == kind]


def advance(w3, seconds):
    """Move the chain's clock forward (tests and the experiment only): eth-tester and Anvil both supported."""
    tester = getattr(w3.provider, "ethereum_tester", None)
    if tester is not None:
        tester.time_travel(w3.eth.get_block("latest")["timestamp"] + int(seconds))
        tester.mine_blocks(1)
    else:
        w3.provider.make_request("evm_increaseTime", [int(seconds)])
        w3.provider.make_request("evm_mine", [])
