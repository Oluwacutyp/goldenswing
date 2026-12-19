"""Playbooks round6 slice C: individual-playbook degenerate audit.

Reproduced on base edfd58a before the fix:

- State-restore forgery / dead-live brick: order_block,
  retracement_trap, v_reversal, inversion and fvg_midline restored
  persisted pending/registry records verbatim (no validation at
  all).  A junk record (``{"junk": 1}``) raised KeyError inside
  every live_signal call — the wrapper swallowed it, the cursor
  never advanced, and the playbook was dead-live forever; NaN /
  inverted-zone / direction-7 / future-formed records restored
  and lingered or emitted.  qm_m5 pivots/triples/broken and
  levels_h4 signalled coerced text/bool (``int("10")``,
  ``float("3700")``, ``side=True``) and kept NaN prices and
  direction 7.  trendline_retest accepted ``d_trade=True`` and
  string slopes.  (Round5 fixed this shape for turtle/judas only.)
- Export/import aliasing: killzone_open ``armed``, trendline
  ``pending`` and fvg_midline ``pending`` (``s.__dict__``) were
  exported by reference — mutating the exported dict rewrote the
  live machine; importing aliased the caller's dict the same way.
- check_live_signal owner band missing: the signal_sane-only
  families (sweep_reversal, fvg_midline, range, narrative, vol,
  trend_momentum, auction, mean_reversion, session, levels_h4)
  passed score 1e9 / -50 (score is documented 0-100), atr 0,
  epsilon first target, unsorted targets, entry 10000 points
  from the signal bar, stop at price 1.0, a future/junk
  timestamp and an empty kind.  signal_sanity's own docstring
  leaves bands/floors to the owners; the owners never added one.
- Respelled earner vocabulary raised: chart_patterns
  earner_triggers KeyError on any unknown name (the MTF sibling
  already returns []), trend_following earner_triggers KeyError
  on unknown method and TrendContext KeyError when D1/H4 frames
  are absent instead of degenerate-absent.
"""
from __future__ import annotations

import copy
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


def _frame(n=200, seed=7):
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


def _live(pb, t=100):
    return pb.live_signal(STATES, t, df=FR)


# ------------------------------------------- corrupt persisted setups

CORRUPT = [
    ("OrderBlockPlaybook", {"processed": 99, "engine": {"pending": [
        {"junk": 1},
        {"direction": 7, "top": C + 2, "bottom": C - 2,
         "ob_idx": 90, "formed_idx": 95},
        {"direction": 1, "top": C - 2, "bottom": C + 2,
         "ob_idx": 90, "formed_idx": 95},
        {"direction": 1, "top": NAN, "bottom": C - 2,
         "ob_idx": 90, "formed_idx": 95},
        {"direction": "long", "top": C + 2, "bottom": C - 2,
         "ob_idx": 90, "formed_idx": 95},
        {"direction": 1, "top": C + 2, "bottom": C - 2,
         "ob_idx": 96, "formed_idx": 95},
    ]}}),
    ("RetracementTrapPlaybook", {"processed": 99, "engine": {
        "pending": [
            {"junk": 1},
            {"direction": "long", "level": C - 1, "extreme": C - 5,
             "swing_idx": 90, "break_idx": 98, "deadline": 103},
            {"direction": 1, "level": NAN, "extreme": C - 5,
             "swing_idx": 90, "break_idx": 98, "deadline": 103},
            {"direction": 1, "level": C - 1, "extreme": C + 50,
             "swing_idx": 90, "break_idx": 98, "deadline": 103},
            {"direction": 1, "level": C - 1, "extreme": C - 5,
             "swing_idx": 99, "break_idx": 98, "deadline": 90},
        ], "consumed": ["x", None, True, 5]}}),
    ("VReversalPlaybook", {"processed": 99, "engine": {"pending": [
        {"junk": 1},
        {"direction": 1, "spike_idx": 98, "extreme": C + 50,
         "mid": C - 1, "expiry": 103},
        {"direction": -1, "spike_idx": 98, "extreme": C - 50,
         "mid": C + 1, "expiry": 103},
        {"direction": 1, "spike_idx": 98, "extreme": NAN,
         "mid": C - 1, "expiry": 103},
        {"direction": True, "spike_idx": 98, "extreme": C - 5,
         "mid": C - 1, "expiry": 90},
    ]}}),
    ("InversionPlaybook", {"processed": 99, "engine": {
        "registry": {
            "90": {"junk": 1},
            "91": {"top": C - 1, "bottom": C + 1, "direction": -1,
                   "formed_idx": 91, "state": "inverted",
                   "inversion_idx": 95},
            "92": {"top": C + 1, "bottom": C - 1, "direction": -1,
                   "formed_idx": 90, "state": "inverted",
                   "inversion_idx": 95},
            "93": {"top": C + 1, "bottom": C - 1, "direction": -1,
                   "formed_idx": 93, "state": "INVERTED",
                   "inversion_idx": 95},
            "94": {"top": NAN, "bottom": C - 1, "direction": -1,
                   "formed_idx": 94, "state": "holding",
                   "inversion_idx": None},
        }, "consumed": ["x", None]}}),
    ("FVGMidlinePlaybook", {"processed": 99, "pending": [
        {"junk": 1},
        {"index": 90, "direction": 7, "mid": C, "stop": C - 5,
         "risk": 5.0, "atr": 5.0, "fvg_top": C + 2,
         "fvg_bottom": C - 2, "fvg_created_at": 88,
         "choch_index": 89, "choch_level": C + 1},
        {"index": 90, "direction": 1, "mid": NAN, "stop": C - 5,
         "risk": 5.0, "atr": 5.0, "fvg_top": C + 2,
         "fvg_bottom": C - 2, "fvg_created_at": 88,
         "choch_index": 89, "choch_level": C + 1},
        {"index": 90, "direction": 1, "mid": C, "stop": C + 5,
         "risk": -5.0, "atr": 5.0, "fvg_top": C - 2,
         "fvg_bottom": C + 2, "fvg_created_at": 88,
         "choch_index": 89, "choch_level": C + 1},
    ]}),
]


