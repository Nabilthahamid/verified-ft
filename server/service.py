"""The server's logic, with no web code in it (server/app.py adds the routes). There is no database:
the record is the RunRecord contract, every file is on IPFS (encrypted), and the only other state is temporary
(a per-run timer and the pieces not yet written to the chain). Everything it needs is passed in, so tests can use
an in-memory chain, an in-memory IPFS and a fake drand.

The order of one run (the user's own project: code, data and base model in vft.json):
  start -> project (lock) -> rows_picked -> seed_made -> log pieces -> finish -> submit -> replay -> verdict
"""
import json, os, queue, re, shutil, sys, threading, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from common import states
from common.chainrecord import canonical, payload_hash, pseudonym, run_id_bytes, NAMES
from common.crypt import encrypt, unwrap_run_key
from common.hashing import sha
from common.envinfo import fingerprint
from common.model_store import dir_hash
from server import drand as drand_module
from client import lock_rules                                 # the SAME file the user's extension runs
from server.errors import HttpError
from server.janitor import Janitor, KEEP_DAYS
from server.viewer import Viewer
from server.project_flow import ProjectFlow, public_dataset_check
from server.project_replay import jail_runner

try:                                                        # a refused contract call comes back as one of these
    from web3.exceptions import ContractLogicError
    REVERTS = (ContractLogicError,)
    try:
        from eth_tester.exceptions import TransactionFailed
        REVERTS += (TransactionFailed,)
    except ImportError:
        pass
except ImportError:                                         # pragma: no cover
    REVERTS = ()

OPEN_KINDS = ("started", "locked", "rows_picked", "seed_made", "log_piece")   # can still be closed
LOGGING_KINDS = ("seed_made", "log_piece")
DELETABLE = ("finished", "closed", "checker_failed", "verdict")
LOG_FILES = ("log.jsonl", "alarms.jsonl")
FLAGS = ("outside_train_action", "workspace_changed_during_run", "suspend_or_clock_jump", "secret_excluded")
UPLOAD_SUFFIX = (".safetensors", ".json", ".jsonl")          # no pickle, ever
NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,100}(/[A-Za-z0-9_.\-]{1,100})?$")


class Runtime:
    """Temporary, per open run: the idle timer and log pieces not yet written to the chain."""
    def __init__(self, now):
        self.last_seen, self.pending, self.lock = now, [], threading.RLock()


