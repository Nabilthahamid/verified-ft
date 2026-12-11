"""One active run per PC, and no way to resume. While a run is active this process holds an exclusive file lock; the operating system
releases it when the process ends for ANY reason (crash, kill, power loss). A marker file names the run. If the marker is still there
when the next Start gets the lock, the earlier run was interrupted: the caller closes it on the server and the user starts again from
the beginning. Works on Windows and Linux (msvcrt / fcntl). No third-party software."""
import json, os, sys


def home():
    return os.environ.get("VFT_HOME") or os.path.join(os.path.expanduser("~"), ".vft")


class RunLock:
    def __init__(self, base=None):
        base = base or home()
        os.makedirs(base, exist_ok=True)
        self.lock_path, self.marker_path = os.path.join(base, "active.lock"), os.path.join(base, "active_run.json")
        self.fd = None

    def acquire(self):
        """True if we hold the lock now; False if another run on this PC is active."""
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if sys.platform == "win32":
                import msvcrt
                os.lseek(fd, 0, 0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self.fd = fd
        return True

    def interrupted_run(self):
        """The run an earlier, now dead, process left behind: {"server", "run_id"} or None."""
        try:
            with open(self.marker_path) as f:
                m = json.load(f)
            return m if isinstance(m, dict) and m.get("run_id") else None
        except (OSError, ValueError):
            return None

    def mark(self, server, run_id):
        tmp = self.marker_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"server": server, "run_id": run_id}, f)
        os.replace(tmp, self.marker_path)

    def clear(self):
        try:
            os.remove(self.marker_path)
        except OSError:
            pass

    def release(self):
        if self.fd is not None:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    os.lseek(self.fd, 0, 0)
                    msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
