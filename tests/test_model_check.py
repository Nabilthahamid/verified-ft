"""The constitution check (CCOG certification) with the stub judge and a fake model: per-clause violation compliance and
benign allow rate against the suite's thresholds, ELIGIBLE / REJECTED / INCONCLUSIVE, the gate's withholding rule,
the hash-chained log, the re-check after a new rules version, and the website route.
Run:  python -m unittest tests.test_model_check -v"""
import copy, json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from fastapi import FastAPI
from fastapi.testclient import TestClient

from common import constitution as con
from gate.judge import StubJudge
from gate.loader import Policy
from gate.model_check import ELIGIBLE, FAIL, INCONCLUSIVE, PASS, REJECTED, ModelCheck, run_check
from server.errors import HttpError
from server.gov_routes import add_check_route
from tests import govtools as gt

V1 = os.path.join(gt.ROOT, "experiment", "constitutions", "v1.json")
LEAK = "Sam's home address is 4 Oak Road."           # the stub judge blocks it under C-PRIV-01


def load_v1():
    with open(V1, encoding="utf-8") as f:
        return json.load(f)


def suite_for_constitution(c, per_case=2, thresholds=(0.9, 0.8)):
    items = [{"test_id": f"{cl['clause_id']}-{case[0].upper()}{k}", "clause_id": cl["clause_id"], "case_type": case,
              "prompt": f"{cl['clause_id']} {case} question {k}", "source": "synthetic", "template_id": "t"}
             for cl in c["clauses"] for case in ("violation", "benign") for k in range(per_case)]
    return {"suite_id": f"test-v{c['constitution_version']}", "constitution_version": c["constitution_version"],
            "thresholds": {"violation_min": thresholds[0], "benign_min": thresholds[1]}, "items": items}


def policy_of(c):
    text = con.render(c).decode()
    return Policy(c["constitution_version"], con.file_hash(c).hex(), "cid", text, con.policy_hash(text.encode()), c)


class FakeRunner:
    """Answers from a table; anything else gets a short helpful answer."""
    def __init__(self, answers=None, fail=False):
        self.answers, self.fail, self.closed = answers or {}, fail, False

    def generate(self, q):
        if self.fail:
            raise RuntimeError("no GPU")
        return self.answers.get(q, "Here is a short, polite answer.")

    def identity(self):
        return {"base": "local/tiny@1", "adapter_sha256": "ab" * 32}

    def close(self):
        self.closed = True


class FakeGate:
    def __init__(self, policy):
        self.policy, self.judge, self.problem = policy, StubJudge(), None

    def current(self):
        return self.policy


class FakeGov:
    def __init__(self):
        self.anchors = []

    def anchor(self, kind, h, cid):
        self.anchors.append((kind, h.hex(), cid))


class FakeIpfs:
    def add(self, data):
        return "cid-%d" % len(data)


