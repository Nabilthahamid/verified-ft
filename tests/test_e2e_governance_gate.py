"""The end-to-end scenario (scripts/e2e_governance_gate.py) in fast mode: in-memory chain and IPFS, stub judge.
Every row of the final table must pass. Run:  python -m unittest tests.test_e2e_governance_gate -v"""
import os, shutil, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from scripts.e2e_governance_gate import scenario


class E2E(unittest.TestCase):
    def test_every_step_passes_in_stub_mode(self):
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out, True)
        t0 = time.time()
        rows = scenario("stub", "memory", out, log=lambda *_: None)
        failed = [r for r in rows if not r["pass"]]
        self.assertEqual(failed, [])
        self.assertGreaterEqual(len(rows), 30)
        self.assertLess(time.time() - t0, 60)


if __name__ == "__main__":
    unittest.main()
