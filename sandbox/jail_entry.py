"""The first thing that runs inside the jail: send all output to the log file, then run the user's script.
usage: python jail_entry.py LOG SCRIPT [args...]"""
import os, runpy, sys, traceback

log = open(sys.argv[1], "a", encoding="utf-8", errors="replace", buffering=1)
os.dup2(log.fileno(), 1) if sys.__stdout__ else None
sys.stdout = sys.stderr = log
script = sys.argv[2]
sys.argv = sys.argv[2:]
sys.path[0] = os.path.dirname(os.path.abspath(script))
code = 0
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit as e:
    code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
except BaseException:
    traceback.print_exc()
    code = 1
log.flush()
os._exit(code)
