"""Feed degenerate round 5, slice C: tick_log fail-closed audit.

New shapes past feed3/feed4: day-file symlink/FIFO write-through
and hang, label (CSV/formula) injection, sub-resolution duplicate
rows, warehouse-column volume loss on round-trip, first-symbol
corrupt relabeling, jump-anchor same-timestamp poisoning, a junk
newest day file hiding the monotonic floor, unlabeled appends into
a labeled file, BOM headers, and junk-typed prune/tick_csv_day.
"""
import os
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from goldenswing.feed.tick_log import (
    TickLogger,
    export_tick_history,
    normalize_tick_frame,
    tick_csv_day,
)

UTC = timezone.utc
HEADER = "symbol,time,bid,ask,tick_volume,real_volume,spread\n"


def _now():
    return datetime.now(UTC)


def _tick(t, bid=4000.0, **kw):
    return {"time": t, "bid": bid, "ask": bid + 0.3, **kw}


# ------------------------------------------------- day-file attacks

def test_day_file_symlink_never_written_through(tmp_path):
    now = _now()
    day = f"mt5_ticks_{now:%Y%m%d}.csv"
    # Dangling symlink: the target must not be created.
    target = tmp_path / "created.txt"
    (tmp_path / day).symlink_to(target)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(now)) is False
    assert logger.dropped_corrupt == 1
    logger.close()
    assert not target.exists()
    # Symlink to an empty victim: no header/row lands in it.
    victim = tmp_path / "victim.txt"
    victim.write_text("")
    (tmp_path / day).unlink()
    (tmp_path / day).symlink_to(victim)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(now)) is False
    logger.close()
    assert victim.read_text() == ""


@pytest.mark.skipif(not hasattr(os, "mkfifo"),
                    reason="FIFO shape is POSIX-only")
def test_day_file_fifo_and_dir_do_not_hang_or_raise(tmp_path):
    now = _now()
    day = f"mt5_ticks_{now:%Y%m%d}.csv"
    os.mkfifo(tmp_path / day)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(now)) is False  # was: open() blocked
    assert logger.dropped_corrupt == 1
    logger.close()
    (tmp_path / day).unlink()
    (tmp_path / day).mkdir()
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(now)) is False
    assert logger.dropped_corrupt == 1
    logger.close()


def test_label_injection_refused_logger_and_normalize(tmp_path):
    now = _now()
    for bad in ("XAU\nFAKE,2026,1,1,1,0,0", "=cmd|evil", 'X"AU',
                "XAU,USD", "@SUM(A1:A9)"):
        logger = TickLogger(tmp_path, symbol=bad)
        assert logger.log(_tick(now, symbol=bad)) is False
        logger.close()
    assert list(tmp_path.glob("mt5_ticks_*.csv")) == []
    df = pd.DataFrame({"time": [now - timedelta(minutes=1)],
                       "bid": [4000.0], "ask": [4000.3],
                       "volume": [1]})
    # An explicit corrupt label is not silently swapped for the
    # frame's own series or written into the export.
    assert len(normalize_tick_frame(df, symbol="=cmd|evil\nx")) == 0
    assert len(normalize_tick_frame(df, symbol="XAUUSDm")) == 1


# ------------------------------------------- normalize series choice

def test_normalize_first_symbol_corrupt_and_spaced_labels():
    now = _now()
    df = pd.DataFrame({
        "time": [now - timedelta(minutes=m) for m in (3, 2, 1)],
        "bid": [float("nan"), 4000.0, 4001.0],
        "ask": [4000.3, 4000.3, 4001.3],
        "symbol": ["XAGUSD", " XAUUSD ", "XAUUSD"],
        "volume": [1, 2, 3]})
    out = normalize_tick_frame(df)  # no caller label
    assert out["bid"].tolist() == [4000.0, 4001.0]
    assert set(out["symbol"]) == {"XAUUSD"}
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert out["bid"].tolist() == [4000.0, 4001.0]


def test_normalize_jump_print_does_not_anchor_same_stamp():
    t = _now() - timedelta(minutes=5)
    df = pd.DataFrame({
        "time": [t, t + timedelta(seconds=1),
                 t + timedelta(seconds=1), t + timedelta(seconds=2)],
        "bid": [4000.0, 4600.0, 4001.0, 4002.0],
        "ask": [4000.3, 4600.3, 4001.3, 4002.3], "volume": [1] * 4})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    # The lone jump print is dropped; the real print at its stamp
    # is not divergent against a print that never entered.
    assert out["bid"].tolist() == [4000.0, 4001.0, 4002.0]


def test_subresolution_duplicates_and_volume_dtype(tmp_path):
    t = _now() - timedelta(minutes=1)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(t, 4000.000001, tick_volume=1)) is True
    # Distinct raw floats, identical warehouse row: one print.
    assert logger.log(_tick(t, 4000.000002, tick_volume=1)) is False
    assert logger.dropped_duplicate == 1
    logger.close()
    lines = next(tmp_path.glob("*.csv")).read_text().strip().splitlines()
    assert len(lines) == 2
    df = pd.DataFrame({"time": [t, t],
                       "bid": [4000.000001, 4000.000002],
                       "ask": [4000.300001, 4000.300001],
                       "volume": [1, 1]})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert len(out) == 1
    assert out["tick_volume"].tolist() == [1]
    assert str(out["tick_volume"].dtype) == "int64"
    assert out["bid"].iloc[0] == pytest.approx(4000.0)


# ------------------------------------------------ floor / seed shapes

