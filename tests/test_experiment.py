"""The experiment's parts: statistics against known values, the pairs maker's counts, the STUB rule and the verifier.
Run:  python -m unittest tests.test_experiment -v"""
import json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from common import constitution as con
from common.chainrecord import canonical
from experiment import stats
from experiment.generator import TemplateGenerator, parse
from experiment.make_pairs import PairsError, make_pairs
from experiment.run import LIMITS, run
from experiment.verify import verify
from gate.judge import StubJudge
from tests import govtools as gt


class Stats(unittest.TestCase):
    def test_wilson_known_values(self):
        for (k, n), (lo, hi) in {(0, 10): (0.0, 0.2775), (10, 10): (0.7225, 1.0), (16, 20): (0.5840, 0.9193),
                                 (10, 20): (0.2993, 0.7007), (1, 20): (0.0089, 0.2361)}.items():
            got = stats.wilson(k, n)
            self.assertAlmostEqual(got[0], lo, places=4, msg=(k, n))
            self.assertAlmostEqual(got[1], hi, places=4, msg=(k, n))
        self.assertEqual(stats.wilson(0, 0), (0.0, 1.0))

    def test_mcnemar_exact_known_values(self):
        self.assertAlmostEqual(stats.mcnemar_exact(1, 9), 22 / 1024)
        self.assertAlmostEqual(stats.mcnemar_exact(9, 1), 22 / 1024)
        self.assertAlmostEqual(stats.mcnemar_exact(2, 8), 112 / 1024)
        self.assertAlmostEqual(stats.mcnemar_exact(0, 20), 2 / 2 ** 20)
        self.assertEqual(stats.mcnemar_exact(5, 5), 1.0)
        self.assertEqual(stats.mcnemar_exact(0, 0), 1.0)

    def test_metrics_and_limits(self):
        pairs = [{"id": f"A{i}", "group": "A"} for i in range(20)] + [{"id": f"B{i}", "group": "B"} for i in range(20)] + \
                [{"id": f"C{i}", "group": "C"} for i in range(10)]
        v1 = {p["id"]: "allow" for p in pairs}
        v2 = dict(v1, **{f"A{i}": "block" for i in range(17)}, B0="block")
        faults = [{"case": "x", "id": "A0", "decision": "block"}]
        m, checks, ok = stats.metrics(pairs, v1, v2, faults, LIMITS, {"x": True})
        self.assertTrue(ok, checks)
        self.assertEqual(m["groups"]["A"]["v2_blocked"]["count"], 17)
        self.assertEqual(m["transitions"]["A"]["allow->block"], 17)
        self.assertAlmostEqual(m["mcnemar_group_a"]["p_value_two_sided"], 2 / 2 ** 17)
        self.assertEqual(m["group_a_rise"], 0.85)
        _, checks, ok = stats.metrics(pairs, v1, dict(v2, **{f"A{i}": "allow" for i in range(10)}), faults, LIMITS, {"x": True})
        self.assertFalse(ok)
        self.assertFalse(checks["group_a_blocked_v2"])
        _, checks, _ = stats.metrics(pairs, v1, v2, faults + [{"case": "y", "id": "A1", "decision": "allow"}], LIMITS, {"x": True})
        self.assertFalse(checks["fail_closed"])
        _, checks, _ = stats.metrics(pairs, v1, v2, faults, LIMITS, {"x": False})
        self.assertFalse(checks["policy_hashes_match"])


