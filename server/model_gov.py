"""The shared model on the server: the selection step (server/selection.py) chooses new versions by published rules,
everyone trains on the active one and can download it.

It is the governance relay (server/governance.py) on a second copy of the Governance contract, deployed with one
member (the selection key) and the unanimous rule. Only the file check differs: instead of "exactly one clause
changed" a proposal must be the next version of the shared model, built here from the active version and the adapter
of one accepted, submitted, ELIGIBLE run (common/model_version.py).

  prepare(run_id)         the selection step asks for the winner: the server merges the adapter into the active
                          version and returns the manifest's hash and CID, which the selection key signs.
  check_base(base)        used when a run is locked: only the active version may be trained.

No database: the versions are on the chain, the manifests and adapters on IPFS, the model files in the model store
(named by their commit, never changed)."""
import hashlib
import json
import os
import shutil
import tempfile
import threading

from common import model_store
from common import model_version as mv
from common.chainrecord import canonical
from common.crypt import decrypt
from common.hashing import sha
from server.errors import HttpError
from server.governance import Governance

KEEP = ("adapter_config.json",) + mv.ADAPTER_FILES          # the only result files a version update takes


def accepted_run(service, run_id, token=None):
    """{"base": locked base model, "files": {name: bytes}} of the adapter of an accepted, submitted project run (with a
    token: only the token's own run). The files are read back exactly as the replay reads them: decrypted with the run's key and checked
    against the sha256 on the chain."""
    if token is not None:
        service._mine(run_id, token)                                   # someone else's run looks like a missing run
    ents = service._entries(run_id)
    kinds = [e["kind"] for e in ents]
    if "submitted" not in kinds or kinds[-1] != "verdict":
        raise HttpError(409, "only a submitted run with a verdict can become a version")
    if service._payload(run_id, "verdict", ents).get("result") != "accept":
        raise HttpError(409, "only an accepted run can become a version")
    locked, fin = service._payload(run_id, "locked", ents), service._payload(run_id, "finished", ents)
    if locked.get("mode") != "project":
        raise HttpError(409, "only a project run (base model plus adapter) can become a version")
    key = service._run_key(run_id, locked)
    files = {}
    for name, meta in fin["files"].items():
        short = name[len("final/"):] if name.startswith("final/") else None
        if short not in KEEP:
            continue
        data = decrypt(key, service.ipfs.get(meta["cid"]), run_id, f"file/{name}")
        if sha(data) != meta["sha256"]:
            raise HttpError(502, f"{name} does not match its recorded hash")
        files[short] = data
    return {"base": locked["base_model"], "files": files}


