"""One passing and one failing case for each of the ten structure checks (STRUCTURE.md section 8).
Run:  python -m unittest tests.test_lock_rules -v"""
import json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from client import lock_rules

TEMPLATE = os.path.join(os.path.dirname(__file__), "..", "templates", "vft-project-template")


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.p = os.path.join(self.tmp, "project")
        shutil.copytree(TEMPLATE, self.p)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, text="x"):
        full = os.path.join(self.p, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def vft(self, change):
        with open(os.path.join(self.p, "vft.json")) as f:
            v = json.load(f)
        change(v)
        self.write("vft.json", json.dumps(v))

    def failed(self):
        return {p["check"] for p in lock_rules.check_project(self.p)["problems"]}

    def assert_passes(self, check):
        self.assertNotIn(check, self.failed())

    def assert_fails(self, check):
        self.assertIn(check, self.failed(), lock_rules.check_project(self.p)["problems"])

    def test_the_template_passes_every_check(self):
        self.assertEqual(lock_rules.check_project(self.p)["problems"], [])

    def test_01_fields_pass(self):
        self.assert_passes(1)

    def test_01_fields_fail(self):
        self.vft(lambda v: v.pop("method"))
        self.assert_fails(1)
        self.vft(lambda v: v.update(method="lora", schema=2))
        self.assert_fails(1)
        os.remove(os.path.join(self.p, "vft.json"))
        self.assert_fails(1)

    def test_02_commits_pass(self):
        self.vft(lambda v: v["base_model"].update(commit="a" * 40))
        self.assert_passes(2)

    def test_02_commits_fail(self):
        for bad in ("main", "v1.0", "a" * 39):
            self.vft(lambda v: v["base_model"].update(commit=bad))
            self.assert_fails(2)

    def test_03_required_files_pass(self):
        self.assert_passes(3)

    def test_03_required_files_fail(self):
        os.remove(os.path.join(self.p, "src", "train.py"))
        self.assert_fails(3)

    def test_04_dataset_pass(self):
        self.vft(lambda v: v["dataset"].update(kind="raw"))
        self.assert_passes(4)

    def test_04_dataset_fail(self):
        self.vft(lambda v: v["dataset"].update(kind="cleaned"))
        self.assert_fails(4)
        self.vft(lambda v: (v["dataset"].update(kind="processed"), v.pop("prep")))
        os.remove(os.path.join(self.p, "data", "processed", ".gitkeep"))
        self.assert_fails(4)

    def test_05_outputs_empty_pass(self):
        self.write("outputs/.gitkeep", "")
        self.assert_passes(5)

    def test_05_outputs_empty_fail(self):
        self.write("outputs/log.jsonl")
        self.assert_fails(5)

    def test_06_names_pass(self):
        self.write("src/my_helper-2.py")
        self.assert_passes(6)

    def test_06_names_fail(self):
        self.write("src/My Helper.py")
        self.assert_fails(6)

    def test_06_a_secret_file_is_never_sent_and_is_refused_if_a_client_sends_it(self):
        self.write(".env", "TOKEN=abc")
        result = lock_rules.check_project(self.p)
        self.assertNotIn(".env", result["files"])
        self.assertIn(".env", [s for s, _ in result["skipped"]])
        self.assertIn(6, {p["check"] for p in lock_rules.check_files({"src/server.key": 10}, None)})

    def test_07_weights_pass(self):
        self.write("outputs/final/adapter.safetensors")          # allowed inside outputs/ (check 5 is a different thing)
        self.assert_passes(7)

    def test_07_weights_fail(self):
        for rel in ("src/model.pt", "data/raw/x.pkl", "weights.bin", "src/adapter.safetensors"):
            self.write(rel)
            self.assert_fails(7)
            os.remove(os.path.join(self.p, *rel.split("/")))

    def test_07_models_hidden_in_data_fail(self):
        import base64
        blob = base64.b64encode(os.urandom(60_000))
        for rel, data in (("data/raw/weights.npy", b"x"), ("data/raw/a.onnx", b"x"), ("data/raw/model.txt", blob),
                          ("data/raw/model.hex", os.urandom(40_000).hex().encode()), ("data/raw/w.txt", b"0.12," * 60_000 + b"\n")):
            problems = lock_rules.check_files({rel: len(data)}, None) + lock_rules.check_contents({rel: data})
            self.assertIn(7, {p["check"] for p in problems}, rel)

    def test_07_ordinary_data_passes(self):
        rows = b"".join(b'{"instruction": "Which digit is shown? 0000000013000000/0000000003000000", "output": "%d"}\n' % (i % 10)
                        for i in range(3000))
        labels = b"3\n1\n4\n" * 20_000
        prose = (b"the quick brown fox jumps over the lazy dog " * 10_000) + b"\n"
        numbers_csv = b"".join(b"%d,%d.5,%d\n" % (i, i, i) for i in range(20_000))
        for name, data in (("rows", rows), ("labels", labels), ("prose", prose), ("csv", numbers_csv)):
            self.assertEqual(lock_rules.check_contents({f"data/raw/{name}.txt": data}), [], name)

    def test_08_commands_pass(self):
        self.vft(lambda v: v["train"].update(command="python src/train.py --config configs/train.yaml --epochs 1"))
        self.assert_passes(8)

    def test_08_commands_fail(self):
        for bad in ("python ../train.py", "cd .. && python src/train.py", "python /tmp/train.py", "python C:/x/train.py",
                    "python src/train.py --data http://x.org/d", "bash src/train.sh", "python src/train.py; del x",
                    "python other/train.py"):
            self.vft(lambda v: v["train"].update(command=bad))
            self.assert_fails(8)

    def test_09_size_pass(self):
        self.assert_passes(9)

    def test_09_size_fail(self):
        files = {"data/raw/big.jsonl": lock_rules.MAX_DATA + 1}
        self.assertIn(9, {p["check"] for p in lock_rules.check_files(files, None)})
        self.write("src/huge.py", "#" * (lock_rules.MAX_CODE_FILE + 1))
        self.assert_fails(9)

    def test_10_result_pass(self):
        self.assertEqual(lock_rules.check_outputs(["final/adapter.safetensors", "final/adapter_config.json", "log.jsonl"]), [])

    def test_10_result_fail(self):
        self.assertEqual(lock_rules.check_outputs(["log.jsonl"])[0]["check"], 10)
        self.assertEqual(lock_rules.check_outputs(["final/model.bin"])[0]["check"], 10)


if __name__ == "__main__":
    unittest.main()
