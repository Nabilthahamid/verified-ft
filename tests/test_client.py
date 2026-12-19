"""One run per PC, and a run left open by a dead client is closed first. Runs against a FAKE server that only
records what it receives. Run:  python -m unittest tests.test_client"""
import json, os, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from client.cli import one_at_a_time
from client.runlock import RunLock


def fake_server(cancelled):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path.endswith("/cancel"):
                cancelled.append((self.path, json.loads(body)["reason"]))
            self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class T(unittest.TestCase):
    def setUp(self):
        self.home, self.cancelled, self.said = tempfile.mkdtemp(), [], []
        srv = fake_server(self.cancelled)
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def go(self, url=None):
        return one_at_a_time(url or self.url, {}, self.said.append, self.home, lambda lock: (lock.mark(self.url, "r1"), "r1")[1])

    def test_a_second_run_on_the_same_pc_is_refused_while_one_is_active(self):
        held = RunLock(self.home); self.assertTrue(held.acquire())
        try:
            self.assertIsNone(self.go())
            self.assertIn("already active", self.said[-1])
        finally:
            held.release()
        self.assertEqual(self.go(), "r1")                                              # after release it works

    def test_an_interrupted_earlier_run_is_closed_before_the_new_one_starts(self):
        RunLock(self.home).mark(self.url, "dead-run-id")                               # a process that died left this marker
        self.assertEqual(self.go(), "r1")
        self.assertEqual(self.cancelled[0][0], "/runs/dead-run-id/cancel")
        self.assertIn("interrupted", self.cancelled[0][1])

    def test_the_marker_stays_when_the_server_cannot_be_reached(self):
        RunLock(self.home).mark("http://127.0.0.1:9", "dead-run-id")                   # nothing listens on port 9
        self.assertIsNone(self.go("http://127.0.0.1:9"))
        self.assertEqual(RunLock(self.home).interrupted_run()["run_id"], "dead-run-id")   # closed at the next Start that reaches it

    def test_the_token_never_goes_unencrypted_to_another_pc(self):
        self.assertIsNone(self.go("http://192.0.2.1:8000"))
        self.assertIn("Could not start", self.said[-1])


if __name__ == "__main__":
    unittest.main()
