"""MT5 Web Terminal protocol adapter — the Linux-native feed seam.

SPIKE (mt5direct lane, 2026-12-12): the MT5 Web Terminal speaks a
binary WebSocket protocol (``wss://<broker-host>/terminal``) that
pure-Python clients implement without a desktop terminal, Wine, or a
bridge DLL — rhamaxv/mt5direct and cloudQuant/pymt5 are two
independent implementations whose wire constants agree (bootstrap
AES key, framing, command ids, 48-byte candle / 50-byte tick
records; see ``gs-mt5direct-spike-verify/LANE_RECORD.md``).

This module is the GS side of that seam ONLY: it maps the protocol's
candle/tick records onto the exact contracts :class:`MT5Feed`
already serves (UTC-indexed OHLC frame, tick dict), so a
web-terminal client can be dropped behind the same feed surface
once it is proven against the owner's Exness demo. It imports
neither client library — the client is injected and duck-typed —
and it is NOT wired into the live feed path. Wiring waits on the
demo proof (login, ticks, bars, demo order) with the owner's hand
on the credentials; until then the Windows terminal stays the
source of truth.

Honest gaps carried in the open, same as ``MT5Feed._frame``:

- The 48-byte candle record has no ``real_volume`` field; the frame
  carries ``real_volume = 0`` and callers must check, never assume.
- The 50-byte tick record decodes no volume; the tick dict carries
  ``tick_volume = real_volume = 0``.
- Candle/tick timestamps are unix seconds on the SERVER clock. The
  server->UTC offset is a constructor parameter (default 0) to be
  calibrated from a fresh tick at demo-proof time, exactly like
  ``MT5Feed._calibrate_utc_offset`` — never silently assumed UTC.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Protocol

import pandas as pd

from .mt5 import MT5Unavailable

_log = logging.getLogger(__name__)

#: GS bar-frame contract columns, in order (``MT5Feed._frame``).
BAR_COLUMNS = ["open", "high", "low", "close", "volume",
               "real_volume", "spread"]


class CandleLike(Protocol):
    """The web-terminal candle record (48 bytes on the wire)."""

    time: int
    open: float
    high: float
    low: float
    close: float
    tick_volume: int
    spread: int


class TickLike(Protocol):
    """The web-terminal tick record (50 bytes on the wire).

    ``bid``/``ask`` arrive already unscaled by the client's parser
    (wire value is price x 10^digits); ``spread`` is in points.
    """

    symbol: str
    bid: float
    ask: float
    timestamp: int
    spread: int


class WebTerminalClient(Protocol):
    """The slice of a web-terminal client this adapter consumes.

    Matches mt5direct's ``MT5Client`` market surface
    (``get_candles`` / ``on_tick``); pymt5's async client needs a
    thin sync wrapper to sit here, which is demo-proof work.
    """

    def get_candles(self, symbol: str, timeframe: str,
                    count: int = ..., from_ts: int = ...,
                    to_ts: int = ...) -> list | None: ...

    def on_tick(self, callback) -> None: ...


def _offset(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) \
            or not -12 * 3600 <= value <= 14 * 3600:
        return 0
    return value


def _fin(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    return v if math.isfinite(v) else None


def candles_to_frame(candles: Sequence[CandleLike],
                     utc_offset_seconds: int = 0) -> pd.DataFrame:
    """Candle records -> GS OHLC frame (UTC index, forming bar last).

    ``volume`` is ``tick_volume`` (the old bots' convention, same as
    ``MT5Feed._frame``); ``real_volume`` is 0 — the wire record has
    no such field. ``spread`` is in points, as reported per bar.
    Rows are sorted by time; duplicate timestamps keep the LAST
    record (a re-sent forming bar supersedes its earlier copy).
    """
    empty = pd.DataFrame(columns=BAR_COLUMNS)
    empty.index = pd.DatetimeIndex([], tz="UTC")
    if not candles or isinstance(candles, (str, bytes, dict)):
        return empty
    offset = _offset(utc_offset_seconds)
    now_s = datetime.now(timezone.utc).timestamp()
    rows = []
    for c in candles:
        # Corrupt record = absent (inf high / negative close
        # were served as bars); junk fields never crash.
        t = getattr(c, "time", None)
        o, h = _fin(getattr(c, "open", None)), _fin(
            getattr(c, "high", None))
        lo, cl = _fin(getattr(c, "low", None)), _fin(
            getattr(c, "close", None))
        vol = _fin(getattr(c, "tick_volume", 0))
        spread = _fin(getattr(c, "spread", 0))
        if isinstance(t, bool) or not isinstance(t, int) \
                or not 0 < t < 4102444800 \
                or t - offset > now_s + 300 \
                or None in (o, h, lo, cl) \
                or min(o, h, lo, cl) <= 0 or h < lo \
                or not lo <= o <= h or not lo <= cl <= h:
            continue
        rows.append({
            "time": t, "open": o, "high": h, "low": lo,
            "close": cl,
            "volume": int(vol) if vol is not None and vol >= 0 else 0,
            "real_volume": 0,
            "spread": int(spread) if spread is not None
            and spread >= 0 else 0})
    if not rows:
        return empty
    df = pd.DataFrame(rows)
    stamps = pd.to_datetime(df["time"], unit="s", utc=True)
    if offset:
        stamps = stamps - pd.Timedelta(seconds=offset)
    df = df.assign(_ts=stamps).drop(columns=["time"])
    df = df[~df["_ts"].duplicated(keep="last")]
    return df.set_index("_ts").sort_index()[BAR_COLUMNS]


def tick_to_dict(tick: TickLike,
                 utc_offset_seconds: int = 0) -> dict:
    """Tick record -> GS tick dict (``MT5Feed.tick`` contract).

    ``spread`` here is ask-bid in price units, matching
    ``MT5Feed.tick`` — NOT the wire record's points value.
    Volumes are 0: the wire record decodes none.
    """
    bid = _fin(getattr(tick, "bid", None))
    ask = _fin(getattr(tick, "ask", None))
    stamp = getattr(tick, "timestamp", None)
    if bid is None or ask is None or bid <= 0 or ask < bid \
            or isinstance(stamp, bool) \
            or not isinstance(stamp, int) \
            or not 0 < stamp < 4102444800:
        raise ValueError(f"corrupt web-terminal tick: {tick!r}")
    offset = _offset(utc_offset_seconds)
    ts = datetime.fromtimestamp(stamp, tz=timezone.utc)
    if offset:
        ts = ts - timedelta(seconds=offset)
    if ts > datetime.now(timezone.utc) + timedelta(seconds=300):
        raise ValueError("future web-terminal tick")
    return {"bid": bid, "ask": ask, "mid": (bid + ask) / 2.0,
            "spread": ask - bid, "time": ts,
            "tick_volume": 0.0, "real_volume": 0.0}


class WebTerminalFeed:
    """``MT5Feed``-shaped bars/tick surface over a web-terminal client.

    The client must already be connected, logged in, and subscribed
    (session setup is the client's own flow); this class only maps
    records. ``tick()`` serves the latest pushed tick for the
    symbol, cached from the client's ``on_tick`` callback — the
    protocol is push-based, unlike the terminal's pull API.
    """

    def __init__(self, client: WebTerminalClient, symbol: str,
                 utc_offset_seconds: int = 0):
        self._client = client
        self.symbol = symbol if isinstance(symbol, str) \
            and symbol.strip() else ""
        self._utc_offset_seconds = _offset(utc_offset_seconds)
        self._last_tick: TickLike | None = None
        self._last_tick_ts: datetime | None = None
        client.on_tick(self._on_tick)

    def _on_tick(self, tick: TickLike) -> None:
        # Total: a junk pushed record raised into the client's
        # callback; an out-of-order print overwrote the newer
        # tick and management read stale prices.
        try:
            if getattr(tick, "symbol", None) != self.symbol:
                return
            parsed = tick_to_dict(tick, self._utc_offset_seconds)
        except Exception:  # noqa: BLE001 - corrupt print absent
            return
        if self._last_tick_ts is not None \
                and parsed["time"] < self._last_tick_ts:
            return
        self._last_tick = tick
        self._last_tick_ts = parsed["time"]

    def bars(self, tf: str, count: int, *,
             warn_short: bool = True) -> pd.DataFrame:
        """Latest ``count`` closed+forming bars for ``tf`` (UTC index).

        Same contract as ``MT5Feed.bars``: the last row is the
        still-forming bar; callers trade on closed bars only. A
        short or empty reply is never silently used as history.
        """
        if isinstance(count, bool) or not isinstance(count, int) \
                or not 1 <= count <= 100000:
            raise MT5Unavailable(f"invalid bar count {count!r}")
        try:
            candles = self._client.get_candles(self.symbol, tf,
                                               count=count)
        except Exception as exc:
            raise MT5Unavailable(
                f"web-terminal get_candles raised: {exc}") from exc
        if not candles or isinstance(candles, (str, bytes, dict)):
            raise MT5Unavailable(
                f"web-terminal get_candles({self.symbol} {tf}) "
                "returned nothing")
        if len(candles) < count and warn_short:
            _log.warning(
                "web-terminal %s %s: %d bars, requested %d — short "
                "history", self.symbol, tf, len(candles), count)
        return candles_to_frame(candles, self._utc_offset_seconds)

    def bars_range(self, tf: str, start: datetime,
                   end: datetime) -> pd.DataFrame:
        """Bars with opens in [``start``, ``end``) (UTC index).

        ``start``/``end`` are UTC; they are shifted onto the server
        clock for the wire request and results shifted back, so the
        returned index is UTC exactly like ``MT5Feed.bars_range``.
        """
        if not isinstance(start, datetime) \
                or not isinstance(end, datetime) or end <= start:
            return candles_to_frame([], self._utc_offset_seconds)
        offset = self._utc_offset_seconds
        from_ts = int(start.timestamp()) + offset
        to_ts = int(end.timestamp()) + offset
        try:
            candles = self._client.get_candles(self.symbol, tf,
                                               from_ts=from_ts,
                                               to_ts=to_ts)
        except Exception as exc:
            raise MT5Unavailable(
                f"web-terminal get_candles raised: {exc}") from exc
        if not candles:
            return candles_to_frame([], offset)
        frame = candles_to_frame(candles, offset)
        lo = pd.Timestamp(start).tz_convert("UTC") \
            if start.tzinfo else pd.Timestamp(start, tz="UTC")
        hi = pd.Timestamp(end).tz_convert("UTC") \
            if end.tzinfo else pd.Timestamp(end, tz="UTC")
        return frame[(frame.index >= lo) & (frame.index < hi)]

    def tick(self) -> dict | None:
        """Latest pushed tick as a GS tick dict, or None pre-first-tick."""
        if self._last_tick is None:
            return None
        try:
            return tick_to_dict(self._last_tick,
                                self._utc_offset_seconds)
        except ValueError:
            return None
