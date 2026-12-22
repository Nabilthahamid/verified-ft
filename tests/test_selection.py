"""The selection step (server/selection.py): only ELIGIBLE models on the active shared version are ranked, the rule picks
the winner, the report is hash-chained and anchored, the winner is proposed by the selection key, and the certificate
binds the deployment tuple. Stand-ins: an in-memory chain and IPFS, a fake checker and fake models.
Test keys are made here and never saved."""
import json, os, shutil, tempfile, unittest

from eth_account import Account
from web3 import Web3, EthereumTesterProvider

from common import capability as cap
from common import model_store
from common import model_version as mv
from common.govrecord import advance
from server.errors import HttpError
from server.ipfs import MemoryIpfs
from server.model_gov import ModelGovernance
from server.selection import Selection, gate_version, selector_key
from tests.govtools import DISC, VOTE, DELAY
from tests.test_model_gov import ROOT_COMMIT, ROOT_REPO, deploy
from tests.test_model_version import lora, tiny_model


def items():
    return [{"task": t, "item_id": f"{t}-{i}", "prompt": f"{t} {i}",
             "gold": {"mmlu": "A", "gsm8k": "1", "ifeval": {"instructions": ["punctuation:no_comma"], "kwargs": [{}]},
                      "humaneval": {"prompt": "", "test": "", "entry_point": "f"}}[t]}
            for t in cap.TASKS for i in range(4)]


class Runner:
    """good=True answers every item right; good=False answers every item wrong."""
    def __init__(self, good):
        self.good = good

    def generate(self, prompt):
        task = prompt.split()[0]
        if not self.good:
            return "B" if task == "mmlu" else "Answer: 9" if task == "gsm8k" else "a, b" if task == "ifeval" else "x"
        return {"mmlu": "A", "gsm8k": "Answer: 1", "ifeval": "fine", "humaneval": "ok"}[task]

    def identity(self):
        return {"good": self.good}

    def close(self):
        pass


class Checker:
    def __init__(self, results):
        self.results = results

        class Gate:
            class loader:
                @staticmethod
                def active_version():
                    return 1
        self.gate = Gate()

    def eligible(self, rid):
        r = self.results.get(rid)
        return (True, "") if r == "ELIGIBLE" else (False, f"this run is {r}")

    def latest(self, rid, version=None):
        return {"result": self.results[rid], "hash": "c" * 64, "constitution_version": 1, "suite_hash": "s" * 64}


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        store = os.path.join(self.d, "store")
        self.v1_dir = model_store.add(ROOT_REPO, ROOT_COMMIT, tiny_model(os.path.join(self.d, "base")), store)
        self.v1 = mv.first("tiny-line", ROOT_REPO, ROOT_COMMIT, self.v1_dir)
        self.w3, self.ipfs = Web3(EthereumTesterProvider()), MemoryIpfs()
        self.master = os.urandom(32)
        self.gov = deploy(self.w3, self.ipfs, self.v1, [Account.from_key(selector_key(self.master))], unanimous=True)
        self.runs = {}
        self.models = ModelGovernance(self.gov, self.ipfs, store, lambda rid, tok: self.runs[rid])
        self.checker = Checker({"good": "ELIGIBLE", "weak": "ELIGIBLE", "bad": "REJECTED"})
        for i, rid in enumerate(("good", "weak", "bad")):
            ad = os.path.join(self.d, "ad-" + rid)
            lora(self.v1_dir, ad, seed=i + 1)
            files = {}
            for n in os.listdir(ad):
                with open(os.path.join(ad, n), "rb") as f:
                    files[n] = f.read()
            self.runs[rid] = {"base": {k: self.v1["model"][k] for k in ("hf_repo", "commit", "sha256")}, "files": files}
        self.sel = self.selection()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def selection(self):
        return Selection(self.models, self.checker, os.path.join(self.d, "sel"), self.master, items(),
                         lambda rid: Runner(rid == "good"), owner_of=lambda rid: "team-" + rid, run_code=lambda p: True)

    def base_of(self, rid):
        return self.runs[rid]["base"]

    def test_only_eligible_models_are_ranked_and_the_better_one_wins(self):
        rep = self.sel.select("V1", lambda: ["good", "weak", "bad"], self.base_of)
        self.assertEqual([c["name"] for c in rep["candidates"]], ["good", "weak"])
        self.assertEqual(rep["excluded"], [{"run_id": "bad", "reason": "this run is REJECTED"}])
        self.assertEqual((rep["winner"], rep["rule"]), ("good", "STATISTICALLY_SUPERIOR"))
        self.assertEqual(rep["candidates"][0]["team"], "team-good")
        self.assertEqual(rep["proposal"]["version"], 2)
        self.assertEqual(self.gov.proposal_count(), 1)
        self.assertEqual([a["kind"] for a in self.gov.anchors()], ["selection"])
        self.assertEqual(self.gov.anchors()[0]["args"]["hash"], rep["hash"])

    def test_the_logs_survive_a_restart_and_show_edits(self):
        self.sel.select("V1", lambda: ["good", "weak"], self.base_of)
        again = self.selection()
        self.assertEqual(len(again.reports), 1)
        self.assertEqual(len(again.capability), 2)                    # capability is not measured twice
        path = os.path.join(self.d, "sel", "selections.jsonl")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace('"winner": "good"', '"winner": "weak"'))
        with self.assertRaises(ValueError):
            self.selection()

    def test_activation_certificate_and_next_round(self):
        rep = self.sel.select("V1", lambda: ["good", "weak"], self.base_of)
        pid = rep["proposal"]["proposal_id"]
        with self.assertRaises(Exception):                            # the discussion window is still open
            self.sel.approve(pid)
        advance(self.w3, DISC + 1)
        self.sel.approve(pid)
        for wait in (VOTE + 1, DELAY + 1):
            advance(self.w3, wait)
            self.models.tick()
        self.assertEqual(self.models.active()[0], 2)

        class Policy:
            version, file_hash, policy_hash = 1, "f" * 64, "p" * 64
        cert = self.sel.certify(2, {"model": "judge"}, "s" * 64, Policy, {"run_id": "good", "verdict": "accept"})
        self.assertEqual((cert["status"], cert["run_id"], cert["gate_version"]), ("CERTIFIED", "good", gate_version()))
        self.assertEqual(cert["selection_record"], rep["hash"])
        self.assertEqual(json.loads(self.ipfs.get(cert["cid"]))["suite_hash"], "s" * 64)
        self.assertIn("certificate", [a["kind"] for a in self.gov.anchors()])
        # runs on version 1 can no longer be ranked: they are excluded, not compared
        nxt = self.sel.select("V1b", lambda: ["weak"], self.base_of)
        self.assertEqual((nxt["winner"], nxt["rule"]), (None, "NO_ELIGIBLE_MODEL"))
        self.assertIn("another shared version", nxt["excluded"][0]["reason"])

    def test_a_rejected_run_cannot_be_merged_even_by_hand(self):
        self.models.checker = self.checker
        with self.assertRaises(HttpError) as e:
            self.sel.propose("bad")
        self.assertEqual(e.exception.status, 409)


if __name__ == "__main__":
    unittest.main()