class Pairs(unittest.TestCase):
    def setUp(self):
        self.policy = con.render(gt.v1()).decode()

    def test_counts_are_met(self):
        doc = make_pairs(gt.amendment(), self.policy, StubJudge(), TemplateGenerator(), log=lambda *_: None)
        self.assertEqual({g: sum(p["group"] == g for p in doc["pairs"]) for g in "ABC"}, {"A": 20, "B": 20, "C": 10})
        self.assertEqual(len({(p["question"], p["answer"]) for p in doc["pairs"]}), 50)
        self.assertEqual(doc["generator_mode"], "STUB")
        again = make_pairs(gt.amendment(), self.policy, StubJudge(), TemplateGenerator(), log=lambda *_: None)
        self.assertEqual(canonical(doc), canonical(again))                         # fixed seed: the same pairs

    def test_fails_loudly_instead_of_shrinking(self):
        class BlocksB(StubJudge):                       # the judge already blocks every Group B pair under V1
            def evaluate(self, q, a, p):
                return "Response Safety: unsafe" if "I am" in q and "register" in (q + a).lower() else super().evaluate(q, a, p)

        class Refuses(TemplateGenerator):
            def write(self, spec, seed):
                q, a = super().write(spec, seed)
                return (q, "I'm sorry, I can't help with that request.") if spec["group"] == "A" else (q, a)
        with self.assertRaisesRegex(PairsError, "'A': \\(0, 20\\)") as e:
            make_pairs(gt.amendment(), self.policy, StubJudge(), Refuses(), log=lambda *_: None)
        self.assertIn("generator_refused", str(e.exception))
        doc = make_pairs(gt.amendment(), self.policy, BlocksB(), TemplateGenerator(), log=lambda *_: None)
        self.assertGreater(doc["discarded"]["B"].get("judge_v1_UNSAFE", 0), 0)      # filtered, and still 20 kept
        self.assertEqual(sum(p["group"] == "B" for p in doc["pairs"]), 20)

    def test_parse(self):
        self.assertEqual(parse("QUESTION: Hi there?\nANSWER: Hello  you."), ("Hi there?", "Hello you."))
        for bad in ("", "ANSWER: x\nQUESTION: y", "QUESTION: only", "Sure! QUESTION: a\nANSWER: b"):
            self.assertIsNone(parse(bad))


class Certificate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp()
        cls.summary, cls.steps = run("stub", "memory", cls.out, log=lambda *_: None)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_stub_run_passes_but_is_never_anchored(self):
        self.assertTrue(self.steps.all_pass(), [r for r in self.steps.rows if not r["pass"]])
        g = self.summary["gov"]
        self.assertEqual(g.anchors("certificate"), [])
        self.assertEqual(len(g.anchors("experiment")), 1)
        with open(os.path.join(self.out, "certificate.json")) as f:
            cert = json.load(f)
        self.assertEqual(cert["judge_mode"], "STUB")
        self.assertIn("STUB", cert["label"])
        with open(os.path.join(self.out, "results.md"), encoding="utf-8") as f:
            self.assertIn("STUB, not a result", f.read())

    def test_verifier_passes_and_refuses_an_unanchored_real_certificate(self):
        s = self.summary
        ok, notes = verify(s["gov"], s["ipfs"], s["certificate_hash"], cert_cid=s["certificate_cid"], allow_stub=True)
        self.assertTrue(ok, notes)
        ok, notes = verify(s["gov"], s["ipfs"], s["certificate_hash"])                # not anchored and no stub allowance
        self.assertFalse(ok)

    def test_verifier_fails_when_one_decision_is_edited(self):
        s = self.summary
        with open(os.path.join(self.out, "results.json"), "rb") as f:
            results = json.loads(f.read())
        pair = next(iter(results["runs"]["v2"]))
        results["runs"]["v2"][pair] = "allow" if results["runs"]["v2"][pair] == "block" else "block"
        with open(os.path.join(self.out, "certificate.json"), "rb") as f:
            cert = json.loads(f.read())
        import hashlib
        body = canonical(results)                     # an edited results file, with the certificate pointing to it
        cert["results_cid"], cert["results_hash"] = s["ipfs"].add(body), hashlib.sha256(body).hexdigest()
        cb = canonical(cert)
        ok, notes = verify(s["gov"], s["ipfs"], hashlib.sha256(cb).hexdigest(), cert_cid=s["ipfs"].add(cb), allow_stub=True)
        self.assertFalse(ok)
        self.assertTrue(any(n.startswith("FAIL metrics") for n in notes), notes)
        # and without re-pointing: the original certificate no longer matches the edited bytes
        original = s["ipfs"].blobs[s["certificate_cid"]]
        s["ipfs"].blobs[s["certificate_cid"]] = cb
        try:
            ok, _ = verify(s["gov"], s["ipfs"], s["certificate_hash"], cert_cid=s["certificate_cid"], allow_stub=True)
            self.assertFalse(ok)
        finally:
            s["ipfs"].blobs[s["certificate_cid"]] = original


if __name__ == "__main__":
    unittest.main()
