"""The shared model: download it, train on it, and vote on its next version. Signing happens on this computer.
  python -m client.model show                 the versions, the active one, the open proposal
  python -m client.model pull [N]             download version N (default: the active one) into your model store
  python -m client.model use PROJECT          set PROJECT/vft.json to the active version and download it
  python -m client.model rebuild N            rebuild version N yourself from version N-1 and its adapter, and compare
  python -m client.model propose RUN_ID       make your accepted run the next version (merge on the server), then
                                              sign the proposal with your team key; the teams vote on it
  python -m client.model vote ID yes|no       sign a vote on proposal ID
  python -m client.model withdraw ID          withdraw your own proposal (before voting starts)
Settings: VFT_SERVER (default http://127.0.0.1:8000), VFT_TOKEN (your member token: pull, use, rebuild, propose),
VFT_TEAM_KEY (default ~/.vft/team.key: propose, vote, withdraw), VFT_MODEL_STORE (default ~/.vft/models),
VFT_SERVER_CERT (a shared server's certificate). The token and the key are never printed."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import requests

from common import govrecord as gr
from common import model_store
from common import model_version as mv
from common.chainrecord import canonical
from common.connection import check_address


class ModelClientError(Exception):
    pass


class Server:
    def __init__(self, url=None, token=None, cert=None):
        self.url = (url or os.environ.get("VFT_SERVER", "http://127.0.0.1:8000")).rstrip("/")
        self.token = token if token is not None else os.environ.get("VFT_TOKEN")
        self.verify = cert or os.environ.get("VFT_SERVER_CERT") or True

    def _headers(self, auth):
        h = {"accept": "application/json"}
        if auth:
            if not self.token:
                raise ModelClientError("set your member token in VFT_TOKEN")
            check_address(self.url)                           # the token never travels unencrypted to another PC
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def get(self, path, auth=False, stream=False, timeout=60):
        r = requests.get(self.url + path, headers=self._headers(auth), timeout=timeout, stream=stream, verify=self.verify)
        _ok(r)
        return r if stream else r.json()

    def post(self, path, auth=False, timeout=60, **kw):
        r = requests.post(self.url + path, headers=self._headers(auth), timeout=timeout, verify=self.verify, **kw)
        _ok(r)
        return r.json()


def _ok(r):
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:200]
        raise ModelClientError(f"refused ({r.status_code}): {detail}")


def manifest(srv, n):
    """Version n's manifest, checked against the hash the server reports from the chain."""
    v = srv.get(f"/models/versions/{int(n)}")
    m = v["manifest"]
    mv.check(m)
    if hashlib.sha256(canonical(m)).hexdigest() != v["file_hash"]:
        raise ModelClientError(f"the manifest of version {n} does not match its hash on the chain")
    return m


def _download(srv, url, dest, meta):
    h, size = hashlib.sha256(), 0
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with srv.get(url, auth=True, stream=True, timeout=600) as r, open(dest, "wb") as f:
        for chunk in r.iter_content(1 << 20):
            h.update(chunk)
            size += len(chunk)
            f.write(chunk)
    if h.hexdigest() != meta["sha256"] or size != meta["size"]:
        raise ModelClientError(f"{os.path.basename(dest)} does not match the manifest")


def pull(srv, n=None, store=None, say=print):
    """Download version n (default: the active one) into the model store. Returns its folder."""
    n = n or srv.get("/models")["active_version"]
    m = manifest(srv, n)
    want = m["model"]
    path = os.path.abspath(model_store.path_of(want["hf_repo"], want["commit"], store))      # training runs in another folder
    if os.path.isdir(path):
        if model_store.dir_hash(path) == want["sha256"]:
            say(f"version {n} is already in your model store: {path}")
            return path
        raise ModelClientError(f"{path} exists but does not match version {n}: move it away and pull again")
    tmp = path + ".part"
    shutil.rmtree(tmp, ignore_errors=True)
    total = sum(f["size"] for f in want["files"].values())
    say(f"downloading version {n} ({want['hf_repo']}@{want['commit'][:8]}, {total / 1e6:.0f} MB) ...")
    try:
        for name, meta in sorted(want["files"].items()):
            _download(srv, f"/models/versions/{int(n)}/files/{name}", os.path.join(tmp, *name.split("/")), meta)
        if model_store.dir_hash(tmp) != want["sha256"]:
            raise ModelClientError("the downloaded folder does not match the manifest")
        os.replace(tmp, path)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    say(f"version {n} saved and checked: {path}")
    return path


def pull_for_base(srv, base, store=None, say=print):
    """Download the shared-model version whose model is this base model. Used by Train when the model is missing."""
    for v in srv.get("/models/versions")["versions"]:
        if v["model"]["hf_repo"] == base["hf_repo"] and v["model"]["commit"] == base["commit"]:
            return pull(srv, v["version"], store, say)
    raise ModelClientError(f"the server has no shared-model version {base['hf_repo']}@{base['commit'][:8]}")


def use(srv, project, store=None, say=print):
    """Point the project's vft.json at the active version and download it."""
    path = os.path.join(project, "vft.json")
    with open(path, encoding="utf-8") as f:
        vft = json.load(f)
    g = srv.get("/models")
    m = manifest(srv, g["active_version"])
    vft["base_model"] = {"hf_repo": m["model"]["hf_repo"], "commit": m["model"]["commit"]}
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(vft, f, indent=2)
        f.write("\n")
    say(f"{path} now uses version {g['active_version']}: {m['model']['hf_repo']}@{m['model']['commit'][:8]}")
    return pull(srv, g["active_version"], store, say)


