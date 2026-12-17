"""Scripts round8 slice B audit: replay/variant measurement.

Degenerate measurement fail-open beyond rounds1-7: stale/impossible
fill prices minting R (entry nowhere near the entry bar), negative
prices, epsilon risk with no friction cap in variant sims, NaN /
impossible bars read as timeouts, last-bar fabricated exits,
hardcoded target R regardless of target distance, and unvalidated
export loaders (duplicate/conflicting/unsorted/future stamps, NaN
OHLC, tf path traversal) in the replay scripts that never got the
composition_replay loader treatment.  Plus a pandas Copy-on-Write
rehearsal of the scope's frame-assignment paths.

Scratch only: loader probes write under tmp_path.
"""
from __future__ import annotations

import types

import numpy as np
import pandas as pd
import pytest


def _frame(c=2000.0, n=50):
    m = types.SimpleNamespace(
        c=np.full(n, c), h=np.full(n, c + 1.0),
        lo=np.full(n, c - 1.0), end=np.arange(n))
    return {"M5": m}


def _bars(n=50, c=2000.0):
    return (np.full(n, c + 1.0), np.full(n, c - 1.0),
            np.full(n, c))


# ------------------------------------------------ stale / impossible fills
def test_hierarchy_simulate_m5_stale_and_negative_fill():
    import hierarchy_variants as hv
    # Entry 1000 while every bar trades ~2000: target "hit" on the
    # next bar minted +1.476R from a fill that never existed.
    assert hv.simulate_m5(_frame(), 5, 1, 1000.0, 990.0) == (None, None)
    assert hv.simulate_m5(_frame(), 5, -1, 3000.0, 3010.0) == (None, None)
    assert hv.simulate_m5(_frame(), 5, 1, -100.0, -110.0) == (None, None)
    assert hv.simulate_m5(_frame(), 5, 1, 2000.0, -10.0) == (None, None)
    # Impossible bars (high < low, close outside) are not a timeout.
    bad = {"M5": types.SimpleNamespace(
        c=np.full(50, 2000.0), h=np.full(50, 1990.0),
        lo=np.full(50, 2010.0), end=np.arange(50))}
    assert hv.simulate_m5(bad, 5, 1, 2000.0, 1990.0) == (None, None)
    neg = _frame(c=-2000.0)
    assert hv.simulate_m5(neg, 5, 1, -2000.0, -2010.0) == (None, None)
    # Legit: entry at the entry bar's close still measures.
    r, _ = hv.simulate_m5(_frame(), 5, 1, 2000.0, 1990.0)
    assert r is not None and abs(r) < 2.0


def test_deadcensus_simulate_target_degenerates():
    import deadcensus_variants as dc
    assert dc.simulate_target(_frame(), 5, 1, 1000.0, 990.0,
                              1020.0) == (None, None)
    assert dc.simulate_target(_frame(), 5, 1, -100.0, -110.0,
                              -80.0) == (None, None)
    # Last bar: zero forward bars minted a timeout R.
    assert dc.simulate_target(_frame(), 49, 1, 2000.0, 1990.0,
                              2020.0) == (None, None)
    nanf = _frame()
    for a in ("c", "h", "lo"):
        getattr(nanf["M5"], a)[:] = np.nan
    assert dc.simulate_target(nanf, 5, 1, 2000.0, 1990.0,
                              2020.0) == (None, None)
    r, _ = dc.simulate_target(_frame(), 5, 1, 2000.0, 1990.0, 2020.0)
    assert r is not None and abs(r) < 3.0


def test_weakest_pq_simulate_epsilon_negative_inval():
    import playbook_quality_variants as pq
    import weakest_variants as wk
    h, l, c = _bars()
    for mod in (wk, pq):
        # Epsilon risk: friction unbounded, inval exit minted
        # millions of R.
        c2 = np.where(np.arange(50) > 5, 1998.0, 2000.0)
        assert mod.simulate(1, 2000.0, 1999.999999, 1999.0, 2.0,
                            h, l, c2, 5) is None
        assert mod.simulate(1, -100.0, -110.0, -112.0, 1.5,
                            h, l, c, 5) is None
        # Invalidation on the wrong side of entry.
        assert mod.simulate(1, 2000.0, 1990.0, 2010.0, 1.5,
                            h, l, c, 5) is None
        # Absurd target multiple.
        assert mod.simulate(1, 2000.0, 1990.0, 1988.0, 1e6,
                            h, l, c, 5) is None
        r = mod.simulate(1, 2000.0, 1990.0, 1988.0, 1.5, h, l, c, 5)
        assert r is None or abs(r) < 3.0
    # NaN bars in weakest read as censored timeout, not refusal --
    # either way no R may be minted.
    hn = np.full(50, np.nan)
    assert wk.simulate(1, 2000.0, 1990.0, 1988.0, 1.5,
                       hn, l, c, 5) is None
    assert wk.simulate(1, 2000.0, 1990.0, 1988.0, 1.5,
                       np.full(50, 1990.0), np.full(50, 2010.0),
                       c, 5) is None


