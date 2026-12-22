"""The shared model: versions on the model contract (server/model_gov.py), the routes, the client (client/model.py),
and the whole loop end to end: train on version 1 -> accepted -> selected (the selection key proposes and approves) ->
version 2 -> downloaded -> trained -> accepted. The selection rule itself is tested in tests/test_selection.py.
Real pieces: the client, the HTTP server, the replay (in the jail on Windows), the trainer of the project template on a
tiny model. Stand-ins: an in-memory chain and IPFS. Test team keys are made here and never saved."""
import hashlib, json, os, shutil, sys, tempfile, threading, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import requests
import uvicorn
from eth_account import Account
from web3 import Web3, EthereumTesterProvider

from client import model as cm
from client.project_run import start_project
from common import govrecord as gr
from common import model_store
from common import model_version as mv
from common.chainrecord import canonical
from common.crypt import encrypt, new_key
from common.govrecord import GovRecord, advance
from sandbox import appcontainer
from server.app import create_app
from server.errors import HttpError
from server.ipfs import MemoryIpfs
from server.model_gov import ModelGovernance, accepted_run
from server.model_routes import make
from server.selection import Selection, selector_key
from tests.govtools import DISC, VOTE, DELAY
from tests.test_model_version import lora, tiny_model
from tests.test_project import TEMPLATE, plain_runner
from tests.test_server import Base, free_port

ROOT_REPO, ROOT_COMMIT = "local/tiny", "1" * 40


def deploy(w3, ipfs, v1, teams, unanimous=False):
    body = canonical(v1)
    return GovRecord.deploy(w3, w3.eth.accounts[0], [k.address for k in teams], bytes.fromhex(mv.manifest_hash(v1)),
                            ipfs.add(body), DISC, VOTE, DELAY, unanimous=unanimous)


def vote_through(w3, models, keys, pid, file_hash, lock=None):
    """All teams vote yes; the server's loop finishes and activates."""
    from contextlib import nullcontext
    lock = lock or nullcontext()
    with lock:
        advance(w3, DISC + 1)
    for k in keys:
        g = models.gov
        models.vote(pid, {"yes": True, "team": k.address,
                          "signature": gr.sign_vote(k.key, g.address, g.chain_id, pid, True, bytes.fromhex(file_hash)).hex()})
    with lock:
        advance(w3, VOTE + 1)
    assert models.tick() == ("finish", pid)
    with lock:
        advance(w3, DELAY + 1)
    assert models.tick() == ("activate", pid)


