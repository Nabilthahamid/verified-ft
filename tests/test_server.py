"""The server's run rules on an in-memory chain, an in-memory IPFS and a fake drand: who may do what, in which order,
and what happens to runs that go quiet. Base is the shared set-up of every test that needs a running server.
Run:  python -m unittest tests.test_server -v"""
import hashlib, os, socket, sys, tempfile, threading, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests, uvicorn
from web3 import Web3, EthereumTesterProvider
from common.chainrecord import ChainRecord
from common.crypt import new_key
from server.app import create_app
from server.ipfs import MemoryIpfs
from server.service import Service
from tests.tiny import make_tiny


class FakeDrand:
    def __init__(self): self.ready = True
    def future_round(self, seconds_ahead=60): return 7
    def make_seed(self, lock_hash, rnd):
        if not self.ready: raise RuntimeError("round not published yet")
        return hashlib.sha256(f"{lock_hash}|{rnd}|fake".encode()).hexdigest()


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Base(unittest.TestCase):
    @staticmethod
    def _locked(fn, lock):
        def call(*a, **k):
            with lock: return fn(*a, **k)
        return call

    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        cls.model = make_tiny(cls.root)
        w3 = Web3(EthereumTesterProvider())
        cls.rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
        cls.ipfs, cls.drand, cls.now = MemoryIpfs(), FakeDrand(), [1000.0]
        cls.svc = Service(cls.rec, cls.ipfs, new_key(), os.path.join(cls.root, "work"), device="cpu",
                          idle_seconds=120, drand=cls.drand, clock=lambda: cls.now[0], seed_wait=30, pieces_per_entry=3)
        for name in ("state", "open_run", "runs_of", "entries", "verify", "add_user", "start", "append"):
            setattr(cls.rec, name, cls._locked(getattr(cls.rec, name), cls.svc.chain_lock))   # eth-tester is not thread-safe
        cls.tok, cls.tok2 = "token-one", "token-two"
        for t in (cls.tok, cls.tok2): cls.svc.add_user(t)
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
            h = self.rec.open_run(self.svc.owner(t))
            if not any(h): continue
            rid = self.svc.run_id_of(h); kind = self.rec.state(rid)[0]
            if kind in ("started", "locked", "rows_picked", "seed_made", "log_piece"): self.svc._close(rid, "test cleanup")
            elif kind == "submitted": self.svc.process(rid)
            else: self.post(f"/runs/{rid}/delete", tok=t)


class Rules(Base):
    def tearDown(self): self.close_open_run()

    def test_html_page_for_a_browser(self):
        r = requests.get(self.url + "/runs", headers={"Accept": "text/html"})
        self.assertEqual(r.status_code, 200); self.assertIn("Verified Fine-Tuning", r.text)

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

    def test_idle_run_is_closed_by_the_timer_and_stays_closed(self):
        run = self.post("/runs").json()["run_id"]
        self.now[0] += 119; self.svc.sweep(); self.assertEqual(self.kind(run), "started")
        self.now[0] += 5; self.svc.sweep(); self.assertEqual(self.kind(run), "closed")
        self.assertEqual(self.get(f"/runs/{run}/plan").status_code, 410)
        self.assertEqual(self.post(f"/runs/{run}/cancel", json={}).status_code, 409)

    def test_restart_closes_open_runs(self):
        run = self.post("/runs").json()["run_id"]
        fresh = Service(self.rec, self.ipfs, self.svc.master, os.path.join(self.root, "w2"), device="cpu",
                        drand=self.drand, clock=lambda: self.now[0])
        self.assertEqual(fresh.recover(), [run]); self.assertEqual(self.kind(run), "closed")


if __name__ == "__main__":
    unittest.main()