def test_candles_simulate_degenerate_bars_atr():
    import candles_replay as cr
    h, l, c = _bars()
    o = np.full(50, 2000.0)
    assert cr.simulate(np.full(50, np.nan), h, l, c, 5, 1, 5.0) is None
    assert cr.simulate(o, np.full(50, np.nan), l, c, 5, 1, 5.0) is None
    neg = np.full(50, -2000.0)
    assert cr.simulate(neg, neg + 1, neg - 1, neg, 5, 1, 5.0) is None
    # Epsilon ATR: SPREAD/risk minted -2.4e8 R.
    assert cr.simulate(o, h, l, c, 5, 1, 1e-9) is None
    assert cr.simulate(o, h, l, c, 5, 1, 1e12) is None
    r = cr.simulate(o, h, l, c, 5, 1, 5.0)
    assert r is not None and abs(r) < 3.0


def test_ob_simulate_stale_epsilon_last():
    import ob_breaker_hold as ob
    h, l, c = _bars()
    o = np.full(50, 2000.0)
    atr = np.full(50, 2.0)
    assert ob.simulate(o, h, l, c, atr, 5, 1, 1000.0, 990.0,
                       1020.0) is None
    assert ob.simulate(o, h, l, c, atr, 5, 1, -100.0, -110.0,
                       -80.0) is None
    # Epsilon risk booked r_net=-240000.
    assert ob.simulate(o, h, l, c, atr, 5, 1, 2000.0,
                       1999.999999, 2000.000001) is None
    # Entry on the last bar: no forward bar to resolve on.
    assert ob.simulate(o, h, l, c, atr, 49, 1, 2000.0, 1990.0,
                       2020.0) is None
    sim = ob.simulate(o, h, l, c, atr, 5, 1, 2000.0, 1990.0, 2020.0)
    assert sim is not None and abs(sim["r_net"]) < 3.0


def test_management_simulate_degenerate_bars():
    import management_variants as mg
    h, l, c = _bars()
    atr = np.full(50, 5.0)
    with pytest.raises(ValueError):
        mg.simulate("A", [(5, 1)], np.full(50, np.nan), l, c, atr)
    with pytest.raises(ValueError):
        mg.simulate("A", [(5, 1)], np.full(50, 1990.0),
                    np.full(50, 2010.0), c, atr)
    with pytest.raises(ValueError):
        mg.simulate("A", [(49, 1)], h, l, c, atr)  # last-bar entry
    with pytest.raises(ValueError):
        mg.simulate("A", [(5, 1)], h, l, np.full(50, -2000.0), atr)
    out = mg.simulate("A", [(5, 1)], h, l, c, atr)
    assert len(out) == 1 and abs(out[0]) < 3.0


def test_floor_sim_roster_degenerates():
    import floor_repair_replay as frp
    frame = pd.DataFrame(
        {"open": 2000.0, "high": 2001.0, "low": 1999.0,
         "close": 2000.0}, index=range(50))
    base = {"d": 1, "entry": 2000.0, "inv": 1990.0, "atr": 2.0,
            "t": 5, "targets": [2020.0]}
    assert frp.sim_roster(frame, {**base, "entry": -100.0,
                                  "inv": -110.0,
                                  "targets": [-80.0]}) is None
    assert frp.sim_roster(frame, {**base, "inv": 1999.999999,
                                  "atr": 1e-9}) is None
    nanf = frame.copy()
    nanf["close"] = np.nan
    assert frp.sim_roster(nanf, base) is None
    r = frp.sim_roster(frame, base)
    assert r is None or abs(r) < 3.0


def test_validity_outcome_degenerates():
    import validity_replay as vr
    n = 100
    h1 = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n, freq="h",
                              tz="UTC"),
        "open": 2000.0, "high": 2001.0, "low": 1999.0,
        "close": 2000.0})
    # Target 0.1R away booked a hardcoded 1.5R.
    r, _ = vr.outcome(h1, 5, 1, 2000.0, 1990.0, 2001.0)
    assert r is not None and r < 0.5
    assert vr.outcome(h1, 5, 1, -100.0, -110.0, -80.0) == (None, None)
    assert vr.outcome(h1, 5, 1, 2000.0, 1999.999999,
                      2001.0) == (None, None)
    assert vr.outcome(h1, 99, 1, 2000.0, 1990.0,
                      2020.0) == (None, None)
    nanf = h1.copy()
    nanf["close"] = np.nan
    nanf["high"] = np.nan
    nanf["low"] = np.nan
    assert vr.outcome(nanf, 5, 1, 2000.0, 1990.0,
                      2020.0) == (None, None)


