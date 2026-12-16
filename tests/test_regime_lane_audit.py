"""Regime lane: corrupt evidence is no evidence — bedrock,
ATR regime, posture and session multiplier degenerate-proof."""
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd

from goldenswing.execution.entry_gates import session_multiplier
from goldenswing.live.atr_regime import (
    apply_in_trade_atr,
    atr_regime,
    baseline_atr,
    remaining_time_stop,
    scaled_time_stop,
)
from goldenswing.live.posture import (
    clock_for,
    compose_posture,
    dir_int,
    loss_ladder,
    ny_checkpoint,
    session_posture,
    structure_clarity,
)
from goldenswing.live.regime import classify_regime

NAN, INF = float("nan"), float("inf")


def _frame(n=100, corrupt=None):
    idx = pd.date_range("2026-12-01", periods=n, freq="h",
                        tz="UTC")
    base = 4000 + np.cumsum(
        np.random.default_rng(1).normal(0, 2, n))
    df = pd.DataFrame({"open": base, "high": base + 3,
                       "low": base - 3, "close": base + 1},
                      index=idx)
    if corrupt:
        corrupt(df)
    return df


def test_corrupt_bars_no_confident_label():
    for corrupt in (
            lambda d: d.__setitem__("close", np.nan),
            lambda d: d.__setitem__("high", np.inf),
            lambda d: d.__setitem__("close", -5.0),
            lambda d: d.__setitem__("high", d["low"] - 10)):
        r = classify_regime(_frame(corrupt=corrupt))
        assert r.structure == "unclear" and r.confidence == 0.0
        assert not r.tradeable
    r = classify_regime(_frame().drop(columns=["close"]))
    assert r.confidence == 0.0


def test_atr_regime_degenerate_normal_no_ratio():
    for cur, base in [(NAN, 10), (10, NAN), (INF, 10),
                      (10, INF), ("x", 10), (None, 10)]:
        out = atr_regime(cur, base)
        # Unmeasured volatility is HIGH with no ratio, never a
        # fabricated NORMAL (intel5b).
        assert out["regime"] == "HIGH"
        assert out["ratio"] is None
    assert atr_regime(25, 10)["regime"] == "EXTREME"


def test_time_stop_degenerate():
    # Corrupt ratio: shortest stop, not the full baseline.
    assert scaled_time_stop(8, NAN) == 3
    assert scaled_time_stop(8, INF) == 3
    assert scaled_time_stop(NAN, 1.5) == 0
    assert scaled_time_stop(-3, 1.5) == 0
    assert remaining_time_stop(NAN, 5) == 0
    out = apply_in_trade_atr({"time_stop_h1": NAN}, ratio=1.8,
                             current_r=1.0, elapsed_h1=2,
                             entry_sl=3990)
    assert out["time_stop_h1"] > 0
    out = apply_in_trade_atr({"time_stop_h1": 8}, ratio=INF,
                             current_r=1.0, elapsed_h1=2,
                             entry_sl=3990)
    # Unmeasured in-trade ratio is treated HIGH: early
    # breakeven at +0.5R fires (intel5b), never calm.
    assert out["breakeven_now"] is True


def test_baseline_missing_columns():
    assert baseline_atr(_frame().drop(columns=["high"])) == 0.0


def test_session_posture_corrupt_spread_unmeasured():
    ts = pd.Timestamp("2026-12-11 22:30", tz="UTC")
    for bad in (NAN, INF, "wide"):
        p = session_posture(ts, spread_ratio=bad)
        assert not p.dead and "unmeasured" in p.note
    assert session_posture(ts, spread_ratio=3.0).dead


def test_loss_ladder_degenerate():
    assert loss_ladder(NAN).consecutive_losses == 0
    assert loss_ladder(INF).consecutive_losses == 0
    assert loss_ladder(-2).consecutive_losses == 0
    assert loss_ladder(3).cooldown
    out = loss_ladder(0, style_counts={"scalp": "x"},
                      style_ceiling=2)
    assert out.style_blocked == frozenset()


def test_dir_int_sign_clamped():
    assert dir_int(INF) == 0 and dir_int(5) == 1
    assert dir_int(-3) == -1 and dir_int("down") == -1


def test_compose_nan_confidence_open():
    bed = SimpleNamespace(structure="range", volatility="normal",
                          direction="flat", confidence=NAN)
    sess = session_posture(
        pd.Timestamp("2026-12-11 15:00", tz="UTC"))
    p = compose_posture(bedrock=bed, day=None, session=sess,
                        ladder=loss_ladder(0))
    assert p.name == "open" and p.shelved == {}
    p = compose_posture(bedrock=bed, day=None, session=None,
                        ladder=None)
    assert p.name == "open"


def test_ny_checkpoint_degenerate_none():
    day = SimpleNamespace(
        prior={"high": 4010, "low": 3990},
        session_levels={"london_high": NAN, "london_low": 3980})
    assert ny_checkpoint(day, ny_close=4000, ny_low=3995,
                         ny_high=4005) is None
    day.session_levels["london_high"] = 4020
    assert ny_checkpoint(day, ny_close=INF, ny_low=INF,
                         ny_high=INF) is None
    assert ny_checkpoint(day, ny_close=4000, ny_low=3995,
                         ny_high=4005) == "rejected_up"


def test_structure_clarity_and_clock_degenerate():
    bad = _frame(corrupt=lambda d: d.__setitem__("close", np.nan))
    assert structure_clarity(bad) == 0.0
    c = clock_for("intraday", clarity={"H1": "x", "H4": 0.9})
    assert c.score_tf == "H1"


def test_session_multiplier_capped_and_typed():
    now = datetime(2026, 12, 11, 15, tzinfo=timezone.utc)
    assert session_multiplier(now, {"overlap": 100.0}) == 2.0
    assert session_multiplier(now, "nope") == 1.2
    # exec3: supplied-but-unreadable multiplier falls back to
    # the session default (overlap 1.2), never 1.0 — junk for
    # "off" reading 1.0 oversized against the 0.7 default.
    assert session_multiplier(now, {"overlap": NAN}) == 1.2
