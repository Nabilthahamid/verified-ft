"""The Start program on the user's PC (Windows or Linux). No pause, no resume, no edit: it runs once, or it is cancelled and the run
is closed for good. If this program is killed or the PC loses power, the server closes the run after 120 s of silence, and the next
Start on this PC also closes it. Either way the user starts again from the beginning."""
import hashlib, json, os, platform, stat, subprocess, sys, tempfile, time, webbrowser
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from client.collect import collect, make_zip
from client.runlock import RunLock
from common.cmd import trainer_cmd
from common import connection
from common.envinfo import differences, fingerprint
from client.tail import new_pieces

TRAINER = os.path.join(HERE, "..", "trainer", "train.py")
UPLOAD_SUFFIX = (".safetensors", ".json", ".jsonl")           # no pickle, ever


def default_device():
    """cuda when PyTorch can use the GPU, otherwise cpu (the trainer would crash on a missing GPU)."""
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def collect_env():
    """What this PC runs the trainer on: stored (encrypted) and hashed in the record, so a later replay on other software is explainable."""
    env = {"python": platform.python_version(), "platform": platform.platform(), "machine": platform.machine(), "trainer_file": os.path.basename(TRAINER)}
    try:
        import importlib.metadata as md
        env["packages"] = sorted(f"{d.metadata['Name']}=={d.version}" for d in md.distributions() if d.metadata["Name"])
    except Exception:
        pass
    try:
        import torch
        env.update(torch=torch.__version__, cuda=torch.version.cuda, gpu=torch.cuda.get_device_name(0) if torch.cuda.is_available() else None)
    except Exception:
        pass
    try:
        env["nvidia_smi"] = subprocess.run(["nvidia-smi"], capture_output=True, timeout=15).stdout.decode(errors="replace")[:6000]
    except Exception:
        pass
    return env


def _check(r):
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise RuntimeError(f"{r.status_code}: {detail}")
    return r


def why_not(server, e):
    """A plain sentence for the user when the server could not be asked to start a run."""
    text = str(e)
    if isinstance(e, requests.exceptions.SSLError):
        return (f"Could not start: the certificate of {server} is not trusted. "
                "Set the server's certificate file (setting verifiedFt.serverCert, or --cert).")
    if isinstance(e, requests.ConnectionError) or isinstance(e, requests.Timeout):
        return f"Could not start: the server at {server} cannot be reached. Check the address and that it is running."
    if text.startswith("401"):
        return "Could not start: the server did not accept your token. Set it again."
    if "already has an open run" in text:
        return "Could not start: you already have a run training. Cancel it first (website or VS Code)."
    return f"Could not start: {text[:200]}"


def start(server, token, dataset, code_dir, filter_file, model_dir, settings,
          confirm=lambda files, skipped: True, say=print, cancelled=lambda: False,
          device=None, poll=2.0, tick=5.0, heartbeat=30.0, open_site=True, state_dir=None):
    """Returns the run id, or None if nothing was started: not confirmed, another run active on this PC, or the server said no."""
    H = {"Authorization": f"Bearer {token}"}
    device = device or default_device()
    return one_at_a_time(server, H, say, state_dir, lambda lock: _run(
        server, H, lock, dataset, code_dir, filter_file, model_dir, settings, confirm, say, cancelled, device, poll, tick, heartbeat, open_site))


def one_at_a_time(server, H, say, state_dir, body):
    """Run body(lock) as the only run on this PC, after closing a run that an earlier, dead program left open."""
    try:
        connection.check_address(server)                      # the token never travels unencrypted to another PC
    except ValueError as e:
        say(f"Could not start: {e}"); return None
    lock = RunLock(state_dir)
    if not lock.acquire():
        say("Another verified run is already active on this PC. Finish or cancel it first."); return None
    try:
        old = lock.interrupted_run()
        if old:                                                   # an earlier run died without finishing: close it, for good
            if old["server"] == server:
                try:
                    requests.post(f"{server}/runs/{old['run_id']}/cancel", headers=H, json={"reason": "interrupted: the Start program ended before the run finished"}, timeout=30)
                except requests.RequestException as e:           # keep the marker: it is closed at the next Start that reaches the server
                    say(why_not(server, e)); return None
            lock.clear()
            say(f"An earlier run ({old['run_id'][:8]}) was interrupted. It is closed; this run starts from the beginning.")
        return body(lock)
    finally:
        lock.release()


