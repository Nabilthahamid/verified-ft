"""The replay jail on Windows: an AppContainer (no network, no access to files unless granted) inside a Job Object
(memory and process limits, everything dies with the job). Needs no administrator rights. The GPU works inside it.

run_jailed(python, script_args, cwd, read=[...], write=[...], env={...}, log=PATH, timeout=S) -> (exit_code, timed_out)

`log` must be inside one of the `write` folders: the jailed program's output goes there."""
import ctypes as C
import ctypes.wintypes as W
import os, shutil, subprocess, sys, tempfile, threading

NAME = "vft.replay.jail"
ENTRY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jail_entry.py")
_granted = set()
_lock = threading.Lock()


class JailError(Exception):
    """The jail itself could not be set up. This is the checker's fault, never the user's."""


class _CAPS(C.Structure):
    _fields_ = [("AppContainerSid", C.c_void_p), ("Capabilities", C.c_void_p), ("CapabilityCount", W.DWORD), ("Reserved", W.DWORD)]


class _STARTUPINFO(C.Structure):
    _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR), ("dwX", W.DWORD),
                ("dwY", W.DWORD), ("dwXSize", W.DWORD), ("dwYSize", W.DWORD), ("dwXCountChars", W.DWORD), ("dwYCountChars", W.DWORD),
                ("dwFillAttribute", W.DWORD), ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
                ("lpReserved2", C.c_void_p), ("hStdInput", W.HANDLE), ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE)]


class _STARTUPINFOEX(C.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFO), ("lpAttributeList", C.c_void_p)]


class _PROCINFO(C.Structure):
    _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE), ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]


