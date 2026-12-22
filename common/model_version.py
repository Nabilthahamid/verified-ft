"""The shared model: one line of versions that every team fine-tunes, chosen by team votes.

Version 1 is a public model at a fixed commit (for the demo: Qwen/Qwen2.5-0.5B-Instruct). Version N+1 is version N
with the LoRA adapter of one accepted run merged into its weights. The teams vote on it with a second copy of the
Governance contract (chain/Governance.sol). The chain holds the hash of each version's manifest; the manifest
(on IPFS) holds the hash of every model file, the parent version and the adapter files (on IPFS, readable).

So anyone can rebuild version N+1 from version N and the adapter, and get the same files: merge() works on the
CPU, in float64, with plain torch and safetensors, and writes the result in the parent's number type.
Exact on the stated software; the rebuild check (client/model.py rebuild) says whether it matched."""
import hashlib
import json
import os
import re
import shutil

from common.chainrecord import canonical
from common.project_schema import COMMIT, REPO

KIND = "vais-shared-model"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*(/[A-Za-z0-9][A-Za-z0-9_.\-]*)*$")
ADAPTER_KEY = re.compile(r"^(?:base_model\.model\.)?(?P<mod>[A-Za-z0-9_.]+?)\.lora_(?P<ab>[AB])(?:\.default)?\.weight$")
ADAPTER_FILES = ("adapter.safetensors", "adapter_model.safetensors")
MAX_FILES = 64
NOTICE = ("This model is a modified version of {root} (commit {commit}), licensed under the Apache License 2.0 "
          "(see LICENSE.txt). It was changed by merging LoRA adapters chosen by team votes in V-AIS. "
          "Version {version}; parent manifest {parent}.\n")


class VersionError(ValueError):
    pass


# ---------- hashes ----------
def manifest_hash(m) -> str:
    return hashlib.sha256(canonical(m)).hexdigest()


