"""The alarms (docs/ARCHITECTURE.md, Alarms). They only add a flag to the record; they never change a verdict. The replay decides.

  workspace_changed_during_run   a locked file was edited, added or removed while training ran
  suspend_or_clock_jump          the PC slept, the clock was changed, or it differs from the public beacon
  secret_excluded                a file looked like it held a token or key, so it was not sent
  outside_train_action           training started in a terminal (seen by the VS Code extension, which writes it
                                 into .vft/alarms.jsonl; the client passes it on)"""
import hashlib, json, os, re, time

from client import lock_rules

TOKEN_PATTERNS = re.compile(
    rb"hf_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9_\-]{32,}|gh[pousr]_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----")
TEXT_ENDINGS = (".py", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".txt", ".md", ".csv", ".gitignore")
JUMP_SECONDS = 60


def line(flag, detail=""):
    return json.dumps({"flag": flag, "detail": detail[:300], "at": int(time.time())})


def has_secret(name, data):
    return name.lower().endswith(TEXT_ENDINGS) and TOKEN_PATTERNS.search(data) is not None


class ClockWatch:
    """Call check() every few seconds. A flag if the wall clock moved differently from the steady clock, or if far
    more time passed between two calls than should (the PC was asleep)."""
    def __init__(self, wall=time.time, steady=time.monotonic):
        self.wall, self.steady = wall, steady
        self.last = (wall(), steady())

    def check(self):
        now = (self.wall(), self.steady())
        wall, steady = now[0] - self.last[0], now[1] - self.last[1]
        self.last = now
        if abs(wall - steady) > JUMP_SECONDS:
            return [line("suspend_or_clock_jump", f"the clock moved {wall - steady:+.0f} s")]
        if steady > JUMP_SECONDS:
            return [line("suspend_or_clock_jump", f"nothing ran for {steady:.0f} s")]
        return []


def beacon_clock(beacon_time, now=None):
    """Corner case 10: the public random number has a known time. A PC clock more than 120 s away from it is flagged."""
    if not beacon_time:
        return []
    off = (time.time() if now is None else now) - beacon_time
    return [line("suspend_or_clock_jump", f"this PC's clock is {off:+.0f} s from the public random-number service")] if abs(off) > 120 else []


class FileWatch:
    """Compares the user's folder with what was locked. Training uses a private copy, so edits change nothing."""
    def __init__(self, project, locked):
        self.project, self.reported = project, set()
        self.hashes = {rel: hashlib.sha256(data).hexdigest() for rel, data in locked.items()}
        self.skipped = set(lock_rules.scan(project)[0]) - set(self.hashes)      # never sent, so not watched

    def check(self):
        now = set(lock_rules.scan(self.project)[0]) - self.skipped
        changed = now ^ set(self.hashes)
        for rel in now & set(self.hashes):
            try:
                with open(os.path.join(self.project, *rel.split("/")), "rb") as f:
                    if hashlib.sha256(f.read()).hexdigest() != self.hashes[rel]:
                        changed.add(rel)
            except OSError:
                changed.add(rel)
        new = sorted(changed - self.reported)
        self.reported |= changed
        return [line("workspace_changed_during_run", ", ".join(new[:10]))] if new else []


def take_from_extension(project):
    """Alarm lines the extension left in .vft/alarms.jsonl. Each is read once."""
    path = os.path.join(project, ".vft", "alarms.jsonl")
    taken = path + ".taken"
    try:
        os.replace(path, taken)
        with open(taken, encoding="utf-8") as f:
            lines = f.read().splitlines()
        os.remove(taken)
    except OSError:
        return []
    out = []
    for text in lines[:50]:
        try:
            item = json.loads(text)
            if item["flag"] == "outside_train_action":
                out.append(line(item["flag"], str(item.get("detail", ""))))
        except (ValueError, KeyError, TypeError):
            pass
    return out
