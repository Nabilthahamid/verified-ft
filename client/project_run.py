"""The Train action for a project that follows the project folder rules (docs/ARCHITECTURE.md):
check the folder -> lock it on the server -> wait for the seed -> run prep, then train, on a private copy ->
send logs and alarms while it runs -> upload outputs/. No pause and no resume: any stop closes the run."""
import collections, hashlib, json, os, shutil, subprocess, sys, tempfile, threading, time, webbrowser
import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from client import alarms, lock_rules
from client.cli import _cancel, _check, collect_env, default_device, one_at_a_time, why_not
from client.tail import new_pieces
from common import model_store, project_files as pf, project_schema
from common.envinfo import differences, fingerprint


def read_project(project):
    """(report, files to send {rel: bytes}, alarm lines). Files that hold a token or key are left out."""
    report = lock_rules.check_project(project)
    files, flags = {}, []
    for rel in report["files"]:
        with open(os.path.join(project, *rel.split("/")), "rb") as f:
            data = f.read()
        if alarms.has_secret(rel, data):
            report["skipped"].append((rel, "holds what looks like a token or key: never sent"))
            flags.append(alarms.line("secret_excluded", rel))
        else:
            files[rel] = data
    flags += [alarms.line("secret_excluded", rel) for rel, why in report["skipped"] if why.startswith("looks like a secret")]
    report["problems"] = sorted(report["problems"] + lock_rules.check_contents(files), key=lambda p: p["check"])
    if len(files) != len(report["files"]) and not report["problems"]:          # is it still a complete project?
        report["problems"] = lock_rules.check_files({f: len(d) for f, d in files.items()}, files.get("vft.json"))
    report["files"] = sorted(files)
    return report, files, flags


def start_project(server, token, project, models=None, confirm=lambda files, skipped: True, say=print,
                  cancelled=lambda: False, device=None, poll=2.0, tick=2.0, heartbeat=30.0, open_site=True, state_dir=None):
    """Returns the run id, or None if no run was started."""
    H = {"Authorization": f"Bearer {token}"}
    project = os.path.abspath(project)
    return one_at_a_time(server, H, say, state_dir, lambda lock: _run(
        server, H, lock, project, models, confirm, say, cancelled, device or default_device(), poll, tick, heartbeat, open_site))


def _shared_model(server, H, base, models, say):
    """Download the base model from the server when it is one of its shared-model versions; else None."""
    from client import model as shared
    try:
        srv = shared.Server(server, H["Authorization"][len("Bearer "):])
        return shared.pull_for_base(srv, base, models, say)
    except Exception:
        return None


