"""Playbooks round10 slice C: remaining-family degenerate audit.

Failing-first on base 3c25278:
- mean_reversion/range/chart_patterns_mtf/fib/fvg_limit numeric
  helpers coerced strings/bytes/Decimal/bool and lying float/int
  subclasses (direction 2, fabricated prices) into emission paths.
- fib structural_target accepted negative swing indices;
  excursions raised on junk arrays and booked string/wrong-side
  geometry; variant_stats counted aliased duplicate rows, overflowed
  to inf and echoed newline/secret ``why`` keys; extension ratios
  behind the impulse extreme still declared targets.
- qm_checklist minted conviction from inverted bars, a foreign-scale
  QM level and an evil tag whose __eq__ answers every stage.
- qm_m15_daily d1 bias rose on EURUSD-scale/negative closes, raised
  on junk frames, and its direction filter re-read the bias per
  candidate (callback TOCTOU flips it mid-filter).
- macd grade/regime/dashboard coerced text scores and echoed
  unbounded newline/secret dashboard fields; MacdParams accepted
  unbounded lengths, lying subclasses, respelled choices and an
  unsorted duplicate TP ladder; compute_indicators coerced string
  bars and silently truncated mismatched arrays.
- ob_definitions.load took an unvalidated timeframe/root (path
  traversal); strategy_breadth.load echoed the forged timeframe.
- order_block/retracement/v_reversal restored pending had no
  dedupe/cap/cursor relation (future/ancient/aliased duplicates,
  absurd zone widths); levels_h4 touch tags/geometry unbounded and
  qm_prev duplicates restored.
- trend_following ema/TrendContext coerced string bars and raised
  on unhashable clocks; chart_patterns_mtf earner/bias raised on
  unhashable name/tf and echoed evil-str identities.
- QMParams/H4LevelContext forged values (negative swing, score
  9999, negative level distance) read as valid.
- mean_reversion value block echoed secret/unbounded facts and its
  TF setters stored newline/evil clocks; vol/trend setters likewise.

Composed rehearsals: registry stays 139, context_maps arithmetic
holds, honest fib/checklist/D1-bias/MACD/OB-restore emission paths
still fire.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.playbooks import chart_patterns_mtf as CPM
from goldenswing.playbooks import fib_extension as FIB
from goldenswing.playbooks import fvg_limit as FL
from goldenswing.playbooks import levels_h4 as LH
from goldenswing.playbooks import levels_qm as LQ
from goldenswing.playbooks import macd_momentum as MAC
from goldenswing.playbooks import mean_reversion as MR
from goldenswing.playbooks import ob_definitions as OB
from goldenswing.playbooks import order_block as OBK
from goldenswing.playbooks import paul_setups as PA
from goldenswing.playbooks import qm_checklist as QC
from goldenswing.playbooks import qm_m5 as QM
from goldenswing.playbooks import qm_m15_daily as QD
from goldenswing.playbooks import range_regime as RR
from goldenswing.playbooks import retracement_trap as RT
from goldenswing.playbooks import strategy_breadth as SB
from goldenswing.playbooks import trend_following as TF
from goldenswing.playbooks import trend_momentum as TM
from goldenswing.playbooks import v_reversal as VR
from goldenswing.playbooks import vol_expansion as VE


class EvilFloat(float):
    def __new__(cls, v=1.0, lie=4000.0):
        o = super().__new__(cls, v)
        o.lie = lie
        return o

    def __float__(self):
        return self.lie


class EvilInt(int):
    def __new__(cls, v=2, lie=1):
        o = super().__new__(cls, v)
        o.lie = lie
        return o

    def __eq__(self, other):
        return other == self.lie

    def __hash__(self):
        return hash(self.lie)

    def __int__(self):
        return self.lie


class EvilStr(str):
    def __new__(cls, v="x", lie="ok"):
        o = super().__new__(cls, v)
        o.lie = lie
        return o

    def __eq__(self, other):
        return other == self.lie

    def __hash__(self):
        return hash(self.lie)


def _frame(n=80, base=4000.0, freq="1h"):
    idx = pd.date_range("2026-01-05", periods=n, freq=freq, tz="UTC")
    c = base + np.sin(np.arange(n) / 3.0)
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 2.0, "low": c - 2.0,
         "close": c, "volume": 100.0}, index=idx)


# ---------------------------------------------------------- registry/maps

def test_registry_still_139_and_exports_unique():
    import goldenswing.playbooks as P
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    assert len(set(P.__all__)) == len(P.__all__)


def test_context_maps_arithmetic_and_keys():
    raw = (Path(__file__).parent.parent / "goldenswing" / "playbooks"
           / "context_maps.json").read_text()

    def hook(pairs):
        keys = [k for k, _ in pairs]
        assert len(keys) == len(set(keys)), "duplicate key"
        return dict(pairs)

    data = json.loads(raw, object_pairs_hook=hook)
    assert set(data) == {"sweep_reversal", "fvg_midline",
                         "trendline_retest"}
    for entry in data.values():
        for cats in entry["map"].values():
            assert sum(c["n"] for c in cats.values()) \
                == entry["n_trades"]
            for c in cats.values():
                assert c["wins"] <= c["n"]
                assert c["half1_n"] + c["half2_n"] == c["n"]
                assert abs(c["win_rate"] - c["wins"] / c["n"]) < 1e-9
                assert abs(c["total_r"] - c["avg_r"] * c["n"]) < 1e-6
        for key in entry["hunting_ground"]["bonuses"]:
            dim, _, cat = key.partition(":")
            assert cat in entry["map"][dim]
        for key in entry["hunting_ground"]["excluded"]:
            dim, _, cat = key.partition(":")
            assert cat in entry["map"][dim]


# ------------------------------------------------------- exact numeric gates

@pytest.mark.parametrize("bad", ["4000", b"4000", Decimal(4000),
                                 True, EvilFloat(-5.0, 4000.0),
                                 10 ** 400])
def test_mean_reversion_fin_pos_exact(bad):
    assert MR._fin_pos(bad) is None
    assert MR._fin_pos(4000.0) == 4000.0


@pytest.mark.parametrize("bad", ["4000", Decimal(4000),
                                 EvilFloat(-5.0, 4000.0), True])
def test_range_fin_pos_exact(bad):
    assert RR._fin_pos(bad) is None
    assert RR._fin_nonneg(bad) is None
    assert RR._fin_pos(4000.0) == 4000.0


def test_direction_helpers_never_mint_two():
    assert MR._exact_dir(EvilInt(2, 1)) is None
    assert CPM._exact_dir(EvilInt(2, 1)) == 0
    assert CPM._exact_dir(1.0) == 0
    assert FIB._exact_dir(EvilInt(2, 1)) == 0
    assert RR._direction(EvilInt(2, 1)) is None
    assert MR._exact_dir(1) == 1 and CPM._exact_dir(-1) == -1


def test_chart_mtf_and_fvg_limit_prices_exact():
    assert CPM._finite_pos(EvilFloat(-5.0, 4000.0)) is None
    assert FL._strict_price(EvilFloat(-5.0, 4000.0)) is None
    assert FL._strict_nonneg(EvilFloat(-5.0, 0.24)) is None
    assert FIB._strict(EvilFloat(-5.0, 4000.0)) is None
    assert CPM._finite_pos(4000.0) == 4000.0


def test_declare_floor_ladder_forged():
    honest = FL.declare_floor_ladder(
        entry=4000.0, stop=3990.0, direction=1, pools=[4020.0])
    assert honest.tp1 is not None and honest.tp1 > 4000.0
    for kw in ({"entry": EvilFloat(1.0, 4000.0)},
               {"direction": EvilInt(2, 1)},
               {"spread": 1e7}, {"spread": EvilFloat(0.0, 0.24)}):
        base = {"entry": 4000.0, "stop": 3990.0, "direction": 1}
        base.update(kw)
        assert FL.declare_floor_ladder(**base).tp1 is None


# ------------------------------------------------------------------- fib

_TRIG = NS(direction=1, target=4100.0, zone=(4038.2, 4076.4),
           entry=4050.0, stop=4040.0, index=5)


def test_fib_honest_and_ratio_bounds():
    assert FIB.extension_target(_TRIG, 1.618) == pytest.approx(4161.8)
    for ratio in (0.0, 0.5, -2.0, 100.0, EvilFloat(0.0, 1.618)):
        assert np.isnan(FIB.extension_target(_TRIG, ratio))


def test_fib_structural_negative_and_evil_swings():
    assert FIB.structural_target(_TRIG, [(3, 4200.0, 1)]) == 4200.0
    assert FIB.structural_target(_TRIG, [(-100, 4200.0, 1)]) is None
    assert FIB.structural_target(
        _TRIG, [(3, 4200.0, EvilInt(7, 1))]) is None
    assert FIB.structural_target(_TRIG, "junk") is None
    assert FIB.structural_target(_TRIG, [(3, 4200.0, 1)] * 3) == 4200.0


def test_fib_excursions_total_and_sound():
    assert FIB.excursions([4100.0] * 10, [4000.0] * 10,
                          _TRIG, 8) == (5.0, 5.0)
    assert FIB.excursions(None, None, _TRIG, 8) == (0.0, 0.0)
    assert FIB.excursions(["4100"] * 10, ["4000"] * 10,
                          _TRIG, 8) == (0.0, 0.0)
    wrong = NS(direction=1, entry=4050.0, stop=4060.0, index=5)
    assert FIB.excursions([4100.0] * 10, [4000.0] * 10,
                          wrong, 8) == (0.0, 0.0)
    inverted = FIB.excursions([4000.0] * 10, [4100.0] * 10,
                              _TRIG, 8)
    assert inverted == (0.0, 0.0)


def test_fib_variant_stats_aliased_huge_secret():
    row = {"r": 1.0, "tgt_r": 2.0, "mae_r": 0.5, "mfe_r": 1.0,
           "session": "asia", "why": "target"}
    assert FIB.variant_stats([row, dict(row)])["n"] == 2
    assert FIB.variant_stats([row] * 100)["n"] == 1
    huge = FIB.variant_stats([dict(row, r=1e308), dict(row, r=1e308)])
    assert huge["n"] == 0 or np.isfinite(huge["exp"])
    secret = FIB.variant_stats(
        [dict(row, why="x\nSECRET=abc", mae_r=-9.0)])
    assert secret["n"] == 0
    assert "SECRET" not in json.dumps(secret)


def test_fib_ladder_evil_bars():
    out = FIB.simulate_ladder([4200.0] * 20, [4045.0] * 20,
                              [4060.0] * 20, _TRIG, 4150.0)
    assert out is not None and out["why"] == "both_targets"
    assert FIB.simulate_ladder(
        [EvilFloat(1.0, 4200.0)] * 20, [4045.0] * 20,
        [4060.0] * 20, _TRIG, 4150.0) is None


# -------------------------------------------------------------- checklist

def test_checklist_inverted_foreign_evil_tag_abstains():
    n = 30
    touch = NS(direction=1, touch_index=20, break_index=18,
               tags=["sweep_head"], qm_level=4000.0, target_r=3.0,
               p2_index=10)
    honest = QC.checklist_evidence(
        touch, np.full(n, 4000.0), np.full(n, 4001.0),
        np.full(n, 3999.0), np.full(n, 4000.0))
    assert honest["conviction"] > 0
    inverted = QC.checklist_evidence(
        touch, np.full(n, 4000.0), np.full(n, 3990.0),
        np.full(n, 4010.0), np.full(n, 4005.0))
    assert inverted["conviction"] == 0.0 and not inverted["evidence"]
    foreign = NS(**{**vars(touch), "qm_level": 1.08})
    out = QC.checklist_evidence(
        foreign, np.full(n, 4000.0), np.full(n, 4001.0),
        np.full(n, 3999.0), np.full(n, 4000.0))
    assert out["conviction"] == 0.0 and not out["evidence"]

    class EvilTag:
        def __eq__(self, other):
            return True

        def __hash__(self):
            return 1

    evil = NS(**{**vars(touch), "tags": [EvilTag()]})
    out = QC.checklist_evidence(
        evil, np.full(n, 4000.0), np.full(n, 4001.0),
        np.full(n, 3999.0), np.full(n, 4000.0))
    assert "sweep_head" not in out["evidence"]
    assert "displacement_break" not in out["evidence"]


# ------------------------------------------------------------- qm daily

def _d1(closes):
    idx = pd.date_range("2025-01-01", periods=len(closes),
                        freq="D", tz="UTC")
    return pd.DataFrame({"close": closes}, index=idx)


def test_d1_bias_scale_and_totality():
    assert QD.d1_bias_from_frame(_d1(np.linspace(3000, 3400, 150))) == 1
    assert QD.d1_bias_from_frame(_d1(np.linspace(1.05, 1.15, 150))) == 0
    assert QD.d1_bias_from_frame(_d1(np.linspace(-500, -100, 150))) == 0
    assert QD.d1_bias_from_frame(iter(range(200))) == 0

    class EvilLen:
        def __len__(self):
            raise RuntimeError("boom")

    assert QD.d1_bias_from_frame(EvilLen()) == 0


def test_qm_daily_filter_snapshots_bias():
    pb = QD.QMM15DailyPlaybook()
    pb.set_d1_bias(1)

    class Flip:
        def __init__(self, direction):
            self._d = direction

        @property
        def direction(self):
            pb.d1_bias = -1  # callback flips the gate mid-filter
            return self._d

    # Drive the filter shape directly through candidates' contract:
    # a flipping direction must not let the opposite side through
    # by rewriting the bias the filter compares against.
    try:
        QD.QMM15Playbook.candidates = lambda self, ctx: [
            Flip(1), Flip(-1)]
        # Unwrapped filter unit: the base wrapper sound-checks
        # candidates, which would mask the filter's own TOCTOU.
        out = QD.QMM15DailyPlaybook.candidates.__wrapped__(
            pb, None)
    finally:
        # Delete, never assign back: an explicit class attr
        # shadows the playbook identity for later suites.
        del QD.QMM15Playbook.candidates
    assert [c._d for c in out] == [1]


# ------------------------------------------------------------------ macd

def test_macd_grade_regime_dashboard_exact():
    assert MAC.grade_of(90.0) == "A+"
    assert MAC.grade_of("999") == "C"
    assert MAC.grade_of(EvilFloat(0.0, 999.0)) == "C"
    assert MAC.grade_of(True) == "C"
    assert MAC.regime_state_of(Decimal(999)) == "CHOP"
    line = MAC.dashboard_line(
        {"momentum": "x\nSECRET=abc", "regime": "y" * 5000,
         "trade": NS(), "last": ["z"], "bias": EvilInt(7, 1),
         "regime_score": "999"})
    assert "SECRET" not in line and "\n" not in line
    assert len(line) < 300
    assert "no direction" in line


def test_macd_params_bounds_and_exact():
    p = MAC.MacdParams(fast_length=10 ** 9,
                       hist_strength_target=EvilFloat(-1.0, 1.25),
                       macd_ma=EvilStr("XXX", "EMA"),
                       atr_tp_r=(1.5, 0.5, 0.5),
                       fixed_tp_pips=(EvilInt(1, 500), 1000, 1500),
                       xau_pip_size=0.0, min_body_ratio=99.0,
                       enable_reversal=EvilStr("no", "yes"))
    assert p.fast_length <= 10000
    assert p.hist_strength_target == MAC.DEFAULT_PARAMS \
        .hist_strength_target
    assert p.macd_ma == "EMA" and type(p.macd_ma) is str
    assert p.atr_tp_r == MAC.DEFAULT_PARAMS.atr_tp_r
    assert p.fixed_tp_pips == MAC.DEFAULT_PARAMS.fixed_tp_pips
    assert p.xau_pip_size > 0
    assert p.min_body_ratio <= 1.0
    assert p.enable_reversal is True  # default, not the evil lie
    assert MAC.MacdParams().fast_length == 12


def test_macd_compute_indicators_exact_arrays():
    n = 60
    c = np.linspace(4000, 4100, n)
    honest = MAC.compute_indicators(c, c + 1, c - 1, c,
                                    MAC.DEFAULT_PARAMS)
    assert np.isfinite(honest["macd"][-1])
    junk = MAC.compute_indicators(["4000"] * n, c, c, c,
                                  MAC.DEFAULT_PARAMS)
    assert not np.isfinite(junk["macd"][-1])
    trunc = MAC.compute_indicators(c, c[:10], c, c,
                                   MAC.DEFAULT_PARAMS)
    assert not np.isfinite(trunc["macd"][-1])


# ------------------------------------------------------------------ loads

def test_ob_and_strategy_load_validation(tmp_path):
    root = tmp_path / "root"
    (root / "mt5-M15").mkdir(parents=True)
    (root / "mt5-M15-20251201-20261211.csv").write_text(
        "time,close\n2026-01-01,4000\n")
    (tmp_path / "secret-20251201-20261211.csv").write_text(
        "time,close\n2026-01-01,9999\n")
    assert OB.load("M15", root=str(root)).iloc[0]["close"] == 4000
    with pytest.raises(ValueError) as exc:
        OB.load("M15/../../secret", root=str(root))
    assert "secret" not in str(exc.value)
    with pytest.raises(ValueError):
        OB.load("m15", root=str(root))
    with pytest.raises(ValueError) as exc2:
        SB.load("SECRET=abc\nxyz", root=str(root))
    assert "SECRET" not in str(exc2.value)


# --------------------------------------------------------- restored pending

def test_order_block_restored_dedupe_cursor_width():
    pb = OBK.OrderBlockPlaybook()
    honest = {"direction": 1, "top": 4005.0, "bottom": 3995.0,
              "ob_idx": 40, "formed_idx": 45}
    pb.import_state({"processed": 45,
                     "engine": {"pending": [honest, dict(honest),
                                            honest]}})
    assert len(pb.export_state()["engine"]["pending"]) == 1
    # Honest restored pending still emits on the touch bar.
    sigs = pb.live_signal([], 46, df=_frame(80))
    assert len(sigs) == 1 and sigs[0].kind == "order_block"
    for bad in (dict(honest, formed_idx=999, ob_idx=995),
                dict(honest, top=1e7, bottom=1.0),
                dict(honest, top=1.10, bottom=1.05)):
        pb2 = OBK.OrderBlockPlaybook()
        pb2.import_state({"processed": 45,
                          "engine": {"pending": [bad]}})
        assert pb2.export_state()["engine"]["pending"] == []
    ancient = OBK.OrderBlockPlaybook()
    ancient.import_state({"processed": 200,
                          "engine": {"pending": [honest]}})
    assert ancient.export_state()["engine"]["pending"] == []


def test_trap_and_v_restored_dedupe_cursor():
    trap = {"direction": 1, "level": 4000.0, "extreme": 3990.0,
            "swing_idx": 40, "break_idx": 45, "deadline": 48}
    pb = RT.RetracementTrapPlaybook()
    pb.import_state({"processed": 45,
                     "engine": {"pending": [trap, dict(trap)],
                                "consumed": []}})
    assert len(pb.export_state()["engine"]["pending"]) == 1
    for bad in (dict(trap, deadline=9999), dict(trap, break_idx=999,
                                               deadline=1000),
                dict(trap, extreme=1.0)):
        pb2 = RT.RetracementTrapPlaybook()
        pb2.import_state({"processed": 45,
                          "engine": {"pending": [bad],
                                     "consumed": []}})
        assert pb2.export_state()["engine"]["pending"] == []
    spike = {"direction": 1, "spike_idx": 45, "extreme": 3990.0,
             "mid": 4000.0, "expiry": 48}
    pv = VR.VReversalPlaybook()
    pv.import_state({"processed": 45,
                     "engine": {"pending": [spike, dict(spike),
                                            dict(spike,
                                                 spike_idx=44)]}})
    assert len(pv.export_state()["engine"]["pending"]) == 1
    pv2 = VR.VReversalPlaybook()
    pv2.import_state({"processed": 45,
                      "engine": {"pending": [dict(spike,
                                                  expiry=9999)]}})
    assert pv2.export_state()["engine"]["pending"] == []


def test_levels_h4_touch_and_prev_bounds():
    touch = {"direction": 1, "touch_index": 45, "qm_level": 4000.0,
             "head": 3990.0, "neckline": 4020.0, "break_index": 40,
             "p0_index": 10, "p1_index": 20, "p2_index": 30,
             "atr": 5.0, "tags": ["sweep_head"],
             "stop_buffer_atr": 0.25, "max_hold_bars": 16,
             "min_target_r": 1.5}
    assert LH._touch_from_dict(touch) is not None
    for bad in (dict(touch, tags=["x\nSECRET=abc"]),
                dict(touch, tags=["sweep_head"] * 100),
                dict(touch, atr=1e7), dict(touch, head=1.0),
                dict(touch, neckline=1e7),
                dict(touch, max_hold_bars=10 ** 7),
                dict(touch, stop_buffer_atr=999.0)):
        assert LH._touch_from_dict(bad) is None
    pb = LH.LevelsH4SupBuyPlaybook()
    pb.import_state({"processed": 45, "qm_prev": [touch, dict(touch)]})
    assert len(pb.export_state()["qm_prev"]) == 1


# ------------------------------------------------------------ trend/chart

def test_trend_ema_and_context_total():
    x = np.full(60, 4000.0)
    assert np.isfinite(TF.ema(x, 20)[-1])
    assert not np.isfinite(TF.ema(["4000"] * 60, 20)[-1])
    assert not np.isfinite(TF.ema(x, EvilInt(2, 20))[-1])
    ctx = TF.TrendContext({"M15": _frame(80, freq="15min")}, "M15")
    assert len(ctx.c) == 80
    junk = TF.TrendContext({"M15": _frame(80, freq="15min")}, ["M15"])
    assert len(junk.c) == 0
    strdf = _frame(80, freq="15min")
    strdf["close"] = strdf["close"].astype(str)
    assert len(TF.TrendContext({"M15": strdf}, "M15").c) == 0


def test_chart_mtf_earner_bias_total():
    df = _frame(120, freq="15min")
    assert CPM.earner_triggers_mtf(["x"], "M15", df, df) == []
    assert CPM.earner_triggers_mtf(
        EvilStr("xxx", "diamond_dn"), EvilStr("xxx", "M15"),
        df, df) == []
    out = CPM.bias_series(df, ["M15"], df)
    assert len(out) == len(df) and np.isnan(out).all()


# ------------------------------------------------------------- params/ctx

def test_qm_params_and_level_context_forged():
    p = QM.QMParams(swing_n=-5, atr_n="14", base_score=9999.0,
                    kind="x\nSECRET", name="qm_m5",
                    min_target_r=-1.0, clock_expiry="yes")
    assert 1 <= p.swing_n <= 20
    assert p.base_score <= 100.0
    assert "SECRET" not in p.kind
    assert p.min_target_r > 0
    assert p.clock_expiry is False
    assert QM.M5_PARAMS.swing_n == 3
    forged = LQ.H4LevelContext(level_price=4000.0, level_bar=10,
                               level_dist_atr=-5.0, atr_h4=-1.0,
                               reclaimed=True, structure_up=True)
    assert forged.at_level is False
    honest = LQ.H4LevelContext(level_price=4000.0, level_bar=10,
                               level_dist_atr=0.1, atr_h4=5.0,
                               reclaimed=False, structure_up=True)
    assert honest.at_level is True


def test_mean_reversion_value_block_and_setters():
    block = MR._value_block(
        {"status": "ok", "poc": 4000.0, "vah": 4010.0,
         "val": 3990.0, "day_key": "2026-01-05", "bars": 80,
         "volume_basis": "tick_volume", "migration": {
             "poc": "rising", "vah": "steady", "val": "falling",
             "poc_delta": 1.0, "vah_delta": 0.0,
             "val_delta": -1.0}})
    assert block is not None and block["poc"] == 4000.0
    forged = MR._value_block(
        {"status": "ok", "poc": "4000", "vah": b"4010", "val": True,
         "day_key": "x\nSECRET", "bars": 10 ** 9,
         "volume_basis": NS(), "migration": "y" * 9999})
    assert forged is None
    pb = MR.MeanReversionExtensionFadePlaybook()
    pb.set_htf_frame(None, tf="H4\nSECRET=" + "x" * 999)
    assert "\n" not in pb._htf_tf and len(pb._htf_tf) <= 8
    pb.set_formation_tf(EvilStr("XXX", "M5"))
    assert pb._trigger_tf != "XXX"
    pb.set_situation("junk\nSECRET")
    assert pb._situation is None
    tm = TM.TrendImpulsePullbackPlaybook()
    tm.set_situation("junk")
    assert tm._situation is None
    ve = VE.VolExpansionEscapePlaybook()
    ve.set_formation_tf(EvilStr("XXX", "H1"))
    assert ve._tf == "H1" and type(ve._tf) is str


def test_paul_setup_geometry_bounds():
    ts = pd.Timestamp("2026-01-05", tz="UTC")
    assert PA._setup_ok(ts, 1, 3990.0, 4000.0)
    assert not PA._setup_ok(ts, 1, 1.05, 1.08)
    assert not PA._setup_ok(pd.Timestamp("2026-01-05"), 1,
                            3990.0, 4000.0)
    assert not PA._setup_ok(ts, 1, 1.0, 4000.0)
