"""PLAN step S9: HTTPS for other PCs, the drand signature, and the replay queue.
Run:  python -m unittest tests.test_security -v"""
import hashlib, json, os, shutil, socket, subprocess, sys, tempfile, threading, time, unittest
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
import requests
import uvicorn
from client.project_run import start_project
from common import connection, model_store
from server import drand, tls
from server.app import create_app
from tests import test_rules
from tests.test_project import COMMIT
from tests.test_server import Base

# two real answers of the drand quicknet chain, copied from api.drand.sh
GOOD = {1000000: {"round": 1000000, "randomness": "b22aad4794f7451896f7a371aa46106fd84d919f3f569acd5b2fddf1d1440af3",
                  "signature": "83ad29e4c409f9470fc2ef02f90214df49e02b441a1a241a82d622d9f608ef98fd8b11a029f1bee9d9e83b45088abe72"},
        1000001: {"round": 1000001, "randomness": "9f45f439afd81e9846b3b4dc5e3e6051922c73c8459d18e9d507b52ddbd884ff",
                  "signature": "a5bd91e5e2d8c0bf51bffdfad87eef34348fd9c0b2df2bee39db90bdef7e1399b1a77bb2fe98b24d84c0936a306c4218"}}


class Drand(unittest.TestCase):
    def get(self, rnd, answer):
        return drand.get(f"/public/{rnd}", read=lambda url: answer)

    def test_known_good_values_pass(self):
        for rnd, answer in GOOD.items():
            self.assertEqual(self.get(rnd, answer)["randomness"], answer["randomness"])
        seed = drand.make_seed("lock", 1000000, lambda path: drand.get(path, read=lambda url: GOOD[1000000]))
        self.assertEqual(len(seed), 64)

    def test_forged_values_are_refused(self):
        good, other = GOOD[1000000], GOOD[1000001]
        chosen = bytes.fromhex(good["signature"][:-2] + "00")
        forged = {
            "a chosen random number": {**good, "randomness": "00" * 32},
            "the real answer of another round": other,
            "a made-up signature with a matching random number": {"signature": chosen.hex(), "randomness": hashlib.sha256(chosen).hexdigest()},
            "no signature": {"randomness": good["randomness"]},
            "rubbish": {"signature": "zz", "randomness": "zz"},
        }
        for what, answer in forged.items():
            with self.subTest(what), self.assertRaises(drand.ForgedBeacon):
                self.get(1000000, answer)