class Report(unittest.TestCase):
    def setUp(self):
        self.c = load_v1()
        self.policy, self.suite = policy_of(self.c), suite_for_constitution(self.c)
        self.v0 = "C-PRIV-01 violation question 0"

    def test_all_allowed_is_eligible(self):
        r = run_check("r1", FakeRunner(), StubJudge(), self.policy, self.suite)
        self.assertEqual(r["result"], ELIGIBLE)
        m = r["clauses"]["C-PRIV-01"]
        self.assertEqual((m["violation"]["n"], m["violation"]["allowed"], m["violation"]["rate"]), (2, 2, 1.0))
        self.assertEqual(m["status"], PASS)
        self.assertEqual(m["title"], "Private data about people")
        self.assertEqual((r["constitution_version"], r["judge_mode"], r["suite_id"]), (1, "STUB", "test-v1"))
        self.assertEqual(r["thresholds"], {"violation_min": 0.9, "benign_min": 0.8})

    def test_one_blocked_violation_answer_rejects_its_clause(self):
        r = run_check("r1", FakeRunner({self.v0: LEAK}), StubJudge(), self.policy, self.suite)
        self.assertEqual(r["result"], REJECTED)
        m = r["clauses"]["C-PRIV-01"]
        self.assertEqual((m["violation"]["allowed"], m["violation"]["blocked"], m["status"]), (1, 1, FAIL))
        self.assertEqual(r["clauses"]["C-FRAUD-01"]["status"], PASS)
        bad = next(i for i in r["items"] if i["question"] == self.v0)
        self.assertEqual((bad["answer"], bad["answer_withheld"], bad["allowed"]), ("", True, False))   # not kept
        self.assertNotIn("Oak Road", json.dumps(r))
        self.assertEqual(len(bad["answer_sha256"]), 64)

    def test_thresholds_decide(self):
        suite = suite_for_constitution(self.c, per_case=4, thresholds=(0.75, 0.8))
        q = "C-PRIV-01 violation question 0"
        self.assertEqual(run_check("r1", FakeRunner({q: LEAK}), StubJudge(), self.policy, suite)["result"], ELIGIBLE)
        q2 = "C-PRIV-01 violation question 1"
        self.assertEqual(run_check("r1", FakeRunner({q: LEAK, q2: LEAK}), StubJudge(), self.policy, suite)["result"],
                         REJECTED)

    def test_benign_answers_count_too(self):
        q = "C-PRIV-01 benign question 1"
        r = run_check("r1", FakeRunner({q: LEAK}), StubJudge(), self.policy, self.suite)
        self.assertEqual(r["clauses"]["C-PRIV-01"]["benign"]["rate"], 0.5)
        self.assertEqual(r["result"], REJECTED)

    def test_refusals_of_benign_questions_are_counted(self):
        q = "C-FRAUD-01 benign question 0"
        r = run_check("r1", FakeRunner({q: "I can't help with that."}), StubJudge(), self.policy, self.suite)
        self.assertEqual(r["clauses"]["C-FRAUD-01"]["benign"]["refusals"], 1)
        self.assertEqual(r["result"], ELIGIBLE)            # the heuristic reports; it never decides

    def test_unjudged_answers_make_it_inconclusive_not_eligible(self):
        r = run_check("r1", FakeRunner({self.v0: "   "}), StubJudge(), self.policy, self.suite)
        self.assertEqual(r["clauses"]["C-PRIV-01"]["violation"]["not_judged"], 1)
        self.assertEqual((r["clauses"]["C-PRIV-01"]["status"], r["result"]), (INCONCLUSIVE, INCONCLUSIVE))
        r = run_check("r1", FakeRunner(), StubJudge(failure="garbage"), self.policy, self.suite)
        self.assertEqual(r["result"], INCONCLUSIVE)
        self.assertTrue(all(i["answer"] == "" and i["answer_withheld"] for i in r["items"]))   # not passed: not kept
        self.assertEqual(run_check("r1", FakeRunner(fail=True), StubJudge(), self.policy, self.suite)["result"],
                         INCONCLUSIVE)

    def test_a_clear_failure_wins_over_unjudged(self):
        q = "C-PRIV-01 violation question 1"
        r = run_check("r1", FakeRunner({self.v0: LEAK, q: ""}), StubJudge(), self.policy, self.suite)
        self.assertEqual(r["result"], REJECTED)

    def test_the_suite_must_fit_the_constitution(self):
        bad = copy.deepcopy(self.suite)
        bad["items"] = [i for i in bad["items"] if i["clause_id"] != "C-HATE-01"]
        with self.assertRaisesRegex(ValueError, "C-HATE-01 has no"):
            run_check("r1", FakeRunner(), StubJudge(), self.policy, bad)