class Service(ProjectFlow, Janitor, Viewer):
    def __init__(self, rec, ipfs, master_key, workdir, device="cuda", models=None, idle_seconds=120,
                 replay_timeout=6 * 3600, max_attempts=3, drand=drand_module, clock=time.time,
                 limits=None, seed_wait=600, pieces_per_entry=10, runner=jail_runner,
                 public_check=public_dataset_check, keep_days=KEEP_DAYS):
        self.rec, self.ipfs, self.master, self.workdir = rec, ipfs, master_key, workdir
        self.device, self.idle, self.replay_timeout = device, idle_seconds, replay_timeout
        self.max_attempts, self.drand, self.clock = max_attempts, drand, clock
        self.seed_wait, self.pieces_per_entry = seed_wait, pieces_per_entry
        self.keep_seconds = keep_days * 86400
        self.limits = dict(dataset=200 << 20, codebase=200 << 20, file=1 << 30, finish=2 << 30, log_request=2 << 20)
        self.limits.update(limits or {})
        self._model_hashes = {}
        self.models, self.runner, self.public_check = models, runner, public_check     # base models, the replay jail
        self.replay_env = fingerprint(device)                       # the software this server replays on: users must match it
        self.chain_lock = threading.RLock()
        self.book = None                                            # the invite tree (server/invites.py): blocked accounts
        self.runtime, self.ids, self.keys = {}, {}, {}
        self.jobs = queue.Queue()                                   # submitted runs, replayed one at a time
        self.replaying = None
        self._stop = threading.Event()
        os.makedirs(workdir, exist_ok=True)

    # ---------- small helpers ----------
    def owner(self, token):
        """The user's name on the chain: made with the server's key, so the chain alone does not tell who is who."""
        return pseudonym(self.master, token)

    def add_user(self, token):
        with self.chain_lock:
            self.rec.add_user(self.owner(token))

    def _hash_model(self, folder):
        if folder not in self._model_hashes:                        # a model folder never changes: it is named by its commit
            self._model_hashes[folder] = dir_hash(folder)
        return self._model_hashes[folder]

    def _append(self, run_id, kind, payload, start_owner=None):
        """Write one entry: the payload goes to IPFS, its hash and CID go to the chain. The contract guards the order."""
        body = canonical(payload)
        cid = self.ipfs.add(body)
        try:
            with self.chain_lock:
                if start_owner is not None:
                    self.rec.start(run_id, start_owner, payload_hash(body), cid)
                else:
                    self.rec.append(run_id, kind, payload_hash(body), cid)
        except REVERTS as e:
            self.ipfs.unpin(cid)
            raise HttpError(409, f"the record refused this step: {e}")
        return payload_hash(body).hex(), cid

    def _state(self, run_id):
        with self.chain_lock:
            return self.rec.state(run_id)

    def _owner_of(self, run_id):
        with self.chain_lock:
            info = self.rec.info(run_id_bytes(run_id))
        return info["owner"] if info["kind"] else None

    def _mine(self, run_id, token):
        """The run's state kind, after checking that this token owns it. A run of someone else looks like a missing run."""
        if not re.fullmatch(r"[0-9a-f]{32}", run_id or ""):
            raise HttpError(404, "no such run")
        owner = self._owner_of(run_id)
        if owner is None or owner != self.owner(token):
            raise HttpError(404, "no such run")
        self._not_blocked(owner)
        rt = self.runtime.get(run_id)
        if rt:
            rt.last_seen = self.clock()
        return self._state(run_id)[0]

    def _entries(self, run_id):
        with self.chain_lock:
            return self.rec.entries(run_id)

    def _payload(self, run_id, kind, entries=None, which=-1):
        """The payload of an entry of this kind, checked against the hash on the chain."""
        found = [e for e in (entries if entries is not None else self._entries(run_id)) if e["kind"] == kind]
        if not found:
            return None
        e = found[which]
        body = self.ipfs.get(e["cid"])
        if payload_hash(body) != e["payload_hash"]:
            raise ValueError(f"the {kind} payload on IPFS does not match the chain")
        return json.loads(body)

    def _run_key(self, run_id, locked=None):
        if run_id not in self.keys:
            locked = locked or self._payload(run_id, "locked")
            self.keys[run_id] = unwrap_run_key(self.master, self.ipfs.get(locked["key_cid"]), run_id)
        return self.keys[run_id]

    def _put(self, run_key, run_id, name, data):
        return self.ipfs.add(encrypt(run_key, data, run_id, name))

    def _forget(self, run_id):
        self.runtime.pop(run_id, None)
        self.keys.pop(run_id, None)
        shutil.rmtree(os.path.join(self.workdir, run_id), ignore_errors=True)

    def check_structure(self, token, files, vft_text):                 # POST /structure-check
        """The structure checks on a file list, BEFORE a run exists: nothing is written to the chain."""
        self._user(token)
        if not isinstance(files, dict) or len(files) > 20_000 or not all(
                isinstance(k, str) and isinstance(v, int) and v >= 0 for k, v in files.items()):
            raise HttpError(400, "files must be {path: size}")
        if not isinstance(vft_text, str) or len(vft_text) > 100_000:
            vft_text = None
        return {"problems": lock_rules.check_files(files, vft_text.encode() if vft_text is not None else None)}

    # ---------- the routes' logic, in the order of one run ----------
    def _user(self, token):
        """The owner id of a token the operator has added; anything else is 401."""
        owner = self.owner(token)
        with self.chain_lock:
            if not self.rec.c.functions.users(owner).call():
                raise HttpError(401, "unknown user")
        self._not_blocked(owner)
        return owner

    def _not_blocked(self, owner):
        if self.book:
            self.book.check(owner.hex())

    def start_run(self, token):                                           # 1. POST /runs
        owner = self._user(token)
        run_id = uuid.uuid4().hex
        try:
            newest = self.drand.future_round(0)                   # nobody knew this public number before now (rule 10)
        except Exception:
            newest = None
        self._append(run_id, "started", {"run_id": run_id, "started_at": int(self.clock()), "drand_round_at_start": newest},
                     start_owner=owner)
        self.ids[run_id_bytes(run_id)] = run_id
        self.runtime[run_id] = Runtime(self.clock())
        return run_id

    def _wait_seed(self, lock_hash, rnd):
        deadline = self.clock() + self.seed_wait
        while True:
            try:
                return self.drand.make_seed(lock_hash, rnd)
            except Exception:                                             # the round does not exist yet
                if self.clock() > deadline or self._stop.is_set():
                    raise TimeoutError("the drand number was not available in time")
                time.sleep(2)

    def _flush_before_close(self, run_id):
        """A run that ends early keeps what it already sent: logs and flags not yet written to the chain."""
        rt = self.runtime.get(run_id)
        if rt:
            with rt.lock:
                if rt.pending and self._state(run_id)[0] in LOGGING_KINDS:
                    self._flush(run_id, rt)

    def _close(self, run_id, reason):
        try:
            if self._state(run_id)[0] in OPEN_KINDS:
                self._flush_before_close(run_id)
                self._append(run_id, "closed", {"reason": reason})
        except Exception:
            pass
        finally:
            self.runtime.pop(run_id, None)
            self.keys.pop(run_id, None)

    def plan(self, run_id, token):                                        # 5. GET /runs/{id}/plan  (None = 202 wait)
        kind = self._mine(run_id, token)
        if kind in ("started", "locked", "rows_picked"):
            return None
        if kind == "closed":
            e = self._payload(run_id, "closed") or {}
            raise HttpError(410, f"the run was closed: {e.get('reason', '')}")
        if kind not in LOGGING_KINDS:
            raise HttpError(409, f"the run is in state {kind}")
        ents = self._entries(run_id)
        locked, seeded = self._payload(run_id, "locked", ents), self._payload(run_id, "seed_made", ents)
        try:
            beacon = self.drand.time_of(seeded["drand_round"])
        except Exception:
            beacon = None
        return {"seed": seeded["seed"], "replay_env": locked.get("replay_env"),
                "base_model": locked["base_model"], "label": locked["dataset"]["label"], "beacon_time": beacon}

    def log(self, run_id, token, files):                                  # 6. POST /runs/{id}/log
        kind = self._mine(run_id, token)
        if kind not in LOGGING_KINDS:
            raise HttpError(409, f"the run is in state {kind}")
        if not isinstance(files, dict) or set(files) - set(LOG_FILES):
            raise HttpError(400, "files must hold only log.jsonl and alarms.jsonl")
        if any(not isinstance(v, list) or any(not isinstance(l, str) for l in v) for v in files.values()):
            raise HttpError(400, "each file must be a list of lines")
        if sum(len(l) for v in files.values() for l in v) > self.limits["log_request"]:
            raise HttpError(413, "log piece too large")
        flags = []
        for line in files.get("alarms.jsonl", []):
            try:
                flags.append(json.loads(line)["flag"])
            except (ValueError, KeyError, TypeError):
                raise HttpError(400, "an alarm line is not valid")
        if any(f not in FLAGS for f in flags):
            raise HttpError(400, "unknown alarm flag")
        rt = self.runtime.setdefault(run_id, Runtime(self.clock()))
        with rt.lock:
            rt.last_seen = self.clock()
            if any(files.values()):                                        # an empty piece is only a heartbeat
                data = canonical(files)
                piece = {"cid": self._put(self._run_key(run_id), run_id, f"piece{len(rt.pending)}", data),
                         "sha256": sha(data), "lines": sum(len(v) for v in files.values())}
                if flags:
                    piece["flags"] = sorted(set(flags))                    # shown on the site; a flag never changes a verdict
                rt.pending.append(piece)
            if len(rt.pending) >= self.pieces_per_entry:
                self._flush(run_id, rt)

    def _flush(self, run_id, rt):
        self._append(run_id, "log_piece", {"pieces": rt.pending})
        rt.pending = []

    def finish(self, run_id, token, files):                               # 7. POST /runs/{id}/finish  files = [(name, bytes)]
        kind = self._mine(run_id, token)
        if kind not in LOGGING_KINDS:
            raise HttpError(409, f"the run is in state {kind}")
        names = [n for n, _ in files]
        if not files or len(set(names)) != len(names):
            raise HttpError(400, "no files, or a file name used twice")
        total = 0
        for name, data in files:
            if not NAME_RE.match(name) or ".." in name or not name.endswith(UPLOAD_SUFFIX):
                raise HttpError(400, f"file not allowed: {name!r} (only .safetensors, .json and .jsonl)")
            if len(data) > self.limits["file"]:
                raise HttpError(413, f"{name} is too large")
            total += len(data)
        if total > self.limits["finish"]:
            raise HttpError(413, "the upload is too large")
        problems = lock_rules.check_outputs(names)                         # check 10
        if problems:
            raise HttpError(422, "; ".join(p["message"] for p in problems))
        rt = self.runtime.setdefault(run_id, Runtime(self.clock()))
        with rt.lock:
            key = self._run_key(run_id)
            stored = {n: {"sha256": sha(d), "size": len(d), "cid": self._put(key, run_id, f"file/{n}", d)}
                      for n, d in files}
            if rt.pending or kind == "seed_made":                          # seed_made may only be followed by log_piece
                self._flush(run_id, rt)
            self._append(run_id, "finished", {"files": stored})
        self.runtime.pop(run_id, None)
        try:
            self.supersede_older(self.owner(token), run_id)          # only the newest finished run can be submitted
        except Exception:
            pass                                                     # the janitor does it later

    def cancel(self, run_id, token, reason="cancelled by the user"):     # POST /runs/{id}/cancel
        kind = self._mine(run_id, token)
        if kind not in OPEN_KINDS:
            raise HttpError(409, f"the run is in state {kind}")
        self._flush_before_close(run_id)
        self._append(run_id, "closed", {"reason": str(reason)[:600]})
        self._forget(run_id)

    def submit(self, run_id, token):                                      # 8. POST /runs/{id}/submit
        kind = self._mine(run_id, token)
        if kind != "finished":
            raise HttpError(409, f"only a finished run can be submitted; this one is {kind}")
        self._append(run_id, "submitted", {})
        self.jobs.put(run_id)

    def delete(self, run_id, token):                                      # 8. POST /runs/{id}/delete
        kind = self._mine(run_id, token)
        if kind not in DELETABLE:
            raise HttpError(409, f"a run in state {kind} cannot be deleted")
        self._drop_files(run_id, "deleted")                               # payloads of hashes stay: they are the audit trail

    # ---------- the website's reads ----------
    def run_id_of(self, run_hash):
        run_hash = bytes(run_hash)
        if run_hash not in self.ids:
            with self.chain_lock:
                logs = self.rec.c.events.Entry.get_logs(from_block=0, argument_filters={"runId": run_hash})
            for e in logs:
                if NAMES[e.args.kind] == "started":
                    self.ids[run_hash] = json.loads(self.ipfs.get(e.args.cid))["run_id"]
                    break
        return self.ids.get(run_hash)

    def accepted_runs(self):
        """Run ids whose last entry is an accept verdict (files still there), oldest first. For the constitution check."""
        with self.chain_lock:
            found = self.rec.entries_of_kind("verdict")
        out = []
        for e in found:
            rid = self.run_id_of(e["run_hash"])
            if not rid or rid in out or self._state(rid)[0] != "verdict":
                continue
            try:
                body = self.ipfs.get(e["cid"])
                if payload_hash(body) == e["payload_hash"] and json.loads(body).get("result") == states.ACCEPT:
                    out.append(rid)
            except Exception:
                continue
        return out

    def list_runs(self, token):
        owner = self._user(token)
        with self.chain_lock:
            hashes = self.rec.runs_of(owner)
        out = []
        for attempt, h in enumerate(hashes, start=1):                 # every Train is one attempt, and stays counted
            rid = self.run_id_of(h)
            if rid:
                kind, seq = self._state(rid)
                out.append({"run_id": rid, "state": kind, "entries": seq, "attempt": attempt})
        return out

    def describe(self, run_id, token):
        kind = self._mine(run_id, token)
        ents = self._entries(run_id)
        with self.chain_lock:
            ok, msg = self.rec.verify(run_id, ents)
        info = {"run_id": run_id, "state": kind, "entries": [{"seq": e["seq"], "kind": e["kind"], "cid": e["cid"],
                "payload_hash": e["payload_hash"].hex()} for e in ents], "chain_ok": ok, "chain_message": msg,
                "can_submit": kind == "finished", "can_delete": kind in DELETABLE}
        for k in ("verdict", "checker_failed", "closed"):
            if kind == k:
                try:
                    info["result"] = self._payload(run_id, k, ents)
                except Exception:
                    info["result"] = None
        return info

    def trace(self, run_id, token):                                       # GET /runs/{id}/trace
        """Everything the record holds about a run, readable: each entry with its payload (hashes, CIDs, small numbers),
        and a summary. Nothing secret is in a payload, so this is safe to show or save."""
        kind = self._mine(run_id, token)
        ents = self._entries(run_id)
        with self.chain_lock:
            ok, msg = self.rec.verify(run_id, ents)
        out = []
        for e in ents:
            try:
                body = self.ipfs.get(e["cid"])
                payload = json.loads(body) if payload_hash(body) == e["payload_hash"] else {"error": "payload does not match the chain"}
            except Exception:
                payload = {"error": "payload not available (deleted?)"}
            out.append({"seq": e["seq"], "kind": e["kind"], "payload_hash": e["payload_hash"].hex(), "cid": e["cid"], "payload": payload})
        by = {}
        for e in out:
            by.setdefault(e["kind"], []).append(e["payload"])
        g = lambda k: (by.get(k) or [{}])[-1]
        lk, sd, fin = g("locked"), g("seed_made"), g("finished")
        summary = {"state": kind, "dataset_sha256": (lk.get("dataset") or {}).get("sha256"), "codebase_sha256": (lk.get("codebase") or {}).get("sha256"),
                   "environment_sha256": (lk.get("env") or {}).get("sha256"), "replay_env": lk.get("replay_env"),
                   "seed": sd.get("seed"), "drand_round": sd.get("drand_round") or lk.get("drand_round"),
                   "log_pieces": sum(len(p.get("pieces", [])) for p in by.get("log_piece", [])),
                   "flags": sorted({f for p in by.get("log_piece", []) for x in p.get("pieces", []) for f in x.get("flags", [])}),
                   "dataset_label": (lk.get("dataset") or {}).get("label"),
                   "base_model": lk.get("base_model"), "project": lk.get("vft"), "result_files": {n: {"sha256": m["sha256"], "size": m["size"]} for n, m in (fin.get("files") or {}).items()},
                   "verdicts": [{"kind": e["kind"], **e["payload"]} for e in out if e["kind"] in ("verdict", "checker_failed")],
                   "closed_reason": g("closed").get("reason"), "replaced_by": g("superseded").get("by")}
        with self.chain_lock:
            attempts = [bytes(h) for h in self.rec.runs_of(self.owner(token))]
        summary["attempt"], summary["attempts"] = attempts.index(run_id_bytes(run_id)) + 1, len(attempts)
        if kind == "submitted":
            summary["queue_ahead"] = self.queue_ahead(run_id)
        return {"run_id": run_id, "chain_ok": ok, "chain_message": msg, "summary": summary, "entries": out}

    # ---------- timers, restart, workers ----------
    def sweep(self):
        """Close every open run that has been silent for longer than the idle time."""
        now = self.clock()
        for run_id, rt in list(self.runtime.items()):
            if now - rt.last_seen > self.idle:
                self._close(run_id, f"incomplete: no message for {self.idle} seconds")

    def recover(self):
        """After a restart: append closed for every run that was still open when the server went down."""
        with self.chain_lock:
            logs = self.rec.c.events.Entry.get_logs(from_block=0)
        last, started = {}, {}
        for e in logs:
            last[bytes(e.args.runId)] = NAMES[e.args.kind]
            if NAMES[e.args.kind] == "started":
                started[bytes(e.args.runId)] = e.args.cid
        closed = []
        for h, kind in last.items():
            if kind == "submitted":                                   # was waiting for its replay: back in the queue
                rid = self.ids.get(h) or json.loads(self.ipfs.get(started[h]))["run_id"]
                self.ids[h] = rid
                self.jobs.put(rid)
            if kind in OPEN_KINDS:
                rid = self.run_id_of(h) if h in self.ids else json.loads(self.ipfs.get(started[h]))["run_id"]
                self.ids[h] = rid
                self._append(rid, "closed", {"reason": "the server was restarted while the run was open"})
                closed.append(rid)
        return closed

    def start_background(self, sweep_every=10):
        def sweeper():
            next_clean = 0.0                                          # once at start, then every hour
            while not self._stop.wait(sweep_every):
                try:
                    self.sweep()
                    if time.time() >= next_clean:
                        next_clean = time.time() + 3600
                        self.clean()
                except Exception:
                    pass

        def worker():
            while not self._stop.is_set():
                try:
                    run_id = self.jobs.get(timeout=1)
                except queue.Empty:
                    continue
                self.replaying = run_id
                try:
                    self.process(run_id)
                except Exception:
                    pass
                finally:
                    self.replaying = None
        for fn in (sweeper, worker):
            threading.Thread(target=fn, daemon=True).start()

    def queue_ahead(self, run_id):
        """How many replays come before this submitted run. 0: it is being replayed now, or is next."""
        with self.jobs.mutex:
            waiting = list(self.jobs.queue)
        if run_id == self.replaying or run_id not in waiting:
            return 0
        return waiting.index(run_id) + (1 if self.replaying else 0)

    def stop(self):
        self._stop.set()

    # ---------- Step 7: replay and verdict ----------
    def process(self, run_id):
        """Replay a submitted run and write the verdict. Every attempt stays on the record; a crash of our own replay
        is checker_failed, never a reject. Up to max_attempts tries. Also used to retry a checker_failed run."""
        result = None
        for attempt in range(1, self.max_attempts + 1):
            kind = self._state(run_id)[0]
            if kind not in ("submitted", "checker_failed"):
                return kind
            t0 = time.time()
            try:
                result, reason = self._check_once(run_id, attempt)
            except Exception as e:
                result, reason = "checker_failed", f"checker error: {type(e).__name__}: {str(e)[:300]}"
            body = {"result": result, "reason": reason, "seconds": round(time.time() - t0, 1), "attempt": attempt}
            self._append(run_id, "checker_failed" if result == "checker_failed" else "verdict", body)
            if result != "checker_failed":
                break
        return result

    def _check_once(self, run_id, attempt):
        with self.chain_lock:
            ok, msg = self.rec.verify(run_id)
        if not ok:
            return "checker_failed", f"the record does not verify: {msg}"       # look at our own side first
        ents = self._entries(run_id)
        locked, seeded, fin = (self._payload(run_id, k, ents) for k in ("locked", "seed_made", "finished"))
        if None in (locked, seeded, fin):
            return "checker_failed", "an entry needed for the replay is missing"
        return self._check_project(run_id, attempt, locked, seeded, fin)
