"""Stdio JSON-lines worker owning ALL MetaTrader5 imports.

The parent (``mt5_runner``) never imports MetaTrader5: it holds all
logic (playbooks, risk, journal, Telegram) and talks to this worker
over stdin/stdout, one JSON object per line.  A native hard-kill
(segfault, ``os._exit``, external termination) kills ONLY this
process mid-call: the parent sees the pipe close, names the exact
call, and respawns the worker lazily on the next call.

Protocol (one request per line, one reply per line):
  request:  {"id": int, "method": str, "args": {...},
             "feed_cfg": {...} | null}   (feed_cfg rides feed.* calls)
  reply:    {"id": int, "ok": true, "result": <json-safe>,
             "symbol": str | null}      (symbol = worker feed's
                                          current symbol, when known)
  or:       {"id": int, "ok": false, "error": str}

Methods:
  "hello" — build ONE MT5Feed + ONE MT5Executor (one MT5
    connection: ``initialize`` is process-global, so the feed and
    the executor MUST share this worker) from the hello args and
    connect both.  Hello args: {"feed": <MT5FeedConfig dict>,
    "executor": {"deviation": int, "magic": int,
                 "connect": {"path":..,"login":..,"password":..,
                             "server":..}},
    "mt5_module": "dotted.path:Attr" | null,
    "mt5_kwargs": {...}}.
    ``mt5_module`` is the Linux test seam: the worker imports that
    object (e.g. ``mt5_fakes:FakeMT5``) instead of the real
    MetaTrader5 package.  Production passes null and the feed /
    executor lazy-import the real package.
  "ping" — {"pong": true} (liveness, no native call).
  "die" — TEST ONLY: SIGKILL this process at once (an injected
    native hard-kill: no reply, the pipe just closes).
  "die_next" — TEST ONLY: arm the flag; the NEXT dispatched
    feed/executor call SIGKILLs mid-call instead of running.
  "feed.<method>" / "executor.<method>" — dispatch to the owned
    objects; args are coerced back to their Python shapes
    (OrderRequest, datetimes, since-by-TF) and results converted
    to JSON-safe (DataFrames -> {columns, index ISO, rows}; numpy
    -> plain scalars; dataclasses -> dicts; datetimes -> ISO).

A Python error inside the worker replies {"ok": false, "error":
...} — only a hard death closes the pipe.
"""
from __future__ import annotations

import importlib
import json
import math
import os
import sys
from dataclasses import asdict, is_dataclass
from datetime import datetime

import numpy as np
import pandas as pd

from ..feed.mt5 import MT5Feed, MT5FeedConfig
from .executor import OrderRequest
from .mt5 import MT5Executor, sanitize_deviation, sanitize_magic

_FEED_TUPLE_FIELDS = ("granularities", "auxiliary_tfs", "macro_tfs")


