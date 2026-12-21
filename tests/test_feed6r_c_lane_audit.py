"""Feed round6 slice C: tick_log degenerate audit.

New shapes past feed2-5/data6: sub-resolution locked rows,
nanosecond stamps collapsing into divergent/duplicate export
rows, divergent prints inside a pending jump cluster, exact
re-sends confirming a jump / duplicating non-adjacently,
stored divergent/duplicate seed poison, hardlink and
symlinked-parent write-through, headerless blank day files,
lying subclasses (retain/keep_since/epoch/datetime), two
loggers interleaving an inversion, and export tmp swap.
"""
import os
import tempfile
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


def _rows(directory):
    files = sorted(Path(directory).glob("mt5_ticks_*.csv"))
    return files[0].read_text().strip().splitlines() if files else []


def test_subresolution_locked_row_never_warehoused(tmp_path):
    t = _now() - timedelta(minutes=1)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    # Distinct raw floats, one locked 5dp row (bid == ask).
    assert logger.log(_tick(t, 4000.000001,
                            ask=4000.000004)) is False
    assert logger.dropped_corrupt == 1
    assert logger.log(_tick(t, 4000.0)) is True
    logger.close()
    assert len(_rows(tmp_path)) == 2  # header + the real tick


def test_normalize_nanosecond_stamps_collapse_truthfully():
    t = pd.Timestamp(_now() - timedelta(minutes=5))
    for bids, want in (((4000.0, 4020.0, 4001.0), [4000.0, 4001.0]),
                       ((4000.0, 4000.0, 4001.0), [4000.0, 4001.0])):
        df = pd.DataFrame({
            "time": [t, t + pd.Timedelta(nanoseconds=500),
                     t + pd.Timedelta(seconds=1)],
            "bid": list(bids),
            "ask": [b + 0.3 for b in bids], "volume": [1, 1, 1]})
        out = normalize_tick_frame(df, symbol="XAUUSD")
        # Export stamps are microsecond-resolution: the ns print
        # is the same stamp, so divergent/exact rules judge it.
        assert out["bid"].tolist() == want
        assert out["time"].is_unique


def test_normalize_pending_jump_same_stamp_divergent_absent():
    t = _now() - timedelta(minutes=5)
    df = pd.DataFrame({
        "time": [t, t + timedelta(seconds=1),
                 t + timedelta(seconds=1),
                 t + timedelta(seconds=2),
                 t + timedelta(seconds=3)],
        "bid": [4000.0, 4600.0, 4650.0, 4601.0, 4602.0],
        "ask": [4000.3, 4600.3, 4650.3, 4601.3, 4602.3],
        "volume": [1] * 5})
    out = normalize_tick_frame(df, symbol="XAUUSD")
    # 4650 is divergent against the first print at its stamp;
    # it neither enters nor counts toward jump confirmation.
    assert out["bid"].tolist() == [4000.0, 4600.0, 4601.0, 4602.0]


def test_logger_jump_resend_and_nonadjacent_duplicate(tmp_path):
    t = _now() - timedelta(minutes=5)
    logger = TickLogger(tmp_path / "a", symbol="XAUUSD")
    assert logger.log(_tick(t, 4000.0)) is True
    # One jump print re-sent exactly is one print, never a
    # sustained cluster of three.
    for _ in range(3):
        assert logger.log(_tick(t + timedelta(seconds=1),
                                4600.0)) is False
    assert logger.log(_tick(t + timedelta(seconds=2),
                            4001.0)) is True
    logger.close()
    assert len(_rows(tmp_path / "a")) == 3

    logger = TickLogger(tmp_path / "b", symbol="XAUUSD")
    assert logger.log(_tick(t, 4000.0, tick_volume=1)) is True
    assert logger.log(_tick(t, 4001.0, tick_volume=1)) is True
    # Exact re-send of a non-tail print at the same stamp.
    assert logger.log(_tick(t, 4000.0, tick_volume=1)) is False
    assert logger.dropped_duplicate == 1
    logger.close()
    assert len(_rows(tmp_path / "b")) == 3


