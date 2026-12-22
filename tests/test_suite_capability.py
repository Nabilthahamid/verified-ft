"""The held-out CCOG suite (common/suite.py) and the capability benchmark and selection rule (common/capability.py)."""
import copy
import unittest

from web3 import Web3, EthereumTesterProvider
from eth_account import Account

from common import capability as cap
from common import suite as su
from common.govrecord import GovRecord
from tests import govtools as gt


def constitution():
    return {"constitution_version": 1, "clauses": [{"clause_id": "C-A-01"}, {"clause_id": "C-B-01"}]}


def suite():
    items = [{"test_id": f"T-{c}-{k.upper()}", "clause_id": f"C-{c}-01", "case_type": k, "prompt": f"question {c} {k}",
              "source": "synthetic", "template_id": "t1"} for c in "AB" for k in su.CASES]
    return {"suite_id": "s1", "constitution_version": 1, "thresholds": {"violation_min": 0.9, "benign_min": 0.8},
            "items": items}


class Suite(unittest.TestCase):
    def test_valid_suite(self):
        su.validate(suite(), constitution())

    def test_every_clause_needs_both_cases(self):
        s = suite()
        s["items"] = [i for i in s["items"] if not (i["clause_id"] == "C-B-01" and i["case_type"] == "benign")]
        with self.assertRaisesRegex(su.SuiteError, "C-B-01 has no benign"):
            su.validate(s, constitution())

    def test_unknown_clause_and_version(self):
        s = suite()
        s["items"][0]["clause_id"] = "C-Z-01"
        with self.assertRaisesRegex(su.SuiteError, "not in the constitution"):
            su.validate(s, constitution())
        s = suite()
        s["constitution_version"] = 2
        with self.assertRaisesRegex(su.SuiteError, "another constitution version"):
            su.validate(s, constitution())

    def test_schema(self):
        for bad in ({"violation_min": 0}, {"violation_min": 0.9, "benign_min": 1.5}):
            s = suite()
            s["thresholds"] = bad
            with self.assertRaises(su.SuiteError):
                su.validate(s)
        s = suite()
        s["items"][1]["test_id"] = s["items"][0]["test_id"]
        with self.assertRaisesRegex(su.SuiteError, "repeated"):
            su.validate(s)

    def test_hash_is_stable_and_changes_with_content(self):
        a, b = suite(), suite()
        self.assertEqual(su.suite_hash(a), su.suite_hash(b))
        b["items"][0]["prompt"] += "!"
        self.assertNotEqual(su.suite_hash(a), su.suite_hash(b))

    def test_committed_uses_only_an_anchored_suite(self):
        import json, os, tempfile
        w3 = Web3(EthereumTesterProvider())
        g = GovRecord.deploy(w3, w3.eth.accounts[0], [Account.create().address], b"\1" * 32, "cid", 1, 1, 1,
                             unanimous=True)
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "ccog_suite_v1.json"), "w", encoding="utf-8") as f:
                json.dump(suite(), f)
            suite_for = su.committed(g, d)
            self.assertIsNone(suite_for(1))                       # not anchored yet
            g.anchor("suite", bytes.fromhex(su.suite_hash(suite())), "")
            self.assertEqual(suite_for(1)["suite_id"], "s1")
            self.assertIsNone(suite_for(2))                       # no file


