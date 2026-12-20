"""Deploy the Governance contract once. This is the centralised start: the operator chooses the first teams and
constitution version 1 here. After this transaction nobody has special power; the team list never changes.

  python scripts/deploy_governance.py --teams teams.txt --v1 experiment/constitutions/v1.json
        [--unanimous] [--discussion 172800] [--voting 259200] [--delay 86400] [--rpc URL] [--ipfs URL]
teams.txt: one member address per line (each team made its own with: python -m client.gov keygen).
Decision rule: at least half of the members vote and two thirds of the votes are yes (3 to 50 members), or with
--unanimous every member must vote yes (1 to 50 members; used for the virtual caucuses, see research/ccog_ccai_experiment).
Prints the contract address: set it as VFT_GOV_CONTRACT for the server."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--teams", required=True)
    ap.add_argument("--v1", required=True)
    ap.add_argument("--unanimous", action="store_true")
    ap.add_argument("--discussion", type=int, default=2 * 86400)
    ap.add_argument("--voting", type=int, default=3 * 86400)
    ap.add_argument("--delay", type=int, default=86400)
    ap.add_argument("--rpc", default="http://127.0.0.1:8545")
    ap.add_argument("--ipfs", default="http://127.0.0.1:5001/api/v0")
    a = ap.parse_args(argv)
    from web3 import Web3
    from common import constitution as con
    from common.chainrecord import canonical
    from common.govrecord import GovRecord
    from server.ipfs import Ipfs
    teams = [t.strip() for t in Path(a.teams).read_text().splitlines() if t.strip()]
    v1 = con.load_bytes(Path(a.v1).read_bytes())
    if v1["constitution_version"] != 1:
        sys.exit("the first file must have constitution_version 1")
    cid = Ipfs(a.ipfs).add(canonical(v1))
    w3 = Web3(Web3.HTTPProvider(a.rpc))
    g = GovRecord.deploy(w3, w3.eth.accounts[0], teams, con.file_hash(v1), cid, a.discussion, a.voting, a.delay,
                         unanimous=a.unanimous)
    print(f"Governance deployed at {g.address} with {len(teams)} members ({'unanimous' if a.unanimous else 'two thirds'}); version 1 hash {con.file_hash(v1).hex()} cid {cid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