@pytest.mark.parametrize("name,state", CORRUPT,
                         ids=[c[0] for c in CORRUPT])
def test_corrupt_persisted_records_dropped_not_bricking(name, state):
    pb = getattr(P, name)()
    pb.import_state(copy.deepcopy(state))
    exported = str(pb.export_state())
    assert "nan" not in exported.lower(), (name, exported)
    assert _live(pb) == [], name
    # Cursor advances: one corrupt record must not brick live.
    assert pb.export_state()["processed"] == 100, name
    assert not getattr(pb, "last_error", None) or \
        "KeyError" not in str(pb.last_error), (name, pb.last_error)
    _live(pb, 101)
    assert pb.export_state()["processed"] == 101, name


def test_sane_persisted_records_still_restore_and_emit():
    # Order block: sane zone around bar-100 price touches and emits.
    pb = P.OrderBlockPlaybook()
    pb.import_state({"processed": 99, "engine": {"pending": [
        {"direction": 1, "top": C + 2, "bottom": C - 2,
         "ob_idx": 90, "formed_idx": 95}]}})
    out = _live(pb)
    assert len(out) == 1 and out[0].direction == 1
    # Composed: own emitted signal passes own live gate.
    ctx = EngineContext(df=FR, states=STATES, years=1.0,
                        instrument="XAUUSD")
    ok, reason = pb.check_live_signal(out[0], ctx, None)
    assert ok, reason
    # Retracement trap sane record emits.
    pb = P.RetracementTrapPlaybook()
    pb.import_state({"processed": 99, "engine": {"pending": [
        {"direction": 1, "level": C - 1, "extreme": C - 5,
         # Producer deadline is break + RECLAIM_BARS (3).
         "swing_idx": 90, "break_idx": 98, "deadline": 101}],
        "consumed": [5]}})
    assert len(_live(pb)) == 1
    # Inversion sane inverted zone emits.
    pb = P.InversionPlaybook()
    pb.import_state({"processed": 99, "engine": {"registry": {
        "90": {"top": C + 1, "bottom": C - 1, "direction": -1,
               "formed_idx": 90, "state": "inverted",
               "inversion_idx": 95}}, "consumed": []}})
    assert len(_live(pb)) == 1
    # Midline sane pending is retained verbatim on restore.
    pb = P.FVGMidlinePlaybook()
    setup = {"index": 90, "direction": 1, "mid": C, "stop": C - 5,
             "risk": 5.0, "atr": 5.0, "fvg_top": C + 2,
             "fvg_bottom": C - 2, "fvg_created_at": 88,
             "choch_index": 89, "choch_level": C + 1}
    pb.import_state({"processed": 99, "pending": [dict(setup)]})
    assert pb.export_state()["pending"] == [setup]


def test_midline_one_junk_record_does_not_nuke_sane_pending():
    setup = {"index": 90, "direction": 1, "mid": C, "stop": C - 5,
             "risk": 5.0, "atr": 5.0, "fvg_top": C + 2,
             "fvg_bottom": C - 2, "fvg_created_at": 88,
             "choch_index": 89, "choch_level": C + 1}
    pb = P.FVGMidlinePlaybook()
    pb.import_state({"processed": 99,
                     "pending": [{"junk": 1}, dict(setup)]})
    assert pb.export_state() == {"processed": 99,
                                 "pending": [setup]}


