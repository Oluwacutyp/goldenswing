"""Feed round14 slice C: tick_log + webterminal_adapter audit.

Fresh shapes past round13: atbash/rot-N/braille/NATO/escape/
base32hex key twins beside exact claims, duplicate-key JSON
with respelled/unquoted/fresh-vocab keys in a note, plain
dissent phrases round13 missed (feed is stale, forming
candle, do not trade, market closed, delayed feed), bytes/
deque/namespace/dataclass/iterable-only container dissent,
custom-descriptor and __slots__ dissent, descriptor flips,
nested dissent dicts in a candle stream, sub-minute/beyond-
max string UTC offsets, same-size/mtime-restored tail
rewrite appended past (ctime forgery), secret-named export
paths (.env, id_rsa, encoded stem), leet/atbash secret
labels and fresh token shapes leaking from WT errors, frame
dissent past row 200 / in attrs / tuple columns.
Honest capitalized tick/frame/WT fields serve; capitalized
beside exact still refuses.  Honest negations, session_*
telemetry and honest containers/descriptors survive.
"""
from __future__ import annotations

import os
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed.tick_log import (
    TickLogger,
    export_tick_history,
    normalize_tick_frame,
)
from goldenswing.feed.webterminal_adapter import (
    _safe_detail,
    candles_to_frame,
    tick_to_dict,
)

NOW = datetime.now(timezone.utc)
TS = int(time.time())
SECRET = "XyZ" + "123456789" + "AbC"


def _tick(**kw):
    row = {"symbol": "XAUUSD", "time": NOW, "bid": 4000.0,
           "ask": 4000.3, "tick_volume": 1}
    row.update(kw)
    return row


def _logs(tmp_path, row):
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    return logger.log(row)


def _wt_tick(**kw):
    tick = NS(symbol="XAUUSD", bid=4000.0, ask=4000.3,
              timestamp=TS, spread=30)
    for key, value in kw.items():
        setattr(tick, key, value)
    return tick


def _wt_serves(tick):
    try:
        tick_to_dict(tick, expected_symbol="XAUUSD")
    except ValueError:
        return False
    return True


def _candle(**kw):
    candle = NS(symbol="XAUUSD", time=TS - 60, open=4000.0,
                high=4001.0, low=3999.0, close=4000.5,
                tick_volume=1, spread=30)
    for key, value in kw.items():
        setattr(candle, key, value)
    return candle


# --- fresh encoded key twins beside exact claims ---------------------

def test_fresh_encoded_key_twins_never_serve(tmp_path):
    twins = (
        "yrw",                    # atbash bid
        "cje",                    # rot1 bid
        "dkf",                    # rot2 bid
        "\u2803\u280a\u2819",     # braille bid
        "bravo_india_delta",      # NATO bid
        "b\\u{69}d",              # JS brace escape
        "\\142id",                # octal escape
        "C9KM8",                  # base32hex bid
        "kzhhdliw",               # atbash password
        "pa55word",               # leet password
    )
    for name in twins:
        assert not _logs(tmp_path / name.replace("\\", "_"),
                         _tick(**{name: 1.0})), name
        assert not _wt_serves(_wt_tick(**{name: 1.0})), name
        frame = pd.DataFrame({
            "time": [TS - 60], "bid": [4000.0],
            "ask": [4000.3], name: [1.0]})
        assert len(normalize_tick_frame(
            frame, symbol="XAUUSD")) == 0, name
    # Honest extras still serve everywhere.
    assert _logs(tmp_path / "honest",
                 _tick(session_open=3999.0, note="ok"))
    assert _wt_serves(_wt_tick(session_open=3999.0, note="ok"))


# --- duplicate-key JSON + fresh dissent phrases ----------------------

def test_dupkey_json_and_fresh_phrases_never_serve(tmp_path):
    notes = (
        '{"symbol":"XAUUSD","symbol":"EURUSD"}',
        '{"bid":4000,"b\\u0069d":1}',
        "{bid:4000,bid:1}",
        "{'open':1,'open':2}",
        '{"forming":false,"forming":true}',
        '{"time":1,"timestamp":2,"time":3}',
        "feed is stale",
        "quotes are stale",
        "forming candle",
        "do not trade",
        "market closed",
        "connection dropped",
        "incomplete bar",
        "wrong pair",
        "delayed feed",
        "setup invalidated",
    )
    for i, note in enumerate(notes):
        assert not _logs(tmp_path / f"n{i}", _tick(note=note)), note
        assert not _wt_serves(_wt_tick(note=note)), note
    # Honest negations / recovery serve.
    for i, note in enumerate((
            "feed is not stale", "market not closed",
            "feed reconnected, bar closed",
            "gold, not bitcoin", "candle complete")):
        assert _logs(tmp_path / f"h{i}", _tick(note=note)), note
        assert _wt_serves(_wt_tick(note=note)), note


