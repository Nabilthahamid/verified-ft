"""The real nodes (Kubo and anvil) with data on disk: add, pin, unpin, gc, and the restart test.
Needs:  python scripts/get_nodes.py      Run:  python -m unittest tests.test_nodes"""
import json, os, shutil, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import requests
from client.project_run import read_project
from common import model_store, project_files as pf
from server import nodes
from server.ipfs import Ipfs
from tests.test_project import COMMIT, SIMPLE, TEMPLATE, plain_runner
from tests.test_replay import make_tiny
from tests.test_server import FakeDrand, free_port
from run_server import add_user, build
from sandbox import appcontainer


@unittest.skipUnless(nodes.installed(), "run scripts/get_nodes.py first")
class RealNodes(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.data = os.path.join(self.root, "server")
        self.running = []

    def tearDown(self):
        for n in self.running:
            n.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def start(self, rpc, ipfs):
        n = nodes.Nodes(self.data, rpc, ipfs).start()
        self.running.append(n)
        return n

    def test_add_pin_unpin_gc(self):
        n = self.start(free_port(), free_port())
        ipfs = Ipfs(n.ipfs_api, timeout=30)
        cid = ipfs.add(b"hello from the test")

        def pinned():
            return cid in requests.post(f"{n.ipfs_api}/pin/ls", timeout=30).json().get("Keys", {})
        self.assertTrue(pinned())
        ipfs.gc()
        self.assertEqual(ipfs.get(cid), b"hello from the test")      # pinned data survives gc
        ipfs.unpin(cid)
        ipfs.unpin(cid)                                              # a second time is not an error
        self.assertFalse(pinned())
        ipfs.gc()
        with self.assertRaises(requests.HTTPError):                  # really gone
            ipfs.get(cid)

    def test_data_survives_a_node_restart(self):
        rpc, port = free_port(), free_port()
        n = self.start(rpc, port)
        cid = Ipfs(n.ipfs_api).add(b"keep me")
        n.stop()
        n = self.start(rpc, port)
        self.assertEqual(Ipfs(n.ipfs_api).get(cid), b"keep me")

    def test_restart_old_runs_still_load(self):
        model, _, _ = make_tiny(self.root)
        store = os.path.join(self.root, "models")
        model_store.add("local/tiny", COMMIT, model, store)
        project = os.path.join(self.root, "project")
        shutil.copytree(TEMPLATE, project)
        with open(os.path.join(project, "vft.json")) as f:
            vft = json.load(f)
        vft["base_model"] = {"hf_repo": "local/tiny", "commit": COMMIT}
        with open(os.path.join(project, "vft.json"), "w") as f:
            json.dump(vft, f)
        with open(os.path.join(project, "src", "train.py"), "w") as f:
            f.write(SIMPLE)
        blob = pf.pack(read_project(project)[1])
        options = {"models": store, "drand": FakeDrand(), "seed_wait": 30}
        if not appcontainer.available():
            options["runner"] = plain_runner
        rpc, port = free_port(), free_port()

        def server():
            n, rec, svc = build(self.data, model, "cpu", rpc, port, **options)
            self.running.append(n)
            return n, rec, svc

        def token(name):
            with open(os.path.join(self.data, "tokens", f"{name}.txt")) as f:
                return f.read()

        def lock(svc, tok):
            run = svc.start_run(tok)
            svc.store_project(run, tok, blob)
            end = time.time() + 30
            while (plan := svc.plan(run, tok)) is None:
                self.assertLess(time.time(), end, "no seed")
                time.sleep(0.2)
            return run, plan["seed"]

        def train(svc, tok):
            run, seed = lock(svc, tok)
            svc.log(run, tok, {"log.jsonl": ['{"step": 1}']})
            svc.finish(run, tok, [("final/result.json", json.dumps({"seed": seed}).encode())])
            return run

        n, rec, svc = server()
        for name in ("alice", "bob"):
            add_user(svc, self.data, name)
        alice, bob = token("alice"), token("bob")
        checked = train(svc, alice)
        svc.submit(checked, alice)
        self.assertEqual(svc.process(checked), "accept")
        waiting = train(svc, alice)                          # finished, not yet submitted
        interrupted, _ = lock(svc, bob)                      # still open when the server dies
        before = svc.trace(checked, alice)
        svc.stop()
        n.stop()                                             # both nodes are killed, not shut down

        n, rec, svc = server()
        svc.recover()
        self.assertEqual({r["run_id"]: r["state"] for r in svc.list_runs(alice)}, {checked: "verdict", waiting: "finished"})
        after = svc.trace(checked, alice)
        self.assertTrue(after["chain_ok"], after["chain_message"])
        self.assertEqual(after, before)
        self.assertEqual([r["state"] for r in svc.list_runs(bob)], ["closed"])
        self.assertIn("restarted", svc.trace(interrupted, bob)["summary"]["closed_reason"])
        svc.submit(waiting, alice)                           # its encrypted files can still be read and replayed
        self.assertEqual(svc.process(waiting), "accept")
        files = [e for e in svc.trace(checked, alice)["entries"] if e["kind"] == "finished"][0]["payload"]["files"]
        svc.delete(checked, alice)                           # real unpin and gc
        with self.assertRaises(requests.HTTPError):
            svc.ipfs.get(files["final/result.json"]["cid"])
        self.assertEqual(svc.trace(checked, alice)["summary"]["state"], "deleted")
        svc.stop()


if __name__ == "__main__":
    unittest.main()
