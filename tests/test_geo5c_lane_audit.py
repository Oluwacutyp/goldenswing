"""Geo5 slice C: killzone/session degenerate geometry audit.

Failing-first on de507f3: epoch/date/string stamps fabricated a
killzone, weekend bars read in-killzone live, chart bands merged
across weekends/gaps and carried NaT ends, the desk defaulted a
proposal INTO the killzone, session-mapping aliases/junk read as
in-killzone, killzone_open's live gate accepted the owner's far
entry (3719.9 vs zone 3667.9-3671.5) as a taken market entry,
restored armed state could carry an edge outside its pre-range,
and duplicate bar stamps replayed as new bars.
"""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.real_trader import killzone_of
from goldenswing.charts.study_page import _killzone_bands
from goldenswing.execution.consolidated_desk import DeskProposal, classify_trade_risk
from goldenswing.golden.detector import GoldenSignal
from goldenswing.live.patterns import session_label
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.judas_swing import JudasSwingPlaybook
from goldenswing.playbooks.killzone_open import KillzoneOpenPlaybook, _clock_ok
from goldenswing.playbooks.killzone_open import _Engine as KzEngine
from goldenswing.reader.session_timeframes import (
    SessionMapping,
    mapping_for,
    session_of,
    tag_sessions,
    trading_day_keys,
)


# ---------------------------------------------------------- stamps
@pytest.mark.parametrize("junk", [
    np.int64(0), np.float64(0), np.bool_(True), True, 0, 0.0,
    date(2026, 1, 5), "2026-01-05 08:00", "banana", None, pd.NaT,
    [2026, 1, 5], {"hour": 8}])
def test_killzone_of_junk_stamp_is_unknown_named(junk):
    assert killzone_of(junk) == "unknown"


def test_killzone_of_real_stamps_boundaries_and_tz():
    assert killzone_of(datetime(2026, 1, 5, 7, 0)) == "London KZ"
    assert killzone_of(datetime(2026, 1, 5, 6, 59, 59)) == "Off-KZ"
    assert killzone_of(datetime(2026, 1, 5, 10, 0)) == "Off-KZ"
    # aware stamp converts to UTC, never reads local hour as UTC
    assert killzone_of(pd.Timestamp(
        "2026-01-05 08:00", tz="America/New_York")) == "NY KZ"


@pytest.mark.parametrize("junk", [
    np.int64(0), 0, True, date(2026, 1, 5),
    "2026-01-05 08:00 UTC", "banana", None, pd.NaT])
def test_session_label_junk_stamp_not_in_killzone_named(junk):
    out = session_label(junk)
    assert out["in_killzone"] is False
    assert out["killzone"] is None
    assert out["session"] == "unknown"


def test_session_label_weekend_closed_not_in_killzone():
    # Saturday 08:00 UTC would be London KZ on a weekday; gold is
    # closed Fri 17:00 ET -> Sun 18:00 ET.
    sat = session_label(pd.Timestamp("2026-01-03 08:00", tz="UTC"))
    assert sat["in_killzone"] is False and sat["killzone"] is None
    assert "weekend" in sat["detail"] or "closed" in sat["detail"]
    sun_am = session_label(pd.Timestamp("2026-01-04 13:00", tz="UTC"))
    assert sun_am["in_killzone"] is False
    mon = session_label(pd.Timestamp("2026-01-05 08:00", tz="UTC"))
    assert mon["in_killzone"] is True
    assert mon["killzone"] == "london_killzone"