# --- container / descriptor dissent ----------------------------------

@dataclass
class _Meta:
    note: str = "feed disconnected"


class _IterOnly:
    def __iter__(self):
        return iter(["feed disconnected"])


def test_container_dissent_never_serves(tmp_path):
    containers = (
        b"feed disconnected",
        bytearray(b"feed disconnected"),
        memoryview(b"feed disconnected"),
        deque(["feed disconnected"]),
        NS(note="feed disconnected"),
        _Meta(),
        _IterOnly(),
        {"meta": {"complete": False}},
    )
    for i, value in enumerate(containers):
        assert not _logs(tmp_path / f"c{i}",
                         _tick(meta=value)), value
        assert not _wt_serves(_wt_tick(meta=value)), value
    # flags is a known key, not a dissent laundry.
    assert not _logs(tmp_path / "flags",
                     _tick(flags="feed disconnected"))
    # Honest containers serve.
    assert _logs(tmp_path / "ok",
                 _tick(meta={"session_open": 3999.0}))
    assert _wt_serves(_wt_tick(meta={"session_open": 3999.0}))


class _CustomDesc:
    def __get__(self, obj, objtype=None):
        return "feed disconnected"


class _FlipDesc:
    def __init__(self):
        self.reads = 0

    def __get__(self, obj, objtype=None):
        self.reads += 1
        return "ok" if self.reads == 1 else "feed disconnected"


def test_descriptor_and_slots_dissent_never_serves():
    class Custom:
        symbol = "XAUUSD"
        bid = 4000.0
        ask = 4000.3
        timestamp = TS
        spread = 30
        note = _CustomDesc()

    class Flip:
        symbol = "XAUUSD"
        bid = 4000.0
        ask = 4000.3
        timestamp = TS
        spread = 30
        note = _FlipDesc()

    class Slotted:
        __slots__ = ("ask", "bid", "note", "spread",
                     "symbol", "timestamp")

        def __init__(self):
            self.symbol = "XAUUSD"
            self.bid = 4000.0
            self.ask = 4000.3
            self.timestamp = TS
            self.spread = 30
            self.note = "feed disconnected"

    for record in (Custom(), Flip(), Slotted()):
        assert not _wt_serves(record), type(record).__name__
    # Dissent past 500 stored attrs is still judged.
    tick = _wt_tick()
    for i in range(600):
        setattr(tick, f"field{i}", "ok")
    tick.zz_note = "feed disconnected"
    assert not _wt_serves(tick)


def test_stream_nested_dissent_refuses_reply():
    good = _candle()
    for extra in ({"meta": {"complete": False}},
                  {"meta": ["feed disconnected"]},
                  {"note": b"feed disconnected"}):
        assert len(candles_to_frame(
            [good, extra], expected_symbol="XAUUSD")) == 0, extra

    def gen():
        yield good
        yield {"meta": {"complete": False}}

    assert len(candles_to_frame(
        gen(), expected_symbol="XAUUSD")) == 0
    assert len(candles_to_frame(
        [good], expected_symbol="XAUUSD")) == 1


# --- evil string tz offsets ------------------------------------------

def test_subminute_and_beyond_max_offsets_refused(tmp_path):
    base = (NOW - timedelta(hours=13)).strftime(
        "%Y-%m-%dT%H:%M:%S")
    for i, offset in enumerate(
            ("+00:00:30", "+14:00:01", "-12:00:30")):
        assert not _logs(tmp_path / f"o{i}",
                         _tick(time=base + offset)), offset
    for i, offset in enumerate(("+14:00", "+05:45", "-12:00")):
        assert _logs(tmp_path / f"ok{i}",
                     _tick(time=base + offset)), offset


# --- append write-through: same-size tail rewrite --------------------

