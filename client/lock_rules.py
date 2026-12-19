"""The ten structure checks (docs/ARCHITECTURE.md, "The ten structure checks"), and what is locked, skipped and refused.
The extension runs these on the user's folder; the server imports this same file and runs them again on the locked
file list, so both sides always agree. Standard library only.

  python -m client.lock_rules PROJECT_DIR        prints the problems as JSON

A "problem" is {"check": 1..10, "message": "..."}. Checks 1-4 and 6-9 run on a file list (both sides).
Check 5 (outputs/ empty) can only be seen on the user's PC. Check 10 (the result) runs after training."""
import json, os, re, shlex, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from common import project_schema as schema

SKIP_DIRS = {".git", "__pycache__", ".cache", ".vft", ".venv", "venv", "node_modules", ".idea", ".vscode", ".ipynb_checkpoints"}
ROOT_FILES = ("vft.json", "README.md", "requirements.txt", ".gitignore")
LOCKED_DIRS = ("configs/", "src/", "data/")
CODE_ENDINGS = (".py", ".json", ".yaml", ".yml", ".toml", ".txt")          # the allow-list for configs/ and src/
WEIGHT_ENDINGS = (".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt",        # never allowed: pickle can run code when loaded,
                  ".npy", ".npz", ".h5", ".hdf5", ".onnx", ".gguf", ".joblib", ".tflite", ".pb")   # and the rest can carry a trained model
MIN_BLOB = 50_000                  # a file at least this big that is almost all base64 or hex is refused
LONG_LINE = 200_000                # a line this long that is almost all numbers, base64 or hex is refused
_UPPER, _LOWER, _DIGIT = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ", b"abcdefghijklmnopqrstuvwxyz", b"0123456789"
_BASE64 = _UPPER + _LOWER + _DIGIT + b"+/=_-"
_HEX, _HEX_LETTERS = _DIGIT + b"abcdefABCDEF", b"abcdefABCDEF"
_NUMBERS = _DIGIT + b".,-+eE[] "
RESULT_ENDINGS = (".safetensors", ".json", ".jsonl")
NAME_OK = re.compile(r"^[a-z0-9_\-]+(\.[a-z0-9]+)?$")
NAME_EXCEPTIONS = {"README.md", "DATASET.md", ".gitignore", ".gitkeep"}       # required or standard names with capitals or a leading dot
MAX_CODE_FILE = 5 * 1024 * 1024
MAX_DATA = 200 * 1024 * 1024


def is_secret(name):
    low = name.lower()
    return (low.startswith(".env") or low.startswith("id_") or low in (".netrc", "credentials.json", "secrets.json")
            or low.endswith((".pem", ".key", ".p12", ".pfx")))


def skip_dir(name):
    return name in SKIP_DIRS or name.startswith(".venv")


def is_locked_path(rel):
    return rel in ROOT_FILES or rel.startswith(LOCKED_DIRS)


def _problem(check, message):
    return {"check": check, "message": message}


# ---------- checks on a file list: {relative path: size in bytes} plus the bytes of vft.json ----------
def command_script(command):
    """(script path, None) for an allowed command, else (None, why not)."""
    if not isinstance(command, str) or not command.strip():
        return None, "the command is empty"
    if any(c in command for c in "&|;<>$`\n\r\\%!^"):
        return None, "shell characters and backslashes are not allowed (use forward slashes, one command)"
    try:
        parts = shlex.split(command)
    except ValueError:
        return None, "the command has unmatched quotes"
    if len(parts) < 2 or parts[0] not in ("python", "python3"):
        return None, 'the command must be "python src/<script>.py ..."'
    for p in parts[1:]:
        value = p.split("=", 1)[-1]
        if "://" in value:
            return None, "http addresses are not allowed"
        if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
            return None, "absolute paths are not allowed"
        if ".." in value.split("/"):
            return None, '".." is not allowed'
    script = parts[1]
    if not (script.startswith("src/") and script.endswith(".py")):
        return None, "the command must run a .py file inside src/"
    return script, None