def file_table(folder):
    """{relative path: {sha256, size}} of every file in the folder."""
    out = {}
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for n in sorted(names):
            full = os.path.join(root, n)
            h = hashlib.sha256()
            with open(full, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            out[os.path.relpath(full, folder).replace(os.sep, "/")] = {"sha256": h.hexdigest(), "size": os.path.getsize(full)}
    return out


def table_hash(table) -> str:
    """The same value as common.model_store.dir_hash of the folder the table describes."""
    h = hashlib.sha256()
    for name in sorted(table):
        h.update(f"{name}|{table[name]['sha256']}\n".encode())
    return h.hexdigest()


def adapter_hash(files) -> str:
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(f"{name}|{files[name]['sha256']}\n".encode())
    return h.hexdigest()


def child_commit(parent_manifest_hash: str, adapter_sha256: str) -> str:
    """The 40-character name of version N+1 in the model store, fixed by its inputs before the merge."""
    return hashlib.sha256(f"{parent_manifest_hash}|{adapter_sha256}".encode()).hexdigest()[:40]


# ---------- manifests ----------
def first(name, repo, commit, folder, license_id="Apache-2.0"):
    """The manifest of version 1: a public model at a fixed commit, as it is in the model store."""
    table = file_table(folder)
    m = {"schema": 1, "kind": KIND, "name": name, "version": 1, "license": license_id,
         "root": {"hf_repo": repo, "commit": commit},
         "model": {"hf_repo": repo, "commit": commit, "sha256": table_hash(table), "files": table},
         "parent": None, "update": None}
    check(m)
    return m


def child(parent, parent_hash, run_id, adapter_files, folder):
    """The manifest of version N+1. adapter_files: {name: {sha256, size, cid}} (the readable copy on IPFS)."""
    table = file_table(folder)
    m = {"schema": 1, "kind": KIND, "name": parent["name"], "version": parent["version"] + 1, "license": parent["license"],
         "root": parent["root"],
         "model": {"hf_repo": f"local/{parent['name']}", "commit": child_commit(parent_hash, adapter_hash(adapter_files)),
                   "sha256": table_hash(table), "files": table},
         "parent": {"version": parent["version"], "manifest_hash": parent_hash},
         "update": {"run_id": run_id, "adapter_sha256": adapter_hash(adapter_files), "adapter_files": adapter_files}}
    check(m)
    return m


def _need(cond, why):
    if not cond:
        raise VersionError(why)


def _files(t, what, cid=False):
    _need(isinstance(t, dict) and 1 <= len(t) <= MAX_FILES, f"{what} must list 1 to {MAX_FILES} files")
    for name, meta in t.items():
        _need(isinstance(name, str) and FILE.match(name) and ".." not in name, f"{what}: bad file name {name!r}")
        _need(isinstance(meta, dict) and isinstance(meta.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", meta["sha256"])
              and isinstance(meta.get("size"), int) and meta["size"] >= 0, f"{what}: {name} needs sha256 and size")
        if cid:
            _need(isinstance(meta.get("cid"), str) and 1 <= len(meta["cid"]) <= 200, f"{what}: {name} needs a cid")


def check(m):
    """Shape and inner consistency of one manifest."""
    _need(isinstance(m, dict), "the manifest must be a JSON object")
    _need(set(m) == {"schema", "kind", "name", "version", "license", "root", "model", "parent", "update"},
          "the manifest has missing or extra fields")
    _need(m["schema"] == 1 and m["kind"] == KIND, "this is not a shared-model manifest")
    _need(isinstance(m["name"], str) and NAME.match(m["name"]), "name: lowercase letters, digits and -")
    _need(isinstance(m["version"], int) and not isinstance(m["version"], bool) and m["version"] >= 1, "bad version")
    _need(isinstance(m["license"], str) and 1 <= len(m["license"]) <= 40, "license is missing")
    root, model = m["root"], m["model"]
    _need(isinstance(root, dict) and set(root) == {"hf_repo", "commit"} and REPO.match(str(root["hf_repo"]))
          and COMMIT.match(str(root["commit"])), "root must be a repo and a 40-character commit")
    _need(isinstance(model, dict) and set(model) == {"hf_repo", "commit", "sha256", "files"}, "model fields are wrong")
    _need(REPO.match(str(model["hf_repo"])) and COMMIT.match(str(model["commit"])), "model repo or commit is wrong")
    _files(model["files"], "model.files")
    _need(model["sha256"] == table_hash(model["files"]), "model.sha256 is not the hash of model.files")
    if m["version"] == 1:
        _need(m["parent"] is None and m["update"] is None, "version 1 has no parent and no update")
        _need({k: model[k] for k in ("hf_repo", "commit")} == root, "version 1 is the root model itself")
        return
    p, u = m["parent"], m["update"]
    _need(isinstance(p, dict) and set(p) == {"version", "manifest_hash"} and p["version"] == m["version"] - 1
          and re.fullmatch(r"[0-9a-f]{64}", str(p["manifest_hash"])), "parent must be the version before, with its hash")
    _need(isinstance(u, dict) and set(u) == {"run_id", "adapter_sha256", "adapter_files"}
          and isinstance(u["run_id"], str) and 1 <= len(u["run_id"]) <= 100, "update fields are wrong")
    _files(u["adapter_files"], "update.adapter_files", cid=True)
    _need(u["adapter_sha256"] == adapter_hash(u["adapter_files"]), "update.adapter_sha256 is wrong")
    _need(model["hf_repo"] == f"local/{m['name']}" and model["commit"] == child_commit(p["manifest_hash"], u["adapter_sha256"]),
          "model repo or commit does not follow from the parent and the adapter")


def check_child(parent, parent_hash, m):
    """m may follow parent: same line, next number, right parent hash."""
    check(m)
    _need(m["version"] == parent["version"] + 1, f"the new version must be {parent['version'] + 1}")
    _need(m["parent"]["manifest_hash"] == parent_hash, "the parent hash is not the active version's")
    _need(m["name"] == parent["name"] and m["root"] == parent["root"] and m["license"] == parent["license"],
          "name, root and license must stay the same")


def load(data: bytes):
    try:
        m = json.loads(data)
    except ValueError:
        raise VersionError("the manifest is not JSON")
    check(m)
    _need(canonical(m) == data, "the manifest bytes are not in canonical form")
    return m


# ---------- the merge ----------
def read_adapter(folder):
    """(scale, {module: (A, B)}) from a LoRA result folder. Anything else in the adapter is refused."""
    import torch
    from safetensors.torch import load_file
    with open(os.path.join(folder, "adapter_config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    for bad in ("use_dora", "fan_in_fan_out"):
        _need(not cfg.get(bad), f"adapter_config.json: {bad} cannot be merged here")
    _need(cfg.get("bias", "none") == "none" and not cfg.get("modules_to_save"), "only plain LoRA adapters can be merged")
    r, alpha = cfg.get("r"), cfg.get("lora_alpha")
    _need(isinstance(r, int) and r > 0 and isinstance(alpha, (int, float)) and alpha > 0, "adapter_config.json needs r and lora_alpha")
    scale = alpha / (r ** 0.5) if cfg.get("use_rslora") else alpha / r
    found = [n for n in ADAPTER_FILES if os.path.isfile(os.path.join(folder, n))]
    _need(len(found) == 1, "the result must hold exactly one adapter.safetensors")
    pairs = {}
    for key, t in load_file(os.path.join(folder, found[0])).items():
        m = ADAPTER_KEY.match(key)
        _need(m is not None, f"the adapter holds a tensor that is not LoRA: {key}")
        pairs.setdefault(m["mod"], {})[m["ab"]] = t
    _need(pairs, "the adapter is empty")
    out = {}
    for mod, ab in pairs.items():
        _need(set(ab) == {"A", "B"} and ab["A"].dim() == 2 and ab["B"].dim() == 2 and ab["A"].shape[0] == r
              and ab["B"].shape[1] == r, f"{mod}: needs lora_A (r x in) and lora_B (out x r)")
        out[mod] = (ab["A"].to(torch.float64), ab["B"].to(torch.float64))
    return scale, out


def merge(parent_dir, adapter_dir, out_dir, notice=None, license_text=None):
    """Write parent + adapter into out_dir (which must not exist). Every non-weight file is copied byte for byte."""
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file
    _need(not os.path.exists(out_dir), f"{out_dir} already exists")
    scale, pairs = read_adapter(adapter_dir)
    left = set(pairs)
    tmp = out_dir + ".part"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(parent_dir, tmp)
    try:
        for name in sorted(os.listdir(tmp)):
            if not name.endswith(".safetensors"):
                continue
            path = os.path.join(tmp, name)
            with safe_open(path, framework="pt") as f:
                meta = f.metadata()
                tensors = {k: f.get_tensor(k) for k in f.keys()}
            changed = False
            for mod in sorted(left & {k[:-len(".weight")] for k in tensors if k.endswith(".weight")}):
                w = tensors[mod + ".weight"]
                a, b = pairs[mod]
                _need(w.shape == (b.shape[0], a.shape[1]), f"{mod}: the adapter does not fit the weight {tuple(w.shape)}")
                tensors[mod + ".weight"] = (w.to(torch.float64) + scale * (b @ a)).to(w.dtype).contiguous()
                left.discard(mod)
                changed = True
            if changed:
                os.remove(path)
                save_file(tensors, path, metadata=meta)
        _need(not left, f"the adapter names weights the model does not have: {sorted(left)[:3]}")
        if license_text is not None and not os.path.exists(os.path.join(tmp, "LICENSE.txt")):
            with open(os.path.join(tmp, "LICENSE.txt"), "w", encoding="utf-8", newline="\n") as f:
                f.write(license_text)
        if notice is not None:
            with open(os.path.join(tmp, "NOTICE.txt"), "w", encoding="utf-8", newline="\n") as f:
                f.write(notice)
        os.replace(tmp, out_dir)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return out_dir


def notice_for(parent, parent_hash):
    return NOTICE.format(root=parent["root"]["hf_repo"], commit=parent["root"]["commit"],
                         version=parent["version"] + 1, parent=parent_hash)
