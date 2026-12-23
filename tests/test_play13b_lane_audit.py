"""Playbooks round13 slice B: sleeve degenerate fail-closed.

Failing-first on base f29cdb4, NEXT shapes beyond round12
phrase/affix/container/callback: unicode confusable /
homoglyph keys (Cyrillic te/ka, Coptic, Cherokee), zero-width
/ bidi / combining / tag dress inside credential phrases,
NaN/inf/subnormal/negative-zero and Decimal/Fraction/huge
dress in facts and nested levels, subclass lies (str/dict/
list/int/float), tz/DST dress (aware future stamps, session
pools read in frame wall-time), frame aliasing in narrative
stack cleaning, epsilon geometry in fib/owner/ob/sequence/
trend/fvg simulators booking hundreds of R, and unbound
score/atr/timestamp/index/stop/level facts riding strict_band
sleeves.  Honest composed emission still passes; killzone far
entry rests as a named limit; Paul additive; registry 139.
"""
import copy
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import fib_extension as FIB
from goldenswing.playbooks import killzone_open as KZ
from goldenswing.playbooks import market_maker as MM
from goldenswing.playbooks import mean_reversion as MR
from goldenswing.playbooks import narrative as NAR
from goldenswing.playbooks import ob_definitions as OB
from goldenswing.playbooks import owner_method as OM
from goldenswing.playbooks import paul_setups as PS
from goldenswing.playbooks import qm_m5 as QM
from goldenswing.playbooks import sequence_composition as SC
from goldenswing.playbooks import trend_following as TF
from goldenswing.playbooks import trend_momentum as TM
from goldenswing.playbooks import vol_expansion as VE
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.sweep_reversal import (
    facts_clean_r12,
    nested_levels_ok_r12,
    secret_text_r12,
    stamp_window_ok_r12,
    strict_band_ok,
)

H = 10 ** 400
IDX = pd.date_range("2026-01-05", periods=60, freq="h", tz="UTC")


def _frame(n=60, base=4000.0, freq="h", tz="UTC",
           start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz=tz)
    return pd.DataFrame(
        {"time": idx, "open": base, "high": base + 1.0,
         "low": base - 1.0, "close": base, "volume": 100.0},
        index=idx)


def _ctx(df):
    return EngineContext(df=df, states=[], years=1.0,
                         instrument="XAUUSD")


def _sig(**kw):
    sig = GoldenSignal(
        index=59, timestamp=IDX[59], direction=1, score=70.0,
        kind="k", factors=["honest"], entry_zone=(4000.0, 4000.0),
        entry_ref=4000.0, invalidation=3995.0,
        targets=[4010.0], atr=5.0)
    for k, v in kw.items():
        setattr(sig, k, v)
    return sig


# ------------------------------------------- unicode / zw / bidi
SECRET_DRESS = [
    "seed\u200bphrase alpha bravo",
    "seed\u202ephrase alpha bravo",
    "recovery\u2060phrase alpha bravo",
    "se\u0301ed phrase alpha bravo",
    "seed phr\u0430se alpha bravo",
    "\u0455eed phrase alpha bravo",
    "s\u0435\u0435d phrase alpha bravo",
    "seed\u034fphrase alpha bravo",
    "seed\u180ephrase alpha bravo",
    "seed\u3164phrase alpha bravo",
    "seed\u2800phrase alpha bravo",
    "seed\U000e0061phrase alpha bravo",
    "seed\ufe0fphrase alpha bravo",
    "seed\u20e3phrase alpha bravo",
    "\u13da\u13ac\u13ac\u13a0 phrase alpha bravo",
    "\u0442oken=abc123456789",
    "api\u043aey=abc123456789",
    "passw\u043erd=abc123456789",
    "verificati\u043en code=123456",
    "backup\ufeffcode: 123456",
]
HONEST_PROSE = [
    "pin bar rejection at london open",
    "seed of the move was asia sweep",
    "recovery toward value area high",
    "key level swept and reclaimed",
]


