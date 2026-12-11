import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from client.tail import new_pieces


class T(unittest.TestCase):
    def test_sends_each_line_once_and_waits_for_unfinished_lines(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "log.jsonl")
        self.assertEqual(new_pieces(d, {}), ({}, {}))                       # file not there yet
        with open(p, "w") as f: f.write('{"step": 1}\n{"step": 2')          # second line unfinished
        got, off = new_pieces(d, {})
        self.assertEqual(got, {"log.jsonl": ['{"step": 1}']})
        with open(p, "a") as f: f.write('}\n{"step": 3}\n')
        got, off = new_pieces(d, off)
        self.assertEqual(got, {"log.jsonl": ['{"step": 2}', '{"step": 3}']})
        self.assertEqual(new_pieces(d, off)[0], {})                         # nothing new


if __name__ == "__main__":
    unittest.main()
