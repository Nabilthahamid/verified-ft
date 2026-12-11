import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from server import drand


def fake(path):
    if path == "/info":
        return {"genesis_time": 1000, "period": 3}
    return {"randomness": "ab" * 32 if path == "/public/7" else "cd" * 32}


class T(unittest.TestCase):
    def test_round_math(self):
        self.assertEqual(drand.round_at(1000, 1000, 3), 1)
        self.assertEqual(drand.round_at(1002.9, 1000, 3), 1)
        self.assertEqual(drand.round_at(1003, 1000, 3), 2)

    def test_future_round(self):
        self.assertEqual(drand.future_round(60, fetch=fake, now=lambda: 1000), 21)   # 1060 -> round 21

    def test_seed_depends_on_lock_and_round_value(self):
        a = drand.make_seed("L1", 7, fake); b = drand.make_seed("L2", 7, fake); c = drand.make_seed("L1", 8, fake)
        self.assertEqual(a, drand.make_seed("L1", 7, fake))
        self.assertEqual(len({a, b, c}), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
