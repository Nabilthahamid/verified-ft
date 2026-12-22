"""Check a certificate from its anchored hash alone: fetch everything from the chain and IPFS, recompute the policy
hashes and every metric from the raw per-pair decisions, check every hash, print PASS or FAIL.

  python scripts/verify_certificate.py --contract 0x... --hash <certificate sha256> [--rpc URL] [--ipfs URL]
  python scripts/verify_certificate.py --nodes-dir experiment/out/<time>/nodes --contract 0x... --hash ...
        (starts Anvil and Kubo on the experiment's saved data first)
  --rerun                 also ask the judge again (VFT_JUDGE_URL, or start the local judge) and compare
  --stub-cid CID          check an unanchored STUB certificate (never counts as a result)"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--contract", required=True)
    ap.add_argument("--hash", required=True)
    ap.add_argument("--rpc", default="http://127.0.0.1:8545")
    ap.add_argument("--ipfs", default="http://127.0.0.1:5001/api/v0")
    ap.add_argument("--nodes-dir")
    ap.add_argument("--rerun", action="store_true")
    ap.add_argument("--stub-cid")
    a = ap.parse_args(argv)
    from web3 import Web3
    from common.govrecord import GovRecord
    from experiment.verify import verify
    from server.ipfs import Ipfs
    nodes = proc = None
    try:
        if a.nodes_dir:
            from server.nodes import Nodes
            nodes = Nodes(a.nodes_dir).start()
            a.rpc, a.ipfs = nodes.rpc, nodes.ipfs_api
        w3 = Web3(Web3.HTTPProvider(a.rpc))
        gov = GovRecord.attach(w3, a.contract, w3.eth.accounts[0] if w3.eth.accounts else None)
        judge = None
        if a.rerun:
            import os
            from gate.judge import HttpJudge
            url = os.environ.get("VFT_JUDGE_URL")
            if not url:
                from experiment.judge_process import JudgeProcess
                proc = JudgeProcess().start()
                url = proc.url
            judge = HttpJudge(url)
        ok, notes = verify(gov, Ipfs(a.ipfs), a.hash, cert_cid=a.stub_cid, allow_stub=bool(a.stub_cid), rerun_judge=judge)
    finally:
        if proc:
            proc.stop()
        if nodes:
            nodes.stop()
    print("\n".join(notes))
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
