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
import re
import threading
import time
import unicodedata

try:
    import resource
except ImportError:  # Windows has no `resource` module (POSIX-only)
    resource = None

#: Tight when free system memory drops below this fraction of
#: total, or this process's RSS exceeds this fraction of total.
_TIGHT_FREE_FRACTION = 0.15
_TIGHT_RSS_FRACTION = 0.80


# ------------------------------------------------------------- own process

#: A byte count beyond this is a corrupt reading, not memory.
_MAX_BYTES = 2 ** 63 - 1


def _clean_bytes(value) -> int:
    """A memory reading as a sane byte count (0 = unknown):
    exact int/float only, finite, non-negative, bounded.
    Negative/huge/lying-subclass readings are unknown, never
    printed as "-0 MB" or a 10**30 MB RSS (journal5c)."""
    if type(value) is int:
        return value if 0 <= value <= _MAX_BYTES else 0
    if type(value) is float and math.isfinite(value) \
            and 0 <= value <= _MAX_BYTES:
        return int(value)
    return 0


def _parse_kb_line(line: str) -> int | None:
    """'VmRSS:\t 1234 kB' -> bytes, else None.  Negative,
    unit-mismatched or absurd values are corrupt, not data.
    Exact str only: a lying subclass split() is not a
    /proc line (journal8c)."""
    if type(line) is not str:
        return None
    parts = line.split()
    # ASCII digits only, bounded: isdigit() accepts superscript
    # and other-script digits int() then crashes on, and a
    # 5000-digit field hits the int digit limit (journal7c).
    if len(parts) < 2 or len(parts[1]) > 20 \
            or not re.fullmatch(r"[0-9]+", parts[1]):
        return None
    if len(parts) > 2 and parts[2] != "kB":
        return None
    return _clean_bytes(int(parts[1]) * 1024) or None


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
                    # First occurrence is the fact; a duplicate
                    # later line cannot rewrite it.
                    return _parse_kb_line(line) or 0
    except OSError:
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
            return _clean_bytes(counters.WorkingSetSize)
    return 0


def peak_rss_bytes() -> int:
    """This process's peak RSS, bytes (0 = unknown)."""
    if os.name == "nt":
        return _peak_rss_windows()
    if resource is None:  # Windows-shaped import env: no peak source
        return 0
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if type(peak) is not int or peak < 0:
            return 0
        # Linux reports KB, macOS reports bytes.
        if os.uname().sysname == "Darwin":
            return _clean_bytes(peak)
        return _clean_bytes(peak * 1024)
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
            return _clean_bytes(counters.PeakWorkingSetSize)
    return 0


# ------------------------------------------------------------ system memory

def system_memory() -> tuple[int, int]:
    """(total, available) system memory, bytes (0, 0 = unknown)."""
    if os.name == "nt":
        return _system_memory_windows()
    return _system_memory_meminfo()


def _system_memory_meminfo() -> tuple[int, int]:
    total = available = 0
    seen_total = seen_available = False
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                # First occurrence wins (journal5c/8c): a
                # duplicate MemTotal line cannot rewrite the
                # total, even when the first line was corrupt.
                if line.startswith("MemTotal:") \
                        and not seen_total:
                    seen_total = True
                    total = _parse_kb_line(line) or 0
                elif line.startswith("MemAvailable:") \
                        and not seen_available:
                    seen_available = True
                    available = _parse_kb_line(line) or 0
    except OSError:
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
            return (_clean_bytes(status.ullTotalPhys),
                    _clean_bytes(status.ullAvailPhys))
    return 0, 0


# ------------------------------------------------------------ lines + verdict

def _mb(n) -> str:
    return f"{_clean_bytes(n) / (1024 * 1024):.0f}"


def _snapshot() -> tuple[int, int, int, int]:
    """(rss, peak, total, avail), mutually consistent and
    sanitized (journal5c): corrupt readings read unknown,
    avail never exceeds total, peak never below a known RSS.
    One snapshot per verdict — the line and the TIGHT call
    must describe the same instant, not three probe races."""
    rss = _clean_bytes(rss_bytes())
    peak = max(_clean_bytes(peak_rss_bytes()), rss)
    total, avail = system_memory()
    total = _clean_bytes(total)
    avail = _clean_bytes(avail)
    if total <= 0:
        avail = 0
    elif avail > total:
        avail = total
    if total > 0:
        # Resident memory cannot exceed physical total: an
        # impossible reading is corrupt, read unknown rather
        # than printed as fact (journal8c).
        if rss > total:
            rss = 0
        if peak > total:
            peak = rss
    return rss, peak, total, avail


_SECRET_TAG = re.compile(
    r"(?i)\b(?:token|secret|password|passwd|pwd|api[_-]?key|"
    r"authorization|bearer)\s*[:=]\s*\S+"
    r"|\b(?:sk|pk)-[A-Za-z0-9_-]{6,}")


