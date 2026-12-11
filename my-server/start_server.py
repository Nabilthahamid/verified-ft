"""My server, run from this folder only. In-memory chain and storage (they are lost when it stops).
The user token is written to the file named by --token-file (keep that file outside the project) and is never printed.
  python start_server.py --token-file %TEMP%\vft_e2e_token.txt --port 8010"""
import argparse, os, secrets, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import uvicorn
from web3 import Web3, EthereumTesterProvider
from common.chainrecord import ChainRecord, owner_id
from common.crypt import new_key
from server.app import create_app
from server.ipfs import MemoryIpfs
from server.service import Service, run_sandbox

a = argparse.ArgumentParser()
a.add_argument("--token-file", required=True)
a.add_argument("--port", type=int, default=8010)
a.add_argument("--device", default="cuda")
a = a.parse_args()
w3 = Web3(EthereumTesterProvider())
rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
token = secrets.token_urlsafe(16)
rec.add_user(owner_id(token))
svc = Service(rec, MemoryIpfs(), new_key(), os.path.join(HERE, "models", "signs-tiny"), os.path.join(HERE, "work"), device=a.device, sandbox=run_sandbox)
with open(a.token_file, "w") as f:
    f.write(token)
print(f"server on http://127.0.0.1:{a.port} (token written to the token file)", flush=True)
uvicorn.run(create_app(svc), host="127.0.0.1", port=a.port, log_level="warning")
