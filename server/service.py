"""The server's logic, with no web code in it (server/app.py adds the routes). There is no database:
the record is the RunRecord contract, every file is on IPFS (encrypted), and the only other state is temporary
(a per-run timer and the pieces not yet written to the chain). Everything it needs is passed in, so tests can use
an in-memory chain, an in-memory IPFS, a fake drand and a fake sandbox.

The order of one run (Step 4 of the guide):
  start -> inputs (lock) -> rows_picked -> seed_made -> log pieces / checkpoints -> finish -> submit -> replay -> verdict
"""
import json, os, queue, re, shutil, subprocess, sys, threading, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from common.chainrecord import canonical, payload_hash, pseudonym, run_id_bytes, NAMES
from common.crypt import new_key, encrypt, decrypt, wrap_run_key, unwrap_run_key
from common.cmd import TRAINER_ARGS
from common.hashing import sha
from common.filters import FilterError, select_rows, validate_spec
from common.envinfo import fingerprint
from common.model_store import dir_hash
from server import drand as drand_module
from client import lock_rules                                 # the SAME file the user's extension runs
from server.replay import decide
from server.errors import HttpError
from server.janitor import Janitor, KEEP_DAYS, collect_cids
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

TRAINER = os.path.join(HERE, "..", "trainer", "train.py")
SANDBOX = os.path.join(HERE, "..", "sandbox", "run_sandboxed.py")

OPEN_KINDS = ("started", "locked", "rows_picked", "seed_made", "log_piece", "checkpoint")   # can still be closed
LOGGING_KINDS = ("seed_made", "log_piece", "checkpoint")
DELETABLE = ("finished", "closed", "checker_failed", "verdict")
LOG_FILES = ("log.jsonl", "checkpoints.jsonl", "alarms.jsonl")
FLAGS = ("outside_train_action", "workspace_changed_during_run", "suspend_or_clock_jump", "secret_excluded")
UPLOAD_SUFFIX = (".safetensors", ".json", ".jsonl")          # no pickle, ever
NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,100}(/[A-Za-z0-9_.\-]{1,100})?$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


class SandboxError(Exception):
    pass


def run_sandbox(code_path, data_path, outdir, min_keep):
    """The real sandbox (Step 3): Linux only. Returns (row numbers, summary). The output folder is made here, new and empty."""
    if not sys.platform.startswith("linux"):
        raise SandboxError("the data-code sandbox needs Linux (kernel 5.13 or newer)")
    os.makedirs(outdir)
    p = subprocess.run([sys.executable, SANDBOX, code_path, data_path, outdir, str(min_keep)],
                       capture_output=True, timeout=120)
    if p.returncode != 0:
        raise SandboxError(p.stderr.decode(errors="replace")[-400:] or "the sandbox rejected the data code")
    with open(os.path.join(outdir, "out1.jsonl")) as f:
        ids = sorted(int(x) for x in f.read().split())
    return ids, json.loads(p.stdout)


def clean_settings(raw):
    """Only the trainer's own settings, as plain numbers (and the module list). Anything else is refused."""
    if not isinstance(raw, dict):
        raise HttpError(400, "settings must be a JSON object")
    out = {}
    for k, v in raw.items():
        if k not in TRAINER_ARGS:
            raise HttpError(400, f"unknown setting: {k}")
        if k == "target_modules":
            if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z_]+(,[A-Za-z_]+)*", v):
                raise HttpError(400, "target_modules must be a comma-separated list of names")
        elif k == "lr":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 1:
                raise HttpError(400, "lr must be a number above 0 and at most 1")
        else:
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 1_000_000:
                raise HttpError(400, f"{k} must be a whole number")
        out[k] = v
    return out


class Runtime:
    """Temporary, per open run: the idle timer and log pieces not yet written to the chain."""
    def __init__(self, now):
        self.last_seen, self.pending, self.lock = now, [], threading.RLock()