class Unit(unittest.TestCase):
    """ModelGovernance with a stand-in run source."""
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.store = os.path.join(self.d, "store")
        base = tiny_model(os.path.join(self.d, "base"))
        self.v1_dir = model_store.add(ROOT_REPO, ROOT_COMMIT, base, self.store)
        self.v1 = mv.first("tiny-line", ROOT_REPO, ROOT_COMMIT, self.v1_dir)
        self.w3, self.ipfs = Web3(EthereumTesterProvider()), MemoryIpfs()
        self.keys = [Account.create() for _ in range(3)]
        self.gov = deploy(self.w3, self.ipfs, self.v1, self.keys)
        self.runs = {}
        self.models = ModelGovernance(self.gov, self.ipfs, self.store, self.source, license_text="LICENSE TEXT\n")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def source(self, run_id, token):
        if run_id not in self.runs or self.runs[run_id][0] != token:
            raise HttpError(404, "no such run")
        return self.runs[run_id][1]

    def add_run(self, run_id, base_dir, base_manifest, seed=1, token="tok"):
        ad = os.path.join(self.d, f"ad-{run_id}")
        lora(base_dir, ad, seed=seed)
        files = {}
        for n in os.listdir(ad):
            with open(os.path.join(ad, n), "rb") as f:
                files[n] = f.read()
        base = {k: base_manifest["model"][k] for k in ("hf_repo", "commit", "sha256")}
        self.runs[run_id] = (token, {"base": base, "files": files})

    def propose(self, prepared, key=None):
        k = key or self.keys[0]
        g = self.gov
        sig = gr.sign_propose(k.key, g.address, g.chain_id, g.nonce(k.address), prepared["base_version"],
                              bytes.fromhex(prepared["file_hash"]), prepared["cid"])
        return self.models.propose({**{x: prepared[x] for x in ("base_version", "file_hash", "cid")},
                                    "team": k.address, "signature": sig.hex()})

    def test_a_voted_run_becomes_the_next_version(self):
        self.add_run("r1", self.v1_dir, self.v1)
        prep = self.models.prepare("r1", "tok")
        self.assertEqual(prep["change"]["version"], 2)
        out = self.propose(prep)
        self.assertEqual(self.models.check_base({"hf_repo": ROOT_REPO, "commit": ROOT_COMMIT}), None)   # not yet active
        vote_through(self.w3, self.models, self.keys, out["proposal_id"], prep["file_hash"])
        n, v2, h2 = self.models.active()
        self.assertEqual(n, 2)
        self.assertEqual(v2["model"]["hf_repo"], "local/tiny-line")
        self.assertIn("python -m client.model use", self.models.check_base({"hf_repo": ROOT_REPO, "commit": ROOT_COMMIT}))
        self.assertIsNone(self.models.check_base({"hf_repo": v2["model"]["hf_repo"], "commit": v2["model"]["commit"]}))
        path, meta = self.models.file_path(2, "model.safetensors")
        self.assertTrue(os.path.isfile(path))
        with open(os.path.join(os.path.dirname(path), "LICENSE.txt")) as f:
            self.assertEqual(f.read(), "LICENSE TEXT\n")
        self.assertEqual(self.models.adapter_file(2, "adapter_config.json"), self.runs["r1"][1]["files"]["adapter_config.json"])
        # the chain goes on: a run trained on version 2 makes version 3
        self.add_run("r2", self.models.model_dir(v2), v2, seed=2)
        prep3 = self.models.prepare("r2", "tok")
        vote_through(self.w3, self.models, self.keys, self.propose(prep3)["proposal_id"], prep3["file_hash"])
        self.assertEqual(self.models.active()[0], 3)
        self.assertEqual([v["run_id"] for v in self.models.versions()["versions"]], [None, "r1", "r2"])

    def test_refusals(self):
        self.add_run("r1", self.v1_dir, self.v1)
        with self.assertRaises(HttpError) as e:
            self.models.prepare("r1", "someone-else")
        self.assertEqual(e.exception.status, 404)
        self.runs["bad"] = ("tok", {"base": dict(self.runs["r1"][1]["base"]), "files": {"notes.json": b"{}"}})
        with self.assertRaises(HttpError) as e:
            self.models.prepare("bad", "tok")
        self.assertEqual(e.exception.status, 422)
        other = dict(self.runs["r1"][1]["base"], commit="2" * 40)
        self.runs["old"] = ("tok", {"base": other, "files": self.runs["r1"][1]["files"]})
        with self.assertRaises(HttpError) as e:
            self.models.prepare("old", "tok")
        self.assertEqual(e.exception.status, 409)
        with self.assertRaises(HttpError) as e:
            self.models.add_file(b"{}")
        self.assertEqual(e.exception.status, 405)

    def test_only_a_run_that_passed_the_constitution_check_can_be_proposed(self):
        class Checker:
            passed = set()
            def eligible(self, run_id):
                return (True, "") if run_id in self.passed else (False, "this run did not pass the constitution check")
        self.add_run("r1", self.v1_dir, self.v1)
        prep = self.models.prepare("r1", "tok")                    # made before the check was turned on
        self.models.checker = Checker()
        with self.assertRaises(HttpError) as e:
            self.models.prepare("r1", "tok")
        self.assertEqual((e.exception.status, e.exception.message), (409, "this run did not pass the constitution check"))
        with self.assertRaises(HttpError) as e:                     # a file made earlier or elsewhere is refused too
            self.propose(prep)
        self.assertEqual(e.exception.status, 409)
        Checker.passed.add("r1")
        self.assertEqual(self.propose(self.models.prepare("r1", "tok"))["proposal_id"], 1)

    def test_a_proposal_must_be_a_manifest_built_here(self):
        self.add_run("r1", self.v1_dir, self.v1)
        prep = self.models.prepare("r1", "tok")
        m = json.loads(self.ipfs.get(prep["cid"]))
        m["model"]["files"]["model.safetensors"]["sha256"] = "0" * 64              # claims other weights
        m["model"]["sha256"] = mv.table_hash(m["model"]["files"])
        body = canonical(m)
        forged = {"base_version": 1, "file_hash": mv.manifest_hash(m), "cid": self.ipfs.add(body)}
        with self.assertRaises(HttpError) as e:
            self.propose(forged)
        self.assertEqual(e.exception.status, 502)                    # the model the server holds does not match it
        self.assertEqual(self.gov.proposal_count(), 0)

    def test_tampered_ipfs_is_noticed(self):
        self.add_run("r1", self.v1_dir, self.v1)
        prep = self.models.prepare("r1", "tok")
        vote_through(self.w3, self.models, self.keys, self.propose(prep)["proposal_id"], prep["file_hash"])
        m = self.models.version(2)["manifest"]
        cid = m["update"]["adapter_files"]["adapter.safetensors"]["cid"]
        self.ipfs.blobs[cid] = b"changed"
        with self.assertRaises(HttpError) as e:
            self.models.adapter_file(2, "adapter.safetensors")
        self.assertEqual(e.exception.status, 502)
        self.ipfs.blobs[self.gov.version(2)["cid"]] = b"{}"                      # the manifest itself
        with self.assertRaises(HttpError) as e:
            self.models.version(2)
        self.assertEqual(e.exception.status, 502)