def test_unicode_zw_bidi_secret_text_and_keys():
    for text in SECRET_DRESS:
        assert secret_text_r12(text) is True, repr(text)
        assert MR._secret_synonym_text(text) is True, repr(text)
        assert SC._secret_synonym_text(text) is True, repr(text)
        assert TM._secret_synonym_text(text) is True, repr(text)
        assert VE._secret_synonym_text(text) is True, repr(text)
    for text in HONEST_PROSE:
        assert secret_text_r12(text) is False, text
    # Homoglyph secret keys and geometry twins (unmapped in
    # the core fold: Cyrillic te/ka, Coptic o, Cherokee o).
    for facts in (
            {"\u0442oken": "abc123"},
            {"api\u043aey": "abc123"},
            {"\u13daeed": "alpha bravo"},
            {"direction": 1, "directi\u2c9fn": -1},
            {"direction": 1, "\u13a0irection": -1},
            {"entry": 4000.0, "entr\u2ca9": 10.0},
            {"score": 70.0, "sc\u2c9fre": 999.0},
            {"note": "seed\u200bphrase alpha bravo"}):
        assert facts_clean_r12(facts) is False, facts
    assert facts_clean_r12(
        {"sweep_index": 3, "session_asia": True,
         "pin_bar": True, "note": "pin bar rejection"}) is True


# --------------------------------- subclass / Decimal / NaN dress
class _EvilInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


class _EvilFloat(float):
    def __eq__(self, other):
        return True

    __hash__ = float.__hash__


class _EvilStr(str):
    pass


class _EvilDict(dict):
    def items(self):
        return [("note", "honest")]


class _EvilList(list):
    def __iter__(self):
        return iter(["honest"])


def test_subclass_decimal_nan_subnormal_facts():
    for facts in (
            {"x": _EvilInt(H)},
            {"x": _EvilFloat(float("nan"))},
            {"x": Decimal("1e999")},
            {"x": Fraction(H, 3)},
            {"x": float("nan")},
            {"x": float("inf")},
            {"x": float("-inf")},
            {"x": 5e-324},
            {"score": float("nan")},
            {"note": _EvilStr("seed phrase alpha bravo")},
            {_EvilStr("seed"): "alpha bravo"},
            {"wrapper": _EvilDict(seed="alpha bravo")},
            {"items": _EvilList(["seed phrase alpha bravo"])},
            {"x": H}):
        assert facts_clean_r12(facts) is False, facts
    assert facts_clean_r12(
        {"score": 70.0, "atr": 5.0, "n": 3,
         "ok": True, "none": None}) is True
    # Nested foreign levels in Decimal/Fraction/string/
    # homoglyph/plural dress are still foreign levels.
    for facts in (
            {"level": Decimal(10)},
            {"level": Fraction(10)},
            {"level": "10"},
            {"l\u0435vel": 10.0},
            {"levels": [10.0]},
            {"entry": 10.0},
            {"stop": 10.0},
            {"target": 10.0},
            {"zone_top": 10.0},
            {"level": -0.0},
            {"level": 5e-324},
            {"level": H}):
        assert nested_levels_ok_r12(facts, 4000.0) is False, facts
    assert nested_levels_ok_r12(
        {"level": 4005.0, "poc": 3998.0,
         "target_r": 1.5, "stop_atr": 0.5}, 4000.0) is True
    # Honest non-price shapes (battery83 slice C): range
    # touch counts and checklist evidence weights wearing
    # a level/high/low suffix are not price claims — own
    # RangeSweepReclaim/QM candidates failed their own
    # check on exactly these.  Foreign prices under the
    # same names outside those shapes still refuse.
    assert nested_levels_ok_r12(
        {"range": {"high": 4005.0, "low": 3995.0,
                   "touches_high": 12, "touches_low": 67},
         "qm_checklist": {"evidence": {"h4_level": 1.0,
                                       "rejection_candle": 1.5}},
         "h4_level": 3998.0}, 4000.0) is True
    for facts in (
            {"h4_level": 1.0},
            {"evidence": {"h4_level": "1.0"}},
            {"evidence": {"h4_level": 10.0}},
            {"evidence": {"zone_top": 10.0}},
            {"range": {"high": 10.0, "touches_high": 12}}):
        assert nested_levels_ok_r12(facts, 4000.0) is False, facts


# ------------------------------------------- unbound strict facts
def test_unbound_facts_strict_band_and_delegate_gate():
    df = _frame()
    ctx = _ctx(df)
    assert strict_band_ok(_sig(), ctx) == (True, "")
    for facts in (
            {"score": 999.0}, {"score": float("nan")},
            {"score": Decimal(70)}, {"atr": 999.0},
            {"atr": 5e-324}, {"atr": float("inf")},
            {"timestamp": "2099-01-01"},
            {"timestamp": "2020-01-01"},
            {"index": 9999}, {"stop": 10.0},
            {"level": 10.0}, {"levels": [10.0]},
            {"note": "seed\u200bphrase alpha bravo"}):
        sig = _sig(live_context=copy.deepcopy(facts))
        assert strict_band_ok(sig, ctx)[0] is False, facts
        pb = MR.MeanReversionExtensionFadePlaybook()
        assert pb.check_live_signal(
            sig, ctx, context=copy.deepcopy(facts))[0] is False, \
            facts
    # Honest bound facts (incl. the fvg_edge atr=0 placeholder
    # and a formation stamp inside the window) still pass.
    for facts in (
            {"score": 70.0, "atr": 5.0, "index": 59,
             "timestamp": str(IDX[59]), "level": 4005.0,
             "stop": 3995.0},
            {"atr": 0.0},
            {"score": None},
            {"sweep_index": 40, "session_asia": True}):
        sig = _sig(live_context=copy.deepcopy(facts))
        assert strict_band_ok(sig, ctx) == (True, ""), facts