def test_seed_stored_divergent_or_duplicate_blocks(tmp_path):
    t = _now() - timedelta(hours=1)
    for name, second in (
            ("div", (f"XAUUSD,{t.isoformat()},4600.00000,"
                     "4600.30000,1,0,0.30000\n")),
            ("dup", (f"XAUUSD,{t.isoformat()},4000.00000,"
                     "4000.30000,1,0,0.30000\n"))):
        d = tmp_path / name
        d.mkdir()
        path = d / f"mt5_ticks_{t:%Y%m%d}.csv"
        path.write_text(
            HEADER
            + f"XAUUSD,{t.isoformat()},4000.00000,4000.30000,"
              "1,0,0.30000\n" + second)
        before = path.read_text()
        logger = TickLogger(d, symbol="XAUUSD")
        # Poisoned stored series: appending past it (or judging
        # real ticks against its tail) is refused, file intact.
        assert logger.log(_tick(t + timedelta(minutes=1),
                                4001.0)) is False
        logger.close()
        assert path.read_text() == before


def test_hardlink_and_symlinked_parent_never_written(tmp_path):
    now = _now()
    d = tmp_path / "wh"
    d.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text(HEADER)
    os.link(victim, d / f"mt5_ticks_{now:%Y%m%d}.csv")
    logger = TickLogger(d, symbol="XAUUSD")
    assert logger.log(_tick(now)) is False
    logger.close()
    assert victim.read_text() == HEADER

    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "link"
    link.symlink_to(outside, target_is_directory=True)
    logger = TickLogger(link / "sub", symbol="XAUUSD")
    assert logger.log(_tick(now)) is False
    logger.close()
    assert list(outside.rglob("*.csv")) == []
    # Prune through a symlinked parent deletes nothing outside.
    aged = outside / "mt5_ticks_20200101.csv"
    aged.write_text(HEADER)
    logger = TickLogger(link, symbol="XAUUSD")
    assert logger.prune() == []
    assert aged.exists()


def test_blank_day_file_never_headerless_append(tmp_path):
    now = _now()
    path = tmp_path / f"mt5_ticks_{now:%Y%m%d}.csv"
    path.write_text("\n  \n")
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(now)) is False
    logger.close()
    assert path.read_text() == "\n  \n"


