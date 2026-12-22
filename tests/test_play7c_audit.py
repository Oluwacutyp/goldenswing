"""Playbooks round7 slice C: individual-playbook degenerate audit.

Reproduced on base 4acd791 before the fix:

- check_live_signal band bypasses: the fact-gate families
  (order_block, inversion, retracement_trap, v_reversal,
  turtle_soup, judas_swing, fvg_limit, fvg_edge_m15,
  macd_momentum, killzone_open, trendline_retest) never layered
  the round6 owner band, so atr 0, an empty kind, a junk/future
  timestamp, a stop at price 1.0 and an entry 10000 points from
  the signal bar all verified.  The band families themselves
  were bypassed by forging the ATR the band is measured in
  (atr 1e6 makes entry/risk "within 20 ATR" vacuous) and by
  a whitespace kind.
- Restore forgery, remaining families: fvg_edge_m15 restored
  zones/pending/pos by coercion (``int("90")``, ``float("3700")``,
  ``bool("yes")``) — direction 7, inverted/NaN zones, duplicate
  and future mid_idx all lingered, and one junk zone raised
  KeyError so the base wrapper reset the whole machine, nuking
  the sane zones beside it.  fvg_limit kept junk ``consumed``
  entries (export_state then raised sorting them, reading as {}
  forever) and a tracker restored ahead of the cursor raised
  ValueError out of every live_signal call (the base wrapper
  re-raises ValueError) — cursor never advanced, dead-live.
  A forged tracker max_age_bars=1e9 also restored verbatim.
  turtle_soup pending keys were not checked against the record
  (judas was fixed, turtle was not): the same sweep under two
  keys emitted twice, and an armed record with entry 500 points
  away / atr 1e6 emitted as-is.  judas_swing armed atr 1e6
  likewise emitted.  killzone_open restored an epsilon-width
  pre-range arm.
"""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

import goldenswing.playbooks as P
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader

NAN = float("nan")


def _frame(n=300, seed=7):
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


FR = _frame()
STATES = MarketReader().read(FR)
C = float(FR.close.iloc[100])
E = float(FR.close.iloc[50])
CTX = EngineContext(df=FR, states=STATES, years=1.0,
                    instrument="XAUUSD")


def _live(pb, t=100):
    return pb.live_signal(STATES, t, df=FR)


# ------------------------------------------------- fvg_edge restore

_ZONE = {"mid_idx": 90, "direction": 1, "top": C + 2,
         "bottom": C - 2, "time_s": 1791000000.0,
         "order_placed": False, "mitigated": False}


def test_fvg_edge_junk_zone_does_not_nuke_sane_zone():
    pb = P.FVGEdgeM15Playbook()
    pb.import_state({"processed": 99,
                     "zones": [{"junk": 1}, dict(_ZONE)],
                     "pending": None, "pos": None})
    zones = pb.export_state()["zones"]
    assert [z["mid_idx"] for z in zones] == [90]
    assert not getattr(pb, "last_error", None)


def test_fvg_edge_forged_zones_dropped_not_coerced():
    forged = [
        dict(_ZONE, mid_idx=91, direction=7),
        dict(_ZONE, mid_idx=92, top=C - 2, bottom=C + 2),
        dict(_ZONE, mid_idx=93, top=NAN),
        dict(_ZONE, mid_idx="94", direction="1", top=str(C + 2)),
        dict(_ZONE, mid_idx=95, order_placed="yes"),
        dict(_ZONE, mid_idx=96, time_s=NAN),
        dict(_ZONE, mid_idx=5000),          # future zone
        dict(_ZONE, top=C + 50, bottom=C + 40),  # duplicate mid
        dict(_ZONE, mid_idx=97, top=C + 1e-12, bottom=C),
    ]
    pb = P.FVGEdgeM15Playbook()
    pb.import_state({"processed": 99,
                     "zones": [dict(_ZONE)] + forged,
                     "pending": None, "pos": None})
    zones = pb.export_state()["zones"]
    assert [z["mid_idx"] for z in zones] == [90]
    assert zones[0]["top"] == C + 2
    _live(pb)
    assert pb.export_state()["processed"] == 100


