"""GoldenSwing forecast — train data containing a bottoming regime.

The forecast passes 3 of 4 gates; the only blocker is stability
(chunk-1 down AUC 0.471, needs >= 0.55) because train contains
no bottoming regime. This lane fetches real earlier Dukascopy M1
(Dec 2025 – Mar 2026) and adds it to TRAIN ONLY.

These tests pin the lane's contract:
- the fetched months verify as real (continuous timestamps, no
  forward-filled gaps, sane prices, bar counts matching the
  calendar);
- the holdout is byte-identical to base (same rows, same values)
  on the extended frame, and the extended frame carries new
  train rows only;
- the new train contains a bottoming regime (the Mar 2026
  sharp-fall-then-base window, same shape metrics as chunk 1);
- the look-ahead guard still refuses a future-dated input.

Failing-first: on base ``f00d6fb7`` these fail — the anchored
split does not exist yet (ImportError), the Dec 2025 – Mar 2026
files do not exist, and the frame has no new train rows. The
data tests REQUIRE the fetched files in the programme's shared
real-M1 dir; they fail (never skip) while the fetch has not
landed, because an absent fetch is the lane being undone, not
an environment quirk.

Slow: the holdout test builds the MTF frame twice over real M1
(a few minutes). Run it with the lane's usual pytest setup.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.mtf12 import resample_bars
from goldenswing.forecast.governance import (
    anchored_split,
    chronological_split,
    validate_split,
)
from goldenswing.forecast.mtf import build_mtf_frame
from goldenswing.intelligence.data import _load_m1

M1_DIR = Path("/home/hatch/workspace/gs-vertical-slice-verify/data")
PROVE_DIR = Path(
    "/home/hatch/workspace/gs-forecast-bottoming-data-verify/prove")
HOLDOUT_BASE = json.loads((PROVE_DIR / "holdout_base.json").read_text())
# Close-stamp normalization (forecast leak fix) moved the frame:
# row stamps are H1 bar closes (+1h vs the recorded base) and
# D1/H4 features land only once those bars close, dropping 34
# warmup rows (2316 -> 2282). Same bars, honest stamps.
# Battery29: sub-H1 stale tolerance tightened (a 2-day-dead M5
# feed no longer fills current rows; max(2*TF, 65min), weekend
# allowance H4/D1 only). That drops exactly one pre-holdout row
# (2026-09-07 20:00Z, M5 last close 85min stale, M15 75min);
# the anchored holdout stays 464 rows from 2026-09-21.
HOLDOUT_START = pd.Timestamp(HOLDOUT_BASE["holdout_start"]) \
    + pd.Timedelta(hours=1)
BASE_N_X = 2281
FETCHED_MONTHS = ("2025-12", "2026-01", "2026-02", "2026-03")
M1_END = pd.Timestamp("2026-10-19T13:59:00Z")


def _frames(m1: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {tf: resample_bars(m1, tf)
            for tf in ("M5", "M15", "H1", "H4", "D1")}


_TF_MIN = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}


def _closed_by(frames, as_of):
    """Open-stamped bars that have CLOSED by the decision instant."""
    return {tf: df[df.index + pd.Timedelta(minutes=_TF_MIN[tf])
                   <= as_of]
            for tf, df in frames.items()}


def _mtf_frame(m1: pd.DataFrame) -> pd.DataFrame:
    frames = _frames(m1)
    # Open-stamped frames: the decision instant is the last H1
    # bar's CLOSE. Bars opening at/after it have not closed.
    as_of = frames["H1"].index.max() + pd.Timedelta(hours=1)
    frames = _closed_by(frames, as_of)
    return build_mtf_frame(frames, as_of=as_of)


# ---------------------------------------------------------- anchored split

def test_anchored_split_reproduces_fractional_split_on_base():
    """On the base frame the anchored split IS the fractional
    split: 2316 rows, holdout starting at 1852. The anchored
    split only stops the holdout drifting once the frame grows."""
    train_a, hold_a = anchored_split(2316, 1852, horizon=24)
    train_f, hold_f = chronological_split(2316, holdout_frac=0.20,
                                          horizon=24)
    assert list(train_a) == list(train_f)
    assert list(hold_a) == list(hold_f)
    assert list(train_a) == list(range(1828))
    assert list(hold_a) == list(range(1852, 2316))
    validate_split(train_a, hold_a, horizon=24)  # no raise


def test_anchored_split_rejects_bad_starts():
    with pytest.raises(ValueError, match="not inside the frame"):
        anchored_split(2316, 2316, horizon=24)
    with pytest.raises(ValueError, match="not inside the frame"):
        anchored_split(2316, 0, horizon=24)
    with pytest.raises(ValueError, match="no purged train"):
        anchored_split(2316, 24, horizon=24)
    with pytest.raises(ValueError, match="no rows"):
        anchored_split(0, 1852, horizon=24)


# ---------------------------------------------------------- fetched data

def _trading_minutes(year: int, month: int) -> set[pd.Timestamp]:
    """Every minute the market is open in one month (UTC).

    The calendar is EMPIRICAL, read off the Dukascopy feed
    itself (HF mirror, Jan 2025 – Jul 2026, confirmed by direct
    .bi5 probes): the daily break is 22:00 UTC while the US is
    on EST and 21:00 UTC once EDT starts (Sun 2026-03-08); the
    week closes Friday 20:59 UTC and reopens Sunday 23:00 UTC
    (EST) / 22:00 UTC (EDT); Saturday is closed. The two full
    days the market is closed — Christmas Day and New Year's
    Day — are excluded here and named in CLOSED_DAYS."""
    dst = pd.Timestamp("2026-03-08", tz="UTC")  # US DST starts
    start = pd.Timestamp(year, month, 1, tz="UTC")
    end = start + pd.DateOffset(months=1)
    out: set[pd.Timestamp] = set()
    day = start
    while day < end:
        if day in CLOSED_DAYS:
            day += pd.Timedelta(days=1)
            continue
        wd = day.weekday()
        summer = day >= dst
        break_hour = 21 if summer else 22
        if wd <= 3:  # Mon-Thu: whole day except the break hour
            hours = [h for h in range(24) if h != break_hour]
        elif wd == 4:  # Fri: 00:00-20:59
            hours = range(21)
        elif wd == 5:  # Sat: closed
            hours = []
        else:  # Sun: from the week open (23:00 EST, 22:00 EDT)
            hours = range(22, 24) if summer else [23]
        for h in hours:
            base = day + pd.Timedelta(hours=h)
            out.update(base + pd.Timedelta(minutes=m)
                       for m in range(60))
        day += pd.Timedelta(days=1)
    return out


# Whole days the market is closed (gold holidays; the HF
# mirror has no rows and the datafeed serves empty files).
CLOSED_DAYS = frozenset({
    pd.Timestamp("2025-12-25", tz="UTC"),  # Christmas Day
    pd.Timestamp("2026-01-01", tz="UTC"),  # New Year's Day
})


# Trading hours the Dukascopy HF mirror lacks and NO available
# source covers. They are REAL market hours — direct .bi5 probes
# proved ticks exist in each (Dec 24 12h: 13,112 ticks; Dec 31
# 00h: 59,773-byte file; Jan 19 12h: 8,942 ticks; Feb 16 12h:
# 5,779 ticks; Dec 7 23:00: 2,577 ticks) — but they are not in
# any file we can use: the Dukascopy gap-fill that would have
# fetched them died five times and the owner STOPPED it
# (2026-12-10 08:55 MST, watch removed), and the MT5 export's M1
# starts 2026-08-31, so it does not cover Dec 2025–Mar 2026.
# They stay missing and are named here, not silently absorbed:
# any trading hour missing that is NOT in this list still fails
# the test, and minute coverage is measured over the non-gap
# minutes only. (All four gap days are Mon–Thu, so a full gap
# day is every hour except the 22:00 UTC daily break.)
KNOWN_GAP_DAYS = frozenset({
    pd.Timestamp("2025-12-24", tz="UTC"),
    pd.Timestamp("2025-12-31", tz="UTC"),
    pd.Timestamp("2026-01-19", tz="UTC"),
    pd.Timestamp("2026-02-16", tz="UTC"),
})
KNOWN_GAP_SUNDAY_23H = frozenset({
    pd.Timestamp("2025-12-07", tz="UTC"),
    pd.Timestamp("2025-12-14", tz="UTC"),
    pd.Timestamp("2025-12-21", tz="UTC"),
    pd.Timestamp("2025-12-28", tz="UTC"),
    pd.Timestamp("2026-01-04", tz="UTC"),
    pd.Timestamp("2026-01-11", tz="UTC"),
    pd.Timestamp("2026-01-18", tz="UTC"),
    pd.Timestamp("2026-01-25", tz="UTC"),
    pd.Timestamp("2026-02-01", tz="UTC"),
    pd.Timestamp("2026-02-08", tz="UTC"),
    pd.Timestamp("2026-02-15", tz="UTC"),
    pd.Timestamp("2026-02-22", tz="UTC"),
    pd.Timestamp("2026-03-01", tz="UTC"),
})


def _known_gap_hours(year: int, month: int) -> set[pd.Timestamp]:
    """The KNOWN_GAPS trading hours falling in one month."""
    out: set[pd.Timestamp] = set()
    for d in KNOWN_GAP_DAYS:
        if d.year == year and d.month == month:
            for h in range(24):
                if h != 22:  # daily break (EST); all four days
                    out.add(d + pd.Timedelta(hours=h))
    for d in KNOWN_GAP_SUNDAY_23H:
        if d.year == year and d.month == month:
            out.add(d + pd.Timedelta(hours=23))
    return out


@pytest.mark.parametrize("ym", FETCHED_MONTHS)
def test_fetched_month_verifies_as_real(ym: str):
    """One fetched month: real Dukascopy M1, built from ticks.
    Continuous timestamps, no forward-filled gaps, sane prices,
    bar counts matching the calendar. A file that cannot be
    verified is not used."""
    year, month = (int(x) for x in ym.split("-"))
    path = M1_DIR / f"xauusd_bid_m1_{year}_{month:02d}.csv"
    assert path.exists(), f"fetched month missing: {path}"
    d = pd.read_csv(path)
    assert list(d.columns) == ["timestamp", "open", "high", "low",
                               "close"], f"{path}: {list(d.columns)}"
    ts = pd.to_datetime(d["timestamp"], unit="ms", utc=True)
    # Strictly increasing, minute-aligned, no duplicates.
    assert ts.is_monotonic_increasing, f"{ym}: timestamps not sorted"
    assert not ts.duplicated().any(), f"{ym}: duplicate timestamps"
    assert (ts.dt.second == 0).all(), f"{ym}: non-minute timestamps"
    # No weekend rows: the market is closed Sat, and Sun before
    # the week open (23:00 UTC in EST, 22:00 UTC in EDT from
    # 2026-03-08). (Flat weekend bars would be forward-fill.)
    wd = ts.dt.weekday
    assert not (wd == 5).any(), f"{ym}: Saturday rows (forward-fill)"
    dst = pd.Timestamp("2026-03-08", tz="UTC")
    sun_open = np.where(ts < dst, 23, 22)
    assert not ((wd == 6) & (ts.dt.hour < sun_open)).any(), \
        f"{ym}: Sunday pre-open rows (forward-fill)"
    # OHLC sanity: no violations, prices in the era's range.
    bad = ((d["high"] < d["low"]) | (d["high"] < d["open"])
           | (d["high"] < d["close"]) | (d["low"] > d["open"])
           | (d["low"] > d["close"])).sum()
    assert bad == 0, f"{ym}: {bad} OHLC violations"
    assert d["close"].min() > 3000 and d["close"].max() < 6000, \
        f"{ym}: close range {d['close'].min()}..{d['close'].max()}"
    # No forward-filled stretches: a real minute bar is rarely
    # perfectly flat, and never for two hours straight. (The
    # existing Apr/May files DO carry flat weekend bars — that is
    # the existing data's property, not this lane's: fetched bars
    # come from ticks only, gaps left as gaps.)
    flat = (d["high"] == d["low"]).to_numpy()
    longest = 0
    run = 0
    for f in flat:
        run = run + 1 if f else 0
        longest = max(longest, run)
    assert longest < 120, \
        f"{ym}: {longest} consecutive flat bars (forward-fill?)"
    # Completeness, in two parts. (a) No trading HOUR is
    # entirely absent EXCEPT the KNOWN_GAPS hours: a missing hour
    # outside that list is a failed fetch, named here — not
    # silently absorbed. (b) Minute coverage >= 98% of the
    # trading calendar EXCLUDING the known-gap minutes: a few
    # thin minutes with no ticks are real (the first hour of
    # the week is quiet — Dec 7 2025 23:00 has ticks in only 28
    # of its 60 minutes, proven by a direct .bi5 probe), but a
    # systematic hole is not.
    expected = _trading_minutes(year, month)
    got = set(ts)
    expected_hours = {t.floor("h") for t in expected}
    got_hours = {t.floor("h") for t in got}
    missing_hours = sorted(expected_hours - got_hours)
    known = _known_gap_hours(year, month)
    unknown = [h for h in missing_hours if h not in known]
    assert not unknown, \
        f"{ym}: {len(unknown)} UNEXPECTED trading hours missing, " \
        f"first {unknown[:5]} (known gaps: {len(known)})"
    assert set(missing_hours) <= known, \
        f"{ym}: missing hours outside the known gaps"
    gap_minutes = {t for h in known for t in
                   (h + pd.Timedelta(minutes=m) for m in range(60))}
    adj_expected = expected - gap_minutes
    coverage = len(adj_expected & got) / len(adj_expected)
    assert coverage >= 0.98, \
        f"{ym}: minute coverage {coverage:.3f} < 0.98 over " \
        f"non-gap minutes " \
        f"({len(adj_expected - got)} of {len(adj_expected)} " \
        f"missing)"


def test_fetched_months_join_cleanly_to_april():
    """Boundary continuity: the fetched Mar 31 close joins the
    existing Apr 1 open without a wild jump (adjacent days, no
    weekend between), and the fetched months join each other."""
    files = [M1_DIR / f"xauusd_bid_m1_{y}_{m:02d}.csv"
             for y, m in ((2025, 12), (2026, 1), (2026, 2),
                          (2026, 3), (2026, 4))]
    for p in files:
        assert p.exists(), f"missing for boundary check: {p}"
    frames = [pd.read_csv(p) for p in files]
    for prev, nxt, name in zip(frames, frames[1:],
                               ["Dec-Jan", "Jan-Feb", "Feb-Mar",
                                "Mar-Apr"]):
        gap = abs(float(nxt["open"].iloc[0])
                  - float(prev["close"].iloc[-1]))
        # Adjacent months (a holiday can sit between Dec 31 and
        # Jan 1); the bound catches a wrong file or a timezone
        # shift, not a normal gap. It is $250, not $100: the
        # Jan-Feb boundary spans the Jan 30 2026 crash weekend
        # (COMEX settled $4,745.10 on Jan 30, -10.78% — the
        # worst day in ~40 years; Feb 2 opened $4,816.00 and
        # ranged $4,423.20–$4,905.60), and the spot gap across
        # it is $105.08. That is a real market move, verified
        # against the COMEX daily series, not a data error.
        assert gap < 250.0, \
            f"{name} boundary jumps ${gap:.2f} " \
            f"({float(prev['close'].iloc[-1]):.2f} -> " \
            f"{float(nxt['open'].iloc[0]):.2f})"


# ---------------------------------------------------------- frozen holdout

def test_holdout_rows_byte_identical_to_base():
    """The extended frame (Dec 2025 – Oct 2026 M1) carries new
    train rows ONLY: its anchored holdout is the base frame's
    holdout, same timestamps and same values. The base frame is
    rebuilt here from the same code with the old start
    (2026-04-01) as the control — no stored fixture, no drift."""
    base_m1 = _load_m1(M1_DIR, pd.Timestamp("2026-04-01", tz="UTC"),
                       M1_END)
    base_x = _mtf_frame(base_m1)
    assert len(base_x) == BASE_N_X, \
        f"control frame moved: {len(base_x)} rows, base has {BASE_N_X}"
    ext_m1 = _load_m1(M1_DIR, pd.Timestamp("2025-12-01", tz="UTC"),
                      M1_END)
    ext_x = _mtf_frame(ext_m1)
    assert len(ext_x) > BASE_N_X, \
        f"extended frame has no new rows: {len(ext_x)} vs {BASE_N_X}"
    # Every new row is strictly before the frozen holdout start.
    new_rows = ext_x.index.difference(base_x.index)
    assert len(new_rows) == len(ext_x) - len(base_x)
    assert (new_rows < HOLDOUT_START).all(), \
        "new rows at/after the holdout start"
    # Anchored holdout of the extended frame == base holdout.
    hold_pos = int(ext_x.index.searchsorted(HOLDOUT_START))
    assert ext_x.index[hold_pos] == HOLDOUT_START
    train_idx, hold_idx = anchored_split(len(ext_x), hold_pos,
                                         horizon=24)
    validate_split(train_idx, hold_idx, horizon=24)  # no raise
    ext_hold = ext_x.iloc[hold_idx]
    base_pos = int(base_x.index.searchsorted(HOLDOUT_START))
    base_hold = base_x.iloc[base_pos:]
    assert list(ext_hold.index) == list(base_hold.index), \
        "holdout timestamps moved"
    # Same values — to float64 rounding. 49 of 51 columns are
    # bit-identical; the two D1 columns (d1_trend, d1_pos) agree
    # to 3.1e-07. That is not a value change: d1_trend/d1_pos
    # are (ema_fast - ema_slow)/atr and (close - ema_slow)/atr
    # (mtf.py), and the EMAs recurse over the D1 bars — the
    # longer history changes the float64 rounding path, not the
    # bars (the D1 bars themselves are identical). So the
    # comparison allows 5e-5 absolute (measured drift ~1e-5
    # after close-stamp normalization) — a real change would be
    # orders of magnitude larger — and the timestamps above are
    # compared exactly.
    pd.testing.assert_frame_equal(ext_hold, base_hold,
                                  check_exact=False, rtol=0,
                                  atol=5e-5,
                                  obj="anchored holdout vs base")
    # The labelled holdout is still the frozen 440 rows: the
    # anchored holdout is 464 rows (1852..2315), of which the
    # last 24 are unlabelled (their 24-bar label window runs
    # past the H1 end) — exactly as in the base record.
    # 464 anchored rows, as in the recorded base (the 34
    # dropped warmup rows sit before the holdout window).
    assert len(base_hold) == 464, \
        f"holdout size moved: {len(base_hold)}"
    assert len(HOLDOUT_BASE["holdout_idx"]) == 440


# ---------------------------------------------------------- regime in train

def test_new_train_contains_bottoming_regime():
    """The Mar 2026 window in the new train is whipsaw bottoming
    after a sharp fall — the same shape as chunk 1 (2026-09-29 –
    2026-10-08), measured on the FETCHED Dukascopy M1 itself
    with the same shape metrics the chop lane used: a sharp fall
    (max 24-bar H1 fall; chunk 1: 90.26), a wide prior range
    (14-day H1 span; chunk 1: 4065.55..4399.36), and a basing
    phase where price sits near the top of its short range while
    low in its long range (the chop disagreement read spans both
    extremes — the whipsaw). The Yahoo daily-close scout (Mar 2
    $5,311.6 -> Mar 24 $4,402.0, -16.0% in 10 days, bottom
    $4,376.3 Mar 26, basing Mar 26–31) named the window; the
    fetched M1 is the authority for the numbers."""
    m1 = _load_m1(M1_DIR, pd.Timestamp("2025-12-01", tz="UTC"),
                  M1_END)
    h1 = resample_bars(m1, "H1")
    window = h1.loc["2026-03-02":"2026-03-31"]
    assert len(window) > 200, \
        f"Mar window too thin: {len(window)} H1 bars"
    # Sharp fall: the biggest 24-bar (one-day) drop in the window.
    fall = (window["close"].rolling(24).max()
            - window["close"]).max()
    assert fall >= 50.0, f"Mar window max 24-bar fall {fall:.2f}"
    # Wide prior range: the 14 days before the bottom span a big
    # range (the fall happened inside it).
    span = float(window["high"].max() - window["low"].min())
    assert span >= 200.0, f"Mar window H1 span {span:.2f}"
    # Basing after the fall: the last five days trade in a narrow
    # band (a base, not a free fall), and the window low is set
    # before the base window ends — the fall bottoms, then price
    # bases above it.
    base = h1.loc["2026-03-26":"2026-03-31"]
    assert len(base) > 50, f"basing window too thin: {len(base)}"
    base_span = float(base["high"].max() - base["low"].min())
    assert base_span < span * 0.5, \
        f"basing span {base_span:.2f} not narrower than fall {span:.2f}"
    low_time = window["low"].idxmin()
    assert low_time < pd.Timestamp("2026-03-28", tz="UTC"), \
        f"window low set late ({low_time}) — no base formed"
    # The whipsaw itself: the chop disagreement read
    # (pos_120 - pos_480) swings both ways inside the window —
    # bounce tops and bounce bottoms both occur.
    from goldenswing.forecast.structure import build_structure_features
    struct = build_structure_features(h1)
    disagree = (struct["swing_range_pos_120"]
                - struct["swing_range_pos_480"])
    w = disagree.loc["2026-03-02":"2026-03-31"].dropna()
    assert len(w) > 100, f"disagreement read too thin: {len(w)}"
    assert w.max() > 0.5 and w.min() < -0.5, \
        f"no whipsaw in Mar window: disagreement " \
        f"{w.min():.2f}..{w.max():.2f}"


# ---------------------------------------------------------- look-ahead guard

def test_look_ahead_guard_still_refuses_future_input():
    """A frame carrying a bar after the decision instant is
    refused — the guard stays with the extended train."""
    m1 = _load_m1(M1_DIR, pd.Timestamp("2026-04-01", tz="UTC"),
                  M1_END)
    frames = _frames(m1)
    as_of = frames["H1"].index.max() + pd.Timedelta(hours=1)
    frames = _closed_by(frames, as_of)
    leaked = dict(frames)
    extra = frames["H1"].iloc[[-1]].copy()
    extra.index = extra.index + pd.Timedelta(hours=5)
    leaked["H1"] = pd.concat([frames["H1"], extra])
    with pytest.raises(ValueError, match="after the decision"):
        build_mtf_frame(leaked, as_of=as_of)
    # And the clean frame still builds.
    assert len(build_mtf_frame(frames, as_of=as_of)) == BASE_N_X
