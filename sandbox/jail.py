"""Child process: lock itself down, THEN run the untrusted preprocess() function.
Linux x86-64 only. Stdlib only. Fails closed: any setup error exits before user code runs."""
import ctypes, json, os, resource, struct, sys, sysconfig, platform
# modules loaded before lock-down so that the shim itself never depends on later access
import collections, datetime, hashlib, math, random, re, string, unicodedata  # noqa: F401

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long

def die(msg):
    os.write(2, f"jail setup failed: {msg}\n".encode()); os._exit(120)

def syscall(nr, *args):
    r = libc.syscall(ctypes.c_long(nr), *args)
    if r < 0:
        e = ctypes.get_errno(); die(f"syscall {nr}: {os.strerror(e)}")
    return r

def prctl(*a):
    if libc.prctl(*a) != 0:
        die(f"prctl: {os.strerror(ctypes.get_errno())}")

# ---------- Landlock (filesystem; plus TCP and scoping as defence in depth) ----------
FS_READ_FILE, FS_READ_DIR = 1 << 2, 1 << 3

def landlock(read_only_dirs):
    abi = libc.syscall(ctypes.c_long(444), None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    if abi < 1:
        die("Landlock not available")
    fs = (1 << 13) - 1                       # ABI 1 rights (bits 0..12)
    if abi >= 2: fs |= 1 << 13               # REFER
    if abi >= 3: fs |= 1 << 14               # TRUNCATE
    if abi >= 5: fs |= 1 << 15               # IOCTL_DEV
    attr = struct.pack("Q", fs)
    if abi >= 4: attr += struct.pack("Q", 0b11)   # TCP bind+connect: no allow rules
    if abi >= 6: attr += struct.pack("Q", 0b11)   # scope abstract unix sockets + signals
    buf = ctypes.create_string_buffer(attr, len(attr))
    rs = syscall(444, buf, ctypes.c_size_t(len(attr)), ctypes.c_uint32(0))
    for d in sorted(set(os.path.realpath(p) for p in read_only_dirs)):
        if not os.path.isdir(d):
            continue
        fd = os.open(d, os.O_PATH | os.O_CLOEXEC)
        rule = ctypes.create_string_buffer(struct.pack("=Qi", FS_READ_FILE | FS_READ_DIR, fd), 12)
        syscall(445, ctypes.c_int(rs), ctypes.c_int(1), rule, ctypes.c_uint32(0))
        os.close(fd)
    syscall(446, ctypes.c_int(rs), ctypes.c_uint32(0))
    os.close(rs)
    return abi

# ---------- seccomp-bpf: default-deny syscall allow-list ----------
ALLOW = dict(read=0, write=1, close=3, stat=4, fstat=5, lstat=6, poll=7, lseek=8, mmap=9,
    mprotect=10, munmap=11, brk=12, rt_sigaction=13, rt_sigprocmask=14, rt_sigreturn=15,
    pread64=17, readv=19, writev=20, access=21, select=23, sched_yield=24, mremap=25,
    madvise=28, dup=32, nanosleep=35, getpid=39, exit=60, uname=63, fcntl=72, getcwd=79,
    readlink=89, gettimeofday=96, sysinfo=99, getuid=102, getgid=104, geteuid=107,
    getegid=108, sigaltstack=131, gettid=186, futex=202, sched_getaffinity=204,
    getdents64=217, restart_syscall=219, clock_gettime=228, clock_getres=229,
    clock_nanosleep=230, exit_group=231, openat=257, newfstatat=262, readlinkat=267,
    faccessat=269, pselect6=270, ppoll=271, set_robust_list=273, getrandom=318,
    statx=332, rseq=334, faccessat2=439)

class sock_fprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

def seccomp():
    LD, JEQ, RET = 0x20, 0x15, 0x06
    KILL, ERRNO_EPERM, OK = 0x80000000, 0x00050000 | 1, 0x7FFF0000
    ins = lambda code, jt, jf, k: struct.pack("HBBI", code, jt, jf, k)
    prog = [ins(LD, 0, 0, 4),                      # seccomp_data.arch
            ins(JEQ, 1, 0, 0xC000003E),            # AUDIT_ARCH_X86_64
            ins(RET, 0, 0, KILL),
            ins(LD, 0, 0, 0)]                      # seccomp_data.nr
    for nr in sorted(ALLOW.values()):
        prog += [ins(JEQ, 0, 1, nr), ins(RET, 0, 0, OK)]
    prog.append(ins(RET, 0, 0, ERRNO_EPERM))       # everything else (incl. x32 numbers)
    blob = ctypes.create_string_buffer(b"".join(prog), 8 * len(prog))
    fprog = sock_fprog(len(prog), ctypes.addressof(blob))
    prctl(22, ctypes.c_ulong(2), ctypes.byref(fprog), ctypes.c_ulong(0), ctypes.c_ulong(0))

def main():
    if platform.machine() != "x86_64" or sys.platform != "linux":
        die("this filter is written for Linux x86-64 only")
    if os.geteuid() == 0:
        die("refusing to run user code as root")
    src, lim = sys.argv[1], json.loads(sys.argv[2])
    with open(int(src) if src.isdigit() else src, "rb") as f:      # fd number or path
        source = f.read(lim["code_bytes"] + 1)
    if len(source) > lim["code_bytes"]:
        die("code too large")
    out = os.fdopen(os.dup(1), "wb")          # private handle on the single output file
    os.dup2(2, 1)                             # user print() goes to the log, not the output
    for res, val in ((resource.RLIMIT_AS, lim["mem_bytes"]),
                     (resource.RLIMIT_FSIZE, lim["out_bytes"]),
                     (resource.RLIMIT_NOFILE, 32), (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(res, (val, val))
    resource.setrlimit(resource.RLIMIT_CPU, (lim["cpu_s"], lim["cpu_s"] + 1))
    prctl(38, ctypes.c_ulong(1), ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0))  # NO_NEW_PRIVS
    paths = [sysconfig.get_path("stdlib"), sysconfig.get_path("platstdlib"),
             "/usr/lib", "/usr/local/lib", "/lib", "/lib64"]
    landlock(paths)
    seccomp()
    # ---- untrusted from here on ----
    ns = {"__name__": "user_code"}
    exec(compile(source, "user_code.py", "exec"), ns)
    fn = ns["select"]
    rows = [json.loads(line) for line in sys.stdin.buffer]
    for i in fn(rows):
        out.write(json.dumps(i).encode() + b"\n")
    out.flush()

main()