def test_same_size_mtime_restored_tail_rewrite_not_appended(
        tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    t0 = NOW - timedelta(seconds=120)
    assert logger.log(_tick(time=t0))
    path = tmp_path / f"mt5_ticks_{t0:%Y%m%d}.csv"
    before = path.stat()
    text = path.read_bytes()
    forged = text.replace(
        t0.isoformat().encode(),
        (t0 + timedelta(seconds=60)).isoformat().encode())
    assert len(forged) == len(text) and forged != text
    path.write_bytes(forged)
    os.utime(path, ns=(before.st_atime_ns,
                       before.st_mtime_ns))
    # t0+30 inverts against the rewritten tail t0+60.
    assert not logger.log(_tick(
        time=t0 + timedelta(seconds=30), bid=4000.1,
        ask=4000.4))
    assert path.read_bytes() == forged


def test_symlink_day_file_never_written_through(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n")
    os.symlink(victim,
               tmp_path / f"mt5_ticks_{NOW:%Y%m%d}.csv")
    assert not _logs(tmp_path, _tick())
    assert victim.read_text() == "keep\n"


# --- secret dress: export paths + WT error detail --------------------

class _Feed:
    symbol = "XAUUSD"

    def ticks_range(self, start, end):
        return pd.DataFrame({
            "time": [int(start.timestamp()) + 60],
            "bid": [4000.0], "ask": [4000.3], "volume": [1]})


def test_secret_named_export_paths_refused(tmp_path):
    for name in (".env", ".env.local", "id_rsa",
                 "id_ed25519", "cGFzc3dvcmQ.csv",
                 "kzhhdliw.csv"):
        out = tmp_path / name
        with pytest.raises(ValueError):
            export_tick_history(
                _Feed(), NOW - timedelta(hours=2), NOW, out)
        assert not out.exists(), name
    path, rows = export_tick_history(
        _Feed(), NOW - timedelta(hours=2), NOW,
        tmp_path / "ticks.csv")
    assert rows == 1 and Path(path).exists()


def test_fresh_secret_dress_never_leaks():
    lines = (
        f"pa55word={SECRET}",
        f"p@55w0rd={SECRET}",
        f"53cr37={SECRET}",
        f"kzhhdliw={SECRET}",
        f"client_assertion={SECRET}",
        f"sk_live_{SECRET}51H",
        f"whsec_{SECRET}",
        f"GOCSPX-{SECRET}",
        f"dop_v1_{SECRET}",
        f"shpat_{SECRET}",
    )
    for line in lines:
        assert SECRET not in _safe_detail(Exception(line)), line
    honest = _safe_detail(Exception(
        "token_count=42 session_open 4000 XAUUSD"))
    assert "token_count=42" in honest
    assert "XAUUSD" in honest


# --- frame dissent placement -----------------------------------------

def test_frame_dissent_beyond_200_attrs_tuple_column():
    rows = 250
    frame = pd.DataFrame({
        "time": [TS - 1000 + i for i in range(rows)],
        "bid": [4000.0] * rows, "ask": [4000.3] * rows,
        "note": ["ok"] * (rows - 1) + ["feed disconnected"]})
    assert len(normalize_tick_frame(
        frame, symbol="XAUUSD")) == 0
    frame = pd.DataFrame({
        "time": [TS - 60], "bid": [4000.0], "ask": [4000.3]})
    frame.attrs = {"note": "feed disconnected"}
    assert len(normalize_tick_frame(
        frame, symbol="XAUUSD")) == 0
    frame = pd.DataFrame({
        "time": [TS - 60], "bid": [4000.0], "ask": [4000.3],
        ("note", "x"): ["feed disconnected"]})
    assert len(normalize_tick_frame(
        frame, symbol="XAUUSD")) == 0
    honest = pd.DataFrame({
        "time": [TS - 60], "bid": [4000.0], "ask": [4000.3],
        "note": ["feed reconnected"]})
    assert len(normalize_tick_frame(
        honest, symbol="XAUUSD")) == 1


# --- honest capitalized fields serve ---------------------------------

def test_capitalized_fields_serve_beside_exact_refuse(tmp_path):
    assert _logs(tmp_path / "cap", {
        "Symbol": "XAUUSD", "Time": NOW, "Bid": 4000.0,
        "Ask": 4000.3, "Tick_Volume": 1})
    # Capitalized foreign symbol is judged, not dropped.
    assert not _logs(tmp_path / "capf", {
        "Symbol": "EURUSD", "Time": NOW, "Bid": 4000.0,
        "Ask": 4000.3})
    # Capitalized beside exact is a second claim.
    assert not _logs(tmp_path / "capt", _tick(Bid=1.0))
    frame = pd.DataFrame({
        "Time": [TS - 60], "Bid": [4000.0], "Ask": [4000.3],
        "Volume": [1], "Symbol": ["XAUUSD"]})
    assert len(normalize_tick_frame(
        frame, symbol="XAUUSD")) == 1
    twin = pd.DataFrame({
        "time": [TS - 60], "bid": [4000.0], "ask": [4000.3],
        "Bid": [1.0]})
    assert len(normalize_tick_frame(
        twin, symbol="XAUUSD")) == 0
    tick = NS(Symbol="XAUUSD", Bid=4000.0, Ask=4000.3,
              Timestamp=TS, Spread=30)
    assert _wt_serves(tick)
    candle = NS(Symbol="XAUUSD", Time=TS - 60, Open=4000.0,
                High=4001.0, Low=3999.0, Close=4000.5,
                Tick_Volume=1, Spread=30)
    assert len(candles_to_frame(
        [candle], expected_symbol="XAUUSD")) == 1
    assert not _wt_serves(_wt_tick(Bid=1.0))
