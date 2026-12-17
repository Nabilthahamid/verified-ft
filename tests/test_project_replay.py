"""What the replay compares.   Run:  python -m unittest tests.test_project_replay -v"""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from server import project_replay


class WhatIsCompared(unittest.TestCase):
    def outputs(self, files):
        root = tempfile.mkdtemp()
        for rel, text in files.items():
            full = os.path.join(root, *rel.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", newline="\n") as f:
                f.write(text)
        return root

    GOOD = {"final/result.json": '{"a": 1}', "log.jsonl": '{"step": 1, "loss": 0.5}\n'}

    def test_the_same_files_match(self):
        self.assertIsNone(project_replay.difference(self.outputs(self.GOOD), self.outputs(self.GOOD)))

    def test_an_edited_training_log_is_a_difference(self):
        edited = {**self.GOOD, "log.jsonl": '{"step": 1, "loss": 0.01}\n'}
        why = project_replay.difference(self.outputs(edited), self.outputs(self.GOOD))
        self.assertIn("log.jsonl differs", why)

    def test_a_log_that_was_not_made_by_the_replay_is_a_difference(self):
        only_final = {"final/result.json": '{"a": 1}'}
        why = project_replay.difference(self.outputs(self.GOOD), self.outputs(only_final))
        self.assertIn("log.jsonl", why)

    def test_the_manifest_the_client_writes_is_not_compared(self):
        with_manifest = {**self.GOOD, "manifest.json": '{"seed": "x"}'}
        self.assertIsNone(project_replay.difference(self.outputs(with_manifest), self.outputs(self.GOOD)))

    def test_an_empty_final_folder_is_still_refused(self):
        self.assertIn("final is empty", project_replay.difference(self.outputs({"log.jsonl": "{}\n"}), self.outputs({"log.jsonl": "{}\n"})))


if __name__ == "__main__":
    unittest.main()
