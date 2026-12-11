"""The record contract on a local test chain (py-evm in memory). Run:  python -m unittest tests.test_chainrecord -v"""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from web3 import Web3, EthereumTesterProvider
from web3.exceptions import ContractLogicError
from eth_tester.exceptions import TransactionFailed
from common.chainrecord import ChainRecord, canonical, payload_hash, owner_id

REVERT = (ContractLogicError, TransactionFailed)
FLOW = ["locked", "rows_picked", "seed_made", "log_piece", "checkpoint", "log_piece", "finished", "submitted", "verdict"]


def fresh():
    w3 = Web3(EthereumTesterProvider())
    rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
    return w3, rec


def ph(n):
    return payload_hash(canonical({"n": n}))


def full_run(rec, run, owner, upto=None):
    rec.start(run, owner, ph(0), "cid0")
    for i, k in enumerate(FLOW[:upto], start=1):
        rec.append(run, k, ph(i), f"cid{i}")


class T(unittest.TestCase):
    def test_a_full_run_is_recorded_and_verifies(self):
        w3, rec = fresh(); u = owner_id("token-1"); rec.add_user(u)
        full_run(rec, "run-1", u)
        self.assertEqual(rec.state("run-1"), ("verdict", 10))
        ok, msg = rec.verify("run-1"); self.assertTrue(ok, msg)
        self.assertEqual([e["kind"] for e in rec.entries("run-1")][:3], ["started", "locked", "rows_picked"])

    def test_steps_must_come_in_order(self):
        w3, rec = fresh(); u = owner_id("t"); rec.add_user(u)
        rec.start("r", u, ph(0), "c"); rec.append("r", "locked", ph(1), "c")
        for bad in ("finished", "seed_made", "verdict", "deleted", "started"):
            with self.assertRaises(REVERT): rec.append("r", bad, ph(2), "c")
        self.assertEqual(rec.state("r"), ("locked", 2))

    def test_only_the_server_can_write(self):
        w3, rec = fresh(); u = owner_id("t"); rec.add_user(u)
        other = ChainRecord(w3, rec.c, w3.eth.accounts[1])
        with self.assertRaises(REVERT): other.add_user(owner_id("x"))
        with self.assertRaises(REVERT): other.start("r", u, ph(0), "c")

    def test_unknown_user_cannot_start(self):
        w3, rec = fresh()
        with self.assertRaises(REVERT): rec.start("r", owner_id("nobody"), ph(0), "c")

    def test_one_open_run_per_user_until_it_is_closed_or_done(self):
        w3, rec = fresh(); u = owner_id("t"); rec.add_user(u)
        rec.start("r1", u, ph(0), "c")
        with self.assertRaises(REVERT): rec.start("r2", u, ph(0), "c")   # r1 is open
        rec.append("r1", "closed", ph(1), "c")                                                      # cancel or crash
        rec.start("r2", u, ph(0), "c")                                                              # now allowed
        self.assertEqual(len(rec.runs_of(u)), 2)                                                     # both Starts are recorded
        with self.assertRaises(REVERT): rec.start("r2", u, ph(0), "c")    # an id is never reused

    def test_closed_run_stays_closed_and_can_only_be_deleted(self):
        w3, rec = fresh(); u = owner_id("t"); rec.add_user(u)
        rec.start("r", u, ph(0), "c"); rec.append("r", "locked", ph(1), "c"); rec.append("r", "closed", ph(2), "c")
        for bad in ("locked", "log_piece", "finished", "submitted"):
            with self.assertRaises(REVERT): rec.append("r", bad, ph(3), "c")
        rec.append("r", "deleted", ph(3), "c")
        with self.assertRaises(REVERT): rec.append("r", "deleted", ph(4), "c")   # the end
        self.assertTrue(rec.verify("r")[0])

    def test_a_deleted_run_still_leaves_its_start_and_end_on_the_record(self):
        w3, rec = fresh(); u = owner_id("t"); rec.add_user(u)
        full_run(rec, "r", u); rec.append("r", "deleted", ph(99), "c")
        self.assertEqual([e["kind"] for e in rec.entries("r")][-2:], ["verdict", "deleted"])

    def test_checker_failed_can_repeat_then_a_verdict_ends_the_run(self):
        w3, rec = fresh(); u = owner_id("t"); rec.add_user(u)
        full_run(rec, "r", u, upto=8)                                  # ... finished, submitted
        rec.append("r", "checker_failed", ph(1), "c"); rec.append("r", "checker_failed", ph(2), "c")
        rec.append("r", "verdict", ph(3), "c")
        self.assertEqual(rec.state("r")[0], "verdict")

    def test_a_finished_run_does_not_block_a_new_one_and_only_the_newest_can_be_submitted(self):
        w3, rec = fresh(); u = owner_id("t"); rec.add_user(u)
        full_run(rec, "old", u, upto=7)                                # ... finished
        self.assertEqual(rec.open_run(u), bytes(32))
        with self.assertRaises(REVERT): rec.append("old", "superseded", ph(1), "c")     # it is still the newest
        full_run(rec, "new", u, upto=7)
        with self.assertRaises(REVERT): rec.append("old", "submitted", ph(2), "c")      # replaced
        rec.append("old", "superseded", ph(3), "c")
        for bad in ("submitted", "deleted", "expired"):                                  # the end
            with self.assertRaises(REVERT): rec.append("old", bad, ph(4), "c")
        rec.append("new", "submitted", ph(5), "c")
        for bad in ("superseded", "expired", "deleted"):                                 # a submitted run is kept
            with self.assertRaises(REVERT): rec.append("new", bad, ph(6), "c")

    def test_changed_removed_or_cut_entries_in_a_copy_are_found(self):
        w3, rec = fresh(); u = owner_id("t"); rec.add_user(u); full_run(rec, "r", u)
        good = rec.entries("r")
        edited = [dict(e) for e in good]; edited[3]["payload_hash"] = ph(777)
        self.assertEqual(rec.verify("r", edited), (False, "entry 4 was changed"))
        removed = [e for e in good if e["seq"] != 4]
        self.assertEqual(rec.verify("r", removed), (False, "entry 4 is missing or out of order"))
        self.assertIn("the chain has 10 entries but this copy has 7", rec.verify("r", good[:7])[1])   # cut end: found, unlike a plain file
        rewritten = []                                                  # a full rewrite with every later hash recomputed
        head = bytes(32)
        for e in good:
            e = dict(e); e["payload_hash"] = ph(5) if e["seq"] == 4 else e["payload_hash"]
            from common.chainrecord import run_id_bytes, KINDS
            head = Web3.keccak(head + run_id_bytes("r") + e["seq"].to_bytes(8, "big") + bytes([KINDS[e["kind"]]]) + e["payload_hash"])
            e["head"] = head; rewritten.append(e)
        self.assertEqual(rec.verify("r", rewritten), (False, "the last hash does not match the chain"))

    def test_there_is_no_function_that_edits_or_removes_an_entry(self):
        w3, rec = fresh()
        writers = {f["name"] for f in rec.c.abi if f["type"] == "function" and f["stateMutability"] in ("nonpayable", "payable")}
        self.assertEqual(writers, {"addUser", "start", "append"})


if __name__ == "__main__":
    unittest.main()
