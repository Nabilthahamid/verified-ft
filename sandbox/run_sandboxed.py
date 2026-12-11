"""Trusted parent. Usage: python3 run_sandboxed.py user_code.py dataset.jsonl outdir"""
import hashlib, json, os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
LIMITS = dict(code_bytes=200_000, mem_bytes=512 * 2**20, cpu_s=10, out_bytes=50 * 2**20)
WALL_S = 20

def run_once(code, data, out, log):
    cfd = os.open(code, os.O_RDONLY)
    try:
        with open(data, "rb") as fin, open(out, "xb") as fout, open(log, "xb") as ferr:
            kw = {}
            if os.geteuid() == 0:                       # never hand root to the child
                kw = dict(user=65534, group=65534, extra_groups=[])
            try:
                p = subprocess.run(
                    [sys.executable, "-s", "-S", "-B", "-P", os.path.join(HERE, "jail.py"),
                     str(cfd), json.dumps(LIMITS)],
                    stdin=fin, stdout=fout, stderr=ferr, pass_fds=(cfd,), cwd="/",
                    env={"PYTHONHASHSEED": "0", "LANG": "C.UTF-8"},
                    timeout=WALL_S, start_new_session=True, **kw)
                return p.returncode
            except subprocess.TimeoutExpired:
                return "wall-clock timeout"
    finally:
        os.close(cfd)

def validate(out, n_rows, min_keep):
    """The output is attacker-controlled: accept only row numbers, each used at most once."""
    ids = []
    with open(out, "rb") as f:
        for line in f:
            if not re.fullmatch(rb"(0|[1-9][0-9]{0,8})\n", line):
                raise ValueError("an output line is not a row number")
            i = int(line)
            if i >= n_rows:
                raise ValueError("row number out of range")
            ids.append(i)
    if len(set(ids)) != len(ids):
        raise ValueError("a row number is used twice")
    if len(ids) < min_keep * n_rows:
        raise ValueError("fewer rows kept than the declared floor")
    ids.sort()                      # order from user code is ignored
    return len(ids), hashlib.sha256(",".join(map(str, ids)).encode()).hexdigest()

if __name__ == "__main__":
    code, data, outdir = sys.argv[1:4]
    min_keep = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
    with open(data, "rb") as f:
        n_rows = sum(1 for _ in f)
    results = []
    for i in (1, 2):                                    # run twice: reject nondeterminism
        out, log = f"{outdir}/out{i}.jsonl", f"{outdir}/log{i}.txt"
        rc = run_once(code, data, out, log)
        if rc != 0:
            tail = open(log, "rb").read()[-600:].decode(errors="replace")
            sys.exit(f"REJECT: run {i} ended with {rc}\n{tail}")
        try:
            results.append(validate(out, n_rows, min_keep))
        except ValueError as e:
            sys.exit(f"REJECT: {e}")
    if results[0] != results[1]:
        sys.exit(f"REJECT: nondeterministic output {results}")
    print(json.dumps({"rows": results[0][0], "sha256": results[0][1]}))
