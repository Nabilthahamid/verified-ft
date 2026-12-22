"""Replay a user's own training code in the jail and compare the result (corner cases 14-16 in docs/ARCHITECTURE.md).
  replay matches the submission                              -> accept
  differs, a second replay agrees with the first             -> reject
What is compared: every .safetensors, .json and .jsonl file the training code wrote under outputs/ (final/ and the
training log), except manifest.json, which the client writes itself. So a log that was edited, or that holds anything
that changes from run to run (a time stamp), is not accepted.
  the two replays differ from each other                     -> unsupported (not repeatable)
  the code tried something the jail forbids                  -> unsupported (jail violation)
  the replay crashed or timed out                            -> checker_failed (never counted against the user)"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from common import project_files as pf
from common import states

# what Windows reports when code in the jail reaches for the network or a file outside the project
JAIL_SIGNS = ("PermissionError", "[WinError 5]", "[WinError 10013]", "getaddrinfo failed", "[WinError 10051]", "[WinError 10065]")


class ReplayStopped(Exception):
    def __init__(self, result, reason):
        super().__init__(reason)
        self.result, self.reason = result, reason


def jail_runner(project, args, model_dir, env, log, timeout):
    """(exit code, timed out). Reads: the project copy and the base model. Writes: outputs/ and data/processed/."""
    from sandbox import appcontainer
    return appcontainer.run_jailed(sys.executable, args, project, read=[project, model_dir],
                                   write=pf.write_folders(project), env=env, log=log, timeout=timeout)


def replay_once(files, vft, seed, model_dir, folder, runner, timeout):
    """Build a fresh copy, run prep then train in the jail, return its outputs folder."""
    pf.materialize(files, vft, folder)
    outputs = os.path.join(folder, "outputs")
    for name, args in pf.steps(vft):
        log = os.path.join(outputs, f".{name}.log")
        code, timed_out = runner(folder, args, model_dir, pf.train_env(seed, folder, model_dir), log, timeout)
        if timed_out:
            raise ReplayStopped(states.CHECKER_FAILED, f"replay of {name} took longer than {int(timeout)} seconds")
        if code != 0:
            try:
                with open(log, encoding="utf-8", errors="replace") as f:
                    tail = f.read()[-2000:]
            except OSError:
                tail = ""
            last = (tail.strip().splitlines() or [f"exit code {code}"])[-1][:300]
            if any(s in tail for s in JAIL_SIGNS):
                raise ReplayStopped(states.UNSUPPORTED, f"jail violation: the code tried to use the network or a file outside the project ({last})")
            raise ReplayStopped(states.CHECKER_FAILED, f"replay of {name} failed: {last}")
    return outputs


def _same_file(a, b):
    if a.endswith(".safetensors"):                                      # compare the numbers, not the file's header
        from safetensors.torch import load_file
        from common.hashing import tensors_hash
        return tensors_hash(load_file(a).items()) == tensors_hash(load_file(b).items())
    with open(a, "rb") as f1, open(b, "rb") as f2:
        x, y = f1.read(), f2.read()
    if os.path.basename(a) == "adapter_config.json":                    # PEFT writes the model's folder here: differs per PC
        try:
            x, y = ({k: v for k, v in json.loads(d).items() if k != "base_model_name_or_path"} for d in (x, y))
        except (ValueError, AttributeError):
            pass
    return x == y


CLIENT_FILES = ("manifest.json",)               # written by the client after training: the training code never makes it


def compared_files(outputs):
    """{path inside outputs/: full path} of every result file the training code wrote."""
    return {k: v for k, v in pf.result_files(outputs).items() if k not in CLIENT_FILES}


def difference(outputs_a, outputs_b):
    """None if both outputs folders hold the same result files, else a sentence saying what differs."""
    a, b = compared_files(outputs_a), compared_files(outputs_b)
    if set(a) != set(b):
        return f"outputs/ has different files: {sorted(set(a) ^ set(b))[:5]}"
    if not any(k.startswith("final/") for k in a):
        return "outputs/final is empty"
    for name in sorted(a):
        try:
            if not _same_file(a[name], b[name]):
                return f"outputs/{name} differs"
        except Exception as e:                                          # an unreadable or unsafe file
            return f"outputs/{name} could not be read ({type(e).__name__})"
    return None


def decide(submitted, files, vft, seed, model_dir, work, runner, timeout):
    """(result, reason)."""
    try:
        first = replay_once(files, vft, seed, model_dir, os.path.join(work, "replay1"), runner, timeout)
        if difference(first, first):
            return states.CHECKER_FAILED, "the replay wrote no readable result"
        diff = difference(submitted, first)
        if diff is None:
            return states.ACCEPT, "outputs/final matches the replay of the locked code and data"
        second = replay_once(files, vft, seed, model_dir, os.path.join(work, "replay2"), runner, timeout)
    except ReplayStopped as e:
        return e.result, e.reason
    if difference(first, second) is not None:
        return states.UNSUPPORTED, ("not repeatable: two replays of the same locked code gave different results "
                                    "(the code ignores VFT_SEED or uses random GPU operations)")
    return states.REJECT, f"two replays agree with each other and differ from the submission: {diff}"