def check_files(files, vft_bytes):
    """Checks 1, 2, 3, 4, 6, 7, 8, 9 on a list of files that are to be (or were) locked."""
    out = []
    vft = schema.parse(vft_bytes) if vft_bytes is not None else None
    if "vft.json" not in files or vft_bytes is None:
        out.append(_problem(1, "vft.json is missing"))
    else:
        out += [_problem(1, m) for m in schema.check_fields(vft)]
        out += [_problem(2, m) for m in schema.check_commits(vft)]
    vft = vft or {}

    commands = {}
    for step in ("train", "prep"):
        block = vft.get(step)
        if isinstance(block, dict) and "command" in block:
            commands[step] = command_script(block["command"])
    for required in ("vft.json", "requirements.txt", "data/DATASET.md"):
        if required not in files:
            out.append(_problem(3, f"{required} is missing"))
    for step, (script, _) in commands.items():
        if script and script not in files:
            out.append(_problem(3, f"{script} (named in {step}.command) is missing"))

    dataset = vft.get("dataset") if isinstance(vft.get("dataset"), dict) else {}
    if dataset and dataset.get("kind") not in ("raw", "processed"):
        out.append(_problem(4, 'dataset.kind must be "raw" or "processed"'))
    if not any(f.startswith("data/processed/") for f in files) and "prep" not in commands:
        out.append(_problem(4, "data/processed/ has no files and there is no prep.command to make them"))

    for rel in sorted(files):
        parts = rel.split("/")
        if is_secret(parts[-1]):
            out.append(_problem(6, f"{rel}: looks like a secret and must not be in the project"))
        elif any(p not in NAME_EXCEPTIONS and not NAME_OK.match(p) for p in parts):
            out.append(_problem(6, f"{rel}: use only lowercase letters, digits, - and _ (a dot only for the file ending)"))
        low = rel.lower()
        if low.endswith(WEIGHT_ENDINGS):
            out.append(_problem(7, f"{rel}: weight, model, array and pickle files are not allowed (write data as text, for example .jsonl or .csv)"))
        elif low.endswith(".safetensors") and not rel.startswith("outputs/"):
            out.append(_problem(7, f"{rel}: .safetensors files are only allowed inside outputs/"))

    for step, (script, why) in commands.items():
        if why:
            out.append(_problem(8, f"{step}.command: {why}"))

    data = sum(size for rel, size in files.items() if rel.startswith("data/"))
    if data > MAX_DATA:
        out.append(_problem(9, f"data/ is {data >> 20} MB; the limit is {MAX_DATA >> 20} MB"))
    for rel, size in sorted(files.items()):
        if rel.startswith(("src/", "configs/")) or rel in ROOT_FILES:
            if size > MAX_CODE_FILE:
                out.append(_problem(9, f"{rel} is bigger than {MAX_CODE_FILE >> 20} MB"))
            if rel.startswith(("src/", "configs/")) and not rel.lower().endswith(CODE_ENDINGS) and not rel.lower().endswith(WEIGHT_ENDINGS + (".safetensors",)):
                out.append(_problem(9, f"{rel}: only {' '.join(CODE_ENDINGS)} files are allowed in src/ and configs/"))
    return out


def _share(data, alphabet, size):
    return (len(data) - len(data.translate(None, alphabet))) / size


def encoded_blob(data):
    """A short reason if these bytes look like an encoded binary file (base64 or hex) or a long dump of numbers, else None.
    This is a speed bump, not a lock: weights can be hidden in many other ways, so the paper must not claim more."""
    size = len(data) - data.count(b"\n") - data.count(b"\r")
    if size >= MIN_BLOB:
        if _share(data, _BASE64, size) >= 0.98 and _share(data, _UPPER, size) >= 0.1 and _share(data, _LOWER, size) >= 0.1:
            return "it is almost all base64 text"
        if _share(data, _HEX, size) >= 0.98 and _share(data, _DIGIT, size) >= 0.2 and _share(data, _HEX_LETTERS, size) >= 0.2:
            return "it is almost all hexadecimal text"
    for line in data.split(b"\n"):
        if len(line) >= LONG_LINE and _share(line, _NUMBERS, len(line)) >= 0.98:
            return "it has one very long line of numbers"
    return None


def check_contents(files):
    """Check 7 on the bytes of locked files {rel: bytes}: data, code and configs must not hold an encoded model."""
    out = []
    for rel in sorted(files):
        if is_locked_path(rel) and rel != "vft.json":
            why = encoded_blob(files[rel])
            if why:
                out.append(_problem(7, f"{rel}: {why}. Training data must be plain records, not an encoded model"))
    return out


def check_outputs(files):
    """Check 10, after training. `files` are paths relative to outputs/."""
    final = [f for f in files if f.startswith("final/")]
    if not final:
        return [_problem(10, "nothing was written to outputs/final/")]
    return [_problem(10, f"outputs/{f}: only .safetensors, .json and .jsonl results are allowed")
            for f in sorted(final) if not f.lower().endswith(RESULT_ENDINGS)]


# ---------- the user's folder ----------
def scan(root):
    """(locked, skipped, outputs): locked = {rel: size} that would be uploaded; skipped = [(rel, why)];
    outputs = files already inside outputs/."""
    root = os.path.abspath(root)
    locked, skipped, outputs = {}, [], []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not skip_dir(d))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel.startswith("outputs/"):
                if name != ".gitkeep":
                    outputs.append(rel)
            elif os.path.islink(full):
                skipped.append((rel, "symbolic link"))
            elif is_secret(name):
                skipped.append((rel, "looks like a secret: never sent"))
            elif is_locked_path(rel) or rel.lower().endswith(WEIGHT_ENDINGS + (".safetensors",)):
                locked[rel] = os.path.getsize(full)                  # a stray weight file is listed so check 7 reports it
            else:
                skipped.append((rel, "not part of the project structure"))
    return locked, skipped, outputs


def check_project(root):
    """Everything that can be checked before training, on the user's PC."""
    locked, skipped, outputs = scan(root)
    vft_bytes = None
    if "vft.json" in locked:
        with open(os.path.join(root, "vft.json"), "rb") as f:
            vft_bytes = f.read()
    problems = check_files(locked, vft_bytes)
    if outputs:
        problems.append(_problem(5, f"outputs/ is not empty ({len(outputs)} files). Clear it before Train"))
    return {"problems": sorted(problems, key=lambda p: p["check"]), "files": sorted(locked), "skipped": skipped, "outputs": outputs}


if __name__ == "__main__":
    print(json.dumps(check_project(sys.argv[1] if len(sys.argv) > 1 else ".")))
