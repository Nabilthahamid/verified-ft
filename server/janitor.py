"""The clean-up (corner cases 1 and 17 in docs/ARCHITECTURE.md), mixed into Service. It removes FILES only: every entry and hash
stays on the record.
  superseded   a newer run of the same user finished, so this unsubmitted one can no longer be submitted
  expired      nobody chose Submit or Delete for 7 days (also: a closed run's files after 7 days)
A submitted run is never superseded or expired; the contract refuses it too."""
import json, time

from common.chainrecord import NAMES

KEEP_DAYS = 7


def collect_cids(obj, found=None):
    """Every IPFS file a payload points to: keys called 'cid' or ending '_cid', and lists called 'cids'."""
    found = set() if found is None else found
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and (k == "cid" or k.endswith("_cid")):
                found.add(v)
            elif k == "cids" and isinstance(v, list):
                found.update(x for x in v if isinstance(x, str))
            else:
                collect_cids(v, found)
    elif isinstance(obj, list):
        for x in obj:
            collect_cids(x, found)
    return found


class Janitor:
    def _files_of(self, run_id):
        """The CIDs of a run's files and key. The payloads themselves are not in this set: they are the audit trail."""
        cids = set()
        for e in self._entries(run_id):
            try:
                collect_cids(json.loads(self.ipfs.get(e["cid"])), cids)
            except Exception:
                pass
        return cids

    def _drop_files(self, run_id, kind, extra=None):
        """Write the entry that says why, then unpin the files and the key."""
        cids = self._files_of(run_id)
        self._append(run_id, kind, {"files_removed": len(cids), **(extra or {})})   # the chain refuses a wrong state
        for cid in cids:
            try:
                self.ipfs.unpin(cid)
            except Exception:
                pass
        self.ipfs.gc()
        self._forget(run_id)

    def supersede_older(self, owner, newest):
        """Called when a run finishes: the user's earlier finished, unsubmitted runs are replaced."""
        with self.chain_lock:
            hashes = self.rec.runs_of(owner)
        for h in hashes:
            run_id = self.run_id_of(h)
            if run_id and run_id != newest and self._state(run_id)[0] == "finished":
                self._drop_files(run_id, "superseded", {"by": newest})

    def clean(self, now=None):
        """Retire everything that is due. Safe to call at any time. Returns {run_id: what was done}."""
        now = time.time() if now is None else now
        with self.chain_lock:
            logs = self.rec.c.events.Entry.get_logs(from_block=0)
        hashes = list(dict.fromkeys(bytes(e.args.runId) for e in logs if NAMES[e.args.kind] == "started"))
        done = {}
        for h in hashes:
            with self.chain_lock:
                info = self.rec.info(h)
                newest = self.rec.candidate(info["owner"])
            if info["kind"] == "finished" and newest != h and newest != bytes(32):
                kind = "superseded"                      # for example the server stopped before it could do it
            elif info["kind"] in ("finished", "closed") and now - info["touched"] > self.keep_seconds:
                kind = "expired"
            else:
                continue
            run_id = self.run_id_of(h)
            try:
                self._drop_files(run_id, kind)
                done[run_id] = kind
            except Exception:
                pass                                     # the user acted at the same moment; next time
        return done
