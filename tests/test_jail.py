"""The real replay jail (Windows AppContainer + Job Object). Run:  python -m unittest tests.test_jail"""
import os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from sandbox import appcontainer


@unittest.skipUnless(appcontainer.available(), "the jail needs Windows")
class Jail(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.project, self.private = os.path.join(self.root, "project"), os.path.join(self.root, "private")
        self.out = os.path.join(self.project, "outputs")
        os.makedirs(self.out); os.makedirs(self.private)
        with open(os.path.join(self.private, "secret.txt"), "w") as f:
            f.write("PRIVATE")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_code(self, code, timeout=60, **kw):
        with open(os.path.join(self.project, "t.py"), "w") as f:
            f.write(code)
        log = os.path.join(self.out, "log.txt")
        code_, timed = appcontainer.run_jailed(sys.executable, ["t.py"], self.project, read=[self.project],
                                               write=[self.out], log=log, timeout=timeout, **kw)
        text = open(log, encoding="utf-8", errors="replace").read() if os.path.exists(log) else ""
        return code_, timed, text

    def test_can_write_outputs_and_gets_its_variables(self):
        code, timed, log = self.run_code("import os\nopen('outputs/a.txt','w').write(os.environ['VFT_SEED'])\nprint('done')",
                                         env={"VFT_SEED": "abc"})
        self.assertEqual((code, timed), (0, False), log)
        self.assertEqual(open(os.path.join(self.out, "a.txt")).read(), "abc")
        self.assertIn("done", log)

    def test_the_server_environment_is_not_passed_in(self):
        os.environ["VFT_MASTER_KEY_TEST"] = "x"
        try:
            code, _, log = self.run_code("import os\nprint('VFT_MASTER_KEY_TEST' in os.environ)")
        finally:
            del os.environ["VFT_MASTER_KEY_TEST"]
        self.assertEqual((code, log.strip()), (0, "False"))

    def test_no_network(self):
        code, _, log = self.run_code("import socket\nsocket.create_connection(('1.1.1.1', 53), 5)\nprint('CONNECTED')")
        self.assertNotEqual(code, 0)
        self.assertNotIn("CONNECTED", log)

    def test_cannot_read_outside_the_project(self):
        path = os.path.join(self.private, "secret.txt")
        code, _, log = self.run_code(f"print(open({path!r}).read())")
        self.assertNotEqual(code, 0)
        self.assertIn("PermissionError", log)
        self.assertNotIn("PRIVATE\n", log)

    def test_cannot_write_outside_outputs(self):
        for target in (os.path.join(self.private, "x.txt"), os.path.join(self.project, "t.py")):
            code, _, log = self.run_code(f"open({target!r}, 'w').write('bad')")
            self.assertNotEqual(code, 0, target)
            self.assertIn("PermissionError", log)
        self.assertFalse(os.path.exists(os.path.join(self.private, "x.txt")))

    def test_time_limit(self):
        _, timed, _ = self.run_code("import time\ntime.sleep(60)", timeout=3)
        self.assertTrue(timed)


if __name__ == "__main__":
    unittest.main()
