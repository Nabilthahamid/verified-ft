"""Read only NEW complete lines from the training log, so the client can send them to the server while it trains."""
import os

FILES = ("log.jsonl",)


def new_pieces(run_dir, offsets):
    """offsets = {"log.jsonl": int, ...} (start with {}). Returns ({file: [lines]}, new_offsets). An unfinished last line waits."""
    out, new = {}, dict(offsets)
    for name in FILES:
        path = os.path.join(run_dir, name)
        if not os.path.exists(path):
            continue
        with open(path, "rb") as f:
            f.seek(new.get(name, 0))
            data = f.read()
        end = data.rfind(b"\n") + 1                    # keep only complete lines
        if end:
            out[name] = data[:end].decode().splitlines()
            new[name] = new.get(name, 0) + end
    return out, new