def test_qm_and_levels_h4_corrupt_state_not_coerced():
    triple = {"direction": 7,
              "p0": {"index": 10, "price": NAN, "side": 7},
              "p1": {"index": 20, "price": C - 10, "side": -1},
              "p2": {"index": 30, "price": C + 5, "side": 1},
              "sweep_head": "yes", "validity_log_odds": "junk",
              "validity_bars": -5}
    sane_triple = {"direction": 1,
                   "p0": {"index": 10, "price": C - 20, "side": -1},
                   "p1": {"index": 20, "price": C + 10, "side": 1},
                   "p2": {"index": 30, "price": C - 5, "side": -1},
                   "sweep_head": False, "validity_log_odds": 0.5,
                   "validity_bars": 3}
    pb = P.QMM5Playbook()
    pb.import_state({
        "processed": 99,
        "pivots": [{"index": "10", "price": "3700", "side": True},
                   {"index": 5, "price": C - 30, "side": -1}],
        "pending": [triple, sane_triple],
        "broken": [{"triple": triple, "break_index": "95",
                    "displacement": "yes",
                    "validity_log_odds": float("inf"),
                    "validity_bars": True}]})
    st = pb.export_state()
    assert st["pivots"] == [{"index": 5, "price": C - 30, "side": -1}]
    assert len(st["pending"]) == 1
    assert st["pending"][0]["direction"] == 1
    assert st["broken"] == []
    pb = P.LevelsH4SupBuyPlaybook()
    pb.import_state({"processed": 99,
                     "signalled": [["3700.5", "3"], [NAN, 1],
                                   [3700.0, True], [3701.5, 3]],
                     "pivots": [], "pending": [], "broken": []})
    assert pb.export_state()["signalled"] == [[3701.5, 3]]


def test_trendline_corrupt_pending_not_coerced():
    pb = P.TrendlineRetestPlaybook()
    pb.import_state({"processed": 99, "pending": [
        {"slope": "0.1", "a1p": C, "a1i": 10, "break_bar": 95,
         "d_trade": 1, "armed": True},
        {"slope": 0.1, "a1p": C, "a1i": 10, "break_bar": 95.9,
         "d_trade": True, "armed": True},
        {"slope": 0.1, "a1p": C, "a1i": 10, "break_bar": 95,
         "d_trade": 1, "armed": "yes", "away": True},
        {"slope": 0.1, "a1p": C, "a1i": 10, "break_bar": 95,
         "d_trade": 1, "armed": True, "away": 2,
         "traded": False},
    ]})
    pending = pb.export_state()["pending"]
    assert len(pending) == 1 and pending[0]["away"] == 2


# ------------------------------------------------------- aliasing

def _corrupt_tree(x):
    if isinstance(x, dict):
        for k in list(x):
            x[k] = _corrupt_tree(x[k])
        x["__evil__"] = 1
        return x
    if isinstance(x, list):
        return [_corrupt_tree(v) for v in x] + [1]
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return -99999.0
    return x


@pytest.mark.parametrize("name,t", [
    ("KillzoneOpenPlaybook", 150), ("TrendlineRetestPlaybook", 50),
    ("OrderBlockPlaybook", 250), ("InversionPlaybook", 100),
    ("RetracementTrapPlaybook", 50)])
def test_export_state_is_not_aliased(name, t):
    pb = getattr(P, name)()
    _live(pb, t)
    st = pb.export_state()
    orig = copy.deepcopy(st)
    _corrupt_tree(st)
    assert pb.export_state() == orig, name


def test_midline_export_and_import_not_aliased():
    setup = {"index": 90, "direction": 1, "mid": C, "stop": C - 5,
             "risk": 5.0, "atr": 5.0, "fvg_top": C + 2,
             "fvg_bottom": C - 2, "fvg_created_at": 88,
             "choch_index": 89, "choch_level": C + 1}
    state = {"processed": 99, "pending": [dict(setup)]}
    pb = P.FVGMidlinePlaybook()
    pb.import_state(state)
    state["pending"][0]["mid"] = 1.0  # import alias
    assert pb.export_state()["pending"][0]["mid"] == C
    st = pb.export_state()
    st["pending"][0]["mid"] = 2.0  # export alias
    assert pb.export_state()["pending"][0]["mid"] == C


