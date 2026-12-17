"""The chain's backup copy is never replaced by a damaged file.   Run:  python -m unittest tests.test_nodes_backup -v"""
import json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from server import nodes


class Backup(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.state = os.path.join(self.data, "chain.json")
        self.addCleanup(shutil.rmtree, self.data, True)

    def write(self, path, data):
        with open(path, "wb") as f:
            f.write(data)

    def test_what_counts_as_readable(self):
        self.write(self.state, json.dumps({"accounts": {}}).encode())
        self.assertTrue(nodes.state_is_readable(self.state))
        for damaged in (b"", b"\0" * 4096, b'{"accounts": {'):
            self.write(self.state, damaged)
            self.assertFalse(nodes.state_is_readable(self.state), damaged[:8])
        self.assertFalse(nodes.state_is_readable(os.path.join(self.data, "missing.json")))

    def test_a_damaged_state_file_does_not_overwrite_the_good_backup(self):
        good = json.dumps({"block": 42}).encode()
        self.write(self.state + ".bak", good)
        self.write(self.state, b"\0" * 4096)
        with self.assertRaises(nodes.NodeError) as e:
            nodes.Nodes(self.data, 1, 2)._start_chain()              # refuses before it starts anything
        self.assertIn("damaged", str(e.exception))
        self.assertIn("chain.json.bak", str(e.exception))
        with open(self.state + ".bak", "rb") as f:
            self.assertEqual(f.read(), good)
        with open(self.state, "rb") as f:                            # and the damaged file itself is left alone
            self.assertEqual(f.read(), b"\0" * 4096)

    def test_the_message_says_so_when_there_is_no_backup(self):
        self.write(self.state, b"")
        with self.assertRaises(nodes.NodeError) as e:
            nodes.Nodes(self.data, 1, 2)._start_chain()
        self.assertIn("no backup", str(e.exception))


if __name__ == "__main__":
    unittest.main()
