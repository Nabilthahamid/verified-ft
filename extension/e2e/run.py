"""Test the extension inside a real VS Code window. Starts a server (in-memory chain and storage) with the current code,
makes a fresh project from the template, opens it in a separate VS Code profile and runs e2e/index.js in it.

  .venv-server\\Scripts\\python.exe extension\\e2e\\run.py --code "C:\\...\\Code.exe" [--python .venv\\Scripts\\python.exe]"""
import argparse, json, os, shutil, socket, subprocess, sys, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import uvicorn
from web3 import Web3, EthereumTesterProvider
from common import model_store
from common.chainrecord import ChainRecord, owner_id
from common.crypt import new_key
from server.app import create_app
from server.ipfs import MemoryIpfs
from server.service import Service

a = argparse.ArgumentParser()
a.add_argument("--code", required=True, help="Code.exe")
a.add_argument("--python", default=os.path.join(ROOT, ".venv", "Scripts", "python.exe"), help="the user's Python")
a.add_argument("--model", default=os.path.join(ROOT, "models", "signs-tiny"))
a = a.parse_args()

work = tempfile.mkdtemp(prefix="vft_vscode_")
store, project, profile = (os.path.join(work, n) for n in ("models", "project", "profile"))
model_store.add("local/signs-tiny", "0" * 39 + "1", a.model, store)
shutil.copytree(os.path.join(ROOT, "templates", "vft-project-template"), project)
os.makedirs(os.path.join(profile, "User"))
with open(os.path.join(profile, "User", "settings.json"), "w") as f:
    json.dump({"verifiedFt.clientPath": ROOT, "verifiedFt.pythonPath": os.path.abspath(a.python), "verifiedFt.modelStore": store,
               "telemetry.telemetryLevel": "off", "update.mode": "none", "extensions.autoUpdate": False,
               "terminal.integrated.defaultProfile.windows": "PowerShell"}, f)

w3 = Web3(EthereumTesterProvider())
rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
token = os.urandom(16).hex()
rec.add_user(owner_id(token))
svc = Service(rec, MemoryIpfs(), new_key(), a.model, os.path.join(work, "server"), device="cuda", models=store)
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
server = uvicorn.Server(uvicorn.Config(create_app(svc), host="127.0.0.1", port=port, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
time.sleep(2)

report = os.path.join(work, "report.json")
token_file = os.path.join(work, "token.txt")
with open(token_file, "w") as f:
    f.write(token)
env = dict(os.environ, VFT_E2E_SERVER=f"http://127.0.0.1:{port}", VFT_E2E_TOKEN_FILE=token_file, VFT_E2E_REPORT=report)
env.pop("ELECTRON_RUN_AS_NODE", None)
env = {k: v for k, v in env.items() if not k.startswith("VSCODE_")}     # when started from inside VS Code
ext = os.path.join(ROOT, "extension")
try:
    p = subprocess.run([a.code, project, f"--extensionDevelopmentPath={ext}", f"--extensionTestsPath={os.path.join(ext, 'e2e', 'index.js')}",
                        f"--user-data-dir={profile}", f"--extensions-dir={os.path.join(work, 'extensions')}",
                        "--disable-workspace-trust", "--skip-welcome", "--skip-release-notes", "--no-sandbox"],
                       env=env, capture_output=True, timeout=900)
    if os.path.exists(report):
        with open(report) as f:
            data = json.load(f)
        for r in data["results"]:
            print("PASS" if r["ok"] else "FAIL", r["name"], f"({r.get('seconds', 0)} s)" if r["ok"] else f"-> {r['error']}")
            if not r["ok"]:
                for m in r["messages"]:
                    print("      ", m[:300])
        failed = sum(not r["ok"] for r in data["results"])
        print(f"{len(data['results']) - failed}/{len(data['results'])} steps passed")
    else:
        failed = 1
        print("VS Code wrote no report. exit", p.returncode, p.stderr.decode(errors="replace")[-1500:], p.stdout.decode(errors="replace")[-1500:])
finally:
    os.remove(token_file)
    server.should_exit = True
    svc.stop()
    shutil.rmtree(work, ignore_errors=True)
sys.exit(1 if failed else 0)
