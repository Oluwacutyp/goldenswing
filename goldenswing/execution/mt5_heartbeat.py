"""Standalone heartbeat process for the MT5 worker (stdlib only).

Live failure 2026-12-22 (after e5c69b9): hello died "stalled in
stage 'hello': no progress for 60s" — zero progress lines ever
reached the parent.  The heartbeat was a THREAD inside the
worker, started only after the worker finished importing
numpy/pandas/feed and read the request; a native
``initialize()`` that blocks holding the GIL (or a slow cold
import) starves that thread completely, so the parent cannot
tell a slow-but-healthy connect from a hung one and kills at
the stall bound with no stage named.

This process is spawned by the worker entry shim BEFORE any
heavy import.  The worker publishes its current stage to a
small JSON stage file (atomic replace) before every blocking
native call; this process polls that file and emits the
protocol progress lines on the inherited stdout pipe.  It
shares no GIL with the worker, so a GIL-holding native call
cannot silence it.

It must die with the worker: it inherits the stdout pipe, and
a survivor would hold the write end open, hiding the worker's
EOF from the parent.  Worker liveness is checked every poll.
"""
from __future__ import annotations

import json
import os
import sys
import time


def _worker_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                if not kernel32.GetExitCodeProcess(
                        handle, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001 - assume alive on doubt
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _interval() -> float:
    raw = os.environ.get("GS_MT5_HEARTBEAT_S")
    try:
        value = float(str(raw).strip()) if raw else 2.0
    except (TypeError, ValueError):
        return 2.0
    return value if 0.05 <= value <= 30.0 else 2.0


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        return 2
    stage_file = argv[1]
    try:
        worker_pid = int(argv[2])
    except ValueError:
        return 2
    interval = _interval()
    out = sys.stdout
    last_seq = None
    last_emit = 0.0
    missing_since = None
    while True:
        if not _worker_alive(worker_pid):
            return 0
        try:
            with open(stage_file, encoding="utf-8") as fh:
                state = json.load(fh)
            missing_since = None
        except FileNotFoundError:
            # Entry shim deletes the file on clean exit; a
            # brief absence during atomic replace is normal
            # on some filesystems, a lasting one is shutdown.
            if missing_since is None:
                missing_since = time.monotonic()
            elif time.monotonic() - missing_since > 2.0:
                return 0
            time.sleep(0.02)
            continue
        except Exception:  # noqa: BLE001 - torn read: retry
            time.sleep(0.02)
            continue
        now = time.monotonic()
        if isinstance(state, dict) and state.get("active") \
                and type(state.get("req_id")) is int:
            seq = state.get("seq")
            if seq != last_seq or now - last_emit >= interval:
                started = state.get("started_wall")
                elapsed = max(0.0, time.time() - started) \
                    if isinstance(started, (int, float)) else 0.0
                line = json.dumps({
                    "id": state["req_id"],
                    "progress": {
                        "stage": str(state.get("stage")
                                     or "request")[:128],
                        "detail": str(state.get("detail")
                                      or "")[:500],
                        "elapsed_s": round(elapsed, 3)}})
                try:
                    out.write(line + "\n")
                    out.flush()
                except OSError:
                    return 0
                last_seq = seq
                last_emit = now
        time.sleep(0.02)


if __name__ == "__main__":
    # os._exit: a broken stdout pipe at interpreter shutdown
    # otherwise prints a BrokenPipeError traceback that reads
    # as a second failure.
    os._exit(main(sys.argv))
