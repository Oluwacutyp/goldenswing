"""Session-family lane audit: degenerate inputs / lookahead.

Corrupt bar = absent, non-datetime/unsorted clock = absent,
junk state/situation = absent — never fabricated, never a crash.
"""
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.live import day_context as dc
from goldenswing.live import session_range as sr
from goldenswing.live.atr import atr_series
from goldenswing.playbooks import judas_swing as js
from goldenswing.playbooks import killzone_open as kz
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.session_range import SessionOpeningBreakoutPlaybook
from goldenswing.reader.session_timeframes import session_of

NAN = float("nan")
INF = float("inf")


def frame(rows, start="2026-12-07 23:00", freq="1h"):
    idx = pd.date_range(start, periods=len(rows), freq=freq, tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                        index=idx)


def ctx(df):
    return EngineContext(df=df, states=[], years=2.0,
                         instrument="XAUUSD")


def test_corrupt_bar_does_not_accept_breakout():
    rows = [(100, 101, 99, 100), (100, 103, 100, 102),
            (102, NAN, NAN, NAN), (102, 103, 101, 102.5)]
    prep = sr.PreparedSession(frame(rows))
    day = sr.session_day_at(prep, 2)
    assert day["breakout"]["phase"] == "probing"
    assert day["breakout"]["outside_closes"] == 1
    day = sr.session_day_at(prep, 3)
    assert day["breakout"]["phase"] == "accepted"


def test_non_datetime_and_unsorted_clocks_absent():
    bad = pd.DataFrame([(100, 101, 99, 100)] * 5,
                       columns=["open", "high", "low", "close"])
    assert sr.session_day_at(sr.PreparedSession(bad), 4) is None
    df = frame([(100, 200, 99, 150), (100, 101, 99, 100),
                (100, 101, 99, 100)]).iloc[[2, 0, 1]]
    assert sr.session_day_at(sr.PreparedSession(df), 1) is None
    assert dc.group_days(bad) == {}
    assert kz.KillzoneOpenPlaybook().candidates(ctx(bad)) == []
    assert js.JudasSwingPlaybook().candidates(ctx(bad)) == []


def test_session_of_degenerate_is_off():
    for ts in (None, pd.NaT, "2026-01-01", 123):
        assert session_of(ts) == ("off", None)


def test_killzone_corrupt_block_never_arms_inf():
    idx = pd.date_range("2026-12-08 00:00", periods=12, freq="1h",
                        tz="UTC")
    o = np.full(12, 100.); h = np.full(12, 101.)
    l = np.full(12, 99.); c = np.full(12, 100.)
    h[2] = INF
    eng = kz._Engine()
    for t in range(8):
        eng.process(o, h, l, c, t, True, ts=idx)
    assert eng.armed["pre_high"] == 101.0
    assert math.isfinite(eng.armed["pre_low"])


def test_judas_frozen_asia_never_inf():
    idx = pd.date_range("2026-12-08 00:00", periods=30, freq="1h",
                        tz="UTC")
    o = np.full(30, 100.); h = np.full(30, 101.)
    l = np.full(30, 99.); c = np.full(30, 100.)
    h[1] = INF
    eng = js._Engine()
    for t in range(30):
        eng.process(o, h, l, c, t, True, ts=idx)
    assert eng.frozen_asia == (101.0, 99.0)


def test_candidates_missing_or_string_columns_absent():
    for bad in (pd.DataFrame({"open": [1.]}),
                frame([("a", 101, 99, 100)] * 5)):
        assert kz.KillzoneOpenPlaybook().candidates(ctx(bad)) == []
        assert js.JudasSwingPlaybook().candidates(ctx(bad)) == []


def test_import_state_junk_total():
    for cls in (kz.KillzoneOpenPlaybook, js.JudasSwingPlaybook,
                SessionOpeningBreakoutPlaybook):
        pb = cls()
        pb.import_state({"processed": "abc", "engine": "junk"})
        pb.import_state(None)
        pb.import_state({"engine": {"pending": {"x": {}},
                                    "frozen_asia": "abc",
                                    "block_high": "abc",
                                    "armed": {"session": "london"}}})
    eng = js._Engine.from_dict({"pending": {"1": {"direction": 0}}})
    assert eng.pending == {}


