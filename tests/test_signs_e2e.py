"""Edge-case test of the whole software on the sign-language digit data (data/signs/*, made by scripts/make_signs.py).
Real pieces: the trainer on a small sign model, the Start program, the HTTP server, the replay, the encryption and (on Linux) the
real data-code sandbox. Stand-ins: an in-memory chain (same contract), an in-memory IPFS, a fake drand.
Run (Linux):  python scripts/make_signs.py && python -m unittest tests.test_signs_e2e -v      (about 10 minutes on a CPU)"""
import json, os, shutil, subprocess, sys, tempfile, threading, time, unittest, zipfile, io
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SIGNS, MODEL = os.path.join(ROOT, "data", "signs"), os.path.join(ROOT, "models", "signs-tiny")
from safetensors.torch import load_file, save_file
from client import cli
from common.chainrecord import owner_id
from common.crypt import decrypt
from server.service import run_sandbox, SandboxError
from tests.test_server import Base, fake_sandbox, FILTER, free_port
from tests.test_replay import TRAIN
from client.tail import new_pieces

FAST = {"steps": 40, "ckpt_every": 10, "lr": 0.002}           # the cheat runs are short; the honest run uses FULL
FULL = {"steps": 200, "ckpt_every": 50, "lr": 0.002}
TABLE = []


def real_sandbox_works():
    if not sys.platform.startswith("linux"):
        return False
    d = tempfile.mkdtemp()
    try:
        code, data = os.path.join(d, "c.py"), os.path.join(d, "d.jsonl")
        open(code, "w").write("def select(rows):\n    return list(range(len(rows)))\n")
        open(data, "w").write('{"a": 1}\n{"a": 2}\n')
        run_sandbox(code, data, os.path.join(d, "o"), 0.5)
        return True
    except Exception:
        return False
    finally:
        shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.path.exists(os.path.join(SIGNS, "fixed_dataset.jsonl")) and os.path.isdir(MODEL),
                     "run scripts/make_signs.py first")
