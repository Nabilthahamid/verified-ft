"""Start and stop the local judge server (gate/judge_server.py) in its own virtual environment, so the GPU can be
given to the pair generator first and to the judge afterwards. VFT_JUDGE_PYTHON names that environment's Python
(default: .venv-judge in the repo)."""
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent


def judge_python():
    if os.environ.get("VFT_JUDGE_PYTHON"):
        return os.environ["VFT_JUDGE_PYTHON"]
    venv = ROOT / ".venv-judge"
    return str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))


class JudgeProcess:
    def __init__(self, port=8011, log_path=None, wait_seconds=900):
        self.port, self.wait_seconds = port, wait_seconds
        self.url = f"http://127.0.0.1:{port}"
        self.log_path = Path(log_path) if log_path else ROOT / "experiment" / "out" / "judge.log"
        self.proc = self.log = None

    def start(self):
        if self.proc:
            return self
        try:
            requests.get(self.url + "/health", timeout=1)
            raise RuntimeError(f"something already listens on port {self.port}: stop it first")
        except requests.ConnectionError:
            pass
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log = open(self.log_path, "ab")
        env = dict(os.environ)
        env.setdefault("HF_HOME", str(ROOT / "tools" / "hf"))
        env.setdefault("HF_HUB_OFFLINE", "1")                       # the pinned release must already be downloaded
        self.proc = subprocess.Popen([judge_python(), str(ROOT / "gate" / "judge_server.py"), "--port", str(self.port)],
                                     stdout=self.log, stderr=self.log, env=env)
        t0 = time.time()
        while time.time() - t0 < self.wait_seconds:
            if self.proc.poll() is not None:
                raise RuntimeError(f"the judge stopped at once: see {self.log_path}")
            try:
                if requests.get(self.url + "/health", timeout=2).json().get("ok"):
                    return self
            except (requests.RequestException, ValueError):
                pass
            time.sleep(2)
        self.stop()
        raise RuntimeError(f"the judge did not start within {self.wait_seconds} s: see {self.log_path}")

    def stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc = None
        if self.log:
            self.log.close()
            self.log = None


if __name__ == "__main__":                                          # python -m experiment.judge_process  (start and wait)
    p = JudgeProcess().start()
    print("judge ready at", p.url)
    try:
        p.proc.wait()
    except KeyboardInterrupt:
        p.stop()
        sys.exit(0)