def test_fvg_edge_forged_pending_and_pos_dropped():
    # Sane pending: entry/stop/target are the zone's own levels
    # (bottom + buffer/2, bottom - buffer, +1.5R).
    sane = {"zone_mid_idx": 90, "direction": 1, "entry": C - 0.5,
            "sl": C - 5.0, "tp": C + 6.25, "placed_idx": 95}
    zone = dict(_ZONE, order_placed=True)
    pb = P.FVGEdgeM15Playbook()
    pb.import_state({"processed": 99, "zones": [zone],
                     "pending": dict(sane), "pos": None})
    assert pb.export_state()["pending"] == sane
    for bad in (dict(sane, direction=-1),
                dict(sane, entry=C + 500, sl=C + 495.5,
                     tp=C + 506.75),
                dict(sane, sl=C + 5.0),          # wrong-side stop
                dict(sane, placed_idx=5000),     # future placement
                dict(sane, entry=str(C - 0.5))):
        pb = P.FVGEdgeM15Playbook()
        pb.import_state({"processed": 99, "zones": [dict(zone)],
                         "pending": bad, "pos": None})
        assert pb.export_state()["pending"] is None, bad
    # Forged position: be_sl on the profit side / far entry.
    pos = dict(sane, be_sl=None, fill_idx=96)
    pb = P.FVGEdgeM15Playbook()
    pb.import_state({"processed": 99, "zones": [dict(zone)],
                     "pending": None, "pos": dict(pos)})
    assert pb.export_state()["pos"]["entry"] == C - 0.5
    for bad in (dict(pos, be_sl=C + 100), dict(pos, fill_idx=90),
                dict(pos, entry=C + 500, sl=C + 495.5,
                     tp=C + 506.75)):
        pb = P.FVGEdgeM15Playbook()
        pb.import_state({"processed": 99, "zones": [dict(zone)],
                         "pending": None, "pos": bad})
        assert pb.export_state()["pos"] is None, bad


# ------------------------------------------------ fvg_limit restore

def test_fvg_limit_consumed_junk_filtered_export_sound():
    pb = P.FVGLimitPlaybook()
    pb.import_state({"processed": 99,
                     "consumed": ["x", None, True, 5.5, NAN, -3, 5],
                     "tracker": None})
    assert pb.export_state()["consumed"] == [5]
    _live(pb)
    assert pb.export_state()["processed"] == 100


def test_fvg_limit_tracker_ahead_of_cursor_not_bricking():
    honest = P.FVGLimitPlaybook()
    _live(honest, 250)
    tracker = honest.export_state()["tracker"]
    pb = P.FVGLimitPlaybook()
    pb.import_state({"processed": 99, "consumed": [5],
                     "tracker": tracker})  # last_idx 250 > 99
    out = _live(pb)  # must not raise ValueError forever
    assert isinstance(out, list)
    assert pb.export_state()["processed"] == 100
    assert pb.export_state()["consumed"] == [5] or \
        5 in pb.export_state()["consumed"]


def test_fvg_limit_forged_tracker_params_and_dup_zones():
    honest = P.FVGLimitPlaybook()
    _live(honest, 250)
    tracker = honest.export_state()["tracker"]
    forged = dict(tracker, max_age_bars=10 ** 9, keep_bars=10 ** 6,
                  last_idx=99, bars=[],
                  zones=tracker["zones"][:1] * 3)
    pb = P.FVGLimitPlaybook()
    pb.import_state({"processed": 99, "consumed": [],
                     "tracker": forged})
    out = pb.export_state()["tracker"]
    assert out["max_age_bars"] == 100
    assert len(out["zones"]) <= 1
    # Corrupt tracker shape: consumed/processed survive.
    pb = P.FVGLimitPlaybook()
    pb.import_state({"processed": 99, "consumed": [5],
                     "tracker": {"junk": 1}})
    assert pb.export_state()["consumed"] == [5]
    _live(pb)
    assert pb.export_state()["processed"] == 100


# ------------------------------------------- turtle / judas restore

# Exact producer geometry on the frame's own bars (round10):
# sweep bar 90's real OHLC, entry the FVG near edge / swept
# level, stop sweep extreme - 0.25 ATR, target 1.5R, expiry
# confirm + 12.  Approximate levels are forged dressing now.
_B90 = {k: float(FR[k].iloc[90])
        for k in ("open", "high", "low", "close")}
_STOP90 = _B90["low"] - 0.25 * 5.0
_TARGET90 = (C - 1) + 1.5 * ((C - 1) - _STOP90)
# Turtle's sane chain is the frame's real short sweep at bar
# 94 (round11 binds sweep_level to the prior 20-bar extreme
# the producer swept: bar 90's low never swept its prior
# extreme, so the old long fixture's invented level is a
# forged pool now).  Trigger bar 96 closes below the sweep
# close, confirm bar 99 trades through the sweep low, and
# retest bar 100 touches the FVG band and holds below its
# near (bottom) edge.  Entry is that near edge, invalidation
# the far edge, stop sweep extreme + 0.25 ATR, target 1.5R,
# expiry confirm + 12.
_B94 = {k: float(FR[k].iloc[94])
        for k in ("open", "high", "low", "close")}
