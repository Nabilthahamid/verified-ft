"""End-to-end tests, acting as the USER. Only the code in this folder is used; the server is a separate process
started from ../my-server. Run with the client's Python while that server is up:
  set VFT_E2E_SERVER=http://127.0.0.1:8010
  set VFT_E2E_TOKEN_FILE=%TEMP%\\vft_e2e_token.txt
  python -m unittest test_end_to_end -v
"""
import json, os, shutil, subprocess, sys, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import requests
from client import cli

SERVER = os.environ.get("VFT_E2E_SERVER", "http://127.0.0.1:8010")
with open(os.environ["VFT_E2E_TOKEN_FILE"]) as f:
    TOKEN = f.read().strip()
H = {"Authorization": f"Bearer {TOKEN}"}
PROJECT = os.path.join(HERE, "project")
DATASET = os.path.join(PROJECT, "dataset.jsonl")
FILTER = os.path.join(PROJECT, "filter.json")
MODEL = os.path.join(HERE, "models", "signs-tiny")
FAST, LONG = {"steps": 20, "ckpt_every": 10}, {"steps": 4000, "ckpt_every": 500}


def runs():
    return {r["run_id"]: r["state"] for r in requests.get(f"{SERVER}/runs", headers=H, timeout=30).json()}


def trace(run):
    return requests.get(f"{SERVER}/runs/{run}/trace", headers=H, timeout=60).json()


def post(run, action):
    return requests.post(f"{SERVER}/runs/{run}/{action}", headers=H, json={"reason": "test"}, timeout=60)