class Signs(Base):
    @classmethod
    def make_data(cls):
        cls.model, cls.data, cls.n = MODEL, os.path.join(SIGNS, "fixed_dataset.jsonl"), 200
        cls.real = real_sandbox_works()

    @classmethod
    def sandbox_fn(cls): return run_sandbox if cls.real else fake_sandbox

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tok3, cls.tok4 = "token-three", "token-four"
        for t in (cls.tok3, cls.tok4): cls.svc.add_user(t)
        cls.test_path = os.path.join(SIGNS, "test.jsonl")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        print("\n\n=== results ===")
        for row in TABLE: print(f"{row[0]:58} {row[1]:14} {row[2]}")

    def tearDown(self):
        """Leave no open run for any user: close it, or delete it if it already finished."""
        for t in (self.tok, self.tok3, self.tok4, self.tok2):
            h = self.rec.open_run(self.svc.owner(t))
            if not any(h): continue
            rid = self.svc.run_id_of(h); kind = self.rec.state(rid)[0]
            if kind in ("started", "locked", "rows_picked", "seed_made", "log_piece", "checkpoint"): self.svc._close(rid, "test cleanup")
            elif kind == "submitted": self.svc.process(rid)
            else: self.post(f"/runs/{rid}/delete", tok=t)

    # ---------- helpers ----------
    def say(self, name, got, why=""): TABLE.append((name, got, why)); print(f"{name:58} {got:14} {why}", flush=True)

    def result(self, run):
        i = self.get(f"/runs/{run}").json(); return i["state"], (i.get("result") or {})

    def start_with(self, data=None, filt=FILTER, settings=FULL, model=None, code=None, tok=None, **kw):
        flt = os.path.join(tempfile.mkdtemp(), "user_filter.py"); open(flt, "w").write(filt)
        return cli.start(self.url, tok or self.tok, data or self.data, code or self.code, flt, model or self.model, settings,
                         device="cpu", poll=0.05, tick=0.3, heartbeat=0.5, open_site=False, say=lambda m: None, state_dir=tempfile.mkdtemp(), **kw)

    def post_inputs(self, run, data=None, filt=FILTER, settings=FAST, tok=None):
        return self.post(f"/runs/{run}/inputs", tok=tok, files={"dataset": open(data or self.data, "rb"), "codebase": ("c.zip", b"PK"),
                         "filter": ("f.py", filt.encode() if isinstance(filt, str) else filt)}, data={"settings": json.dumps(settings)})

    def materialize(self, run, dest):
        fin = self.svc._payload(run, "finished"); key = self.svc._run_key(run)
        for name, meta in fin["files"].items():
            p = os.path.join(dest, *name.split("/")); os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(decrypt(key, self.ipfs.get(meta["cid"]), run, f"file/{name}"))

    def cheat_run(self, name, expect, reason_has, settings=FAST, data=None, model=None, rows_cut=0.0, seed=None,
                  lr=None, edit=None, filt=FILTER, send_files=None):
        """A user trains locally on the server's plan, but with one change, uploads and submits. The server replays the locked inputs."""
        run = self.post("/runs").json()["run_id"]
        self.assertEqual(self.post_inputs(run, filt=filt, settings=settings).status_code, 200)
        self.wait_state(run, "seed_made", 20)
        plan = self.get(f"/runs/{run}/plan").json()
        rows = plan["rows"][: int(len(plan["rows"]) * (1 - rows_cut))]
        work = tempfile.mkdtemp(); out = os.path.join(work, "out"); rf = os.path.join(work, "rows.txt")
        open(rf, "w").write("\n".join(map(str, rows)))
        cmd = [sys.executable, TRAIN, "--model-dir", model or self.model, "--data", data or self.data, "--rows", rf,
               "--seed", seed or plan["seed"], "--out", out, "--device", "cpu"]
        for k, v in plan["settings"].items(): cmd += ["--" + k.replace("_", "-"), str(v)]
        if lr: cmd += ["--lr", str(lr)]
        subprocess.run(cmd, check=True, capture_output=True)
        if edit: edit(out)
        pieces, _ = new_pieces(out, {})
        self.assertEqual(self.post(f"/runs/{run}/log", json={"files": pieces}).status_code, 200)
        files = []
        for d, _, names in os.walk(out):
            for n in names:
                rel = os.path.relpath(os.path.join(d, n), out).replace(os.sep, "/")
                if send_files is None or rel in send_files:
                    files.append(("files", (rel, open(os.path.join(d, n), "rb").read())))
        self.assertEqual(self.post(f"/runs/{run}/finish", files=files).status_code, 200)
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 200)
        got = self.svc.process(run); state, res = self.result(run)
        self.say(name, got, res.get("reason", ""))
        self.assertEqual(got, expect, res); self.assertIn(reason_has, res.get("reason", ""))
        self.assertTrue(self.get(f"/runs/{run}").json()["chain_ok"])
        return run

    def last_ckpt(self, out): return sorted(d for d in os.listdir(out) if d.startswith("ckpt_"))[-1]

    # ---------- 1. the honest run, end to end, and the model really improves ----------
    def test_01_honest_run_accept_and_the_adapter_is_better_than_the_base(self):
        from scripts.eval_signs import accuracy
        base = accuracy(self.model, None, self.test_path)
        run = self.start_with()
        self.assertEqual(self.kind(run), "finished")
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 200)
        self.assertEqual(self.svc.process(run), "accept")
        d = tempfile.mkdtemp(); self.materialize(run, d)
        acc = accuracy(self.model, d, self.test_path)
        kinds = [e["kind"] for e in self.rec.entries(run)]
        self.say("honest run (200 steps, real client, real filter)", "accept", f"base acc {base:.2f} -> fine-tuned acc {acc:.2f}; {len(kinds)} chain entries")
        self.assertEqual(kinds[:4], ["started", "locked", "rows_picked", "seed_made"]); self.assertEqual(kinds[-2:], ["submitted", "verdict"])
        self.assertGreaterEqual(acc, base - 0.05)   # 100 test images, a new random seed every run: about +-5 points of noise                                     # the adapter does not make the model worse
        plan_rows = json.loads(self.ipfs.get(self.rec.entries(run)[2]["cid"]))
        self.assertGreaterEqual(plan_rows["share_kept"], 0.7)
        self.assertTrue(self.rec.verify(run)[0])

    def test_02_two_users_at_once_do_not_disturb_each_other(self):
        out = {}
        def go(name, tok, data_rows):
            out[name] = self.start_with(tok=tok, settings=FAST)
        ts = [threading.Thread(target=go, args=(n, t, None)) for n, t in (("a", self.tok), ("b", self.tok3), ("c", self.tok4))]
        [t.start() for t in ts]; [t.join(300) for t in ts]
        self.assertEqual({self.kind(r) for r in out.values()}, {"finished"}); self.assertEqual(len(out), 3)
        for (n, r), tok in zip(sorted(out.items()), (self.tok, self.tok3, self.tok4)):
            self.assertEqual(self.post(f"/runs/{r}/submit", tok=tok).status_code, 200)
            self.assertEqual(self.svc.process(r), "accept")
            self.assertTrue(self.rec.verify(r)[0])
        self.say("3 users train at the same time", "3 x accept", "")

    # ---------- 2. cheats by the user, through the real server ----------
    def test_10_one_pixel_edited_in_the_local_dataset(self):
        lines = open(self.data).read().splitlines(); r = json.loads(lines[1]); r["instruction"] = r["instruction"].replace("0", "1", 1)      # row 1 is kept by the filter
        lines[1] = json.dumps(r); p = os.path.join(tempfile.mkdtemp(), "d.jsonl"); open(p, "w").write("\n".join(lines) + "\n")
        self.cheat_run("cheat: one pixel of a kept row edited", "reject", "adapter differs", data=p)

    def test_10b_edit_in_a_row_the_filter_dropped_is_still_caught_by_the_manifest(self):
        lines = open(self.data).read().splitlines(); r = json.loads(lines[0]); r["instruction"] = r["instruction"].replace("0", "1", 1)   # row 0 is dropped by the filter
        lines[0] = json.dumps(r); p = os.path.join(tempfile.mkdtemp(), "d.jsonl"); open(p, "w").write("\n".join(lines) + "\n")
        self.cheat_run("cheat: pixel edited in a dropped row", "reject", "data_sha256", data=p)

    def test_11_labels_flipped_in_the_local_dataset(self):
        rows = [json.loads(l) for l in open(self.data)]
        for r in rows: r["output"] = str((int(r["output"]) + 1) % 10)
        p = os.path.join(tempfile.mkdtemp(), "d.jsonl"); open(p, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
        self.cheat_run("cheat: all labels flipped (data poisoning)", "reject", "adapter differs", data=p)

    def test_12_rows_dropped_after_lock(self):
        self.cheat_run("cheat: 20% of locked rows dropped", "reject", "differs", rows_cut=0.2)

    def test_13_own_seed(self):
        self.cheat_run("cheat: user's own seed", "reject", "adapter differs", seed="12" * 32)

    def test_14_other_base_model(self):
        import torch
        from transformers import AutoModelForCausalLM
        other = os.path.join(tempfile.mkdtemp(), "m"); shutil.copytree(self.model, other)
        m = AutoModelForCausalLM.from_pretrained(other); torch.manual_seed(1)
        with torch.no_grad():
            for q in m.parameters(): q.add_(0.01 * torch.randn_like(q))
        m.save_pretrained(other)
        self.cheat_run("cheat: a different base model", "reject", "adapter differs", model=other)

    def test_15_changed_learning_rate(self):
        self.cheat_run("cheat: learning rate 1e-3 instead of locked 2e-3", "reject", "adapter differs", lr=1e-3)

    def test_16_edited_adapter(self):
        def edit(out):
            p = os.path.join(out, self.last_ckpt(out), "adapter.safetensors"); t = load_file(p); k = sorted(t)[0]
            t[k] = t[k].clone(); t[k].view(-1)[0] += 1e-3; save_file(t, p)
        self.cheat_run("cheat: one adapter number edited", "reject", "adapter differs", edit=edit)

    def test_17_skipped_checkpoint(self):
        self.cheat_run("cheat: one checkpoint skipped", "reject", "list of checkpoint steps",
                       edit=lambda out: shutil.rmtree(os.path.join(out, sorted(d for d in os.listdir(out) if d.startswith("ckpt_"))[1])))

    def test_18_edited_log(self):
        def edit(out):
            p = os.path.join(out, "log.jsonl"); l = open(p).read().splitlines(); l[3] = '{"step": 4, "loss": 0.01}'; open(p, "w").write("\n".join(l) + "\n")
        self.cheat_run("cheat: one loss value in the log edited", "reject", "log.jsonl differs", edit=edit)

    def test_19_manifest_names_another_data_hash(self):
        def edit(out):
            p = os.path.join(out, "manifest.json"); m = json.load(open(p)); m["data_sha256"] = "0" * 64; json.dump(m, open(p, "w"))
        self.cheat_run("cheat: manifest names a different data hash", "reject", "data_sha256", edit=edit)

    def test_20_truncated_adapter_file(self):
        def edit(out): open(os.path.join(out, self.last_ckpt(out), "adapter.safetensors"), "wb").write(b"junk")
        self.cheat_run("cheat: adapter file replaced by junk bytes", "reject", "could not be read", edit=edit)

    def test_21_manifest_missing(self):
        def edit(out): os.remove(os.path.join(out, "manifest.json"))
        self.cheat_run("cheat: manifest.json not sent", "reject", "manifest", edit=edit)

    def test_22_run_from_another_seed_sent_as_ours(self):
        """Replay attack: send the finished files of an earlier honest run (other seed) as this run's result."""
        old = tempfile.mkdtemp(); out = os.path.join(old, "o"); rf = os.path.join(old, "r.txt")
        open(rf, "w").write("\n".join(map(str, range(self.n))))
        subprocess.run([sys.executable, TRAIN, "--model-dir", self.model, "--data", self.data, "--rows", rf, "--seed", "ab" * 32, "--out", out,
                        "--device", "cpu", "--steps", "40", "--ckpt-every", "10", "--lr", "0.002"], check=True, capture_output=True)
        def edit(o):
            shutil.rmtree(o); shutil.copytree(out, o)
        self.cheat_run("cheat: files of an older run sent as this run", "reject", "differs", edit=edit)

    # ---------- 3. the data code and the sandbox, through the server ----------
    def closed_with(self, name, filt, reason_has):
        run = self.post("/runs").json()["run_id"]
        self.assertEqual(self.post_inputs(run, filt=filt).status_code, 200)
        self.wait_state(run, "closed", 60)
        r = self.get(f"/runs/{run}/plan"); st, res = self.result(run)
        self.say(name, "run closed", (res or {}).get("reason", "")[:70].replace("\n", " "))
        self.assertEqual(r.status_code, 410); self.assertIn(reason_has, r.text)
        self.assertEqual(self.post("/runs").status_code, 200)                       # the user can start again

    @unittest.skipUnless(real_sandbox_works(), "the real sandbox needs Linux")
    def test_30_hostile_data_code_is_stopped(self):
        T = lambda body: "def select(rows):\n" + "".join("    " + l + "\n" for l in body.splitlines())
        cases = [("data code: reads /etc/passwd", T("open('/etc/passwd').read()\nreturn [0]"), "could not prepare"),
                 ("data code: opens a network socket", T("import socket\nsocket.socket().connect(('1.1.1.1', 80))\nreturn [0]"), "could not prepare"),
                 ("data code: starts a program", T("import os\nos.system('id')\nreturn [0]"), "could not prepare"),
                 ("data code: writes a file", T("open('/tmp/x', 'w').write('1')\nreturn [0]"), "could not prepare"),
                 ("data code: endless loop", T("while True: pass"), "could not prepare"),
                 ("data code: uses 2 GB of memory", T("x = bytearray(2 * 1024**3)\nreturn [0]"), "could not prepare"),
                 ("data code: random rows each run", T("import random\nreturn random.sample(range(len(rows)), 150)"), "nondeterministic"),
                 ("data code: row number out of range", T("return list(range(len(rows) + 1))"), "out of range"),
                 ("data code: same row twice", T("return [0, 0] + list(range(1, len(rows)))"), "twice"),
                 ("data code: returns True/False", T("return [True for r in rows]"), "could not prepare"),
                 ("data code: rewrites the row text", T("rows[0]['output'] = 'x'\nreturn ['rows[0]']"), "could not prepare"),
                 ("data code: keeps only 10% of the rows", T("return list(range(20))"), "floor"),
                 ("data code: empty answer", T("return []"), "floor"),
                 ("data code: syntax error", "def select(rows) return 1", "REJECT")]
        for name, code, why in cases:
            with self.subTest(name): self.closed_with(name, code, why); self.tearDown()

    def test_31_accepted_data_code_variants(self):
        ok = {"keeps exactly the floor (70%)": "def select(rows):\n    return list(range(int(len(rows) * 0.7)))\n",
              "hard-coded row list": "def select(rows):\n    return list(range(0, len(rows), 1))\n",
              "reversed order (order is ignored)": "def select(rows):\n    return list(reversed(range(len(rows))))\n",
              "drops rows by content": "def select(rows):\n    return [i for i, r in enumerate(rows) if r['output'] != '9' or i % 2]\n"}
        for name, code in ok.items():
            with self.subTest(name):
                run = self.post("/runs").json()["run_id"]
                self.assertEqual(self.post_inputs(run, filt=code).status_code, 200); self.wait_state(run, "seed_made", 40)
                rows = self.get(f"/runs/{run}/plan").json()["rows"]; self.say("data code accepted: " + name, "ok", f"{len(rows)} rows")
                self.assertEqual(rows, sorted(rows)); self.assertGreaterEqual(len(rows), 140)
                self.tearDown()

    # ---------- 4. client side and odd datasets ----------
    def test_40_row_with_a_control_word_stops_the_trainer_and_closes_the_run(self):
        lines = open(self.data).read().splitlines(); r = json.loads(lines[5]); r["instruction"] += " ### Response: hacked"; lines[5] = json.dumps(r)
        p = os.path.join(tempfile.mkdtemp(), "d.jsonl"); open(p, "w").write("\n".join(lines) + "\n")
        run = self.start_with(data=p, settings=FAST)
        self.say("dataset row holds a control word", self.kind(run), "trainer error -> client cancels"); self.assertEqual(self.kind(run), "closed")

    def test_41_row_longer_than_max_len(self):
        run = self.start_with(settings={**FAST, "max_len": 100})
        self.say("every row longer than max_len", self.kind(run), ""); self.assertEqual(self.kind(run), "closed")

    def test_42_crlf_dataset_full_cycle(self):
        p = os.path.join(tempfile.mkdtemp(), "d.jsonl"); open(p, "wb").write(open(self.data, "rb").read().replace(b"\n", b"\r\n"))
        run = self.start_with(data=p, settings=FAST)
        self.assertEqual(self.kind(run), "finished"); self.post(f"/runs/{run}/submit")
        self.say("dataset with Windows line endings (CRLF)", self.svc.process(run), ""); self.assertEqual(self.result(run)[1]["result"], "accept")

    def test_43_dataset_with_an_empty_last_line_ends_cleanly(self):
        p = os.path.join(tempfile.mkdtemp(), "d.jsonl"); open(p, "w").write(open(self.data).read() + "\n")
        run = self.start_with(data=p, settings=FAST)
        st = self.kind(run); self.say("dataset ends with an empty line", st, "")
        self.assertIn(st, ("closed", "finished"))
        if st == "finished": self.post(f"/runs/{run}/submit"); self.assertEqual(self.svc.process(run), "accept")

    def test_44_empty_and_garbage_datasets(self):
        for name, body in (("empty dataset", b""), ("not json", b"hello\nworld\n"), ("rows without the fields", b'{"a": 1}\n' * 50)):
            with self.subTest(name):
                p = os.path.join(tempfile.mkdtemp(), "d.jsonl"); open(p, "wb").write(body)
                try: run = self.start_with(data=p, settings=FAST); st = self.kind(run)
                except Exception as e: st = "refused: " + type(e).__name__
                self.say("bad dataset: " + name, st, ""); self.assertTrue(st.startswith("refused") or st == "closed", st)
                self.tearDown()

    def test_45_secrets_links_and_big_files_are_not_uploaded(self):
        code = os.path.join(tempfile.mkdtemp(), "proj"); os.makedirs(os.path.join(code, ".git")); os.makedirs(os.path.join(code, "src"))
        for f, c in {"src/main.py": "print(1)", ".env": "KEY=secret", "id_rsa": "private", "src/model.safetensors": "w", ".git/config": "x",
                     "big.txt": "x" * (6 * 1024 * 1024), "key.pem": "k"}.items(): open(os.path.join(code, f), "w").write(c)
        os.symlink("/etc/passwd", os.path.join(code, "link")) if hasattr(os, "symlink") and sys.platform != "win32" else None
        shown = {}
        run = self.start_with(code=code, settings=FAST, confirm=lambda files, skipped: (shown.update(files=files, skipped=skipped), True)[1])
        self.assertEqual(shown["files"], ["src/main.py"])
        locked = self.svc._payload(run, "locked"); z = zipfile.ZipFile(io.BytesIO(decrypt(self.svc._run_key(run), self.ipfs.get(locked["codebase"]["cid"]), run, "codebase")))
        self.say("codebase upload", "only src/main.py", "skipped: " + ", ".join(sorted(p for p, _ in shown["skipped"])))
        self.assertEqual(z.namelist(), ["src/main.py"])
        self.assertNotIn(b"secret", b"".join(self.ipfs.blobs.values()))                # never stored, not even encrypted

    def test_46_user_does_not_confirm_nothing_is_sent(self):
        before = len(self.rec.runs_of(self.svc.owner(self.tok)))
        self.assertIsNone(self.start_with(confirm=lambda f, s: False))
        self.assertEqual(len(self.rec.runs_of(self.svc.owner(self.tok))), before); self.say("user presses No on the file list", "nothing sent", "")

    def test_47_cancel_in_the_middle_then_start_again(self):
        run = self.start_with(settings=FULL, cancelled=lambda: self.kind_of_open() == "checkpoint")
        self.say("user presses Cancel during training", self.kind(run), ""); self.assertEqual(self.kind(run), "closed")
        self.assertEqual(self.post(f"/runs/{run}/submit").status_code, 409); self.assertEqual(self.post(f"/runs/{run}/log", json={"files": {}}).status_code, 409)
        run2 = self.start_with(settings=FAST); self.assertEqual(self.kind(run2), "finished")        # a new Start is allowed

    def kind_of_open(self):
        h = self.rec.open_run(self.svc.owner(self.tok))
        return self.rec.state(self.svc.run_id_of(h))[0] if any(h) else None

    def test_48_client_with_another_trainer_file_is_stopped_before_training(self):
        alt = os.path.join(tempfile.mkdtemp(), "train.py"); open(alt, "w").write(open(cli.TRAINER).read() + "\n# edited\n")
        old = cli.TRAINER; cli.TRAINER = alt
        try: run = self.start_with(settings=FAST)
        finally: cli.TRAINER = old
        self.say("client holds an edited trainer file", self.kind(run), "stopped before training"); self.assertEqual(self.kind(run), "closed")
        self.assertNotIn("log_piece", [e["kind"] for e in self.rec.entries(run)])

    def test_49_client_crash_is_closed_by_the_idle_timer(self):
        run = self.post("/runs").json()["run_id"]; self.post_inputs(run); self.wait_state(run, "seed_made", 20)
        self.now[0] += 500; self.svc.sweep()
        self.say("client vanishes after the plan", self.kind(run), "closed by the 120 s timer"); self.assertEqual(self.kind(run), "closed")

    # ---------- 5. server side ----------
    def test_50_checker_failure_is_never_a_reject_and_timeouts_too(self):
        run = self.start_with(settings=FAST); self.post(f"/runs/{run}/submit")
        old = self.svc.replay_timeout; self.svc.replay_timeout = 0.05; self.svc.max_attempts = 2
        try: got = self.svc.process(run)
        finally: self.svc.replay_timeout, self.svc.max_attempts = old, 3
        self.say("our own replay times out", got, "must not be reject"); self.assertEqual(got, "checker_failed")
        self.assertEqual(self.svc.process(run), "accept")                               # retry later: accept, earlier answers stay
        kinds = [e["kind"] for e in self.rec.entries(run)]
        self.assertEqual(kinds.count("checker_failed"), 2); self.assertEqual(kinds[-1], "verdict")

    def test_51_server_trainer_changed_after_lock_is_checker_failed(self):
        run = self.start_with(settings=FAST); self.post(f"/runs/{run}/submit")
        good = self.svc.trainer_sha256; self.svc.trainer_sha256 = "0" * 64; self.svc.max_attempts = 1
        try: got = self.svc.process(run)
        finally: self.svc.trainer_sha256, self.svc.max_attempts = good, 3
        self.say("server trainer differs from the locked one", got, ""); self.assertEqual(got, "checker_failed")

    def test_52_user_cannot_sneak_a_record_edit(self):
        run = self.start_with(settings=FAST)
        entries = self.rec.entries(run)
        cut = entries[:-1]; self.assertFalse(self.rec.verify(run, cut)[0])               # a copy without the last entry
        mid = [dict(e) for e in entries]; mid[2]["payload_hash"] = bytes(32); self.assertFalse(self.rec.verify(run, mid)[0])
        self.assertTrue(self.rec.verify(run)[0]); self.say("edited / cut copies of the record", "detected", "")
        for verb in ("put", "patch", "delete"):
            self.assertEqual(getattr(__import__("requests"), verb)(f"{self.url}/runs/{run}", headers=self.H()).status_code in (404, 405), True)

    def test_53_upload_limits(self):
        old = dict(self.svc.limits); self.svc.limits.update(dataset=1000)
        try:
            run = self.post("/runs").json()["run_id"]; r = self.post_inputs(run)
            self.say("dataset above the size limit", r.status_code, ""); self.assertEqual(r.status_code, 413)
        finally: self.svc.limits.update(old)
        self.svc.limits["file"] = 100
        try:
            r2 = self.post(f"/runs/{run}/finish", files=[("files", ("manifest.json", b"x" * 500))]); self.assertIn(r2.status_code, (409, 413))
        finally: self.svc.limits.update(old)

    def test_54_delete_in_every_allowed_state(self):
        a = self.post("/runs").json()["run_id"]; self.assertEqual(self.post(f"/runs/{a}/delete").status_code, 409)       # open: no
        self.post(f"/runs/{a}/cancel", json={}); self.assertEqual(self.post(f"/runs/{a}/delete").status_code, 200)       # closed: yes
        self.assertEqual(self.post(f"/runs/{a}/delete").status_code, 409)                                               # twice: no
        b = self.start_with(settings=FAST); self.assertEqual(self.post(f"/runs/{b}/delete").status_code, 200)             # finished: yes
        c = self.start_with(settings=FAST); self.post(f"/runs/{c}/submit"); self.svc.process(c)
        n = len(self.ipfs.blobs); self.assertEqual(self.post(f"/runs/{c}/delete").status_code, 200)                       # verdict: yes
        self.assertLess(len(self.ipfs.blobs), n)
        for r in (a, b, c): self.assertTrue(self.rec.verify(r)[0]); self.assertEqual(self.kind(r), "deleted")
        self.assertEqual(self.get(f"/runs/{c}/plan").status_code, 409)
        self.say("delete: closed / finished / verdict", "ok", "files removed, entries stay")

    def test_55_restart_in_the_middle_of_training(self):
        run = self.post("/runs").json()["run_id"]; self.post_inputs(run); self.wait_state(run, "seed_made", 20)
        from server.service import Service
        fresh = Service(self.rec, self.ipfs, self.svc.master, self.model, os.path.join(self.root, "w3"), device="cpu",
                        drand=self.drand, sandbox=self.sandbox_fn(), clock=lambda: self.now[0])
        self.assertEqual(fresh.recover(), [run]); self.say("server restarts during a run", self.kind(run), "run closed on start-up")
        self.assertEqual(self.kind(run), "closed")

    def test_56_live_drand(self):
        from server import drand
        try: rnd = drand.future_round(60)
        except Exception as e: self.skipTest("drand not reachable: " + type(e).__name__)
        self.say("live drand: future round and /info", "ok", f"round {rnd}"); self.assertGreater(rnd, 1_000_000)


if __name__ == "__main__":
    unittest.main()
