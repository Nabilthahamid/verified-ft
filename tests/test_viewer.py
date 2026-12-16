"""PLAN step S8: the read-only viewer. Run:  python -m unittest tests.test_viewer"""
import hashlib, io, json, os, shutil, subprocess, sys, tempfile, unittest, zipfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests
from client.project_run import read_project
from common import model_store, project_files as pf
from server import nodes
from server.app import create_app
from server.ipfs import Ipfs
from tests.test_project import COMMIT, SIMPLE, TEMPLATE, plain_runner
from tests.test_server import Base, free_port

CID_JS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server", "web", "static", "cid.js")

# Every route that is not a plain read. None of them changes anything that was already sent:
# they start a run, add to it, or end it.
WRITES = {"/account/invite", "/structure-check", "/runs", "/runs/{run_id}/inputs", "/runs/{run_id}/project", "/runs/{run_id}/log",
          "/runs/{run_id}/finish", "/runs/{run_id}/cancel", "/runs/{run_id}/submit", "/runs/{run_id}/delete",
          "/register"}                                          # makes an account; it cannot touch a run


class ViewerTests(Base):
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
        cls.files = read_project(project)[1]

    def setUp(self):
        self.tok = "token-" + self.id()
        self.svc.add_user(self.tok)

    def run_with_logs(self, finish=True):
        run = self.post("/runs").json()["run_id"]
        r = self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(self.files))})
        self.assertEqual(r.status_code, 200, r.text)
        self.wait_state(run, "seed_made")
        log = [json.dumps({"step": s, "loss": 2.0 / s}) for s in range(1, 21)] + ["not json <script>"]
        self.post(f"/runs/{run}/log", json={"files": {"log.jsonl": log, "alarms.jsonl": ['{"flag": "suspend_or_clock_jump"}']}})
        if finish:
            r = self.post(f"/runs/{run}/finish", files=[("files", ("final/result.json", b'{"ok": 1}'))])
            self.assertEqual(r.status_code, 200, r.text)
        return run

    def ok(self, path):
        r = self.get(path)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # ---------- nothing can be edited ----------
    def test_there_is_no_edit_route(self):
        posts = set()
        for route in create_app(self.svc, background=False).routes:
            methods = set(getattr(route, "methods", None) or ())
            self.assertEqual(methods & {"PUT", "PATCH", "DELETE"}, set(), route.path)
            if "POST" in methods:
                posts.add(route.path)
        self.assertEqual(posts, WRITES, "a new write route needs a very good reason")

    def test_edit_requests_are_refused(self):
        run = self.run_with_logs()
        for method in ("put", "patch", "delete"):
            for path in (f"/runs/{run}", f"/runs/{run}/file", f"/runs/{run}/contents"):
                r = requests.request(method, self.url + path, headers=self.H(), timeout=30)
                self.assertIn(r.status_code, (404, 405), f"{method} {path}")

    def test_what_was_sent_cannot_be_sent_again(self):
        run = self.run_with_logs()
        before = self.ok(f"/runs/{run}/contents")
        self.assertEqual(self.post(f"/runs/{run}/project", files={"codebase": ("p.zip", pf.pack(self.files))}).status_code, 409)
        self.assertEqual(self.post(f"/runs/{run}/log", json={"files": {"log.jsonl": ["x"]}}).status_code, 409)
        self.assertEqual(self.post(f"/runs/{run}/finish", files=[("files", ("final/result.json", b"{}"))]).status_code, 409)
        self.assertEqual(self.ok(f"/runs/{run}/contents"), before)

    # ---------- what the viewer shows ----------
    def test_code_data_and_results_are_shown(self):
        run = self.run_with_logs()
        paths = [f["path"] for f in self.ok(f"/runs/{run}/contents")["files"]]
        for want in ("code/src/train.py", "code/vft.json", "data/data/raw/data.jsonl", "result/final/result.json"):
            self.assertIn(want, paths)
        f = self.ok(f"/runs/{run}/file?path=code/src/train.py")
        self.assertEqual(f["text"].encode(), self.files["src/train.py"])
        self.assertEqual(f["sha256"], hashlib.sha256(self.files["src/train.py"]).hexdigest())

    def test_dataset_rows_and_facts(self):
        run = self.run_with_logs()
        r = self.ok(f"/runs/{run}/rows?path=data/data/raw/data.jsonl&offset=5&limit=3")
        raw = [l for l in self.files["data/raw/data.jsonl"].decode().splitlines() if l.strip()]
        self.assertEqual((r["total"], r["rows"]), (len(raw), raw[5:8]))
        self.assertEqual((r["facts"]["rows"], r["facts"]["duplicates"]), (len(raw), len(raw) - len(set(raw))))

    def test_logs_loss_curve_and_alarms(self):
        run = self.run_with_logs(finish=False)
        self.post(f"/runs/{run}/cancel")                          # logs of a run that was stopped are shown too
        l = self.ok(f"/runs/{run}/logs")
        self.assertEqual((l["total"], len(l["losses"]), l["losses"][1]), (21, 20, [2, 1.0]))
        self.assertEqual([a["flag"] for a in l["alarms"]], ["suspend_or_clock_jump"])

    def test_the_built_in_trainer_runs_can_be_viewed_too(self):
        run = self.post("/runs").json()["run_id"]
        zipped = io.BytesIO()
        with zipfile.ZipFile(zipped, "w") as z:
            z.writestr("main.py", "print(1)")
        with open(self.data, "rb") as f:
            dataset = f.read()
        r = self.post(f"/runs/{run}/inputs", data={"settings": "{}", "filter_kind": "menu"},
                      files={"dataset": ("d.jsonl", dataset), "codebase": ("c.zip", zipped.getvalue()), "filter": ("f.json", b'{"filters": []}')})
        self.assertEqual(r.status_code, 200, r.text)
        self.wait_state(run, "seed_made")
        self.assertEqual([f["path"] for f in self.ok(f"/runs/{run}/contents")["files"]], ["code/main.py", "data/dataset.jsonl"])

    # ---------- who can see it ----------
    def test_only_the_owner_can_look(self):
        run = self.run_with_logs()
        self.svc.add_user("someone-else")
        for path in ("contents", "file?path=code/vft.json", "rows?path=data/data/raw/data.jsonl", "logs", "stored"):
            self.assertEqual(self.get(f"/runs/{run}/{path}", tok="someone-else").status_code, 404, path)
            self.assertEqual(requests.get(f"{self.url}/runs/{run}/{path}", timeout=30).status_code, 401, path)

    def test_only_files_of_the_run_can_be_asked_for(self):
        run = self.run_with_logs()
        for path in ("code/../../server/service.py", "C:/Windows/win.ini", "code/nope.py", ""):
            self.assertEqual(self.get(f"/runs/{run}/file?path={path}").status_code, 404, path)

    # ---------- what is on IPFS ----------
    def test_every_stored_address_can_be_fetched_and_checked(self):
        run = self.run_with_logs()
        stored = self.ok(f"/runs/{run}/stored")["stored"]
        self.assertGreaterEqual(len(stored), 10)
        for s in stored:
            r = self.get(f"/runs/{run}/block/{s['cid']}")
            self.assertEqual(r.status_code, 200, s["what"])
            self.assertEqual(s["cid"], "mem" + hashlib.sha256(r.content).hexdigest())
            if "payload_hash" in s:
                self.assertEqual(hashlib.sha256(r.content).hexdigest(), s["payload_hash"])

    def test_other_addresses_are_not_given_out(self):
        run = self.run_with_logs()
        other = self.ipfs.add(b"somebody else's file")
        self.assertEqual(self.get(f"/runs/{run}/block/{other}").status_code, 404)
        listed = self.ok(f"/runs/{run}/stored")["stored"][0]["cid"]
        self.assertEqual(self.get(f"/runs/{run}/block/{listed}?cid={other}").status_code, 404)

    def test_after_delete_the_files_are_gone_and_the_page_says_so(self):
        run = self.run_with_logs()
        self.post(f"/runs/{run}/delete")
        for path in ("contents", "logs"):
            r = self.get(f"/runs/{run}/{path}")
            self.assertEqual(r.status_code, 410, path)
            self.assertIn("removed", r.text)
        self.assertTrue(self.ok(f"/runs/{run}/stored")["stored"])      # the record's entries are still there

    def test_the_pages_are_served(self):
        for name in ("viewer.js", "cid.js"):
            self.assertEqual(requests.get(f"{self.url}/static/{name}", timeout=30).status_code, 200)


