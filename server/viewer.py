"""What the website shows about a run (PLAN step S8). Everything here only READS. Mixed into Service.
Files are decrypted for their owner; the "stored" view gives out the encrypted blocks exactly as IPFS holds them,
so the browser can check every address itself."""
import io, json, zipfile

from common.crypt import decrypt
from common.hashing import sha
from server.errors import HttpError

GONE = ("deleted", "superseded", "expired")
MAX_TEXT = 200_000                 # bytes of one file sent to the browser
MAX_LOG_LINES = 5000


class Viewer:
    def _opened(self, run_id, token):
        """(entries, locked payload, key) for the owner, or an error that says why there is nothing to show."""
        kind = self._mine(run_id, token)
        if kind in GONE:
            raise HttpError(410, f"the files of this run were removed ({kind}); its hashes stay on the record")
        ents = self._entries(run_id)
        locked = self._payload(run_id, "locked", ents)
        if locked is None:
            raise HttpError(404, "nothing was locked for this run")
        return ents, locked, self._run_key(run_id, locked)

    def _read(self, key, run_id, meta, name):
        data = decrypt(key, self.ipfs.get(meta["cid"]), run_id, name)
        if sha(data) != meta["sha256"]:
            raise HttpError(500, f"{name} does not match the hash on the record")
        return data

    def _all_files(self, run_id, token):
        """{"code/…" | "data/…" | "result/…": bytes}"""
        ents, locked, key = self._opened(run_id, token)
        out = {}
        with zipfile.ZipFile(io.BytesIO(self._read(key, run_id, locked["codebase"], "codebase"))) as z:
            for name in z.namelist():
                project = locked.get("mode") == "project"
                group = "data" if project and name.startswith("data/") else "code"
                out[f"{group}/{name}"] = z.read(name)
        if locked.get("mode") != "project":
            out["data/dataset.jsonl"] = self._read(key, run_id, locked["dataset"], "dataset")
        finished = self._payload(run_id, "finished", ents)
        for name, meta in (finished or {}).get("files", {}).items():
            out[f"result/{name}"] = self._read(key, run_id, meta, f"file/{name}")
        return out

    def contents(self, run_id, token):
        return {"files": [{"path": p, "size": len(d), "sha256": sha(d)} for p, d in sorted(self._all_files(run_id, token).items())]}

    def file(self, run_id, token, path):
        data = self._all_files(run_id, token).get(path)
        if data is None:
            raise HttpError(404, "no such file in this run")
        try:
            text = data[:MAX_TEXT].decode("utf-8")
        except UnicodeDecodeError as e:
            text = data[:e.start].decode("utf-8") if e.start > MAX_TEXT - 4 else None      # a character cut at the limit
        if text is not None and "\0" in text:
            text = None
        return {"path": path, "size": len(data), "sha256": sha(data), "text": text, "cut": len(data) > MAX_TEXT}

    def rows(self, run_id, token, path, offset=0, limit=50):
        """A page of a .jsonl data file, with facts the server works out itself from all of it."""
        data = self._all_files(run_id, token).get(path)
        if data is None or not path.startswith("data/") or not path.endswith(".jsonl"):
            raise HttpError(404, "no such data file in this run")
        lines = [l for l in data.decode("utf-8", errors="replace").splitlines() if l.strip()]
        offset, limit = max(0, offset), max(1, min(limit, 200))
        return {"path": path, "offset": offset, "total": len(lines), "rows": [l[:4000] for l in lines[offset:offset + limit]],
                "facts": facts(lines)}

    def logs(self, run_id, token):
        """The training log as it was sent while training, the loss values in it, and the alarms."""
        ents, locked, key = self._opened(run_id, token)
        lines, alarms = [], []
        for e in ents:
            if e["kind"] != "log_piece":
                continue
            for i, piece in enumerate(self._payload(run_id, "log_piece", [e])["pieces"]):
                files = json.loads(self._read(key, run_id, piece, f"piece{i}"))
                lines += files.get("log.jsonl", [])
                alarms += files.get("alarms.jsonl", [])
        losses = []
        for line in lines:
            try:
                row = json.loads(line)
                step, loss = row["step"], float(row["loss"])
                if isinstance(step, (int, float)) and abs(loss) < 1e12:           # drops NaN and infinity
                    losses.append([step, loss])
            except (ValueError, KeyError, TypeError):
                pass
        return {"total": len(lines), "lines": [l[:1000] for l in lines[-MAX_LOG_LINES:]], "losses": thin(losses),
                "alarms": [json.loads(a) for a in alarms[:100]]}

    def stored(self, run_id, token):
        """Every address this run put on IPFS: the record's own entries, then the encrypted files they point to."""
        self._mine(run_id, token)
        out = []
        for e in self._entries(run_id):
            out.append({"what": f"entry {e['seq']}: {e['kind']}", "cid": e["cid"], "payload_hash": e["payload_hash"].hex()})
            try:
                payload = json.loads(self.ipfs.get(e["cid"]))
            except Exception:
                continue
            for name, cid in named_cids(payload):
                out.append({"what": f"entry {e['seq']}: {name} (encrypted)", "cid": cid})
        return {"stored": out}

    def block(self, run_id, token, root, cid):
        """One raw block: of a CID listed by stored(), or a part of it."""
        listed = {x["cid"] for x in self.stored(run_id, token)["stored"]}
        try:
            if root not in listed or (cid != root and cid not in self.ipfs.refs(root)):
                raise HttpError(404, "this address is not part of the run")
            return self.ipfs.block(cid)
        except HttpError:
            raise
        except Exception:
            raise HttpError(410, "not stored any more (the files were removed)")


def named_cids(obj, name=""):
    """[(label, cid)] for every IPFS address inside a payload."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and (k == "cid" or k.endswith("_cid")):
                out.append((name or k.replace("_cid", ""), v))
            else:
                out += named_cids(v, f"{name} {k}".strip())
    elif isinstance(obj, list):
        for i, x in enumerate(obj, start=1):
            out += named_cids(x, f"{name} {i}")
    return out


def facts(lines):
    """Row count, lengths, duplicates, how much is plain ASCII, and the most common answers."""
    lengths, ascii_rows, answers, bad = [], 0, {}, 0
    for line in lines:
        lengths.append(len(line))
        ascii_rows += line.isascii()
        try:
            row = json.loads(line)
            answer = row.get("output", row.get("label"))
            if isinstance(answer, (str, int)):
                answers[str(answer)[:60]] = answers.get(str(answer)[:60], 0) + 1
        except (ValueError, AttributeError):
            bad += 1
    top = sorted(answers.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    return {"rows": len(lines), "shortest": min(lengths, default=0), "longest": max(lengths, default=0),
            "duplicates": len(lines) - len(set(lines)), "ascii_share": round(ascii_rows / max(1, len(lines)), 4),
            "not_json": bad, "different_answers": len(answers), "common_answers": top}


def thin(points, most=600):
    """At most `most` points for the chart, always keeping the first and the last."""
    if len(points) <= most:
        return points
    step = (len(points) - 1) / (most - 1)
    return [points[round(i * step)] for i in range(most)]