def test_session_label_dst_boundaries_exact():
    # DST transitions fall on Sundays: weekend-closed, never KZ,
    # even where the wall clock enters the London window.
    for utc in ("2026-03-08 07:00", "2026-11-01 05:30",
                "2026-11-01 06:30", "2026-11-01 07:00"):
        assert session_label(pd.Timestamp(
            utc, tz="UTC"))["in_killzone"] is False
    # Monday after spring-forward: 02:00 EDT = 06:00 UTC is KZ
    # (fixed-UTC would read it an hour late).
    assert session_label(pd.Timestamp(
        "2026-03-09 06:00", tz="UTC"))["killzone"] == \
        "london_killzone"
    assert session_label(pd.Timestamp(
        "2026-03-09 05:59:59", tz="UTC"))["in_killzone"] is False
    # Monday after fall-back: 02:00 EST = 07:00 UTC.
    assert session_label(pd.Timestamp(
        "2026-11-02 07:00", tz="UTC"))["killzone"] == \
        "london_killzone"
    assert session_label(pd.Timestamp(
        "2026-11-02 06:59:59", tz="UTC"))["in_killzone"] is False
    # Exact window end is out, one second before is in.
    assert session_label(pd.Timestamp(
        "2026-01-05 04:59:59", tz="America/New_York")
    )["in_killzone"] is True
    assert session_label(pd.Timestamp(
        "2026-01-05 05:00:00", tz="America/New_York")
    )["in_killzone"] is False


def test_trading_day_18et_dst_boundary():
    keys = trading_day_keys(pd.DatetimeIndex(
        ["2026-01-04 22:59", "2026-01-04 23:00",   # 17:59/18:00 EST
         "2026-07-05 21:59", "2026-07-05 22:00"],  # 17:59/18:00 EDT
        tz="UTC"))
    assert [str(k.date()) for k in keys] == [
        "2026-01-04", "2026-01-05", "2026-07-05", "2026-07-06"]


def test_tag_sessions_dst_duplicated_hour_parity():
    idx = pd.date_range("2026-11-01 04:00", periods=8, freq="h",
                        tz="UTC")
    names, kzs = tag_sessions(idx)
    assert list(zip(names, kzs)) == [session_of(t) for t in idx]


# ------------------------------------------------- session mapping
def test_mapping_aliases_canonicalize_known_tags():
    m = mapping_for(pd.Timestamp("2026-01-05 08:00", tz="UTC"),
                    amd_phase=" Manipulation ",
                    playbook=" QM_M5 ")
    assert m.amd_phase == "manipulation"
    assert "manipulation_in_killzone" in m.tags
    assert m.playbook == "qm_m5"
    assert m.entry_clock == "M5"


def test_mapping_homoglyph_playbook_never_overrides_clock():
    m = mapping_for(pd.Timestamp("2026-01-05 08:00", tz="UTC"),
                    playbook="qm_m5".replace("q", "ｑ"))
    assert m.entry_clock == "M15"  # killzone clock, no override


def test_session_mapping_junk_never_in_killzone():
    m = SessionMapping(session="banana", killzone="banana_kz")
    assert m.in_killzone is False
    assert m.killzone is None
    assert m.session in ("off", "unknown")
    assert m.as_dict()["in_killzone"] is False
    m2 = SessionMapping(session=" London ", killzone=" LONDON_KZ ")
    assert m2.session == "london" and m2.killzone == "london_kz"
    assert m2.in_killzone is True


# ------------------------------------------------------------ bands
def _view(times):
    return pd.DataFrame({"open": [1.0] * len(times)},
                        index=pd.DatetimeIndex(times))


def test_killzone_bands_split_across_weekend_gap():
    bands = _killzone_bands(_view([
        "2026-01-02 12:00", "2026-01-02 13:00",
        "2026-01-05 12:00", "2026-01-05 13:00"]))
    assert len(bands) == 2
    assert all(b["from"] < b["to"] for b in bands)


def test_killzone_bands_split_london_and_ny_killzones():
    bands = _killzone_bands(_view([
        "2026-01-05 09:00", "2026-01-05 12:00",
        "2026-01-05 13:00", "2026-01-05 16:00"]))
    assert len(bands) == 2


def test_killzone_bands_junk_views_absent_never_crash():
    assert _killzone_bands(None) == []
    assert _killzone_bands(pd.DataFrame({"open": [1.0, 2.0]})) == []
    bands = _killzone_bands(_view(
        ["2026-01-05 12:00", None, "2026-01-05 13:00"]))
    assert all(b["from"] is not None and b["to"] is not None
               and b["from"] < b["to"] for b in bands)
    rev = _killzone_bands(_view(
        ["2026-01-05 13:00", "2026-01-05 12:00",
         "2026-01-05 16:00"]))
    assert all(b["from"] < b["to"] for b in rev)