_TSTOP = _B94["high"] + 0.25 * 5.0
_TTARGET = (C + 1) - 1.5 * (_TSTOP - (C + 1))
_TURTLE = {"sweep_idx": 94, "direction": -1, "phase": "armed",
           "sweep_level": float(FR.high.iloc[74:94].max()),
           "sweep_high": _B94["high"],
           "sweep_low": _B94["low"], "sweep_close": _B94["close"],
           "sweep_open": _B94["open"],
           "sweep_extreme": _B94["high"],
           "opp_extreme": _B94["low"],
           "trigger_level": _B94["close"],
           "trigger_idx": 96, "confirm_idx": 99,
           "fvg_top": C + 3, "fvg_bottom": C + 1,
           "fvg_formed_idx": 98, "entry": C + 1, "stop": _TSTOP,
           "invalidation": C + 3, "target": _TTARGET, "atr": 5.0,
           "expiry_bar": 111}

_JUDAS = {"sweep_idx": 90, "direction": 1, "phase": "armed",
          "sweep_level": C - 1, "sweep_high": _B90["high"],
          "sweep_low": _B90["low"], "sweep_close": _B90["close"],
          "sweep_open": _B90["open"],
          "sweep_extreme": _B90["low"],
          "opp_extreme": _B90["high"],
          "trigger_level": _B90["close"],
          "sweep_session": "london", "trigger_idx": 92,
          "confirm_idx": 94, "entry": C - 1, "stop": _STOP90,
          "invalidation": _B90["low"], "target": _TARGET90,
          "atr": 5.0, "expiry_bar": 106}


def test_turtle_sane_restored_emits_and_passes_own_gate():
    pb = P.TurtleSoupPlaybook()
    pb.import_state({"processed": 99, "engine": {
        "pending": {"94": dict(_TURTLE)}, "tracker": None}})
    out = _live(pb)
    assert len(out) == 1 and out[0].direction == -1
    ok, reason = pb.check_live_signal(out[0], CTX, None)
    assert ok, reason


def test_turtle_duplicate_key_and_forged_geometry_dropped():
    # Same sweep under a mismatched second key emitted twice.
    pb = P.TurtleSoupPlaybook()
    pb.import_state({"processed": 99, "engine": {"pending": {
        "94": dict(_TURTLE),
        "7": dict(_TURTLE, entry=C - 2, target=C + 13)},
        "tracker": None}})
    assert len(_live(pb)) == 1
    for bad in (dict(_TURTLE, entry=C + 500, stop=C + 490,
                     invalidation=C + 498, target=C + 515),
                dict(_TURTLE, atr=1e6),
                dict(_TURTLE, sweep_extreme=C + 99),
                dict(_TURTLE, trigger_level=C + 99),
                dict(_TURTLE, expiry_bar=91)):
        pb = P.TurtleSoupPlaybook()
        pb.import_state({"processed": 99, "engine": {
            "pending": {"94": bad}, "tracker": None}})
        assert _live(pb) == [], bad
        assert pb.export_state()["engine"]["pending"] == {}


def test_judas_sane_restored_emits_forged_atr_dropped():
    pb = P.JudasSwingPlaybook()
    pb.import_state({"processed": 99, "engine": {
        "pending": {"90": dict(_JUDAS)}}})
    out = _live(pb)
    assert len(out) == 1
    ok, reason = pb.check_live_signal(out[0], CTX, None)
    assert ok, reason
    pb = P.JudasSwingPlaybook()
    pb.import_state({"processed": 99, "engine": {
        "pending": {"90": dict(_JUDAS, atr=1e6)}}})
    assert _live(pb) == []


def test_killzone_epsilon_width_arm_dropped():
    eng = {"block_session": "london", "block_high": C + 1e-9,
           "block_low": C,
           "armed": {"session": "london", "pre_high": C + 1e-9,
                     "pre_low": C, "armed_idx": 90,
                     "breakout": {"direction": 1,
                                  "edge": C + 1e-9, "idx": 95},
                     "pullback": C},
           "last_epoch": None}
    pb = P.KillzoneOpenPlaybook()
    pb.import_state({"processed": 99, "engine": eng})
    assert pb.export_state()["engine"]["armed"] is None


# --------------------------------------------- check_live_signal band