def test_lying_subclasses_prune_epoch_datetime(tmp_path):
    now = _now()

    class EvilKeep(str):
        def __le__(self, other):
            return False

        def __ge__(self, other):
            return False

    class EvilInt(int):
        def __le__(self, other):
            return True

        def __ge__(self, other):
            return True

        def __sub__(self, other):
            return -99999

    recent = now - timedelta(days=10)
    keep = now - timedelta(days=60)
    for d in (recent, now):
        (tmp_path / f"mt5_ticks_{d:%Y%m%d}.csv").write_text(HEADER)
    logger = TickLogger(tmp_path, symbol="XAUUSD",
                        retain_days=EvilInt(30))
    assert logger.prune(
        keep_since_day=EvilKeep(keep.strftime("%Y%m%d"))) == []
    assert (tmp_path / f"mt5_ticks_{recent:%Y%m%d}.csv").exists()
    # A keep_since in the future is a corrupt span: no eviction.
    old = now - timedelta(days=90)
    (tmp_path / f"mt5_ticks_{old:%Y%m%d}.csv").write_text(HEADER)
    assert logger.prune(keep_since_day=(
        now + timedelta(days=5)).strftime("%Y%m%d")) == []
    assert (tmp_path / f"mt5_ticks_{old:%Y%m%d}.csv").exists()

    class EvilFloat(float):
        def __float__(self):
            return float(now.timestamp())

    stamp = now - timedelta(hours=2)
    df = pd.DataFrame(
        {"time": [EvilFloat(stamp.timestamp())],
         "bid": [4000.0], "ask": [4000.3], "volume": [1]},
        dtype=object)
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert out["time"].tolist() == [
        stamp.strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")]

    class EvilDT(datetime):
        def astimezone(self, tz=None):
            return now

    base = now - timedelta(hours=3)
    evil = EvilDT(base.year, base.month, base.day, base.hour,
                  base.minute, base.second, tzinfo=UTC)
    d = tmp_path / "dt"
    logger = TickLogger(d, symbol="XAUUSD")
    assert logger.log(_tick(evil)) is True
    logger.close()
    assert base.isoformat() in _rows(d)[1]


def test_two_loggers_interleaved_no_inversion(tmp_path):
    t = _now() - timedelta(minutes=5)
    first = TickLogger(tmp_path, symbol="XAUUSD")
    second = TickLogger(tmp_path, symbol="XAUUSD")
    assert first.log(_tick(t, 4000.0)) is True
    assert second.log(_tick(t + timedelta(minutes=2),
                            4002.0)) is True
    # The first logger's tail is stale: its earlier print must
    # not append after the second logger's newer row.
    assert first.log(_tick(t + timedelta(minutes=1),
                           4001.0)) is False
    assert first.dropped_out_of_order == 1
    # And it can still append genuinely newer ticks.
    assert first.log(_tick(t + timedelta(minutes=3),
                           4003.0)) is True
    first.close()
    second.close()
    bids = [ln.split(",")[2] for ln in _rows(tmp_path)[1:]]
    assert bids == ["4000.00000", "4002.00000", "4003.00000"]


def test_export_tmp_swap_never_writes_victim(tmp_path,
                                              monkeypatch):
    now = _now()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n")
    out_path = tmp_path / "out.csv"
    if os.name != "posix":
        # Non-POSIX path still creates via mkstemp and writes
        # through the held fd; swap the tmp name post-create.
        real_mkstemp = tempfile.mkstemp

        def swapping_mkstemp(*args, **kwargs):
            fd, name = real_mkstemp(*args, **kwargs)
            os.unlink(name)
            os.symlink(victim, name)
            return fd, name

        monkeypatch.setattr(tempfile, "mkstemp",
                            swapping_mkstemp)
    else:
        # POSIX path (data11c) creates the tmp by os.open
        # O_EXCL under a pinned dir fd — no mkstemp to swap.
        # Swap the tmp name for a victim symlink right after
        # creation: publish must refuse, never replace the
        # link itself into place as the export (battery68).
        real_open = os.open
        swapped = []

        def swapping_open(path, flags, mode=0o777, *,
                          dir_fd=None):
            fd = real_open(path, flags, mode, dir_fd=dir_fd)
            if dir_fd is not None and flags & os.O_EXCL \
                    and str(path).endswith(".tmp") \
                    and not swapped:
                swapped.append(path)
                os.unlink(path, dir_fd=dir_fd)
                os.symlink(victim, path, dir_fd=dir_fd)
            return fd

        monkeypatch.setattr(os, "open", swapping_open)

    class Feed:
        symbol = "XAUUSD"

        def ticks_range(self, start, end):
            return pd.DataFrame({
                "time": [now - timedelta(minutes=1)],
                "bid": [4000.0], "ask": [4000.3], "volume": [1]})

    with pytest.raises((ValueError, OSError)):
        export_tick_history(Feed(), now - timedelta(hours=1),
                            now, out_path)
    assert victim.read_text() == "keep\n"
    assert not out_path.exists() and not out_path.is_symlink()


def test_composed_log_readback_roundtrip_truth(tmp_path):
    t = _now() - timedelta(minutes=10)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    for i, bid in enumerate((4000.0, 4000.5, 4001.0, 4001.5)):
        assert logger.log(_tick(t + timedelta(seconds=i), bid,
                                tick_volume=i + 1)) is True
    logger.close()
    path = next(tmp_path.glob("mt5_ticks_*.csv"))
    frame = pd.read_csv(path)
    out = normalize_tick_frame(frame, symbol="XAUUSD")
    assert out["bid"].tolist() == [4000.0, 4000.5, 4001.0, 4001.5]
    assert out["tick_volume"].tolist() == [1, 2, 3, 4]
    # Restart appends continue the same series truthfully.
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(_tick(t + timedelta(seconds=4),
                            4002.0)) is True
    assert logger.log(_tick(t + timedelta(seconds=4),
                            4002.0)) is False  # exact re-send
    logger.close()
    assert len(_rows(tmp_path)) == 6
