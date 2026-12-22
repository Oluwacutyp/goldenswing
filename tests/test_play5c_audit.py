"""Playbooks round5 slice C: individual-playbook degenerate audit.

Reproduced on base 3d8aba8 before the fix:

- ``check_live_signal`` (the independent re-verification gate) was
  fail-open / raising across the individual playbooks: presence-only
  fact checks (fvg_limit), NaN comparisons reading as pass
  (inversion, order_block, retracement_trap, v_reversal, qm_m5,
  levels_qm, fvg_edge_m15, fvg_midline), string/bool/float direction
  coercion (fvg_edge_m15, macd_momentum), wrong-side stop/target and
  future/negative setup indices passing (turtle_soup, judas_swing,
  killzone_open), a junk signal/ctx raising AttributeError instead
  of refusing, and whole families (range/vol/session/auction/
  mean_reversion/trend_momentum/levels_h4/narrative) inheriting the
  base ``(True, "")`` with no geometry check at all.  A scanner
  regression minting a wrong-side signal sailed through the gate
  whose whole job is to catch it.
- fvg_edge_m15 candidates carried no zone_top/zone_bottom in their
  context, so every own candidate FAILED check_context
  (context-violation) while live signals passed.
- judas_swing: three sweeps of the same Asia level confirming on
  the same bar emitted three same-entry/same-bar trades (batch and
  live) — one retest, triple-counted.
- The _scan families (auction/levels_h4/mean_reversion/range/
  session/trend_momentum) rewound ``_processed`` on a replayed
  earlier bar, so the next forward call re-emitted duplicates
  (the exact shape fvg_limit's cursor guard documents).
- narrative live_signal ignored ``t`` entirely: it evaluated the
  chain on the full frame and emitted a last-bar signal for any
  ``t`` — future bars relative to the caller's closed bar.
- turtle_soup SweepRecord.from_dict validated nothing: a corrupt
  persisted armed record (wrong-side stop/target, junk indices)
  restored verbatim and could emit; judas_swing validated
  positivity but not side/order.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

import goldenswing.playbooks as P
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader

NAN = float("nan")
EXCLUDE = ("base", "common", "registered_earners", "hierarchy",
           "sequence_composition", "strategy_breadth",
           "chart_patterns_mtf", "owner_method", "owner_shape",
           "paul_setups")
SPECS = [s for s in PLAYBOOK_REGISTRY
         if s.playbook_class.__module__.rsplit(".", 1)[-1]
         not in EXCLUDE]


def _frame(n=600, seed=7):
    rng = np.random.default_rng(seed)
    base = 3700 + np.cumsum(rng.normal(0.8, 3, n))
    o = np.roll(base, 1)
    o[0] = base[0]
    sp = np.abs(rng.normal(3, 1, n))
    idx = pd.date_range("2026-10-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": o, "high": np.maximum(o, base) + sp,
         "low": np.minimum(o, base) - sp, "close": base,
         "tick_volume": 100.0}, index=idx)


def _ctx(n=100):
    idx = pd.date_range("2026-10-01", periods=n, freq="1h", tz="UTC")
    df = pd.DataFrame({"open": 3700.0, "high": 3704.0,
                       "low": 3696.0, "close": 3701.0}, index=idx)
    return EngineContext(df=df, states=[object()] * n, years=1.0,
                         instrument="XAUUSD")


def _sig(**kw):
    base = {"index": 50, "timestamp": None, "direction": 1,
            "score": 80.0, "kind": "x", "entry_ref": 3700.0,
            "invalidation": 3690.0, "targets": [3715.0],
            "atr": 5.0}
    base.update(kw)
    return GoldenSignal(**base)


_AUCTION_HYP = {"auction_value_acceptance": "value_acceptance",
                "auction_value_rejection": "value_rejection_rotation",
                "auction_lvn_traversal": "lvn_traversal"}
_SESSION_HYP = {"session_opening_breakout": "opening_range_breakout",
                "session_opening_failure": "opening_range_failure",
                "session_drive_reversal": "opening_drive_reversal",
                "session_asia_sweep": "asia_range_play"}

def _honest_sig(pb, sig):
    """Stamp sig as pb's own producer does (round10 identity +
    setup facts); generic families keep the plain sane shape."""
    e = sig.entry_ref
    if pb.name in _AUCTION_HYP or pb.name in _SESSION_HYP:
        # Producer stamps the signal bar (battery78): the
        # day-bound fact gate binds day_key/probe stamps to
        # it; an unstamped signal is not the honest shape.
        sig.timestamp = pd.Timestamp("2026-10-03 02:00",
                                     tz="UTC")
    if pb.name in _AUCTION_HYP:
        sig.kind, sig.score = pb.name, 64.0
        sig.live_context = {
            "family": "auction_value",
            "hypothesis": _AUCTION_HYP[pb.name],
            "formation_tf": "H1", "trigger_tf": "M15",
            "entry_tf": "M15", "expected_hold_bars": 16,
            "situation_id": "sit-1",
            "volume_basis": "tick_volume",
            "value": {"poc": e, "vah": e + 5.0, "val": e - 5.0,
                      "day_key": "2026-10-03", "bars": 10,
                      "volume_basis": "tick_volume",
                      "migration": None},
            "probe": {"probe_ts": "2026-10-03",
                      "extreme_price": e, "ref": {},
                      "outside_closes": 2},
            "invalidation_terms": ["close back inside"]}
    elif pb.name in _SESSION_HYP:
        sig.kind, sig.score = pb.name, 64.0
        sig.live_context = {
            "family": "session_range",
            "hypothesis": _SESSION_HYP[pb.name],
            "formation_tf": "H1", "trigger_tf": "M15",
            "entry_tf": "M15", "situation_id": None,
            "opening_type": "open_drive",
            "day": {"day_key": "2026-10-03",
                    "range": {"high": e + 2.0, "low": e - 2.0,
                              "width": 4.0, "mid": e,
                              "bar_ts": "2026-10-03"},
                    "asia": {"high": e + 1.0, "low": e - 1.0,
                             "mid": e, "width": 2.0, "bars": 7}},
            "invalidation_terms": ["close back inside"]}
    elif pb.name == "narrative":
        sig.kind, sig.score = "narrative", 70.0
        sig.live_context = {
            "narrative_state": 5, "narrative": "ENTRY LONG",
            "zone": {"level": e},
            "sweep": {"wick": e - 10.0, "edge": e},
            "displacement": {"valid": True, "move_atr": 2.0},
            "confirm": {"decision": "confirm"}}
    elif pb.name == "sweep_reversal":
        sig.kind = "sweep_reversal"
        sig.sweep_index = sig.index - 3
    elif pb.name == "levels_h4_sup_buy":
        sig.kind = pb.name
    return sig


# ------------------------------------------- check_live_signal gate

def test_check_live_signal_junk_refuses_never_raises():
    ctx = _ctx()
    bad = _sig(score=NAN, invalidation=3800.0, targets=[3600.0],
               atr=NAN)  # wrong-side invalidation AND target
    for spec in SPECS:
        pb = spec.playbook_class()
        for sig, c, context in [
                (None, ctx, None), (object(), ctx, None),
                (bad, ctx, None), (bad, ctx, "junk"),
                (bad, ctx, {"x": NAN}), (bad, None, None),
                (bad, "junk", None), (_sig(direction=7), ctx, None),
                (_sig(direction=True), ctx, None),
                (_sig(index=-1), ctx, None),
                (_sig(index=10 ** 6), ctx, None),
                (_sig(entry_ref=NAN), ctx, None),
                (_sig(invalidation=3700.0), ctx, None),
                (_sig(targets=[NAN]), ctx, None),
                (_sig(targets="3715"), ctx, None)]:
            ok, reason = pb.check_live_signal(sig, c, context)
            assert ok is False, (spec.name, sig, context)
            assert isinstance(reason, str) and reason, spec.name


# Crafted contexts that satisfy each playbook's old presence /
# ordering checks while carrying corrupt geometry or indices.
CORRUPT_CONTEXTS = {
    "FVGLimitPlaybook": {"touch_index": "junk", "edge": NAN,
                         "stop": -5, "direction": "long"},
    "InversionPlaybook": {"zone_formed_idx": 90,
                          "inversion_idx": NAN, "retest_idx": 50,
                          "direction": 7},
    "OrderBlockPlaybook": {"ob_idx": 80, "formed_idx": NAN,
                           "retest_idx": 50, "direction": 0},
    "RetracementTrapPlaybook": {"swing_idx": 10, "break_idx": 40,
                                "reclaim_idx": 39, "direction": 1,
                                "level": NAN},
    "VReversalPlaybook": {"spike_idx": 40, "reclaim_idx": 39,
                          "direction": -3},
    "TurtleSoupPlaybook": {"sweep_idx": 10, "trigger_idx": 12,
                           "confirm_idx": 15, "retest_idx": 20,
                           "direction": 1, "fvg_formed_idx": 13,
                           "entry": 3700.0, "stop": 3800.0,
                           "invalidation": 3850.0},
    "JudasSwingPlaybook": {"sweep_idx": 10, "trigger_idx": 12,
                           "confirm_idx": 15, "retest_idx": 20,
                           "direction": 1, "sweep_session": "london",
                           "sweep_level": 3700.0,
                           "sweep_extreme": 3600.0, "entry": 3700.0,
                           "stop": 3800.0, "invalidation": 3850.0},
    "KillzoneOpenPlaybook": {"session": "london",
                             "breakout_idx": -100,
                             "retest_idx": -99, "direction": 1,
                             "pre_low": 3600.0, "pre_high": 3700.0},
    "QMM5Playbook": {"touch_index": 50, "qm_level": NAN,
                     "head": "x", "neckline": -1,
                     "break_index": NAN, "direction": -1},
    "LevelsQMPlaybook": {"touch_index": 50, "qm_level": 3700.0,
                         "head": 3800.0, "neckline": 3750.0,
                         "break_index": 40, "direction": 1,
                         "h4_level": "junk",
                         "h4_level_dist_atr": NAN},
    "FVGEdgeM15Playbook": {"entry": NAN, "stop": NAN,
                           "target": NAN, "direction": True,
                           "zone_top": NAN, "zone_bottom": NAN},
    "MacdMomentumPlaybook": {"entry": "3700", "stop": "3690",
                             "targets": ["3705", "3710", "3715"],
                             "direction": 1.9, "score": 80.0,
                             "grade": object(), "setup_type": 123},
    "FVGMidlinePlaybook": {"choch_index": 90, "risk_atr": 1.0},
}


@pytest.mark.parametrize("name", sorted(CORRUPT_CONTEXTS))
def test_check_live_signal_corrupt_context_refused(name):
    pb = getattr(P, name)()
    ok, reason = pb.check_live_signal(
        _sig(), _ctx(), CORRUPT_CONTEXTS[name])
    assert ok is False, (name, reason)


def test_check_live_signal_string_facts_refused_not_raise():
    for name, context in [
            ("InversionPlaybook",
             {"zone_formed_idx": 1, "inversion_idx": "a",
              "retest_idx": 2, "direction": 1}),
            ("FVGMidlinePlaybook", {"choch_index": "a"}),
            ("LevelsQMPlaybook",
             {"touch_index": 50, "qm_level": 3700.0, "head": 3800.0,
              "neckline": 3750.0, "break_index": 40, "direction": 1,
              "h4_level": 3700.0, "h4_level_dist_atr": "a"})]:
        ok, _ = getattr(P, name)().check_live_signal(
            _sig(), _ctx(), context)
        assert ok is False, name


def test_check_live_signal_sane_signal_passes_generic_families():
    # A sane signal passes, so the geometry gate cannot
    # dead-live them.  Round10 fact-gate families verify
    # their own identity/facts: the sane signal carries the
    # kind/score/facts its producer stamps (kind="x" is a
    # foreign signal and refuses by name).
    for name in ("RangeSweepReclaimPlaybook",
                 "VolExpansionEscapePlaybook",
                 "TrendImpulsePullbackPlaybook",
                 "AuctionValueAcceptancePlaybook",
                 "MeanReversionExtensionFadePlaybook",
                 "SessionOpeningBreakoutPlaybook",
                 "LevelsH4SupBuyPlaybook", "NarrativePlaybook",
                 "SweepReversalPlaybook"):
        pb = getattr(P, name)()
        sig = _honest_sig(pb, _sig())
        ok, reason = pb.check_live_signal(sig, _ctx(), None)
        assert ok is True, (name, reason)


# ------------------------------------------------- composed rehearsal

def _setup(pb, fr):
    for name, args in [("set_frames", (fr, fr, fr, fr)),
                       ("set_formation", (fr, "H1")),
                       ("set_htf_frame", (fr,)),
                       ("set_h4_frame", (fr,)),
                       ("set_bias_frames", (fr, fr))]:
        fn = getattr(pb, name, None)
        if fn:
            try:
                fn(*args)
            except TypeError:
                pass


@pytest.mark.parametrize("name", [
    "JudasSwingPlaybook", "FVGEdgeM15Playbook",
    "KillzoneOpenPlaybook", "TurtleSoupPlaybook",
    "InversionPlaybook", "FVGLimitPlaybook",
    "SweepReversalPlaybook", "RangeSweepReclaimPlaybook",
    "SessionOpeningBreakoutPlaybook",
    "TrendImpulsePullbackPlaybook", "OrderBlockPlaybook",
    "RetracementTrapPlaybook", "VReversalPlaybook",
    "FVGMidlinePlaybook", "QMM5Playbook"])
def test_composed_candidates_sane_and_self_consistent(name):
    fr = _frame()
    ctx = EngineContext(df=fr, states=MarketReader().read(fr),
                        years=1.0, instrument="XAUUSD")
    pb = getattr(P, name)()
    _setup(pb, fr)
    cands = pb.candidates(ctx)
    seen = set()
    for cand in cands:
        sig = cand.outcome.signal
        assert sig.direction in (1, -1)
        assert 0 <= sig.index < len(fr)
        assert math.isfinite(sig.entry_ref) and sig.entry_ref > 0
        assert (sig.entry_ref - sig.invalidation) \
            * sig.direction > 0, (name, sig)
        for tg in sig.targets:
            assert math.isfinite(tg) \
                and (tg - sig.entry_ref) * sig.direction > 0
        assert math.isfinite(cand.outcome.r_net)
        key = (sig.index, sig.direction, round(sig.entry_ref, 8))
        assert key not in seen, (name, "duplicate candidate", key)
        seen.add(key)
        ok, reason = pb.check_context(cand, ctx)
        assert ok, (name, "own candidate fails check", reason)


def test_judas_one_trade_per_retest():
    fr = _frame()
    ctx = EngineContext(df=fr, states=MarketReader().read(fr),
                        years=1.0, instrument="XAUUSD")
    cands = P.JudasSwingPlaybook().candidates(ctx)
    keys = [(c.outcome.signal.index, c.outcome.signal.direction,
             round(c.outcome.signal.entry_ref, 8)) for c in cands]
    assert len(keys) == len(set(keys)), keys


# ------------------------------------------------ cursor rewind dupes

@pytest.mark.parametrize("name", [
    "AuctionValueAcceptancePlaybook", "LevelsH4SupBuyPlaybook",
    "MeanReversionExtensionFadePlaybook",
    "RangeSweepReclaimPlaybook", "SessionOpeningBreakoutPlaybook",
    "TrendImpulsePullbackPlaybook"])
def test_live_cursor_never_rewinds(name):
    fr = _frame(n=400)
    pb = getattr(P, name)()
    _setup(pb, fr)
    pb._processed = 399
    assert pb.live_signal([], 370, df=fr) == []
    assert pb._processed == 399, name  # replay must not rewind
    assert pb.live_signal([], 399, df=fr) == []
    assert pb._processed == 399, name


# ------------------------------------------------ narrative t honesty

def test_narrative_live_signal_respects_t(monkeypatch):
    from goldenswing.live.narrative import ENTRY, NarrativeState
    state = NarrativeState()
    state.state = ENTRY
    state.direction = 1
    state.zone = {"level": 3690.0}
    state.sweep = {"wick": 3685.0, "edge": 3690.0, "direction": 1}
    state.displacement = {"valid": True, "move_atr": 2.0}
    state.confirm = {"decision": "confirm"}
    state.freshness = {"effective_score": 80.0}
    state.entry = {"price": 3700.0, "stop": 3690.0,
                   "targets": [3715.0, 3730.0], "atr": 5.0}
    monkeypatch.setattr(
        P.NarrativePlaybook, "_chain_state",
        lambda self, frames, _s=None: state)
    fr = _frame(n=100)
    fr.attrs["frames"] = {"H1": fr, "H4": fr}
    pb = P.NarrativePlaybook()
    sigs = pb.live_signal([], 5, df=fr)
    assert sigs, "ENTRY chain at bar 5 must still emit"
    assert all(s.index <= 5 for s in sigs), sigs
    assert pb.live_signal([], 10 ** 6, df=fr) == []


# ------------------------------------------- corrupt persisted setups

def _armed_record(**over):
    rec = {"sweep_idx": 10, "direction": 1, "phase": "armed",
           "sweep_level": 3695.0, "sweep_high": 3702.0,
           "sweep_low": 3690.0, "sweep_close": 3698.0,
           "sweep_open": 3696.0, "sweep_extreme": 3690.0,
           "opp_extreme": 3702.0, "trigger_level": 3698.0,
           "trigger_idx": 12, "confirm_idx": 15,
           "entry": 3700.0, "stop": 3800.0,  # wrong side for long
           "invalidation": 3850.0, "target": 3600.0, "atr": 5.0,
           "expiry_bar": 27}
    rec.update(over)
    return rec


def test_turtle_corrupt_armed_record_not_restored():
    pb = P.TurtleSoupPlaybook()
    rec = _armed_record(fvg_top=3701.0, fvg_bottom=3699.0,
                        fvg_formed_idx=13)
    pb.import_state({"processed": 20,
                     "engine": {"pending": {"10": rec}}})
    assert pb.export_state()["engine"]["pending"] == {}
    fr = _frame(n=100)
    assert pb.live_signal([], 21, df=fr) == []


def test_judas_corrupt_armed_record_not_restored():
    pb = P.JudasSwingPlaybook()
    rec = _armed_record(sweep_session="london")
    pb.import_state({"processed": 20,
                     "engine": {"pending": {"10": rec}}})
    assert pb.export_state()["engine"]["pending"] == {}


def test_sane_armed_records_still_restore():
    turtle = P.TurtleSoupPlaybook()
    # Exact producer geometry (round10): entry is the FVG
    # near edge, invalidation the far edge, stop the sweep
    # extreme - 0.25 ATR, target 1.5R, expiry confirm + 12.
    rec = _armed_record(stop=3688.75, invalidation=3699.0,
                        target=3716.875, fvg_top=3700.0,
                        fvg_bottom=3699.0, fvg_formed_idx=13)
    turtle.import_state({"processed": 20,
                         "engine": {"pending": {"10": rec}}})
    assert len(turtle.export_state()["engine"]["pending"]) == 1
    judas = P.JudasSwingPlaybook()
    # Entry is the swept Asia level, and the sweep bar closed
    # back inside it (round11): raising sweep_level to the
    # entry without the close/trigger left the close beyond
    # the level, a record the producer never makes.
    rec = _armed_record(sweep_session="london", sweep_level=3700.0,
                        sweep_close=3701.0, trigger_level=3701.0,
                        entry=3700.0, stop=3688.75,
                        invalidation=3690.0, target=3716.875)
    judas.import_state({"processed": 20,
                        "engine": {"pending": {"10": rec}}})
    assert len(judas.export_state()["engine"]["pending"]) == 1


def test_qm_conviction_delta_junk_is_no_evidence():
    from goldenswing.playbooks.qm_checklist import conviction_score_delta
    for junk in (NAN, float("inf"), "x", True, None):
        assert conviction_score_delta(junk) == 0.0
    assert conviction_score_delta(2.0) == 4.0
    assert conviction_score_delta(99.0) == 6.0
