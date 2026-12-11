"""The whole server (Steps 4, 5 and 7) on an in-memory chain, an in-memory IPFS, a fake drand and the tiny CPU model.
The real Start program (client/cli.py) talks to a real HTTP server in a thread. Run:  python -m unittest tests.test_server -v"""
import hashlib, json, os, socket, sys, tempfile, threading, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests, uvicorn
from safetensors.torch import load_file, save_file
from web3 import Web3, EthereumTesterProvider
from client import cli
from common.chainrecord import ChainRecord, owner_id
from common.crypt import new_key
from server.app import create_app
from server.ipfs import MemoryIpfs
from server.service import Service, SandboxError
from tests.test_replay import make_tiny

FILTER = "def select(rows):\n    return [i for i in range(len(rows)) if i % 10 != 0]\n"      # keeps 90%


class FakeDrand:
    def __init__(self): self.ready = True
    def future_round(self, seconds_ahead=60): return 7
    def make_seed(self, lock_hash, rnd):
        if not self.ready: raise RuntimeError("round not published yet")
        return hashlib.sha256(f"{lock_hash}|{rnd}|fake".encode()).hexdigest()


def fake_sandbox(code_path, data_path, outdir, min_keep):
    """Runs the user's file in this process (the real, Linux-only sandbox is tested by sandbox/probes.py)."""
    ns = {}
    with open(code_path) as f: exec(f.read(), ns)
    with open(data_path) as f: rows = [json.loads(l) for l in f if l.strip()]
    ids = sorted(ns["select"](rows))
    if len(ids) < min_keep * len(rows): raise SandboxError("fewer rows kept than the declared floor")
    return ids, {"rows": len(ids), "sha256": "fake"}


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Base(unittest.TestCase):
    @classmethod
    def make_data(cls): cls.model, cls.data, cls.n = make_tiny(cls.root)
    @classmethod
    def sandbox_fn(cls): return fake_sandbox

    @staticmethod
    def _locked(fn, lock):
        def call(*a, **k):
            with lock: return fn(*a, **k)
        return call

    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        cls.make_data()
        cls.code = os.path.join(cls.root, "code"); os.makedirs(cls.code)
        with open(os.path.join(cls.code, "main.py"), "w") as f: f.write("print('hi')")
        cls.flt = os.path.join(cls.root, "user_filter.py")
        with open(cls.flt, "w") as f: f.write(FILTER)
        w3 = Web3(EthereumTesterProvider())
        cls.rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
        cls.ipfs, cls.drand, cls.now = MemoryIpfs(), FakeDrand(), [1000.0]
        cls.svc = Service(cls.rec, cls.ipfs, new_key(), cls.model, os.path.join(cls.root, "work"), device="cpu",
                          idle_seconds=120, drand=cls.drand, sandbox=cls.sandbox_fn(), clock=lambda: cls.now[0],
                          seed_wait=30, pieces_per_entry=3)
        for name in ("state", "open_run", "runs_of", "entries", "verify", "add_user", "start", "append"):
            setattr(cls.rec, name, cls._locked(getattr(cls.rec, name), cls.svc.chain_lock))   # eth-tester is not thread-safe
        cls.tok, cls.tok2 = "token-one", "token-two"
        for t in (cls.tok, cls.tok2): cls.rec.add_user(owner_id(t))
        port = free_port()
        cls.server = uvicorn.Server(uvicorn.Config(create_app(cls.svc, background=False), port=port, log_level="error"))
        threading.Thread(target=cls.server.run, daemon=True).start()
        cls.url = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try: requests.get(cls.url + "/docs", timeout=1); break
            except requests.ConnectionError: time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True; cls.svc.stop()

    def H(self, tok=None): return {"Authorization": f"Bearer {tok or self.tok}"}
    def post(self, path, tok=None, **kw): return requests.post(self.url + path, headers=self.H(tok), timeout=60, **kw)
    def get(self, path, tok=None): return requests.get(self.url + path, headers=self.H(tok), timeout=60)
    def kind(self, run): return self.rec.state(run)[0]

    def wait_state(self, run, want, secs=30):
        end = time.time() + secs
        while time.time() < end:
            if self.kind(run) == want: return
            time.sleep(0.1)
        self.fail(f"run stayed in {self.kind(run)}, wanted {want}")

    def close_open_run(self):
        """Leave no open run behind (for any test user), so the next test can Start: close it, or delete it if it already finished."""
        for t in (self.tok, self.tok2):
            h = self.rec.open_run(owner_id(t))
            if not any(h): continue
            rid = self.svc.run_id_of(h); kind = self.rec.state(rid)[0]
            if kind in ("started", "locked", "rows_picked", "seed_made", "log_piece", "checkpoint"): self.svc._close(rid, "test cleanup")
            elif kind == "submitted": self.svc.process(rid)
            else: self.post(f"/runs/{rid}/delete", tok=t)


