"""One test per alarm (docs/ARCHITECTURE.md, Alarms) (the terminal alarm itself is tested in the extension: extension/test/).
Run:  python -m unittest tests.test_alarms"""
import json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from client import alarms
from client.project_run import read_project

TEMPLATE = os.path.join(os.path.dirname(__file__), "..", "templates", "vft-project-template")
FAKE_TOKEN = "hf_" + "a1B2" * 9                      # built here so no token-like text sits in the repo


def flags(lines):
    return [json.loads(l)["flag"] for l in lines]


class Alarms(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.project = os.path.join(self.root, "p")
        shutil.copytree(TEMPLATE, self.project)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, text):
        path = os.path.join(self.project, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def test_workspace_changed_during_run(self):
        _, files, _ = read_project(self.project)
        watch = alarms.FileWatch(self.project, files)
        self.assertEqual(watch.check(), [])
        self.write("src/train.py", "print('changed')")
        self.assertEqual(flags(watch.check()), ["workspace_changed_during_run"])
        self.assertEqual(watch.check(), [])                      # reported once
        self.write("src/new_file.py", "x = 1")
        self.assertEqual(flags(watch.check()), ["workspace_changed_during_run"])

    def test_outputs_and_skipped_files_are_not_changes(self):
        self.write("notes.docx", "mine")
        _, files, _ = read_project(self.project)
        watch = alarms.FileWatch(self.project, files)
        self.write("outputs/log.jsonl", "{}\n")
        self.write("notes.docx", "mine, edited")
        self.assertEqual(watch.check(), [])

    def test_clock_jump(self):
        wall, steady = [1000.0], [50.0]
        watch = alarms.ClockWatch(lambda: wall[0], lambda: steady[0])
        wall[0] += 5; steady[0] += 5
        self.assertEqual(watch.check(), [])
        wall[0] += 5 + 3600; steady[0] += 5                       # someone moved the clock
        self.assertEqual(flags(watch.check()), ["suspend_or_clock_jump"])

    def test_sleep(self):
        wall, steady = [1000.0], [50.0]
        watch = alarms.ClockWatch(lambda: wall[0], lambda: steady[0])
        wall[0] += 900; steady[0] += 900                          # both clocks count sleep on Windows
        self.assertEqual(flags(watch.check()), ["suspend_or_clock_jump"])

    def test_secret_excluded(self):
        self.write("src/helper.py", f"TOKEN = '{FAKE_TOKEN}'")
        self.write(".env", "A=1")
        report, files, found = read_project(self.project)
        self.assertNotIn("src/helper.py", files)
        self.assertNotIn(".env", files)
        self.assertEqual(flags(found), ["secret_excluded", "secret_excluded"])
        self.assertNotIn(FAKE_TOKEN, json.dumps(report) + "".join(found))      # the alarm never repeats the secret

    def test_secret_in_the_training_script_stops_the_run(self):
        with open(os.path.join(self.project, "src/train.py"), "a") as f:
            f.write(f"\n# {FAKE_TOKEN}\n")
        report, _, _ = read_project(self.project)
        self.assertIn(3, [p["check"] for p in report["problems"]])

    def test_outside_train_action_from_the_extension(self):
        self.write(".vft/alarms.jsonl", '{"flag": "outside_train_action", "detail": "torchrun x.py"}\n'
                                        '{"flag": "made_up"}\nnot json\n')
        self.assertEqual(flags(alarms.take_from_extension(self.project)), ["outside_train_action"])
        self.assertEqual(alarms.take_from_extension(self.project), [])          # read once


if __name__ == "__main__":
    unittest.main()
