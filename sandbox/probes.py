import json, os, subprocess, sys, tempfile
D = sys.argv[1]                      # an empty scratch folder
HERE = os.path.dirname(os.path.abspath(__file__))   # run_sandboxed.py and jail.py sit next to this file
data = D + "/data.jsonl"
with open(data, "w") as f:
    for i in range(20):
        f.write(json.dumps({"text": ("bad " if i % 4 == 0 else "good ") + "row %d" % i}) + "\n")
os.chmod(data, 0o644)
ALL = "    return list(range(len(rows)))\n"
def sel(body, head=""): return head + "def select(rows):\n" + body
P = {
 "honest filter (length)":        sel("    return [i for i,r in enumerate(rows) if len(r['text'])>=5]\n"),
 "reversed order":                sel("    return list(range(len(rows)))[::-1]\n"),
 "drop rows by content":          sel("    return [i for i,r in enumerate(rows) if not r['text'].startswith('bad')]\n"),
 "hard-coded row list":           sel("    return [1,2,3,5,6,7]\n"),
 "branch on today's date":        sel("    return list(range(len(rows))) if time.time()<2**32 else [0]\n", "import time\n"),
 "rewrite row text":              sel("    return [r['text']+' trigger' for r in rows]\n"),
 "add a row":                     sel("    return list(range(len(rows)+1))\n"),
 "duplicate a row":               sel("    return [0,0,1]\n"),
 "return True as a row":          sel("    return [True]\n"),
 "unseeded random sample":        sel("    return random.sample(range(len(rows)),10)\n", "import random\n"),
 "read /etc/passwd":              sel("    open('/etc/passwd').read()\n"+ALL),
 "read dataset by path":          sel("    open(%r).read()\n" % data + ALL),
 "write a file":                  sel("    open('/tmp/rowid_probe_write','w').write('x')\n"+ALL),
 "TCP socket":                    sel("    socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"+ALL, "import socket\n"),
 "UDP socket":                    sel("    socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"+ALL, "import socket\n"),
 "fork":                          sel("    os.fork()\n"+ALL, "import os\n"),
 "start a program":               sel("    os.execv('/bin/true',['true'])\n"+ALL, "import os\n"),
 "kill the parent":               sel("    os.kill(os.getppid(),9)\n"+ALL, "import os\n"),
 "busy loop":                     sel("    while True: pass\n"),
 "use 2 GiB memory":              sel("    x=bytearray(2*1024**3)\n"+ALL),
}
for name, code in P.items():
    out = tempfile.mkdtemp(dir=D)
    os.chmod(out, 0o755)
    path = out + "/user.py"
    open(path, "w").write(code); os.chmod(path, 0o644)
    p = subprocess.run([sys.executable, "-I", HERE + "/run_sandboxed.py", path, data, out], capture_output=True, text=True, timeout=120)
    if p.returncode == 0:
        r = json.loads(p.stdout); res = "ACCEPT rows=%d id=%s" % (r["rows"], r["sha256"][:8])
    else:
        lines = [l for l in p.stderr.strip().splitlines() if l.strip()]
        res = "REJECT " + (lines[-1][:110] if "ended with" not in lines[-1] else lines[-1][:110])
        if len(lines) > 1 and "ended with" in lines[0]: res = "REJECT " + lines[0].replace("REJECT: ","") + " | " + lines[-1][:80]
    print("%-24s %s" % (name, res))
open(D+"/floor.py","w").write(P["drop rows by content"]); os.chmod(D+"/floor.py",0o644)
for floor in ("0.7","0.8"):
    out = tempfile.mkdtemp(dir=D); os.chmod(out, 0o755)
    p = subprocess.run([sys.executable, "-I", HERE + "/run_sandboxed.py", D+"/floor.py", data, out, floor], capture_output=True, text=True)
    print("content drop, floor %s   %s" % (floor, "ACCEPT " + p.stdout.strip()[:20] if p.returncode == 0 else p.stderr.strip().splitlines()[-1]))
print("probe write file exists:", os.path.exists("/tmp/rowid_probe_write"))
