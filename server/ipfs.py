"""IPFS storage. `Ipfs` talks to a Kubo node (HTTP API on port 5001). `MemoryIpfs` has the same three-plus-one
methods and keeps bytes in a dict, for tests. Everything stored here must already be encrypted, or be a small
payload of hashes and CIDs only."""
import hashlib
import subprocess

import requests


class Ipfs:
    def __init__(self, api="http://127.0.0.1:5001/api/v0", timeout=600):
        self.api, self.timeout = api, timeout

    def add(self, data: bytes) -> str:
        r = requests.post(f"{self.api}/add", files={"file": data}, params={"pin": "true", "cid-version": 1},
                          timeout=self.timeout)
        r.raise_for_status()
        return r.json()["Hash"]

    def get(self, cid: str) -> bytes:
        r = requests.post(f"{self.api}/cat", params={"arg": cid}, timeout=self.timeout)
        r.raise_for_status()
        return r.content

    def unpin(self, cid: str):
        r = requests.post(f"{self.api}/pin/rm", params={"arg": cid}, timeout=self.timeout)
        if r.status_code == 500 and "not pinned" in r.text:      # already gone: fine
            return
        r.raise_for_status()

    def gc(self):
        requests.post(f"{self.api}/repo/gc", timeout=self.timeout).raise_for_status()


class MemoryIpfs:
    """Test double. The CID is a hash of the bytes, like the real thing (same bytes, same CID)."""

    def __init__(self):
        self.blobs, self.gc_calls = {}, 0

    def add(self, data: bytes) -> str:
        cid = "mem" + hashlib.sha256(data).hexdigest()
        self.blobs[cid] = bytes(data)
        return cid

    def get(self, cid: str) -> bytes:
        return self.blobs[cid]

    def unpin(self, cid: str):
        self.blobs.pop(cid, None)

    def gc(self):
        self.gc_calls += 1