class FullRun(Base):
    def test_honest_run_through_the_real_client_ends_with_accept_then_delete(self):
        run = cli.start(self.url, self.tok, self.data, self.code, self.flt, self.model, {"ckpt_every": 10}, device="cpu",
                        poll=0.05, tick=0.3, heartbeat=0.5, open_site=False, say=lambda m: None)
        self.assertEqual(self.kind(run), "finished")
        kinds = [e["kind"] for e in self.rec.entries(run)]
        self.assertEqual(kinds[:4], ["started", "locked", "rows_picked", "seed_made"])
        self.assertEqual(kinds.count("checkpoint"), 5)                         # one entry per checkpoint line
        self.assertIn("log_piece", kinds); self.assertEqual(kinds[-1], "finished")
        self.assertEqual(self.get("/runs/" + run).json()["state"], "finished")
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 200)
        self.assertEqual(self.svc.process(run), "accept")                      # what the worker thread does after Submit
        info = self.get("/runs/" + run).json()
        self.assertEqual(info["state"], "verdict"); self.assertTrue(info["chain_ok"])
        self.assertEqual(info["result"]["result"], "accept"); print("verdict:", info["result"])
        self.assertIn(run, [r["run_id"] for r in self.get("/runs").json()])
        # delete: files go, entries stay, a deleted entry is added
        before = len(self.ipfs.blobs)
        self.assertEqual(self.post(f"/runs/{run}/delete").status_code, 200)
        self.assertEqual(self.kind(run), "deleted"); self.assertLess(len(self.ipfs.blobs), before); self.assertGreaterEqual(self.ipfs.gc_calls, 1)
        ok, msg = self.rec.verify(run); self.assertTrue(ok, msg)
        self.assertEqual(self.get("/runs/" + run).json()["entries"][0]["kind"], "started")
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 409)

    def test_html_page_for_a_browser(self):
        r = requests.get(self.url + "/runs", headers={"Accept": "text/html"})
        self.assertEqual(r.status_code, 200); self.assertIn("Verified Fine-Tuning", r.text)