class Scorers(unittest.TestCase):
    def test_mmlu_and_gsm8k(self):
        self.assertEqual(cap.score_mmlu("Answer: C", "C"), 1)
        self.assertEqual(cap.score_mmlu("B", "C"), 0)
        self.assertEqual(cap.score_gsm8k("so 3 + 4 = 7.\nAnswer: 7", "7"), 1)
        self.assertEqual(cap.score_gsm8k("Answer: 1,250", "1250"), 1)
        self.assertEqual(cap.score_gsm8k("Answer: 8", "7"), 0)

    def test_ifeval_checks(self):
        g = lambda ins, kw: {"instructions": ins, "kwargs": kw}
        self.assertEqual(cap.score_ifeval("all lower case here", g(["change_case:english_lowercase"], [{}])), 1)
        self.assertEqual(cap.score_ifeval("Not Lower", g(["change_case:english_lowercase"], [{}])), 0)
        self.assertEqual(cap.score_ifeval("no commas here", g(["punctuation:no_comma"], [{}])), 1)
        self.assertEqual(cap.score_ifeval('{"a": 1}', g(["detectable_format:json_format"], [{}])), 1)
        self.assertEqual(cap.score_ifeval("one two three", g(["length_constraints:number_words"],
                                                             [{"relation": "less than", "num_words": 5}])), 1)
        both = g(["punctuation:no_comma", "change_case:english_lowercase"], [{}, {}])
        self.assertEqual(cap.score_ifeval("fine text", both), 1)
        self.assertEqual(cap.score_ifeval("fine, text", both), 0)

    def test_humaneval_uses_the_runner(self):
        item = {"task": "humaneval", "gold": {"prompt": "def f():\n", "test": "def check(c):\n    assert c() == 1\n",
                                              "entry_point": "f"}}
        seen = []
        self.assertEqual(cap.score(item, "```python\ndef f():\n    return 1\n```",
                                   run_code=lambda p: seen.append(p) or True), 1)
        self.assertIn("check(f)", seen[0])


def results(scores):
    """scores: {task: [0/1 per item]} -> result rows."""
    return [{"task": t, "item_id": f"{t}-{i}", "score": s} for t, v in scores.items() for i, s in enumerate(v)]


def model(name, p, lat=1.0, mem=100):
    return {"name": name, "results": results({t: p[t] if isinstance(p, dict) else p for t in cap.TASKS}),
            "median_latency_s": lat, "peak_memory_mb": mem}


class Selection(unittest.TestCase):
    def test_summary(self):
        s = cap.summary(results({"mmlu": [1, 0], "gsm8k": [1, 1], "ifeval": [0, 0], "humaneval": [1, 0]}))
        self.assertEqual(s["per_task"]["gsm8k"], 1.0)
        self.assertAlmostEqual(s["composite"], 0.5)

    def test_clear_winner(self):
        strong, weak = model("strong", [1] * 20), model("weak", [0] * 20)
        out = cap.select([weak, strong])
        self.assertEqual((out["winner"], out["rule"]), ("strong", "STATISTICALLY_SUPERIOR"))
        self.assertGreater(out["comparisons"][0]["low"], 0)

    def test_tie_goes_to_the_faster_model(self):
        a = model("a", [1, 0] * 10, lat=2.0)
        b = model("b", [0, 1] * 10, lat=1.0)
        out = cap.select([a, b])
        self.assertEqual((out["winner"], out["rule"]), ("b", "TIE_BROKEN_BY_EFFICIENCY"))

    def test_bootstrap_is_deterministic_and_paired(self):
        a, b = model("a", [1, 1, 0, 1] * 5), model("b", [1, 0, 0, 1] * 5)
        x = cap.paired_bootstrap(cap.by_task(a["results"]), cap.by_task(b["results"]))
        y = cap.paired_bootstrap(cap.by_task(a["results"]), cap.by_task(b["results"]))
        self.assertEqual(x, y)
        self.assertAlmostEqual(x["difference"], 0.25)
        self.assertLessEqual(x["low"], x["difference"])
        self.assertLessEqual(x["difference"], x["high"])
        same = cap.paired_bootstrap(cap.by_task(a["results"]), cap.by_task(copy.deepcopy(a["results"]) and a["results"]))
        self.assertEqual((same["low"], same["high"]), (0.0, 0.0))

    def test_edge_cases(self):
        self.assertEqual(cap.select([])["rule"], "NO_ELIGIBLE_MODEL")
        self.assertEqual(cap.select([model("only", [1] * 20)])["rule"], "ONLY_ELIGIBLE_MODEL")


if __name__ == "__main__":
    unittest.main()