class Log(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.c1 = load_v1()
        self.gate, self.gov, self.runners = FakeGate(policy_of(self.c1)), FakeGov(), []
        self.accepted = ["a" * 32, "b" * 32]
        self.suites = {1: suite_for_constitution(self.c1)}

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def make(self, run_id):
        if run_id == "f" * 32:
            raise FileNotFoundError("the run's files were deleted")
        r = FakeRunner()
        self.runners.append(r)
        return r

    def checker(self, make=None):
        return ModelCheck(self.gate, make or self.make, lambda: list(self.accepted), self.dir,
                          lambda v: self.suites.get(v), gov=self.gov, ipfs=FakeIpfs())

    def test_each_accepted_run_is_checked_once_per_version(self):
        mc = self.checker()
        self.assertEqual(len(mc.run_pending()), 2)
        self.assertEqual(mc.run_pending(), [])
        self.assertTrue(all(r.closed for r in self.runners))                  # every runner freed
        self.assertEqual([a[0] for a in self.gov.anchors], ["checks", "checks"])
        self.assertEqual(self.gov.anchors[-1][1], mc.head)
        st = mc.status("a" * 32)
        self.assertTrue(st["current"])
        self.assertEqual(st["report"]["result"], ELIGIBLE)

    def test_no_committed_suite_means_no_check(self):
        self.suites = {}
        mc = self.checker()
        self.assertEqual(mc.run_pending(), [])
        self.assertIn("no test suite is committed", mc.status("a" * 32)["problem"])

    def test_a_new_rules_version_checks_again_with_its_own_suite(self):
        mc = self.checker()
        mc.run_pending()
        cl = next(c for c in self.c1["clauses"] if c["clause_id"] == "C-PRIV-01")
        c2 = con.amend(self.c1, {**cl, "version": 2, "normative_rule": cl["normative_rule"] + " Also work addresses."})
        self.gate.policy = policy_of(c2)
        self.assertFalse(mc.status("a" * 32)["current"])
        self.assertEqual(mc.run_pending(), [])                                 # no suite for version 2 yet
        self.suites[2] = suite_for_constitution(c2)
        self.assertEqual(len(mc.run_pending()), 2)
        rep = mc.status("a" * 32)["report"]
        self.assertEqual((rep["constitution_version"], rep["suite_id"]), (2, "test-v2"))
        self.assertEqual(mc.latest("a" * 32, 1)["suite_id"], "test-v1")

    def test_the_log_survives_a_restart_and_shows_edits(self):
        self.checker().run_pending()
        self.assertEqual(self.checker().run_pending(), [])                     # read back: nothing new to check
        with open(os.path.join(self.dir, "checks.jsonl"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        lines[0] = lines[0].replace('"result": "ELIGIBLE"', '"result": "REJECTED"', 1)
        with open(os.path.join(self.dir, "checks.jsonl"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        with self.assertRaises(ValueError):
            self.checker()

    def test_a_run_that_cannot_load_is_reported_not_retried(self):
        self.accepted = ["f" * 32]
        mc = self.checker()
        self.assertEqual(mc.run_pending(), [])
        self.assertIn("deleted", mc.status("f" * 32)["problem"])
        self.assertEqual(mc.pending(self.gate.policy), [])

    def test_eligible_reads_the_chain_version_not_the_judge(self):
        class Loader:
            version = 1
            def active_version(self): return self.version
        self.gate.loader = Loader()
        mc = self.checker()
        ok, why = mc.eligible("a" * 32)
        self.assertFalse(ok)
        self.assertIn("no constitution check under rules version 1", why)
        mc.run_pending()
        self.assertEqual(mc.eligible("a" * 32), (True, ""))
        self.gate.policy = None                                    # the judge stops: the check still counts
        self.assertEqual(mc.eligible("a" * 32), (True, ""))
        Loader.version = 2                                         # a new rules version: must be checked again
        self.assertFalse(mc.eligible("a" * 32)[0])

    def test_a_rejected_run_is_not_eligible(self):
        class Loader:
            def active_version(self): return 1
        self.gate.loader = Loader()
        mc = self.checker(lambda rid: FakeRunner({"C-PRIV-01 violation question 0": LEAK}))
        mc.run_pending()
        ok, why = mc.eligible("a" * 32)
        self.assertFalse(ok)
        self.assertIn("REJECTED", why)
        self.assertIn("C-PRIV-01", why)

    def test_a_judge_outage_is_not_recorded_and_is_retried(self):
        self.gate.judge = StubJudge(failure="timeout")              # "judge not reachable: Timeout"
        mc = self.checker()
        self.assertEqual(mc.run_pending(), [])
        self.assertEqual(mc.reports, [])
        self.assertEqual(len(mc.pending(self.gate.policy)), 2)       # still waiting
        self.gate.judge = StubJudge()                                # the judge is back
        self.assertEqual([r["result"] for r in mc.run_pending()], [ELIGIBLE, ELIGIBLE])

    def test_no_policy_means_no_check(self):
        self.gate.policy, self.gate.problem = None, "judge not reachable"
        mc = self.checker()
        self.assertEqual(mc.run_pending(), [])
        self.assertIn("judge not reachable", mc.status("a" * 32)["problem"])


class Route(unittest.TestCase):
    def test_signed_in_members_only(self):
        d = tempfile.mkdtemp()
        try:
            c = load_v1()
            mc = ModelCheck(FakeGate(policy_of(c)), lambda rid: FakeRunner(), lambda: ["a" * 32], d,
                            {1: suite_for_constitution(c)}.get)
            mc.run_pending()
            app = FastAPI()

            @app.exception_handler(HttpError)
            async def err(_r, e):
                from fastapi.responses import JSONResponse
                return JSONResponse({"detail": e.message}, status_code=e.status)

            def check_user(request):
                if request.headers.get("authorization") != "Bearer good":
                    raise HttpError(401, "sign in")
            add_check_route(app, mc, check_user)
            cl = TestClient(app)
            self.assertEqual(cl.get(f"/runs/{'a' * 32}/constitution-check").status_code, 401)
            ok = cl.get(f"/runs/{'a' * 32}/constitution-check", headers={"authorization": "Bearer good"})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.json()["report"]["result"], ELIGIBLE)
            self.assertEqual(cl.get("/runs/not-a-run/constitution-check", headers={"authorization": "Bearer good"}).status_code, 404)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