class AcceptedRun(unittest.TestCase):
    """accepted_run reads the adapter exactly as the replay does, and only from an accepted, submitted run."""
    def service(self, kinds, result="accept", mode="project"):
        ipfs, run_id = MemoryIpfs(), "a" * 32
        key = new_key()
        data = {"final/adapter.safetensors": b"A", "final/adapter_config.json": b"{}", "final/log.jsonl": b"L"}
        fin = {"files": {n: {"sha256": hashlib.sha256(d).hexdigest(), "cid": ipfs.add(encrypt(key, d, run_id, f"file/{n}"))}
                         for n, d in data.items()}}
        payloads = {"locked": {"mode": mode, "base_model": {"hf_repo": "x/y"}, "key_cid": "k"}, "finished": fin,
                    "verdict": {"result": result}}

        class S:
            def _mine(self, rid, token):
                if token != "tok": raise HttpError(404, "no such run")
            def _entries(self, rid): return [{"kind": k} for k in kinds]
            def _payload(self, rid, kind, ents=None): return payloads[kind]
            def _run_key(self, rid, locked=None): return key
        s = S(); s.ipfs = ipfs
        return s, run_id

    def test_reads_only_the_adapter(self):
        s, rid = self.service(["started", "locked", "finished", "submitted", "verdict"])
        got = accepted_run(s, rid, "tok")
        self.assertEqual(got["files"], {"adapter.safetensors": b"A", "adapter_config.json": b"{}"})

    def test_refusals(self):
        for kinds, result, mode, code in [(["started", "locked", "finished"], "accept", "project", 409),
                                          (["started", "locked", "finished", "submitted", "verdict"], "reject", "project", 409),
                                          (["started", "locked", "finished", "submitted", "verdict"], "accept", "builtin", 409)]:
            s, rid = self.service(kinds, result, mode)
            with self.assertRaises(HttpError) as e:
                accepted_run(s, rid, "tok")
            self.assertEqual(e.exception.status, code)
        s, rid = self.service(["started", "locked", "finished", "submitted", "verdict"])
        with self.assertRaises(HttpError) as e:
            accepted_run(s, rid, "not-the-owner")
        self.assertEqual(e.exception.status, 404)


