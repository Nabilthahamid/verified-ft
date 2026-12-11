"""The filter menu, the environment record and the trace route, through the real client and HTTP server. No custom code runs here.
Run:  python -m unittest tests.test_menu_trace -v"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from client import cli
from common.chainrecord import owner_id
from tests.test_server import Base


def no_sandbox(*a, **k): raise AssertionError("the menu must never call the sandbox")


class T(Base):
    @classmethod
    def sandbox_fn(cls): return no_sandbox

    def tearDown(self): self.close_open_run()

    def menu(self, *filters):
        p = os.path.join(tempfile.mkdtemp(), "filter.json"); open(p, "w").write(json.dumps({"filters": list(filters)})); return p

    def go(self, flt, **kw):
        return cli.start(self.url, self.tok, self.data, self.code, flt, self.model, {"ckpt_every": 10}, device="cpu", poll=0.05, tick=0.3,
                         heartbeat=0.5, open_site=False, say=lambda m: None, state_dir=tempfile.mkdtemp(), **kw)

    def test_menu_run_end_to_end_with_trace(self):
        run = self.go(self.menu({"type": "max_output_chars", "value": 10_000}, {"type": "keep_fraction", "value": 0.9}))
        self.assertEqual(self.kind(run), "finished")
        self.post(f"/runs/{run}/submit"); self.assertEqual(self.svc.process(run), "accept")
        t = self.get(f"/runs/{run}/trace").json(); s = t["summary"]
        self.assertTrue(t["chain_ok"]); self.assertEqual(s["state"], "verdict")
        self.assertEqual(s["filter"]["kind"], "menu"); self.assertEqual(s["filter"]["spec"]["filters"][1]["value"], 0.9)
        self.assertEqual(len(s["dataset_sha256"]), 64); self.assertEqual(len(s["codebase_sha256"]), 64); self.assertEqual(len(s["environment_sha256"]), 64)
        self.assertEqual(s["dataset_rows"], self.n); self.assertGreaterEqual(s["share_kept"], 0.7); self.assertEqual(len(s["seed"]), 64)
        self.assertEqual(len(s["checkpoints"]), 5); self.assertIn("adapter.safetensors", " ".join(s["result_files"]).replace("ckpt_000010/", ""))
        self.assertEqual(s["verdicts"][-1]["result"], "accept"); self.assertGreater(s["log_pieces"], 0)
        self.assertEqual([e["kind"] for e in t["entries"]][:4], ["started", "locked", "rows_picked", "seed_made"])
        self.assertTrue(all("payload" in e and "error" not in e["payload"] for e in t["entries"]))
        self.assertNotIn("key_cid", json.dumps(s))                                # nothing secret in the summary
        env = self.svc._payload(run, "locked")["env"]; self.assertEqual(len(env["sha256"]), 64)

    def test_trace_is_private_and_needs_a_token(self):
        run = self.post("/runs").json()["run_id"]
        self.assertEqual(self.get(f"/runs/{run}/trace", tok=self.tok2).status_code, 404)
        import requests
        self.assertEqual(requests.get(f"{self.url}/runs/{run}/trace").status_code, 401)

    def test_trace_of_a_closed_run_shows_why(self):
        run = self.go(self.menu({"type": "label_in", "values": ["no-such-label"]}))       # keeps nothing: below the floor
        self.assertEqual(self.kind(run), "closed")
        s = self.get(f"/runs/{run}/trace").json()["summary"]
        self.assertIn("floor", s["closed_reason"])

    def test_bad_menu_specs_close_the_run_and_the_user_can_start_again(self):
        for bad in ('{"filters": [{"type": "shell", "cmd": "id"}]}', "not json", '{"filters": 5}'):
            p = os.path.join(tempfile.mkdtemp(), "f.json"); open(p, "w").write(bad)
            run = self.go(p); self.assertEqual(self.kind(run), "closed", bad)
        self.assertEqual(self.post("/runs").status_code, 200)

    def test_menu_filter_rows_match_the_local_preview(self):
        from common.filters import select_rows
        spec = {"filters": [{"type": "drop_duplicates", "field": "instruction"}, {"type": "max_output_chars", "value": 30}]}
        p = self.menu(*spec["filters"]); run = self.go(p)
        local = select_rows(open(self.data, "rb").read().splitlines(), spec)
        if len(local) < 0.7 * self.n: self.assertEqual(self.kind(run), "closed")
        else:
            self.assertEqual(self.kind(run), "finished")
            picked = self.svc._payload(run, "rows_picked"); self.assertEqual(picked["count"], len(local))

    def test_replay_environment_is_recorded_and_a_mismatching_pc_is_refused(self):
        run = self.go(self.menu())
        s = self.get(f"/runs/{run}/trace").json()["summary"]
        self.assertEqual(s["replay_env"]["device"], "cpu"); self.assertTrue(s["replay_env"]["torch"])
        self.assertEqual(self.kind(run), "finished"); self.post(f"/runs/{run}/delete")
        good = dict(self.svc.replay_env); self.svc.replay_env["gpu"] = "Some Other GPU"
        try: run2 = self.go(self.menu())
        finally: self.svc.replay_env.update(good)
        self.assertEqual(self.kind(run2), "closed")
        self.assertIn("software differs", self.get(f"/runs/{run2}/trace").json()["summary"]["closed_reason"])

    def test_unknown_filter_kind_is_refused(self):
        run = self.post("/runs").json()["run_id"]
        r = self.post(f"/runs/{run}/inputs", files={"dataset": open(self.data, "rb"), "codebase": ("c.zip", b"PK"), "filter": ("f", b"{}")},
                      data={"settings": "{}", "filter_kind": "shell"})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