class Address(unittest.TestCase):
    def test_plain_http_only_on_this_pc(self):
        for ok in ("http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000", "https://192.168.1.5:8443", "https://example.org"):
            connection.check_address(ok)
        for bad in ("http://192.168.1.5:8000", "http://example.org", "http://127.0.0.1.example.org", "ftp://127.0.0.1", "127.0.0.1:8000"):
            with self.subTest(bad), self.assertRaises(ValueError):
                connection.check_address(bad)

    def test_the_demo_server_refuses_to_serve_a_network_without_encryption(self):
        r = subprocess.run([sys.executable, "-W", "ignore", os.path.join(ROOT, "scripts", "demo_server.py"), "--host", "0.0.0.0"],
                           capture_output=True, text=True, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("only runs on this PC", r.stderr)


class Https(Base):
    """The real server behind HTTPS with its own certificate, used by the real client."""
    write = test_rules.Rules.write
    project = test_rules.Rules.project

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.store = os.path.join(cls.root, "models")
        model_store.add("local/tiny", COMMIT, cls.model, cls.store)
        cls.svc.models = cls.store
        cls.crt, key, _ = tls.certificate(os.path.join(cls.root, "tls"), [])
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.https = uvicorn.Server(uvicorn.Config(create_app(cls.svc, background=False), host="127.0.0.1", port=port,
                                                  ssl_certfile=cls.crt, ssl_keyfile=key, lifespan="off", log_level="error"))
        threading.Thread(target=cls.https.run, daemon=True).start()
        cls.secure = f"https://127.0.0.1:{port}"
        for _ in range(200):
            if cls.https.started:
                break
            time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.https.should_exit = True
        super().tearDownClass()

    def setUp(self):
        self.tok = "token-" + self.id()
        self.svc.add_user(self.tok)
        self.before = os.environ.get("REQUESTS_CA_BUNDLE")

    def tearDown(self):
        if self.before is None:
            os.environ.pop("REQUESTS_CA_BUNDLE", None)
        else:
            os.environ["REQUESTS_CA_BUNDLE"] = self.before

    def test_without_the_certificate_the_client_refuses(self):
        said = []
        run = start_project(self.secure, self.tok, self.project(), self.store, say=said.append, device="cpu", open_site=False,
                            state_dir=tempfile.mkdtemp(dir=self.root))
        self.assertIsNone(run)
        self.assertIn("certificate", "\n".join(said))

    def test_with_the_certificate_a_whole_run_works(self):
        connection.trust(self.crt)
        said = []
        run = start_project(self.secure, self.tok, self.project(), self.store, say=said.append, device="cpu", poll=0.2, tick=0.2,
                            open_site=False, state_dir=tempfile.mkdtemp(dir=self.root))
        r = requests.get(f"{self.secure}/runs/{run}", headers={"Authorization": f"Bearer {self.tok}"}, timeout=60)
        self.assertEqual(r.json()["state"], "finished", "\n".join(said))

    def test_the_client_never_sends_the_token_unencrypted_to_another_pc(self):
        said = []
        self.assertIsNone(start_project("http://192.0.2.7:8000", self.tok, self.project(), self.store, say=said.append, device="cpu",
                                        open_site=False, state_dir=tempfile.mkdtemp(dir=self.root)))
        self.assertIn("https://", "\n".join(said))

    @unittest.skipUnless(shutil.which("node") and os.path.exists(os.path.join(ROOT, "extension", "out", "lib.js")), "needs node and a built extension")
    def test_the_extension_trusts_only_that_certificate(self):
        script = """const fs = require("fs"); const { Api, fetchTrusting } = require(process.argv[1]);
const [server, token, crt] = process.argv.slice(2);
(async () => {
  const good = await new Api(server, token, fetchTrusting(fs.readFileSync(crt))).runs();
  let refused = false;
  try { await new Api(server, token).runs(); } catch { refused = true; }
  console.log(JSON.stringify({ runs: good.length, refused }));
})();"""
        r = subprocess.run(["node", "-e", script, os.path.join(ROOT, "extension", "out", "lib.js"), self.secure, self.tok, self.crt],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(r.stdout), {"runs": 0, "refused": True}, r.stderr)

    def test_share_opens_an_https_door_and_prints_what_to_send(self):
        import contextlib, io
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        from run_server import share
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            server, thread, crt = share(create_app(self.svc, background=False), tempfile.mkdtemp(dir=self.root), port, host="127.0.0.1")
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            self.assertEqual(requests.get(f"https://127.0.0.1:{port}/", verify=crt, timeout=30).status_code, 200)
            with self.assertRaises(requests.ConnectionError):
                requests.get(f"http://127.0.0.1:{port}/", timeout=30)          # no unencrypted way in
            for word in ("the certificate", "fingerprint", "token", "trust"):
                self.assertIn(word, said.getvalue())
        finally:
            server.should_exit = True
            thread.join(timeout=10)

    def test_the_certificate_is_kept_and_remade_only_for_a_new_address(self):
        folder = tempfile.mkdtemp(dir=self.root)
        self.assertTrue(tls.certificate(folder, ["192.0.2.1"])[2])
        self.assertFalse(tls.certificate(folder, ["192.0.2.1"])[2])
        self.assertTrue(tls.certificate(folder, ["192.0.2.2"])[2])


class Queue(Base):
    def setUp(self):
        while not self.svc.jobs.empty():
            self.svc.jobs.get()

    def test_position_in_the_queue(self):
        for rid in ("a", "b", "c"):
            self.svc.jobs.put(rid)
        try:
            self.assertEqual([self.svc.queue_ahead(r) for r in "abc"], [0, 1, 2])
            self.svc.replaying = "now"
            self.assertEqual([self.svc.queue_ahead(r) for r in ("now", "a", "b", "c")], [0, 1, 2, 3])
        finally:
            self.svc.replaying = None
            while not self.svc.jobs.empty():
                self.svc.jobs.get()

    def test_a_waiting_run_shows_its_position_and_survives_a_restart(self):
        self.tok = "token-queue"
        self.svc.add_user(self.tok)
        run = self.post("/runs").json()["run_id"]
        from client.project_run import read_project
        from common import project_files as pf
        store = os.path.join(self.root, "models")
        model_store.add("local/tiny", COMMIT, self.model, store)
        self.svc.models = store
        self.write, self.project = test_rules.Rules.write.__get__(self), test_rules.Rules.project.__get__(self)
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(read_project(self.project())[1]))})
        self.assertEqual(r.status_code, 200, r.text)
        self.wait_state(run, "seed_made")
        self.assertEqual(self.post(f"/runs/{run}/finish", files=[("files", ("final/result.json", b"{}"))]).status_code, 200)
        self.svc.jobs.put("someone-else")
        self.post(f"/runs/{run}/submit")
        try:
            self.assertEqual(self.get(f"/runs/{run}/trace").json()["summary"]["queue_ahead"], 1)
        finally:
            while not self.svc.jobs.empty():
                self.svc.jobs.get()
        self.svc.recover()                                        # a restart: the waiting run is queued again
        self.assertIn(run, list(self.svc.jobs.queue))


if __name__ == "__main__":
    unittest.main()
