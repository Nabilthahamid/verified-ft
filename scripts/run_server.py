"""Run the whole server on this PC with everything kept on disk: the chain, IPFS, and the web server.

  python scripts/run_server.py --model models/signs-tiny
  python scripts/run_server.py --model models/signs-tiny --add-user alice

All server data is in one folder outside the repository (--data, default .vft/server in your home folder):
the master key, the contract address, the node data and the user tokens. BACK IT UP: without master.key no stored
file can be read again. Tokens are written to files and never printed."""
import argparse, os, re, secrets, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from common.chainrecord import ChainRecord, owner_id
from common.crypt import new_key
from server.ipfs import Ipfs
from server.nodes import Nodes
from server.service import Service


def master_key(data):
    """Made once, then read from the same file every time."""
    path = os.path.join(data, "master.key")
    if not os.path.exists(path):
        if os.path.exists(os.path.join(data, "contract.txt")):
            sys.exit(f"{path} is missing but the server has data. Restore the key from your backup.")
        with open(path, "x") as f:
            f.write(new_key().hex())
    with open(path) as f:
        return bytes.fromhex(f.read().strip())


def record(nodes):
    """The contract: deployed the first time, then the same one. Never silently replaced."""
    from web3 import Web3
    w3 = Web3(Web3.HTTPProvider(nodes.rpc))
    path = os.path.join(nodes.data, "contract.txt")
    if os.path.exists(path):
        with open(path) as f:
            address = f.read().strip()
        if not w3.eth.get_code(address):
            sys.exit(f"The chain has no contract at {address}: the chain data is lost or damaged. "
                     f"A copy from before the last start is in {os.path.join(nodes.data, 'chain.json.bak')}.")
        return ChainRecord.attach(w3, address, w3.eth.accounts[0])
    rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
    with open(path, "w") as f:
        f.write(rec.c.address)
    return rec


def add_user(rec, data, name):
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", name):
        sys.exit("A user name may hold letters, digits, - and _ only.")
    folder = os.path.join(data, "tokens")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{name}.txt")
    if os.path.exists(path):
        print(f"{name} already has a token: {path}")
        return
    token = secrets.token_urlsafe(24)
    rec.add_user(owner_id(token))
    with open(path, "x") as f:
        f.write(token)
    print(f"Token for {name} written to {path}")


def build(data, model, device="cuda", rpc_port=8545, ipfs_port=5001, **service_options):
    """(nodes, record, service). The caller stops the nodes."""
    nodes = Nodes(data, rpc_port, ipfs_port).start()
    try:
        key = master_key(nodes.data)
        rec = record(nodes)
        service = Service(rec, Ipfs(nodes.ipfs_api), key, model, os.path.join(nodes.data, "work"), device=device, **service_options)
    except BaseException:
        nodes.stop()
        raise
    return nodes, rec, service


def main():
    import uvicorn
    from server.app import create_app
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--model", required=True, help="base model folder of the built-in trainer")
    a.add_argument("--data", default=os.path.join(os.path.expanduser("~"), ".vft", "server"))
    a.add_argument("--device", default="cuda")
    a.add_argument("--port", type=int, default=8000)
    a.add_argument("--add-user", action="append", default=[], metavar="NAME")
    a = a.parse_args()
    nodes, rec, service = build(a.data, os.path.abspath(a.model), a.device)
    try:
        for name in a.add_user or ([] if os.path.isdir(os.path.join(nodes.data, "tokens")) else ["me"]):
            add_user(rec, nodes.data, name)
        print(f"Server data: {nodes.data}")
        print(f"Website: http://127.0.0.1:{a.port}   (Ctrl+C stops the server; nothing is lost)", flush=True)
        uvicorn.run(create_app(service), host="127.0.0.1", port=a.port, log_level="warning")
    finally:
        nodes.stop()


if __name__ == "__main__":
    main()
