"""Encrypt a run's files with one key per run. The run key is wrapped with a master key and saved on IPFS."""
import os
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def new_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)


def encrypt(key: bytes, data: bytes, run_id: str, name: str) -> bytes:
    nonce = os.urandom(12)                                   # never reuse a nonce with the same key
    return nonce + AESGCM(key).encrypt(nonce, data, f"{run_id}/{name}".encode())


def decrypt(key: bytes, blob: bytes, run_id: str, name: str) -> bytes:
    return AESGCM(key).decrypt(blob[:12], blob[12:], f"{run_id}/{name}".encode())   # raises if changed


# Keys without a database: the server holds ONE master key (an environment variable, not stored data).
# Each run's key is wrapped with it, and the small wrapped blob is saved on IPFS next to the run's other files.
def master_key_from_env(name: str = "VFT_MASTER_KEY") -> bytes:
    key = bytes.fromhex(os.environ[name])                   # 64 hex characters, made once with new_key().hex()
    if len(key) != 32:
        raise ValueError(f"{name} must be 64 hex characters")
    return key


def wrap_run_key(master: bytes, run_key: bytes, run_id: str) -> bytes:
    return encrypt(master, run_key, run_id, "run-key")


def unwrap_run_key(master: bytes, wrapped: bytes, run_id: str) -> bytes:
    return decrypt(master, wrapped, run_id, "run-key")
