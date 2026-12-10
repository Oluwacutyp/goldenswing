"""Failing-first tests for /export_all (GS export-all lane).

The command exports every timeframe the engine owns (M1, M3, M5,
M15, M30, H1, H2, H4, D1) plus ticks, from the live MT5 feed, as
one ZIP.  The feed is faked in-memory (never live MT5); the real
feed method ``MT5Feed.bars_range`` is covered by a feed test at
the bottom using a FakeMT5 with a proper copy_rates_range.

Content tests call ``build_export_all`` directly with a fixed
``now`` (so closed-bars assertions are deterministic); handler
tests go through ``MT5_COMMANDS["/export_all"]``.
"""
from __future__ import annotations

import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from goldenswing.alerts.commands import CommandContext
from goldenswing.execution.mt5_commands import MT5_COMMANDS

TF_MINUTES = {"M1": 1, "M3": 3, "M5": 5, "M15": 15, "M30": 30,
              "H1": 60, "H2": 120, "H4": 240, "D1": 1440}
ALL_TFS = ("M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4", "D1")
BAR_COLUMNS = ["time", "open", "high", "low", "close", "volume",
               "real_volume", "spread"]
TICK_COLUMNS = ["symbol", "time", "bid", "ask", "tick_volume",
                "real_volume", "spread"]

NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)


def _bars_for(tf, start, end, base=3780.0):
    """Deterministic bars at TF boundaries with opens in [start, end)."""
    mins = TF_MINUTES[tf]
    first = start.replace(second=0, microsecond=0)
    off = (first.hour * 60 + first.minute) % mins
    if off:
        first += timedelta(minutes=mins - off)
    n = int((end - first).total_seconds() // (mins * 60))
    if n <= 0:
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume",
                     "real_volume", "spread"],
            index=pd.DatetimeIndex([], tz="UTC", name="_ts"))
    idx = pd.date_range(first, periods=n, freq=f"{mins}min", tz="UTC")
    i = np.arange(n, dtype=float)
    p = base + i * 0.01
    return pd.DataFrame({
        "open": p, "high": p + 0.15, "low": p - 0.10, "close": p + 0.05,
        "volume": 100 + (i % 37).astype(int), "real_volume": 0,
        "spread": 30}, index=idx)


class FakeExportFeed:
    """In-memory bars + ticks for a requested window.

    ``bars_range`` returns bars with opens in [start, end) — the
    last bar is the still-forming one whenever the window reaches
    ``now`` (its open + TF > now), so the builder's closed-only
    rule must drop it.  ``ticks_range`` returns a few ticks per
    minute in the raw MT5 shape ``normalize_tick_frame`` expects.
    """

    def __init__(self, *, now=NOW, symbol="XAUUSD", fail_tf=None):
        self.cfg = SimpleNamespace(symbol=symbol)
        self.now = now
        self.fail_tf = fail_tf
        self.calls = []

    def bars_range(self, tf, start, end):
        self.calls.append(("bars_range", tf, start, end))
        if self.fail_tf == tf:
            raise RuntimeError(f"terminal refused {tf}")
        return _bars_for(tf, start, end)

    def ticks_range(self, start, end):
        self.calls.append(("ticks_range", start, end))
        times = pd.date_range(start, end, freq="30s", tz="UTC",
                              inclusive="left")
        if len(times) == 0:
            return pd.DataFrame(
                columns=["time", "bid", "ask", "volume", "flags"])
        return pd.DataFrame({
            "time": (times.astype("int64") // 10 ** 9),
            "bid": 3780.0,
            "ask": 3780.30,
            "volume": 1,
            "flags": 0,
        })


def _ctx(tmp_path, feed):
    return CommandContext(reports_dir=tmp_path / "reports", feed=feed)


def _fn():
    return MT5_COMMANDS["/export_all"][1]


def _build(feed, tmp_path, from_dt, to_dt, tick_days):
    from goldenswing.execution.mt5_commands import build_export_all
    return build_export_all(
        feed, tmp_path / "reports", from_dt=from_dt, to_dt=to_dt,
        tick_days=tick_days, now=NOW)


def _zip_members(zip_path):
    assert zip_path.exists()
    assert zip_path.suffix == ".zip"
    with zipfile.ZipFile(zip_path) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def _d(s):
    return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)


# ------------------------------------------------------------ registration
def test_export_all_registered_in_mt5_commands():
    assert "/export_all" in MT5_COMMANDS
    assert MT5_COMMANDS["/export_all"][0]  # description shown in help


# ------------------------------------------------------------ argument parsing
def test_export_all_defaults_cover_december_to_today(tmp_path):
    feed = FakeExportFeed()
    ctx = _ctx(tmp_path, feed)
    res = _fn()(ctx, [])
    assert res.document is not None, res.text
    # The default range starts 2025-12-01 and ends today (UTC).
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    assert "20251201" in Path(res.document).name
    assert today in Path(res.document).name
    # M1 was fetched from Dec 2025 (multi-month chunking: more
    # than one bars_range call for M1).
    m1_calls = [c for c in feed.calls
                if c[0] == "bars_range" and c[1] == "M1"]
    assert len(m1_calls) > 1
    assert m1_calls[0][2] <= datetime(2025, 12, 1, tzinfo=timezone.utc)
    assert "tick" in (res.caption or "").lower()