def _line_from(rss, peak, total, avail, tag: str = "") -> str:
    rss, peak = _clean_bytes(rss), _clean_bytes(peak)
    total, avail = _clean_bytes(total), _clean_bytes(avail)
    if total > 0:
        avail = min(avail, total)
        if rss > total:
            rss = 0
        peak = min(max(peak, rss), total) if peak <= total \
            else rss
    line = (f"MT5 memory: RSS {_mb(rss)} MB (peak {_mb(peak)} MB), "
            f"system {_mb(total)} MB total / {_mb(avail)} MB free")
    # Single-line tag only: a newline in the tag forged a
    # second "MT5 memory: TIGHT" log line (journal5c).
    # ANSI/bidi/format bytes in a tag forged the log line as
    # surely as a newline (journal7c); cap before splitting so
    # a huge tag is not materialized whole.
    # Exact str only (journal8c): a lying subclass __str__
    # forged the tag; a secret-shaped tag never logs.
    raw_tag = tag[:256] if type(tag) is str else ""
    raw_tag = _SECRET_TAG.sub("<redacted>", raw_tag)
    raw_tag = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", raw_tag)
    raw_tag = "".join(
        ch if ch >= " " and ch != "\x7f" else " "
        for ch in raw_tag)
    raw_tag = "".join(
        ch for ch in raw_tag
        if unicodedata.category(ch) != "Cf")
    clean_tag = " ".join(raw_tag.split())[:64]
    if clean_tag:
        line += f" [{clean_tag}]"
    return line


def memory_line(tag: str = "") -> str:
    """One plain line: RSS, peak, system total/free."""
    return _line_from(*_snapshot(), tag=tag)


def _tight_from(rss, total, avail) -> bool:
    if total <= 0:
        return False
    if avail <= total * _TIGHT_FREE_FRACTION:
        return True
    return rss > 0 and rss > total * _TIGHT_RSS_FRACTION


def memory_tight() -> bool:
    """True when memory is tight: free system memory below 15%
    of total, or this process's RSS above 80% of total."""
    rss, _peak, total, avail = _snapshot()
    return _tight_from(rss, total, avail)


def _clean_interval(value) -> float:
    """A watch interval in [1, 86400]s.  Junk interval
    (win5b/c): inf waited forever (watch silently dead),
    "300"/None/huge-int crashed construction; a mutated
    NaN/negative interval made Event.wait return False
    instantly and the watch busy-looped (journal5c)."""
    if type(value) is str:
        text = value.strip()
        if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", text):
            return 300.0
        value = float(text)
    if type(value) not in (int, float):
        return 300.0
    interval = float(value)
    if not math.isfinite(interval) or interval <= 0:
        return 300.0
    return min(86_400.0, max(1.0, interval))


class MemoryWatch:
    """A daemon thread that logs memory every ``interval_s`` and
    a TIGHT warning line when memory is tight (throttled to once
    per minute). Best-effort: never raises, never blocks exit."""

    def __init__(self, log_fn=None, interval_s: float = 300.0):
        # A non-callable log_fn is a dead watch that still
        # looks started; fall back to printing (journal5c).
        self._log = log_fn if callable(log_fn) \
            else (lambda line: print(line, flush=True))
        self._interval = _clean_interval(interval_s)
        self._check_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # None, not 0.0: monotonic near zero at fresh boot
        # throttled the FIRST TIGHT warning away (journal5c).
        self._last_tight_log = None
        self._state_lock = threading.Lock()

    def check_once(self) -> None:
        """One check: log the memory line, plus a TIGHT warning
        when tight (throttled)."""
        # win5b: serialised — a restart's check_once ran the log
        # callback simultaneously with the old thread's final
        # check (interleaved/duplicated lines).
        # A log_fn mutated to a non-callable after construction
        # is a dead watch that still looks started (journal7c):
        # revalidate, fall back to printing.
        if not callable(getattr(self, "_log", None)):
            self._log = lambda line: print(line, flush=True)
        with self._check_lock, contextlib.suppress(Exception):
            rss, peak, total, avail = _snapshot()
            self._log(_line_from(rss, peak, total, avail))
            if _tight_from(rss, total, avail):
                now = time.monotonic()
                with self._state_lock:
                    last = self._last_tight_log
                    due = last is None or now < last \
                        or now - last >= 60.0
                    if due:
                        self._last_tight_log = now
                if due:
                    self._log(
                        f"MT5 memory: TIGHT — only "
                        f"{_mb(avail)} MB free of "
                        f"{_mb(total)} MB total; RSS "
                        f"{_mb(rss)} MB — the box is close "
                        f"to killing a process (OOM)")

    def start(self) -> MemoryWatch:
        """Start the daemon thread (idempotent while alive).

        Concurrency lane: concurrent starts spawned one thread
        each (check-then-set), and start-after-stop returned
        the dead thread as if watching — the stop Event stayed
        set, so the watch never resumed.
        """
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive() \
                    and not self._stop.is_set():
                return self
            # win6b: alive-but-stopping (stop() then start()
            # while the old thread was in its final check)
            # returned as if watching; the old thread then
            # exited on the set stop event and nothing watched.
            # Spawn a fresh thread; check_once serialises the
            # overlap.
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
        while True:
            # Revalidate every wait: a mutated junk interval
            # must not busy-loop or sleep forever (journal5c).
            self._interval = _clean_interval(self._interval)
            if stop.wait(self._interval):
                return
            self.check_once()

    def stop(self) -> None:
        with self._state_lock:
            self._stop.set()