def _run(server, H, lock, dataset, code_dir, filter_file, model_dir, settings, confirm, say, cancelled, device, poll, tick, heartbeat, open_site):
    files, skipped = collect(code_dir)
    if not confirm([r for r, _ in files], skipped):
        return None
    with open(dataset, "rb") as f:                                # read ONCE: what is sent is exactly what is trained on
        data_bytes = f.read()
    with open(filter_file, "rb") as f:
        filter_bytes = f.read()
    filter_kind = "menu" if filter_file.lower().endswith(".json") else "code"
    try:
        run = _check(requests.post(f"{server}/runs", headers=H, timeout=30)).json()["run_id"]
    except Exception as e:
        say(why_not(server, e)); return None
    lock.mark(server, run)
    say(f"RUN_ID {run}")
    try:
        _check(requests.post(f"{server}/runs/{run}/inputs", headers=H, timeout=600,
                             files={"dataset": ("dataset.jsonl", data_bytes), "codebase": ("codebase.zip", make_zip(files)), "filter": ("filter", filter_bytes)},
                             data={"settings": json.dumps(settings), "filter_kind": filter_kind, "env": json.dumps(collect_env())}))
    except Exception as e:
        _cancel(server, H, run, f"inputs were not accepted: {str(e)[:150]}"); lock.clear(); say(f"Run closed: {e}"); return run
    say("Inputs are locked on the server. Waiting for the random number.")

    def cancel(why):
        _cancel(server, H, run, why); lock.clear()
        say(f"Run closed: {why}. Start again from the beginning.")

    while True:                                               # 202 = not ready yet, 200 = go
        if cancelled():
            cancel("cancelled by the user"); return run
        r = requests.get(f"{server}/runs/{run}/plan", headers=H, timeout=30)
        if r.status_code == 200:
            plan = r.json(); break
        if r.status_code != 202:
            lock.clear(); say(f"Server stopped the run: {r.text}"); return run
        time.sleep(poll)

    with open(TRAINER, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != plan["trainer_sha256"]:
            cancel("trainer file is not the one the server expects"); return run

    want = plan.get("replay_env")                              # the server replays on this software; a different PC would be wrongly rejected
    if want:
        diff = differences(fingerprint(device), want)
        if diff:
            cancel("this PC's software differs from the server's replay machine, so the replay could not match: "
                   + "; ".join(f"{k}: yours {a}, needed {b}" for k, a, b in diff)); return run

    work = tempfile.mkdtemp(prefix="vft_")
    rows_file, out, data_copy = os.path.join(work, "rows.txt"), os.path.join(work, "run"), os.path.join(work, "dataset.jsonl")
    with open(data_copy, "wb") as f:                              # a private, read-only copy: later edits of the original change nothing
        f.write(data_bytes)
    os.chmod(data_copy, stat.S_IREAD)
    with open(rows_file, "w") as f:
        f.write("\n".join(map(str, plan["rows"])))
    cmd = trainer_cmd(TRAINER, model_dir, data_copy, rows_file, plan["seed"], out, device, plan["settings"])
    say("Training started. It cannot be paused: stopping it closes the run for good.")
    proc = subprocess.Popen(cmd)
    offsets, last_sent = {}, time.time()

    def send_pieces(force=False):
        nonlocal offsets, last_sent
        pieces, offsets = new_pieces(out, offsets)
        if pieces or force or time.time() - last_sent >= heartbeat:     # an empty piece is a heartbeat
            _check(requests.post(f"{server}/runs/{run}/log", headers=H, json={"files": pieces}, timeout=60))
            last_sent = time.time()

    try:
        while proc.poll() is None:
            time.sleep(tick)
            if cancelled():
                proc.kill(); proc.wait(); cancel("cancelled by the user"); return run
            send_pieces()
    except KeyboardInterrupt:                                 # Ctrl-C in the terminal
        proc.kill(); proc.wait(); cancel("cancelled by the user (Ctrl-C)"); return run
    except Exception as e:                                    # the server is unreachable or refused a piece: the run cannot continue cleanly
        proc.kill(); proc.wait(); cancel(f"lost contact with the server: {str(e)[:120]}"); return run
    try:
        send_pieces(force=True)
    except Exception as e:
        cancel(f"lost contact with the server: {str(e)[:120]}"); return run
    if proc.returncode != 0:
        cancel("the trainer stopped with an error"); return run

    upload = []
    for dirpath, _, names in os.walk(out):
        for n in sorted(names):
            if n.endswith(UPLOAD_SUFFIX):
                full = os.path.join(dirpath, n)
                with open(full, "rb") as f:
                    upload.append(("files", (os.path.relpath(full, out).replace(os.sep, "/"), f.read())))
    try:
        _check(requests.post(f"{server}/runs/{run}/finish", headers=H, files=upload, timeout=3600))
    except Exception as e:
        cancel(f"the result could not be uploaded: {str(e)[:120]}"); return run
    lock.clear()
    say("Training finished and uploaded. Open the website to Submit or Delete.")
    if open_site:
        webbrowser.open(f"{server}/runs/{run}")
    return run


def _cancel(server, H, run, why):
    try:
        requests.post(f"{server}/runs/{run}/cancel", headers=H, json={"reason": why}, timeout=30)
    except Exception:
        pass                                                   # the server's 120 s timer closes it


if __name__ == "__main__":
    import argparse
    a = argparse.ArgumentParser(description=__doc__)
    for k in ("server", "token", "dataset", "code-dir", "filter-file", "model-dir"):
        a.add_argument(f"--{k}")
    a.add_argument("--project", help="a folder with vft.json: check it, lock it, run prep and train (no --dataset needed)")
    a.add_argument("--models", help="folder for downloaded base models (default ~/.vft/models)")
    a.add_argument("--cert", help="the certificate file of a shared server (or the VFT_SERVER_CERT variable)")
    a.add_argument("--device", default=None, help="cuda or cpu (default: cuda if available)")
    a.add_argument("--settings", default="{}", help="JSON, for example '{\"ckpt_every\": 50}'")
    a.add_argument("--yes", action="store_true", help="do not ask for confirmation of the file list (the VS Code extension asks itself)")
    a.add_argument("--list-only", action="store_true", help="print the files that would be sent, as JSON, and stop")
    a = a.parse_args()
    a.token = a.token or os.environ.get("VFT_TOKEN")          # the extension passes it this way, not on the command line
    cert = a.cert or os.environ.get("VFT_SERVER_CERT")
    if cert and not a.list_only:
        connection.trust(cert)
    if a.project:
        from client.project_run import read_project, start_project
        if a.list_only:
            report = read_project(a.project)[0]
            print(json.dumps(report))
            sys.exit(0)
        if not (a.server and a.token):
            parser_error = "missing: --server and --token (or the VFT_TOKEN variable)"
            sys.exit(parser_error)

        def agree(files, skipped):
            if a.yes:
                return True
            print("Will send:", *files, sep="\n  ")
            print("Skipped:", *[f"{p} ({why})" for p, why in skipped], sep="\n  ")
            return input("Send these files? Type yes: ") == "yes"
        sys.stdout.reconfigure(line_buffering=True)
        run = start_project(a.server, a.token, a.project, a.models, confirm=agree, device=a.device)
        sys.exit(0 if run else 1)
    if a.list_only:
        files, skipped = collect(a.code_dir)
        print(json.dumps({"files": [r for r, _ in files], "skipped": [[p, why] for p, why in skipped]}))
        sys.exit(0)
    missing = [k for k in ("server", "token", "dataset", "code_dir", "filter_file", "model_dir") if not getattr(a, k)]
    if missing:
        a.error("missing: " + ", ".join("--" + m.replace("_", "-") for m in missing))

    def ask(files, skipped):
        if a.yes:
            return True
        print("Will send:", *files, sep="\n  ")
        print("Skipped:", *[f"{p} ({why})" for p, why in skipped], sep="\n  ")
        return input("Send these files? Type yes: ") == "yes"
    run = start(a.server, a.token, a.dataset, a.code_dir, a.filter_file, a.model_dir, json.loads(a.settings), confirm=ask, device=a.device)
    sys.exit(0 if run else 1)
