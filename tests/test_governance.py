"""The Governance contract on an in-memory chain (eth-tester): signed proposals and votes, the vote table, the
time windows, replay protection and the server's single power (anchor). Run:  python -m unittest tests.test_governance -v"""
import hashlib, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from eth_account import Account
from web3 import Web3, EthereumTesterProvider
from web3.exceptions import ContractLogicError
from eth_tester.exceptions import TransactionFailed
from common import govrecord as gr
from common.govrecord import GovRecord, advance

REVERT = (ContractLogicError, TransactionFailed, RuntimeError)
DISC, VOTE, DELAY = 10, 10, 5
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def h(text):
    return hashlib.sha256(text.encode()).digest()


def chain(teams=3, delay=DELAY):
    w3 = Web3(EthereumTesterProvider())
    keys = [Account.create() for _ in range(teams)]
    g = GovRecord.deploy(w3, w3.eth.accounts[0], [k.address for k in keys], h("v1"), "cid-v1", DISC, VOTE, delay)
    return w3, g, keys


class Helpers:
    def propose(self, g, key, file="v2", base=None, sender=None):
        base = g.active_version() if base is None else base
        sig = gr.sign_propose(key.key, g.address, g.chain_id, g.nonce(key.address), base, h(file), f"cid-{file}")
        g.propose(base, h(file), f"cid-{file}", key.address, sig, sender=sender)
        return g.proposal_count()

    def vote(self, g, key, pid, yes=True, sender=None):
        p = g.proposal(pid)
        g.vote(pid, yes, key.address, gr.sign_vote(key.key, g.address, g.chain_id, pid, yes, p["file_hash"]), sender=sender)

    def to_voting(self, w3):
        advance(w3, DISC + 1)

    def to_end(self, w3):
        advance(w3, VOTE + 1)


class Happy(unittest.TestCase, Helpers):
    def test_genesis(self):
        w3, g, keys = chain()
        self.assertEqual(g.active_version(), 1)
        self.assertEqual(g.version(1)["file_hash"], h("v1"))
        self.assertEqual(g.teams(), [k.address for k in keys])
        self.assertEqual(g.server(), w3.eth.accounts[0])
        self.assertEqual(g.open_proposal(), 0)
        self.assertEqual(g.history()[0]["event"], "VersionActivated")

    def test_a_full_amendment(self):
        w3, g, keys = chain()
        pid = self.propose(g, keys[0])
        self.assertEqual(g.stage(pid), "discussion")
        self.to_voting(w3)
        self.assertEqual(g.stage(pid), "voting")
        for k in keys[:2]:
            self.vote(g, k, pid)
        self.assertEqual(g.vote_of(pid, keys[0].address), "yes")
        self.assertIsNone(g.vote_of(pid, keys[2].address))
        self.to_end(w3)
        self.assertEqual(g.stage(pid), "voting_ended")
        g.finish(pid)
        self.assertEqual(g.stage(pid), "approved_waiting")
        with self.assertRaises(REVERT):
            g.activate(pid)                                   # the delay has not passed
        advance(w3, DELAY + 1)
        self.assertEqual(g.stage(pid), "approved_ready")
        g.activate(pid)
        self.assertEqual(g.stage(pid), "activated")
        self.assertEqual(g.active_version(), 2)
        v2 = g.version(2)
        self.assertEqual((v2["file_hash"], v2["cid"], v2["proposal_id"]), (h("v2"), "cid-v2", pid))
        self.assertEqual(g.open_proposal(), 0)
        events = [e["event"] for e in g.history()]
        self.assertEqual(events, ["VersionActivated", "Proposed", "Voted", "Voted", "Finished", "VersionActivated"])
        self.assertTrue(all(e["tx"].startswith("0x") and len(e["tx"]) == 66 for e in g.history()))

    def test_relay_by_any_account_works(self):
        w3, g, keys = chain()
        stranger = w3.eth.accounts[5]
        pid = self.propose(g, keys[0], sender=stranger)
        self.to_voting(w3)
        self.vote(g, keys[1], pid, sender=stranger)
        self.vote(g, keys[2], pid, sender=w3.eth.accounts[6])
        self.to_end(w3)
        g.finish(pid, sender=stranger)
        advance(w3, DELAY + 1)
        g.activate(pid, sender=stranger)
        self.assertEqual(g.active_version(), 2)

    def test_withdraw_by_proposer_frees_the_slot(self):
        w3, g, keys = chain()
        pid = self.propose(g, keys[0])
        g.withdraw(pid, keys[0].address, gr.sign_withdraw(keys[0].key, g.address, g.chain_id, g.nonce(keys[0].address), pid))
        self.assertEqual(g.stage(pid), "withdrawn")
        self.assertEqual(g.open_proposal(), 0)
        self.assertEqual(self.propose(g, keys[1], "v2b"), 2)

    def test_a_second_amendment_builds_on_the_first(self):
        w3, g, keys = chain()
        for n, f in ((1, "v2"), (2, "v3")):
            pid = self.propose(g, keys[0], f)
            self.to_voting(w3)
            for k in keys:
                self.vote(g, k, pid)
            self.to_end(w3); g.finish(pid); advance(w3, DELAY + 1); g.activate(pid)
            self.assertEqual(g.active_version(), n + 1)
        self.assertEqual(g.version(1)["file_hash"], h("v1"))
        self.assertEqual(g.version(2)["file_hash"], h("v2"))