class EndToEnd(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.store = os.path.join(cls.root, "server-models")
        cls.v1_dir = model_store.add(ROOT_REPO, ROOT_COMMIT, cls.model, cls.store)
        cls.svc.models = cls.store
        if not appcontainer.available():
            cls.svc.runner = plain_runner
        master = os.urandom(32)                                   # a test master key, never saved
        selector = Account.from_key(selector_key(master))
        cls.v1 = mv.first("tiny-line", ROOT_REPO, ROOT_COMMIT, cls.v1_dir)
        with cls.svc.chain_lock:
            gov = deploy(cls.rec.w3, cls.ipfs, cls.v1, [selector], unanimous=True)
        cls.models = make(cls.svc, gov)
        cls.selection = Selection(cls.models, None, os.path.join(cls.root, "selection"), master, [], None)
        port = free_port()
        cls.server2 = uvicorn.Server(uvicorn.Config(create_app(cls.svc, background=False, models=cls.models), port=port,
                                                    log_level="error"))
        threading.Thread(target=cls.server2.run, daemon=True).start()
        cls.url = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try: requests.get(cls.url + "/docs", timeout=1); break
            except requests.ConnectionError: time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.server2.should_exit = True
        super().tearDownClass()

    def project(self, base):
        p = tempfile.mkdtemp(dir=self.root)
        shutil.copytree(TEMPLATE, p, dirs_exist_ok=True)
        with open(os.path.join(p, "vft.json")) as f:
            vft = json.load(f)
        vft["base_model"] = base
        with open(os.path.join(p, "vft.json"), "w") as f:
            json.dump(vft, f)
        with open(os.path.join(p, "configs", "train.yaml")) as f:
            cfg = f.read()
        with open(os.path.join(p, "configs", "train.yaml"), "w") as f:
            f.write(cfg.replace("steps: 60", "steps: 6"))
        return p

    def train(self, project, tok, models):
        said = []
        run = start_project(self.url, tok, project, models, say=said.append, device="cpu", poll=0.2, tick=0.2,
                            open_site=False, state_dir=tempfile.mkdtemp(dir=self.root))
        return run, "\n".join(said)

    def accept(self, run, tok):
        r = requests.post(f"{self.url}/runs/{run}/submit", headers={"Authorization": f"Bearer {tok}"}, timeout=60)
        self.assertEqual(r.status_code, 200, r.text)
        self.svc.process(run)
        return requests.get(f"{self.url}/runs/{run}", headers={"Authorization": f"Bearer {tok}"}, timeout=60).json()["result"]["result"]

    def test_the_whole_loop(self):
        a, b = "token-team-a", "token-team-b"
        for t in (a, b):
            self.svc.add_user(t)
        srv_a, srv_b, anon = cm.Server(self.url, a), cm.Server(self.url, b), cm.Server(self.url, "")
        # 1. team A trains version 1 and its run is accepted
        p1 = self.project({"hf_repo": ROOT_REPO, "commit": ROOT_COMMIT})
        run1, said = self.train(p1, a, self.store)
        self.assertEqual(self.accept(run1, a), "accept", said)
        # 2. the selection key proposes the selected run and approves it (the only member, unanimous rule)
        self.assertEqual(requests.post(f"{self.url}/models/propose", json={}, timeout=10).status_code, 404)  # no team route
        self.select(run1)
        g = cm.show(anon, say=lambda *_: None)
        self.assertEqual(g["active_version"], 2)
        self.assertEqual(g["versions"][-1]["run_id"], run1)
        # 3. version 1 can no longer be trained on this server
        run_old, said = self.train(self.project({"hf_repo": ROOT_REPO, "commit": ROOT_COMMIT}), b, self.store)
        self.assertIn("client.model use", said)
        # 4. downloading needs a token
        with self.assertRaises(cm.ModelClientError):
            cm.pull(anon, 2, os.path.join(self.root, "anon-store"), say=lambda *_: None)
        # 5. team B points its project at the active version and trains with an empty model store:
        #    Train downloads version 2 from this server by itself
        p2 = self.project({"hf_repo": ROOT_REPO, "commit": ROOT_COMMIT})
        cm.use(srv_b, p2, os.path.join(self.root, "b-store-1"), say=lambda *_: None)
        with open(os.path.join(p2, "vft.json")) as f:
            self.assertEqual(json.load(f)["base_model"]["hf_repo"], "local/tiny-line")
        fresh = os.path.join(self.root, "b-store-2")
        run2, said = self.train(p2, b, fresh)
        self.assertIn("saved and checked", said)
        self.assertEqual(self.accept(run2, b), "accept", said)
        # 6. anyone with a token can rebuild version 2 from version 1 and the selected adapter and get the same files
        self.assertTrue(cm.rebuild(srv_b, 2, os.path.join(self.root, "b-store-3"), say=lambda *_: None))
        # 7. run 1 was trained on version 1, so it cannot become version 3
        with self.assertRaises(HttpError) as e:
            self.selection.propose(run1)
        self.assertEqual(e.exception.status, 409)
        # 8. team B's run on version 2 becomes version 3
        self.select(run2)
        self.assertEqual(cm.show(anon, say=lambda *_: None)["active_version"], 3)

    def select(self, run_id):
        out = self.selection.propose(run_id)
        with self.svc.chain_lock:
            advance(self.rec.w3, DISC + 1)
        self.selection.approve(out["proposal_id"])
        for wait in (VOTE + 1, DELAY + 1):
            with self.svc.chain_lock:
                advance(self.rec.w3, wait)
            self.models.tick()


if __name__ == "__main__":
    unittest.main()
