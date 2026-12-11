"""Collect the codebase for the lock: skip secrets and junk, show the list, hash by file list (not by zip bytes)."""
import hashlib, io, os, zipfile

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".idea", ".vscode", ".ipynb_checkpoints"}
SKIP_NAMES = {".env", ".netrc", "id_rsa", "id_ed25519", "credentials.json", "secrets.json"}
SKIP_SUFFIX = (".pem", ".key", ".p12", ".pfx", ".pyc", ".safetensors", ".pt", ".bin", ".ckpt")
MAX_FILE = 5 * 1024 * 1024        # a source file bigger than 5 MB is probably data or weights: shown as skipped, not sent


def collect(root):
    """Returns (files, skipped): files = [(relative_path, bytes)] sorted by path; skipped = [(relative_path, reason)]."""
    files, skipped = [], []
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".venv"))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if os.path.islink(full):
                skipped.append((rel, "symbolic link")); continue
            if name in SKIP_NAMES or name.lower().endswith(SKIP_SUFFIX):
                skipped.append((rel, "looks like a secret, a weight file or a compiled file")); continue
            if os.path.getsize(full) > MAX_FILE:
                skipped.append((rel, "bigger than 5 MB")); continue
            with open(full, "rb") as f:
                files.append((rel, f.read()))
    files.sort(key=lambda x: x[0])
    return files, skipped


def codebase_hash(files):
    h = hashlib.sha256()
    for rel, data in files:
        h.update(f"{rel}\t{hashlib.sha256(data).hexdigest()}\n".encode())
    return h.hexdigest()


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, data in files:
            z.writestr(zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0)), data)
    return buf.getvalue()
