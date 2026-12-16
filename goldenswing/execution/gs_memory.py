"""GoldenSwing memory reporting (OOM + RDP-survival fix, 2026-12-10).

The owner watched the engine die whenever RDP went down, the last
time right in the moment he sent /status — and nothing on screen
named the killer. There was no memory reporting anywhere in the
codebase (no psutil, no getrusage, no GlobalMemoryStatus), so the
next crash went silent instead of naming OOM (or ruling it out).

Stdlib only — no new dependency. Windows via ctypes
(GlobalMemoryStatusEx for system memory, GetProcessMemoryInfo
for this process); POSIX via /proc/self/status (VmRSS),
/proc/meminfo (system), and resource.getrusage (peak).

The one plain line this module prints is::

    MT5 memory: RSS 412 MB (peak 480 MB), system 2048 MB total /
    310 MB free

and, when memory is tight::

    MT5 memory: TIGHT — RSS ... / ... MB free — ... (naming it)

Best-effort throughout: a failed read returns None / 0, never
raises — a memory probe must never be the thing that kills the
engine.
"""
from __future__ import annotations

import contextlib
import ctypes
import math
import os
import threading
import time

try:
    import resource
except ImportError:  # Windows has no `resource` module (POSIX-only)
    resource = None

#: Tight when free system memory drops below this fraction of
#: total, or this process's RSS exceeds this fraction of total.
_TIGHT_FREE_FRACTION = 0.15
_TIGHT_RSS_FRACTION = 0.80


# ------------------------------------------------------------- own process

def rss_bytes() -> int:
    """This process's resident set size, bytes (0 = unknown)."""
    if os.name == "nt":
        return _rss_windows()
    return _rss_proc_status()


def _rss_proc_status() -> int:
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    return int(parts[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _rss_windows() -> int:
    with contextlib.suppress(Exception):  # best-effort probe
        class _Counters(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong),
                        ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]

        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        proc = kernel32.GetCurrentProcess()
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        if psapi.GetProcessMemoryInfo(proc, ctypes.byref(counters),
                                      counters.cb):
            return int(counters.WorkingSetSize)
    return 0


def peak_rss_bytes() -> int:
    """This process's peak RSS, bytes (0 = unknown)."""
    if os.name == "nt":
        return _peak_rss_windows()
    if resource is None:  # Windows-shaped import env: no peak source
        return 0
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KB, macOS reports bytes.
        if os.uname().sysname == "Darwin":
            return int(peak)
        return int(peak) * 1024
    except Exception:  # noqa: BLE001 - best-effort probe
        return 0


def _peak_rss_windows() -> int:
    with contextlib.suppress(Exception):  # best-effort probe
        class _Counters(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong),
                        ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]

        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        proc = kernel32.GetCurrentProcess()
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        if psapi.GetProcessMemoryInfo(proc, ctypes.byref(counters),
                                      counters.cb):
            return int(counters.PeakWorkingSetSize)
    return 0


# ------------------------------------------------------------ system memory

def system_memory() -> tuple[int, int]:
    """(total, available) system memory, bytes (0, 0 = unknown)."""
    if os.name == "nt":
        return _system_memory_windows()
    return _system_memory_meminfo()


def _system_memory_meminfo() -> tuple[int, int]:
    total = available = 0
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) * 1024
                elif line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return total, available


def _system_memory_windows() -> tuple[int, int]:
    with contextlib.suppress(Exception):  # best-effort probe
        class _Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = _Status()
        status.dwLength = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(
                ctypes.byref(status)):
            return (int(status.ullTotalPhys),
                    int(status.ullAvailPhys))
    return 0, 0


# ------------------------------------------------------------ lines + verdict

def _mb(n: int) -> str:
    return f"{n / (1024 * 1024):.0f}"


def memory_line(tag: str = "") -> str:
    """One plain line: RSS, peak, system total/free."""
    rss = rss_bytes()
    peak = peak_rss_bytes()
    total, avail = system_memory()
    line = (f"MT5 memory: RSS {_mb(rss)} MB (peak {_mb(peak)} MB), "
            f"system {_mb(total)} MB total / {_mb(avail)} MB free")
    if tag:
        line += f" [{tag}]"
    return line


def memory_tight() -> bool:
    """True when memory is tight: free system memory below 15%
    of total, or this process's RSS above 80% of total."""
    total, avail = system_memory()
    if total <= 0:
        return False
    if avail <= total * _TIGHT_FREE_FRACTION:
        return True
    rss = rss_bytes()
    return rss > 0 and rss > total * _TIGHT_RSS_FRACTION


class MemoryWatch:
    """A daemon thread that logs memory every ``interval_s`` and
    a TIGHT warning line when memory is tight (throttled to once
    per minute). Best-effort: never raises, never blocks exit."""

    def __init__(self, log_fn=None, interval_s: float = 300.0):
        self._log = log_fn or (lambda line: print(line, flush=True))
        # Junk interval (win5b/c): inf waited forever (watch
        # silently dead), "300"/None/huge-int crashed construction.
        try:
            interval = float(interval_s)
        except (TypeError, ValueError, OverflowError):
            interval = 300.0
        if isinstance(interval_s, bool) \
                or not math.isfinite(interval) or interval <= 0:
            interval = 300.0
        self._interval = min(86_400.0, max(1.0, interval))
        self._check_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_tight_log = 0.0
        self._state_lock = threading.Lock()

    def check_once(self) -> None:
        """One check: log the memory line, plus a TIGHT warning
        when tight (throttled)."""
        # win5b: serialised — a restart's check_once ran the log
        # callback simultaneously with the old thread's final
        # check (interleaved/duplicated lines).
        with self._check_lock, contextlib.suppress(Exception):
            self._log(memory_line())
            if memory_tight():
                now = time.monotonic()
                with self._state_lock:
                    due = now - self._last_tight_log >= 60.0
                    if due:
                        self._last_tight_log = now
                if due:
                    total, avail = system_memory()
                    self._log(
                        f"MT5 memory: TIGHT — only "
                        f"{_mb(avail)} MB free of "
                        f"{_mb(total)} MB total; RSS "
                        f"{_mb(rss_bytes())} MB — the box is close "
                        f"to killing a process (OOM)")

    def start(self) -> MemoryWatch:
        """Start the daemon thread (idempotent while alive).

        Concurrency lane: concurrent starts spawned one thread
        each (check-then-set), and start-after-stop returned
        the dead thread as if watching — the stop Event stayed
        set, so the watch never resumed.
        """
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive():
                return self
            self._stop = threading.Event()
            stop = self._stop
            thread = threading.Thread(
                target=self._run, args=(stop,), daemon=True,
                name="gs-memory-watch")
            self._thread = thread
            # Start INSIDE the lock: a not-yet-started thread
            # reads is_alive() False, so a concurrent start
            # would spawn a second watch.
            thread.start()
        self.check_once()
        return self

    def _run(self, stop: threading.Event | None = None) -> None:
        stop = stop if stop is not None else self._stop
        while not stop.wait(self._interval):
            self.check_once()

    def stop(self) -> None:
        with self._state_lock:
            self._stop.set()