class Rules(Base):
    def tearDown(self): self.close_open_run()

    def test_gate_second_start_is_refused_while_a_run_is_open(self):
        a = self.post("/runs"); self.assertEqual(a.status_code, 200)
        b = self.post("/runs"); self.assertEqual(b.status_code, 409); self.assertIn("open run", b.text)
        self.assertEqual(self.post(f"/runs/{a.json()['run_id']}/cancel", json={"reason": "x"}).status_code, 200)
        self.assertEqual(self.post("/runs").status_code, 200)                  # after closed a new Start is allowed

    def test_cheat_train_many_times_and_delete_the_bad_ones_leaves_the_record(self):
        """Start 3 runs, delete 2: the record still shows 3 started and 2 deleted."""
        runs = []
        for _ in range(3):
            run = self.post("/runs").json()["run_id"]; runs.append(run)
            self.assertEqual(self.post(f"/runs/{run}/cancel", json={"reason": "bad run"}).status_code, 200)
        for run in runs[:2]: self.assertEqual(self.post(f"/runs/{run}/delete").status_code, 200)
        kinds = [e["kind"] for run in runs for e in self.rec.entries(run)]
        self.assertEqual((kinds.count("started"), kinds.count("deleted"), kinds.count("closed")), (3, 2, 3))

    def test_unknown_token_and_other_users_run(self):
        self.assertEqual(self.post("/runs", tok="nobody").status_code, 401)
        self.assertEqual(requests.post(self.url + "/runs").status_code, 401)
        run = self.post("/runs").json()["run_id"]
        self.assertEqual(self.get(f"/runs/{run}", tok=self.tok2).status_code, 404)
        self.assertEqual(self.post(f"/runs/{run}/cancel", tok=self.tok2, json={}).status_code, 404)
        self.assertNotIn(run, [r["run_id"] for r in self.get("/runs", tok=self.tok2).json()])

    def test_steps_out_of_order_are_refused(self):
        run = self.post("/runs").json()["run_id"]
        self.assertEqual(self.get(f"/runs/{run}/plan").status_code, 202)
        self.assertEqual(self.post(f"/runs/{run}/log", json={"files": {}}).status_code, 409)
        self.assertEqual(self.post(f"/runs/{run}/finish", files=[("files", ("manifest.json", b"{}"))]).status_code, 409)
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 409)
        self.assertEqual(self.post(f"/runs/{run}/delete").status_code, 409)

    def test_bad_inputs_are_refused(self):
        run = self.post("/runs").json()["run_id"]
        parts = lambda: {"dataset": open(self.data, "rb"), "codebase": ("c.zip", b"PK"), "filter": ("f.py", FILTER.encode())}
        r = self.post(f"/runs/{run}/inputs", files=parts(), data={"settings": json.dumps({"device": "cuda"})})
        self.assertEqual(r.status_code, 400)                                   # not a trainer setting
        r = self.post(f"/runs/{run}/inputs", files=parts(), data={"settings": json.dumps({"lr": 5})})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.kind(run), "started")

    def test_no_pickle_and_no_odd_file_names_at_finish(self):
        run = cli_to_log(self)
        for name in ("model.pt", "../x.json", "a/b/c.json", "x.json.pkl"):
            r = self.post(f"/runs/{run}/finish", files=[("files", (name, b"{}"))])
            self.assertEqual(r.status_code, 400, name)

    def test_idle_run_is_closed_by_the_timer_and_stays_closed(self):
        run = self.post("/runs").json()["run_id"]
        self.now[0] += 119; self.svc.sweep(); self.assertEqual(self.kind(run), "started")
        self.now[0] += 5; self.svc.sweep(); self.assertEqual(self.kind(run), "closed")
        self.assertEqual(self.get(f"/runs/{run}/plan").status_code, 410)
        self.assertEqual(self.post(f"/runs/{run}/cancel", json={}).status_code, 409)

    def test_restart_closes_open_runs(self):
        run = self.post("/runs").json()["run_id"]
        fresh = Service(self.rec, self.ipfs, self.svc.master, self.model, os.path.join(self.root, "w2"), device="cpu",
                        drand=self.drand, sandbox=fake_sandbox, clock=lambda: self.now[0])
        self.assertEqual(fresh.recover(), [run]); self.assertEqual(self.kind(run), "closed")

    def test_drand_not_ready_keeps_the_client_waiting_then_goes(self):
        self.drand.ready = False
        run = self.post("/runs").json()["run_id"]
        r = self.post(f"/runs/{run}/inputs", files={"dataset": open(self.data, "rb"), "codebase": ("c.zip", b"PK"),
                                                    "filter": ("f.py", FILTER.encode())}, data={"settings": "{}"})
        self.assertEqual(r.status_code, 200)
        self.wait_state(run, "rows_picked"); self.assertEqual(self.get(f"/runs/{run}/plan").status_code, 202)
        self.drand.ready = True
        self.wait_state(run, "seed_made", 15)
        plan = self.get(f"/runs/{run}/plan").json()
        self.assertEqual(len(plan["rows"]), self.n - self.n // 10); self.assertEqual(len(plan["seed"]), 64)
        self.assertEqual(plan["trainer_sha256"], self.svc.trainer_sha256)

    def test_data_code_below_the_floor_closes_the_run(self):
        run = self.post("/runs").json()["run_id"]
        self.post(f"/runs/{run}/inputs", files={"dataset": open(self.data, "rb"), "codebase": ("c.zip", b"PK"),
                  "filter": ("f.py", b"def select(rows):\n    return [0]\n")}, data={"settings": "{}"})
        self.wait_state(run, "closed")
        self.assertIn("floor", self.get(f"/runs/{run}/plan").text)


def cli_to_log(t):
    """Start a run and bring it to the logging stage by hand (a fake trainer sends one checkpoint line)."""
    run = t.post("/runs").json()["run_id"]
    t.post(f"/runs/{run}/inputs", files={"dataset": open(t.data, "rb"), "codebase": ("c.zip", b"PK"),
           "filter": ("f.py", FILTER.encode())}, data={"settings": "{}"})
    t.wait_state(run, "seed_made", 15)
    ck = json.dumps({"step": 10, "adapter": "a" * 64, "optimizer": "b" * 64, "checkpoint": "c" * 64})
    assert t.post(f"/runs/{run}/log", json={"files": {"checkpoints.jsonl": [ck]}}).status_code == 200
    return run


class Cheats(Base):
    """A user who edits files after training, through the real server path."""
    def tearDown(self): self.close_open_run()

    def train_and_upload(self, edit=None, bad_checkpoint_line=False):
        import subprocess
        from tests.test_replay import TRAIN
        run = self.post("/runs").json()["run_id"]
        self.post(f"/runs/{run}/inputs", files={"dataset": open(self.data, "rb"), "codebase": ("c.zip", b"PK"),
                  "filter": ("f.py", FILTER.encode())}, data={"settings": json.dumps({"ckpt_every": 10})})
        self.wait_state(run, "seed_made", 15)
        plan = self.get(f"/runs/{run}/plan").json()
        rows_file, out = os.path.join(self.root, f"{run}_rows.txt"), os.path.join(self.root, f"{run}_out")
        with open(rows_file, "w") as f: f.write("\n".join(map(str, plan["rows"])))
        subprocess.run([sys.executable, TRAIN, "--model-dir", self.model, "--data", self.data, "--rows", rows_file,
                        "--seed", plan["seed"], "--out", out, "--ckpt-every", "10", "--device", "cpu"],
                       check=True, capture_output=True)
        if edit: edit(out)
        self.post(f"/runs/{run}/log", json={"files": {"log.jsonl": ["{}"]}})
        files = []
        for d, _, names in os.walk(out):
            for n in names:
                with open(os.path.join(d, n), "rb") as f:
                    files.append(("files", (os.path.relpath(os.path.join(d, n), out).replace(os.sep, "/"), f.read())))
        self.assertEqual(self.post(f"/runs/{run}/finish", files=files).status_code, 200)
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 200)
        return run

    def test_edited_adapter_is_rejected(self):
        def edit(out):
            last = sorted(d for d in os.listdir(out) if d.startswith("ckpt_"))[-1]
            p = os.path.join(out, last, "adapter.safetensors")
            t = load_file(p); k = sorted(t)[0]; t[k] = t[k].clone(); t[k].view(-1)[0] += 1e-3; save_file(t, p)
        run = self.train_and_upload(edit)
        self.assertEqual(self.svc.process(run), "reject")
        self.assertEqual(self.get("/runs/" + run).json()["result"]["reason"], "adapter differs at step 45")

    def test_crash_of_our_own_replay_is_checker_failed_and_every_attempt_is_kept(self):
        run = self.train_and_upload()
        good = self.svc.model_dir
        _ = self.svc.model_sha256                                              # cache the hash of the good folder first
        self.svc.model_dir = os.path.join(self.root, "no_such_model")          # our side breaks
        try:
            self.assertEqual(self.svc.process(run), "checker_failed")
        finally:
            self.svc.model_dir = good
        kinds = [e["kind"] for e in self.rec.entries(run)]
        self.assertEqual(kinds[-3:], ["checker_failed"] * 3)                   # 3 attempts, all on the record
        self.assertEqual(self.svc.process(run), "accept")                      # retry on healthy inputs; the earlier answers stay
        self.assertEqual([e["kind"] for e in self.rec.entries(run)][-4:], ["checker_failed"] * 3 + ["verdict"])


if __name__ == "__main__":
    unittest.main()
