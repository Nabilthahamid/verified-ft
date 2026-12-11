"""A demo server you can open in a browser: in-memory chain and IPFS (nothing is kept after you stop it), the real sandbox
(Linux), real drand, the sign model. Prints a user token.   python scripts/demo_server.py [--device cpu|cuda] [--port 8000]
Then open http://localhost:8000/runs#token=TOKEN and use the Start program with --server http://localhost:8000 --token TOKEN."""
import argparse, os, sys, secrets
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import uvicorn
from web3 import Web3, EthereumTesterProvider
from common.chainrecord import ChainRecord
from common.crypt import new_key
from server.app import create_app
from common.connection import is_local
from server.ipfs import MemoryIpfs
from server.service import Service, run_sandbox

a = argparse.ArgumentParser()
a.add_argument("--model-dir", default=os.path.join(ROOT, "models", "signs-tiny")); a.add_argument("--device", default="cpu")
a.add_argument("--port", type=int, default=8000); a.add_argument("--host", default="127.0.0.1")
a = a.parse_args()
if not is_local(a.host):
    sys.exit("The demo server has no encryption, so it only runs on this PC. To share, use: scripts/run_server.py --share")
w3 = Web3(EthereumTesterProvider())
rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
token = secrets.token_urlsafe(16)
svc = Service(rec, MemoryIpfs(), new_key(), a.model_dir, os.path.join("/tmp" if os.name != "nt" else ".", "demo_work"), device=a.device,
              sandbox=run_sandbox)
svc.add_user(token)
print(f"\nTOKEN: {token}\nWebsite: http://localhost:{a.port}/runs#token={token}\n", flush=True)
uvicorn.run(create_app(svc), host=a.host, port=a.port, log_level="warning")
