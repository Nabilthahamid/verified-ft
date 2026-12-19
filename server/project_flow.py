"""The server's part for a user's own project (vft.json): lock it, and later replay it. Mixed into Service.

The record has the same steps as the built-in trainer, because the contract fixes their order:
  started -> locked -> rows_picked (here: "all of data/ is used") -> seed_made -> log pieces -> finished"""
import os, shutil, threading, time

from client import lock_rules                                 # the SAME file the user's extension runs
from common import model_store, project_files as pf, project_schema, states
from common.crypt import new_key, wrap_run_key, decrypt
from common.chainrecord import canonical
from common.hashing import sha
from server import project_replay
from server.errors import HttpError


def public_dataset_check(repo, commit, hashes):
    """True when every raw file is byte for byte in that public Hugging Face dataset at that commit."""
    import hashlib
    from huggingface_hub import snapshot_download
    try:
        folder = snapshot_download(repo, repo_type="dataset", revision=commit)
    except Exception:
        return False
    found = set()
    for dirpath, _, names in os.walk(folder):
        for n in names:
            with open(os.path.join(dirpath, n), "rb") as f:
                found.add(hashlib.sha256(f.read()).hexdigest())
    return bool(hashes) and hashes <= found


class ProjectFlow:
    def store_project(self, run_id, token, codebase, env=None):        # POST /runs/{id}/project
        if self._mine(run_id, token) != "started":
            raise HttpError(409, "inputs were already sent for this run")
        if len(codebase) > self.limits["codebase"] + self.limits["dataset"]:
            raise HttpError(413, "the project is too large")
        try:
            files = pf.unpack(codebase)
        except pf.BadArchive as e:
            self._refuse(run_id, [str(e)])
        vft_bytes = files.get("vft.json")
        problems = [p["message"] for p in lock_rules.check_files({f: len(d) for f, d in files.items()}, vft_bytes)]
        problems += [p["message"] for p in lock_rules.check_contents(files)]
        problems += [f"{f}: not part of the project structure" for f in sorted(files)
                     if not lock_rules.is_locked_path(f) and not f.lower().endswith(lock_rules.WEIGHT_ENDINGS + (".safetensors",))]
        if problems:
            self._refuse(run_id, problems)
        vft = project_schema.parse(vft_bytes)
        why = pf.not_supported(vft)
        if why:
            self._close(run_id, f"{states.UNSUPPORTED}: {why}")
            raise HttpError(422, f"{states.UNSUPPORTED}: {why}")
        base = vft["base_model"]
        why = self.base_rule(base) if getattr(self, "base_rule", None) else None     # set only when the shared model is on
        if why:
            self._close(run_id, f"{states.UNSUPPORTED}: {why}")
            raise HttpError(422, f"{states.UNSUPPORTED}: {why}")
        try:
            model_dir = model_store.resolve(base["hf_repo"], base["commit"], self.models)
        except Exception as e:
            self._close(run_id, f"{states.UNSUPPORTED}: the server cannot get the base model ({str(e)[:150]})")
            raise HttpError(422, f"the server cannot get the base model {base['hf_repo']}: {str(e)[:150]}")
        if env is not None and (not isinstance(env, dict) or len(canonical(env)) > 300_000):
            raise HttpError(400, "env must be a JSON object under 300 KB")
        run_key = new_key()
        self.keys[run_id] = run_key
        key_cid = self.ipfs.add(wrap_run_key(self.master, run_key, run_id))
        stored = lambda name, data: {"sha256": sha(data), "cid": self._put(run_key, run_id, name, data), "size": len(data)}
        data_files = {f: d for f, d in files.items() if f.startswith("data/")}
        try:
            rnd = self.drand.future_round(60)
        except Exception as e:
            raise HttpError(503, f"could not get a drand round: {type(e).__name__}")
        locked = {"mode": "project", "key_cid": key_cid, "codebase": stored("codebase", codebase),
                  "env": stored("env", canonical(env)) if env is not None else None,
                  "dataset": {"sha256": pf.tree_hash(files), "files": len(data_files),
                              "size": sum(map(len, data_files.values())), "label": pf.dataset_label(vft, files, self.public_check)},
                  "vft": vft, "base_model": {**{k: base[k] for k in ("hf_repo", "commit")}, "sha256": self._hash_model(model_dir)},
                  "drand_round": rnd, "replay_env": self.replay_env}
        lock_hash, _ = self._append(run_id, "locked", locked)
        self.projects.add(run_id)
        threading.Thread(target=self._seed_project, args=(run_id, lock_hash, rnd, len(files)), daemon=True).start()
        return {"lock_hash": lock_hash, "drand_round": rnd, "label": locked["dataset"]["label"]}

    def _refuse(self, run_id, problems):
        """structure_invalid: no `locked` entry, not a reject, nothing counted against the user."""
        text = f"{states.STRUCTURE_INVALID}: " + "; ".join(problems)
        self._close(run_id, text[:500])
        raise HttpError(422, text[:2000])

    def _seed_project(self, run_id, lock_hash, rnd, n_files):
        try:
            self._append(run_id, "rows_picked", {"mode": "project", "note": "the training code reads data/ itself", "files": n_files})
            self._append(run_id, "seed_made", {"seed": self._wait_seed(lock_hash, rnd), "drand_round": rnd, "lock_hash": lock_hash})
        except Exception as e:
            self._close(run_id, f"server could not prepare the run: {type(e).__name__}: {str(e)[-300:]}")

    def _check_project(self, run_id, attempt, locked, seeded, fin):
        """Replay a submitted project run: (result, reason)."""
        if locked.get("replay_env") != self.replay_env:
            return states.ENVIRONMENT_MISMATCH, "the server's software changed since this run was locked, so it cannot be checked"
        base = locked["base_model"]
        model_dir = model_store.resolve(base["hf_repo"], base["commit"], self.models)
        if self._hash_model(model_dir) != base["sha256"]:
            return states.CHECKER_FAILED, "the server's base model is not the one locked at Train"
        key = self._run_key(run_id, locked)

        def fetch(meta, name):
            data = decrypt(key, self.ipfs.get(meta["cid"]), run_id, name)
            if sha(data) != meta["sha256"]:
                raise ValueError(f"{name} does not match its recorded hash")
            return data

        files = pf.unpack(fetch(locked["codebase"], "codebase"))
        work = os.path.join(self.workdir, f"replay_{run_id[:8]}_{attempt}_{int(time.time())}")
        try:
            submitted = os.path.join(work, "submitted")
            for name, meta in fin["files"].items():
                dest = os.path.join(submitted, *name.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(fetch(meta, f"file/{name}"))
            timeout = min(self.replay_timeout, 3 * pf.max_seconds(locked["vft"]) + 600)
            return project_replay.decide(submitted, files, locked["vft"], seeded["seed"], model_dir, work, self.runner, timeout)
        finally:
            shutil.rmtree(work, ignore_errors=True)
