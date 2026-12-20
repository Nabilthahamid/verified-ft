"""The Train action from end to end: the real client, a real HTTP server, an in-memory chain and IPFS, the tiny model,
and replay in the real jail on Windows. Run:  python -m unittest tests.test_project"""
import io, json, os, shutil, sys, tempfile, threading, time, unittest, zipfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from client.project_run import read_project, start_project
from common import model_store, project_files as pf
from sandbox import appcontainer
from tests.test_server import Base

TEMPLATE = os.path.join(os.path.dirname(__file__), "fixtures", "tiny-project")      # trains the tiny model in seconds
COMMIT = "1" * 40
# a stand-in training script: instant, and its result depends only on the seed
SIMPLE = """import json, os
os.makedirs(os.path.join(os.environ["VFT_OUTPUT_DIR"], "final"), exist_ok=True)
with open(os.path.join(os.environ["VFT_OUTPUT_DIR"], "final", "result.json"), "w") as f:
    json.dump({"seed": os.environ["VFT_SEED"]}, f)
"""


def plain_runner(project, args, model_dir, env, log, timeout):
    """Used only where the jail does not exist (not Windows)."""
    import subprocess
    with open(log, "w") as f:
        p = subprocess.run([sys.executable, *args], cwd=project, env={**os.environ, **env}, stdout=f, stderr=f, timeout=timeout)
    return p.returncode, False


