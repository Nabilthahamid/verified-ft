"""The Start program against a FAKE server (it only records what it receives). Uses the tiny CPU model."""
import hashlib, json, os, stat, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tests.test_replay import make_tiny
from client import cli


def fake_server(state):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def reply(self, code, obj=None):
            body = json.dumps(obj or {}).encode()
            self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        def body(self): return self.rfile.read(int(self.headers.get("Content-Length", 0)))
        def do_POST(self):
            raw = self.body(); p = self.path
            if p == "/runs": return self.reply(200, {"run_id": "r1"})
            if p.endswith("/inputs"): state["inputs"] = raw; return self.reply(200)
            if p.endswith("/log"):
                if state.get("fail_logs"): return self.reply(500, {"detail": "boom"})
                state["logs"].append(json.loads(raw)["files"]); return self.reply(200)
            if p.endswith("/finish"): state["finish"] = raw; return self.reply(200)
            if p.endswith("/cancel"): state["cancel"] = json.loads(raw)["reason"]; state["cancel_paths"].append(p); return self.reply(200)
            self.reply(404)
        def do_GET(self):
            state["plan_calls"] += 1
            if state["plan_calls"] == 1: return self.reply(202)
            self.reply(200, state["plan"])
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        cls.model, cls.data, cls.n = make_tiny(cls.root)
        cls.code = os.path.join(cls.root, "code"); os.makedirs(cls.code)
        for name, text in {"main.py": "print('hi')", ".env": "SECRET=1"}.items():
            with open(os.path.join(cls.code, name), "w") as f: f.write(text)
        cls.flt = os.path.join(cls.root, "user_filter.py")
        with open(cls.flt, "w") as f: f.write("def select(rows):\n    return list(range(len(rows)))\n")
        with open(cli.TRAINER, "rb") as f: cls.thash = hashlib.sha256(f.read()).hexdigest()

    def setup_server(self, trainer_hash=None):
        self.state = {"logs": [], "cancel_paths": [], "plan_calls": 0, "plan": {"rows": list(range(self.n)), "seed": "ab" * 32,
                      "settings": {"ckpt_every": 10}, "trainer_sha256": trainer_hash or self.thash}}
        self.srv = fake_server(self.state)
        self.addCleanup(self.srv.server_close); self.addCleanup(self.srv.shutdown)
        return f"http://127.0.0.1:{self.srv.server_address[1]}"

    def go(self, url, **kw):
        kw.setdefault("state_dir", self.home)
        return cli.start(url, "tok", self.data, self.code, self.flt, self.model, {}, device="cpu",
                         poll=0.05, tick=0.3, heartbeat=0.5, open_site=False, say=lambda m: None, **kw)

    def setUp(self):
        self.home = tempfile.mkdtemp()

    def test_full_run_sends_log_pieces_then_the_files(self):
        run = self.go(self.setup_server())
        self.assertEqual(run, "r1"); self.assertEqual(self.state["plan_calls"], 2)       # 202 once, then go
        got = [l for piece in self.state["logs"] for l in piece.get("log.jsonl", [])]
        ck = [l for piece in self.state["logs"] for l in piece.get("checkpoints.jsonl", [])]
        self.assertEqual(len(got), 50); self.assertEqual(len(ck), 5)                     # every line sent once
        self.assertNotIn("cancel", self.state)
        body = self.state["finish"]
        self.assertIn(b"ckpt_000050/adapter.safetensors", body); self.assertIn(b"manifest.json", body)
        self.assertNotIn(b"SECRET=1", self.state["inputs"])                              # .env was not sent

    def test_cancel_closes_the_run_and_uploads_nothing(self):
        url = self.setup_server()
        self.go(url, cancelled=lambda: len(self.state["logs"]) >= 2)
        self.assertEqual(self.state["cancel"], "cancelled by the user"); self.assertNotIn("finish", self.state)

    def test_other_trainer_file_stops_before_training(self):
        self.go(self.setup_server("0" * 64))
        self.assertIn("trainer file", self.state["cancel"]); self.assertEqual(self.state["logs"], [])

    def test_user_who_does_not_confirm_sends_nothing(self):
        url = self.setup_server()
        self.assertIsNone(self.go(url, confirm=lambda files, skipped: False)); self.assertEqual(self.state["plan_calls"], 0)

    # ---- the user cannot interfere, and an interrupted run cannot be resumed ----
    def test_training_reads_a_private_read_only_copy_of_the_dataset(self):
        seen = {}
        real = cli.trainer_cmd
        def spy(trainer, model, data, rows, seed, out, dev, st):
            seen["path"] = data; seen["bytes"] = open(data, "rb").read(); seen["writable"] = bool(os.stat(data).st_mode & stat.S_IWUSR)
            return real(trainer, model, data, rows, seed, out, dev, st)
        cli.trainer_cmd = spy
        try: self.go(self.setup_server())
        finally: cli.trainer_cmd = real
        self.assertNotEqual(os.path.abspath(seen["path"]), os.path.abspath(self.data))
        self.assertEqual(seen["bytes"], open(self.data, "rb").read())              # exactly the bytes that were sent
        self.assertIn(b"main.py", self.state["inputs"]); self.assertFalse(seen["writable"])

    def test_environment_is_sent_with_the_inputs(self):
        self.go(self.setup_server())
        self.assertIn(b'name="env"', self.state["inputs"]); self.assertIn(b"python", self.state["inputs"]); self.assertIn(b"torch", self.state["inputs"])

    def test_a_second_run_on_the_same_pc_is_refused_while_one_is_active(self):
        from client.runlock import RunLock
        held = RunLock(self.home); self.assertTrue(held.acquire())
        try:
            self.assertIsNone(self.go(self.setup_server()))
            self.assertEqual(self.state["plan_calls"], 0)                          # nothing was sent
        finally: held.release()
        self.assertEqual(self.go(self.setup_server()), "r1")                         # after release it works

    def test_an_interrupted_earlier_run_is_closed_before_the_new_one_starts(self):
        from client.runlock import RunLock
        url = self.setup_server()
        dead = RunLock(self.home); dead.mark(url, "dead-run-id")                     # a process that died left this marker
        self.go(url)
        self.assertIn("/runs/dead-run-id/cancel", self.state["cancel_paths"])
        self.assertIsNone(RunLock(self.home).interrupted_run())                    # and the marker is gone after a clean finish

    def test_marker_is_kept_while_running_and_cleared_after_cancel(self):
        from client.runlock import RunLock
        url = self.setup_server(); during = []
        self.go(url, cancelled=lambda: (during.append(RunLock(self.home).interrupted_run()), len(self.state["logs"]) >= 1)[1])
        self.assertTrue(any(d and d["run_id"] == "r1" for d in during)); self.assertIsNone(RunLock(self.home).interrupted_run())

    def test_losing_the_server_mid_run_closes_the_run_instead_of_hanging(self):
        url = self.setup_server(); self.state["fail_logs"] = True
        self.go(url)
        self.assertIn("lost contact", self.state["cancel"]); self.assertNotIn("finish", self.state)

    def test_a_pc_whose_software_differs_from_the_replay_machine_is_stopped_before_training(self):
        from common.envinfo import fingerprint
        url = self.setup_server(); want = fingerprint("cpu"); want["torch"] = "0.0.1"
        self.state["plan"]["replay_env"] = want
        self.go(url)
        self.assertIn("software differs", self.state["cancel"]); self.assertIn("torch", self.state["cancel"]); self.assertEqual(self.state["logs"], [])

    def test_a_matching_fingerprint_trains_normally(self):
        from common.envinfo import fingerprint
        url = self.setup_server(); self.state["plan"]["replay_env"] = fingerprint("cpu")
        self.assertEqual(self.go(url), "r1"); self.assertNotIn("cancel", self.state); self.assertIn("finish", self.state)


if __name__ == "__main__":
    unittest.main()