# ------------------------------------------------------------- desk
def test_desk_proposal_unknown_killzone_not_defaulted_in():
    # Owner live shape; no killzone fact supplied must not read LOW
    # as if inside the killzone.
    p = DeskProposal(playbook="killzone_open", direction=-1,
                     entry=3719.9, stop=3730.6, tp1=3696.2)
    assert p.in_killzone is not True
    risk = classify_trade_risk(p)
    assert "outside_killzone" in risk.factors
    assert risk.risk_class != "LOW"


# ------------------------------------------- killzone_open live gate
def _ctx(n=40):
    idx = pd.date_range("2026-01-05 00:00", periods=n, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": [3700.0] * n, "high": [3701.0] * n,
         "low": [3699.0] * n, "close": [3700.0] * n}, index=idx)
    if n > 10:
        # The sound setup's own bars: bar 8 breaks below the
        # 3667.9 pre-range low (close through the edge), bar
        # 10 retests it (high back to the edge, close below).
        df.iloc[8] = [3670.0, 3671.0, 3665.0, 3666.0]
        df.iloc[10] = [3667.0, 3668.5, 3665.0, 3667.0]
    return EngineContext(df=df, states=[], years=2.0,
                         instrument="XAUUSD")


def _signal(entry=3667.9, zone=(3667.9, 3667.9), index=10,
            ts=None, direction=-1, invalidation=3675.0):
    sig = GoldenSignal(
        index=index,
        timestamp=ts or pd.Timestamp("2026-01-05 10:00", tz="UTC"),
        direction=direction, score=60.0, kind="killzone_open",
        factors=["killzone_open"], entry_zone=zone,
        entry_ref=entry, invalidation=invalidation,
        targets=[3649.75], atr=5.0)
    return sig


def _facts(**over):
    facts = {"session": "london", "breakout_idx": 8,
             "retest_idx": 10, "direction": -1,
             "pre_low": 3667.9, "pre_high": 3671.5,
             "entry": 3667.9, "stop": 3680.0,
             "invalidation": 3675.0,
             # producer shape: target = entry - 1.5R, atr fact
             "target": 3649.75, "atr": 5.0}
    facts.update(over)
    return facts


def test_owner_far_entry_outside_zone_refused_named():
    # Owner live: SHORT entry 3719.9 stop 3730.6 target 3696.2,
    # zone 3667.9-3671.5 — entry 51.7 above price was a resting
    # limit dressed as taken; the gate must refuse it as market.
    sig = _signal(entry=3719.9, zone=(3667.9, 3671.5),
                  invalidation=3725.0)
    sig.targets = [3696.2]
    ok, reason = KillzoneOpenPlaybook().check_live_signal(
        sig, _ctx(), _facts(entry=3719.9, stop=3730.6,
                            invalidation=3725.0, target=3696.2))
    assert ok is False
    assert "edge" in reason or "zone" in reason


def test_killzone_live_gate_sound_edge_entry_passes():
    ok, reason = KillzoneOpenPlaybook().check_live_signal(
        _signal(), _ctx(), _facts())
    assert ok is True, reason


@pytest.mark.parametrize("over,zone", [
    ({"retest_idx": 30}, (3667.9, 3667.9)),       # >6-bar window
    ({"entry": 3660.0}, (3660.0, 3660.0)),        # entry != edge
    ({"session": " London "}, (3667.9, 3667.9)),  # alias fact
    ({}, (3671.5, 3667.9)),                        # inverted zone
    ({}, (float("nan"), 3671.5)),                  # NaN zone
    ({}, (0.0, 0.0)),                              # zero zone
])
def test_killzone_live_gate_degenerate_facts_refused(over, zone):
    facts = _facts(**over)
    sig = _signal(entry=facts["entry"], zone=zone,
                  index=facts["retest_idx"])
    sig.entry_zone = zone  # post-construction mutation bypasses
    # GoldenSignal's zone ordering; the gate must still refuse
    ok, _reason = KillzoneOpenPlaybook().check_live_signal(
        sig, _ctx(60), facts)
    assert ok is False