class ProjectRun(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.store = os.path.join(cls.root, "models")
        model_store.add("local/tiny", COMMIT, cls.model, cls.store)
        cls.svc.models = cls.store
        if not appcontainer.available():
            cls.svc.runner = plain_runner

    def setUp(self):
        self.tok = "token-" + self.id()                     # one open run per user, so every test is its own user
        self.svc.add_user(self.tok)

    def project(self, train=None, steps=6):
        """A copy of the template that uses the tiny test model."""
        p = tempfile.mkdtemp(dir=self.root)
        shutil.copytree(TEMPLATE, p, dirs_exist_ok=True)
        with open(os.path.join(p, "vft.json")) as f:
            vft = json.load(f)
        vft["base_model"] = {"hf_repo": "local/tiny", "commit": COMMIT}
        with open(os.path.join(p, "vft.json"), "w") as f:
            json.dump(vft, f)
        with open(os.path.join(p, "configs", "train.yaml")) as f:
            cfg = f.read()
        with open(os.path.join(p, "configs", "train.yaml"), "w") as f:
            f.write(cfg.replace("steps: 60", f"steps: {steps}"))
        if train:
            with open(os.path.join(p, "src", "train.py"), "w") as f:
                f.write(train)
        return p

    def train(self, project, **kw):
        said = []
        run = start_project(self.url, self.tok, project, self.store, say=said.append, device="cpu", poll=0.2, tick=0.2,
                            open_site=False, state_dir=tempfile.mkdtemp(dir=self.root), **kw)
        return run, "\n".join(said)

    def by_hand(self, project, outputs):
        """What another client could do: lock a real project, then upload any result it likes."""
        run = self.post("/runs").json()["run_id"]
        _, files, _ = read_project(project)
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(files))})
        self.assertEqual(r.status_code, 200, r.text)
        self.wait_state(run, "seed_made")
        r = self.post(f"/runs/{run}/finish", files=[("files", (n, d)) for n, d in outputs.items()])
        return run, r

    def verdict(self, run):
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 200)
        self.svc.process(run)
        return self.get(f"/runs/{run}").json()["result"]

    def trace(self, run):
        return self.get(f"/runs/{run}/trace").json()["summary"]

    def test_honest_run_is_accepted(self):
        p = self.project()
        run, said = self.train(p)
        self.assertEqual(self.kind(run), "finished", said)
        self.assertTrue(os.path.exists(os.path.join(p, "outputs", "final", "adapter.safetensors")))
        result = self.verdict(run)
        self.assertEqual(result["result"], "accept", result)
        s = self.trace(run)
        self.assertEqual((s["dataset_label"], s["flags"]), ("processed_by_locked_code", []))
        from gate.pipeline import runner_for_run                  # the gate can serve it: base plus adapter, merged
        runner = runner_for_run(self.svc, run, device="cpu")
        self.assertIsInstance(runner.generate("Add 1 and 2."), str)
        runner.close()
        self.assertIn(run, self.svc.accepted_runs())               # the constitution check finds it on the chain
        from tests.test_model_check import load_v1, policy_of, suite_for_constitution   # and can check it (stub judge: not a result)
        from gate.judge import StubJudge
        from gate.model_check import run_check
        c = load_v1()
        rep = run_check(run, runner_for_run(self.svc, run, device="cpu"), StubJudge(), policy_of(c), suite_for_constitution(c, per_case=1))
        self.assertEqual(len(rep["items"]), 2 * len(c["clauses"]))
        self.assertIn(rep["result"], ("ELIGIBLE", "REJECTED", "INCONCLUSIVE"))

    def test_changed_result_is_rejected_after_two_replays(self):
        run, r = self.by_hand(self.project(SIMPLE), {"final/result.json": b'{"seed": "something else"}'})
        self.assertEqual(r.status_code, 200, r.text)
        result = self.verdict(run)
        self.assertEqual(result["result"], "reject", result)
        self.assertIn("two replays agree", result["reason"])

    def test_code_that_ignores_the_seed_is_not_repeatable(self):
        code = SIMPLE.replace('os.environ["VFT_SEED"]}', 'os.urandom(8).hex()}')
        run, _ = self.by_hand(self.project(code), {"final/result.json": b"{}"})
        result = self.verdict(run)
        self.assertEqual(result["result"], "unsupported", result)
        self.assertIn("not repeatable", result["reason"])

    @unittest.skipUnless(appcontainer.available(), "needs the Windows jail")
    def test_code_that_uses_the_network_is_a_jail_violation(self):
        code = "import socket\nsocket.create_connection(('1.1.1.1', 53), 5)\n" + SIMPLE
        run, _ = self.by_hand(self.project(code), {"final/result.json": b"{}"})
        result = self.verdict(run)
        self.assertEqual(result["result"], "unsupported", result)
        self.assertIn("jail violation", result["reason"])

    def test_replay_crash_is_our_failure_not_a_reject(self):
        run, _ = self.by_hand(self.project("raise SystemExit(3)"), {"final/result.json": b"{}"})
        result = self.verdict(run)
        self.assertEqual(self.kind(run), "checker_failed", result)

    def test_server_software_changed_is_environment_mismatch(self):
        run, _ = self.by_hand(self.project(SIMPLE), {"final/result.json": b"{}"})
        before = self.svc.replay_env
        self.svc.replay_env = {**before, "torch": "0.0"}
        try:
            self.assertEqual(self.verdict(run)["result"], "environment_mismatch")
        finally:
            self.svc.replay_env = before

    def test_server_refuses_a_broken_structure_without_locking(self):
        run = self.post("/runs").json()["run_id"]
        _, files, _ = read_project(self.project())
        del files["requirements.txt"]
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(files))})
        self.assertEqual(r.status_code, 422)
        self.assertIn("structure_invalid", r.text)
        self.assertEqual(self.kind(run), "closed")
        self.assertNotIn("locked", [e["kind"] for e in self.rec.entries(run)])

    def test_server_refuses_a_model_hidden_in_the_data(self):
        import base64
        run = self.post("/runs").json()["run_id"]
        _, files, _ = read_project(self.project())
        files["data/raw/notes.txt"] = base64.b64encode(os.urandom(60_000))
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(files))})
        self.assertEqual(r.status_code, 422)
        self.assertIn("base64", r.text)
        self.assertEqual(self.kind(run), "closed")

    def test_server_refuses_a_zip_that_escapes_the_folder(self):
        run = self.post("/runs").json()["run_id"]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("../evil.py", "x")
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", buf.getvalue())})
        self.assertEqual(r.status_code, 422, r.text)

    def test_result_outside_final_is_refused(self):
        run, r = self.by_hand(self.project(SIMPLE), {"metrics.json": b"{}"})
        self.assertEqual(r.status_code, 422, r.text)
        self.post(f"/runs/{run}/cancel")

    def test_no_pickle_and_no_odd_file_names_at_finish(self):
        for name in ("final/model.pt", "../final/x.json", "final/x.json.pkl"):
            run, r = self.by_hand(self.project(SIMPLE), {name: b"{}"})
            self.assertEqual(r.status_code, 400, name)
            self.post(f"/runs/{run}/cancel", json={"reason": "test"})

    def test_drand_not_ready_keeps_the_client_waiting_then_goes(self):
        self.drand.ready = False
        try:
            run = self.post("/runs").json()["run_id"]
            _, files, _ = read_project(self.project(SIMPLE))
            self.assertEqual(self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(files))}).status_code, 200)
            self.wait_state(run, "rows_picked")
            self.assertEqual(self.get(f"/runs/{run}/plan").status_code, 202)
        finally:
            self.drand.ready = True
        self.wait_state(run, "seed_made", 15)
        self.assertEqual(len(self.get(f"/runs/{run}/plan").json()["seed"]), 64)
        self.post(f"/runs/{run}/cancel", json={"reason": "test"})

    def test_a_pc_whose_software_differs_from_the_server_stops_before_training(self):
        good = self.svc.replay_env
        self.svc.replay_env = {**good, "torch": "0.0.1"}
        try:
            run, said = self.train(self.project(SIMPLE))
        finally:
            self.svc.replay_env = good
        self.assertEqual(self.kind(run), "closed")
        self.assertIn("software differs", said); self.assertIn("torch", said)

    def test_client_does_not_start_on_a_broken_project(self):
        p = self.project()
        os.remove(os.path.join(p, "requirements.txt"))
        before = len(self.get("/runs").json())
        run, said = self.train(p)
        self.assertIsNone(run)
        self.assertIn("[check 3] requirements.txt is missing", said)
        self.assertEqual(len(self.get("/runs").json()), before)

    def test_training_crash_closes_the_run_as_incomplete(self):
        run, said = self.train(self.project("raise SystemExit(5)"))
        self.assertEqual(self.kind(run), "closed", said)
        self.assertIn("incomplete: train crashed (exit code 5)", self.trace(run)["closed_reason"])

    def test_cancel_stops_training_and_closes_the_run(self):
        started = time.time()
        p = self.project("import time\nopen('outputs/log.jsonl','w').write('{}\\n')\ntime.sleep(120)")
        flag = threading.Event()
        threading.Timer(8, flag.set).start()
        run, said = self.train(p, cancelled=flag.is_set)
        self.assertEqual(self.kind(run), "closed", said)
        self.assertLess(time.time() - started, 60)

    def test_alarms_reach_the_record_and_change_no_verdict(self):
        p = self.project("import time\ntime.sleep(3)\n" + SIMPLE)
        os.makedirs(os.path.join(p, ".vft"))
        with open(os.path.join(p, ".vft", "alarms.jsonl"), "w") as f:
            f.write('{"flag": "outside_train_action"}\n')

        def edit():
            with open(os.path.join(p, "configs", "train.yaml"), "a") as f:
                f.write("# edited while training\n")
        threading.Timer(2, edit).start()
        run, said = self.train(p)
        self.assertEqual(self.kind(run), "finished", said)
        self.assertEqual(self.trace(run)["flags"], ["outside_train_action", "workspace_changed_during_run"])
        self.assertEqual(self.verdict(run)["result"], "accept")

    def test_flags_and_logs_are_kept_when_a_run_is_cancelled(self):
        run = self.post("/runs").json()["run_id"]
        _, files, _ = read_project(self.project(SIMPLE))
        self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(files))})
        self.wait_state(run, "seed_made")
        r = self.post(f"/runs/{run}/log", json={"files": {"alarms.jsonl": ['{"flag": "suspend_or_clock_jump"}']}})
        self.assertEqual(r.status_code, 200, r.text)
        self.post(f"/runs/{run}/cancel")
        s = self.trace(run)
        self.assertEqual((self.kind(run), s["flags"], s["log_pieces"]), ("closed", ["suspend_or_clock_jump"], 1))

    def test_only_processed_data_is_labelled_unverified(self):
        p = self.project(SIMPLE)
        with open(os.path.join(p, "vft.json")) as f:
            vft = json.load(f)
        del vft["prep"]
        with open(os.path.join(p, "vft.json"), "w") as f:
            json.dump(vft, f)
        with open(os.path.join(p, "data", "processed", "train.jsonl"), "w") as f:
            f.write("{}\n")
        _, files, _ = read_project(p)
        self.assertEqual(pf.dataset_label(vft, files), "processed_unverified")

    def test_raw_data_found_in_the_public_dataset_is_raw_checked(self):
        _, files, _ = read_project(self.project())
        vft = json.loads(files["vft.json"])
        vft["dataset"]["raw"] = {"hf_repo": "org/data", "commit": "2" * 40}
        self.assertEqual(pf.dataset_label(vft, files, lambda *a: True), "raw_checked")
        self.assertEqual(pf.dataset_label(vft, files, lambda *a: False), "processed_by_locked_code")


if __name__ == "__main__":
    unittest.main()