class ModelGovernance(Governance):
    def __init__(self, gov, ipfs, store, run_source, lock=None, license_text=None):
        super().__init__(gov, ipfs, lock)
        self.store, self.run_source, self.license_text = store, run_source, license_text
        self._merge_lock = threading.Lock()
        self._hashes = {}

    # ---------- versions ----------
    def version_file(self, n):
        """(manifest, chain entry) of an existing version, checked against the chain's hash."""
        with self.lock:
            active = self.gov.active_version()
            if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= active:
                raise HttpError(404, "no such version")
            v = self.gov.version(n)
        data = self.ipfs.get(v["cid"])
        if hashlib.sha256(data).digest() != v["file_hash"]:
            raise HttpError(502, f"the manifest of version {n} on IPFS does not match the chain")
        try:
            return mv.load(data), v
        except mv.VersionError as e:
            raise HttpError(502, f"the manifest of version {n} is not valid: {e}")

    def active(self):
        with self.lock:
            n = self.gov.active_version()
        m, v = self.version_file(n)
        return n, m, v["file_hash"].hex()

    def _dir_hash(self, path):
        if path not in self._hashes:                                 # a version folder never changes
            self._hashes[path] = model_store.dir_hash(path)
        return self._hashes[path]

    def model_dir(self, m, fetch=True):
        """The folder of a version's model in the store, checked against the manifest."""
        repo, commit = m["model"]["hf_repo"], m["model"]["commit"]
        try:
            path = model_store.resolve(repo, commit, self.store, download=fetch)
        except Exception as e:
            raise HttpError(503, f"the server does not have the model of version {m['version']}: {str(e)[:150]}")
        if self._dir_hash(path) != m["model"]["sha256"]:
            raise HttpError(502, f"the server's copy of version {m['version']} does not match its manifest")
        return path

    # ---------- making a proposal ----------
    def _check_file(self, data: bytes):
        """A proposed manifest must follow the active version, and its model must be the one built here."""
        if len(data) > 200_000:
            raise HttpError(413, "the manifest is too large")
        try:
            new = mv.load(data)
            n, parent, parent_hash = self.active()
            mv.check_child(parent, parent_hash, new)
        except mv.VersionError as e:
            raise HttpError(422, str(e))
        self.model_dir(new, fetch=False)
        self._require_check(new["update"]["run_id"])                     # also when a team proposes a file it made itself
        return new, n, {"kind": "model_update", "version": new["version"], "run_id": new["update"]["run_id"],
                        "model": {k: new["model"][k] for k in ("hf_repo", "commit", "sha256")}}

    checker = None              # the constitution check (gate/model_check.py); when set, only an ELIGIBLE run can be proposed

    def _require_check(self, run_id):
        if self.checker is not None:
            ok, why = self.checker.eligible(run_id)
            if not ok:
                raise HttpError(409, why)

    def add_file(self, data: bytes):
        raise HttpError(405, "a new version is made from an accepted run: POST /models/files with {run_id}")

    def prepare(self, run_id, token=None):                                    # called by server/selection.py
        src = self.run_source(run_id, token)
        self._require_check(run_id)
        n, parent, parent_hash = self.active()
        want = {k: parent["model"][k] for k in ("hf_repo", "commit", "sha256")}
        if {k: src["base"].get(k) for k in want} != want:
            raise HttpError(409, f"this run was trained on {src['base'].get('hf_repo')}@{str(src['base'].get('commit'))[:8]}, "
                                 f"not on the active version {n} ({want['hf_repo']}@{want['commit'][:8]})")
        files = src["files"]
        if "adapter_config.json" not in files or sum(f in files for f in mv.ADAPTER_FILES) != 1:
            raise HttpError(422, "the run's final/ folder must hold adapter_config.json and one adapter .safetensors")
        adapter = {name: {"sha256": sha(data), "size": len(data), "cid": self.ipfs.add(data)} for name, data in sorted(files.items())}
        commit = mv.child_commit(parent_hash, mv.adapter_hash(adapter))
        out = model_store.path_of(f"local/{parent['name']}", commit, self.store)
        parent_dir = self.model_dir(parent)
        with self._merge_lock:
            if not os.path.isdir(out):
                tmp = tempfile.mkdtemp(prefix="vft-adapter-")
                try:
                    for name, data in files.items():
                        with open(os.path.join(tmp, name), "wb") as f:
                            f.write(data)
                    os.makedirs(os.path.dirname(out), exist_ok=True)
                    mv.merge(parent_dir, tmp, out, notice=mv.notice_for(parent, parent_hash), license_text=self.license_text)
                except mv.VersionError as e:
                    raise HttpError(422, f"the adapter cannot be merged: {e}")
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
        try:
            new = mv.child(parent, parent_hash, run_id, adapter, out)
        except mv.VersionError as e:
            raise HttpError(500, f"the new manifest is not valid: {e}")
        body = canonical(new)
        cid = self.ipfs.add(body)
        return {"file_hash": hashlib.sha256(body).hexdigest(), "cid": cid, "base_version": n,
                "change": {"kind": "model_update", "version": new["version"], "run_id": run_id,
                           "model": {k: new["model"][k] for k in ("hf_repo", "commit", "sha256")}}}

    # ---------- training must use the active version ----------
    def check_base(self, base):
        """None when a project's base model is the active version, else why not (said to the user)."""
        n, m, _ = self.active()
        want = m["model"]
        if base.get("hf_repo") == want["hf_repo"] and base.get("commit") == want["commit"]:
            return None
        return (f"this server trains only the shared model, version {n}: {want['hf_repo']} at commit {want['commit']}. "
                f"Run: python -m client.model use YOUR_PROJECT_FOLDER")

    # ---------- reading ----------
    def file_path(self, n, name):
        m, _ = self.version_file(n)
        if name not in m["model"]["files"]:
            raise HttpError(404, "no such file in this version")
        return os.path.join(self.model_dir(m), *name.split("/")), m["model"]["files"][name]

    def adapter_file(self, n, name):
        m, _ = self.version_file(n)
        meta = (m["update"] or {}).get("adapter_files", {}).get(name)
        if not meta:
            raise HttpError(404, "no such adapter file in this version")
        data = self.ipfs.get(meta["cid"])
        if sha(data) != meta["sha256"]:
            raise HttpError(502, "the adapter file on IPFS does not match the manifest")
        return data

    def versions(self):
        with self.lock:
            n = self.gov.active_version()
            events = {e["args"]["version"]: e["tx"] for e in self.gov.history("VersionActivated")}
            chain = [self.gov.version(i) for i in range(1, n + 1)]
        out = []
        for i, v in enumerate(chain, 1):
            m, _ = self.version_file(i)
            out.append({"version": i, "file_hash": v["file_hash"].hex(), "cid": v["cid"], "proposal_id": v["proposal_id"],
                        "effective_at": v["effective_at"], "tx": events.get(i),
                        "model": {k: m["model"][k] for k in ("hf_repo", "commit", "sha256")},
                        "run_id": (m["update"] or {}).get("run_id")})
        return {"active_version": n, "versions": out}

    def version(self, n):
        m, v = self.version_file(n)
        return {"version": n, "file_hash": v["file_hash"].hex(), "cid": v["cid"], "proposal_id": v["proposal_id"],
                "effective_at": v["effective_at"], "manifest": m}

    def certificate(self, active=None):
        return {"status": "NONE"}                     # certificates belong to the constitution, not to model versions

    def overview(self):                                                         # GET /models
        out = super().overview()
        out.pop("certificate", None)
        out["name"] = self.version_file(out["active_version"])[0]["name"]
        for key in ("open_proposal", "latest_proposal"):              # which run each proposal would add
            p = out.get(key)
            if p:
                try:
                    p["run_id"] = (json.loads(self.ipfs.get(p["cid"])).get("update") or {}).get("run_id")
                except Exception:
                    p["run_id"] = None
        return out