class Refused(unittest.TestCase, Helpers):
    def setUp(self):
        self.w3, self.g, self.keys = chain()

    def test_non_team_signer(self):
        outsider = Account.create()
        sig = gr.sign_propose(outsider.key, self.g.address, self.g.chain_id, 0, 1, h("x"), "cid-x")
        with self.assertRaises(REVERT):
            self.g.propose(1, h("x"), "cid-x", outsider.address, sig)
        # an outsider's signature claimed for a team
        with self.assertRaises(REVERT):
            self.g.propose(1, h("x"), "cid-x", self.keys[0].address, sig)

    def test_signature_for_another_contract_or_chain(self):
        k = self.keys[0]
        g2 = GovRecord.deploy(self.w3, self.w3.eth.accounts[0], [x.address for x in self.keys], h("v1"), "cid-v1",
                              DISC, VOTE, DELAY)
        self.assertNotEqual(g2.address, self.g.address)
        g2.propose(1, h("x"), "cid-x", k.address,                    # the signature is good on the contract it names
                   gr.sign_propose(k.key, g2.address, self.g.chain_id, 0, 1, h("x"), "cid-x"))
        other_contract = gr.sign_propose(k.key, g2.address, self.g.chain_id, 0, 1, h("x"), "cid-x")
        with self.assertRaises(REVERT):
            self.g.propose(1, h("x"), "cid-x", k.address, other_contract)
        other_chain = gr.sign_propose(k.key, self.g.address, self.g.chain_id + 1, 0, 1, h("x"), "cid-x")
        with self.assertRaises(REVERT):
            self.g.propose(1, h("x"), "cid-x", k.address, other_chain)

    def test_replayed_propose(self):
        k = self.keys[0]
        sig = gr.sign_propose(k.key, self.g.address, self.g.chain_id, 0, 1, h("x"), "cid-x")
        self.g.propose(1, h("x"), "cid-x", k.address, sig)
        self.g.withdraw(1, k.address, gr.sign_withdraw(k.key, self.g.address, self.g.chain_id, 1, 1))
        with self.assertRaises(REVERT):                       # same signature after the proposal ended: nonce moved on
            self.g.propose(1, h("x"), "cid-x", k.address, sig)

    def test_replayed_withdraw(self):
        k = self.keys[0]
        pid = self.propose(self.g, k)
        sig = gr.sign_withdraw(k.key, self.g.address, self.g.chain_id, 1, pid)
        self.g.withdraw(pid, k.address, sig)
        with self.assertRaises(REVERT):
            self.g.withdraw(pid, k.address, sig)

    def test_changed_message_with_a_good_signature(self):
        k = self.keys[0]
        sig = gr.sign_propose(k.key, self.g.address, self.g.chain_id, 0, 1, h("x"), "cid-x")
        with self.assertRaises(REVERT):
            self.g.propose(1, h("y"), "cid-x", k.address, sig)       # the relay changed the file
        with self.assertRaises(REVERT):
            self.g.propose(1, h("x"), "cid-other", k.address, sig)

    def test_proposal_on_an_old_version(self):
        with self.assertRaises(REVERT):
            self.propose(self.g, self.keys[0], base=2)
        with self.assertRaises(REVERT):
            self.propose(self.g, self.keys[0], base=0)

    def test_second_proposal_while_one_is_open(self):
        pid = self.propose(self.g, self.keys[0])
        with self.assertRaises(REVERT):
            self.propose(self.g, self.keys[1], "v2b")
        self.to_voting(self.w3)
        for k in self.keys:
            self.vote(self.g, k, pid)
        self.to_end(self.w3)
        self.g.finish(pid)                                     # approved but not active: still open
        with self.assertRaises(REVERT):
            self.propose(self.g, self.keys[1], "v2b")

    def test_vote_before_and_after_the_window(self):
        pid = self.propose(self.g, self.keys[0])
        with self.assertRaises(REVERT):
            self.vote(self.g, self.keys[0], pid)
        self.to_voting(self.w3)
        self.to_end(self.w3)
        with self.assertRaises(REVERT):
            self.vote(self.g, self.keys[0], pid)

    def test_double_vote(self):
        pid = self.propose(self.g, self.keys[0])
        self.to_voting(self.w3)
        self.vote(self.g, self.keys[0], pid)
        with self.assertRaises(REVERT):
            self.vote(self.g, self.keys[0], pid)
        with self.assertRaises(REVERT):
            self.vote(self.g, self.keys[0], pid, yes=False)

    def test_vote_signed_for_a_different_hash(self):
        pid = self.propose(self.g, self.keys[0])
        self.to_voting(self.w3)
        k = self.keys[1]
        sig = gr.sign_vote(k.key, self.g.address, self.g.chain_id, pid, True, h("some other file"))
        with self.assertRaises(REVERT):
            self.g.vote(pid, True, k.address, sig)
        sig = gr.sign_vote(k.key, self.g.address, self.g.chain_id, pid, True, h("v2"))
        with self.assertRaises(REVERT):
            self.g.vote(pid, False, k.address, sig)             # the relay flipped yes to no

    def test_withdraw_by_non_proposer_and_after_voting_starts(self):
        pid = self.propose(self.g, self.keys[0])
        k = self.keys[1]
        with self.assertRaises(REVERT):
            self.g.withdraw(pid, k.address, gr.sign_withdraw(k.key, self.g.address, self.g.chain_id, 0, pid))
        self.to_voting(self.w3)
        k = self.keys[0]
        with self.assertRaises(REVERT):
            self.g.withdraw(pid, k.address, gr.sign_withdraw(k.key, self.g.address, self.g.chain_id, 1, pid))

    def test_finish_early_and_activate_early(self):
        pid = self.propose(self.g, self.keys[0])
        with self.assertRaises(REVERT):
            self.g.finish(pid)
        self.to_voting(self.w3)
        for k in self.keys:
            self.vote(self.g, k, pid)
        with self.assertRaises(REVERT):
            self.g.finish(pid)
        with self.assertRaises(REVERT):
            self.g.activate(pid)
        self.to_end(self.w3)
        self.g.finish(pid)
        with self.assertRaises(REVERT):
            self.g.finish(pid)                                  # only once
        with self.assertRaises(REVERT):
            self.g.activate(pid)
        advance(self.w3, DELAY + 1)
        self.g.activate(pid)
        with self.assertRaises(REVERT):
            self.g.activate(pid)

    def test_anchor_only_by_the_server(self):
        self.g.anchor("audit", h("head"), "cid-a")
        self.assertEqual(self.g.anchors("audit")[0]["args"]["hash"], h("head").hex())
        with self.assertRaises(REVERT):
            self.g.anchor("audit", h("head"), "cid-a", sender=self.w3.eth.accounts[1])

    def test_malleable_high_s_signature(self):
        k = self.keys[0]
        sig = gr.sign_propose(k.key, self.g.address, self.g.chain_id, 0, 1, h("x"), "cid-x")
        r, s, v = sig[:32], int.from_bytes(sig[32:64], "big"), sig[64]
        twin = r + (N - s).to_bytes(32, "big") + bytes([55 - v])       # recovers the same address
        self.assertEqual(Account._recover_hash(Web3.keccak(b"\x19Ethereum Signed Message:\n32" + gr.propose_digest(
            self.g.address, self.g.chain_id, k.address, 0, 1, h("x"), "cid-x")), vrs=(55 - v, int.from_bytes(r, "big"), N - s)),
            k.address)
        with self.assertRaises(REVERT):
            self.g.propose(1, h("x"), "cid-x", k.address, twin)

    def test_bad_v_short_signature_and_zero_signer(self):
        k = self.keys[0]
        sig = gr.sign_propose(k.key, self.g.address, self.g.chain_id, 0, 1, h("x"), "cid-x")
        for bad in (sig[:64] + bytes([29]), sig[:64] + bytes([0]), sig[:64], b"\0" * 65, sig[:64] + bytes([27]) * 2):
            with self.assertRaises(REVERT):
                self.g.propose(1, h("x"), "cid-x", k.address, bad)

    def test_no_way_to_change_teams_or_past_versions(self):
        names = {f["name"] for f in self.g.c.abi if f.get("type") == "function" and f.get("stateMutability") not in ("view", "pure")}
        self.assertEqual(names, {"propose", "vote", "withdraw", "finish", "activate", "anchor"})
        before = (self.g.teams(), self.g.version(1))
        pid = self.propose(self.g, self.keys[0])
        self.to_voting(self.w3)
        for k in self.keys:
            self.vote(self.g, k, pid)
        self.to_end(self.w3); self.g.finish(pid); advance(self.w3, DELAY + 1); self.g.activate(pid)
        self.assertEqual((self.g.teams(), self.g.version(1)), before)
        with self.assertRaises(REVERT):
            self.g.version(3)

    def test_constructor_limits(self):
        w3 = Web3(EthereumTesterProvider())
        a = [Account.create().address for _ in range(51)]
        for teams, v1 in ((a[:2], h("v1")), (a[:51], h("v1")), ([a[0], a[0], a[1]], h("v1")),
                          ([a[0], a[1], "0x" + "00" * 20], h("v1")), (a[:3], bytes(32))):
            with self.assertRaises(REVERT):
                GovRecord.deploy(w3, w3.eth.accounts[0], teams, v1, "cid", DISC, VOTE, DELAY)


