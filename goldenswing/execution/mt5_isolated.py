"""Isolated MT5 feed + executor: proxies over the stdio JSON-lines
worker (:mod:`goldenswing.execution.mt5_worker`).

One worker owns ALL MetaTrader5 imports — the parent never imports
the package.  One :class:`_WorkerClient` is shared by one
:class:`IsolatedMT5Feed` + one :class:`IsolatedMT5Executor` (one
worker process = one MT5 connection: ``initialize`` is
process-global, so the feed and the executor MUST share it; use
:func:`isolated_pair` to build both).

Duck-type compatible with :class:`goldenswing.feed.mt5.MT5Feed` /
:class:`goldenswing.execution.mt5.MT5Executor`: same method names
and signatures the runner uses, same return shapes (DataFrames,
dataclasses, tuples) — the JSON boundary is invisible to callers.

A native hard-kill (the worker dying mid-call: segfault,
``os._exit``, external termination) raises
:class:`NativeCallKilled` carrying the exact method + args + worker
pid.  The kill is named at detection time — journal (via the
runner-wired ``on_native_kill`` callback), console, and an
``mt5_NATIVE_KILL`` marker next to the journal — then the worker is
respawned lazily on the next call and the engine continues.

Timeouts are per method, with reasons: a history fetch is long
(warm_start_all 300s), place_order is bounded (120s — a broker
send that hangs that long is dead), a tick is short (10s — a tick
read that hangs is a dead terminal), everything else 60s, hello /
connect 180s (the feed's connect retries with backoff).
"""
from __future__ import annotations

import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pandas as pd

from ..console import child_env
from ..feed.mt5 import MT5FeedConfig
from .executor import (
    AccountState,
    OrderRequest,
    OrderResult,
    PendingOrder,
    Position,
    _finite_positive,
    _integral,
    validate_order_request,
)
from .mt5 import sanitize_deviation, sanitize_magic
from .risk import SymbolSpec

# (mt5.py imports MetaTrader5 lazily, so the parent may import
# the shared sanitizers above — one deviation/magic value on
# both sides of the wire, never two coercions that disagree.)
REPO_ROOT = Path(__file__).resolve().parent.parent.parent

#: Method -> seconds to wait for the worker's reply (see module doc).
_TIMEOUTS: dict[str, float] = {
    "hello": 180.0,
    "feed.connect": 180.0,
    "executor.connect": 180.0,
    "feed.warm_start_all": 300.0,
    "feed.fetch_new_all": 120.0,
    "executor.place_order": 120.0,
    "feed.tick": 10.0,
}
_DEFAULT_TIMEOUT = 60.0


class NativeCallKilled(RuntimeError):
    """A native call hard-killed the worker mid-call.

    Carries the exact method + args + worker pid so the parent can
    NAME the killer (journal + console + marker) instead of dying
    blind.  ``reason`` is EOF (the worker died with no reply) or
    a timeout."""

    def __init__(self, method: str, args, pid: int | None,
                 reason: str) -> None:
        self.method = method
        self.args = args
        self.pid = pid
        self.reason = reason
        super().__init__(
            f"native call {method}({args!r}) killed the worker "
            f"(pid {pid}): {reason}")


