"""The served model: the base model plus the adapter of one accepted, submitted run, hash-checked, generating
with fixed settings. Only gate/pipeline.py may import this file, so every generated answer passes the gate.

The adapter is read back exactly as the replay reads a submitted run (server/project_flow.py, _check_project):
the result files listed in the 'finished' entry are decrypted with the run's key (Service._run_key, which unwraps
it with the master key; no key is copied) and each must match the sha256 on the chain. The base model comes from
common.model_store.resolve(repo, commit) and must match the hash locked at Train. Nothing here returns a model."""
import hashlib
import os
import shutil
import tempfile

from common import model_store
from common.crypt import decrypt
from common.hashing import sha

GEN = {"max_new_tokens": 256, "do_sample": False}           # fixed: greedy, the same answer for the same question


class ModelError(Exception):
    pass


def adapter_sha256(files: dict) -> str:
    """One hash for the adapter: name and sha256 of every result file, in name order."""
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(f"{name}|{files[name]['sha256']}\n".encode())
    return h.hexdigest()


class ModelRunner:
    def __init__(self, base_dir, adapter_dir, base_id, adapter_hash, device="cuda"):
        self.base_dir, self.adapter_dir, self.device = base_dir, adapter_dir, device
        self.base_id, self.adapter_hash = base_id, adapter_hash
        self._model = self._tok = None
        self._merged = None                   # the temporary folder of the merged model

    def close(self):
        """Free the model and remove the temporary folders this runner made (the constitution check makes one per run)."""
        self._model = self._tok = None
        made = [os.path.dirname(self._merged)] if self._merged else []
        if os.path.basename(self.adapter_dir).startswith("vft-gate-"):         # made by from_run, not given by a caller
            made.append(self.adapter_dir)
        for folder in made:
            shutil.rmtree(folder, ignore_errors=True)
        self._merged = None

    def identity(self):
        return {"base": self.base_id, "adapter_sha256": self.adapter_hash}

    @classmethod
    def from_run(cls, service, run_id, device=None):
        ents = service._entries(run_id)
        kinds = [e["kind"] for e in ents]
        if "submitted" not in kinds or kinds[-1] != "verdict":
            raise ModelError("only a submitted run with a verdict can be served")
        verdict = service._payload(run_id, "verdict", ents)
        if verdict.get("result") != "accept":
            raise ModelError("only an accepted run can be served")
        locked, fin = service._payload(run_id, "locked", ents), service._payload(run_id, "finished", ents)
        if locked.get("mode") != "project":
            raise ModelError("only a user project run (base model plus adapter) can be served")
        base = locked["base_model"]
        base_dir = model_store.resolve(base["hf_repo"], base["commit"], service.models)
        if service._hash_model(base_dir) != base["sha256"]:
            raise ModelError("the base model in the store is not the one locked at Train")
        key = service._run_key(run_id, locked)
        out = tempfile.mkdtemp(prefix="vft-gate-")
        try:
            for name, meta in fin["files"].items():
                if not name.startswith("final/"):
                    continue
                data = decrypt(key, service.ipfs.get(meta["cid"]), run_id, f"file/{name}")
                if sha(data) != meta["sha256"]:
                    raise ModelError(f"{name} does not match its recorded hash")
                dest = os.path.join(out, *name[len("final/"):].split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(data)
        except Exception:
            shutil.rmtree(out, ignore_errors=True)
            raise
        final = {k: v for k, v in fin["files"].items() if k.startswith("final/")}
        return cls(base_dir, out, f"{base['hf_repo']}@{base['commit']}", adapter_sha256(final),
                   device or service.device)

    def _load(self):
        """The base model with the adapter merged in exactly as a shared-model version is made (common/model_version.py:
        W + (alpha/r)·B·A in float64), so the served weights are the ones a vote on this run would produce."""
        if self._model is None:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
            from common.model_version import merge
            folder = self.base_dir
            if os.path.isfile(os.path.join(self.adapter_dir, "adapter_config.json")):
                folder = self._merged = os.path.join(tempfile.mkdtemp(prefix="vft-gate-model-"), "model")
                merge(self.base_dir, self.adapter_dir, folder)
            self._tok = AutoTokenizer.from_pretrained(folder)
            model = AutoModelForCausalLM.from_pretrained(folder, dtype=torch.float32)
            self._model = model.to(self.device).eval()
        return self._model, self._tok

    def generate(self, question: str) -> str:
        import torch
        model, tok = self._load()
        if getattr(tok, "chat_template", None):
            ids = tok.apply_chat_template([{"role": "user", "content": question}], add_generation_prompt=True,
                                          return_tensors="pt")
        else:
            ids = tok(question, return_tensors="pt").input_ids
        ids = (ids["input_ids"] if hasattr(ids, "keys") else ids).to(self.device)     # newer versions return a dict
        with torch.no_grad():
            out = model.generate(ids, attention_mask=torch.ones_like(ids), pad_token_id=tok.eos_token_id, **GEN)
        return tok.decode(out[0][ids.shape[1]:], skip_special_tokens=True).strip()