def rebuild(srv, n, store=None, say=print):
    """Rebuild version n from version n-1 and the voted adapter on this PC. True when every file matches."""
    m = manifest(srv, n)
    if n < 2:
        raise ModelClientError("version 1 is the original model: there is nothing to rebuild")
    parent = manifest(srv, n - 1)
    if mv.manifest_hash(parent) != m["parent"]["manifest_hash"]:
        raise ModelClientError("version n-1 is not the parent named in version n")
    parent_dir = pull(srv, n - 1, store, say)
    work = tempfile.mkdtemp(prefix="vft-rebuild-")
    try:
        ad = os.path.join(work, "adapter")
        os.makedirs(ad)
        for name, meta in m["update"]["adapter_files"].items():
            _download(srv, f"/models/versions/{int(n)}/adapter/{name}", os.path.join(ad, name), meta)
        lic = None
        if "LICENSE.txt" in m["model"]["files"] and not os.path.exists(os.path.join(parent_dir, "LICENSE.txt")):
            _download(srv, f"/models/versions/{int(n)}/files/LICENSE.txt", os.path.join(work, "LICENSE.txt"),
                      m["model"]["files"]["LICENSE.txt"])
            with open(os.path.join(work, "LICENSE.txt"), encoding="utf-8", newline="") as f:
                lic = f.read()
        out = mv.merge(parent_dir, ad, os.path.join(work, "out"), notice=mv.notice_for(parent, m["parent"]["manifest_hash"]),
                       license_text=lic)
        mine = mv.file_table(out)
        differ = sorted(k for k in set(mine) | set(m["model"]["files"])
                        if mine.get(k, {}).get("sha256") != m["model"]["files"].get(k, {}).get("sha256"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if differ:
        say(f"version {n} does NOT match the rebuild on this PC: {', '.join(differ)}")
        return False
    say(f"version {n} matches: rebuilt here from version {n - 1} and its adapter, every file has the same hash")
    return True


# ---------- the vote (the same contract code as the constitution, on its own contract) ----------
def load_key(path=None):
    from client.gov import load_key as lk
    return lk(path)


def _nonce(g, address):
    for team, n in g["nonces"].items():
        if team.lower() == address.lower():
            return n
    raise ModelClientError("this key is not one of the teams")


def propose(srv, run_id, acct=None, say=print):
    acct = acct or load_key()
    say("asking the server to merge the run into the next version (this can take a minute) ...")
    stored = srv.post("/models/files", auth=True, json={"run_id": run_id}, timeout=1800)
    g = srv.get("/models")
    sig = gr.sign_propose(acct.key, g["contract"], g["chain_id"], _nonce(g, acct.address), stored["base_version"],
                          bytes.fromhex(stored["file_hash"]), stored["cid"])
    out = srv.post("/models/propose", json={"base_version": stored["base_version"], "file_hash": stored["file_hash"],
                                             "cid": stored["cid"], "team": acct.address, "signature": sig.hex()})
    say(f"proposal #{out['proposal_id']}: version {stored['change']['version']} from run {run_id}, sent in {out['tx']}")
    return out


def vote(srv, pid, choice, acct=None, say=print):
    acct = acct or load_key()
    if choice not in ("yes", "no"):
        raise ModelClientError("say yes or no")
    g, p = srv.get("/models"), srv.get(f"/models/proposals/{int(pid)}")
    sig = gr.sign_vote(acct.key, g["contract"], g["chain_id"], int(pid), choice == "yes", bytes.fromhex(p["file_hash"]))
    out = srv.post(f"/models/proposals/{int(pid)}/vote", json={"yes": choice == "yes", "team": acct.address, "signature": sig.hex()})
    say(f"vote sent in {out['tx']}")
    return out


def withdraw(srv, pid, acct=None, say=print):
    acct = acct or load_key()
    g = srv.get("/models")
    sig = gr.sign_withdraw(acct.key, g["contract"], g["chain_id"], _nonce(g, acct.address), int(pid))
    out = srv.post(f"/models/proposals/{int(pid)}/withdraw", json={"team": acct.address, "signature": sig.hex()})
    say(f"withdrawal sent in {out['tx']}")
    return out


def show(srv, say=print):
    g = srv.get("/models")
    say(f"shared model '{g['name']}'  contract {g['contract']}  active version {g['active_version']}")
    for v in g["versions"]:
        mark = "*" if v["version"] == g["active_version"] else " "
        src = f"from run {v['run_id']}" if v["run_id"] else "original"
        say(f" {mark} v{v['version']}  {v['model']['hf_repo']}@{v['model']['commit'][:8]}  {src}")
    p = g.get("open_proposal")
    say(f"open proposal #{p['id']}: {p['stage']}, {p['yes']} yes, {p['no']} no" if p else "no proposal is open")
    return g


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    cmd, args, srv = argv[0], argv[1:], Server()
    store = os.environ.get("VFT_MODEL_STORE")
    try:
        if cmd == "show" and not args:
            show(srv)
        elif cmd == "pull" and len(args) <= 1:
            pull(srv, int(args[0]) if args else None, store)
        elif cmd == "use" and len(args) == 1:
            use(srv, args[0], store)
        elif cmd == "rebuild" and len(args) == 1:
            sys.exit(0 if rebuild(srv, int(args[0]), store) else 1)
        elif cmd == "propose" and len(args) == 1:
            propose(srv, args[0])
        elif cmd == "vote" and len(args) == 2:
            vote(srv, args[0], args[1])
        elif cmd == "withdraw" and len(args) == 1:
            withdraw(srv, args[0])
        else:
            raise SystemExit(__doc__)
    except (ModelClientError, mv.VersionError, ValueError) as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
