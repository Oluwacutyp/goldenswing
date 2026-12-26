"""Live terminal snapshot producer: read-only capture, honest proof.

PR #9 built the terminal-evidence *manifest* but nothing captured a
snapshot from a real terminal, so ``live_terminal`` was reachable by
hand-writing JSON.  This producer is the capture half:

- It talks to the official ``MetaTrader5`` package only through
  read-only calls: ``initialize`` (attach to the already logged-in
  terminal; this module never takes or sends login/password),
  ``terminal_info``, ``account_info``, ``symbol_info``,
  ``symbol_info_tick``, ``positions_get``, ``orders_get``,
  ``last_error``, and ``shutdown`` iff it initialized.  It never
  calls ``order_send``/``order_check`` or any trade function; the
  receipt lists every call made so a reviewer can audit that.
- Source labelling is derived, not caller-claimed: importing the
  real ``MetaTrader5`` package here yields ``live_terminal``; an
  injected module/object (tests, rehearsal fakes) yields
  ``fake_terminal`` and can therefore only ever produce a
  ``rehearsal`` manifest.  Asking for a live source from an injected
  object is refused named.  Honesty bound: a fake module that
  spoofs ``__name__ == "MetaTrader5"`` and is passed in explicitly
  is still labelled fake -- only this module's own import counts --
  but nothing here can prove the terminal on the other end is a
  broker's rather than a local simulator; that remains host proof.
- Account environment is derived from ``account_info.trade_mode``
  (0 demo / 1 contest / 2 real); an unknown value blocks named,
  never defaults to demo.
- MT5 tick times are broker-server wall time encoded as epoch.
  The caller declares ``server_utc_offset_seconds`` (named in the
  receipt); the tick is converted with exactly that offset, so a
  wrong offset blocks as tick stale/future instead of passing.
- Raw login/server live only in the in-memory snapshot (and an
  explicitly requested snapshot file).  The manifest HMAC-binds
  them; the receipt carries hashes and counts only.
- Every failure (package missing, initialize refused, a call
  returning None or raising, disconnected terminal, oversized
  book) is a named producer finding and the manifest blocks.
  Nothing is defaulted, clamped, or silently truncated.

``live_allowed``/``promotion_authorized`` stay False: capturing a
terminal snapshot is evidence, not permission to trade.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_evidence import (
    build_manifest, verify_manifest)

SCHEMA = "goldenswing-terminal-snapshot-producer/1"
MAX_BOOK_ROWS = 10_000
MAX_OFFSET_SECONDS = 14 * 3600
_TRADE_MODE_ENV = {0: "demo", 1: "contest", 2: "real"}
_SYMBOL_FIELDS = ("digits", "point", "volume_min", "volume_max",
                  "volume_step", "trade_mode", "filling_mode",
                  "trade_stops_level", "trade_freeze_level")
_POSITION_FIELDS = ("ticket", "symbol", "type", "volume",
                    "price_open", "sl", "tp", "magic")
_ORDER_FIELDS = ("ticket", "symbol", "type", "volume_initial",
                 "price_open", "sl", "tp", "magic")
_READ_ONLY_CALLS = {"initialize", "shutdown", "terminal_info",
                    "account_info", "symbol_info", "symbol_select",
                    "symbol_info_tick", "positions_get",
                    "orders_get", "last_error"}


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _field(struct, name):
    if struct is None:
        return None
    if isinstance(struct, dict):
        return struct.get(name)
    return getattr(struct, name, None)


def _strict_bool(value):
    return value if isinstance(value, bool) else None


class _Capture:
    """One capture attempt: records calls, findings, never raises."""

    def __init__(self, mt5):
        self.mt5 = mt5
        self.calls: list[str] = []
        self.findings: list[str] = []

    def call(self, name, *args, **kwargs):
        assert name in _READ_ONLY_CALLS, name
        self.calls.append(name)
        fn = getattr(self.mt5, name, None)
        if not callable(fn):
            self.findings.append(f"mt5_call_missing:{name}")
            return None
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - capture is total
            self.findings.append(
                f"mt5_call_raised:{name}:{type(exc).__name__}")
            return None

    def last_error(self):
        err = self.call("last_error")
        if isinstance(err, (tuple, list)) and err:
            return str(err[0])[:64]
        return None


def _book_rows(cap, label, raw, fields):
    if raw is None:
        cap.findings.append(f"{label}_unavailable:"
                            f"{cap.last_error() or 'none'}")
        return []
    try:
        rows = list(raw)
    except TypeError:
        cap.findings.append(f"{label}_not_iterable")
        return []
    if len(rows) > MAX_BOOK_ROWS:
        cap.findings.append(
            f"{label}_oversized:{len(rows)}>{MAX_BOOK_ROWS}")
        return []
    return [{f: _field(row, f) for f in fields} for row in rows]


def capture_snapshot(mt5=None, *, symbol, now=None, initialize=False,
                     terminal_path=None, select_symbol=False,
                     server_utc_offset_seconds=0):
    """Capture one snapshot.  Returns (snapshot, producer_receipt).

    ``mt5=None`` imports the real MetaTrader5 package (live source);
    an injected object is always a fake/rehearsal source.
    ``initialize=True`` attaches to the already logged-in terminal
    (optionally pinned by ``terminal_path``); no credentials are
    accepted anywhere in this module.  ``select_symbol=True`` is
    the one opt-in terminal-state touch (MarketWatch add) and is
    named in the receipt when used.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    symbol = symbol.strip()
    if isinstance(server_utc_offset_seconds, bool) \
            or not isinstance(server_utc_offset_seconds, int) \
            or abs(server_utc_offset_seconds) > MAX_OFFSET_SECONDS:
        raise ValueError("server_utc_offset_seconds must be an int "
                         f"within +/-{MAX_OFFSET_SECONDS}")

    findings: list[str] = []
    if mt5 is None:
        source = "live_terminal"
        try:
            import MetaTrader5 as mt5  # noqa: N813 - package name
        except Exception as exc:  # noqa: BLE001 - named, blocked
            findings.append(
                f"mt5_package_unavailable:{type(exc).__name__}")
            mt5 = None
    else:
        source = "fake_terminal"

    snapshot = {"source": source, "captured_at": now.isoformat(),
                "terminal": {}, "account": {}, "symbol": {},
                "tick": {}, "positions": [], "orders": []}
    cap = _Capture(mt5) if mt5 is not None else None
    initialized_here = False
    if cap is not None:
        try:
            if initialize:
                kwargs = {}
                if terminal_path:
                    kwargs["path"] = terminal_path
                started = cap.call("initialize", **kwargs)
                if started is True:
                    initialized_here = True
                else:
                    cap.findings.append(
                        "mt5_initialize_refused:"
                        f"{cap.last_error() or 'not_true'}")
            terminal = cap.call("terminal_info")
            if terminal is None:
                cap.findings.append("terminal_info_unavailable")
            account = cap.call("account_info")
            if account is None:
                cap.findings.append("account_info_unavailable")
            symbol_info = cap.call("symbol_info", symbol)
            if symbol_info is None and select_symbol:
                cap.findings.append("symbol_select_used")
                if cap.call("symbol_select", symbol, True) is True:
                    symbol_info = cap.call("symbol_info", symbol)
            if symbol_info is None:
                cap.findings.append("symbol_info_unavailable:"
                                    f"{cap.last_error() or 'none'}")
            tick = cap.call("symbol_info_tick", symbol)
            if tick is None:
                cap.findings.append("symbol_info_tick_unavailable")
            positions = _book_rows(cap, "positions",
                                   cap.call("positions_get"),
                                   _POSITION_FIELDS)
            orders = _book_rows(cap, "orders",
                                cap.call("orders_get"),
                                _ORDER_FIELDS)

            trade_mode = _field(account, "trade_mode")
            environment = _TRADE_MODE_ENV.get(trade_mode) \
                if isinstance(trade_mode, int) \
                and not isinstance(trade_mode, bool) else None
            if account is not None and environment is None:
                cap.findings.append(
                    f"account_trade_mode_unknown:{trade_mode!r}")
            snapshot["terminal"] = {
                "connected": _strict_bool(
                    _field(terminal, "connected")) is True,
                "build": _field(terminal, "build"),
                "server": _field(account, "server"),
            }
            snapshot["account"] = {
                "environment": environment,
                "login": _field(account, "login"),
                "balance": _field(account, "balance"),
                "equity": _field(account, "equity"),
                "margin_free": _field(account, "margin_free"),
                "currency": _field(account, "currency"),
            }
            snapshot["symbol"] = {"name": _field(symbol_info, "name")
                                  or symbol}
            for field in _SYMBOL_FIELDS:
                snapshot["symbol"][field] = _field(symbol_info, field)
            tick_time = _field(tick, "time")
            tick_iso = None
            if isinstance(tick_time, (int, float)) \
                    and not isinstance(tick_time, bool):
                try:
                    tick_iso = (datetime.fromtimestamp(
                        float(tick_time), tz=timezone.utc)
                        - timedelta(
                            seconds=server_utc_offset_seconds)
                    ).isoformat()
                except (OverflowError, OSError, ValueError):
                    cap.findings.append("tick_time_unconvertible")
            snapshot["tick"] = {"bid": _field(tick, "bid"),
                                "ask": _field(tick, "ask"),
                                "time": tick_iso}
            snapshot["positions"] = positions
            snapshot["orders"] = orders
        finally:
            if initialized_here:
                cap.call("shutdown")

    findings += cap.findings if cap is not None else []
    receipt = {
        "schema": SCHEMA,
        "source": source,
        "symbol": symbol,
        "captured_at": now.isoformat(),
        "server_utc_offset_seconds": server_utc_offset_seconds,
        "initialize_requested": initialize is True,
        "initialized_here": initialized_here,
        "select_symbol_requested": select_symbol is True,
        "calls_made": list(cap.calls) if cap is not None else [],
        "read_only": True,
        "trade_calls_made": 0,
        "producer_findings": sorted(set(findings)),
        "positions_count": len(snapshot["positions"]),
        "orders_count": len(snapshot["orders"]),
        "snapshot_hash": _hash(snapshot),
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["receipt_hash"] = _hash(receipt)
    return snapshot, receipt


def produce_manifest(mt5=None, *, symbol, identity_key=None, now=None,
                     **capture_kwargs):
    """Capture + manifest + verify, bound into one result.

    A manifest only earns ``live_terminal``/``rehearsal`` when the
    producer itself had zero findings *and* the manifest builder
    found none; producer findings force ``blocked`` by name even if
    the partial snapshot happened to look complete.
    """
    now = now or datetime.now(timezone.utc)
    snapshot, receipt = capture_snapshot(
        mt5, symbol=symbol, now=now, **capture_kwargs)
    manifest = build_manifest(snapshot, now=now,
                              identity_key=identity_key)
    if receipt["producer_findings"] \
            and manifest["proof_level"] != "blocked":
        manifest = dict(manifest)
        manifest["findings"] = sorted(set(
            manifest["findings"]
            + [f"producer:{f}"
               for f in receipt["producer_findings"]]))
        manifest["proof_level"] = "blocked"
        body = {k: v for k, v in manifest.items()
                if k != "manifest_hash"}
        manifest["manifest_hash"] = _hash(body)
    verification = verify_manifest(manifest, now=now)
    return {"snapshot": snapshot, "receipt": receipt,
            "manifest": manifest, "verification": verification}
