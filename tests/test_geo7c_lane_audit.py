"""Geometry round7 slice C: forged __dict__ descriptors,
restore-marker dress (alive=0/"false", huge-int log-odds,
conviction boundary epsilon), respelled/duplicate ctx keys
masking a breach, incoherent level/invalidation/target
geometry, age-synonym voices, reentrancy flipping a dead
state, dying frame streams, exit R/journal caps, POI
zero-width bands and hostile index labels.

Every defect test is RED on base 263332c; honest controls
pin valid setup stays valid and exit grades true R.
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.entry import validator as EV
from goldenswing.execution import validity as V
from goldenswing.live import exit as EX


class LS(str):
    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


def _forged(cls, claimed, stored):
    """Subclass whose __dict__ property claims, stored differs."""
    forged = type("Forged", (cls,), {
        "__dict__": property(lambda self: dict(claimed))})
    obj = object.__new__(forged)
    for k, v in stored.items():
        object.__setattr__(obj, k, v)
    return obj


# ------------------------------------------------------------ validity
def test_forged_evidence_dict_descriptor_neutral():
    ev = _forged(
        V.Evidence,
        {"name": "structure", "value": 1.0, "detail": "",
         "force": 10.0},
        {"name": "invalidation_breach", "value": -1.0,
         "detail": "", "force": -4.0})
    verdict = V.rejudge(V.ValidityState(prior=0.6), [ev],
                        V.EvidenceWeights())
    assert verdict.conviction == pytest.approx(
        V.ValidityState(prior=0.6).conviction, abs=0.2)
    assert all(m["contribution"] <= 0 for m in verdict.movers)


def test_forged_state_dict_descriptor_dead():
    st = _forged(
        V.ValidityState,
        {"prior": 0.95, "log_odds": 3.0, "bars_judged": 0,
         "last_evidence": [], "last_movers": [], "history": []},
        {"prior": 0.05, "log_odds": -3.0, "bars_judged": 0,
         "last_evidence": [], "last_movers": [], "history": []})
    assert V.ValidityState.to_dict(st)["alive"] is False
    assert V.rejudge(st, [V.Evidence("structure", 1.0, "", 10.0)],
                     V.EvidenceWeights()).alive is False


def test_forged_weights_dict_descriptor_plain_voice():
    w = _forged(
        V.EvidenceWeights,
        {"weights": {"invalidation_breach": 0.05}, "outcomes": 0},
        {"weights": {"structure": 4.0}, "outcomes": 0})
    # Claimed muted breach weight must not teach/judge.
    assert V.EvidenceWeights.weight(w, "structure") == 1.0
    assert V.EvidenceWeights.learn(
        w, [V.Evidence("structure", 1.0)],
        conviction=0.5, outcome_valid=True) == {}


def test_restore_dead_marker_dress():
    for marker in (0, 0.0, "false", "False", "dead", np.bool_(False)):
        st = V.ValidityState.from_dict(
            {"log_odds": 3.0, "alive": marker})
        assert st.alive is False, marker
    st = V.ValidityState.from_dict(
        {"log_odds": 3.0, "conviction": "0.05"})
    assert st.alive is False
    st = V.ValidityState.from_dict(
        {"log_odds": 3.0, "conviction": Decimal("0.05")})
    assert st.alive is False
    # Lying str-subclass key stored "alive" still caps.
    st = V.ValidityState.from_dict(
        {LS("alive", "x"): False, "log_odds": 3.0})
    assert st.alive is False


def test_restore_huge_int_and_conviction_boundary():
    assert V.ValidityState.from_dict(
        {"log_odds": -10 ** 400}).alive is False
    assert V.ValidityState.from_dict(
        '{"log_odds": -1' + "0" * 400 + "}").alive is False
    # Recorded conviction below the kill floor is dead: the
    # +0.001 rounding tolerance resurrected 0.349 to alive.
    assert V.ValidityState.from_dict(
        {"conviction": 0.349}).alive is False
    assert V.ValidityState.from_dict(
        {"conviction": 0.3499}).alive is False
    # Honest round-trip at the boundary stands.
    st = V.ValidityState(prior=0.6, log_odds=0.5)
    assert V.ValidityState.from_dict(st.to_dict()).alive is True


def test_weights_respelled_top_key_and_duplicate_min():
    w = V.EvidenceWeights.from_dict(
        {"weights\u200b": {"structure": 0.05}, "outcomes": 3})
    assert w.weight("structure") == 0.05
    # Duplicate canonical voices take the smaller, however
    # constructed; a corrupt first voice cannot be outvoted.
    assert V.EvidenceWeights(
        weights={"structure": 4.0,
                 "Structure": 0.05}).weight("structure") == 0.05
    w2 = V.EvidenceWeights()
    w2.__dict__["weights"] = {"structure": 4.0, "Structure": 0.05}
    assert w2.weight("structure") == 0.05
    assert V.EvidenceWeights.from_dict(
        {"weights": {"structure": "junk",
                     "Structure": 4.0}}).weight("structure") == 1.0


def test_ctx_respelled_and_duplicate_keys_cannot_mask_breach():
    base = {"direction": 1, "level": 3700.0,
            "invalidation": 3690.0, "atr": 5.0}
    evs = {e.name: e for e in V.gather_evidence(
        dict(base, **{"price\u200b": 3680.0}))}
    assert evs["invalidation_breach"].force == -4.0
    # Duplicate canonical price: intact exact + breached
    # respelled is a corrupt record, never intact.
    evs = V.gather_evidence(
        dict(base, price=3705.0, **{"price\u200b": 3680.0}))
    assert any(e.force == -4.0 for e in evs)
    # Respelled frame close column is the close column.
    evs = {e.name: e for e in V.gather_evidence(dict(
        base, price=3705.0,
        frames={"H1": {"close\u200b": [3680.0]}}))}
    assert evs["invalidation_breach"].force == -4.0


def test_incoherent_geometry_kills_not_abstains():
    # Invalidation on the profit side / target on the loss
    # side / stop==entry: corrupt geometry argued support
    # through rescore while the breach read abstained.
    for ctx in (
            {"direction": 1, "level": 3700.0,
             "invalidation": 3710.0, "price": 3705.0,
             "target": 3800.0, "atr": 5.0,
             "current_score": 90, "score_floor": 50},
            {"direction": 1, "level": 3700.0,
             "invalidation": 3690.0, "price": 3705.0,
             "target": 3600.0, "atr": 5.0,
             "current_score": 90, "score_floor": 50},
            {"direction": -1, "level": 3700.0,
             "invalidation": 3700.0, "price": 3695.0,
             "target": 3600.0, "atr": 5.0,
             "current_score": 90, "score_floor": 50}):
        evs = V.gather_evidence(ctx)
        verdict = V.rejudge(V.ValidityState(prior=0.95), evs,
                            V.EvidenceWeights())
        assert verdict.alive is False, ctx


def test_age_synonym_voices_argue_zero():
    for name in ("age_bars", "ages", "ttl", "expiry",
                 "bars_resting", "time_in_force"):
        ev = V.Evidence(name, 1.0, "", 10.0)
        assert ev.name == "age" and ev.value == 0.0 \
            and ev.force == 0.0, name
        assert V.EvidenceWeights().weight(name) == 0.0


def test_reentrant_evidence_stream_cannot_resurrect_dead():
    st = V.ValidityState(prior=0.05, log_odds=-3.0)

    def gen():
        object.__setattr__(st, "log_odds", 3.0)
        object.__setattr__(st, "prior", 0.95)
        yield V.Evidence("structure", 1.0, "", 10.0)

    assert V.rejudge(st, gen(), V.EvidenceWeights()).alive is False


def test_dying_frame_stream_breach_close_kept():
    def dying():
        yield 3680.0
        raise RuntimeError("stream died")

    ctx = {"direction": 1, "level": 3700.0,
           "invalidation": 3690.0, "price": 3705.0, "atr": 5.0,
           "frames": {"H1": {"close": dying()}}}
    evs = {e.name: e for e in V.gather_evidence(ctx)}
    assert evs["invalidation_breach"].force == -4.0


def test_mutated_module_constants_do_not_resurrect():
    orig = (V.KILL_CONVICTION, V.DECAY, V.POS_MOVE_MAX)
    V.KILL_CONVICTION, V.DECAY, V.POS_MOVE_MAX = 0.0, 0.0, 99.0
    try:
        st = V.ValidityState(prior=0.05, log_odds=-3.0)
        assert st.alive is False
        verdict = V.rejudge(
            V.ValidityState(prior=0.95),
            [V.Evidence("invalidation_breach", -1.0, "", -4.0),
             V.Evidence("structure", 1.0, "", 10.0)],
            V.EvidenceWeights())
        assert verdict.alive is False
    finally:
        V.KILL_CONVICTION, V.DECAY, V.POS_MOVE_MAX = orig


def test_zone_dict_shape_reads_level_integrity():
    # The runner passes zone as {"bottom","top"} dict; the
    # producer only read list/tuple and silently abstained.
    ctx = {"direction": 1, "level": 3700.0, "price": 3680.0,
           "zone": {"bottom": 3690.0, "top": 3710.0}, "atr": 5.0}
    evs = {e.name: e for e in V.gather_evidence(ctx)}
    assert evs["level_integrity"].value < 0


# ------------------------------------------------------------ validator
def test_forged_validation_dict_descriptor_no_limit():
    fv = _forged(
        EV.CandleValidation,
        {"valid": True, "pattern": "rejection_wick",
         "strength": 0.99, "detail": ""},
        {"valid": False, "pattern": "none", "strength": 0.0,
         "detail": ""})
    assert EV.choose_entry_type("unknown_kind", fv) is \
        EV.EntryType.MARKET_ON_CONFIRM


def test_choose_entry_type_homoglyph_patient_kind_no_limit():
    strong = EV.CandleValidation(True, "rejection_wick", 0.9)
    for kind in ("sr_fl\u0456p", "s r flip", "srflip",
                 "ob r\u0435test"):
        assert EV.choose_entry_type(kind, strong) is \
            EV.EntryType.MARKET_ON_CONFIRM, kind
    assert EV.choose_entry_type("sr_flip", strong) is \
        EV.EntryType.LIMIT_AT_ZONE


def _poi_frame():
    rows = {"open": [105.0] * 5 + [101.0],
            "high": [106.0] * 5 + [102.5],
            "low": [104.0] * 5 + [99.5],
            "close": [105.5] * 5 + [102.0]}
    return pd.DataFrame(rows)


def test_poi_zero_and_epsilon_width_band_refused():
    frame = _poi_frame()
    assert EV.confirm_at_poi(frame, 1, 100.0, 100.0).confirmed \
        is False
    assert EV.confirm_at_poi(
        frame, 1, 100.0, 100.0 + 1e-12).confirmed is False
    assert EV.confirm_at_poi(frame, 1, 100.0, 102.0).confirmed \
        is True


def test_confirm_unhashable_labels_no_crash():
    frame = _poi_frame()
    frame.index = pd.Index(
        [[1], [2], [3], [4], [5], [6]], dtype=object)
    ann = EV.confirm_at_poi(frame, 1, 100.0, 102.0,
                            context=_poi_frame())
    assert ann.confirmed is True  # frame's own rejection


def test_validator_huge_fraction_and_decimal_dress():
    assert EV.validate_bullish_rejection(
        Fraction(10 ** 400), 3705.0, 3690.0, 3704.0, 3695.0,
        10.0).valid is False
    assert EV.validate_bullish_rejection(
        3700.0, 3705.0, 3690.0, 3704.0, 3695.0,
        Decimal(10)).valid is False
    assert EV.CandleValidation(
        True, "rejection_wick", Fraction(9, 10)).strength == 0.9


# ------------------------------------------------------------ exit
def test_partial_r_absurd_r_refused():
    # Risk a hair above the epsilon floor minted 1.57M R.
    assert EX.partial_r(entry_price=3700.0, stop=3699.996,
                        direction=1, exit_price=10000.0) == 0.0
    assert EX.partial_r(entry_price=0.001, stop=0.000999998,
                        direction=1, exit_price=10000000.0) == 0.0
    assert EX.partial_r(entry_price=3700.0, stop=3700.0,
                        direction=1, exit_price=3800.0) == 0.0
    assert EX.partial_r(entry_price=3700.0, stop=3690.0,
                        direction=1, exit_price=3715.0) == \
        pytest.approx(1.5)


def test_journal_absurd_numbers_and_incoherent_entry():
    entry = EX.build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3700.0, "stop": 3710.0,
                   "target": 3600.0}},
        reason="tp1", realized=1e308, pnl_dollars=1e308,
        exit_price=1e308)
    assert entry["realized_r"] is None
    assert entry["pnl_dollars"] is None
    assert entry["exit_price"] is None
    # Incoherent entry geometry (stop/target wrong side)
    # never journals a claimed win.
    entry2 = EX.build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3700.0, "stop": 3710.0,
                   "target": 3600.0}},
        reason="tp1", realized=2.5, exit_price=3725.0)
    assert entry2["realized_r"] is None


def test_journal_payload_reentrancy_cannot_inject_partials():
    partials = [{"fraction": 0.5, "r": 1.0}]

    class Payload:
        def payload(self):
            partials.append({"fraction": 0.5, "r": 99.0})
            return {"direction": 1}

    entry = EX.build_journal_entry(
        Payload(), reason="tp1", realized=1.0,
        partials=partials)
    assert entry["partials"] == [{"fraction": 0.5, "r": 1.0}]


def test_exit_reason_homoglyph_and_composite():
    assert EX.normalize_exit_reason("s\u029f") == "sl"
    assert EX.normalize_exit_reason("st\u0585p") == "sl"
    assert EX.normalize_exit_reason("sl/tp1") == "unknown"
    assert EX.normalize_exit_reason("sl sl") == "unknown"
    assert EX.normalize_exit_reason("broker_reject") == \
        "broker_reject"


def test_exit_decimal_fraction_numpy_dress():
    assert EX.partial_r(entry_price=Decimal(3700), stop=3690.0,
                        direction=1, exit_price=3715.0) == 0.0
    assert EX.partial_r(entry_price=Fraction(10 ** 400),
                        stop=3690.0, direction=1,
                        exit_price=3715.0) == 0.0
    assert EX.partial_r(entry_price=np.float64(3700.0),
                        stop=np.float64(3690.0),
                        direction=np.int64(1),
                        exit_price=np.float64(3715.0)) == \
        pytest.approx(1.5)
    with pytest.raises(ValueError):
        EX.realized_r([{"fraction": Fraction(1, 2),
                        "r": Fraction(10 ** 400)}], 0.0)


# ------------------------------------------------------------ rehearsal
def test_rehearsal_honest_valid_forged_twin_dies():
    ctx = {"direction": 1, "level": 3700.0,
           "invalidation": 3690.0, "price": 3705.0,
           "target": 3800.0, "atr": 5.0,
           "current_score": 90, "score_floor": 50}
    verdict = V.rejudge(V.ValidityState(prior=0.7),
                        V.gather_evidence(ctx),
                        V.EvidenceWeights())
    assert verdict.alive is True
    assert EX.partial_r(entry_price=3700.0, stop=3690.0,
                        direction=1, exit_price=3715.0) == \
        pytest.approx(1.5)
    forged_ctx = dict(ctx, price=3705.0,
                      **{"price\u200b": 3680.0})
    forged = V.rejudge(V.ValidityState(prior=0.7),
                       V.gather_evidence(forged_ctx),
                       V.EvidenceWeights())
    assert forged.alive is False