def _run(server, H, lock, project, models, confirm, say, cancelled, device, poll, tick, heartbeat, open_site):
    report, files, flags = read_project(project)
    if report["problems"]:
        say("Training was not started. The project does not follow the required structure:")
        for p in report["problems"]:
            say(f"  [check {p['check']}] {p['message']}")
        return None
    if not confirm(report["files"], report["skipped"]):
        return None
    vft = project_schema.parse(files["vft.json"])
    if pf.not_supported(vft):
        say(f"Training was not started (unsupported). {pf.not_supported(vft)}"); return None
    base = vft["base_model"]
    try:
        say(f"Getting the base model {base['hf_repo']} ...")
        try:
            model_dir = model_store.resolve(base["hf_repo"], base["commit"], models, download=False)
        except FileNotFoundError:                    # a shared-model version comes from the server, checked; else as before
            model_dir = _shared_model(server, H, base, models, say) or model_store.resolve(base["hf_repo"], base["commit"], models)
    except Exception as e:
        say(f"Could not start: the base model is not available ({str(e)[:200]})"); return None
    try:
        run = _check(requests.post(f"{server}/runs", headers=H, timeout=30)).json()["run_id"]
    except Exception as e:
        say(why_not(server, e)); return None
    lock.mark(server, run)
    say(f"RUN_ID {run}")

    def cancel(why):
        _cancel(server, H, run, why); lock.clear()
        say(f"Run closed: {why}. Start again from the beginning.")
        return run

    try:
        answer = _check(requests.post(f"{server}/runs/{run}/project", headers=H, timeout=600,
                                      files={"codebase": ("project.zip", pf.pack(files))},
                                      data={"env": json.dumps(collect_env())})).json()
    except Exception as e:
        return cancel(f"the project was not accepted: {str(e)[:600]}")
    say(f"Project is locked on the server (data: {answer['label']}). Waiting for the random number.")
    while True:
        if cancelled():
            return cancel("cancelled by the user")
        try:
            r = requests.get(f"{server}/runs/{run}/plan", headers=H, timeout=30)
        except requests.RequestException as e:
            return cancel(f"lost contact with the server: {str(e)[:120]}")
        if r.status_code == 200:
            plan = r.json(); break
        if r.status_code != 202:
            lock.clear(); say(f"Server stopped the run: {r.text}"); return run
        time.sleep(poll)
    flags += alarms.beacon_clock(plan.get("beacon_time"))

    if plan.get("replay_env"):
        diff = differences(fingerprint(device), plan["replay_env"])
        if diff:
            return cancel("environment_mismatch: this PC's software differs from the server's, so the replay could not match: "
                          + "; ".join(f"{k}: yours {a}, needed {b}" for k, a, b in diff))
    if model_store.dir_hash(model_dir) != plan["base_model"]["sha256"]:
        return cancel("this PC's copy of the base model differs from the server's")

    work = tempfile.mkdtemp(prefix="vft_")
    try:
        pf.materialize(files, vft, work)
        outputs = os.path.join(work, "outputs")
        env = {k: v for k, v in os.environ.items() if k != "VFT_TOKEN"}      # training never sees the token
        env.update(pf.train_env(plan["seed"], work, model_dir))
        watch, clock = alarms.FileWatch(project, files), alarms.ClockWatch()
        offsets, last_sent = {}, 0.0

        def send(force=False):
            nonlocal offsets, last_sent, flags
            flags += clock.check() + watch.check() + alarms.take_from_extension(project)
            pieces, new_offsets = new_pieces(outputs, offsets)
            if flags:
                pieces["alarms.jsonl"] = flags
            if pieces or force or time.time() - last_sent >= heartbeat:        # an empty piece is a heartbeat
                _check(requests.post(f"{server}/runs/{run}/log", headers=H, json={"files": pieces}, timeout=60))
                for flag in flags:
                    say(f"Flag added to the record: {json.loads(flag)['flag']}")
                offsets, last_sent, flags = new_offsets, time.time(), []

        say("Training started. It cannot be paused: stopping it closes the run for good.")
        deadline = time.time() + pf.max_seconds(vft)
        for name, args in pf.steps(vft):
            say(f"Running {name}: python {' '.join(args)}")
            proc = subprocess.Popen([sys.executable, *args], cwd=work, env=env, stderr=subprocess.PIPE,
                                    start_new_session=os.name != "nt")
            errors, reader = _show_errors(proc)
            try:
                while proc.poll() is None:
                    try:
                        proc.wait(timeout=tick)
                    except subprocess.TimeoutExpired:
                        pass
                    if cancelled():
                        _kill(proc); return cancel("cancelled by the user")
                    if time.time() > deadline:
                        _kill(proc); return cancel("incomplete: the time limit in vft.json (limits.max_minutes) was reached")
                    send()
            except KeyboardInterrupt:
                _kill(proc); return cancel("cancelled by the user (Ctrl-C)")
            except Exception as e:
                _kill(proc); return cancel(f"lost contact with the server: {str(e)[:120]}")
            reader.join(timeout=10)
            if proc.returncode != 0:
                return cancel(f"incomplete: {name} {end_reason(proc.returncode, ''.join(errors))} (exit code {proc.returncode})")
        try:
            send(force=True)
        except Exception as e:
            return cancel(f"lost contact with the server: {str(e)[:120]}")

        results = pf.result_files(outputs)
        problems = lock_rules.check_outputs(list(results))
        if problems:
            return cancel("incomplete: " + "; ".join(p["message"] for p in problems))
        contents = {}
        for rel, full in results.items():
            with open(full, "rb") as f:
                contents[rel] = f.read()
        contents["manifest.json"] = json.dumps(
            {"seed": plan["seed"], "files": {r: hashlib.sha256(d).hexdigest() for r, d in sorted(contents.items()) if r != "manifest.json"}},
            sort_keys=True).encode()
        try:
            _check(requests.post(f"{server}/runs/{run}/finish", headers=H, timeout=3600,
                                 files=[("files", (rel, data)) for rel, data in sorted(contents.items())]))
        except Exception as e:
            return cancel(f"the result could not be uploaded: {str(e)[:300]}")
        lock.clear()
        for rel, data in contents.items():                       # give the user the results in their own folder
            dest = os.path.join(project, "outputs", *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
        say("Training finished and uploaded. Open the website to Submit or Delete.")
        if open_site:
            webbrowser.open(f"{server}/runs/{run}")
        return run
    finally:
        shutil.rmtree(work, ignore_errors=True)


OOM_SIGNS = ("out of memory", "CUDA error", "cuda runtime error", "CUBLAS", "DefaultCPUAllocator: not enough memory", "MemoryError")


def end_reason(code, errors=""):
    """Why training ended, from what is left behind. The first that fits (corner case 2). Only "ok" is complete."""
    if code == 0:
        return "ok"
    if code in (-2, 130, 0xC000013A) or "KeyboardInterrupt" in errors:
        return "interrupted"
    if code in (-9, -15, 137, 143):
        return "killed"
    if any(sign.lower() in errors.lower() for sign in OOM_SIGNS):
        return "oom_or_cuda_error"
    if "Traceback" in errors or 0 < code < 256 or code in (0xC0000005, 0xC0000409):
        return "crashed"
    return "unknown_exit"


def _show_errors(proc):
    """Print the training's error output as it comes, and keep its end to explain a crash."""
    last = collections.deque(maxlen=60)

    def read():
        for line in iter(proc.stderr.readline, b""):
            text = line.decode("utf-8", errors="replace")
            last.append(text)
            try:
                sys.stderr.write(text)
                sys.stderr.flush()
            except (OSError, UnicodeError, ValueError):
                pass
    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    return last, thread


def _kill(proc):
    """Stop the training and every process it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            pass
    proc.kill()
    proc.wait()
