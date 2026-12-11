"""Base models, kept by repo and exact commit: <store>/<org>--<name>/<commit>/.
If a version is not there it is downloaded from Hugging Face at exactly that commit. The store folder is
VFT_MODEL_STORE, or ~/.vft/models. Put a local model in the store with:
  python -m common.model_store add ORG/NAME COMMIT FOLDER"""
import hashlib, os, shutil, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from common.project_schema import COMMIT, REPO


def store_dir(store=None):
    return store or os.environ.get("VFT_MODEL_STORE") or os.path.join(os.path.expanduser("~"), ".vft", "models")


def path_of(repo, commit, store=None):
    if not REPO.match(repo or "") or ".." in repo or not COMMIT.match(commit or ""):
        raise ValueError("the base model needs a repo like org/name and a full 40-character commit")
    return os.path.join(store_dir(store), repo.replace("/", "--"), commit)


def resolve(repo, commit, store=None, download=True):
    """The folder of that exact model version."""
    path = path_of(repo, commit, store)
    if os.path.isfile(os.path.join(path, "config.json")):
        return path
    if not download or repo.startswith("local/"):
        raise FileNotFoundError(f"the model {repo} at {commit[:8]} is not in the model store ({store_dir(store)})")
    from huggingface_hub import snapshot_download
    tmp = path + ".part"
    snapshot_download(repo_id=repo, revision=commit, local_dir=tmp,
                      allow_patterns=["*.safetensors", "*.json", "*.txt", "*.model"])      # never pickle weights
    shutil.rmtree(os.path.join(tmp, ".cache"), ignore_errors=True)
    os.replace(tmp, path)
    return path


def add(repo, commit, folder, store=None):
    path = path_of(repo, commit, store)
    if not os.path.isdir(path):
        shutil.copytree(folder, path)
    return path


def dir_hash(folder):
    """One hash for a folder (the base model): path and hash of every file, in path order."""
    h = hashlib.sha256()
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for n in sorted(names):
            full = os.path.join(root, n)
            fh = hashlib.sha256()
            with open(full, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    fh.update(chunk)
            h.update(f"{os.path.relpath(full, folder).replace(os.sep, '/')}|{fh.hexdigest()}\n".encode())
    return h.hexdigest()


if __name__ == "__main__":
    if len(sys.argv) != 5 or sys.argv[1] != "add":
        sys.exit(__doc__)
    print(add(sys.argv[2], sys.argv[3], sys.argv[4]))
