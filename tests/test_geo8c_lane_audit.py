"""Geometry round8 slice C: clock-token voices, conservative
restore dress, numpy-integer direction/counts, clock/column
aliases, duplicate zone bounds, epsilon geometry, cleared
producer registry, age movers; patient-kind suffixes,
epsilon bars, absurd POI bands, mutated validator constants,
unsound POI labels, volume from impossible bars; exit reason
synonyms, truncated partials, respelled journal keys/fields,
over-banked/corrupt partials, exit-sign incoherence and
unclean narrative.

Every defect test is RED on base 0fae942; honest controls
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

BASE = {"direction": 1, "level": 3700.0, "invalidation": 3690.0,
        "atr": 5.0, "current_score": 90, "score_floor": 50}


def _evs(ctx):
    return {e.name: e for e in V.gather_evidence(ctx)}


# ------------------------------------------------------------ validity
def test_clock_token_voices_argue_zero():
    for name in ("elapsed_bars", "setup_age", "age_in_bars",
                 "age1", "staleness", "wait_time",
                 "time_elapsed", "pending_age", "bars_waited",
                 "holding_time", "lifetime", "aged"):
        ev = V.Evidence(name, 1.0, "", 10.0)
        assert ev.name == "age" and ev.value == 0.0 \
            and ev.force == 0.0, name
        assert V.EvidenceWeights().weight(name) == 0.0
    # A producer merely containing the letters is not clock.
    assert V.Evidence("leverage", 0.5).name == "leverage"


def test_restore_dead_dress_conservative_only():
    for rec in ({"log_odds": "-3"}, {"log_odds": Decimal(-3)},
                {"log_odds": Fraction(-3)},
                {"prior": "0.05"}, {"prior": Decimal("0.05")},
                {"alive": "0", "log_odds": 3.0},
                {"alive": "off", "log_odds": 3.0},
                {"alive": "killed", "log_odds": 3.0},
                {"alive": Decimal(0), "log_odds": 3.0},
                {"alive": np.int64(0), "log_odds": 3.0},
                {"conviction": -0.5}, {"conviction": 5},
                {"conviction": "5%"}):
        assert V.ValidityState.from_dict(rec).alive is False, rec
    # Dress arguing alive is still junk: plain prior stands.
    assert V.ValidityState.from_dict(
        {"log_odds": "3"}).conviction == pytest.approx(0.6)
    # Muted weight in dress restores muted; amplified does not.
    assert V.EvidenceWeights.from_dict(
        {"weights": {"structure": "0.05"}}).weight(
            "structure") == 0.05
    assert V.EvidenceWeights.from_dict(
        {"weights": {"structure": Decimal("0.05")}}).weight(
            "structure") == 0.05
    assert V.EvidenceWeights.from_dict(
        {"weights": {"structure": "4.0"}}).weight(
            "structure") <= 1.0


def test_numpy_integer_direction_and_counts_read():
    evs = _evs(dict(BASE, direction=np.int64(1), price=3680.0))
    assert evs["invalidation_breach"].force == -4.0
    evs = _evs(dict(BASE, price=3705.0, touches=np.int64(4),
                    bars_in_zone=5.0))
    assert evs["zone_consumption"].value < 0
    assert evs["absorption"].value < 0


def test_clock_and_column_aliases_read_breach_close():
    for frames, tf in (
            ({"1h": {"close": [3680.0]}}, None),
            ({"H 1": {"close": [3680.0]}}, None),
            ({"H1": {"c": [3680.0]}}, None),
            ({"H1": {"close": [3680.0]}}, "60m"),
            ({"4h": {"close": [3680.0]}}, "4h")):
        ctx = dict(BASE, price=3705.0, frames=frames)
        if tf:
            ctx["entry_tf"] = tf
        assert _evs(ctx)["invalidation_breach"].force == -4.0, ctx
    # Bytes keys are the key they spell, never a masked fact.
    ctx = {**BASE, b"price": 3680.0}
    assert _evs(ctx)["invalidation_breach"].force == -4.0


def test_duplicate_zone_bounds_and_low_high_shape():
    ctx = dict(BASE, invalidation=3600.0, price=3685.0,
               zone={"bottom": 3690.0, "bottom\u200b": 3600.0,
                     "top": 3710.0})
    verdict = V.rejudge(V.ValidityState(prior=0.95),
                        V.gather_evidence(ctx),
                        V.EvidenceWeights())
    assert verdict.alive is False
    ctx = dict(BASE, price=3680.0,
               zone={"low": 3690.0, "high": 3710.0})
    assert _evs(ctx)["level_integrity"].value < 0


def test_epsilon_geometry_kills_not_abstains():
    for ctx in (
            dict(BASE, invalidation=3700.0 - 1e-9,
                 price=3705.0, target=3800.0),
            dict(BASE, price=3705.0, target=3700.0 + 1e-9),
            dict(BASE, price=3705.0,
                 zone=(3700.0, 3700.0 + 1e-9)),
            {"direction": 1, "invalidation": 3800.0,
             "target": 3600.0, "price": 3705.0, "atr": 5.0,
             "current_score": 90, "score_floor": 50}):
        verdict = V.rejudge(V.ValidityState(prior=0.95),
                            V.gather_evidence(ctx),
                            V.EvidenceWeights())
        assert verdict.alive is False, ctx


def test_cleared_registry_still_gathers_shipped_producers():
    saved = list(V._PRODUCERS)
    try:
        V._PRODUCERS.clear()
        evs = _evs(dict(BASE, price=3680.0))
        assert evs["invalidation_breach"].force == -4.0
    finally:
        V._PRODUCERS[:] = saved


def test_age_mover_journals_no_contribution():
    st = V.ValidityState.from_dict(
        {"log_odds": 0.0,
         "movers": [{"name": "elapsed_bars", "value": -1.0,
                     "weight": 4.0, "contribution": -44.0,
                     "detail": "old"}]})
    mover = st.to_dict()["movers"][0]
    assert mover["name"] == "age"
    assert mover["weight"] == 0.0
    assert mover["contribution"] == 0.0
    verdict = V.Verdict(0.2, False, [dict(mover)], [], "")
    assert "age" not in verdict.weakest()


# ------------------------------------------------------------ validator
def test_patient_kind_suffix_and_prefix_no_limit():
    strong = EV.CandleValidation(True, "rejection_wick", 0.9)
    for kind in ("sr_flip1", "sr_flip_2", "x_sr_flip",
                 "sr_flip_x", "patient_sr_flip", "ob_retest2",
                 "liquidityretestx"):
        assert EV.choose_entry_type(kind, strong) is \
            EV.EntryType.MARKET_ON_CONFIRM, kind
    # Unknown kind + strong validation keeps the honest default.
    assert EV.choose_entry_type("qm_entry", strong) is \
        EV.EntryType.LIMIT_AT_ZONE
    assert EV.choose_entry_type("sr_flip", strong) is \
        EV.EntryType.LIMIT_AT_ZONE


def _poi_frame():
    return pd.DataFrame(
        {"open": [105.0] * 5 + [101.0],
         "high": [106.0] * 5 + [102.5],
         "low": [104.0] * 5 + [99.5],
         "close": [105.5] * 5 + [102.0]})


def test_epsilon_bar_and_absurd_band_no_confirm():
    eps = pd.DataFrame(
        {"open": [100.0], "high": [100.0 + 2e-9],
         "low": [100.0 - 2e-9], "close": [100.0 + 1e-9]})
    assert EV.confirm_at_poi(eps, 1, 100.0, 102.0).confirmed \
        is False
    assert EV.confirm_at_poi(
        _poi_frame(), 1, 100.0, 1e7).confirmed is False
    assert EV.confirm_at_poi(
        _poi_frame(), 1, 100.0, 102.0).confirmed is True


def test_mutated_validator_constants_do_not_confirm():
    rows = {"open": [101.0] * 25, "high": [102.0] * 25,
            "low": [100.5] * 25, "close": [101.5] * 25,
            "volume": [100.0] * 24 + [150.0]}
    orig = (EV.VOLUME_SPIKE_MULT, EV.DISPLACEMENT_BODY_ATR,
            EV.SWING_N, EV.FVG_MAX_AGE_BARS)
    EV.VOLUME_SPIKE_MULT = 0.0
    EV.DISPLACEMENT_BODY_ATR = 0.0
    EV.SWING_N = 1
    EV.FVG_MAX_AGE_BARS = 10 ** 9
    try:
        ann = EV.confirm_at_poi(pd.DataFrame(rows), 1,
                                100.0, 102.0)
        assert "volume_spike" not in ann.shapes
    finally:
        (EV.VOLUME_SPIKE_MULT, EV.DISPLACEMENT_BODY_ATR,
         EV.SWING_N, EV.FVG_MAX_AGE_BARS) = orig


def test_poi_confirmation_unsound_labels_refused():
    assert EV.POIConfirmation(
        True, "rejection", [1], "", shapes=["rejection"],
        bar_indices={"rejection": [1]}).confirmed is False
    assert EV.POIConfirmation(
        True, "rejection", True, "", shapes=["rejection"],
        bar_indices={"rejection": True}).confirmed is False
    # Every claimed shape needs its own sound bar label.
    assert EV.POIConfirmation(
        True, "rejection", 5, "",
        shapes=["rejection", "bos"],
        bar_indices={"rejection": 5}).confirmed is False
    assert EV.POIConfirmation(
        True, "rejection", 5, "", shapes=["rejection"],
        bar_indices={"rejection": 5}).confirmed is True


def test_frame_column_aliases_and_bytes_columns():
    frame = _poi_frame()
    frame.columns = ["o", "h", "l", "c"]
    assert EV.confirm_at_poi(frame, 1, 100.0, 102.0).confirmed \
        is True
    frame = _poi_frame()
    frame.columns = [b"open", b"high", b"low", b"close"]
    assert EV.confirm_at_poi(frame, 1, 100.0, 102.0).confirmed \
        is True


def test_volume_spike_prior_impossible_bars_no_spike():
    rows = {"open": [101.0] * 25,
            "high": [90.0] * 20 + [102.0] * 5,
            "low": [110.0] * 20 + [100.5] * 5,
            "close": [101.5] * 25,
            "volume": [1.0] * 20 + [10000.0] * 4 + [150.0]}
    ann = EV.confirm_at_poi(pd.DataFrame(rows), 1, 100.0, 102.0)
    assert "volume_spike" not in ann.shapes


# ------------------------------------------------------------ exit
def test_exit_reason_synonyms_one_vocabulary():
    assert EX.normalize_exit_reason("stop-loss") == "sl"
    assert EX.normalize_exit_reason("stoploss") == "sl"
    assert EX.normalize_exit_reason("sl_hit") == "sl"
    assert EX.normalize_exit_reason("tp_hit") == "tp3"
    assert EX.normalize_exit_reason("target_hit") == "tp3"
    assert EX.normalize_exit_reason("breakeven_stop") == \
        "sl_breakeven"
    assert EX.normalize_exit_reason("stop_breakeven") == \
        "sl_breakeven"
    assert EX.normalize_exit_reason("manual_close") == "manual"
    assert EX.normalize_exit_reason("timeout_exit") == \
        "time_stop"
    orig = dict(EX._ALIASES)
    EX._ALIASES["stop"] = "tp3"
    try:
        assert EX.normalize_exit_reason("stop") == "sl"
    finally:
        EX._ALIASES.clear()
        EX._ALIASES.update(orig)


def test_realized_r_partials_never_truncated():
    partials = [{"fraction": 0.0, "r": 0.0}] * 10000 + \
        [{"fraction": 1.0, "r": 99.0}]
    with pytest.raises(ValueError):
        EX.realized_r(partials, 0.0)


def test_journal_respelled_keys_and_fields():
    entry = EX.build_journal_entry(
        {"direction": 1,
         "entry\u200b": {"price": 3700.0, "stop": 3710.0,
                         "target": 3600.0}},
        reason="tp1", realized=2.5, exit_price=3725.0)
    assert entry["realized_r"] is None
    entry = EX.build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3700.0, "stop": 3690.0,
                   "target": 3800.0},
         "entry\u200b": {"price": 3700.0, "stop": 3710.0,
                         "target": 3600.0}},
        reason="tp1", realized=2.5, exit_price=3725.0)
    assert entry["realized_r"] is None
    entry = EX.build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3700.0, "stop\u200b": 3710.0,
                   "target": 3800.0}},
        reason="tp1", realized=2.5, exit_price=3725.0)
    assert entry["realized_r"] is None


def test_journal_unreadable_geometry_never_claims_win():
    for payload in (
            {"direction": 1,
             "entry": {"price": "3700", "stop": 3710.0,
                       "target": 3800.0}},
            {"direction": 1.0,
             "entry": {"price": 3700.0, "stop": 3710.0,
                       "target": 3600.0}},
            {"direction": "long",
             "entry": {"price": 3700.0, "stop": 3690.0,
                       "target": 3800.0}}):
        entry = EX.build_journal_entry(
            payload, reason="tp1", realized=2.5,
            exit_price=3725.0)
        assert entry["realized_r"] is None, payload
    # Honest numpy direction still grades.
    entry = EX.build_journal_entry(
        {"direction": np.int64(1),
         "entry": {"price": 3700.0, "stop": 3690.0,
                   "target": 3800.0}},
        reason="tp1", realized=1.5, exit_price=3715.0)
    assert entry["realized_r"] == 1.5
    assert entry["direction"] == 1


def test_journal_overbanked_or_corrupt_partials():
    entry = EX.build_journal_entry(
        {"direction": 1}, reason="tp1", realized=2.5,
        partials=[{"fraction": 1.0, "r": 2.0},
                  {"fraction": 1.0, "r": 2.0}])
    assert entry["realized_r"] is None
    assert entry["partials"] == []
    entry = EX.build_journal_entry(
        {"direction": 1}, reason="tp1", realized=2.5,
        partials=[{"fraction": 0.5, "fraction\u200b": 1.0,
                   "r": 2.0}])
    assert entry["realized_r"] is None
    assert entry["partials"] == []
    entry = EX.build_journal_entry(
        {"direction": 1}, reason="tp1", realized=1.0,
        partials=[{"fraction": 0.5, "r": 1.0}])
    assert entry["partials"] == [{"fraction": 0.5, "r": 1.0}]
    assert entry["realized_r"] == 1.0


def test_journal_exit_sign_incoherent_no_claimed_win():
    entry = EX.build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3700.0, "stop": 3690.0,
                   "target": 3800.0}},
        reason="manual", realized=2.5, exit_price=3650.0)
    assert entry["realized_r"] is None
    # Banked partials can carry the total against the final
    # exit move: that honest shape still journals.
    entry = EX.build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3700.0, "stop": 3690.0,
                   "target": 3800.0}},
        reason="sl", realized=1.5, exit_price=3695.0,
        partials=[{"fraction": 0.5, "r": 3.0}])
    assert entry["realized_r"] == 1.5


def test_journal_narrative_cleaned_and_bounded():
    entry = EX.build_journal_entry(
        {"direction": 1,
         "narrative": ["x" * 10000, 1e308, "ok", 2.5]},
        reason="tp1", realized=1.0)
    assert all(len(x) <= 500 for x in entry["narrative"]
               if isinstance(x, str))
    assert 1e308 not in entry["narrative"]
    assert "ok" in entry["narrative"]


# ------------------------------------------------------------ rehearsal
def test_rehearsal_honest_valid_forged_twin_dies():
    ctx = dict(BASE, price=3705.0, target=3800.0,
               zone=(3695.0, 3705.0))
    verdict = V.rejudge(V.ValidityState(prior=0.7),
                        V.gather_evidence(ctx),
                        V.EvidenceWeights())
    assert verdict.alive is True
    assert EV.confirm_at_poi(
        _poi_frame(), 1, 100.0, 102.0).confirmed is True
    assert EX.partial_r(entry_price=3700.0, stop=3690.0,
                        direction=1, exit_price=3715.0) == \
        pytest.approx(1.5)
    forged_ctx = dict(ctx, direction=np.int64(1),
                      frames={"1h": {"c": [3680.0]}},
                      extra=[V.Evidence("elapsed_bars", 1.0,
                                        "", 10.0)])
    forged = V.rejudge(V.ValidityState(prior=0.7),
                       V.gather_evidence(forged_ctx),
                       V.EvidenceWeights())
    assert forged.alive is False
