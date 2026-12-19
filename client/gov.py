"""A team's tool for the rules (the constitution). It signs on this computer; the server only forwards.
  python -m client.gov keygen                 make a team key file (only you can read it); prints only the address
  python -m client.gov show                   the active version, its rules and the open proposal
  python -m client.gov diff NEWFILE           what NEWFILE changes against the active version (nothing is sent)
  python -m client.gov propose NEWFILE        upload NEWFILE, sign a proposal and send it
  python -m client.gov vote ID yes|no         sign a vote on proposal ID and send it
  python -m client.gov withdraw ID            sign a withdrawal of your own proposal (before voting starts)
Settings: VFT_SERVER (default http://127.0.0.1:8000), VFT_TEAM_KEY (default ~/.vft/team.key).
The private key is never printed and never sent."""
import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import requests
from eth_account import Account

from common import constitution as con
from common import govrecord as gr
from common.chainrecord import canonical


def key_path():
    return Path(os.environ.get("VFT_TEAM_KEY") or Path.home() / ".vft" / "team.key")


def server():
    return os.environ.get("VFT_SERVER", "http://127.0.0.1:8000").rstrip("/")


def keygen(path=None):
    path = Path(path or key_path())
    if path.exists():
        raise SystemExit(f"{path} already exists: it was not changed")
    path.parent.mkdir(parents=True, exist_ok=True)
    acct = Account.create()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(acct.key.hex())
    if os.name == "nt":                         # Windows: remove inherited access, keep only this user
        import subprocess
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{os.environ.get('USERNAME', '')}:F"],
                       capture_output=True)
    else:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    return acct.address


def load_key(path=None):
    with open(path or key_path()) as f:
        return Account.from_key(f.read().strip())


def _get(url):
    r = requests.get(server() + url, headers={"accept": "application/json"}, timeout=30)
    _ok(r)
    return r.json()


def _post(url, **kw):
    r = requests.post(server() + url, timeout=60, **kw)
    _ok(r)
    return r.json()


def _ok(r):
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:200]
        raise SystemExit(f"refused ({r.status_code}): {detail}")


def show():
    g = _get("/governance")
    v = _get(f"/governance/versions/{g['active_version']}")
    print(f"contract {g['contract']}  chain {g['chain_id']}  active version {g['active_version']}")
    print(f"file hash {v['file_hash']}  policy hash {v['policy_hash']}")
    for cl in v["file"]["clauses"]:
        print(f"  {cl['clause_id']} v{cl['version']}  {cl['title']}: {cl['normative_rule']}")
    p = g.get("open_proposal")
    print(f"open proposal #{p['id']}: {p['stage']}, {p['yes']} yes, {p['no']} no" if p else "no proposal is open")
    print(f"certificate: {g['certificate']['status']}")


def diff(newfile):
    g = _get("/governance")
    base = _get(f"/governance/versions/{g['active_version']}")["file"]
    with open(newfile, "rb") as f:
        new = con.load_bytes(f.read())
    change = con.diff(base, new)
    print(f"{change['kind']} {change['clause_id']} (version {base['constitution_version']} -> {new['constitution_version']})")
    return change


def propose(newfile, acct=None):
    acct = acct or load_key()
    with open(newfile, "rb") as f:
        data = canonical(con.load_bytes(f.read()))
    stored = _post("/governance/files", data=data)
    g = _get("/governance")
    nonce = _get_nonce(g, acct.address)
    sig = gr.sign_propose(acct.key, g["contract"], g["chain_id"], nonce, stored["base_version"],
                          bytes.fromhex(stored["file_hash"]), stored["cid"])
    out = _post("/governance/propose", json={"base_version": stored["base_version"], "file_hash": stored["file_hash"],
                                              "cid": stored["cid"], "team": acct.address, "signature": sig.hex()})
    print(f"proposal #{out['proposal_id']} sent in {out['tx']}")
    return out


def _get_nonce(g, address):
    """Each propose or withdraw uses the team's next nonce, as the contract holds it."""
    for team, n in g["nonces"].items():
        if team.lower() == address.lower():
            return n
    raise SystemExit("this key is not one of the teams")


def vote(pid, choice, acct=None):
    acct = acct or load_key()
    if choice not in ("yes", "no"):
        raise SystemExit("say yes or no")
    g, p = _get("/governance"), _get(f"/governance/proposals/{int(pid)}")
    sig = gr.sign_vote(acct.key, g["contract"], g["chain_id"], int(pid), choice == "yes", bytes.fromhex(p["file_hash"]))
    out = _post(f"/governance/proposals/{int(pid)}/vote",
                json={"yes": choice == "yes", "team": acct.address, "signature": sig.hex()})
    print(f"vote sent in {out['tx']}")
    return out


def withdraw(pid, acct=None):
    acct = acct or load_key()
    g = _get("/governance")
    sig = gr.sign_withdraw(acct.key, g["contract"], g["chain_id"], _get_nonce(g, acct.address), int(pid))
    out = _post(f"/governance/proposals/{int(pid)}/withdraw", json={"team": acct.address, "signature": sig.hex()})
    print(f"withdrawal sent in {out['tx']}")
    return out


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "keygen" and not args:
            print(keygen())
        elif cmd == "show" and not args:
            show()
        elif cmd == "diff" and len(args) == 1:
            diff(args[0])
        elif cmd == "propose" and len(args) == 1:
            propose(args[0])
        elif cmd == "vote" and len(args) == 2:
            vote(args[0], args[1])
        elif cmd == "withdraw" and len(args) == 1:
            withdraw(args[0])
        else:
            raise SystemExit(__doc__)
    except con.ConstitutionError as e:
        raise SystemExit(f"the file is not accepted: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