def _sig(t=50, entry=None, **kw):
    e = float(FR.close.iloc[t]) if entry is None else entry
    base = {"index": t, "timestamp": FR.index[t], "direction": 1,
            "score": 80.0, "kind": "x", "entry_ref": e,
            "invalidation": e - 10, "targets": [e + 15],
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


_FACT_CASES = {
    "OrderBlockPlaybook": (50, {"ob_idx": 40, "formed_idx": 45,
                                "retest_idx": 50, "direction": 1,
                                "entry": E, "stop": E - 10}),
    "InversionPlaybook": (50, {"zone_formed_idx": 40,
                               "inversion_idx": 45,
                               "retest_idx": 50, "direction": 1,
                               "entry": E, "stop": E - 10}),
    "RetracementTrapPlaybook": (50, {"swing_idx": 40,
                                     "break_idx": 48,
                                     "reclaim_idx": 50,
                                     "direction": 1,
                                     "level": E - 1, "entry": E,
                                     "stop": E - 10}),
    "VReversalPlaybook": (50, {"spike_idx": 48, "reclaim_idx": 50,
                               "direction": 1, "entry": E,
                               "stop": E - 10}),
    "TurtleSoupPlaybook": (50, {"sweep_idx": 40, "trigger_idx": 42,
                                "confirm_idx": 45,
                                "retest_idx": 50, "direction": 1,
                                "fvg_formed_idx": 44, "entry": E,
                                "stop": E - 10,
                                "invalidation": E - 10}),
    "JudasSwingPlaybook": (50, {"sweep_idx": 40, "trigger_idx": 42,
                                "confirm_idx": 45,
                                "retest_idx": 50, "direction": 1,
                                "sweep_session": "london",
                                "sweep_level": E,
                                "sweep_extreme": E - 10,
                                "entry": E, "stop": E - 10,
                                "invalidation": E - 10}),
    "FVGLimitPlaybook": (50, {"touch_index": 50, "edge": E,
                              "stop": E - 10, "direction": 1}),
    "MacdMomentumPlaybook": (50, {"entry": E, "stop": E - 10,
                                  "targets": [E + 5, E + 10,
                                              E + 15],
                                  "direction": 1, "score": 80,
                                  "grade": "A",
                                  "setup_type": "x"}),
    "KillzoneOpenPlaybook": (30, None),   # facts built below
    "TrendlineRetestPlaybook": (238, {}),
    "FVGEdgeM15Playbook": (50, None),     # facts built below
}

_BAND_ONLY = [
    "SweepReversalPlaybook", "AuctionValueAcceptancePlaybook",
    "AuctionValueRejectionPlaybook", "AuctionLVNTraversalPlaybook",
    "MeanReversionExtensionFadePlaybook",
    "MeanReversionFailedContinuationPlaybook", "NarrativePlaybook",
    "RangeSweepReclaimPlaybook", "RangeQMPlaybook",
    "RangeMeanReversionPlaybook",
    "RangeCompressionBreakoutPlaybook",
    "SessionOpeningBreakoutPlaybook",
    "SessionOpeningFailurePlaybook", "SessionDriveReversalPlaybook",
    "SessionAsiaSweepPlaybook", "TrendImpulsePullbackPlaybook",
    "TrendMomentumAccelerationPlaybook",
    "VolExpansionEscapePlaybook", "VolFailedExpansionPlaybook",
    "FVGMidlinePlaybook",
]


def _fact_case(name):
    t, facts = _FACT_CASES[name]
    e = float(FR.close.iloc[t])
    if name == "KillzoneOpenPlaybook":
        facts = {"session": "london", "breakout_idx": t - 2,
                 "retest_idx": t, "direction": 1,
                 "pre_low": e - 4, "pre_high": e, "entry": e}
    if name == "FVGEdgeM15Playbook":
        entry = e + 1.5
        facts = {"entry": entry, "stop": entry - 4.5,
                 "target": entry + 6.75, "direction": 1,
                 "zone_top": e + 4, "zone_bottom": e}
        return t, entry, facts
    return t, e, facts


def _bad_variants(sane):
    # Band defects mutated onto the honest signal, so the
    # refusal is the defect under test, not identity.
    e = sane.entry_ref
    out = {}
    for label, mut in (
            ("atr0", {"atr": 0.0}),
            ("atr_huge", {"atr": 1e6}),
            ("atr_huge_entry_far",
             {"entry_ref": e + 10000, "invalidation": e + 9990,
              "targets": [e + 10015], "atr": 1e6}),
            ("kind_empty", {"kind": ""}),
            ("kind_space", {"kind": "   "}),
            ("ts_junk", {"timestamp": "junk"}),
            ("ts_future", {"timestamp": FR.index[299]}),
            ("risk_huge", {"invalidation": 1.0})):
        sig = copy.deepcopy(sane)
        for k, v in mut.items():
            setattr(sig, k, v)
        out[label] = sig
    return out


def _honest_fact_case(name):
    """Round10 fact gates bind kind/score/facts to the
    frame's own bars: the sane case is the producer's own
    shape on those bars, never an invented level."""
    if name in ("TurtleSoupPlaybook", "JudasSwingPlaybook"):
        pb = getattr(P, name)()
        rec = _TURTLE if name == "TurtleSoupPlaybook" else _JUDAS
        pb.import_state({"processed": 99, "engine": {
            "pending": {str(rec["sweep_idx"]): dict(rec)},
            "tracker": None}})
        out = _live(pb)
        assert len(out) == 1, name
        return out[0], copy.deepcopy(out[0].live_context)
    if name == "InversionPlaybook":
        top = 3695.0  # bar 49 closed through it, bar 50 retested
        sig = _sig(50, top, kind="inversion", score=60.0,
                   invalidation=top - 2, targets=[top + 6])
        facts = {"zone_formed_idx": 40, "inversion_idx": 49,
                 "retest_idx": 50, "direction": 1,
                 "zone_top": top, "zone_bottom": top - 2,
                 "entry": top, "stop": top - 4,
                 "invalidation": top - 2, "target": top + 6,
                 "atr": 5.0}
        return sig, facts
    if name == "KillzoneOpenPlaybook":
        edge = 3682.0  # london breakout bar 30, retest bar 31
        sig = _sig(31, edge, kind="killzone_open", score=60.0,
                   invalidation=edge - 2, targets=[edge + 6])
        facts = {"session": "london", "breakout_idx": 30,
                 "retest_idx": 31, "direction": 1,
                 "pre_low": edge - 4, "pre_high": edge,
                 "entry": edge, "stop": edge - 4,
                 "invalidation": edge - 2, "target": edge + 6,
                 "atr": 5.0}
        return sig, facts
    return None


@pytest.mark.parametrize("name", sorted(_FACT_CASES))
def test_fact_gate_families_carry_owner_band(name):
    pb = getattr(P, name)()
    honest = _honest_fact_case(name)
    if honest is not None:
        sane, facts = honest
    else:
        t, e, facts = _fact_case(name)
        sane = _sig(t, e)
        if name == "FVGEdgeM15Playbook":
            sane = _sig(t, e, invalidation=e - 4.5,
                        targets=[e + 6.75])
        if name == "MacdMomentumPlaybook":
            sane = _sig(t, e, targets=[e + 5, e + 10, e + 15])
    ok, reason = pb.check_live_signal(sane, CTX, copy.deepcopy(facts))
    assert ok, (name, reason)
    for label, sig in _bad_variants(sane).items():
        ok, reason = pb.check_live_signal(
            sig, CTX, copy.deepcopy(facts))
        assert ok is False, (name, label)
        assert isinstance(reason, str) and reason


@pytest.mark.parametrize("name", _BAND_ONLY)
def test_band_families_atr_forgery_and_whitespace_kind(name):
    pb = getattr(P, name)()
    sane = _honest_sig(pb, _sig())
    ok, reason = pb.check_live_signal(sane, CTX, None)
    assert ok, (name, reason)
    for label in ("atr_huge", "atr_huge_entry_far", "kind_space"):
        sig = _bad_variants(sane)[label]
        ok, reason = pb.check_live_signal(sig, CTX, None)
        assert ok is False, (name, label)
    # Pin the other half (battery78): day-bound facts from
    # a stale trading day refuse — the sane fixture's
    # stamps sit on the signal bar's own day.
    if pb.name in _AUCTION_HYP or pb.name in _SESSION_HYP:
        stale = copy.deepcopy(sane)
        if pb.name in _AUCTION_HYP:
            stale.live_context["value"]["day_key"] = \
                "2026-01-05"
            stale.live_context["probe"]["probe_ts"] = \
                "2026-01-05"
        else:
            stale.live_context["day"]["day_key"] = \
                "2026-01-05"
            stale.live_context["day"]["range"]["bar_ts"] = \
                "2026-01-05"
        ok, reason = pb.check_live_signal(stale, CTX, None)
        assert ok is False, (name, "stale_day_facts")

def test_registry_unchanged():
    assert len(PLAYBOOK_REGISTRY) == 139