# reads blocks from a folder and checks an address with the browser's own code
CHECK = """const CID = require(process.argv[1]), fs = require("fs"), path = require("path");
CID.verify(process.argv[2], async (c) => new Uint8Array(fs.readFileSync(path.join(process.argv[3], c))))
  .then((r) => console.log("OK", r.blocks), (e) => console.log("BAD", e.message));"""


@unittest.skipUnless(nodes.installed() and shutil.which("node"), "needs Kubo and Node.js")
class BrowserCheck(unittest.TestCase):
    def test_the_browser_code_checks_real_ipfs_addresses(self):
        root = tempfile.mkdtemp()
        n = nodes.Nodes(os.path.join(root, "server"), free_port(), free_port()).start()
        try:
            ipfs = Ipfs(n.ipfs_api)
            for data, many_blocks in ((b"small file", False), (os.urandom(3_000_000), True)):
                cid = ipfs.add(data)
                parts = ipfs.refs(cid)
                self.assertEqual(bool(parts), many_blocks)
                blocks = os.path.join(root, cid)
                os.makedirs(blocks)
                for c in {cid, *parts}:
                    with open(os.path.join(blocks, c), "wb") as f:
                        f.write(ipfs.block(c))

                def check():
                    return subprocess.run(["node", "-e", CHECK, CID_JS, cid, blocks], capture_output=True, text=True, timeout=60).stdout.split()
                self.assertEqual(check(), ["OK", str(len(parts) + 1)])
                victim = os.path.join(blocks, sorted(parts)[0] if parts else cid)
                with open(victim, "r+b") as f:                    # change one byte
                    f.seek(-1, os.SEEK_END)
                    last = f.read(1)
                    f.seek(-1, os.SEEK_END)
                    f.write(bytes([last[0] ^ 1]))
                self.assertEqual(check()[0], "BAD")
        finally:
            n.stop()
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