class VoteTable(unittest.TestCase, Helpers):
    def outcome(self, teams, yes, no):
        w3, g, keys = chain(teams)
        pid = self.propose(g, keys[0])
        self.to_voting(w3)
        for k in keys[:yes]:
            self.vote(g, k, pid, True)
        for k in keys[yes:yes + no]:
            self.vote(g, k, pid, False)
        self.to_end(w3)
        g.finish(pid)
        return g.proposal(pid)["status"]

    def test_three_teams(self):
        table = {(0, 0): "rejected", (1, 0): "rejected", (1, 1): "rejected", (2, 0): "approved", (2, 1): "approved",
                 (3, 0): "approved", (1, 2): "rejected", (0, 3): "rejected"}
        for (yes, no), want in table.items():
            self.assertEqual(self.outcome(3, yes, no), want, f"3 teams, yes={yes} no={no}")

    def test_five_teams(self):
        for (yes, no), want in {(2, 1): "approved", (2, 0): "rejected", (3, 2): "rejected"}.items():
            self.assertEqual(self.outcome(5, yes, no), want, f"5 teams, yes={yes} no={no}")

    def test_rejection_frees_the_slot(self):
        w3, g, keys = chain()
        pid = self.propose(g, keys[0])
        advance(w3, DISC + VOTE + 2)
        g.finish(pid)
        self.assertEqual(g.stage(pid), "rejected")
        self.assertEqual(g.open_proposal(), 0)
        with self.assertRaises(REVERT):
            g.activate(pid)


if __name__ == "__main__":
    unittest.main()