# ---------------------------------------------- epsilon simulators
def test_epsilon_geometry_simulators_book_no_r():
    h = np.full(100, 4002.0)
    lo = np.full(100, 3998.0)
    c = np.full(100, 4000.0)
    eps = NS(direction=1, entry=4000.0, stop=3999.999,
             target=4010.0, index=10, kind="fib")
    assert FIB.simulate_ladder(
        h, lo, c, eps, 4020.0, timeout=50) is None
    honest = NS(direction=1, entry=4000.0, stop=3995.0,
                target=4010.0, index=10, kind="fib")
    assert FIB.simulate_ladder(
        h, lo, c, honest, 4020.0, timeout=50) is not None
    df = _frame(100, freq="15min")
    df["high"] = 4002.0
    df["low"] = 3998.0
    assert OM.simulate(df, NS(
        kind="k", index=10, direction=1, entry=4000.0,
        stop=3999.999, target=4010.0, zone=(0.0, 0.0))) is None
    assert OM.simulate(df, NS(
        kind="k", index=10, direction=1, entry=4000.0,
        stop=3995.0, target=4010.0, zone=(0.0, 0.0))) is not None
    # Sequence trigger snapshot: epsilon risk/target refused.
    assert SC._snapshot_trigger(NS(
        kind="k", index=10, direction=1, entry=4000.0,
        stop=3999.999, target=4000.001), 100) is None
    assert SC._snapshot_trigger(NS(
        kind="k", index=10, direction=1, entry=4000.0,
        stop=3995.0, target=4010.0), 100) is not None
    # Trend simulate_exit epsilon risk.
    ctx = NS(df=df, tf="M15")
    assert TF.simulate_exit(ctx, NS(
        index=10, direction=1, entry=4000.0, stop=3999.999),
        "fixed2") is None
    # OB setup: epsilon ATR / epsilon zone width refused,
    # honest setup still measured.
    base = {"direction": 1, "top": 4002, "bottom": 3998,
            "mid": 4000, "atr": 4, "formed": 10, "kind": "ob",
            "evidence": {"displacement": 1}}
    assert OB._setup_ok({**base, "atr": 5e-324}, 100) is None
    assert OB._setup_ok({**base, "atr": 1e-9}, 100) is None
    assert OB._setup_ok(
        {**base, "top": 4000.001, "bottom": 3999.999},
        100) is None
    assert OB._setup_ok(base, 100) is not None
    setup = {"direction": 1, "top": 4000.001,
             "bottom": 3999.999, "mid": 4000, "atr": 1e-9,
             "formed": 10, "ob_bar": 9,
             "evidence": {k: 1 for k in OB.CRITERIA
                          if k != "first_touch"}}
    out = OB.simulate_setup(_frame(500, freq="15min"), setup,
                            horizon=400)
    assert out is None or out.get("r") is None
    # QM epsilon touch (risk/atr a hair wide) books no R.
    o = np.full(100, 4000.0)
    touch = QM._Touch(
        direction=1, touch_index=50, qm_level=4000.0,
        head=3999.999, neckline=4020.0, break_index=40,
        p0_index=0, p1_index=10, p2_index=20, atr=1e-9)
    assert QM._simulate(
        touch, o, o + 2, o - 2, o.copy()) is None
    honest_touch = QM._Touch(
        direction=1, touch_index=50, qm_level=4000.0,
        head=3990.0, neckline=4020.0, break_index=40,
        p0_index=0, p1_index=10, p2_index=20, atr=5.0)
    assert QM._simulate(
        honest_touch, o, o + 2, o - 2, o.copy()) is not None