def test_export_all_explicit_dates_and_tick_days(tmp_path):
    feed = FakeExportFeed()
    ctx = _ctx(tmp_path, feed)
    res = _fn()(ctx, ["2026-11-15", "2026-12-10", "3"])
    assert res.document is not None, res.text
    assert "20261115" in Path(res.document).name
    assert "20261210" in Path(res.document).name
    tick_calls = [c for c in feed.calls if c[0] == "ticks_range"]
    assert len(tick_calls) == 3  # one per tick day


def test_export_all_tick_days_capped_at_7(tmp_path):
    feed = FakeExportFeed()
    ctx = _ctx(tmp_path, feed)
    res = _fn()(ctx, ["2026-12-01", "2026-12-10", "30"])
    assert res.document is not None, res.text
    tick_calls = [c for c in feed.calls if c[0] == "ticks_range"]
    assert len(tick_calls) == 7  # clamped to the /ticks cap


def test_export_all_bad_input_returns_usage(tmp_path):
    feed = FakeExportFeed()
    ctx = _ctx(tmp_path, feed)
    fn = _fn()
    for bad in (["not-a-date"], ["2026-12-10", "2026-12-01"],
                ["2026-12-01", "2026-12-10", "abc"],
                ["2026-12-01", "2026-12-10", "0"],
                ["2026-12-01", "2026-12-10", "-2"]):
        res = fn(ctx, bad)
        assert "usage" in (res.text or ""), bad
        assert res.document is None


# ------------------------------------------------------------ zip contents
def test_export_all_zip_has_one_csv_per_timeframe(tmp_path):
    feed = FakeExportFeed()
    zip_path, _manifest = _build(
        feed, tmp_path, _d("2026-11-15"), _d("2026-12-11"), 1)
    members = _zip_members(zip_path)
    names = sorted(members)
    assert len(names) == 10  # 9 timeframes + ticks
    for tf in ALL_TFS:
        assert any(f"-{tf}-" in n for n in names), tf
    assert any("ticks" in n for n in names)
    for tf in ALL_TFS:
        data = members[next(n for n in names if f"-{tf}-" in n)]
        df = pd.read_csv(pd.io.common.BytesIO(data))
        assert list(df.columns) == BAR_COLUMNS, tf
        assert len(df) > 0, tf
    tick_data = members[next(n for n in names if "ticks" in n)]
    tdf = pd.read_csv(pd.io.common.BytesIO(tick_data))
    assert list(tdf.columns) == TICK_COLUMNS
    assert len(tdf) > 0


def test_export_all_closed_bars_only(tmp_path):
    # The range ends at NOW, so the last bar of every TF is the
    # still-forming one and must be excluded from every CSV.
    feed = FakeExportFeed()
    zip_path, _manifest = _build(
        feed, tmp_path, _d("2026-12-01"), _d("2026-12-11"), 1)
    members = _zip_members(zip_path)
    for tf in ALL_TFS:
        data = members[next(n for n in members if f"-{tf}-" in n)]
        df = pd.read_csv(pd.io.common.BytesIO(data))
        ts = pd.to_datetime(df["time"], utc=True)
        # Every bar's window has closed by NOW.
        assert (ts + pd.Timedelta(minutes=TF_MINUTES[tf])
                <= NOW).all(), tf
    # And the raw fake really did serve a forming bar (the test
    # would be vacuous otherwise): M1's last served open is
    # within the last minute before NOW.
    raw = feed.bars_range("M1", datetime(2026, 12, 10, tzinfo=timezone.utc),
                          NOW + timedelta(minutes=1))
    assert raw.index[-1] + pd.Timedelta(minutes=1) > NOW


def test_export_all_derived_frames_match_source(tmp_path):
    # H2 is the 2h aggregation of H1; M3 the 3min aggregation of
    # M1 — same bars, same closes, on the derived boundaries.
    feed = FakeExportFeed()
    zip_path, _manifest = _build(
        feed, tmp_path, _d("2026-12-01"), _d("2026-12-11"), 1)
    members = _zip_members(zip_path)

    def _frame(tf):
        data = members[next(n for n in members if f"-{tf}-" in n)]
        df = pd.read_csv(pd.io.common.BytesIO(data))
        df["time"] = pd.to_datetime(df["time"], utc=True)
        return df.set_index("time").sort_index()

    h1, h2 = _frame("H1"), _frame("H2")
    m1, m3 = _frame("M1"), _frame("M3")
    # Derived opens sit on even hours / 3-minute boundaries.
    assert (h2.index.minute == 0).all()
    assert (h2.index.hour % 2 == 0).all()
    assert ((m3.index.minute % 3 == 0)
            & (m3.index.second == 0)).all()
    # Derived closes agree with the source's last close in window.
    assert h2["close"].iloc[-1] == h1["close"].iloc[-1]
    assert m3["close"].iloc[-1] == m1["close"].iloc[-1]
    # Derived bars never exceed the source's span.
    assert h2.index[0] >= h1.index[0]
    assert m3.index[0] >= m1.index[0]


