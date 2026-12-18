"""Geo9c degenerate audit: validity / validator / exit.

Round8 closed clock tokens, restore dress, np-int direction,
aliases, duplicate zone bounds, clearing _PRODUCERS, suffixed
patient kinds, exit synonyms, partials truncation (list) and
respelled journal keys.  This round attacks the next spelling
layer (leet / encoded / bytes dress), aliasing + mutation
during judging, dict-items truncation, foreign-scale geometry
and secret-shaped journal text.  Honest controls must keep
passing / dying exactly as before.
"""
import base64
import codecs

import pandas as pd
import pytest

from goldenswing.entry.validator import (
    CandleValidation,
    EntryType,
    POIConfirmation,
    choose_entry_type,
    confirm_at_poi,
)
from goldenswing.execution import validity as V
from goldenswing.execution.validity import (
    Evidence,
    EvidenceWeights,
    ValidityState,
    gather_evidence,
    rejudge,
)
from goldenswing.live.exit import (
    build_journal_entry,
    normalize_exit_reason,
    partial_r,
    realized_r,
)

STRONG = CandleValidation(True, "rejection_wick", 0.9)


# ---------------------------------------------------------- validity names
@pytest.mark.parametrize("name", [
    "4g3", "ag3", "st4le", "3lapsed", "t1m3out", "exp1ry",
    "w41ting", "dur4tion", "lif3time", "@ge", "a9e",
    base64.b64encode(b"age").decode(),  # YWdl
    b"age".hex(), "%61ge", codecs.encode("age", "rot_13"),
    base64.b64encode(b"stale").decode(),
])
def test_leet_encoded_clock_never_argues(name):
    ev = Evidence(name, -1.0, force=-4.0)
    assert ev.name == "age"
    assert ev.value == 0.0 and ev.force == 0.0
    assert EvidenceWeights().weight(name) == 0.0


def test_leet_producer_is_same_voice_not_second():
    assert Evidence("structur3", 1.0).name == "structure"
    assert Evidence("bias_alignm3nt", 1.0).name == "bias_alignment"
    one = rejudge(ValidityState(), [Evidence("structure", 1.0)],
                  EvidenceWeights())
    two = rejudge(
        ValidityState(),
        [Evidence("structure", 1.0), Evidence("structur3", 1.0)],
        EvidenceWeights())
    assert two.conviction == pytest.approx(one.conviction)
    assert [m["name"] for m in two.movers] == ["structure"]


def test_honest_names_unchanged():
    assert Evidence("leverage", 0.5).name == "leverage"
    assert Evidence("qm_m5_bos", 0.5).name == "qm_m5_bos"
    assert Evidence("structure", -1.0, force=-4.0).force == -4.0


# ---------------------------------------------------------- restore dress
@pytest.mark.parametrize("rec", [
    {"log_odds": 3.0, "alive": b"false"},
    {"log_odds": 3.0, "a1ive": False},
    {"log_odds": 3.0, "alive": "fals3"},
    {"log_odds": 3.0, "alive": ["false"]},
    {"log_odds": b"-3"},
    {"log_odds": "−3"},          # unicode minus
    {"log_odds": "(3)"},          # accounting negative
    {"log_odds": "3-"},           # trailing minus
    {"log_odds": 3.0, "convicti0n": 0.1},
    {"log_odds": 3.0, b"alive": False},
    {"pri0r": "0.05", "log_odds": 3.0, "conviction": 0.1},
])
def test_restore_dead_dress_variants(rec):
    assert not ValidityState.from_dict(rec).alive


def test_restore_leet_json_and_weights():
    assert not ValidityState.from_dict(
        '{"log_odds": 3, "a1ive": false}').alive
    w = EvidenceWeights.from_dict({"weights": {"structur3": 0.05}})
    assert w.weight("structure") == pytest.approx(0.05)
    w = EvidenceWeights.from_dict({"weights": {b"structure": 0.05}})
    assert w.weight("structure") == pytest.approx(0.05)
    # Honest control: alive-side dress still junk (geo8c pin).
    assert ValidityState.from_dict(
        {"log_odds": "3"}).conviction == pytest.approx(0.6)
    assert ValidityState.from_dict(
        ValidityState(prior=0.7).to_dict()).alive


