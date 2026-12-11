"""Hashes shared by the trainer (user's PC) and the replay checker (your server)."""
import hashlib
import torch


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def tensors_hash(named_tensors) -> str:
    """Hash tensor names, dtypes, shapes and raw bytes in name order (not the file bytes)."""
    h = hashlib.sha256()
    for name, t in sorted(named_tensors, key=lambda x: x[0]):
        t = t.detach().cpu().contiguous()
        h.update(f"{name}|{t.dtype}|{tuple(t.shape)}|".encode())
        h.update(t.reshape(-1).view(torch.uint8).numpy().tobytes())
    return h.hexdigest()
