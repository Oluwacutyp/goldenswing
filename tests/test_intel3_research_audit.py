"""Intel3 audit: confluence / v2 / FVG / research harness / Bill Williams.

Probe-confirmed corrupt-input defects.  Doctrine: fail closed, absent
never fabricated, finite or absent, exact types (no str/bool coercion).
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.confluence import (
    ConfluenceConfig,
    ConfluenceEngine,
    ScoredCandidate,
    context_bonuses,
    cost_gate_ok,
    forecast_agreement,
    map_bonuses,
    trap_bonuses,
)
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.risk import RiskGuards
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks.base import Candidate, EngineContext, Playbook
from goldenswing.research.bill_williams import evaluation as bw_eval
from goldenswing.research.bill_williams import journal as bw_journal
from goldenswing.research.bill_williams.indicators import (
    PreparedWilliams,
    annotate,
    smma,
)
from goldenswing.research.bill_williams.strategy import (
    run_strategy,
    scan_events,
    simulate,
)
from goldenswing.research.harness.leakage import (
    ForwardStats,
    assert_causal,
    assert_no_future_decisions,
    assert_no_outcome_leakage,
    fit_forward_stats,
    validate_no_oos_contamination,
)
from goldenswing.research.harness.metrics import (
    compute_backtest,
    compute_relative_degradation,
)
from goldenswing.research.harness.mt5_export import (
    load_mt5_export,
    samples_from_candidates,
)
from goldenswing.research.harness.samples import (
    ExecutionAssumptions,
    TradeSample,
    ensure_not_zero_friction,
)
from goldenswing.research.harness.smc_features import smc_features
from goldenswing.research.harness.splitting import (
    embargo_delta,
    horizon_seconds,
    split_temporal,
    walk_forward_folds,
)
from goldenswing.research.harness.triple_barrier import (
    TripleBarrierConfig,
    TripleBarrierLabeler,
)
from goldenswing.research.harness.walkforward import OOSGate, WalkForwardEngine
from goldenswing.v2_confluence.engine import (
    ConfluenceZone,
    Factor,
    dedupe_cross_category,
    dedupe_within_category,
    is_high_quality,
    score_confluence,
    score_zone,
)
from goldenswing.v2_confluence.fvg import FVGTracker, FVGZone, scan_fvgs

NAN = float("nan")
INF = float("inf")
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


# --------------------------------------------------------------- confluence
def _sig(index=10, direction=1, score=70.0, **kw):
    base = {"index": index, "timestamp": None, "direction": direction,
            "score": score, "kind": "sweep_reversal",
            "entry_ref": 100.0, "invalidation": 99.0,
            "targets": [102.0], "atr": 1.0, "factors": ["test"]}
    base.update(kw)
    return GoldenSignal(**base)


def _oc(index=10, r=0.5, score=70.0, exit_index=None, entry_index=None):
    return Outcome(signal=_sig(index, score=score),
                   entry_index=index + 1 if entry_index is None
                   else entry_index,
                   exit_index=index + 5 if exit_index is None
                   else exit_index,
                   exit_reason="target", r_net=r, hold_bars=4)


def _cand(index=10, r=0.5, score=70.0, base=70.0, **kw):
    return Candidate(playbook="sweep_reversal",
                     outcome=_oc(index, r, score, **kw),
                     base_score=base, thesis="t")


class _PB(Playbook):
    name = "range_pb"
    live = True
    live_threshold = 60.0
    regime_scope = "range"

    def candidates(self, ctx):
        return []


def _engine(tmp_path, pbs=None):
    eng = ConfluenceEngine(pbs or [_PB()],
                           RiskGuards(tmp_path / "r.json"),
                           TradeJournal(tmp_path / "j.jsonl"))
    df = pd.DataFrame({"open": [100.0] * 50, "high": [101.0] * 50,
                       "low": [99.0] * 50, "close": [100.0] * 50})
    return eng, EngineContext(df=df, states=[], years=1.0)


@pytest.mark.parametrize("regime", ["junk", None, 123, True,
                                    "rangee", ""])
def test_gate_unknown_regime_blocked(tmp_path, regime):
    eng, ctx = _engine(tmp_path)
    verdict = {"allowed": True, "direction": 1, "regime": regime}
    ok, reason = eng.gate_paper_signal(_PB(), _sig(), ctx,
                                       hierarchy_verdict=verdict)
    assert not ok and "regime" in reason


def test_gate_known_regime_and_junk_verdict_fields(tmp_path):
    eng, ctx = _engine(tmp_path)
    ok, _ = eng.gate_paper_signal(
        _PB(), _sig(), ctx,
        hierarchy_verdict={"allowed": True, "direction": 1,
                           "regime": "range"})
    assert ok
    # Judge11c vocabulary: padding / case / synonym spellings
    # are the regime they name ("ranging" passes a range
    # scope in test_judge11c), so "range " is range — and a
    # padded/capitalised TREND is trend, blocked by scope
    # mismatch for this range playbook, never waved through.
    for regime in ("range ", " ranging ", "RANGE"):
        ok, _ = eng.gate_paper_signal(
            _PB(), _sig(), ctx,
            hierarchy_verdict={"allowed": True, "direction": 1,
                               "regime": regime})
        assert ok, regime
    for regime in ("TREND", "trend ", "trending"):
        ok, reason = eng.gate_paper_signal(
            _PB(), _sig(), ctx,
            hierarchy_verdict={"allowed": True, "direction": 1,
                               "regime": regime})
        assert not ok and "regime" in reason, regime
    for verdict in ({"allowed": "yes", "direction": 1, "regime": "range"},
                    {"allowed": True, "direction": "1", "regime": "range"},
                    {"allowed": True, "direction": True,
                     "regime": "range"}):
        ok, _ = eng.gate_paper_signal(_PB(), _sig(), ctx,
                                      hierarchy_verdict=verdict)
        assert not ok
    # junk signal / playbook / ctx never crash the gates
    assert not eng.gate_paper_signal(None, None, None)[0]
    assert not eng.hard_line_check(None, None, None)[0]
    findings = eng.hard_line_findings(None, None, None)
    assert len(findings) == 4 and not any(f["ok"] for f in findings)


def test_live_book_corrupt_candidates_never_booked(tmp_path):
    # Real shape (b46b): a candidate carries its playbook's
    # registered name (playbook=self.name in production), and
    # an unregistered name gets NO live threshold (judge7c) —
    # the fixture's "sweep_reversal" candidate under a
    # "range_pb" engine booked nothing at all, corrupt or not.
    class _LivePB(_PB):
        name = "sweep_reversal"

    eng, ctx = _engine(tmp_path, [_LivePB()])
    from goldenswing.confluence import EngineReport
    bad = [
        ScoredCandidate(_cand(10, score=NAN), 70.0),
        ScoredCandidate(_cand(10, r=INF), 70.0),
        ScoredCandidate(_cand(10, r=NAN), 70.0),
        ScoredCandidate(_cand(10, exit_index=-5), 70.0),
        ScoredCandidate(_cand(10, entry_index=-1), 70.0),
        ScoredCandidate(_cand(-3), 70.0),
        ScoredCandidate(_cand(10), NAN),
        ScoredCandidate(_cand(10, score="70"), 70.0),
    ]
    for sc in bad:
        rep = EngineReport()
        assert eng._run_live_book(ctx, [sc], rep) == []
    # exit -5 must not unlock overlap for the next candidate either
    rep = EngineReport()
    book = eng._run_live_book(
        ctx, [ScoredCandidate(_cand(10, exit_index=-5), 90.0),
              ScoredCandidate(_cand(11), 80.0)], rep)
    assert [o.signal.index for o in book] == [11]


def test_greedy_corrupt_outcomes_skipped():
    outs = [_oc(0, exit_index=-5), _oc(2), _oc(10, r=INF),
            _oc(20, score=NAN), _oc(30)]
    assert [o.signal.index for o in
            ConfluenceEngine._greedy(outs, 60.0)] == [2, 30]
    assert ConfluenceEngine._greedy(None, 60.0) == []
    assert ConfluenceEngine._greedy([None, "x"], "60") == []


def test_journal_negative_indices_do_not_wrap(tmp_path):
    eng, ctx = _engine(tmp_path)
    cand = _cand(10, entry_index=-1, exit_index=-1)
    sc = ScoredCandidate(cand, 70.0)
    eng._journal_open(ctx, sc, 100.0)
    eng._journal_close(ctx, sc, 10.0)
    recs = eng.journal.records()
    # absent (NaN written, None on read), not the last bar's 100.0
    assert recs[0]["entry"] is None or math.isnan(recs[0]["entry"])
    assert recs[1]["exit"] is None or math.isnan(recs[1]["exit"])


def _state_with_divergences(divs):
    fs = SimpleNamespace(divergence=SimpleNamespace(divergences=divs))
    return SimpleNamespace(features=fs, atr=1.0, close=100.0,
                           active_fvgs=[])


def test_divergence_junk_mints_no_bonus():
    cfg = ConfluenceConfig()
    for divs in ([None], ["bull_reg"],
                 [SimpleNamespace(kind="junk")],
                 [SimpleNamespace(kind="bull_reg", pivot_a=0, pivot_b=1,
                                  confirmed_at=99, price_a=1.0,
                                  price_b=2.0, rsi_a=30.0, rsi_b=40.0,
                                  rsi_period=14)]):
        ctx = SimpleNamespace(states=[_state_with_divergences(divs)] * 6)
        total, _ = context_bonuses(_cand(5), ctx, cfg)
        assert total == 0.0, divs
    good = SimpleNamespace(kind="bull_reg", pivot_a=0, pivot_b=3,
                           confirmed_at=5, price_a=99.0, price_b=98.0,
                           rsi_a=30.0, rsi_b=40.0, rsi_period=14)
    ctx = SimpleNamespace(states=[_state_with_divergences([good])] * 6)
    assert context_bonuses(_cand(5), ctx, cfg)[0] == 3.0
    # state None in the list: no crash, no bonus
    ctx = SimpleNamespace(states=[None] * 6)
    assert context_bonuses(_cand(5), ctx, cfg) == (0.0, [])


@pytest.mark.parametrize("spread", [INF, NAN, -5.0, 0.0, "0.2", True])
def test_cost_gate_corrupt_spread_closed(spread):
    ok, reason = cost_gate_ok(_sig(), 100.0, ConfluenceConfig(),
                              spread_px=spread)
    assert not ok and "spread" in reason


def test_cost_gate_sanitizes_mutated_cfg_and_junk_targets():
    cfg = ConfluenceConfig(min_net_tp1_r=-1e308)
    assert cfg.min_net_tp1_r == 0.6
    cfg = ConfluenceConfig()
    cfg.min_net_tp1_r = -1e308
    cfg.cost_bps = NAN
    # tp1 1.02R-ish signal: default floor 0.6 must still bite via
    # a target too close; and a good signal still passes defaults.
    assert cost_gate_ok(_sig(), 100.0, cfg)[0]
    assert not cost_gate_ok(_sig(targets=[100.2]), 100.0, cfg)[0]
    # Str target is unreadable declared geometry: gate fails
    # closed, never coerced to 110 and never dropped to the
    # pine fallback (judge8c — fallback passed a failing TP1).
    ok, reason = cost_gate_ok(_sig(targets=["110"]), 100.0,
                              ConfluenceConfig())
    assert not ok and "corrupt-targets" in reason
    cfg2 = ConfluenceConfig(bonus_aoc=1e308, magnet_tol_atr=INF)
    assert cfg2.bonus_aoc == 4.0 and cfg2.magnet_tol_atr == 0.5
    cfg2.bonus_divergence = NAN
    ctx = SimpleNamespace(states=[_state_with_divergences(
        [SimpleNamespace(kind="bull_reg", pivot_a=0, pivot_b=3,
                         confirmed_at=5, price_a=99.0, price_b=98.0,
                         rsi_a=30.0, rsi_b=40.0, rsi_period=14)])] * 6)
    total, _ = context_bonuses(_cand(5), ctx, cfg2)
    assert total == 3.0  # sanitized default, not NaN


def test_forecast_str_rank_and_map_trap_junk():
    table = SimpleNamespace(scores={
        24: SimpleNamespace(rank=lambda d, i: "99", tag="1d"),
        72: SimpleNamespace(rank=lambda d, i: True, tag="3d")})
    assert forecast_agreement(5, 1, table)[0] == 0
    pb = SimpleNamespace(hunting_ground=SimpleNamespace(
        bonuses={("session", "london"): 1e308}))
    ctx = SimpleNamespace(states=5)
    assert map_bonuses(_cand(5), pb, ctx) == (0.0, [])
    assert map_bonuses(None, None, None) == (0.0, [])
    assert trap_bonuses(5, 1, ["trendline_retest"], None,
                        ConfluenceConfig()) == (0.0, [])
    assert trap_bonuses(5, 1, "trendline_retest", None,
                        ConfluenceConfig()) == (0.0, [])


# ------------------------------------------------------------------- v2
def test_v2_zone_bounds_finite_and_direction_exact_tokens():
    z = score_confluence(100.0, structure=[
        Factor("structure", 100.0, 1, "unsupported")],
        atr=1e308, tol_atr=1e308)
    assert math.isfinite(z.top) and math.isfinite(z.bottom)
    assert z.direction == 0
    z = score_confluence(100.0, structure=[
        Factor("structure", 100.0, 1, "support")], atr=10.0)
    assert z.direction == 1 and z.score == 1


def test_v2_category_mismatch_and_str_level():
    z = score_confluence(100.0, structure=[
        Factor("fvg", 100.0, 1, "bullish")], atr=10.0)
    assert z.score == 0
    z = score_confluence(100.0, structure=[
        Factor("structure", "100", 1, "support")], atr=10.0)
    assert z.score == 0
    assert dedupe_within_category(
        [Factor("structure", "100", 1, "support")], 1.0) == []


def test_v2_score_zone_atr0_and_fib_range():
    assert score_zone(100.0, 0.0, structure_levels=[(100.0, "support")],
                      fib_levels=[(100.0, 999.0)],
                      vp_levels=["anything"]).score == 0
    assert score_zone(100.0, 10.0, fib_levels=[(100.0, 999.0)]).score == 0
    assert score_zone(100.0, 10.0, vp_levels=["anything"]).score == 0
    z = score_zone(100.0, 10.0, structure_levels=[(100.0, "support")],
                   fib_levels=[(100.0, 0.618)], vp_levels=["POC"])
    assert z.score == 3


def test_v2_dedupe_no_transitive_chaining_same_object():
    fs = [Factor("structure", p, i, "support")
          for i, p in enumerate([100.0, 100.4, 100.8])]
    out = dedupe_within_category(fs, atr=1.0)  # thresh 0.5
    assert len(out) == 2
    f = Factor("fvg", 100.0, 1, "bullish")
    survivors, notes = dedupe_cross_category([f, f])
    assert survivors == [f] and notes == []


def test_v2_is_high_quality_forged_score():
    # Producer shape (score_confluence): factor strings are
    # "category:label" pillars and direction is the zone's
    # vote.  Judge11c made bare ["a", "b"] forged — factor
    # strings must be real pillars — so the honest zone
    # below is producer-shaped, and the bare strings are
    # pinned as never quality.
    pillars = ["structure:support", "vp:POC"]
    assert not is_high_quality(ConfluenceZone(101, 99, 100, 999,
                                              factors=pillars,
                                              direction=1))
    assert not is_high_quality(ConfluenceZone(INF, 99, 100, 2,
                                              factors=pillars,
                                              direction=1))
    assert not is_high_quality(ConfluenceZone(101, 99, 100, 2,
                                              factors=["a", "b"],
                                              direction=1))
    assert not is_high_quality(ConfluenceZone(101, 99, 100, 2,
                                              factors=pillars,
                                              direction=-1))
    assert is_high_quality(ConfluenceZone(101, 99, 100, 2,
                                          factors=pillars,
                                          direction=1))


# ------------------------------------------------------------------ fvg
@pytest.mark.parametrize("h,l,idx,gap", [
    (INF, 99.0, 0, False), (100.0, NAN, 0, False),
    (99.0, 100.0, 0, False), (-100.0, -101.0, 0, False),
    (100.0, 99.0, 0.0, False), (100.0, 99.0, "0", False),
    ("100", 99.0, 0, False), (True, 99.0, 0, False),
    (100.0, 99.0, 0, "false"), (100.0, 99.0, -1, False),
])
def test_fvg_on_bar_exact_types(h, l, idx, gap):
    t = FVGTracker()
    with pytest.raises(ValueError):
        t.on_bar(h, l, idx, gap_before=gap)
    assert t.last_idx == -1 and t.zones == []


def test_fvg_from_dict_forged_and_missing():
    good = {"top": 102.0, "bottom": 100.0, "mid": 101.0, "direction": 1,
            "formed_idx": 5, "anchor_idx": 4, "status": "ACTIVE",
            "mitigated_idx": None, "suspect": False}
    assert FVGZone.from_dict(good).status == "ACTIVE"
    for bad in ({**good, "status": "FORGED"}, {**good, "direction": 2},
                {**good, "direction": True}, {**good, "top": 99.0},
                {**good, "mid": NAN}, {**good, "mid": 50.0},
                {k: v for k, v in good.items() if k != "top"},
                None, "x", {**good, "suspect": "false"}):
        with pytest.raises(ValueError):
            FVGZone.from_dict(bad)
    with pytest.raises(ValueError):
        FVGTracker.from_dict({"zones": [{**good, "status": "FORGED"}],
                              "last_idx": 9})
    with pytest.raises(ValueError):
        FVGTracker.from_dict(None)


def test_fvg_scan_mismatch_keep_bars_nearest_nan():
    with pytest.raises(ValueError):
        scan_fvgs([101.0, 102.0], [99.0])
    with pytest.raises(ValueError):
        FVGTracker(keep_bars=2)
    with pytest.raises(ValueError):
        FVGTracker(max_age_bars=NAN)
    t = FVGTracker()
    t.on_bar(100.0, 99.0, 0)
    t.on_bar(101.0, 100.0, 1)
    zones = t.on_bar(103.0, 102.0, 2)
    assert len(zones) == 1
    assert t.nearest(NAN) is None
    assert t.nearest("102") is None
    assert t.active(direction=2) == []
    assert t.nearest(102.0) is zones[0]


# ------------------------------------------------------------- research
def _sample(i=0, **kw):
    base = {"sample_id": f"s{i}", "playbook": "t", "direction": 1,
            "decision_ts": T0 + timedelta(days=i),
            "outcome_ts": T0 + timedelta(days=i, hours=2),
            "r_gross": 1.0, "risk_usd": 10.0}
    base.update(kw)
    return TradeSample(**base)


def _samples(n, **kw):
    return [_sample(i, **kw) for i in range(n)]


@pytest.mark.parametrize("kw", [
    {"spread_usd": -100.0}, {"spread_usd": NAN}, {"spread_usd": INF},
    {"spread_usd": "0.2"}, {"direction": True}, {"direction": 1.0},
    {"direction": "1"}, {"decision_ts": pd.NaT},
    {"decision_ts": "2026-01-01"}, {"outcome_ts": "2026-01-02"},
    {"r_gross": "1"}, {"r_gross": True}, {"risk_usd": INF},
    {"entry_index": -2}, {"entry_index": 5, "exit_index": 3},
    {"sample_id": ""}, {"playbook": None},
])
def test_trade_sample_exact(kw):
    with pytest.raises(ValueError):
        _sample(**kw)


def test_execution_assumptions_exact():
    for kw in ({"spread_usd": INF}, {"spread_usd": True},
               {"spread_usd": "0.24"}, {"slippage_usd": NAN},
               {"provenance": 5}):
        with pytest.raises(ValueError):
            ExecutionAssumptions(**kw)
    with pytest.raises(ValueError):
        ensure_not_zero_friction(ExecutionAssumptions(),
                                 allow="false")
    with pytest.raises(ValueError):
        ExecutionAssumptions.gs_export().with_perturbation(spread=NAN)


def test_leakage_nat_tol_empty_inf():
    s = _samples(3)
    with pytest.raises(ValueError):
        assert_no_future_decisions(s, pd.NaT)
    with pytest.raises(ValueError):
        assert_no_outcome_leakage(s, "2026-01-02")
    bars = pd.DataFrame({"close": [1.0, 2.0, 3.0]})
    for tol in (NAN, INF, -1.0, "0"):
        with pytest.raises(ValueError):
            assert_causal(lambda d: d, bars, [1], tol=tol)
    with pytest.raises(ValueError):
        assert_causal(lambda d: d, bars, [])
    with pytest.raises(ValueError):
        assert_causal(lambda d: d, bars, [True])
    inf_frame = lambda d: pd.DataFrame({"x": [INF] * len(d)},
                                       index=d.index)
    with pytest.raises(AssertionError):
        assert_causal(inf_frame, bars, [1])
    for vals in ([1.0, INF], [True, 2.0], ["1"], []):
        with pytest.raises(ValueError):
            fit_forward_stats(vals)
    with pytest.raises(ValueError):
        ForwardStats(NAN, 1.0)
    with pytest.raises(ValueError):
        validate_no_oos_contamination("false")


@pytest.mark.parametrize("kw", [
    {"purge_seconds": NAN}, {"embargo_seconds": INF},
    {"val_frac": NAN}, {"oos_frac": 2.0}, {"val_frac": -0.1},
    {"val_frac": 0.8, "oos_frac": 0.8}, {"purge_seconds": "0"},
])
def test_splitting_junk_params(kw):
    with pytest.raises(ValueError):
        split_temporal(_samples(20), **kw)
    with pytest.raises(ValueError):
        walk_forward_folds(_samples(30), n_splits=2.0)
    with pytest.raises(ValueError):
        embargo_delta(INF)
    with pytest.raises(ValueError):
        horizon_seconds([object()])


def test_walkforward_gate_junk_thresholds():
    a = ExecutionAssumptions(spread_usd=0.24)
    for make in (lambda: OOSGate(a, min_oos_expectancy_r=NAN),
                 lambda: OOSGate(a, max_degradation=INF),
                 lambda: WalkForwardEngine(a, min_pass_fraction=-1),
                 lambda: WalkForwardEngine(a, min_pass_fraction=2),
                 lambda: WalkForwardEngine(a, min_pass_fraction=NAN)):
        with pytest.raises(ValueError):
            make()
    with pytest.raises(ValueError):
        OOSGate(a).evaluate(_samples(50, r_gross=-1.0), "t",
                            allow_zero_friction="false")
    gate = OOSGate(a)
    gate.min_oos_expectancy_r = NAN  # mutated after construction
    with pytest.raises(ValueError):
        gate.evaluate(_samples(50, r_gross=-1.0), "t")


def test_metrics_finite_or_absent():
    a = ExecutionAssumptions(spread_usd=0.24)
    m = compute_backtest(_samples(5, r_gross=1.0), a)  # no losses
    assert m.profit_factor is None
    assert "PF" in m.summary()
    with pytest.raises(ValueError):
        compute_backtest(_samples(3, r_gross=1e308), a)
    for args in ((NAN, 0.0), (1.0, INF), ("1", 0.0), (True, 0.0),
                 (1e-308, -1e308)):
        with pytest.raises(ValueError):
            compute_relative_degradation(*args)
    assert compute_relative_degradation(1.0, 0.5) == 0.5


def _tb_bars(n=60, **over):
    close = np.full(n, 4000.0)
    data = {"open": close, "close": close, "high": close + 1.0,
            "low": close - 1.0, "atr": np.full(n, 2.0),
            "spread_usd": np.full(n, 0.10)}
    data.update(over)
    return pd.DataFrame(data, index=pd.date_range(
        "2026-01-01", periods=n, freq="15min", tz="UTC"))


def test_triple_barrier_config_and_frame_exact():
    for kw in ({"take_profit_atr_mult": NAN},
               {"stop_loss_atr_mult": INF},
               {"friction_usd": -1.0}, {"max_holding_bars": True},
               {"max_holding_bars": 1.5}, {"embargo_bars": "3"},
               {"time_expiry_min_atr": NAN},
               {"min_valid_atr": -1.0}):
        with pytest.raises(ValueError):
            TripleBarrierLabeler(TripleBarrierConfig(**kw))
    with pytest.raises(ValueError):
        TripleBarrierLabeler("junk")
    lab = TripleBarrierLabeler(TripleBarrierConfig(friction_usd=0.10))
    with pytest.raises(ValueError):
        lab.label_bars(_tb_bars(spread_usd=np.full(60, -5.0)))
    with pytest.raises(ValueError):
        lab.label_bars(_tb_bars(high=np.full(60, True)))
    dup = _tb_bars()
    dup.columns = ["open", "close", "high", "high", "atr", "spread_usd"]
    with pytest.raises(ValueError):
        lab.label_bars(dup)
    with pytest.raises(ValueError):
        lab.label_bars(None)


def test_triple_barrier_no_trade_hindsight_not_a_win():
    lab = TripleBarrierLabeler(TripleBarrierConfig(
        friction_usd=0.10, no_trade_stride_bars=1))
    labeled = lab.label_bars(_tb_bars())
    nt = labeled[labeled["label"] == "NO_TRADE"]
    assert (nt["realized_r"] <= 0).all()
    forged = labeled.copy()
    forged.loc[forged.index[0], "realized_r"] = INF
    m = lab.compute_metrics(forged)
    assert m.pathology_detected
    assert m.profit_factor is None or math.isfinite(m.profit_factor)
    assert math.isfinite(m.r_expectancy)
    forged2 = labeled.copy()
    ev = forged2[forged2["is_eval_sample"]].index
    forged2.loc[ev, "label"] = "NO_TRADE"
    forged2.loc[ev, "realized_r"] = 5.0
    m2 = lab.compute_metrics(forged2)
    assert m2.win_rate == 0.0


def test_smc_swing_n_and_frame_exact():
    bars = _tb_bars(100)
    for n in (0, -1, True, 1.5, "3"):
        with pytest.raises(ValueError):
            smc_features(bars, swing_n=n)
    with pytest.raises(ValueError):
        smc_features(_tb_bars(20, high=np.full(20, INF)))
    with pytest.raises(ValueError):
        smc_features(_tb_bars(20, close=np.full(20, True)))


def test_mt5_export_glob_dup_negative(tmp_path):
    (tmp_path / "mt5-M15-a.csv").write_text(
        "time,open,high,low,close,volume,real_volume,spread\n"
        "2026-01-01 00:00:00+00:00,100,101,99,100,10,0,240\n"
        "2026-01-01 00:00:00+00:00,100,101,99,100,10,0,240\n")
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "*")
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "M15")  # duplicate timestamps
    (tmp_path / "mt5-M15-a.csv").write_text(
        "time,open,high,low,close,volume,real_volume,spread\n"
        "2026-01-01 00:00:00+00:00,100,101,99,100,10,0,-240\n")
    with pytest.raises(ValueError):
        load_mt5_export(tmp_path, "M15")


def test_samples_from_candidates_junk_skipped_not_abort():
    idx = pd.date_range("2026-01-01", periods=50, freq="15min", tz="UTC")
    bars = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                         "close": 100.0, "spread_usd": 0.24}, index=idx)
    good = _cand(10)
    neg_wrap = _cand(10, entry_index=-1, exit_index=20)
    samples, skipped = samples_from_candidates(
        [None, "junk", neg_wrap, good, good], bars)
    assert len(samples) == 1 and skipped == 4
    bars2 = bars.copy()
    bars2["spread_usd"] = -1.0
    samples, skipped = samples_from_candidates([_cand(10)], bars2)
    assert samples == [] and skipped == 1


# ---------------------------------------------------------- bill williams
def _bw_record(i, arm="take", r=1.0, variant="full"):
    return {"type": "bw_signal", "variant": variant, "arm": arm,
            "direction": 1, "entry_bar": i,
            "entry_ts": f"2026-01-01 {i:02d}:00",
            "fractal": {"center": i, "price": 100.0,
                        "confirmed_at": i + 2},
            "read": {"gator_phase": "eating", "mfi_class": "green"},
            "outcome": {"paired": True, "no_stop": False,
                        "degenerate": False, "r": r}}


def test_bw_evaluate_corrupt_r_and_duplicates():
    recs = ([_bw_record(i, "take", 1.0) for i in range(20)]
            + [_bw_record(100 + i, "abstain", -1.0) for i in range(20)])
    assert bw_eval.evaluate_records(recs)["verdict"] == \
        "promotion_ready"
    for bad_r in (NAN, INF, 1e308, True, "1"):
        bad = ([_bw_record(i, "take", bad_r) for i in range(20)]
               + [_bw_record(100 + i, "abstain", -1.0)
                  for i in range(20)])
        snap = bw_eval.evaluate_records(bad)
        assert snap["verdict"] != "promotion_ready", bad_r
        assert snap["take"]["paired"] == 0
    dup = [_bw_record(0, "take", 1.0)] * 20 + \
        [_bw_record(100, "abstain", -1.0)] * 20
    snap = bw_eval.evaluate_records(dup)
    assert snap["verdict"] == "insufficient_data"
    assert snap["take"]["paired"] == 1
    assert bw_eval.evaluate_records(None)["verdict"] == \
        "insufficient_data"
    assert bw_eval.evaluate_records([None, "x", 5])["take"]["paired"] == 0
    assert bw_eval.render_lines(None)
    assert bw_eval.render_lines({"take": "junk", "variants": [1],
                                 "counts": None,
                                 "confirmation_lift": "x"})


def _bw_frame(n=80, **over):
    rng = np.random.default_rng(3)
    close = 4000 + np.cumsum(rng.normal(0, 2, n))
    data = {"open": close, "close": close, "high": close + 1.0,
            "low": close - 1.0, "volume": np.full(n, 1000.0)}
    data.update(over)
    return pd.DataFrame(data, index=pd.date_range(
        "2026-01-01", periods=n, freq="15min", tz="UTC"))


def test_bw_frame_and_index_exact():
    with pytest.raises(ValueError):
        PreparedWilliams(_bw_frame(high=np.full(80, 1.0)))  # high<low
    with pytest.raises(ValueError):
        PreparedWilliams(_bw_frame(close=np.full(80, True)))
    with pytest.raises(ValueError):
        PreparedWilliams(_bw_frame(close=np.full(80, NAN)))
    prep = PreparedWilliams(_bw_frame())
    assert prep.fractals.known_at(50, 2) is None
    assert prep.fractals.known_at(50, "up") is None
    assert prep.fractals.known_at(-1, 1) is None
    assert prep.alligator_at(10_000)["state"] == "unformed"
    assert prep.gator_at(-1)["phase"] is None
    assert annotate(prep, 10_000, timeframe="M15")["ts"] is None
    for period in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            smma(np.arange(10.0), period)
    out = simulate(prep, 10, 2)
    assert not out["paired"] and out["r"] is None
    assert scan_events(None) == []
    assert run_strategy(None)["full"] == []


def test_bw_journal_strict(tmp_path):
    p = tmp_path / "bw.jsonl"
    with pytest.raises(ValueError):
        bw_journal.append_records(p, "not-records")
    with pytest.raises(ValueError):
        bw_journal.append_records(p, [{"r": NAN}])
    with pytest.raises(ValueError):
        bw_journal.append_records(p, [{"r": INF}])
    assert not p.exists() or p.read_text() == ""
    assert bw_journal.append_records(p, [{"type": "x", "r": 1.0}]) == 1
    with p.open("ab") as fh:
        fh.write(b'{"type": "y", "r": NaN}\n')
        fh.write(b"\xff\xfe invalid utf8\n")
    recs, damaged = bw_journal.read_records(p)
    assert len(recs) == 1 and damaged == 2
    assert json.loads(p.read_bytes().splitlines()[0])["r"] == 1.0


def test_balance_only_check_never_clears_halt(tmp_path):
    """Paper/confluence simulated balance is not equity evidence:
    a halted guard (8400 vs day start 10000) must stay halted when
    a balance-only check presents 10000; supplied equity recovery
    clears (owner live 2026-12-14)."""
    from goldenswing.execution.risk import RiskGuards
    risk = RiskGuards(tmp_path / "risk.json")
    risk.note_balance(10_000.0)
    risk.record_outcome(-1_600.0, 8_400.0)
    assert risk.halted
    d = risk.check_new_trade(balance=10_000.0, open_risk_money=0.0,
                             new_risk_money=100.0, open_count=0)
    assert not d.allowed and risk.halted
    d = risk.check_new_trade(balance=8_400.0, equity=9_500.0,
                             open_risk_money=0.0,
                             new_risk_money=100.0, open_count=0)
    assert d.allowed and not risk.halted
