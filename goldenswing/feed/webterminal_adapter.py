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


def candles_to_frame(candles: Sequence[CandleLike],
                     utc_offset_seconds: int = 0) -> pd.DataFrame:
    """Candle records -> GS OHLC frame (UTC index, forming bar last).

    ``volume`` is ``tick_volume`` (the old bots' convention, same as
    ``MT5Feed._frame``); ``real_volume`` is 0 — the wire record has
    no such field. ``spread`` is in points, as reported per bar.
    Rows are sorted by time; duplicate timestamps keep the LAST
    record (a re-sent forming bar supersedes its earlier copy).
    """
    if not candles:
        empty = pd.DataFrame(columns=BAR_COLUMNS)
        empty.index = pd.DatetimeIndex([], tz="UTC")
        return empty
    df = pd.DataFrame({
        "time": [int(c.time) for c in candles],
        "open": [float(c.open) for c in candles],
        "high": [float(c.high) for c in candles],
        "low": [float(c.low) for c in candles],
        "close": [float(c.close) for c in candles],
        "volume": [int(c.tick_volume) for c in candles],
        "real_volume": 0,
        "spread": [int(c.spread) for c in candles],
    })
    stamps = pd.to_datetime(df["time"], unit="s", utc=True)
    if utc_offset_seconds:
        stamps = stamps - pd.Timedelta(seconds=utc_offset_seconds)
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
    bid = float(tick.bid)
    ask = float(tick.ask)
    ts = datetime.fromtimestamp(int(tick.timestamp), tz=timezone.utc)
    if utc_offset_seconds:
        ts = ts - timedelta(seconds=utc_offset_seconds)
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
        self.symbol = symbol
        self._utc_offset_seconds = int(utc_offset_seconds)
        self._last_tick: TickLike | None = None
        client.on_tick(self._on_tick)

    def _on_tick(self, tick: TickLike) -> None:
        if tick.symbol == self.symbol:
            self._last_tick = tick

    def bars(self, tf: str, count: int, *,
             warn_short: bool = True) -> pd.DataFrame:
        """Latest ``count`` closed+forming bars for ``tf`` (UTC index).

        Same contract as ``MT5Feed.bars``: the last row is the
        still-forming bar; callers trade on closed bars only. A
        short or empty reply is never silently used as history.
        """
        candles = self._client.get_candles(self.symbol, tf,
                                           count=int(count))
        if not candles:
            raise MT5Unavailable(
                f"web-terminal get_candles({self.symbol} {tf}) "
                "returned nothing")
        if len(candles) < int(count) and warn_short:
            _log.warning(
                "web-terminal %s %s: %d bars, requested %d — short "
                "history", self.symbol, tf, len(candles), int(count))
        return candles_to_frame(candles, self._utc_offset_seconds)

    def bars_range(self, tf: str, start: datetime,
                   end: datetime) -> pd.DataFrame:
        """Bars with opens in [``start``, ``end``) (UTC index).

        ``start``/``end`` are UTC; they are shifted onto the server
        clock for the wire request and results shifted back, so the
        returned index is UTC exactly like ``MT5Feed.bars_range``.
        """
        offset = self._utc_offset_seconds
        from_ts = int(start.timestamp()) + offset
        to_ts = int(end.timestamp()) + offset
        candles = self._client.get_candles(self.symbol, tf,
                                           from_ts=from_ts,
                                           to_ts=to_ts)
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
        return tick_to_dict(self._last_tick, self._utc_offset_seconds)
