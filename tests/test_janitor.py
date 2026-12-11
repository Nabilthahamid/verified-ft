"""PLAN section 6: rule 1 (many runs), rule 12 (a submitted run is never replaced), rule 17 (delete and expiry).
Run:  python -m unittest tests.test_janitor"""
import os, shutil, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from web3.exceptions import ContractLogicError
from eth_tester.exceptions import TransactionFailed
from client.project_run import read_project
from common import model_store, project_files as pf
from common.chainrecord import canonical, owner_id, payload_hash
from tests.test_project import COMMIT, SIMPLE, TEMPLATE, plain_runner
from tests.test_server import Base

REVERT = (ContractLogicError, TransactionFailed)
DAY = 86400


class CleanUp(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        store = os.path.join(cls.root, "models")
        model_store.add("local/tiny", COMMIT, cls.model, store)
        cls.svc.models, cls.svc.runner = store, plain_runner
        project = os.path.join(cls.root, "project")
        shutil.copytree(TEMPLATE, project)
        with open(os.path.join(project, "src", "train.py"), "w") as f:
            f.write(SIMPLE)
        with open(os.path.join(project, "vft.json")) as f:
            text = f.read().replace("local/signs-tiny", "local/tiny").replace("0" * 39 + "1", COMMIT)
        with open(os.path.join(project, "vft.json"), "w") as f:
            f.write(text)
        cls.blob = pf.pack(read_project(project)[1])

    def setUp(self):
        self.tok = "token-" + self.id()
        self.svc.add_user(self.tok)

    def lock(self):
        r = self.post("/runs")
        self.assertEqual(r.status_code, 200, r.text)
        run = r.json()["run_id"]
        self.assertEqual(self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", self.blob)}).status_code, 200)
        self.wait_state(run, "seed_made")
        return run

    def finish(self):
        run = self.lock()
        r = self.post(f"/runs/{run}/finish", files=[("files", ("final/result.json", f'"{run}"'.encode()))])
        self.assertEqual(r.status_code, 200, r.text)
        return run

    def trace(self, run):
        return self.get(f"/runs/{run}/trace").json()

    def files_of(self, run):
        """CIDs of the run's own files and key, read from its payloads."""
        found = set()
        for e in self.trace(run)["entries"]:
            p = e["payload"]
            if e["kind"] == "locked":
                found |= {p["key_cid"], p["codebase"]["cid"]}
            if e["kind"] == "finished":
                found |= {f["cid"] for f in p["files"].values()}
        return found

    def assert_files_gone(self, cids):
        self.assertTrue(cids)
        self.assertEqual([c for c in cids if c in self.ipfs.blobs], [])

    def assert_hashes_stay(self, run):
        t = self.trace(run)
        self.assertTrue(t["chain_ok"], t["chain_message"])
        self.assertTrue(t["summary"]["codebase_sha256"])

    # ---------- rule 1: only the newest finished run can be submitted ----------
    def test_rule_1_a_newer_finished_run_supersedes_the_older_one(self):
        old = self.finish()
        files = self.files_of(old)
        new = self.finish()
        self.assertEqual((self.kind(old), self.kind(new)), ("superseded", "finished"))
        self.assert_files_gone(files)
        self.assert_hashes_stay(old)
        self.assertEqual(self.trace(old)["summary"]["replaced_by"], new)
        r = self.post(f"/runs/{old}/submit")
        self.assertEqual(r.status_code, 409)
        self.assertIn("superseded", r.text)
        self.assertEqual(self.post(f"/runs/{new}/submit").status_code, 200)

    def test_rule_1_the_attempts_are_counted(self):
        runs = [self.finish(), self.finish(), self.finish()]
        self.assertEqual([r["attempt"] for r in self.get("/runs").json()], [1, 2, 3])
        s = self.trace(runs[2])["summary"]
        self.assertEqual((s["attempt"], s["attempts"]), (3, 3))

    def test_rule_1_a_new_run_that_fails_keeps_the_older_result(self):
        old = self.finish()
        broken = self.lock()                                      # a finished run does not block a new one
        self.assertEqual(self.kind(old), "finished")
        self.post(f"/runs/{broken}/cancel")
        self.svc.clean()
        self.assertEqual(self.kind(old), "finished")
        self.assertEqual(self.post(f"/runs/{old}/submit").status_code, 200)

    def test_rule_1_only_one_run_trains_at_a_time(self):
        self.lock()
        r = self.post("/runs")
        self.assertEqual(r.status_code, 409)
        self.assertIn("already has an open run", r.text)

    def test_rule_1_the_janitor_finishes_a_missed_replacement(self):
        old = self.finish()
        real = self.svc.supersede_older
        self.svc.supersede_older = lambda *a: (_ for _ in ()).throw(RuntimeError("server stopped here"))
        try:
            new = self.finish()
        finally:
            self.svc.supersede_older = real
        self.assertEqual(self.kind(old), "finished")
        self.assertEqual(self.post(f"/runs/{old}/submit").status_code, 409)       # the contract already refuses it
        self.assertEqual(self.svc.clean()[old], "superseded")
        self.assertEqual(self.kind(new), "finished")

    # ---------- rule 12: a submitted run is never replaced or expired ----------
    def test_rule_12_a_submitted_run_is_never_superseded_or_expired(self):
        submitted = self.finish()
        self.post(f"/runs/{submitted}/submit")
        files = self.files_of(submitted)
        self.finish()
        self.svc.clean(now=time.time() + 400 * DAY)
        self.assertEqual(self.kind(submitted), "submitted")
        self.assertTrue(files <= set(self.ipfs.blobs))
        for kind in ("superseded", "expired", "deleted"):         # not even the server can write these
            with self.assertRaises(REVERT):
                self.rec.append(submitted, kind, payload_hash(canonical({})), "x")
        self.svc.process(submitted)                               # it can still be checked
        self.svc.clean(now=time.time() + 400 * DAY)
        self.assertEqual(self.kind(submitted), "verdict")

    # ---------- rule 17: delete, or 7 days without a choice ----------
    def test_rule_17_delete_removes_files_and_key_and_keeps_the_hashes(self):
        run = self.finish()
        files, gc_before = self.files_of(run), self.ipfs.gc_calls
        self.assertEqual(self.post(f"/runs/{run}/delete").status_code, 200)
        self.assertEqual(self.kind(run), "deleted")
        self.assert_files_gone(files)
        self.assert_hashes_stay(run)
        self.assertGreater(self.ipfs.gc_calls, gc_before)

    def test_rule_17_expires_after_seven_days_not_before(self):
        run = self.finish()
        files = self.files_of(run)
        self.svc.clean(now=time.time() + 6 * DAY)
        self.assertEqual(self.kind(run), "finished")
        self.assertEqual(self.svc.clean(now=time.time() + 8 * DAY)[run], "expired")
        self.assertEqual(self.kind(run), "expired")
        self.assert_files_gone(files)
        self.assert_hashes_stay(run)
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 409)

    def test_rule_17_a_closed_runs_files_expire_too(self):
        run = self.lock()
        self.post(f"/runs/{run}/cancel")
        files = self.files_of(run)
        self.svc.clean(now=time.time() + 8 * DAY)
        self.assertEqual(self.kind(run), "expired")
        self.assert_files_gone(files)

    # ---------- the user's name on the chain ----------
    def test_the_chain_does_not_name_the_user_by_a_hash_of_the_token(self):
        self.assertNotEqual(self.svc.owner(self.tok), owner_id(self.tok))
        self.assertFalse(self.rec.c.functions.users(owner_id(self.tok)).call())
        self.assertTrue(self.rec.c.functions.users(self.svc.owner(self.tok)).call())


if __name__ == "__main__":
    unittest.main()