def test_situation_junk_total():
    pb = SessionOpeningBreakoutPlaybook()
    pb.set_situation({"location": {"zones_above": [{"bottom": "abc"},
                                                  {"bottom": NAN}]},
                      "regime": "junk"})
    assert pb._zone_beyond(100.0, 1) is None
    assert pb._opening_type() is None
    pb.set_situation("junk")
    assert pb._zone_beyond(100.0, 1) is None


def test_check_live_signal_degenerate():
    df = frame([(100, 101, 99, 100)])
    ok, _ = kz.KillzoneOpenPlaybook().check_live_signal(
        None, ctx(df),
        {"session": "london", "breakout_idx": "a", "retest_idx": 2,
         "direction": 0, "pre_low": NAN, "pre_high": 1})
    assert not ok
    ok, _ = js.JudasSwingPlaybook().check_live_signal(
        None, ctx(df),
        {"sweep_idx": 0, "trigger_idx": 1, "confirm_idx": 2,
         "retest_idx": 3, "direction": 0, "sweep_session": "london",
         "sweep_level": NAN, "sweep_extreme": 1, "entry": NAN,
         "stop": 1, "invalidation": 1})
    assert not ok


def test_absorption_and_ladder_degenerate():
    o = np.full(30, 100.); h = np.full(30, 101.)
    l = np.full(30, 99.); c = np.full(30, 100.)
    read = kz.absorption_read(o, h, l, c, np.full(30, NAN), 25,
                              100.0, 0, INF)
    assert read["read"] == "unavailable" and read["score"] is None
    read = kz.absorption_read(o, h, l, c, None, -1, 100.0, 1, 2.0)
    assert read["read"] == "unavailable"
    from goldenswing.live.shared_mechanisms import LadderDeclaration
    lad = LadderDeclaration(
        tp1=110, tp2=120, runner=None,
        legs=[{"role": "tp1", "price": 110, "fraction": .5,
               "r_multiple": 1.5}])
    assert kz.simulate_ladder_exit(0, 100, 95, 96, lad,
                                   o, h, l, c, 0) is None
    assert kz.simulate_ladder_exit(1, NAN, 95, 96, lad,
                                   o, h, l, c, 0) is None
    assert kz.simulate_ladder_exit(1, 100, 95, 96, lad,
                                   o, h, l, c, -5) is None


def test_atr_corrupt_bar_carries_not_poisons():
    n = 40
    h = np.full(n, 101.); l = np.full(n, 99.); c = np.full(n, 100.)
    clean = atr_series(h, l, c)
    h2, l2, c2 = h.copy(), l.copy(), c.copy()
    h2[20] = INF; c2[20] = NAN
    dirty = atr_series(h2, l2, c2)
    assert np.all(np.isfinite(dirty[13:]))
    assert dirty[-1] == pytest.approx(clean[-1])


def test_day_context_degenerate():
    assert dc.adr_of(frame([(100, NAN, 99, 100)] * 20)) == 0.0
    assert dc.adr_of(frame([(100, 101, 99, 100)] * 20), n=-5) == 0.0
    assert dc.classify_open(
        open_price=NAN, first_closes=[NAN], period_high=101,
        period_low=99, prior_vah=100.5, prior_val=99.5,
        ib_width=2) == dc.OPEN_UNKNOWN
    assert dc.adr_state(NAN) == dc.ADR_EXHAUSTED
    ctxd = dc.compute_day_context(
        {"H1": frame([(100, INF, 99, 100)] * 30)}, None)
    assert math.isfinite(ctxd.day_high)


def test_session_candidates_cost_validated():
    pb = SessionOpeningBreakoutPlaybook()
    with pytest.raises(ValueError):
        pb.candidates(ctx(frame([(100, 101, 99, 100)] * 40)),
                      cost=NAN)