# ------------------------------------------------ unvalidated loaders
_LOADERS = [
    ("candles_replay", "EXP", "M15"),
    ("qm_checklist_replay", "EXP", "M15"),
    ("qm_validity_replay", "EXP", "M5"),
    ("sequence_replay", "EXP", "M15"),
    ("sweep_reclaim_replay", "EXPORT", "M15"),
    ("validity_replay", "EXP", "H1"),
]


def _write_export(tmp_path, tf, rows):
    p = tmp_path / f"mt5-{tf}-20251201-20261211.csv"
    p.write_text("time,open,high,low,close\n" + "\n".join(rows) + "\n")
    return p


_GOOD = [
    "2026-01-01 00:00:00,2000,2001,1999,2000",
    "2026-01-01 01:00:00,2000,2002,1999,2001",
    "2026-01-01 02:00:00,2001,2003,2000,2002",
]


@pytest.mark.parametrize("modname,attr,tf", _LOADERS)
def test_replay_loaders_refuse_corrupt_exports(
        modname, attr, tf, tmp_path, monkeypatch):
    import importlib
    mod = importlib.import_module(modname)
    monkeypatch.setattr(mod, attr, tmp_path)
    _write_export(tmp_path, tf, _GOOD)
    df = mod.load(tf)
    assert len(df) == 3
    corrupt = {
        "duplicate conflicting": _GOOD + [
            "2026-01-01 01:00:00,3000,3001,2999,3000"],
        "unsorted": [_GOOD[1], _GOOD[0], _GOOD[2]],
        "nan close": [_GOOD[0],
                      "2026-01-01 01:00:00,2000,2002,1999,",
                      _GOOD[2]],
        "negative price": [_GOOD[0],
                           "2026-01-01 01:00:00,-2000,-1999,-2001,-2000",
                           _GOOD[2]],
        "impossible ohlc": [_GOOD[0],
                            "2026-01-01 01:00:00,2000,1990,2010,2000",
                            _GOOD[2]],
        "future bar": _GOOD + [
            "2999-01-01 00:00:00,2000,2001,1999,2000"],
    }
    for rows in corrupt.values():
        _write_export(tmp_path, tf, rows)
        with pytest.raises((ValueError, KeyError)):
            mod.load(tf)
    # tf is interpolated into a path: traversal / respelling refused.
    _write_export(tmp_path, tf, _GOOD)
    for bad_tf in ("../M15", "m15", "M15 ", "", None, 15):
        with pytest.raises((ValueError, KeyError, TypeError)):
            mod.load(bad_tf)


# ------------------------------------------------ Copy-on-Write rehearsal
def test_copy_on_write_scope_paths():
    """Owner live crash shape: assignment into a sliced/derived
    frame under CoW must neither crash nor silently no-op."""
    import family_binding_probe as fbp
    import session_variants as sv
    with pd.option_context("mode.copy_on_write", True):
        idx = pd.date_range("2026-01-01", periods=32, freq="15min",
                            tz="UTC")
        m15 = pd.DataFrame({"t": idx, "close": 2000.0})
        h4 = pd.DataFrame({
            "t": pd.date_range("2026-01-01", periods=4, freq="4h",
                               tz="UTC"),
            "bias": [1, 1, -1, -1]})
        bias = sv._bias_asof(m15, h4)
        assert len(bias) == 32
        # session main() assignment shape on a deduped frame
        d = m15.drop_duplicates().reset_index(drop=True)
        d["ema"] = d["close"].ewm(span=5).mean()
        d["fwd"] = d["close"].shift(-2) - d["close"]
        assert d["ema"].notna().all()
        # family resample + closed-bars slice under CoW
        bars = pd.DataFrame(
            {"open": 2000.0, "high": 2001.0, "low": 1999.0,
             "close": 2000.0, "volume": 1.0},
            index=pd.date_range("2026-01-01", periods=8, freq="h",
                                tz="UTC"))
        h4r = fbp._resample(bars, "4h")
        assert len(h4r) == 2
        closed = fbp._closed_bars(
            h4r, pd.Timestamp("2026-01-01 08:00", tz="UTC"), 10, 240)
        assert len(closed) == 2
        # HA frame copy-assignment shape (owner_method_variants)
        out = bars.copy()
        out["close"] = out["close"] + 1.0
        assert (bars["close"] == 2000.0).all()
        assert (out["close"] == 2001.0).all()


def test_registry_unchanged_139():
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    assert len(PLAYBOOK_REGISTRY) == 139
    names = [s.name for s in PLAYBOOK_REGISTRY]
    assert len(names) == len(set(names))
