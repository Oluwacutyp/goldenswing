"""Lightweight MT5 worker entry shim (stdlib only, run by path).

Spawned directly by file path so NO package ``__init__`` runs
first: the heartbeat process is up and the first request's
stage is published before numpy/pandas/feed/executor import.
A cold import or a GIL-holding native ``initialize()`` can
therefore never silence progress (live 2026-12-22: hello died
at the 60s stall bound in stage 'hello' with zero progress
lines — the in-worker heartbeat thread never got to run).

Flow: create stage file -> spawn heartbeat process (inherits
stdout) -> read first request line -> publish stage
``worker_start`` -> import the real worker -> run its loop
with the first line fed in.  The worker updates the stage
file before every blocking native call; the heartbeat
process emits the progress lines.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time


def _write_stage(path: str, state: dict) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    fd, stage_file = tempfile.mkstemp(
        prefix="gs-mt5-stage-", suffix=".json")
    os.close(fd)
    _write_stage(stage_file, {"active": False, "seq": 0})
    heartbeat = None
    try:
        try:
            heartbeat = subprocess.Popen(
                [sys.executable,
                 os.path.join(here, "mt5_heartbeat.py"),
                 stage_file, str(os.getpid())],
                stdin=subprocess.DEVNULL)
        except OSError:
            heartbeat = None  # worker thread fallback stands
        first_line = sys.stdin.readline()
        if not first_line:
            return 0
        req_id = None
        method = "request"
        try:
            req = json.loads(first_line)
            if isinstance(req, dict):
                if type(req.get("id")) is int:
                    req_id = req["id"]
                if isinstance(req.get("method"), str):
                    method = req["method"]
        except Exception:  # noqa: BLE001 - worker judges junk
            pass
        if req_id is not None:
            _write_stage(stage_file, {
                "active": True, "req_id": req_id, "seq": 1,
                "stage": "worker_start",
                "detail": f"{method}: importing worker modules",
                "started_wall": time.time()})
        os.environ["GS_MT5_STAGE_FILE"] = stage_file
        if heartbeat is not None:
            os.environ["GS_MT5_HEARTBEAT_PROC"] = "1"
        try:
            from goldenswing.execution import mt5_worker
        except Exception as exc:  # noqa: BLE001 - named reply
            if req_id is not None:
                sys.stdout.write(json.dumps({
                    "id": req_id, "ok": False,
                    "error": f"worker import failed: "
                             f"{type(exc).__name__}: {exc}"[:2000],
                    "symbol": None}) + "\n")
                sys.stdout.flush()
            return 1
        return mt5_worker.main(first_line=first_line)
    finally:
        _write_stage(stage_file, {"active": False, "seq": -1})
        if heartbeat is not None:
            try:
                heartbeat.terminate()
                heartbeat.wait(timeout=5)
            except Exception:  # noqa: BLE001 - cleanup only
                try:
                    heartbeat.kill()
                except Exception:  # noqa: BLE001
                    pass
        try:
            os.unlink(stage_file)
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