def test_killzone_live_gate_timestamp_session_mismatch():
    # Fact says london open; signal bar is in the off session.
    # The signal is internally consistent — index, stamp and
    # facts all name the 22:00 bar (bar 22 of the hourly
    # frame) — so the refusal under test is the session
    # mismatch itself, not signal_sane's stamp != bar guard
    # (which a 22:00 stamp stapled to bar 10 trips first).
    sig = _signal(index=22,
                  ts=pd.Timestamp("2026-01-05 22:00", tz="UTC"))
    ok, reason = KillzoneOpenPlaybook().check_live_signal(
        sig, _ctx(), _facts(breakout_idx=20, retest_idx=22))
    assert ok is False and "session" in reason


def test_duplicate_bar_stamps_never_replay_as_new_bars():
    ctx = _ctx(20)
    dup = ctx.df.copy()
    dup.index = pd.DatetimeIndex(
        list(ctx.df.index[:10]) + [ctx.df.index[9]]
        + list(ctx.df.index[10:19]))
    ctx2 = EngineContext(df=dup, states=[], years=2.0,
                         instrument="XAUUSD")
    assert _clock_ok(dup) is False
    assert KillzoneOpenPlaybook().candidates(ctx2) == []
    assert JudasSwingPlaybook().candidates(ctx2) == []
    assert KillzoneOpenPlaybook().live_signal([], 5, df=dup) == []


# ---------------------------------------------------- restored state
def test_restored_armed_edge_outside_pre_range_absent():
    eng = KzEngine.from_dict({
        "block_session": "london", "block_high": 110.0,
        "block_low": 100.0,
        "armed": {"session": "london", "pre_low": 100.0,
                  "pre_high": 110.0, "armed_idx": 5,
                  "breakout": {"direction": 1, "edge": 50.0,
                               "idx": 6},
                  "pullback": 49.0}})
    assert eng.armed is None


@pytest.mark.parametrize("armed", [
    {"session": "london", "pre_low": 100.0, "pre_high": 110.0,
     "armed_idx": -1, "breakout": None, "pullback": None},
    {"session": "london", "pre_low": 100.0, "pre_high": 110.0,
     "armed_idx": 5,
     "breakout": {"direction": True, "edge": 110.0, "idx": 6},
     "pullback": None},
    {"session": "london", "pre_low": 100.0, "pre_high": 110.0,
     "armed_idx": 5,
     "breakout": {"direction": 1, "edge": 110.0, "idx": True},
     "pullback": None},
    {"session": "london", "pre_low": 100.0, "pre_high": 110.0,
     "armed_idx": 9,
     "breakout": {"direction": 1, "edge": 110.0, "idx": 6},
     "pullback": 109.0},
    {"session": "london", "pre_low": 100.0, "pre_high": 110.0,
     "armed_idx": 5,
     "breakout": {"direction": -1, "edge": 110.0, "idx": 6},
     "pullback": None},
    {"session": "london", "pre_low": 100.0, "pre_high": 110.0,
     "armed_idx": 5,
     "breakout": {"direction": 1, "edge": 110.0, "idx": 6},
     "pullback": 130.0},
])
def test_restored_armed_incoherent_absent(armed):
    eng = KzEngine.from_dict({"block_session": "london",
                              "block_high": 110.0,
                              "block_low": 100.0, "armed": armed})
    assert eng.armed is None


def test_engine_gap_over_weekend_does_not_arm_stale_pre_range():
    # Asia block Friday, next bar London Monday: the pre-range is
    # days stale — no armed setup may be minted from it.
    eng = KzEngine()
    idx = pd.DatetimeIndex(["2026-01-02 03:00", "2026-01-02 04:00",
                            "2026-01-05 08:00"], tz="UTC")
    o = np.array([100.0, 100.0, 105.0])
    h = np.array([101.0, 102.0, 106.0])
    low = np.array([99.0, 98.0, 104.0])
    c = np.array([100.0, 100.0, 105.5])
    for t in range(3):
        eng.process(o, h, low, c, t, collect=True, ts=idx)
    assert eng.armed is None