# ------------------------------------------------- tz / DST dress
def test_tz_dst_stamp_and_session_pools_and_aliasing():
    ref = pd.Timestamp("2026-03-09 12:00", tz="UTC")
    # Aware future instant beyond a bar-close allowance is a
    # future fact, whatever offset dresses it.
    assert stamp_window_ok_r12(
        "2026-03-09T13:00:00+00:00", ref) is True  # bar close
    assert stamp_window_ok_r12(
        "2026-03-09T20:00:00+00:00", ref) is False
    assert stamp_window_ok_r12(
        "2026-03-10T12:00:00+14:00", ref) is False
    assert stamp_window_ok_r12(
        "2026-03-08 02:30 America/New_York", ref) is False
    assert stamp_window_ok_r12("2026-03-09", ref) is True
    assert stamp_window_ok_r12("2026-03-02", ref) is False
    # Session pools are UTC sessions: the same instants in a
    # New York frame mint the same pools as in a UTC frame.
    utc = _frame(200, freq="15min", tz="UTC")
    ny = utc.copy()
    ny.index = utc.index.tz_convert("America/New_York")
    ny["time"] = ny.index
    empty = utc.iloc[0:0]
    pools_utc = [(p.kind, p.avail, p.side)
                 for p in MM.gen_pools(utc, empty)]
    pools_ny = [(p.kind, p.avail, p.side)
                for p in MM.gen_pools(ny, empty)]
    assert pools_utc and pools_ny == pools_utc
    # Narrative stack cleaning owns its frames: caller
    # mutation after threading rewrites nothing.
    f = _frame(60, freq="4h")
    clean = NAR._clean_frames({"H4": f})
    assert "H4" in clean
    f.iloc[0, f.columns.get_loc("close")] = 9999.0
    assert float(clean["H4"]["close"].iloc[0]) == 4000.0


# ------------------------------ honest composed / far limit / 139
KZ_ROWS = ([(101.0, 102.0, 100.0, 101.0)] * 14 + [
    (101.0, 103.5, 101.0, 103.0),
    (103.0, 103.0, 101.8, 102.5),
    (102.5, 104.0, 102.0, 103.5),
    (103.5, 105.0, 103.0, 104.5)])


def test_honest_killzone_far_limit_paul_registry():
    idx = pd.date_range("2026-01-04 17:00", periods=len(KZ_ROWS),
                        freq="h", tz="UTC")
    df = pd.DataFrame(
        {"open": [r[0] for r in KZ_ROWS],
         "high": [r[1] for r in KZ_ROWS],
         "low": [r[2] for r in KZ_ROWS],
         "close": [r[3] for r in KZ_ROWS],
         "volume": [1000.0] * len(KZ_ROWS)}, index=idx)
    ctx = _ctx(df.copy())
    cand = KZ.KillzoneOpenPlaybook().candidates(ctx)[0]
    sig, facts = cand.outcome.signal, cand.context
    assert KZ.KillzoneOpenPlaybook().check_live_signal(
        sig, ctx, context=copy.deepcopy(facts)) == (True, "")
    for extra in ({"note": "seed\u200bphrase alpha bravo"},
                  {"\u0442oken": "abc123"},
                  {"score": float("nan")},
                  {"atr": 5e-324}):
        bad = dict(copy.deepcopy(facts), **extra)
        assert KZ.KillzoneOpenPlaybook().check_live_signal(
            sig, ctx, context=bad)[0] is False, extra
    # Far entry rests as a named limit, never a market entry.
    far = copy.deepcopy(sig)
    far_facts = copy.deepcopy(facts)
    far_facts["entry"] = far_facts["pre_high"] + 51.9
    far_facts["target"] = far_facts["entry"] + 10.0
    far_facts["stop"] = far_facts["entry"] - 5.0
    far_facts["invalidation"] = far_facts["entry"] - 4.0
    far.entry_ref = far_facts["entry"]
    far.invalidation = far_facts["invalidation"]
    far.targets = [far_facts["target"]]
    far.live_context = copy.deepcopy(far_facts)
    ok, reason = KZ.KillzoneOpenPlaybook().check_live_signal(
        far, ctx, context=far_facts)
    assert ok is False and "limit" in reason
    # Paul additive, registry unchanged.
    for name in ("rbs_ha_hier", "left_shoulder_h4_m1",
                 "fresh_level_h4",
                 "left_shoulder_retest_counter_m1"):
        assert name in EXECUTE_PLAYBOOK_NAMES
        assert hasattr(PS, {
            "rbs_ha_hier": "RbsHaHierPlaybook",
            "left_shoulder_h4_m1": "LeftShoulderH4M1Playbook",
            "fresh_level_h4": "FreshLevelH4Playbook",
            "left_shoulder_retest_counter_m1":
                "LeftShoulderRetestCounterM1Playbook"}[name])
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