class Service(ProjectFlow, Janitor, Viewer):
    def __init__(self, rec, ipfs, master_key, model_dir, workdir, device="cuda", min_keep=0.7, idle_seconds=120,
                 replay_timeout=6 * 3600, max_attempts=3, drand=drand_module, sandbox=run_sandbox, clock=time.time,
                 limits=None, seed_wait=600, pieces_per_entry=10, trainer=TRAINER, models=None, runner=jail_runner,
                 public_check=public_dataset_check, keep_days=KEEP_DAYS):
        self.rec, self.ipfs, self.master, self.model_dir, self.workdir = rec, ipfs, master_key, model_dir, workdir
        self.device, self.min_keep, self.idle, self.replay_timeout = device, min_keep, idle_seconds, replay_timeout
        self.max_attempts, self.drand, self.sandbox, self.clock = max_attempts, drand, sandbox, clock
        self.seed_wait, self.pieces_per_entry = seed_wait, pieces_per_entry
        self.keep_seconds = keep_days * 86400
        self.limits = dict(dataset=200 << 20, codebase=200 << 20, filter=200_000, file=1 << 30, finish=2 << 30,
                           log_request=2 << 20)
        self.limits.update(limits or {})
        self.trainer = trainer
        with open(trainer, "rb") as f:
            self.trainer_sha256 = sha(f.read())
        self._model_sha, self._model_hashes = None, {}
        self.models, self.runner, self.public_check = models, runner, public_check     # for user projects
        self.projects = set()                                       # open runs that are user projects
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

    @property
    def model_sha256(self):
        if self._model_sha is None:
            self._model_sha = dir_hash(self.model_dir)
        return self._model_sha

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
        self.projects.discard(run_id)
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

    def store_inputs(self, run_id, token, dataset, codebase, filter_code, settings, filter_kind="code", env=None):    # 2. POST /runs/{id}/inputs
        if self._mine(run_id, token) != "started":
            raise HttpError(409, "inputs were already sent for this run")
        lim = self.limits
        if len(dataset) > lim["dataset"] or len(codebase) > lim["codebase"] or len(filter_code) > lim["filter"]:
            raise HttpError(413, "a file is too large")
        if not dataset.strip():
            raise HttpError(400, "the dataset is empty")
        settings = clean_settings(settings)
        spec = None
        if filter_kind == "menu":                                         # no user code: a JSON spec for the fixed filter menu
            try:
                spec = validate_spec(json.loads(filter_code))
            except (ValueError, FilterError) as e:
                raise HttpError(400, f"filter menu: {e}")
        elif filter_kind == "code":
            if self.sandbox is run_sandbox and not sys.platform.startswith("linux"):
                raise HttpError(400, "custom filter code needs a Linux server; use the filter menu (a .json spec)")
        else:
            raise HttpError(400, "filter_kind must be menu or code")
        if env is not None:
            env = canonical(env) if isinstance(env, dict) and len(json.dumps(env)) <= 300_000 else None
            if env is None:
                raise HttpError(400, "env must be a JSON object under 300 KB")
        run_key = new_key()
        self.keys[run_id] = run_key
        key_cid = self.ipfs.add(wrap_run_key(self.master, run_key, run_id))
        parts = {}
        for name, data in (("dataset", dataset), ("codebase", codebase), ("filter", filter_code)):
            parts[name] = {"sha256": sha(data), "cid": self._put(run_key, run_id, name, data), "size": len(data)}
        parts["filter"]["kind"] = filter_kind
        if spec is not None:
            parts["filter"]["spec"] = spec                                # small, not secret: shown in the trace
        if env is not None:
            parts["env"] = {"sha256": sha(env), "cid": self._put(run_key, run_id, "env", env), "size": len(env)}
        try:
            rnd = self.drand.future_round(60)
        except Exception as e:
            raise HttpError(503, f"could not get a drand round: {type(e).__name__}")
        locked = {"dataset": parts["dataset"], "codebase": parts["codebase"], "filter": parts["filter"], "env": parts.get("env"),
                  "key_cid": key_cid, "settings": settings, "drand_round": rnd, "min_keep": self.min_keep,
                  "trainer_sha256": self.trainer_sha256, "model_sha256": self.model_sha256, "replay_env": self.replay_env}
        lock_hash, _ = self._append(run_id, "locked", locked)             # only now does the random number matter
        threading.Thread(target=self._pick_and_seed, args=(run_id, run_key, dataset, filter_code, lock_hash, rnd, spec),
                         daemon=True).start()
        return {"lock_hash": lock_hash, "drand_round": rnd}

    def _pick_and_seed(self, run_id, run_key, dataset, filter_code, lock_hash, rnd, spec=None):
        """3 and 4: run the data code in the sandbox, write rows_picked; then wait for drand and write seed_made."""
        work = os.path.join(self.workdir, run_id)
        try:
            os.makedirs(work, exist_ok=True)
            n_rows = len(dataset.splitlines())
            if spec is not None:                                           # the fixed menu: trusted code, no sandbox
                ids = select_rows(dataset.splitlines(), spec)
                if len(ids) < self.min_keep * n_rows:
                    raise FilterError(f"fewer rows kept than the declared floor ({self.min_keep:.0%})")
                summary = {"sha256": sha(",".join(map(str, ids)).encode())}
            else:
                code_path, data_path = os.path.join(work, "user_filter.py"), os.path.join(work, "dataset.jsonl")
                with open(code_path, "wb") as f:
                    f.write(filter_code)
                with open(data_path, "wb") as f:
                    f.write(dataset)
                ids, summary = self.sandbox(code_path, data_path, os.path.join(work, "rows_out"), self.min_keep)
            body = ",".join(map(str, ids)).encode()
            self._append(run_id, "rows_picked", {
                "rows_cid": self._put(run_key, run_id, "rows", body), "rows_sha256": sha(body),
                "count": len(ids), "dataset_rows": n_rows, "share_kept": round(len(ids) / max(1, n_rows), 6),
                "min_keep": self.min_keep, "sandbox_sha256": summary.get("sha256")})
            self._append(run_id, "seed_made", {"seed": self._wait_seed(lock_hash, rnd), "drand_round": rnd, "lock_hash": lock_hash})
        except Exception as e:
            self._close(run_id, f"server could not prepare the run: {type(e).__name__}: {str(e)[-300:]}")
        finally:
            shutil.rmtree(work, ignore_errors=True)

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
        locked, picked, seeded = (self._payload(run_id, k, ents) for k in ("locked", "rows_picked", "seed_made"))
        if locked.get("mode") == "project":
            try:
                beacon = self.drand.time_of(seeded["drand_round"])
            except Exception:
                beacon = None
            return {"mode": "project", "seed": seeded["seed"], "replay_env": locked.get("replay_env"),
                    "base_model": locked["base_model"], "label": locked["dataset"]["label"], "beacon_time": beacon}
        rows = decrypt(self._run_key(run_id, locked), self.ipfs.get(picked["rows_cid"]), run_id, "rows")
        return {"rows": [int(x) for x in rows.decode().split(",") if x], "seed": seeded["seed"],
                "settings": locked["settings"], "trainer_sha256": locked["trainer_sha256"], "replay_env": locked.get("replay_env")}

    def log(self, run_id, token, files):                                  # 6. POST /runs/{id}/log
        kind = self._mine(run_id, token)
        if kind not in LOGGING_KINDS:
            raise HttpError(409, f"the run is in state {kind}")
        if not isinstance(files, dict) or set(files) - set(LOG_FILES):
            raise HttpError(400, "files must hold only log.jsonl, checkpoints.jsonl and alarms.jsonl")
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
        checkpoints = []
        # a user's own code writes its own checkpoint lines: they are kept in the log pieces, not as chain entries
        for line in [] if run_id in self.projects else files.get("checkpoints.jsonl", []):
            try:
                c = json.loads(line)
                ok = isinstance(c, dict) and isinstance(c.get("step"), int) and all(
                    isinstance(c.get(k), str) and HEX64.match(c[k]) for k in ("adapter", "optimizer", "checkpoint"))
            except ValueError:
                ok = False
            if not ok:
                raise HttpError(400, "a checkpoint line is not valid")
            checkpoints.append({k: c[k] for k in ("step", "adapter", "optimizer", "checkpoint")})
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
            kind = self._state(run_id)[0]
            if len(rt.pending) >= self.pieces_per_entry or (checkpoints and kind == "seed_made"):
                self._flush(run_id, rt)                                    # seed_made may only be followed by log_piece
            for c in checkpoints:
                self._append(run_id, "checkpoint", c)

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
        if (self._payload(run_id, "locked") or {}).get("mode") == "project":
            problems = lock_rules.check_outputs(names)                     # check 10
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
        lk, rp, sd, fin = g("locked"), g("rows_picked"), g("seed_made"), g("finished")
        summary = {"state": kind, "dataset_sha256": (lk.get("dataset") or {}).get("sha256"), "codebase_sha256": (lk.get("codebase") or {}).get("sha256"),
                   "filter": {k: v for k, v in (lk.get("filter") or {}).items() if k != "cid"}, "environment_sha256": (lk.get("env") or {}).get("sha256"),
                   "settings": lk.get("settings"), "replay_env": lk.get("replay_env"), "trainer_sha256": lk.get("trainer_sha256"), "base_model_sha256": lk.get("model_sha256"),
                   "rows_kept": rp.get("count"), "dataset_rows": rp.get("dataset_rows"), "share_kept": rp.get("share_kept"),
                   "seed": sd.get("seed"), "drand_round": sd.get("drand_round") or lk.get("drand_round"),
                   "log_pieces": sum(len(p.get("pieces", [])) for p in by.get("log_piece", [])),
                   "flags": sorted({f for p in by.get("log_piece", []) for x in p.get("pieces", []) for f in x.get("flags", [])}),
                   "mode": lk.get("mode", "recipe"), "dataset_label": (lk.get("dataset") or {}).get("label"),
                   "base_model": lk.get("base_model"), "project": lk.get("vft"),
                   "checkpoints": by.get("checkpoint", []), "result_files": {n: {"sha256": m["sha256"], "size": m["size"]} for n, m in (fin.get("files") or {}).items()},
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
        locked, picked, seeded, fin = (self._payload(run_id, k, ents) for k in
                                       ("locked", "rows_picked", "seed_made", "finished"))
        if None in (locked, picked, seeded, fin):
            return "checker_failed", "an entry needed for the replay is missing"
        if locked.get("mode") == "project":
            return self._check_project(run_id, attempt, locked, seeded, fin)
        if locked["trainer_sha256"] != self.trainer_sha256:
            return "checker_failed", "the server's trainer is not the one locked at Start"
        if locked.get("model_sha256") != self.model_sha256:
            return "checker_failed", "the server's base model is not the one locked at Start"
        key = self._run_key(run_id, locked)

        def fetch(entry, name):                                                # decrypt and check against the chain's hash
            data = decrypt(key, self.ipfs.get(entry["cid"]), run_id, name)
            if sha(data) != entry["sha256"]:
                raise ValueError(f"{name} does not match its recorded hash")
            return data

        dataset = fetch(locked["dataset"], "dataset")
        rows_blob = decrypt(key, self.ipfs.get(picked["rows_cid"]), run_id, "rows")
        if sha(rows_blob) != picked["rows_sha256"]:
            raise ValueError("the locked rows do not match their recorded hash")
        rows = [int(x) for x in rows_blob.decode().split(",") if x]
        work = os.path.join(self.workdir, f"replay_{run_id}_{attempt}_{int(time.time())}")
        try:
            os.makedirs(work)
            data_path, sub_dir = os.path.join(work, "dataset.jsonl"), os.path.join(work, "submitted")
            with open(data_path, "wb") as f:
                f.write(dataset)
            for name, meta in fin["files"].items():
                dest = os.path.join(sub_dir, *name.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(fetch(meta, f"file/{name}"))
            locked_fields = {"data_sha256": sha(b"\n".join(dataset.splitlines())),     # same recipe as the trainer's manifest
                             "rows_sha256": sha(",".join(map(str, rows)).encode()), "seed": seeded["seed"]}
            return decide(sub_dir, locked_fields, self.model_dir, data_path, rows, seeded["seed"], locked["settings"],
                          os.path.join(work, "replay_work"), device=self.device, timeout=self.replay_timeout)
        finally:
            shutil.rmtree(work, ignore_errors=True)