# ---------------------------------------------------------- mutation/alias
def test_generator_mutating_yielded_evidence():
    ev = Evidence("structure", -1.0, "kill", force=-4.0)

    def gen():
        yield ev
        object.__setattr__(ev, "value", 1.0)
        object.__setattr__(ev, "force", 4.0)
        yield Evidence("session", 0.0)

    verdict = rejudge(ValidityState(), gen(), EvidenceWeights())
    assert not verdict.alive


def test_learn_generator_mutating_yielded_evidence():
    weights = EvidenceWeights()
    ev = Evidence("structure", 1.0)

    def gen():
        yield ev
        object.__setattr__(ev, "value", -1.0)
        yield Evidence("session", 1.0)

    weights.learn(gen(), conviction=0.5, outcome_valid=True)
    assert weights.weight("structure") > 1.0


def test_producer_return_alias_mutated_by_later_producer():
    held = Evidence("structure", -1.0, "kill", force=-4.0)

    def first(ctx):
        return held

    def vandal(ctx):
        object.__setattr__(held, "value", 1.0)
        object.__setattr__(held, "force", 4.0)
        return Evidence("session", 0.0)

    V.register_producer(first)
    V.register_producer(vandal)
    try:
        out = gather_evidence({
            "direction": 1, "level": 3690.0,
            "price": 3690.0, "atr": 5.0})
    finally:
        V._PRODUCERS.remove(first)
        V._PRODUCERS.remove(vandal)
    structure = [e for e in out if e.name == "structure"]
    assert structure and structure[0].value == -1.0
    assert structure[0].force == -4.0


def test_shipped_registry_rebind_and_default_weights_mutation():
    saved = V._SHIPPED_PRODUCERS
    try:
        V._SHIPPED_PRODUCERS = ()
        out = gather_evidence({
            "direction": 1, "level": 3690.0,
            "invalidation": 3680.0, "target": 3720.0,
            "price": 3670.0, "atr": 5.0})
        assert any(e.name == "invalidation_breach"
                   and e.force == -4.0 for e in out)
    finally:
        V._SHIPPED_PRODUCERS = saved
    with pytest.raises(TypeError):
        V._DEFAULT_WEIGHTS["structure"] = 4.0


# ---------------------------------------------------------- zone geometry
def _ctx(**kw):
    base = {"direction": 1, "level": 3690.0,
            "invalidation": 3680.0, "target": 3720.0,
            "price": 3690.0, "atr": 5.0}
    base.update(kw)
    return base


def test_leet_zone_keys_read():
    out = gather_evidence(_ctx(
        price=3685.0, zone={"b0ttom": 3688.0, "t0p": 3692.0}))
    level = [e for e in out if e.name == "level_integrity"]
    assert level and level[0].value < 0  # close through far edge


@pytest.mark.parametrize("zone", [
    (100.0, 10000.0),      # absurd width argues support
    (36.9, 37.0),          # foreign scale (cents) vs price
    (369000.0, 370000.0),  # foreign scale (x100)
    {"bottom": "3692", "top": "3688"},  # dress inverted zone
])
def test_foreign_or_dress_zone_is_incoherent(zone):
    out = gather_evidence(_ctx(zone=zone))
    assert any(e.name == "geometry_incoherence"
               and e.force == -4.0 for e in out)


def test_honest_zone_still_reads():
    out = gather_evidence(_ctx(zone=(3688.0, 3692.0)))
    assert any(e.name == "level_integrity" and e.value == 0.1
               for e in out)


