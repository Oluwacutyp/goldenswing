"""Geo8 slice B audit: chase/entry, NEW degenerate shapes.

Beyond geo7 dress: Fraction private-pair TYPE dress (mutated
_numerator holding a Fraction claim), Decimal compact-exponent
bombs in exact helpers, container truncation/dress (opposite
levels, flags, profile nodes, leg kinds), property claims over
stored object fields, respelled flags/clocks the fold missed,
numpy-bool dress, fabricated SMT frames, and exact boundaries
geo7 did not judge (urgency/POC, SL/RR, next-bar beyond/volume).
Honest at-level fills and far rests stay identical.
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

import goldenswing.live.confirmation as confirmation_mod
from goldenswing.execution.mt5 import (
    _chase_exact,
    select_order_type,
)
from goldenswing.execution.mt5 import (
    _strict_num as mt5_strict_num,
)
from goldenswing.live.confirmation import confirmation_gate_action
from goldenswing.live.entry import evaluate_entry, evaluate_smt
from goldenswing.live.hot_scalp import HotScalpConfig, _plan_targets
from goldenswing.live.manipulation import _lookback_bars, chase_blocked
from goldenswing.live.nextbar import decide_next_bar, is_high_vol


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0, "entry_ref": 3700.0,
            "atr": 10.0, "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


def _mutated_fraction(stored, numerator=None, denominator=None):
    frac = Fraction(stored, 1)
    if numerator is not None:
        object.__setattr__(frac, "_numerator", numerator)
    if denominator is not None:
        object.__setattr__(frac, "_denominator", denominator)
    return frac


# ------------------------------------------------- mt5 chase / selection
def test_honest_controls_and_strict_num_residual():
    assert _sel(price=3700.0)[0] == "market"
    assert _sel(price=3705.0)[0] == "market"  # ==0.5xATR cap
    kind, level, why = _sel()
    assert (kind, level) == ("limit", 3700.0) and "chase cap" in why
    # geo7 residual: mt5 _strict_num already rejects Fraction/
    # Decimal dress outright (int/float stored only) — pin it.
    assert mt5_strict_num(Fraction(3700)) is None
    assert mt5_strict_num(Decimal(3700)) is None
    assert mt5_strict_num(_mutated_fraction(
        3800, numerator=Fraction(3700))) is None


def test_fraction_private_pair_type_dress_judged_corrupt():
    # Stored 3800, _numerator mutated to Fraction(3700): the
    # pair constructor judged the claim and market-filled.
    kind, _level, _ = _sel(price=_mutated_fraction(
        3800, numerator=Fraction(3700)))
    assert kind != "market" and (kind, _level) == ("invalid", 0.0)
    # Stored ATR 10 claiming 1000 the same way: rests limit.
    assert _sel(atr=_mutated_fraction(
        10, numerator=Fraction(1000)))[0] == "limit"
    # Bool numerator / zero denominator are corrupt, never a
    # price of 1 / a crash / a stop on the claim.
    assert _sel(price=_mutated_fraction(
        3800, numerator=True))[0] == "invalid"
    assert _sel(price=_mutated_fraction(
        3800, denominator=0))[0] == "invalid"
    assert _sel(price=_mutated_fraction(
        3800, denominator=-1))[0] == "invalid"


def test_decimal_compact_exponent_bomb_bounded():
    # Decimal('1e100000') is a 9-char input whose exact form
    # is a 332k-bit integer; the exact helper must bound it,
    # never amplify it into the chase path.
    exact = _chase_exact(Decimal("1e100000"))
    assert exact is not None and abs(exact) <= 10 ** 32
    exact = _chase_exact(Decimal("1e-100000"))
    assert exact is not None and 0 < exact <= Fraction(1, 10 ** 30)
    # Absurd ATR dress rests the retest limit, never fills.
    assert _sel(atr=Decimal("1e100000"))[0] == "limit"
    assert _sel(price=3700.0, atr=Decimal("1e-100000"))[0] \
        in ("market", "limit", "invalid")


def test_profile_nodes_container_dress_and_exact_thick():
    # Near node in a generator/set/array: the thick-level
    # downgrade must not vanish on container dress.
    for nodes in (iter([3700.0]), {3700.0}, frozenset({3700.0}),
                  np.array([3700.0])):
        kind, _level, why = _sel(
            price=3700.0, intent_family="limit", urgency=50.0,
            profile={"poc": 4000.0, "high_vol_nodes": nodes})
        assert kind == "limit" and "thick" in why, type(nodes)
    # Dying node container: cannot prove not-thick -> limit.
    def dying():
        yield 4000.0
        raise RuntimeError("die")
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile={"poc": 4000.0,
                         "high_vol_nodes": dying()})[0] == "limit"
    # Exact urgency a hair under 70 still downgrades; ==70
    # honest market stands.
    assert _sel(price=3700.0, intent_family="limit",
                urgency=Decimal("69.9999999999999999"),
                profile={"poc": 3700.0,
                         "high_vol_nodes": []})[0] == "limit"
    assert _sel(price=3700.0, intent_family="limit",
                urgency=70.0,
                profile={"poc": 3700.0,
                         "high_vol_nodes": []})[0] == "market"
    # Exact POC a hair beyond tol is NOT thick; ==tol is.
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile={"poc": Decimal("3702.5000000000000001"),
                         "high_vol_nodes": []})[0] == "market"
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile={"poc": 3702.5,
                         "high_vol_nodes": []})[0] == "limit"


# ------------------------------------------------------- manipulation leg
def _manip_df(filler=0):
    off = [(100.0, 100.5, 99.5, 100.0)] * 7
    asia = [(101.0, 102.0, 100.0, 101.0)] * 7
    rows = off + asia + [(101.0, 103.5, 101.0, 101.5),
                         (101.5, 102.0, 101.0, 101.8)]
    rows += [(101.5, 102.0, 101.0, 101.8)] * filler
    idx = pd.date_range("2026-01-04 17:00", periods=len(rows),
                        freq="h", tz="UTC")
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=idx)


def test_manipulation_reversed_and_generic_clocks():
    assert _lookback_bars("M5") == 96
    for tf, bars in (("5m", 96), ("M05", 96), ("5min", 96),
                     ("15m", 32), ("1h", 8), ("H01", 8),
                     ("4h", 2), ("M2", 240), ("2m", 240),
                     ("30m", 16), ("1d", 1)):
        assert _lookback_bars(tf) == bars, tf
    # Sweep-fail 20 bars back on an M5 clock spelled "5m":
    # the lookback must not shrink to H1 and age it out.
    df = _manip_df(filler=20)
    assert chase_blocked(df, 1, 103.0, 1.0, tf="H1")[0] is False
    assert chase_blocked(df, 1, 103.0, 1.0, tf="5m")[0] is True
    # Mutated-pair ATR dress cannot stretch the tolerance.
    assert chase_blocked(
        df, 1, 103.0,
        _mutated_fraction(1, numerator=Fraction(100)),
        tf="5m")[0] is True


# ------------------------------------------------------------- live entry
def _entry_frame(close):
    rows = [(100.0, 101.0, 99.0, 100.0)] * 9 + [
        (close, close + 0.5, close - 0.5, close)]
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})


def _conf(**over):
    conf = {"decision": "wait_retracement", "kind": "choch",
            "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
            "choch_extreme": 90.0, "bars_since_choch": 1,
            "retraced": False, "flags": []}
    conf.update(over)
    return conf


def _plan(close=102.2, conf=None, **kw):
    base = {"confirmation": conf if conf is not None else _conf(),
            "displacement": {}, "sweep": {"wick": 95.0},
            "direction": 1, "atr": 10.0}
    base.update(kw)
    return evaluate_entry(_entry_frame(close), **base)


def test_entry_respelled_complex_flag_sizes_down():
    assert _plan().size_mult == 1.0
    for flags in (["complex_pullback"], ["complex_pullback\u200b"],
                  ["Complex_Pullback"], ["complex-pullback"],
                  ["complex pullback"]):
        plan = _plan(conf=_conf(flags=flags))
        assert plan.valid and plan.size_mult == 0.9, flags
    # Complex flag past the consumption bound: truncated
    # evidence sizes DOWN, never full.
    def flag_gen():
        for _ in range(10000):
            yield "x"
        yield "complex_pullback"
    plan = _plan(conf=_conf(flags=flag_gen()))
    assert plan.valid and plan.size_mult == 0.9


def test_entry_numpy_bool_dress():
    # retraced as np.True_ is a retracement: limit, not the
    # market confirm-close minted by `is True` missing it.
    assert _plan(conf=_conf(retraced=True)).entry_type == "limit"
    assert _plan(conf=_conf(retraced=np.True_)).entry_type \
        == "limit"
    assert _plan(late_confirm=True).size_mult == 0.5
    assert _plan(late_confirm=np.True_).size_mult == 0.5
    assert is_high_vol(10.0, 10.0, news=np.True_) is True
    assert is_high_vol(10.0, 10.0, news=np.False_) is False


def test_entry_opposite_container_truncation_and_dress():
    # Near level past the bound must not be silently dropped
    # into a minted R:R — fail closed.
    def opp_gen():
        for _ in range(10000):
            yield 140.0
        yield 103.0
    assert not _plan(opposite_levels=opp_gen()).valid
    # Dict/str containers hide the near level in values/text.
    assert not _plan(opposite_levels={"near": 103.0}).valid
    assert not _plan(opposite_levels="103").valid
    # Honest far level still plans.
    plan = _plan(opposite_levels=iter([140.0]))
    assert plan.valid and plan.entry_type == "market"


def test_entry_property_claim_over_stored_fields():
    class ConfObj:
        def __init__(self):
            self.__dict__.update(_conf(decision="missed"))

        @property
        def decision(self):
            return "wait_retracement"

    plan = _plan(conf=ConfObj())
    assert not plan.valid  # stored missed binds, never market

    class ZoneObj:
        def __init__(self):
            self.__dict__.update(
                {"tier": "MINOR", "tf": "H1", "level": 100.0})

        @property
        def tier(self):
            return "MAJOR"

    plan = _plan(zone=ZoneObj())
    assert plan.valid and plan.size_mult == 0.5


def test_entry_exact_sl_and_rr_boundaries():
    conf = _conf(decision="confirm", retraced=True,
                 choch_extreme=None)
    # Exact risk a hair under 0.5 ATR: SL too tight, not
    # rounded onto the floor in float.
    plan = _plan(close=100.0, conf=conf,
                 sweep={"wick": Decimal("97.50000000000000001")})
    assert not plan.valid and "too tight" in plan.invalid_reason
    plan = _plan(close=100.0, conf=conf, sweep={"wick": 97.5})
    assert plan.valid  # ==0.5 ATR honest
    # Exact opposite level a hair under 2R: R:R < 2 skip.
    plan = _plan(close=100.0, conf=conf,
                 opposite_levels=[Decimal("114.99999999999999999")])
    assert not plan.valid and "R:R" in plan.invalid_reason
    plan = _plan(close=100.0, conf=conf, opposite_levels=[115.0])
    assert plan.valid and plan.rr_tp2 == 2.0


class RevFrame(pd.DataFrame):
    """Stored bars real, column reads claim reversed bars."""

    _metadata: list = []  # noqa: RUF012

    @property
    def _constructor(self):
        return RevFrame

    def __getitem__(self, key):
        col = super().__getitem__(key)
        if key in ("open", "high", "low", "close"):
            return pd.Series(col.to_numpy()[::-1].copy(),
                             index=col.index)
        return col


def _zigzag_frame():
    pts = [100, 102, 101, 104, 102, 106, 103, 108, 104, 110, 105]
    closes = []
    for a, b in zip(pts, pts[1:]):  # noqa: RUF007
        closes += [a + (b - a) * i / 5 for i in range(5)]
    closes.append(pts[-1])
    rows = [(c, c + 0.05, c - 0.05, c) for c in closes]
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})


def test_entry_smt_fabricated_frame_judged_stored():
    df = _zigzag_frame()
    # Stored DXY rising = SMT fail for a gold long; reversed
    # column claims must not flip it to pass/full size.
    assert evaluate_smt(1, dxy_frame=df)["status"] == "fail"
    assert evaluate_smt(1, dxy_frame=RevFrame(df))["status"] \
        == "fail"
    assert evaluate_smt(1, silver_frame=df)["status"] == "pass"
    assert evaluate_smt(1, silver_frame=RevFrame(df))["status"] \
        == "pass"
    plan = _plan(dxy_frame=RevFrame(df))
    assert plan.valid and plan.size_mult == 0.8


# ----------------------------------------------------------- confirmation
def test_confirmation_dead_wait_sets_canonical():
    assert confirmation_gate_action(
        "missed", direction=1, verdict_direction=1)[0] == "dead"
    # Rebound/emptied module sets cannot drop the gate: the
    # canonical verdicts bind from the code, not the mutable
    # module global.
    orig_dead = confirmation_mod.CONFIRM_DEAD_DECISIONS
    orig_wait = confirmation_mod.CONFIRM_WAIT_DECISIONS
    try:
        confirmation_mod.CONFIRM_DEAD_DECISIONS = frozenset()
        confirmation_mod.CONFIRM_WAIT_DECISIONS = frozenset()
        assert confirmation_gate_action(
            "missed", direction=1, verdict_direction=1)[0] \
            == "dead"
        assert confirmation_gate_action(
            "wait_retracement", direction=1,
            verdict_direction=1)[0] == "wait"
    finally:
        confirmation_mod.CONFIRM_DEAD_DECISIONS = orig_dead
        confirmation_mod.CONFIRM_WAIT_DECISIONS = orig_wait


# --------------------------------------------------------------- next bar
def _next_bar(bar=None, **kw):
    bar = bar if bar is not None else {
        "open": 103.0, "high": 105.2, "low": 102.8,
        "close": 105.0, "volume_ratio": 2.0}
    base = {"edge": 102.0, "breakout_dir": 1, "atr": 10.0,
            "fvg": {"top": 102.0, "bottom": 98.0}}
    base.update(kw)
    return decide_next_bar({"score": 55.0}, bar, **base)


def test_nextbar_exact_beyond_and_volume_boundaries():
    assert _next_bar().decision == "institutional"
    # Exact close a hair under edge+0.25ATR: not rounded onto
    # the decisive boundary into institutional.
    bar = {"open": 102.1, "high": 104.7, "low": 102.0,
           "close": Decimal("104.49999999999999999"),
           "volume_ratio": 2.0}
    assert _next_bar(bar=bar).decision != "institutional"
    bar["close"] = Decimal("104.5")  # ==boundary honest
    assert _next_bar(bar=bar).decision == "institutional"
    # Exact volume a hair under the 1.2 confirm floor: mixed.
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0,
           "volume_ratio": Decimal("1.19999999999999999")}
    assert _next_bar(bar=bar).decision == "wait"
    bar["volume_ratio"] = Decimal("1.2")
    assert _next_bar(bar=bar).decision == "institutional"


# ------------------------------------------------------------- hot scalp
def _hs_plan(**kw):
    base = {"hierarchy_prices": [3731.0, 3800.0], "direction": 1,
            "entry_mid": 3700.0, "spread": 0.4, "stop": 3680.0,
            "cfg": HotScalpConfig()}
    base.update(kw)
    return _plan_targets(**base)


def test_hot_kinds_truncation_cannot_drop_anchor():
    anchor = {"price": 3800.0, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}
    plan = _hs_plan(leg_kinds=["m5", "htf_anchor"],
                    htf_objective=anchor)
    assert plan["planned_objective"] == 3800.0
    # Truncated kinds list: the anchor kind is lost evidence,
    # never a licence for the M5 leg to select.
    plan = _hs_plan(leg_kinds=["m5"])
    assert plan["planned_objective"] is None
    plan = _hs_plan(leg_kinds=["m5", "htf_anchor", "htf"],
                    htf_objective=anchor)
    assert plan["planned_objective"] is None


def test_hot_cfg_property_claim_over_stored_floor():
    class CfgClaim(HotScalpConfig):
        @property
        def min_planned_net_rr(self):
            return getattr(self, "_claim", 0.1)

        @min_planned_net_rr.setter
        def min_planned_net_rr(self, value):
            object.__setattr__(self, "_stored_floor", value)

    cfg = CfgClaim()
    assert cfg.__dict__["_stored_floor"] == 1.50
    # Sub-floor leg must not select at the claimed 0.1 floor.
    plan = _hs_plan(hierarchy_prices=[3710.0], cfg=cfg)
    assert plan["planned_objective"] is None
    plan = _hs_plan(hierarchy_prices=[3800.0], cfg=cfg)
    assert plan["planned_objective"] == 3800.0


def test_hot_duplicate_float_price_exact_legs():
    geo = {"entry_mid": Decimal(3700), "spread": Decimal("0.4"),
           "stop": Decimal(3680)}
    # Same float price, different exact dress: each leg is
    # judged on ITS exact value, not the first leg's.
    plan = _hs_plan(
        hierarchy_prices=[Decimal("3730.7"),
                          Decimal("3730.699999999999999")], **geo)
    assert plan["legs"][0]["verdict"] == "selected"
    assert plan["legs"][1]["verdict"] == "rejected"


def test_hot_build_fabricated_frame_judged_stored():
    from goldenswing.live.hot_scalp import build_hot_scalp_setups

    def trend(tf_minutes, end, count=120):
        idx = pd.date_range(end=end, periods=count,
                            freq=f"{tf_minutes}min")
        k = np.arange(count, dtype=float)
        close = 100.0 + 0.025 * k + 0.18 * np.sin(k * 0.55)
        open_ = close - 0.04 * np.sign(np.cos(k * 0.55))
        high = np.maximum(open_, close) + 0.08
        low = np.minimum(open_, close) - 0.08
        if tf_minutes == 5:
            high[-3] = close[-3] + 0.03
            open_[-2] = close[-2] - 0.02
            close[-2] = close[-2] - 0.03
            high[-2] = open_[-2] + 0.06
            low[-2] = close[-2] - 0.06
            open_[-1] = close[-2] + 0.20
            close[-1] = open_[-1] + 1.60
            high[-1] = close[-1] + 0.05
            low[-1] = open_[-1] - 0.05
        return pd.DataFrame(
            {"open": open_, "high": high, "low": low,
             "close": close, "volume": np.full(count, 100.0)},
            index=idx)

    frames = {"M1": trend(1, "2026-10-27T00:49:00Z"),
              "M5": trend(5, "2026-10-27T00:45:00Z"),
              "M15": trend(15, "2026-10-27T00:30:00Z")}
    now = "2026-10-27T00:50:30Z"
    honest = build_hot_scalp_setups(
        "XAUUSD", frames, now, HotScalpConfig())
    assert honest  # stored structure arms
    fab = {tf: RevFrame(f) for tf, f in frames.items()}
    claimed = build_hot_scalp_setups(
        "XAUUSD", fab, now, HotScalpConfig())
    # Reversed column claims arm the STORED setups, identical
    # ids/levels — never setups from the claimed bars.
    assert {r["setup_id"] for r in claimed} \
        == {r["setup_id"] for r in honest}
    assert {r["level"] for r in claimed} \
        == {r["level"] for r in honest}


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_fill_far_rest_forged_twin_cannot_fill():
    assert _sel(price=3700.0)[0] == "market"
    kind, level, why = _sel()
    assert (kind, level) == ("limit", 3700.0) and "chase cap" in why
    # Forged twin: every geo8 dress at once on the far price.
    kind, level, _ = select_order_type(
        direction=1,
        price=_mutated_fraction(3800, numerator=Fraction(3700)),
        entry_ref=Decimal(3700), atr=Decimal("1e100000"),
        intent_family="market",
        profile={"poc": 3700.0,
                 "high_vol_nodes": iter([3700.0])},
        urgency=Decimal("69.9999999999999999"))
    assert kind != "market"
    # Entry twin: stored missed + respelled complex flag +
    # fabricated SMT cannot mint a full-size market plan.
    class ConfObj:
        def __init__(self):
            self.__dict__.update(_conf(decision="missed",
                                       flags=["complex_pullback\u200b"]))

        @property
        def decision(self):
            return "wait_retracement"

    plan = _plan(conf=ConfObj(), dxy_frame=RevFrame(_zigzag_frame()))
    assert not plan.valid and plan.entry_type != "market"