def wait_state(run, wanted, seconds=240):
    end = time.time() + seconds
    while time.time() < end:
        s = runs().get(run)
        if s in wanted:
            return s
        time.sleep(1)
    raise AssertionError(f"run {run[:8]} is '{runs().get(run)}', waited for {wanted}")


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="vft_state_")
        self.said = []

    def tearDown(self):
        for run, s in runs().items():                       # leave no open run behind for the next test
            if s == "submitted":
                s = wait_state(run, ("verdict", "checker_failed"))
            if s not in ("finished", "closed", "verdict", "checker_failed", "deleted"):
                post(run, "cancel")
            if s == "finished":
                post(run, "delete")
        shutil.rmtree(self.state, ignore_errors=True)

    def go(self, settings=FAST, dataset=DATASET, filter_file=FILTER, **kw):
        return cli.start(SERVER, TOKEN, dataset, PROJECT, filter_file, MODEL, settings, say=self.said.append,
                         open_site=False, state_dir=self.state, tick=1.0, **kw)

    def verdict(self, run):
        self.assertEqual(post(run, "submit").status_code, 200)
        wait_state(run, ("verdict", "checker_failed"))
        return trace(run)["summary"]["verdicts"][-1]

    def test_01_honest_run_is_accepted_and_fully_traced(self):
        run = self.go()
        self.assertEqual(runs()[run], "finished", self.said)
        v = self.verdict(run)
        self.assertEqual(v["result"], "accept", v)
        t = trace(run)
        self.assertTrue(t["chain_ok"], t["chain_message"])
        s = t["summary"]
        for key in ("dataset_sha256", "codebase_sha256", "trainer_sha256", "base_model_sha256", "seed"):
            self.assertTrue(s.get(key), key)
        self.assertEqual([c["step"] for c in s["checkpoints"]], [10, 20])
        self.assertIn("manifest.json", s["result_files"])

    def test_02_stop_in_the_middle_closes_the_run_for_good(self):
        stop = threading.Event()
        threading.Timer(25, stop.set).start()
        run = self.go(LONG, cancelled=stop.is_set)
        self.assertEqual(runs()[run], "closed", self.said)
        self.assertEqual(post(run, "submit").status_code, 409)
        again = self.go()                                   # a new run from the beginning works
        self.assertEqual(runs()[again], "finished", self.said)

    def test_03_killing_the_client_closes_the_old_run_at_the_next_start(self):
        env = dict(os.environ, VFT_HOME=self.state, PYTHONUNBUFFERED="1")
        p = subprocess.Popen([sys.executable, "-m", "client.cli", "--server", SERVER, "--token", TOKEN, "--dataset", DATASET,
                              "--code-dir", PROJECT, "--filter-file", FILTER, "--model-dir", MODEL, "--settings", json.dumps(LONG), "--yes"],
                             cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        run = None
        for line in p.stdout:
            if line.startswith("RUN_ID "):
                run = line.split()[1]
            if "Training started" in line:
                break
        self.assertIsNotNone(run)
        time.sleep(3)
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)      # hard kill, trainer too
        p.wait()
        new = self.go()
        self.assertEqual(runs()[run], "closed")
        self.assertEqual(runs()[new], "finished", self.said)
        self.assertTrue(any("was interrupted" in m for m in self.said), self.said)

    def test_04_a_second_start_while_a_run_is_waiting_is_refused_politely(self):
        first = self.go()
        second = self.go()                                  # first is finished but not submitted or deleted yet
        self.assertIsNone(second, self.said)
        self.assertTrue(any("Could not start" in m for m in self.said), self.said)
        self.assertEqual(runs()[first], "finished")

    def test_05_two_runs_at_once_on_one_pc_are_refused(self):
        from client.runlock import RunLock
        lock = RunLock(self.state)
        self.assertTrue(lock.acquire())
        try:
            self.assertIsNone(self.go())
        finally:
            lock.release()
        self.assertTrue(any("already active" in m for m in self.said), self.said)

    def test_06_training_with_other_settings_than_locked_is_rejected(self):
        real = cli.trainer_cmd
        cli.trainer_cmd = lambda *a: real(*a[:-1], dict(a[-1], lr=0.01))       # a cheating client: trains with another learning rate
        try:
            run = self.go()
        finally:
            cli.trainer_cmd = real
        v = self.verdict(run)
        self.assertEqual(v["result"], "reject", v)

    def test_07_editing_the_dataset_during_training_changes_nothing(self):
        copy = os.path.join(self.state, "data.jsonl")
        shutil.copy(DATASET, copy)

        def say(m):
            self.said.append(m)
            if m.startswith("Training started"):
                with open(copy, "a") as f:
                    f.write('{"instruction": "added later", "output": "x"}\n')
        run = cli.start(SERVER, TOKEN, copy, PROJECT, FILTER, MODEL, FAST, say=say, open_site=False, state_dir=self.state, tick=1.0)
        self.assertEqual(self.verdict(run)["result"], "accept")

    def test_08_a_filter_is_applied_and_recorded(self):
        ff = os.path.join(self.state, "half.json")
        with open(ff, "w") as f:
            json.dump({"filters": [{"type": "keep_fraction", "value": 0.7}]}, f)
        run = self.go(filter_file=ff)
        s = trace(run)["summary"]
        self.assertLess(s["rows_kept"], s["dataset_rows"])
        self.assertEqual(self.verdict(run)["result"], "accept")

    def test_09_bad_inputs_close_the_run_with_a_reason_and_do_not_block(self):
        empty = os.path.join(self.state, "empty.jsonl")
        open(empty, "w").close()
        run = self.go(dataset=empty)
        self.assertEqual(runs()[run], "closed", self.said)
        self.assertTrue(trace(run)["summary"].get("closed_reason"))
        again = self.go()
        self.assertEqual(runs()[again], "finished", self.said)

    def test_10_delete_removes_the_files_but_keeps_the_record(self):
        run = self.go()
        self.assertEqual(post(run, "delete").status_code, 200)
        self.assertEqual(runs()[run], "deleted")
        self.assertEqual(post(run, "submit").status_code, 409)

    def test_11_a_wrong_token_is_refused_and_nothing_starts(self):
        before = len(runs())
        got = cli.start(SERVER, "not-a-real-token", DATASET, PROJECT, FILTER, MODEL, FAST, say=self.said.append, open_site=False, state_dir=self.state)
        self.assertIsNone(got, self.said)
        self.assertEqual(len(runs()), before)
        self.assertEqual(requests.get(f"{SERVER}/runs", headers={"Authorization": "Bearer nope-nope"}, timeout=30).status_code, 401)

    def test_12_an_unreachable_server_gives_a_message_not_a_crash(self):
        got = cli.start("http://127.0.0.1:9", TOKEN, DATASET, PROJECT, FILTER, MODEL, FAST, say=self.said.append, open_site=False, state_dir=self.state)
        self.assertIsNone(got, self.said)
        self.assertTrue(any("Could not start" in m for m in self.said), self.said)

    def test_13_the_website_has_every_page_and_no_edit_route(self):
        run = self.go()
        for url in ("/", "/how", "/start", "/rules", "/runs", f"/runs/{run}", "/static/app.js", "/static/style.css"):
            self.assertEqual(requests.get(SERVER + url, headers={"Accept": "text/html"}, timeout=30).status_code, 200, url)
        for method in ("put", "patch", "delete"):
            r = getattr(requests, method)(f"{SERVER}/runs/{run}", headers=H, timeout=30)
            self.assertEqual(r.status_code, 405, method)


if __name__ == "__main__":
    unittest.main()