def test_export_all_tick_csv_matches_export_tick_history_shape(tmp_path):
    from goldenswing.feed.tick_log import export_tick_history

    feed = FakeExportFeed()
    zip_path, _manifest = _build(
        feed, tmp_path, _d("2026-12-01"), _d("2026-12-11"), 1)
    members = _zip_members(zip_path)
    tick_data = members[next(n for n in members if "ticks" in n)]
    got = pd.read_csv(pd.io.common.BytesIO(tick_data))
    # Same shape the /ticks path produces for the same window.
    expect_path, _rows = export_tick_history(
        feed, NOW - timedelta(days=1), NOW,
        tmp_path / "expect-ticks.csv")
    expect = pd.read_csv(expect_path)
    assert list(got.columns) == list(expect.columns)
    assert list(got["time"]) == list(expect["time"])
    assert list(got["bid"]) == list(expect["bid"])


# ------------------------------------------------------------ pre-flight
def test_export_all_preflight_refuses_oversize(tmp_path):
    feed = FakeExportFeed()
    ctx = _ctx(tmp_path, feed)
    # A 25-year range cannot fit the Telegram document cap.
    res = _fn()(ctx, ["2000-01-01", "2026-12-10", "7"])
    assert res.document is None
    assert "too large" in (res.text or "").lower() \
        or "exceed" in (res.text or "").lower()
    # Nothing was fetched: the refusal happens before any fetch.
    assert feed.calls == []


def test_export_all_preflight_refuses_7_tick_days_on_full_range(tmp_path):
    # A full year of bars + 7 days of ticks is over the cap on
    # the grounded estimate (ticks alone are ~26MB/day raw).
    feed = FakeExportFeed()
    ctx = _ctx(tmp_path, feed)
    res = _fn()(ctx, ["2025-12-01", "2026-12-10", "7"])
    assert res.document is None
    assert feed.calls == []


# ------------------------------------------------------------ failure honesty
def test_export_all_no_feed_is_clean_error(tmp_path):
    ctx = _ctx(tmp_path, feed=None)
    res = _fn()(ctx, ["2026-12-01", "2026-12-10", "1"])
    assert res.document is None
    assert "live MT5 feed" in (res.text or "")


def test_export_all_feed_failure_is_clean_error_no_partial_zip(tmp_path):
    feed = FakeExportFeed(fail_tf="H4")
    ctx = _ctx(tmp_path, feed)
    res = _fn()(ctx, ["2026-12-01", "2026-12-10", "1"])
    assert res.document is None
    assert "H4" in (res.text or "")
    assert "failed" in (res.text or "").lower()
    # No zip was produced, and no stray CSVs are left behind.
    assert list((tmp_path / "reports").glob("*.zip")) == []
    assert list((tmp_path / "reports").rglob("*.csv")) == []


# ------------------------------------------------------------ feed: bars_range
def test_feed_bars_range_returns_window(tmp_path):
    """MT5Feed.bars_range: the new range fetch the command uses."""
    from mt5_fakes import FakeMT5

    from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig

    class RangeFakeMT5(FakeMT5):
        def copy_rates_range(self, symbol, timeframe, start, end):
            # Bars at TF intervals across the requested window.
            import numpy as np
            tf = self._TF_BY_CONST.get(int(timeframe), "H1")
            sec = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
                   "H1": 3600, "H4": 14400, "D1": 86400}[tf]
            s = int(start.timestamp())
            e = int(end.timestamp())
            rows = []
            t = s - (s % sec)
            i = 0
            while t < e:
                p = 2000.0 + i * 0.10
                rows.append((t, p, p + 0.15, p - 0.10, p + 0.05,
                             100 + (i % 37), 0, 30))
                t += sec
                i += 1
            return np.array(rows, dtype=[
                ("time", "i8"), ("open", "f8"), ("high", "f8"),
                ("low", "f8"), ("close", "f8"), ("tick_volume", "i8"),
                ("real_volume", "i8"), ("spread", "i8")])

    feed = MT5Feed(MT5FeedConfig(), mt5_module=RangeFakeMT5())
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = datetime(2026, 12, 4, tzinfo=timezone.utc)
    frame = feed.bars_range("H1", start, end)
    assert list(frame.columns) == ["open", "high", "low", "close",
                                   "volume", "real_volume", "spread"]
    assert len(frame) == 72  # 3 days of hourly bars
    assert frame.index[0] == pd.Timestamp(start)
    assert frame.index[-1] < pd.Timestamp(end)
    assert frame.index.tz is not None
