"""The shared model: download it, train on it, and rebuild any version yourself. New versions are not voted on by
teams: the server's selection step chooses the eligible model with the best capability score (server/selection.py).
  python -m client.model show                 the versions, the active one, the open proposal
  python -m client.model pull [N]             download version N (default: the active one) into your model store
  python -m client.model use PROJECT          set PROJECT/vft.json to the active version and download it
  python -m client.model rebuild N            rebuild version N yourself from version N-1 and its adapter, and compare
Settings: VFT_SERVER (default http://127.0.0.1:8000), VFT_TOKEN (your member token: pull, use, rebuild),
VFT_MODEL_STORE (default ~/.vft/models), VFT_SERVER_CERT (a shared server's certificate). The token is never printed."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import requests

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


def show(srv, say=print):
    g = srv.get("/models")
    say(f"shared model '{g['name']}'  contract {g['contract']}  active version {g['active_version']}")
    for v in g["versions"]:
        mark = "*" if v["version"] == g["active_version"] else " "
        src = f"from run {v['run_id']}" if v["run_id"] else "original"
        say(f" {mark} v{v['version']}  {v['model']['hf_repo']}@{v['model']['commit'][:8]}  {src}")
    p = g.get("open_proposal")
    say(f"selected run {p.get('run_id')} is on its way to the next version ({p['stage']})" if p else "no selection is pending")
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
        else:
            raise SystemExit(__doc__)
    except (ModelClientError, mv.VersionError, ValueError) as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
