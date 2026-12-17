"""Feed round7 slice C: tick_log degenerate audit.

New shapes past feed2-6r: respelled symbol keys/columns and
lying-strip symbol labels relabeling a foreign series, tick
callbacks mutating the logger label / swapping the warehouse
dir or export parent mid-call (TOCTOU), seed->open and
torn-tail-truncate file swaps (inversion / victim truncation),
stored non-canonical rows (sub-resolution locked, underscore/
exponent/space numerics, respelled stamps) seeding the tail,
divergent volume aliases, and prune(today=future) evicting
the real today.
"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from goldenswing.feed.tick_log import (
    TickLogger,
    export_tick_history,
    normalize_tick_frame,
)

UTC = timezone.utc
HEADER = "symbol,time,bid,ask,tick_volume,real_volume,spread\n"


def _now():
    return datetime.now(UTC).replace(microsecond=0)


def _tick(t, bid=4000.0, **kw):
    return {"time": t, "bid": bid,
            "ask": kw.pop("ask", bid + 0.3), **kw}


class _EvilStrip(str):
    def strip(self, *args):
        return "XAUUSD"


def test_respelled_and_lying_symbol_never_relabels_foreign(tmp_path):
    t = _now() - timedelta(minutes=5)
    logger = TickLogger(tmp_path / "a", symbol="XAUUSD")
    # Respelled label key: a foreign tick must not enter under
    # the logger's label just because "symbol" is misspelled.
    assert logger.log(_tick(t, Symbol="EURUSD")) is False
    assert logger.log(_tick(t, **{" symbol ": "EURUSD"})) is False
    # Lying strip(): underlying label is EURUSD, claimed XAUUSD.
    assert logger.log(_tick(t, symbol=_EvilStrip("EURUSD"))) is False
    assert logger.log(_tick(t, symbol="XAUUSD")) is True
    logger.close()
    rows = next((tmp_path / "a").glob("*.csv")).read_text()
    assert rows.count("\n") == 2 and "EURUSD" not in rows
    # Logger label itself: underlying injection, strip claims clean.
    logger = TickLogger(tmp_path / "b", symbol=_EvilStrip("=cmd|evil"))
    assert logger.log(_tick(t)) is False
    logger.close()
    assert list((tmp_path / "b").glob("*.csv")) == []
    # Normalize: respelled Symbol column / lying cell / label arg.
    df = pd.DataFrame({"time": [t], "bid": [4000.0],
                       "ask": [4000.3], "volume": [1],
                       "Symbol": ["EURUSD"]})
    assert len(normalize_tick_frame(df, symbol="XAUUSD")) == 0
    df = pd.DataFrame(
        {"time": [t], "bid": [4000.0], "ask": [4000.3],
         "volume": [1], "symbol": [_EvilStrip("EURUSD")]},
        dtype=object)
    assert len(normalize_tick_frame(df, symbol="XAUUSD")) == 0
    df = pd.DataFrame({"time": [t], "bid": [4000.0],
                       "ask": [4000.3], "volume": [1]})
    assert len(normalize_tick_frame(
        df, symbol=_EvilStrip("=cmd|evil"))) == 0
    assert len(normalize_tick_frame(df, symbol="XAUUSD")) == 1


def test_tick_callback_mutation_and_dir_swap_never_writes(tmp_path):
    t = _now() - timedelta(minutes=5)
    logger = TickLogger(tmp_path / "a", symbol="XAUUSD")

    class Mutating(dict):
        def get(self, key, default=None):
            if key == "bid":
                logger.symbol = "=cmd|evil"
            return super().get(key, default)

    assert logger.log(Mutating(_tick(t))) is False
    logger.close()
    assert list((tmp_path / "a").glob("*.csv")) == []

    warehouse = tmp_path / "wh"
    warehouse.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    logger = TickLogger(warehouse, symbol="XAUUSD")

    class Swapping(dict):
        def get(self, key, default=None):
            if key == "bid" and not getattr(self, "done", False):
                self.done = True
                warehouse.rename(tmp_path / "wh_real")
                warehouse.symlink_to(outside,
                                     target_is_directory=True)
            return super().get(key, default)

    # Dir swapped for a symlink after the entry check: the tick
    # must not write through it into outside the warehouse.
    assert logger.log(Swapping(_tick(t))) is False
    logger.close()
    assert list(outside.rglob("*.csv")) == []


def test_seed_open_and_truncate_swaps_never_invert_or_truncate(
        tmp_path, monkeypatch):
    t = _now() - timedelta(minutes=5)
    # Seed -> open swap: day file replaced by a newer-tail file
    # between seeding and append; appending would invert it.
    d = tmp_path / "a"
    d.mkdir()
    path = d / f"mt5_ticks_{t:%Y%m%d}.csv"
    path.write_text(
        HEADER + f"XAUUSD,{t.isoformat()},4000.00000,4000.30000,"
                 "1,0,0.30000\n")
    real_open = os.open
    swapped = []

    def swap_open(file, flags, *args, **kwargs):
        if flags & os.O_WRONLY and not swapped:
            swapped.append(1)
            path.unlink()
            fut = t + timedelta(minutes=4)
            path.write_text(
                HEADER + f"XAUUSD,{fut.isoformat()},4000.00000,"
                         "4000.30000,1,0,0.30000\n")
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_open)
    logger = TickLogger(d, symbol="XAUUSD")
    assert logger.log(_tick(t + timedelta(seconds=1), 4001.0)) \
        is False
    logger.close()
    monkeypatch.undo()
    lines = path.read_text().strip().splitlines()
    assert len(lines) == 2 and "4001" not in lines[1]

    # Torn-tail truncate swap: day file replaced by a hardlink
    # to a victim between lstat and truncate.
    d = tmp_path / "b"
    d.mkdir()
    path = d / f"mt5_ticks_{t:%Y%m%d}.csv"
    path.write_text(
        HEADER + f"XAUUSD,{t.isoformat()},4000.00000,4000.30000,"
                 "1,0,0.30000\nTORN-PARTIAL")
    victim = tmp_path / "victim.txt"
    victim.write_text("V" * 200 + "\n")
    swapped.clear()

    def trunc_open(file, flags, *args, **kwargs):
        if flags & os.O_RDWR and not swapped:
            swapped.append(1)
            path.unlink()
            os.link(victim, path)
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", trunc_open)
    logger = TickLogger(d, symbol="XAUUSD")
    assert logger.log(_tick(t + timedelta(seconds=1), 4001.0)) \
        is False
    logger.close()
    monkeypatch.undo()
    assert victim.read_text() == "V" * 200 + "\n"


def test_stored_noncanonical_rows_never_seed(tmp_path):
    t = _now() - timedelta(hours=1)
    rows = {
        # Sub-resolution locked row: rounds to bid == ask.
        "subres": (f"XAUUSD,{t.isoformat()},4000.000001,"
                   "4000.000004,1,0,0.00000\n"),
        "under": (f"XAUUSD,{t.isoformat()},4_000.00000,"
                  "4000.30000,1,0,0.30000\n"),
        "exp": (f"XAUUSD,{t.isoformat()},4e3,4000.30000,"
                "1,0,0.30000\n"),
        "space": (f"XAUUSD,{t.isoformat()}, 4000.00000 ,"
                  "4000.30000,1,0,0.30000\n"),
        "volfloat": (f"XAUUSD,{t.isoformat()},4000.00000,"
                     "4000.30000,1.0,0,0.30000\n"),
        "stamp": (f"XAUUSD,{t.strftime('%Y-%m-%d %H:%M:%S')}"
                  "+00:00,4000.00000,4000.30000,1,0,0.30000\n"),
        "offset": (f"XAUUSD,{(t + timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M:%S')}"
                   "+02:00,4000.00000,4000.30000,1,0,0.30000\n"),
    }
    for name, row in rows.items():
        d = tmp_path / name
        d.mkdir()
        path = d / f"mt5_ticks_{t:%Y%m%d}.csv"
        path.write_text(HEADER + row)
        before = path.read_text()
        logger = TickLogger(d, symbol="XAUUSD")
        # The logger never writes this shape: corrupt stored
        # series is blocked, never appended past or served.
        assert logger.log(_tick(t + timedelta(minutes=1),
                                4001.0)) is False, name
        logger.close()
        assert path.read_text() == before, name


def test_divergent_volume_aliases_are_absent_not_picked(tmp_path):
    t = _now() - timedelta(minutes=5)
    df = pd.DataFrame({
        "time": [t, t + timedelta(seconds=1)],
        "bid": [4000.0, 4001.0], "ask": [4000.3, 4001.3],
        "volume": [1, 7], "tick_volume": [999, 7],
        "volume_real": [2, 3], "real_volume": [888, 3]})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    # Divergent alias claims: absent (0), never a silent pick;
    # agreeing aliases keep their value.
    assert out["tick_volume"].tolist() == [0, 7]
    assert out["real_volume"].tolist() == [0, 3]
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(t, volume=999, tick_volume=1)) is True
    assert logger.log(_tick(t + timedelta(seconds=1), 4001.0,
                            volume=5)) is True
    logger.close()
    lines = next(tmp_path.glob("*.csv")).read_text() \
        .strip().splitlines()[1:]
    assert [ln.split(",")[4] for ln in lines] == ["0", "5"]


def test_prune_future_today_and_export_parent_swap(tmp_path):
    now = _now()
    logger = TickLogger(tmp_path / "wh", symbol="XAUUSD",
                        retain_days=0)
    assert logger.log(_tick(now)) is True
    logger.close()
    today_file = next((tmp_path / "wh").glob("*.csv"))
    # A claimed today in the future is a corrupt span: it must
    # not evict the real today's file.
    assert logger.prune(today=(now + timedelta(days=10))
                        .strftime("%Y%m%d")) == []
    assert today_file.exists()

    parent = tmp_path / "exp"
    parent.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    class Feed:
        symbol = "XAUUSD"

        def ticks_range(self, start, end):
            parent.rename(tmp_path / "exp_real")
            parent.symlink_to(outside, target_is_directory=True)
            return pd.DataFrame({
                "time": [now - timedelta(minutes=1)],
                "bid": [4000.0], "ask": [4000.3], "volume": [1]})

    # Parent swapped for a symlink inside the feed callback,
    # after the entry checks: nothing publishes outside.
    with pytest.raises((ValueError, OSError)):
        export_tick_history(Feed(), now - timedelta(hours=1),
                            now, parent / "out.csv")
    assert list(outside.rglob("*")) == []


def test_composed_write_readback_export_honest(tmp_path):
    t = _now() - timedelta(minutes=10)
    logger = TickLogger(tmp_path / "wh", symbol="XAUUSD")
    assert logger.log(_tick(t, 4000.0, tick_volume=7)) is True
    assert logger.log(_tick(t + timedelta(seconds=1), 4000.5,
                            Symbol="EURUSD")) is False
    assert logger.log(_tick(t + timedelta(seconds=1), 4000.5,
                            tick_volume=8)) is True
    assert logger.log(_tick(t + timedelta(seconds=2), 4001.0,
                            tick_volume=9)) is True
    logger.close()
    frame = pd.read_csv(next((tmp_path / "wh").glob("*.csv")))
    out = normalize_tick_frame(frame, symbol="XAUUSD")
    assert out["bid"].tolist() == [4000.0, 4000.5, 4001.0]
    assert out["tick_volume"].tolist() == [7, 8, 9]
    assert set(out["symbol"]) == {"XAUUSD"}

    class Feed:
        symbol = "XAUUSD"

        def ticks_range(self, start, end):
            return frame

    path, rows = export_tick_history(
        Feed(), t - timedelta(minutes=1),
        t + timedelta(minutes=1), tmp_path / "export.csv")
    assert rows == 3
    exported = pd.read_csv(path)
    assert exported["bid"].tolist() == [4000.0, 4000.5, 4001.0]
    assert exported["tick_volume"].tolist() == [7, 8, 9]
    assert Path(path).read_text().count("EURUSD") == 0