# ------------------------------------------------------------------ JSON
def _json_safe(value):
    """Any worker result -> JSON-safe (never raises on known shapes)."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.ndarray):
        return [_json_safe(v) for v in value.tolist()]
    if isinstance(value, pd.DataFrame):
        return {
            "__dataframe__": True,
            "columns": [str(c) for c in value.columns],
            "index": [_json_safe(v) for v in value.index],
            "rows": [[_json_safe(v) for v in row]
                     for row in value.itertuples(index=False,
                                                 name=None)],
        }
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if is_dataclass(value):
        return _json_safe(asdict(value))
    return str(value)


def _feed_cfg(data) -> MT5FeedConfig:
    """MT5FeedConfig dict (JSON round-trip) -> config."""
    d = dict(data or {})
    for f in _FEED_TUPLE_FIELDS:
        if d.get(f) is not None:
            d[f] = tuple(d[f])
    return MT5FeedConfig(**d)


def _load_mt5_module(spec, kwargs):
    """``"dotted.path:Attr"`` -> an instantiated fake module (or the
    real MetaTrader5 module when spec names a module, not a class).
    None -> None (the feed/executor lazy-import the real package)."""
    if not spec:
        return None
    mod_name, _, attr = spec.partition(":")
    mod = importlib.import_module(mod_name)
    obj = getattr(mod, attr) if attr else mod
    if isinstance(obj, type):
        return obj(**(kwargs or {}))
    return obj


# ---------------------------------------------------------------- worker
class _Worker:
    def __init__(self) -> None:
        self.feed: MT5Feed | None = None
        self.executor: MT5Executor | None = None
        self._die_next = False

    # ------------------------------------------------------------ hello
    def hello(self, args: dict) -> dict:
        feed_cfg = _feed_cfg(args.get("feed") or {})
        mt5 = _load_mt5_module(args.get("mt5_module"),
                               args.get("mt5_kwargs") or {})
        self.feed = MT5Feed(feed_cfg, mt5_module=mt5)
        ex_kw = args.get("executor")
        if not isinstance(ex_kw, dict):
            ex_kw = {}
        # Same sanitizers as the parent proxy (order4 audit):
        # int() raised on junk hello values (dead hello, no
        # executor) and coerced "30"/True to values the parent
        # never agreed to.  Junk is the shared default.
        self.executor = MT5Executor(
            mt5_module=mt5,
            deviation=sanitize_deviation(ex_kw.get("deviation", 20)),
            magic=sanitize_magic(ex_kw.get("magic", 260101)))
        # Connect on startup — and re-connect after a respawn, so
        # the first call after a death never hits an unconnected
        # terminal.  A failed connect is a normal result (the
        # parent's run() raises on it, as it does today), never a
        # dead pipe.  The executor's connect args default to the
        # feed cfg's (terminal pin + credentials) unless hello
        # carried explicit ones.
        feed_ok, feed_msg = self.feed.connect()
        conn = ex_kw.get("connect")
        if not isinstance(conn, dict):
            conn = {}
        if not conn:
            conn = {"path": feed_cfg.terminal_path,
                    "login": feed_cfg.login,
                    "password": feed_cfg.password,
                    "server": feed_cfg.server}
        exec_ok, exec_msg = self.executor.connect(
            path=conn.get("path"), login=conn.get("login"),
            password=conn.get("password"), server=conn.get("server"))
        return {"feed_connect": [feed_ok, feed_msg],
                "executor_connect": [exec_ok, exec_msg],
                "symbol": self.feed.cfg.symbol}

    # ---------------------------------------------------------- dispatch
    def _apply_feed_cfg(self, cfg_data) -> None:
        if self.feed is not None and cfg_data:
            self.feed.cfg = _feed_cfg(cfg_data)

    def _coerce_args(self, method: str, args: dict) -> dict:
        """JSON args -> the Python shapes the method expects."""
        if method == "feed.fetch_new_all":
            since = args.get("since_by_tf") or {}
            args = dict(args, since_by_tf={
                k: pd.Timestamp(v) for k, v in since.items()})
        elif method in ("feed.ticks_range", "feed.bars_range"):
            args = dict(args,
                        start=datetime.fromisoformat(args["start"]),
                        end=datetime.fromisoformat(args["end"]))
        elif method == "executor.place_order":
            args = dict(args,
                        request=OrderRequest(**args["request"]))
        return args

    def dispatch(self, method: str, args: dict) -> object:
        if method == "ping":
            return {"pong": True}
        if method == "die":
            sys.stdout.flush()
            sys.stderr.flush()
            # The POSIX kill signal does not exist on Windows —
            # the AttributeError landed BEFORE os._exit, so the
            # injected hard-kill never killed the worker on
            # the box it exists to test.  os._exit is the
            # hard kill on every platform.
            os._exit(137)
        if method == "die_next":
            self._die_next = True
            return {"armed": True}
        if self._die_next and method.startswith(
                ("feed.", "executor.")):
            self._die_next = False
            sys.stdout.flush()
            sys.stderr.flush()
            # The POSIX kill signal does not exist on Windows —
            # the AttributeError landed BEFORE os._exit, so the
            # injected hard-kill never killed the worker on
            # the box it exists to test.  os._exit is the
            # hard kill on every platform.
            os._exit(137)
        args = self._coerce_args(method, dict(args or {}))
        if method.startswith("feed."):
            if self.feed is None:
                raise RuntimeError("worker feed not built (no hello)")
            return getattr(self.feed, method[5:])(**args)
        if method.startswith("executor."):
            if self.executor is None:
                raise RuntimeError(
                    "worker executor not built (no hello)")
            return getattr(self.executor, method[9:])(**args)
        raise RuntimeError(f"unknown worker method {method!r}")


def _write_line(out, text: str) -> bool:
    """One reply line to stdout. False when the pipe is dead.

    The engine died first and closed the read end — on Windows the write
    raises EINVAL (the broken-pipe errno). The caller ends the loop cleanly
    instead of dying with a traceback that reads as the killer (2026-12-07:
    the worker's EINVAL was the aftermath of the engine's taskkill, not its
    cause). When the engine is alive, the EOF makes it respawn the worker on
    the next call, as designed.
    """
    try:
        out.write(text + "\n")
        out.flush()
    except OSError:
        return False
    return True


def main() -> int:
    worker = _Worker()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as exc:  # noqa: BLE001 - malformed line
            if not _write_line(out, json.dumps(
                    {"id": None, "ok": False,
                     "error": f"bad request line: {exc}"})):
                break
            continue
        req_id = req.get("id")
        method = req.get("method", "")
        try:
            if method == "hello":
                result = worker.hello(req.get("args") or {})
            else:
                worker._apply_feed_cfg(req.get("feed_cfg"))
                result = worker.dispatch(
                    method, req.get("args") or {})
            reply = {"id": req_id, "ok": True,
                     "result": _json_safe(result),
                     "symbol": (worker.feed.cfg.symbol
                                if worker.feed is not None else None)}
        except Exception as exc:  # noqa: BLE001 - reply, never die
            reply = {"id": req_id, "ok": False,
                     "error": f"{type(exc).__name__}: {exc}",
                     "symbol": (worker.feed.cfg.symbol
                                if worker.feed is not None else None)}
        if not _write_line(out, json.dumps(reply)):
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