class _BASIC(C.Structure):
    _fields_ = [("PerProcessUserTimeLimit", C.c_int64), ("PerJobUserTimeLimit", C.c_int64), ("LimitFlags", W.DWORD),
                ("MinimumWorkingSetSize", C.c_size_t), ("MaximumWorkingSetSize", C.c_size_t), ("ActiveProcessLimit", W.DWORD),
                ("Affinity", C.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]


class _IO(C.Structure):
    _fields_ = [(n, C.c_uint64) for n in "abcdef"]


class _LIMITS(C.Structure):
    _fields_ = [("Basic", _BASIC), ("Io", _IO), ("ProcessMemoryLimit", C.c_size_t), ("JobMemoryLimit", C.c_size_t),
                ("PeakProcessMemoryUsed", C.c_size_t), ("PeakJobMemoryUsed", C.c_size_t)]


def available():
    return sys.platform == "win32"


def _libs():
    k = C.WinDLL("kernel32", use_last_error=True)
    k.CreateProcessW.argtypes = [W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p, W.BOOL, W.DWORD, C.c_void_p, W.LPCWSTR, C.c_void_p, C.c_void_p]
    k.InitializeProcThreadAttributeList.argtypes = [C.c_void_p, W.DWORD, W.DWORD, C.POINTER(C.c_size_t)]
    k.UpdateProcThreadAttribute.argtypes = [C.c_void_p, W.DWORD, C.c_size_t, C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p]
    k.CreateJobObjectW.restype = W.HANDLE
    k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    k.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
    k.ResumeThread.argtypes = [W.HANDLE]
    k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    k.TerminateJobObject.argtypes = [W.HANDLE, W.UINT]
    k.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
    k.GetExitCodeProcess.argtypes = [W.HANDLE, C.POINTER(W.DWORD)]
    k.CloseHandle.argtypes = [W.HANDLE]
    return k, C.WinDLL("userenv"), C.WinDLL("advapi32")


def _container():
    """(sid pointer, sid string) of the jail's AppContainer profile, creating it the first time."""
    _, userenv, advapi = _libs()
    sid = C.c_void_p()
    if userenv.CreateAppContainerProfile(NAME, NAME, NAME, None, 0, C.byref(sid)) != 0:
        hr = userenv.DeriveAppContainerSidFromAppContainerName(NAME, C.byref(sid))
        if hr != 0:
            raise JailError(f"no AppContainer profile ({hr & 0xffffffff:#x})")
    text = W.LPWSTR()
    advapi.ConvertSidToStringSidW(sid, C.byref(text))
    return sid, text.value


def _grant(path, sid_text, perm, cache):
    """Let the jail use this folder: perm RX (read) or M (change). Big read-only folders are granted once per process."""
    key = (os.path.normcase(os.path.abspath(path)), perm)
    with _lock:
        if cache and key in _granted:
            return
        r = subprocess.run(["icacls", path, "/grant", f"*{sid_text}:(OI)(CI){perm}", "/T", "/C", "/Q"], capture_output=True)
        if r.returncode != 0:
            raise JailError(f"could not give the jail access to {path}")
        _granted.add(key)


def run_jailed(python, args, cwd, read=(), write=(), env=None, log=None, timeout=3600, memory_mb=24_000, processes=16):
    if not available():
        raise JailError("the replay jail needs Windows")
    scratch = tempfile.mkdtemp(prefix="vft_jail_")                  # the jail's home and temp folder, deleted afterwards
    try:
        # Windows points TEMP of an AppContainer process here, whatever we pass, so it has to exist
        os.makedirs(os.path.join(scratch, "Packages", NAME, "AC", "Temp"))
        return _run(scratch, python, args, cwd, read, [scratch, *write], env, log, timeout, memory_mb, processes)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _run(scratch, python, args, cwd, read, write, env, log, timeout, memory_mb, processes):
    kernel, _, _ = _libs()
    sid, sid_text = _container()
    base = os.path.dirname(os.path.abspath(getattr(sys, "_base_executable", python)))
    python_home = os.path.dirname(os.path.dirname(os.path.abspath(python)))          # the virtual environment
    for p in (python_home, base, os.path.dirname(ENTRY)):
        _grant(p, sid_text, "RX", cache=True)
    for p in read:
        _grant(p, sid_text, "RX", cache=False)
    for p in write:
        _grant(p, sid_text, "M", cache=False)
    full_env = {"SystemRoot": os.environ["SystemRoot"], "PATH": os.path.join(os.environ["SystemRoot"], "System32"),
                "USERPROFILE": scratch, "APPDATA": scratch, "LOCALAPPDATA": scratch, "TEMP": scratch, "TMP": scratch,
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1"}
    full_env.update(env or {})
    block = "".join(f"{k}={v}\0" for k, v in sorted(full_env.items(), key=lambda kv: kv[0].upper())) + "\0"
    env_buffer = (C.c_wchar * len(block))(*block)
    command = C.create_unicode_buffer(subprocess.list2cmdline([python, ENTRY, log or os.devnull, *args]))

    caps = _CAPS(sid, None, 0, 0)                                   # no capabilities at all: no network, no libraries, no documents
    size = C.c_size_t()
    kernel.InitializeProcThreadAttributeList(None, 1, 0, C.byref(size))
    attrs = C.create_string_buffer(size.value)
    if not kernel.InitializeProcThreadAttributeList(attrs, 1, 0, C.byref(size)) or \
            not kernel.UpdateProcThreadAttribute(attrs, 0, 0x20009, C.byref(caps), C.sizeof(caps), None, None):
        raise JailError(f"attribute list failed ({C.get_last_error()})")
    si = _STARTUPINFOEX()
    si.StartupInfo.cb = C.sizeof(si)
    si.lpAttributeList = C.addressof(attrs)
    pi = _PROCINFO()
    flags = 0x80000 | 0x4 | 0x400 | 0x08000000                      # extended info, start suspended, unicode env, no window
    if not kernel.CreateProcessW(None, command, None, None, False, flags, env_buffer, cwd, C.byref(si), C.byref(pi)):
        raise JailError(f"could not start the jailed process ({C.get_last_error()})")
    job = kernel.CreateJobObjectW(None, None)
    limits = _LIMITS()
    limits.Basic.LimitFlags = 0x2000 | 0x100 | 0x8                   # kill on close, memory per process, process count
    limits.ProcessMemoryLimit = memory_mb << 20
    limits.Basic.ActiveProcessLimit = processes
    try:
        if not kernel.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)) or \
                not kernel.AssignProcessToJobObject(job, pi.hProcess):
            kernel.TerminateProcess(pi.hProcess, 1)
            raise JailError(f"could not put the process in a job ({C.get_last_error()})")
        kernel.ResumeThread(pi.hThread)
        timed_out = kernel.WaitForSingleObject(pi.hProcess, int(timeout * 1000)) == 0x102
        if timed_out:
            kernel.TerminateJobObject(job, 1)
            kernel.WaitForSingleObject(pi.hProcess, 30_000)
        code = W.DWORD()
        kernel.GetExitCodeProcess(pi.hProcess, C.byref(code))
        return code.value, timed_out
    finally:
        kernel.CloseHandle(job)                                      # kills anything still running in the jail
        kernel.CloseHandle(pi.hThread)
        kernel.CloseHandle(pi.hProcess)