def test_killzone_import_not_aliased():
    pb = P.KillzoneOpenPlaybook()
    _live(pb, 150)
    state = pb.export_state()
    pb2 = P.KillzoneOpenPlaybook()
    pb2.import_state(state)
    orig = copy.deepcopy(pb2.export_state())
    _corrupt_tree(state)
    assert pb2.export_state() == orig


# ------------------------------------------- check_live_signal band

BAND_CLASSES = [
    "SweepReversalPlaybook", "FVGMidlinePlaybook",
    "RangeSweepReclaimPlaybook", "RangeQMPlaybook",
    "RangeMeanReversionPlaybook", "RangeCompressionBreakoutPlaybook",
    "NarrativePlaybook", "VolExpansionEscapePlaybook",
    "VolFailedExpansionPlaybook", "TrendImpulsePullbackPlaybook",
    "TrendMomentumAccelerationPlaybook",
    "AuctionValueAcceptancePlaybook", "AuctionValueRejectionPlaybook",
    "AuctionLVNTraversalPlaybook",
    "MeanReversionExtensionFadePlaybook",
    "MeanReversionFailedContinuationPlaybook",
    "SessionOpeningBreakoutPlaybook", "SessionOpeningFailurePlaybook",
    "SessionDriveReversalPlaybook", "SessionAsiaSweepPlaybook",
    "LevelsH4SupBuyPlaybook",
]


def _sig(**kw):
    base = {"index": 50, "timestamp": FR.index[50], "direction": 1,
            "score": 80.0, "kind": "x",
            "entry_ref": float(FR.close.iloc[50]),
            "invalidation": float(FR.close.iloc[50]) - 10,
            "targets": [float(FR.close.iloc[50]) + 15], "atr": 5.0}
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
                      "day_key": "2026-01-05", "bars": 10,
                      "volume_basis": "tick_volume",
                      "migration": None},
            "probe": {"probe_ts": "2026-01-05",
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
            "day": {"day_key": "2026-01-05",
                    "range": {"high": e + 2.0, "low": e - 2.0,
                              "width": 4.0, "mid": e,
                              "bar_ts": "2026-01-05"},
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


def test_check_live_signal_owner_band():
    ctx = EngineContext(df=FR, states=STATES, years=1.0,
                        instrument="XAUUSD")
    e = float(FR.close.iloc[50])
    for name in BAND_CLASSES:
        pb = getattr(P, name)()
        # Round10 fact-gate families verify their own
        # identity/facts: the sane signal carries the
        # kind/score/facts its producer stamps (kind="x" is
        # a foreign signal and refuses by name), and every
        # band defect below mutates that honest signal, so
        # the refusal is the band defect under test.
        sane = _honest_sig(pb, _sig())
        ok, reason = pb.check_live_signal(sane, ctx, None)
        assert ok, (name, "sane signal refused", reason)
        bad = {}
        for label, mut in (
                ("score_huge", {"score": 1e9}),
                ("score_neg", {"score": -50.0}),
                ("atr0", {"atr": 0.0}),
                ("eps_target", {"targets": [e + 1e-9]}),
                ("targets_unsorted", {"targets": [e + 30, e + 5]}),
                ("entry_far", {"entry_ref": e + 10000,
                               "invalidation": e + 9990,
                               "targets": [e + 10015]}),
                ("risk_huge", {"invalidation": 1.0}),
                ("ts_future", {"timestamp": FR.index[199]}),
                ("ts_junk", {"timestamp": "junk"}),
                ("kind_empty", {"kind": ""})):
            sig = copy.deepcopy(sane)
            for k, v in mut.items():
                setattr(sig, k, v)
            bad[label] = sig
        for label, sig in bad.items():
            ok, reason = pb.check_live_signal(sig, ctx, None)
            assert ok is False, (name, label)
            assert isinstance(reason, str) and reason

# ------------------------------------------- respelled vocabulary

def test_earner_triggers_respelled_name_is_absent():
    from goldenswing.playbooks.chart_patterns import earner_triggers
    for name in ("PENNANT", "junk", None, 1, ""):
        assert earner_triggers(name, FR, FR) == []


def test_trend_earner_triggers_junk_is_absent():
    from goldenswing.playbooks.trend_following import earner_triggers
    frames = {"H1": FR, "H4": FR, "D1": FR, "M15": FR}
    assert earner_triggers(frames, "H1", "junk") == []
    assert earner_triggers(frames, "H1", "BREAKOUT_HOLD") == []
    assert earner_triggers({"H1": FR}, "H1", "breakout_hold") == []
    assert earner_triggers(None, "H1", "breakout_hold") == []


def test_registry_unchanged():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert all(math.isfinite(1.0) for _ in [0])
