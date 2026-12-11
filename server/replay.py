"""Compare a submitted run with the server's own replay. Hashes are recomputed from the submitted FILES,
never taken from the user's manifest."""
import glob, json, os, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from safetensors.torch import load_file
from common.hashing import sha, tensors_hash
from common.cmd import trainer_cmd

TRAINER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trainer", "train.py")


class ReplayFailed(Exception):
    """The server's own replay crashed or timed out. This is the checker's fault, never a reason to reject the user."""


def checkpoint_hashes(run_dir):
    """[(step, adapter_hash, optimizer_hash, checkpoint_hash)] read from the saved safetensors files."""
    out = []
    for d in sorted(glob.glob(os.path.join(run_dir, "ckpt_*"))):
        step = int(os.path.basename(d).split("_")[1])
        ad = tensors_hash(load_file(os.path.join(d, "adapter.safetensors")).items())
        op = tensors_hash(load_file(os.path.join(d, "optimizer.safetensors")).items())
        out.append((step, ad, op, sha(f"{step}|{ad}|{op}".encode())))
    return out


def _manifest_fields(folder):
    with open(os.path.join(folder, "manifest.json")) as f:
        m = json.load(f)
    return {k: m.get(k) for k in ("data_sha256", "rows_sha256", "seed")}


def verdict(submitted_dir, replay_dir, locked=None):
    """Returns ('accept' | 'reject', reason). 'checker_failed' is decided by the caller when the replay itself crashes.
    The weights and the log are compared first (that is the proof). Then the manifest's data, rows and seed fields are
    compared with `locked`, or with the replay's own manifest when `locked` is None."""
    try:
        a, b = checkpoint_hashes(submitted_dir), checkpoint_hashes(replay_dir)
    except Exception as e:                         # a broken or unsafe file is the submitter's problem
        return "reject", f"submitted files could not be read: {type(e).__name__}"
    if not a:
        return "reject", "no checkpoints submitted"
    if [x[0] for x in a] != [x[0] for x in b]:
        return "reject", "the list of checkpoint steps differs from the replay"
    for x, y in zip(a, b):
        if x[1] != y[1]:
            return "reject", f"adapter differs at step {x[0]}"
        if x[2] != y[2]:
            return "reject", f"optimizer state differs at step {x[0]}"
    try:
        with open(os.path.join(submitted_dir, "log.jsonl"), "rb") as f1, open(os.path.join(replay_dir, "log.jsonl"), "rb") as f2:
            if f1.read() != f2.read():
                return "reject", "log.jsonl differs from the replay (weights match)"
    except OSError:
        return "reject", "log.jsonl missing"
    try:
        sub, want = _manifest_fields(submitted_dir), (locked or _manifest_fields(replay_dir))
    except Exception:
        return "reject", "submitted manifest could not be read"
    for k in ("data_sha256", "rows_sha256", "seed"):
        if sub[k] != want[k]:
            return "reject", f"submitted manifest has a different {k} than the locked one"
    return "accept", f"all {len(a)} checkpoints, the log and the locked fields match the replay"


def replay(model_dir, data_path, rows, seed, settings, workdir, device="cuda", timeout=None):
    """Run the server's own copy of the trainer on the LOCKED inputs. workdir must be new. Returns the replay folder."""
    os.makedirs(workdir)
    rows_file, out = os.path.join(workdir, "rows.txt"), os.path.join(workdir, "replay")
    with open(rows_file, "w") as f:
        f.write("\n".join(map(str, rows)))
    try:
        p = subprocess.run(trainer_cmd(TRAINER, model_dir, data_path, rows_file, seed, out, device, settings),
                           capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ReplayFailed("replay timed out")
    if p.returncode != 0:
        raise ReplayFailed("replay crashed: " + p.stderr.decode(errors="replace")[-300:])
    return out


def decide(submitted_dir, locked, model_dir, data_path, rows, seed, settings, workdir, device="cuda", timeout=None):
    """('accept' | 'reject' | 'checker_failed', reason). A crash of the replay is never counted against the user."""
    try:
        replay_dir = replay(model_dir, data_path, rows, seed, settings, workdir, device, timeout)
    except ReplayFailed as e:
        return "checker_failed", str(e)
    return verdict(submitted_dir, replay_dir, locked)
