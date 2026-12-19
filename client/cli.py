"""The Train program on the user's PC (Windows or Linux), started by the VS Code extension. No pause, no resume, no edit:
it runs once, or it is cancelled and the run is closed for good. If this program is killed or the PC loses power, the server
closes the run after 120 s of silence, and the next Train on this PC also closes it. Either way the user starts again.
  python -m client.cli --project FOLDER --server URL [--token T | VFT_TOKEN] [--models DIR] [--device cuda|cpu]"""
import json, os, platform, subprocess, sys
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from client.runlock import RunLock
from common import connection


def default_device():
    """cuda when PyTorch can use the GPU, otherwise cpu (the trainer would crash on a missing GPU)."""
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def collect_env():
    """What this PC trains on: stored (encrypted) and hashed in the record, so a later replay on other software is explainable."""
    env = {"python": platform.python_version(), "platform": platform.platform(), "machine": platform.machine()}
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


def _cancel(server, H, run, why):
    try:
        requests.post(f"{server}/runs/{run}/cancel", headers=H, json={"reason": why}, timeout=30)
    except Exception:
        pass                                                   # the server's 120 s timer closes it


if __name__ == "__main__":
    import argparse
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--project", required=True, help="a folder with vft.json: check it, lock it, run prep and train")
    a.add_argument("--server")
    a.add_argument("--token")
    a.add_argument("--models", help="folder for base models (default ~/.vft/models)")
    a.add_argument("--cert", help="the certificate file of a shared server (or the VFT_SERVER_CERT variable)")
    a.add_argument("--device", default=None, help="cuda or cpu (default: cuda if available)")
    a.add_argument("--yes", action="store_true", help="do not ask for confirmation of the file list (the VS Code extension asks itself)")
    a.add_argument("--list-only", action="store_true", help="print the files that would be sent, as JSON, and stop")
    a = a.parse_args()
    a.token = a.token or os.environ.get("VFT_TOKEN")          # the extension passes it this way, not on the command line
    cert = a.cert or os.environ.get("VFT_SERVER_CERT")
    if cert and not a.list_only:
        connection.trust(cert)
    from client.project_run import read_project, start_project
    if a.list_only:
        print(json.dumps(read_project(a.project)[0]))
        sys.exit(0)
    if not (a.server and a.token):
        sys.exit("missing: --server and --token (or the VFT_TOKEN variable)")

    def agree(files, skipped):
        if a.yes:
            return True
        print("Will send:", *files, sep="\n  ")
        print("Skipped:", *[f"{p} ({why})" for p, why in skipped], sep="\n  ")
        return input("Send these files? Type yes: ") == "yes"
    sys.stdout.reconfigure(line_buffering=True)
    run = start_project(a.server, a.token, a.project, a.models, confirm=agree, device=a.device)
    sys.exit(0 if run else 1)