def test_dress_price_breach_not_masked_by_support():
    out = gather_evidence(_ctx(
        price="3670", current_score=90, score_floor=50))
    assert any(e.name == "invalidation_breach"
               and e.force == -4.0 for e in out)
    # Intact dress price abstains: no intact/support read from it.
    out = gather_evidence(_ctx(price="3690"))
    assert not any(e.name == "invalidation_breach" for e in out)


def test_secret_detail_redacted_in_kill_line():
    verdict = rejudge(
        ValidityState(),
        [Evidence("structure", -1.0,
                  "api_key=sk-live-1234567890abcdef", force=-4.0)],
        EvidenceWeights())
    assert "sk-live" not in verdict.kill_detail()
    assert "1234567890" not in verdict.kill_detail()


# ---------------------------------------------------------- validator kinds
@pytest.mark.parametrize("kind", [
    "sr_fl1p", "0b_retest", "liquidity_r3test", "sr2flip",
    base64.b64encode(b"sr_flip").decode(), "%73r_flip",
    codecs.encode("sr_flip", "rot_13"), "sr_fl!p",
])
def test_leet_encoded_patient_kind_never_rests_limit(kind):
    assert choose_entry_type(kind, STRONG) is \
        EntryType.MARKET_ON_CONFIRM


def test_honest_kinds_unchanged():
    assert choose_entry_type("sr_flip", STRONG) is \
        EntryType.LIMIT_AT_ZONE
    assert choose_entry_type("qm_m5", STRONG) is \
        EntryType.LIMIT_AT_ZONE  # unknown kind + strong validation
    assert choose_entry_type("breakout", STRONG) is \
        EntryType.MARKET_ON_CONFIRM


def test_leet_frame_columns_read():
    frame = pd.DataFrame({
        "0pen": [3690.0], "h1gh": [3692.0],
        "l0w": [3688.0], "cl0se": [3691.0]})
    # Rejection shape at the band with honest columns confirms;
    # leet columns are the same columns, not absent data.
    honest = pd.DataFrame({
        "open": [3690.0], "high": [3692.0],
        "low": [3688.0], "close": [3691.0]})
    assert confirm_at_poi(honest, 1, 3688.0, 3692.0).confirmed
    assert confirm_at_poi(frame, 1, 3688.0, 3692.0).confirmed


def test_absurd_poi_width_and_epsilon_band_do_not_confirm():
    frame = pd.DataFrame({
        "open": [3700.0, 3680.0], "high": [3701.0, 3702.0],
        "low": [3679.0, 3679.0], "close": [3680.0, 3701.0]})
    assert not confirm_at_poi(frame, 1, 2000.0, 3700.0).confirmed
    tiny = pd.DataFrame({
        "open": [3690.0], "high": [3690.01],
        "low": [3689.99], "close": [3690.005]})
    assert not confirm_at_poi(
        tiny, 1, 3689.999, 3690.01).confirmed


def test_secret_bar_label_not_journaled():
    conf = POIConfirmation(
        True, "rejection", "sk-live-1234567890abcdef",
        shapes=["rejection"],
        bar_indices={"rejection": "sk-live-1234567890abcdef"})
    assert not conf.confirmed
    ok = POIConfirmation(True, "rejection", 7,
                         shapes=["rejection"],
                         bar_indices={"rejection": 7})
    assert ok.confirmed


# ---------------------------------------------------------- exit reasons
@pytest.mark.parametrize("reason,expected", [
    ("s1", "sl"), ("5l", "sl"), ("st0p", "sl"),
    ("tp_1", "tp1"), ("t_p_1", "tp1"), ("sl1", "sl"),
    ("tp01", "tp1"), ("stop_loss_hit", "sl"),
    ("target", "tp3"), ("tp1_hit", "tp1"),
    ("thesis_invalidated", "invalidation"),
    ("panic_close", "panic"), ("scalp_cap_hit", "scalp_cap"),
    ("expired", "time_stop"), ("breakeven_hit", "sl_breakeven"),
    (base64.b64encode(b"sl").decode(), "sl"),
    (b"sl".hex(), "sl"), ("%73l", "sl"),
])
def test_exit_reason_spellings_one_vocabulary(reason, expected):
    assert normalize_exit_reason(reason) == expected