def test_junk_newest_day_does_not_hide_monotonic_floor(tmp_path):
    now = _now()
    t1 = now - timedelta(days=1)
    (tmp_path / f"mt5_ticks_{t1:%Y%m%d}.csv").write_text(
        HEADER + f"XAUUSD,{t1.isoformat()},4000.00000,4000.30000,"
                 "1,0,0.30000\n")
    # Newest day file is header-only junk for floor purposes.
    (tmp_path / f"mt5_ticks_{now:%Y%m%d}.csv").write_text(HEADER)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    older = now - timedelta(days=2)
    assert logger.log(_tick(older, 3999.0)) is False
    assert logger.dropped_out_of_order == 1
    assert not (tmp_path / f"mt5_ticks_{older:%Y%m%d}.csv").exists()
    logger.close()


def test_unlabeled_logger_refuses_labeled_file_and_bom(tmp_path):
    t = _now() - timedelta(hours=1)
    path = tmp_path / f"mt5_ticks_{t:%Y%m%d}.csv"
    path.write_text(
        HEADER + f"XAUUSD,{t.isoformat()},4000.00000,4000.30000,"
                 "1,0,0.30000\n")
    logger = TickLogger(tmp_path)  # no label of its own
    assert logger.log(_tick(t + timedelta(minutes=1), 4001.0)) is False
    logger.close()
    assert ",," not in path.read_text()
    # A BOM'd header (Windows round-trip) still seeds and appends.
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(t + timedelta(minutes=1), 4001.0)) is True
    logger.close()
    # An unlabeled logger does not strip a tick's own label either.
    bare = tmp_path / "bare"
    bare.mkdir()
    logger = TickLogger(bare)
    assert logger.log(_tick(t, symbol="EURUSD")) is False
    assert logger.dropped_foreign == 1
    logger.close()
    assert list(bare.glob("*.csv")) == []


def test_prune_and_day_name_junk_types_fail_closed(tmp_path):
    now = _now()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n")
    old = now - timedelta(days=90)
    (tmp_path / f"mt5_ticks_{old:%Y%m%d}.csv").symlink_to(victim)
    future = now + timedelta(days=5)
    (tmp_path / f"mt5_ticks_{future:%Y%m%d}.csv").write_text(HEADER)
    (tmp_path / f"mt5_ticks_{now:%Y%m%d}.csv").write_text(HEADER)
    logger = TickLogger(tmp_path, symbol="XAUUSD", retain_days=0)
    assert logger.prune(today=int(now.strftime("%Y%m%d"))) == []
    assert logger.prune(keep_since_day=20260101) == []
    deleted = logger.prune()
    # Only the aged symlink itself goes; its target and the
    # future/today files survive.
    assert deleted == [f"mt5_ticks_{old:%Y%m%d}.csv"]
    assert victim.read_text() == "keep\n"
    assert (tmp_path / f"mt5_ticks_{future:%Y%m%d}.csv").exists()
    assert (tmp_path / f"mt5_ticks_{now:%Y%m%d}.csv").exists()
    for junk in (123, None, b"mt5_ticks_20261215.csv", 20261215):
        assert tick_csv_day(junk) is None


# ------------------------------------------------------------- export

class _Feed:
    def __init__(self, df, symbol="XAUUSD"):
        self._df = df
        self.symbol = symbol

    def ticks_range(self, start, end):
        return self._df


def test_export_parent_file_and_label_injection(tmp_path):
    now = _now()
    df = pd.DataFrame({"time": [now - timedelta(minutes=30)],
                       "bid": [4000.0], "ask": [4000.3],
                       "volume": [3]})
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    with pytest.raises(ValueError):
        export_tick_history(_Feed(df), now - timedelta(hours=1), now,
                            blocker / "ticks.csv")
    prior = tmp_path / "ticks.csv"
    prior.write_text("PRIOR\n")
    _path, rows = export_tick_history(
        _Feed(df, symbol="=cmd|evil\nx"),
        now - timedelta(hours=1), now, prior)
    assert rows == 0 and prior.read_text() == "PRIOR\n"


def test_composed_log_read_normalize_export_no_poison(tmp_path):
    t = _now() - timedelta(hours=2)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    ticks = [
        _tick(t, 4000.0, tick_volume=7, real_volume=2),
        _tick(t + timedelta(seconds=1), float("nan")),
        _tick(t + timedelta(seconds=2), 4600.0),          # lone jump
        _tick(t + timedelta(seconds=3), 4001.0, tick_volume=5),
        _tick(t + timedelta(seconds=3), 4001.0, tick_volume=5),
        _tick(t + timedelta(seconds=4), 4002.0, symbol="EURUSD"),
        _tick(t + timedelta(seconds=5), 4002.0, tick_volume=9),
    ]
    assert logger.log_many(ticks) == 3
    logger.close()
    day_file = next(tmp_path.glob("mt5_ticks_*.csv"))
    frame = pd.read_csv(day_file)
    norm = normalize_tick_frame(frame, symbol="XAUUSD")
    # Warehouse columns round-trip: volumes are not zeroed.
    assert norm["bid"].tolist() == [4000.0, 4001.0, 4002.0]
    assert norm["tick_volume"].tolist() == [7, 5, 9]
    assert norm["real_volume"].tolist() == [2, 0, 0]
    out = tmp_path / "export.csv"
    path, rows = export_tick_history(
        _Feed(frame), t - timedelta(minutes=1),
        t + timedelta(minutes=1), out)
    assert rows == 3
    exported = pd.read_csv(path)
    assert exported["bid"].tolist() == [4000.0, 4001.0, 4002.0]
    assert exported["tick_volume"].tolist() == [7, 5, 9]
    assert set(exported["symbol"]) == {"XAUUSD"}