class _WorkerClient:
    """One worker subprocess + its JSON-lines protocol.

    Thread-safe: calls are serialised (one in-flight request —
    the pipe is strictly request/reply), so the runner's main
    thread and its command-poller thread can both call through
    the same client.  A reader thread owns the blocking stdout
    read; :meth:`call` waits on its queue with the per-method
    timeout (a plain ``select`` on the pipe is not portable to
    Windows, where this engine lives).
    """

    def __init__(self, *, worker_mt5_module: str | None = None,
                 worker_mt5_kwargs: dict | None = None,
                 executor_kwargs: dict | None = None,
                 on_native_kill=None, marker_path=None) -> None:
        # Linux test seam (env): the worker imports this module
        # (e.g. "mt5_fakes:FakeMT5") instead of real MetaTrader5.
        self._mt5_module = worker_mt5_module or os.environ.get(
            "GS_MT5_WORKER_MT5_MODULE")
        kw = worker_mt5_kwargs
        if kw is None:
            raw = os.environ.get("GS_MT5_WORKER_MT5_KWARGS")
            if raw and raw.strip():
                try:
                    kw = json.loads(raw)
                except ValueError as exc:
                    raise ValueError(
                        "GS_MT5_WORKER_MT5_KWARGS is not valid "
                        f"JSON: {exc}") from exc
        if kw is not None and not isinstance(kw, dict):
            raise ValueError(
                "GS_MT5_WORKER_MT5_KWARGS / worker_mt5_kwargs "
                f"must be a JSON object, got "
                f"{type(kw).__name__}")
        self._mt5_kwargs = kw
        self._executor_kwargs = dict(executor_kwargs or {})
        self.on_native_kill = on_native_kill
        self.marker_path = marker_path
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._lines: queue.Queue | None = None
        self._reader_abandon = threading.Event()
        self._next_id = 0
        self._feed_cfg: dict | None = None
        self.hello_result: dict | None = None

    # ------------------------------------------------------------- spawn
    def _spawn(self) -> None:
        env = child_env()  # PYTHONUTF8: worker stdout is a pipe
        py_path = os.pathsep.join(
            [str(REPO_ROOT), str(REPO_ROOT / "tests"),
             env.get("PYTHONPATH", "")])
        env["PYTHONPATH"] = py_path
        proc = subprocess.Popen(
            [sys.executable, "-m",
             "goldenswing.execution.mt5_worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=None, cwd=str(REPO_ROOT), env=env)
        # Bounded (conc4b): stray worker prints accumulated in
        # an unbounded queue between calls — a chatty worker
        # grew parent memory for the process life.  A full
        # queue backpressures the reader (and the pipe) instead
        # of dropping lines: dropping could discard the reply
        # a call is waiting for.  The next call drains strays
        # on its way to its reply.
        lines: queue.Queue = queue.Queue(maxsize=1024)
        abandon = threading.Event()
        self._proc = proc
        self._lines = lines
        self._reader_abandon = abandon

        def _read() -> None:
            try:
                while True:
                    line = proc.stdout.readline()
                    if not line:
                        self._put_line(lines, abandon, None)
                        return
                    if not self._put_line(lines, abandon, line):
                        return
            except Exception:  # noqa: BLE001 - reader never raises
                self._put_line(lines, abandon, None)

        reader = threading.Thread(target=_read, daemon=True,
                                  name="mt5-worker-reader")
        reader.start()
        self._reader = reader
        try:
            hello = self._request(
                "hello",
                {"feed": self._feed_cfg or {},
                 "executor": self._executor_kwargs,
                 "mt5_module": self._mt5_module,
                 "mt5_kwargs": self._mt5_kwargs},
                timeout=_TIMEOUTS["hello"])
        except BaseException:
            # win5b: a hello that failed with a worker ERROR
            # reply left the half-initialised worker alive and
            # _ensure_worker kept reusing it un-helloed.  Kill
            # and clear; the next call respawns clean.
            abandon.set()
            if self._proc is proc:
                self._proc = None
            try:
                proc.kill()
            except Exception:  # noqa: BLE001,S110 - already dying
                pass
            raise
        self.hello_result = hello

    @staticmethod
    def _put_line(lines, abandon, line) -> bool:
        """Reader -> queue put that can be abandoned.

        win5b: a plain put into the bounded queue wedged the
        reader thread forever when the call that would drain it
        had already timed out and the worker was killed — one
        leaked thread per death.  Returns False when abandoned.
        """
        while not abandon.is_set():
            try:
                lines.put(line, timeout=0.25)
                return True
            except queue.Full:
                continue
        return False

    def _ensure_worker(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = None
            self._spawn()

    # ------------------------------------------------------------- calls
    def _request(self, method: str, args: dict,
                 timeout: float, feed_cfg: dict | None = None) -> object:
        """One request -> its reply's result (raises
        NativeCallKilled on EOF/timeout; RuntimeError on a worker
        Python error reply).  Caller holds the lock; the worker
        must already be spawned."""
        assert self._proc is not None and self._proc.stdin is not None
        assert self._lines is not None
        pid = self._proc.pid
        self._next_id += 1
        req_id = self._next_id
        req: dict = {"id": req_id, "method": method, "args": args}
        # The cfg rides THIS call (concurrency lane): it used to
        # be stashed on self before the lock, so a queued call's
        # cfg was overwritten by the next caller's and the first
        # request went out carrying the second's config.
        cfg = feed_cfg if feed_cfg is not None else self._feed_cfg
        if cfg is not None and method.startswith("feed."):
            req["feed_cfg"] = cfg
        try:
            self._proc.stdin.write(
                (json.dumps(req) + "\n").encode("utf-8"))
            self._proc.stdin.flush()
        except OSError as exc:
            self._handle_death(method, args, pid,
                               f"worker pipe broke on write: {exc}")
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._handle_death(
                    method, args, pid,
                    f"no reply within {timeout:.0f}s (timeout)")
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                self._handle_death(
                    method, args, pid,
                    f"no reply within {timeout:.0f}s (timeout)")
            if line is None:
                self._handle_death(
                    method, args, pid,
                    "worker died (EOF) — no reply")
            try:
                reply = json.loads(line)
            except Exception:  # noqa: BLE001, S112 - a stray line
                # is not our reply; keep waiting for it.
                continue
            if not isinstance(reply, dict) \
                    or reply.get("id") != req_id:
                continue
            if reply.get("symbol"):
                self._last_symbol = reply["symbol"]
            if not reply.get("ok"):
                raise RuntimeError(
                    f"worker error in {method}: "
                    f"{reply.get('error')}")
            return reply.get("result")

    def call(self, method: str, args: dict | None = None,
             timeout: float | None = None,
             feed_cfg: dict | None = None) -> object:
        """Send one call, wait with the per-method timeout.

        ``feed_cfg`` (feed.* calls) rides the request envelope so
        the worker's feed config tracks the parent's (the runner
        mutates ``feed.cfg`` after connect).  EOF/timeout kills
        the worker and raises :class:`NativeCallKilled`; the
        worker respawns lazily on the next call."""
        if timeout is None or isinstance(timeout, bool) \
                or not isinstance(timeout, (int, float)) \
                or not math.isfinite(timeout) or timeout <= 0:
            # Junk timeout (conc4b): NaN raised out of
            # queue.get, inf waited forever, <=0 killed a
            # healthy worker.  The per-method bound stands.
            timeout = _TIMEOUTS.get(method, _DEFAULT_TIMEOUT)
        timeout = min(float(timeout), 600.0)
        with self._lock:
            if feed_cfg is not None:
                self._feed_cfg = feed_cfg
            self._ensure_worker()
            return self._request(method, args or {}, timeout,
                                 feed_cfg=feed_cfg)

    # -------------------------------------------------------------- death
    def _handle_death(self, method: str, args, pid: int | None,
                      reason: str) -> None:
        """Kill the (dying) worker, name the killed call three
        ways, and raise.  Never returns; never raises anything
        but NativeCallKilled."""
        proc, self._proc = self._proc, None
        abandon = getattr(self, "_reader_abandon", None)
        if abandon is not None:
            abandon.set()
        if proc is not None:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001, S110 - already dying
                pass
        exc = NativeCallKilled(method, args, pid, reason)
        self._report_kill(exc)
        raise exc

    def _report_kill(self, exc: NativeCallKilled) -> None:
        """Name the killed call: console + marker file + the
        runner-wired callback (journal).  Best-effort throughout
        — reporting must never raise into the caller."""
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        text = (f"mt5_NATIVE_KILL {exc.method}({exc.args!r}) "
                f"pid={exc.pid}: {exc.reason}")
        try:
            print(f"MT5: native call killed the worker — {text} "
                  "— worker respawns on the next call", flush=True)
        except Exception:  # noqa: BLE001, S110 - console never breaks
            pass
        if self.marker_path is not None:
            try:
                Path(self.marker_path).write_text(
                    f"{stamp} {text}\n", encoding="utf-8",
                    errors="replace")
            except Exception:  # noqa: BLE001, S110 - marker best-effort
                pass
        if self.on_native_kill is not None:
            try:
                self.on_native_kill(exc)
            except Exception:  # noqa: BLE001, S110 - callback never breaks
                pass

    def stop(self) -> None:
        """Terminate the worker (best-effort; tests + shutdown).

        Shutdown with a call pending (conc4b): stop used to
        queue behind the in-flight call's lock for up to its
        full timeout (300s).  A pending call is unblocked by
        terminating the worker under it — it surfaces as the
        named NativeCallKilled EOF, never a silent hang.
        """
        if not self._lock.acquire(timeout=0.25):
            proc = self._proc
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:  # noqa: BLE001, S110
                    pass
            # The killed call releases the lock as it raises;
            # bounded wait, then kill harder and take it.
            if not self._lock.acquire(timeout=10):
                if proc is not None:
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001, S110
                        pass
                # win5b: never hang shutdown forever behind a
                # call stuck in its kill-report callback — the
                # worker is killed; the call thread clears state
                # as it unwinds.
                if not self._lock.acquire(timeout=10):
                    abandon = getattr(self, "_reader_abandon",
                                      None)
                    if abandon is not None:
                        abandon.set()
                    return
        try:
            proc, self._proc = self._proc, None
            abandon = getattr(self, "_reader_abandon", None)
            if abandon is not None:
                abandon.set()
            if proc is None:
                return
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001 - best-effort
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001, S110
                    pass
        finally:
            self._lock.release()

    @property
    def last_symbol(self) -> str | None:
        return getattr(self, "_last_symbol", None)


# ------------------------------------------------------------ wire types
def _frame_from_wire(data) -> pd.DataFrame:
    if isinstance(data, dict) and data.get("__dataframe__"):
        idx = pd.DatetimeIndex(
            [pd.Timestamp(v) if v is not None else pd.NaT
             for v in data.get("index") or []])
        return pd.DataFrame(data.get("rows") or [],
                            columns=data.get("columns") or [],
                            index=idx)
    return pd.DataFrame(data)


def _frames_from_wire(data) -> dict:
    return {k: _frame_from_wire(v)
            for k, v in (data or {}).items()}


def _tick_from_wire(data):
    if data is None:
        return None
    tick = dict(data)
    if tick.get("time") is not None:
        tick["time"] = datetime.fromisoformat(tick["time"])
    return tick


def _as_tuple(result, length: int = 2) -> tuple:
    if isinstance(result, (list, tuple)):
        return tuple(result)
    return (result,) * length


# ------------------------------------------------------------------- feed
class IsolatedMT5Feed:
    """MT5Feed over the worker — same methods, same return shapes."""

    def __init__(self, cfg: MT5FeedConfig | None = None, *,
                 client: _WorkerClient | None = None,
                 worker_mt5_module: str | None = None,
                 worker_mt5_kwargs: dict | None = None,
                 on_native_kill=None, marker_path=None) -> None:
        self.cfg = cfg or MT5FeedConfig()
        self.client = client or _WorkerClient(
            worker_mt5_module=worker_mt5_module,
            worker_mt5_kwargs=worker_mt5_kwargs,
            on_native_kill=on_native_kill,
            marker_path=marker_path)
        self._connected = False

    # ------------------------------------------------------------ helpers
    def _feed_cfg(self) -> dict:
        return asdict(self.cfg)

    def _sync_symbol(self) -> None:
        sym = self.client.last_symbol
        if sym:
            self.cfg.symbol = sym

    def _call(self, method: str, args: dict | None = None,
              timeout: float | None = None):
        result = self.client.call(method, args, timeout=timeout,
                                  feed_cfg=self._feed_cfg())
        self._sync_symbol()
        return result

    @property
    def connected(self) -> bool:
        return self._connected

    # -------------------------------------------------------------- feed
    def available(self) -> bool:
        try:
            return bool(self._call("feed.available"))
        except Exception:  # noqa: BLE001 - availability never raises
            return False

    def connect(self) -> tuple[bool, str]:
        """The worker connects on hello (and re-connects after a
        respawn); connect() re-dispatches the real connect under
        the current cfg so the result is never stale."""
        result = self._call("feed.connect")
        ok, msg = _as_tuple(result)
        self._connected = bool(ok)
        return bool(ok), str(msg)

    def shutdown(self) -> None:
        try:
            self._call("feed.shutdown")
        except Exception:  # noqa: BLE001, S110 - best-effort
            pass
        self._connected = False

    def bars_for(self, symbol: str, tf: str, count: int, *,
                 warn_short: bool = True) -> pd.DataFrame:
        return _frame_from_wire(self._call(
            "feed.bars_for",
            {"symbol": symbol, "tf": tf, "count": int(count),
             "warn_short": bool(warn_short)}))

    def bars(self, tf: str, count: int, *,
             warn_short: bool = True) -> pd.DataFrame:
        return _frame_from_wire(self._call(
            "feed.bars",
            {"tf": tf, "count": int(count),
             "warn_short": bool(warn_short)}))

    def bars_range(self, tf: str, start, end) -> pd.DataFrame:
        return _frame_from_wire(self._call(
            "feed.bars_range",
            {"tf": tf, "start": start.isoformat(),
             "end": end.isoformat()}))

    def warm_start_all(self) -> dict[str, pd.DataFrame]:
        return _frames_from_wire(self._call("feed.warm_start_all"))

    def warm_tfs(self) -> tuple[str, ...]:
        """The warmup TF roster (2026-12-10 warmup fix): the same
        deduped list :meth:`goldenswing.feed.mt5.MT5Feed.warm_tfs`
        returns, via the worker.  The runner loops this list and
        warms one TF at a time with progress."""
        return tuple(self._call("feed.warm_tfs") or ())

    def warm_one(self, tf: str) -> pd.DataFrame:
        """One TF's warmup bars (closed-only), via the worker — the
        worker-side feed serves it from its disk cache when one is
        configured, fetching only the delta.  Same return shape as
        :meth:`goldenswing.feed.mt5.MT5Feed.warm_one`."""
        return _frame_from_wire(self._call(
            "feed.warm_one", {"tf": tf}))

    def fetch_new_all(self, since_by_tf: dict | None = None, *,
                      tfs=None) -> dict[str, pd.DataFrame]:
        since = {k: (v.isoformat() if hasattr(v, "isoformat")
                     else str(v))
                 for k, v in (since_by_tf or {}).items()}
        return _frames_from_wire(self._call(
            "feed.fetch_new_all",
            {"since_by_tf": since,
             "tfs": list(tfs) if tfs is not None else None}))

    def poll_status(self) -> dict:
        """Feed status, fail-closed at the wire seam (feed4c):
        a dead worker answering {} / junk / raising read as
        missing-ok downstream and defaulted healthy.  Only a
        real ``ok is True`` from the worker is ok; anything
        else is an explicit not-ok with the reason named."""
        try:
            result = self._call("feed.poll_status")
        except Exception as exc:  # noqa: BLE001 — status never raises
            return {"ok": False,
                    "reason": f"worker feed status unreadable: {exc}"}
        if not isinstance(result, dict):
            return {"ok": False,
                    "reason": "worker feed status unreadable "
                              f"({type(result).__name__})"}
        status = dict(result)
        if status.get("ok") is not True:
            status["ok"] = False
            if not isinstance(status.get("reason"), str) \
                    or not status["reason"]:
                status["reason"] = (
                    "worker feed status missing ok "
                    "(dead worker?)")
        return status

    def tick(self) -> dict | None:
        return _tick_from_wire(self._call("feed.tick"))

    def ticks_range(self, start, end) -> pd.DataFrame:
        return _frame_from_wire(self._call(
            "feed.ticks_range",
            {"start": start.isoformat(), "end": end.isoformat()}))

    def market_open(self) -> tuple[bool, str]:
        ok, msg = _as_tuple(self._call("feed.market_open"))
        return bool(ok), str(msg or "")

    def order_margin(self, *, volume: float, price: float,
                     direction: int) -> float | None:
        result = self._call(
            "feed.order_margin",
            {"volume": float(volume), "price": float(price),
             "direction": int(direction)})
        return None if result is None else float(result)

    def account_state(self) -> dict:
        return dict(self._call("feed.account_state") or {})

    def open_positions(self, symbol: str | None = None) -> list[dict]:
        return list(self._call("feed.open_positions",
                               {"symbol": symbol}) or [])


def _wire_order_request(request):
    """OrderRequest -> JSON-wire-safe OrderRequest, or a named
    OrderResult refusal (order4 audit).  Decimal / numpy scalar
    fields are real producer shapes the shared validator accepts
    but json.dumps raised TypeError on — into the caller, before
    any send.  They convert to plain float/int here; junk that
    cannot convert (bytes, NaN Decimal, fractional magic) keeps
    its shape for validate_order_request to refuse by name.
    Total: a forged/raising request is a refusal, never a raise."""
    def num(value):
        if value is None or isinstance(value, (bool, str, bytes)):
            return value
        try:
            return float(value)
        except Exception:  # noqa: BLE001 — validator refuses it
            return value

    def integer(value):
        converted = _integral(value)
        return converted if converted is not None else value

    try:
        targets = getattr(request, "targets", [])
        if type(targets).__name__ == "ndarray":
            targets = list(targets)
        if isinstance(targets, (list, tuple)):
            targets = [num(t) for t in targets]
        is_scalp = getattr(request, "is_scalp", False)
        if type(is_scalp).__name__ == "bool_":
            is_scalp = bool(is_scalp)
        clean = OrderRequest(
            symbol=getattr(request, "symbol", None),
            direction=integer(getattr(request, "direction", None)),
            volume=num(getattr(request, "volume", None)),
            stop_loss=num(getattr(request, "stop_loss", None)),
            entry_ref=num(getattr(request, "entry_ref", 0.0)),
            take_profit=num(getattr(request, "take_profit", None)),
            targets=targets,
            atr=num(getattr(request, "atr", 0.0)),
            risk_money=num(getattr(request, "risk_money", 0.0)),
            alert_id=getattr(request, "alert_id", ""),
            bar_index=integer(getattr(request, "bar_index", 0)),
            magic=integer(getattr(request, "magic", 0)),
            comment=getattr(request, "comment", ""),
            order_kind=getattr(request, "order_kind", "market"),
            order_price=num(getattr(request, "order_price", 0.0)),
            is_scalp=is_scalp)
    except Exception:  # noqa: BLE001 — unreadable request shape
        return OrderResult(
            False, message="order request unreadable — refused",
            reason_code="order.invalid_request")
    refusal = validate_order_request(clean)
    if refusal is not None:
        return refusal
    try:
        json.dumps(asdict(clean))
    except Exception:  # noqa: BLE001 — still not wire-safe
        return OrderResult(
            False,
            message="order request is not JSON-wire-safe — refused",
            reason_code="order.invalid_request")
    return clean


# --------------------------------------------------------------- executor
class IsolatedMT5Executor:
    """MT5Executor over the worker — same methods, same return shapes."""

    def __init__(self, *, deviation: int = 20, magic: int = 260101,
                 client: _WorkerClient | None = None,
                 worker_mt5_module: str | None = None,
                 worker_mt5_kwargs: dict | None = None,
                 on_native_kill=None, marker_path=None) -> None:
        self.deviation = sanitize_deviation(deviation)
        self.magic = sanitize_magic(magic)
        self.client = client or _WorkerClient(
            worker_mt5_module=worker_mt5_module,
            worker_mt5_kwargs=worker_mt5_kwargs,
            executor_kwargs={"deviation": self.deviation,
                             "magic": self.magic},
            on_native_kill=on_native_kill,
            marker_path=marker_path)
        if client is not None and not self.client._executor_kwargs:
            # A shared client (see isolated_pair) carries the
            # executor kwargs for hello — set before first spawn.
            self.client._executor_kwargs = {
                "deviation": self.deviation, "magic": self.magic}

    def _call(self, method: str, args: dict | None = None,
              timeout: float | None = None):
        return self.client.call(method, args, timeout=timeout)

    @staticmethod
    def _wire_result(result, what: str) -> OrderResult:
        # Exec5: junk worker replies failed open (ok="False"
        # success, corrupt close reply raised post-send).
        # Corrupt post-send reply = unknown, reconcile.
        try:
            if not isinstance(result, dict):
                raise TypeError("not a dict")
            return OrderResult(**result)
        except Exception:  # noqa: BLE001
            return OrderResult(
                False,
                message=f"worker {what} reply unreadable "
                        f"({result!r}) — outcome unknown, "
                        "reconcile against positions",
                reason_code="order.unknown_broker")

    @staticmethod
    def _wire_rows(result, what: str) -> list:
        # None reply read as empty book: foreign risk invisible.
        if not isinstance(result, list) or any(
                not isinstance(d, dict) for d in result):
            raise RuntimeError(
                f"worker {what} reply unreadable ({result!r}) — "
                "book unknown, never empty")
        return result

    def connect(self, *, path: str | None = None,
                login: int | None = None, password: str | None = None,
                server: str | None = None) -> tuple[bool, str]:
        """Re-dispatch the real connect (the worker also connected
        on hello).  The connect args ride the call — the terminal
        pin / credentials are per-call, as with the real executor."""
        result = self._call("executor.connect", {
            "path": path, "login": login, "password": password,
            "server": server})
        ok, msg = _as_tuple(result)
        return ok is True, str(msg)

    def shutdown(self) -> None:
        try:
            self._call("executor.shutdown")
        except Exception:  # noqa: BLE001, S110 - best-effort
            pass

    def ping(self) -> tuple[bool, str]:
        ok, msg = _as_tuple(self._call("executor.ping"))
        return ok is True, str(msg or "")

    def copy_rates_h1(self, symbol: str,
                      count: int = 1500) -> pd.DataFrame:
        return _frame_from_wire(self._call(
            "executor.copy_rates_h1",
            {"symbol": symbol, "count": int(count)}))

    def symbol_spec(self, symbol: str) -> SymbolSpec:
        result = self._call("executor.symbol_spec",
                            {"symbol": symbol})
        if not isinstance(result, dict):
            raise TypeError(
                f"worker symbol_spec reply unreadable ({result!r})")
        return SymbolSpec(**result)

    def account_state(self) -> AccountState:
        result = self._call("executor.account_state")
        if not isinstance(result, dict):
            raise TypeError(
                f"worker account_state reply unreadable ({result!r})")
        return AccountState(**result)

    def positions(self, symbol: str | None = None) -> list[Position]:
        return [Position(**d) for d in self._wire_rows(
            self._call("executor.positions", {"symbol": symbol}),
            "positions")]

    def place_order(self, request: OrderRequest) -> OrderResult:
        wire = _wire_order_request(request)
        if isinstance(wire, OrderResult):
            return wire
        result = self._call("executor.place_order",
                            {"request": asdict(wire)})
        try:
            return OrderResult(**result)
        except Exception:  # noqa: BLE001 — corrupt reply post-send
            return OrderResult(
                False,
                message=f"worker place_order reply unreadable "
                        f"({result!r}) — outcome unknown, "
                        f"reconcile against positions",
                reason_code="order.unknown_broker")

    def pending_orders(self, symbol: str | None = None
                       ) -> list[PendingOrder]:
        return [PendingOrder(**d) for d in self._wire_rows(
            self._call("executor.pending_orders",
                       {"symbol": symbol}), "pending_orders")]

    def cancel_pending(self, ticket: int) -> OrderResult:
        ticket_i = _integral(ticket)
        if ticket_i is None or ticket_i <= 0:
            return OrderResult(
                False, message=f"cancel refused: ticket {ticket!r} "
                               f"is not a positive integer",
                reason_code="order.invalid_request")
        return self._wire_result(self._call(
            "executor.cancel_pending", {"ticket": ticket_i}),
            "cancel_pending")

    def modify_sl(self, ticket: int, sl: float,
                  tp: float | None = None) -> OrderResult:
        ticket_i = _integral(ticket)
        if ticket_i is None or ticket_i <= 0:
            return OrderResult(
                False, message=f"modify_sl refused: ticket "
                               f"{ticket!r} is not a positive integer",
                reason_code="order.invalid_request")
        if not _finite_positive(sl) or (
                tp is not None and not _finite_positive(tp)):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"modify_sl refused: sl {sl!r} / tp {tp!r} "
                        f"is not a finite positive price",
                reason_code="order.invalid_stops")
        return self._wire_result(self._call(
            "executor.modify_sl",
            {"ticket": ticket_i, "sl": float(sl),
             "tp": float(tp) if tp is not None else None}),
            "modify_sl")

    def sl_constraints(self, symbol: str) -> dict | None:
        result = self._call("executor.sl_constraints",
                            {"symbol": symbol})
        return dict(result) if isinstance(result, dict) else None

    def close_position(self, ticket: int,
                       volume: float | None = None) -> OrderResult:
        ticket_i = _integral(ticket)
        if ticket_i is None or ticket_i <= 0:
            return OrderResult(
                False, message=f"close refused: ticket {ticket!r} "
                               f"is not a positive integer",
                reason_code="order.invalid_request")
        if volume is not None and not _finite_positive(volume):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"close volume {volume!r} is not a finite "
                        f"positive lot size",
                reason_code="order.invalid_close_volume")
        return self._wire_result(self._call(
            "executor.close_position",
            {"ticket": ticket_i,
             "volume": float(volume) if volume is not None else None}),
            "close_position")

    def close_all(self, symbol: str | None = None
                  ) -> list[OrderResult]:
        return [self._wire_result(d, "close_all")
                for d in self._wire_rows(
                    self._call("executor.close_all",
                               {"symbol": symbol}), "close_all")]

    def closing_deal(self, ticket: int) -> dict | None:
        ticket_i = _integral(ticket)
        if ticket_i is None or ticket_i <= 0:
            return None
        result = self._call("executor.closing_deal",
                            {"ticket": ticket_i})
        return dict(result) if isinstance(result, dict) else None


# -------------------------------------------------------------------- pair
def isolated_pair(feed_cfg: MT5FeedConfig | None = None, *,
                  deviation: int = 20, magic: int = 260101,
                  worker_mt5_module: str | None = None,
                  worker_mt5_kwargs: dict | None = None,
                  on_native_kill=None, marker_path=None):
    """One (feed, executor) sharing ONE worker (one MT5 connection).

    The client carries the feed cfg (via the feed proxy's envelope),
    the executor kwargs, the fake-module seam, and the kill
    reporting (callback + marker path) for both halves."""
    # Sanitize ONCE here and hand the same values to both halves:
    # int() coercion raised on junk and disagreed with the
    # executor's own sanitization ("30" -> 30 to the worker, 20
    # in the proxy; True -> 1 vs 20) — order4 audit.
    deviation = sanitize_deviation(deviation)
    magic = sanitize_magic(magic)
    client = _WorkerClient(
        worker_mt5_module=worker_mt5_module,
        worker_mt5_kwargs=worker_mt5_kwargs,
        executor_kwargs={"deviation": deviation,
                         "magic": magic},
        on_native_kill=on_native_kill, marker_path=marker_path)
    feed = IsolatedMT5Feed(feed_cfg, client=client)
    executor = IsolatedMT5Executor(deviation=deviation, magic=magic,
                                   client=client)
    return feed, executor