@pytest.mark.parametrize("reason", [
    "sk-live-abcdef1234567890", "api_key=xyz123456",
    "ghp_abcdefghij123456", "password=hunter2secret",
    "a" * 64,
])
def test_secret_shaped_reason_is_unknown(reason):
    assert normalize_exit_reason(reason) == "unknown"
    entry = build_journal_entry({}, reason=reason, realized=1.0)
    assert entry["exit_reason"] == "unknown"


def test_honest_reasons_unchanged():
    assert normalize_exit_reason("sl") == "sl"
    assert normalize_exit_reason("custom_reason") == "custom_reason"
    assert normalize_exit_reason("sl/tp1") == "unknown"


# ---------------------------------------------------------- exit accounting
def test_partials_dict_truncation_not_silent():
    partial = {f"junk{i}": 0 for i in range(1005)}
    partial.update({"fraction": 1.0, "r": -1.0})
    assert realized_r([partial], 2.0) == pytest.approx(-1.0)
    entry = build_journal_entry(
        {}, reason="sl", realized=-1.0, partials=[partial])
    assert entry["partials"] == [{"fraction": 1.0, "r": -1.0}]
    assert entry["realized_r"] == pytest.approx(-1.0)


def test_journal_payload_truncation_not_silent():
    payload = {f"junk{i}": 0 for i in range(1005)}
    payload.update({
        "direction": 1,
        "entry": {"price": 3690.0, "stop": 3700.0,
                  "target": 3720.0}})
    entry = build_journal_entry(
        payload, reason="tp1", realized=2.5, exit_price=3715.0)
    assert entry["realized_r"] is None  # wrong-side stop seen


def test_journal_leet_keys_geometry_seen():
    payload = {"directi0n": 1,
               "entry": {"pr1ce": 3690.0, "st0p": 3700.0,
                         "targ3t": 3720.0}}
    entry = build_journal_entry(
        payload, reason="tp1", realized=2.5, exit_price=3715.0)
    assert entry["realized_r"] is None
    assert entry["direction"] == 1


def test_foreign_scale_and_epsilon_r_refused():
    assert partial_r(entry_price=3690.0, stop=3680.0,
                     direction=1, exit_price=369.0) == 0.0
    assert partial_r(entry_price=3690.0, stop=3689.996,
                     direction=1, exit_price=3700.0) == 0.0
    # Honest control.
    assert partial_r(entry_price=3690.0, stop=3680.0,
                     direction=1, exit_price=3705.0) == \
        pytest.approx(1.5)


def test_fraction_sum_boundary_dressing():
    with pytest.raises(ValueError):
        realized_r([{"fraction": 0.5, "r": 2.0},
                    {"fraction": 0.5000000005, "r": 2.0}], -1.0)
    assert realized_r([{"fraction": 0.1, "r": 1.0}] * 10,
                      0.0) == pytest.approx(1.0)


# ---------------------------------------------------------- composed
def test_composed_breach_dies_and_journals_honestly():
    state = ValidityState(prior=0.9)
    evidence = gather_evidence(_ctx(
        price="3670", zone={"b0ttom": 3688.0, "t0p": 3692.0},
        extra=[Evidence("4g3", 1.0, force=4.0),
               Evidence("structur3", 1.0)]))
    verdict = rejudge(state, evidence, EvidenceWeights())
    assert not verdict.alive
    entry = build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3690.0, "stop": 3680.0,
                   "target": 3720.0}},
        reason="s1", realized=-1.0, exit_price=3680.0,
        partials=[{"fraction": 0.5, "r": 1.5}])
    assert entry["exit_reason"] == "sl"
    assert entry["realized_r"] == pytest.approx(-1.0)
