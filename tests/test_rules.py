"""One test for each of the 17 corner-case rules of docs/ARCHITECTURE.md, in order.
Run:  python -m unittest tests.test_rules -v"""
import json, os, shutil, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from client import alarms, lock_rules
from client.project_run import end_reason, read_project, start_project
from common import model_store, project_files as pf
from sandbox import appcontainer
from tests.test_project import COMMIT, SIMPLE, TEMPLATE, plain_runner
from tests.test_server import Base

DAY = 86400


class Rules(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.store = os.path.join(cls.root, "models")
        model_store.add("local/tiny", COMMIT, cls.model, cls.store)
        cls.svc.models = cls.store
        if not appcontainer.available():
            cls.svc.runner = plain_runner

    def setUp(self):
        self.tok = "token-" + self.id()
        self.svc.add_user(self.tok)

    # ---------- helpers ----------
    def project(self, train=SIMPLE, vft_change=None):
        p = tempfile.mkdtemp(dir=self.root)
        shutil.copytree(TEMPLATE, p, dirs_exist_ok=True)
        with open(os.path.join(p, "vft.json")) as f:
            vft = json.load(f)
        vft["base_model"] = {"hf_repo": "local/tiny", "commit": COMMIT}
        if vft_change:
            vft_change(vft)
        self.write(p, "vft.json", json.dumps(vft))
        self.write(p, "src/train.py", train)
        return p

    def write(self, project, rel, text):
        path = os.path.join(project, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def train(self, project):
        said = []
        run = start_project(self.url, self.tok, project, self.store, say=said.append, device="cpu", poll=0.2, tick=0.2,
                            open_site=False, state_dir=tempfile.mkdtemp(dir=self.root))
        return run, "\n".join(said)

    def lock(self, project=None):
        run = self.post("/runs").json()["run_id"]
        files = read_project(project or self.project())[1]
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(files))})
        self.assertEqual(r.status_code, 200, r.text)
        self.wait_state(run, "seed_made")
        return run

    def finish(self, run, outputs):
        r = self.post(f"/runs/{run}/finish", files=[("files", (n, d)) for n, d in outputs.items()])
        self.assertEqual(r.status_code, 200, r.text)

    def honest(self, run, extra=None):
        """Upload exactly what SIMPLE writes for this run's seed."""
        seed = self.get(f"/runs/{run}/plan").json()["seed"]
        self.finish(run, {"final/result.json": json.dumps({"seed": seed}).encode(), **(extra or {})})

    def verdict(self, run):
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 200)
        self.svc.process(run)
        return self.get(f"/runs/{run}").json()["result"]

    def summary(self, run):
        return self.get(f"/runs/{run}/trace").json()["summary"]

    # ---------- the rules ----------
    def test_rule_01_many_runs_only_the_latest_can_be_submitted(self):
        first = self.lock(); self.honest(first)
        second = self.lock(); self.honest(second)
        self.assertEqual((self.kind(first), self.kind(second)), ("superseded", "finished"))
        self.assertEqual(self.post(f"/runs/{first}/submit").status_code, 409)
        self.assertEqual(self.summary(second)["attempts"], 2)

    def test_rule_02_crash_is_incomplete_with_its_reason(self):
        self.assertEqual([end_reason(0), end_reason(0xC000013A), end_reason(-9),
                          end_reason(1, "torch.OutOfMemoryError: CUDA out of memory"), end_reason(1, "Traceback ..."),
                          end_reason(0xDEAD0000)],
                         ["ok", "interrupted", "killed", "oom_or_cuda_error", "crashed", "unknown_exit"])
        run, said = self.train(self.project("raise MemoryError()"))
        self.assertEqual(self.kind(run), "closed", said)
        self.assertIn("incomplete: train oom_or_cuda_error", self.summary(run)["closed_reason"])
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 409)

    def test_rule_02_half_written_last_log_line_is_dropped(self):
        from client.tail import new_pieces
        out = tempfile.mkdtemp(dir=self.root)
        with open(os.path.join(out, "log.jsonl"), "w") as f:
            f.write('{"step": 1}\n{"step": 2, "lo')
        self.assertEqual(new_pieces(out, {})[0], {"log.jsonl": ['{"step": 1}']})

    def test_rule_03_resume_is_unsupported(self):
        p = self.project(vft_change=lambda v: v["train"].update(command="python src/train.py --resume_from_checkpoint=outputs/ckpt_000050"))
        run, said = self.train(p)
        self.assertIsNone(run)
        self.assertIn("unsupported", said)
        run = self.post("/runs").json()["run_id"]                     # another client sends it anyway
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(read_project(p)[1]))})
        self.assertEqual(r.status_code, 422)
        self.assertIn("unsupported: resume", self.summary(run)["closed_reason"])

    def test_rule_04_many_gpus_is_unsupported(self):
        p = self.project(vft_change=lambda v: v["train"].update(command="python src/train.py --num_processes 2"))
        run = self.post("/runs").json()["run_id"]
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(read_project(p)[1]))})
        self.assertEqual(r.status_code, 422)
        self.assertIn("unsupported: multi-gpu", self.summary(run)["closed_reason"])
        self.assertEqual(pf.train_env("s", "p", "m")["CUDA_VISIBLE_DEVICES"], "0")

    def test_rule_05_data_must_be_inside_the_folder_or_pinned(self):
        p = self.project()
        outside = os.path.join(self.root, "outside.jsonl")
        with open(outside, "w") as f:
            f.write("{}\n")
        try:
            os.symlink(outside, os.path.join(p, "data", "raw", "link.jsonl"))
        except OSError:
            pass                                                  # Windows without the right to make links
        self.assertNotIn("data/raw/link.jsonl", read_project(p)[1])
        for change in (lambda v: v["base_model"].update(commit="main"),
                       lambda v: v["dataset"].update(raw={"hf_repo": "org/data", "commit": "latest"})):
            problems = read_project(self.project(vft_change=change))[0]["problems"]
            self.assertIn(2, [x["check"] for x in problems])
        self.assertIn(9, [x["check"] for x in lock_rules.check_files({"data/raw/big.jsonl": 201 << 20}, b"{}")])
        self.assertFalse([f for f in read_project(p)[1] if f.endswith(".safetensors")])      # the base model is never sent

    def test_rule_06_secrets_are_left_out_and_flagged(self):
        p = self.project()
        self.write(p, ".env", "PASSWORD=1")
        self.write(p, "configs/keys.yaml", "token: hf_" + "a1B2" * 9)
        report, files, flags = read_project(p)
        self.assertFalse({".env", "configs/keys.yaml"} & set(files))
        self.assertEqual({json.loads(f)["flag"] for f in flags}, {"secret_excluded"})

    def test_rule_07_editing_a_locked_file_only_adds_a_flag(self):
        p = self.project("import os, time\nopen(os.environ['PROJECT_UNDER_TEST'], 'a').write('# edit\\n')\ntime.sleep(1)\n" + SIMPLE)
        os.environ["PROJECT_UNDER_TEST"] = os.path.join(p, "configs", "train.yaml")
        try:
            run, said = self.train(p)
        finally:
            del os.environ["PROJECT_UNDER_TEST"]
        self.assertEqual(self.kind(run), "finished", said)
        self.assertEqual(self.summary(run)["flags"], ["workspace_changed_during_run"])

    def test_rule_08_a_fake_live_log_does_not_change_the_verdict(self):
        run = self.lock()
        self.post(f"/runs/{run}/log", json={"files": {"log.jsonl": ['{"step": 1, "loss": 0.0000001}']}})
        self.honest(run)
        self.assertEqual(self.verdict(run)["result"], "accept")

    def test_rule_08_a_made_up_result_log_is_caught_by_the_replay(self):
        run = self.lock()
        self.honest(run, {"log.jsonl": b"made up\n"})                 # every file in outputs/ is compared with the replay
        self.assertEqual(self.verdict(run)["result"], "reject")

    def test_rule_09_the_result_cannot_be_swapped_after_the_run(self):
        run = self.lock(); self.honest(run)
        recorded = self.summary(run)["result_files"]["final/result.json"]["sha256"]
        r = self.post(f"/runs/{run}/finish", files=[("files", ("final/result.json", b"another adapter"))])
        self.assertEqual(r.status_code, 409)                      # refused before any replay
        self.post(f"/runs/{run}/submit", files={"files": ("final/result.json", b"another adapter")})
        self.assertEqual(self.summary(run)["result_files"]["final/result.json"]["sha256"], recorded)

    def test_rule_10_a_wrong_pc_clock_is_flagged(self):
        now = time.time()
        self.assertEqual(alarms.beacon_clock(now - 30, now), [])
        self.assertEqual(alarms.beacon_clock(None, now), [])
        self.assertEqual(json.loads(alarms.beacon_clock(now - 3600, now)[0])["flag"], "suspend_or_clock_jump")
        self.drand.time_of = lambda rnd: time.time() - 3600
        try:
            run, said = self.train(self.project())
        finally:
            del self.drand.time_of
        self.assertEqual(self.summary(run)["flags"], ["suspend_or_clock_jump"], said)
        started = self.get(f"/runs/{run}/trace").json()["entries"][0]["payload"]
        self.assertEqual(started["drand_round_at_start"], 7)

    def test_rule_11_a_silent_client_means_the_run_closes(self):
        run = self.lock()
        self.now[0] += 119
        self.svc.sweep()
        self.assertEqual(self.kind(run), "seed_made")
        self.now[0] += 2
        self.svc.sweep()
        self.assertEqual(self.kind(run), "closed")
        self.assertIn("incomplete: no message for 120 seconds", self.summary(run)["closed_reason"])

    def test_rule_12_a_submitted_run_is_never_replaced_or_expired(self):
        run = self.lock(); self.honest(run)
        self.post(f"/runs/{run}/submit")
        newer = self.lock(); self.honest(newer)
        self.svc.clean(now=time.time() + 400 * DAY)
        self.assertEqual(self.kind(run), "submitted")

    def test_rule_13_other_software_is_never_a_reject(self):
        real = self.svc.replay_env
        self.svc.replay_env = {**real, "torch": "0.0.1"}
        try:
            run, said = self.train(self.project())                # the client refuses before training
        finally:
            self.svc.replay_env = real
        self.assertEqual(self.kind(run), "closed", said)
        self.assertIn("environment_mismatch", self.summary(run)["closed_reason"])
        run = self.lock(); self.honest(run)                       # the server changes after the run
        self.svc.replay_env = {**real, "torch": "0.0.1"}
        try:
            self.assertEqual(self.verdict(run)["result"], "environment_mismatch")
        finally:
            self.svc.replay_env = real

    def test_rule_14_reject_only_when_two_replays_agree(self):
        run = self.lock()
        self.finish(run, {"final/result.json": b'{"seed": "not the real one"}'})
        self.assertEqual(self.verdict(run)["result"], "reject")
        random = self.lock(self.project(SIMPLE.replace('os.environ["VFT_SEED"]}', 'os.urandom(8).hex()}')))
        self.finish(random, {"final/result.json": b"{}"})
        result = self.verdict(random)
        self.assertEqual(result["result"], "unsupported")
        self.assertIn("not repeatable", result["reason"])

    def test_rule_15_a_crash_timeout_or_missing_input_is_checker_failed(self):
        crash = self.lock(self.project("raise SystemExit(2)"))
        self.finish(crash, {"final/result.json": b"{}"})
        self.assertEqual(self.verdict(crash)["attempt"], 3)       # retried
        self.assertEqual(self.kind(crash), "checker_failed")

        self.setUp()
        slow = self.lock(); self.honest(slow)
        real = self.svc.runner
        self.svc.runner = lambda *a: (1, True)                    # the replay ran out of time
        try:
            self.assertIn("took longer", self.verdict(slow)["reason"])
        finally:
            self.svc.runner = real

        self.tok = "token-rule-15-gone"; self.svc.add_user(self.tok)
        gone = self.lock(); self.honest(gone)
        locked = [e for e in self.get(f"/runs/{gone}/trace").json()["entries"] if e["kind"] == "locked"][0]
        self.ipfs.unpin(locked["payload"]["codebase"]["cid"])     # an input is gone
        self.verdict(gone)
        self.assertEqual(self.kind(gone), "checker_failed")

    @unittest.skipUnless(appcontainer.available(), "needs the Windows jail")
    def test_rule_16_breaking_the_jail_is_unsupported(self):
        target = os.path.join(self.root, "written_outside.txt")
        run = self.lock(self.project(f"open({target!r}, 'w').write('x')\n" + SIMPLE))
        self.finish(run, {"final/result.json": b"{}"})
        result = self.verdict(run)
        self.assertEqual(result["result"], "unsupported", result)
        self.assertIn("jail violation", result["reason"])
        self.assertFalse(os.path.exists(target))

    def test_rule_17_delete_or_seven_days_removes_the_files(self):
        deleted = self.lock(); self.honest(deleted)
        cid = self.summary_files(deleted)
        self.post(f"/runs/{deleted}/delete")
        self.assertEqual(self.kind(deleted), "deleted")
        self.assertNotIn(cid, self.ipfs.blobs)
        expired = self.lock(); self.honest(expired)
        cid = self.summary_files(expired)
        self.svc.clean(now=time.time() + 8 * DAY)
        self.assertEqual(self.kind(expired), "expired")
        self.assertNotIn(cid, self.ipfs.blobs)
        self.assertTrue(self.get(f"/runs/{expired}/trace").json()["chain_ok"])      # the hashes stay

    def summary_files(self, run):
        finished = [e for e in self.get(f"/runs/{run}/trace").json()["entries"] if e["kind"] == "finished"][0]
        return finished["payload"]["files"]["final/result.json"]["cid"]


if __name__ == "__main__":
    unittest.main()
