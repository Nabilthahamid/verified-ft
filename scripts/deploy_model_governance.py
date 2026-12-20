"""Deploy the shared-model contract once (a second copy of chain/Governance.sol). This is the centralised start: the
operator chooses version 1 (the public model) here. The only member is the selection key, derived from VFT_MASTER_KEY
with a fixed label (server/selection.py), and the contract needs every member's yes (unanimous). After that, new
versions come only from selection rounds: a model must be ELIGIBLE under the constitution in force, then the published
capability rule picks the winner. Teams do not vote on models.

  python scripts/deploy_model_governance.py
        [--name vais-qwen] [--repo Qwen/Qwen2.5-0.5B-Instruct] [--commit 7ae5576...]
        [--discussion 172800] [--voting 259200] [--delay 86400] [--rpc URL] [--ipfs URL] [--store DIR]
The model is downloaded at exactly that commit into the server's model store (VFT_MODEL_STORE) if it is not there.
Prints the contract address: set it as VFT_MODEL_CONTRACT for the server. From then on every new run must train
the active version, and members can download every version from the server."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="vais-qwen")
    ap.add_argument("--repo", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--commit", default="7ae557604adf67be50417f59c2c2f167def9a775")
    ap.add_argument("--discussion", type=int, default=2 * 86400)
    ap.add_argument("--voting", type=int, default=3 * 86400)
    ap.add_argument("--delay", type=int, default=86400)
    ap.add_argument("--rpc", default="http://127.0.0.1:8545")
    ap.add_argument("--ipfs", default="http://127.0.0.1:5001/api/v0")
    ap.add_argument("--store")
    a = ap.parse_args(argv)
    from web3 import Web3
    from common import model_store
    from common import model_version as mv
    from common.chainrecord import canonical
    from common.govrecord import GovRecord
    from server.ipfs import Ipfs
    from eth_account import Account
    from common.crypt import master_key_from_env
    from server.selection import selector_key
    teams = [Account.from_key(selector_key(master_key_from_env())).address]
    folder = model_store.resolve(a.repo, a.commit, a.store)
    v1 = mv.first(a.name, a.repo, a.commit, folder)
    body = canonical(v1)
    cid = Ipfs(a.ipfs).add(body)
    w3 = Web3(Web3.HTTPProvider(a.rpc))
    g = GovRecord.deploy(w3, w3.eth.accounts[0], teams, bytes.fromhex(mv.manifest_hash(v1)), cid, a.discussion, a.voting, a.delay,
                         unanimous=True)
    print(f"shared-model contract deployed at {g.address}; member: the selection key {teams[0]}; version 1 = {a.repo}@{a.commit[:8]} "
          f"(manifest {mv.manifest_hash(v1)[:16]}..., cid {cid})")
    print(f"set VFT_MODEL_CONTRACT={g.address} for the server")
    return 0


if __name__ == "__main__":
    sys.exit(main())
