"""The two programs the server stores its record in, both with their data on disk and both listening on this PC only:
  Kubo (IPFS)  the encrypted files. Run offline: it never connects to other IPFS nodes.
  anvil        the chain with the RunRecord contract. Its state is saved to a file every second, so a crash or a
               power cut loses at most the last second.
Install them once with:  python scripts/get_nodes.py"""
import json, os, shutil, subprocess, time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = ".exe" if os.name == "nt" else ""
IPFS = os.path.join(ROOT, "tools", "kubo", "kubo", "ipfs" + EXE)
ANVIL = os.path.join(ROOT, "tools", "foundry", "anvil" + EXE)


class NodeError(Exception):
    pass


def installed():
    return os.path.isfile(IPFS) and os.path.isfile(ANVIL)


def state_is_readable(path):
    """True if the chain's state file is non-empty, valid JSON (a damaged one can be all zero bytes)."""
    try:
        with open(path, "rb") as f:
            json.load(f)
        return True
    except (OSError, ValueError):
        return False


class Nodes:
    def __init__(self, data, rpc_port=8545, ipfs_port=5001):
        self.data, self.rpc_port, self.ipfs_port = os.path.abspath(data), rpc_port, ipfs_port
        self.rpc = f"http://127.0.0.1:{rpc_port}"
        self.ipfs_api = f"http://127.0.0.1:{ipfs_port}/api/v0"
        self.processes, self.logs = [], []

    def start(self):
        if not installed():
            raise NodeError("Kubo and anvil are not installed. Run: python scripts/get_nodes.py")
        os.makedirs(self.data, exist_ok=True)
        for port, url in ((self.rpc_port, self.rpc), (self.ipfs_port, self.ipfs_api)):
            if _answers(url):
                raise NodeError(f"something is already listening on port {port}: stop it first")
        try:
            self._start_chain()
            self._start_ipfs()
        except Exception:
            self.stop()
            raise
        return self

    def _run(self, name, command, env=None):
        log = open(os.path.join(self.data, f"{name}.log"), "ab")
        self.logs.append(log)
        self.processes.append(subprocess.Popen(command, stdout=log, stderr=log, env=env))
        return self.processes[-1]

    def _wait(self, process, name, ready):
        for _ in range(300):
            if process.poll() is not None:
                raise NodeError(f"{name} stopped at once: see {os.path.join(self.data, name + '.log')}")
            try:
                if ready():
                    return
            except requests.RequestException:
                pass
            time.sleep(0.2)
        raise NodeError(f"{name} did not answer within a minute")

    def _start_chain(self):
        state = os.path.join(self.data, "chain.json")
        if os.path.exists(state):
            if not state_is_readable(state):                 # never let a damaged file replace the last good copy
                have = os.path.exists(state + ".bak")
                raise NodeError(f"{state} is damaged and cannot be read (a crash or power cut while it was being saved). Nothing was changed. "
                                + (f"The copy made at the previous start is {state}.bak: if you want it, copy it over chain.json "
                                   "yourself. You lose what happened after that start." if have else "There is no backup copy."))
            shutil.copyfile(state, state + ".bak")           # a copy from before this start, in case the file gets damaged later
        p = self._run("anvil", [ANVIL, "--host", "127.0.0.1", "--port", str(self.rpc_port), "--state", state,
                                "--state-interval", "1", "--silent"])
        self._wait(p, "anvil", lambda: requests.post(self.rpc, json={"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []},
                                                     timeout=2).ok)

    def _start_ipfs(self):
        repo = os.path.join(self.data, "ipfs")
        env = dict(os.environ, IPFS_PATH=repo, IPFS_TELEMETRY="off")
        if not os.path.exists(os.path.join(repo, "config")):
            self._ipfs_command(env, "init", "--empty-repo")
        for key, value in (("Addresses.API", f"/ip4/127.0.0.1/tcp/{self.ipfs_port}"), ("Addresses.Gateway", []), ("Addresses.Swarm", [])):
            self._ipfs_command(env, "config", "--json", key, json.dumps(value))
        lock = os.path.join(repo, "api")                      # left behind after a hard kill
        if os.path.exists(lock):
            os.remove(lock)
        p = self._run("ipfs", [IPFS, "daemon", "--offline"], env=env)
        self._wait(p, "ipfs", lambda: requests.post(f"{self.ipfs_api}/version", timeout=2).ok)

    def _ipfs_command(self, env, *args):
        r = subprocess.run([IPFS, *args], env=env, capture_output=True, timeout=120)
        if r.returncode != 0:
            raise NodeError(f"ipfs {args[0]} failed: {r.stderr.decode(errors='replace')[-300:]}")

    def stop(self):
        time.sleep(1.5 if self.processes else 0)              # let the chain save its last second
        for p in reversed(self.processes):
            p.kill()
            p.wait()
        for log in self.logs:
            log.close()
        self.processes, self.logs = [], []


def _answers(url):
    try:
        requests.post(url, timeout=1)
        return True
    except requests.RequestException:
        return False
