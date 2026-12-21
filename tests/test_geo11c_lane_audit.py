"""Geo11c degenerate audit: validity / validator / exit.

Round10 closed compound/synonym clock vocab, synonym dead
verdicts, writer-impossible restore, ctx/zone/clock/kind
synonyms, foreign scale, callback flipping constants,
Decimal/Fraction hair, truncation hiding breach, secret
dress and exit/kind vocab.  This round attacks the plain-
English layer underneath: invalidation_level / zone_top /
still_valid / exit_price / take_profit_price spellings,
nested setup/geometry/zone wrappers, huge-int geometry
abstaining instead of incohering, lying namespace getters,
dict/nested evidence containers hiding dissent, unit dress
("3670 USD"), epsilon breach, and secret synonyms
(passphrase / private_key / access_key ...).  Validity by
conviction, never clock: expiry/age alone never kills,
weight exactly 0.  Honest valid setups still pass.
"""
from types import SimpleNamespace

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
WEAK = CandleValidation(True, "rejection_wick", 0.4)
KILL = Evidence("structure", -1.0, force=-4.0)


def _ctx(**kw):
    base = {"direction": 1, "level": 3690.0,
            "invalidation": 3680.0, "target": 3720.0,
            "price": 3690.0, "atr": 5.0}
    base.update(kw)
    return base


def _kills(out):
    return any(e.force == -4.0 for e in out)


# ---------------------------------------------------------- clock: age never kills
@pytest.mark.parametrize("name", [
    "expiration", "validity_period", "bars_since_entry",
    "time_since_entry", "minutes_since_placement",
    "setup_expiration", "trade_expiration",
])
def test_plain_clock_names_weight_zero(name):
    ev = Evidence(name, -1.0, force=-4.0)
    assert ev.name == "age"
    assert ev.value == 0.0 and ev.force == 0.0
    assert EvidenceWeights().weight(name) == 0.0


def test_expiry_alone_never_kills_honest_setup():
    out = gather_evidence(_ctx(
        expiry=0, expires_at=0, age_bars=10 ** 6,
        extra=[Evidence("expiration", -1.0, force=-4.0)]))
    assert not _kills(out)
    assert rejudge(ValidityState(prior=0.9), out,
                   EvidenceWeights()).alive
    assert ValidityState.from_dict(
        {"log_odds": 3.0, "expiry": 0}).alive


# ---------------------------------------------------------- ctx plain synonyms
@pytest.mark.parametrize("extra", [
    {"invalidation_level": 3700.0},
    {"invalidation_price": 3700.0},
    {"invalid_below": 3700.0},
    {"kill_level": 3700.0},
    {"thesis_invalid_below": 3700.0},
    {"stop_price": 3700.0},
    {"stop_level": 3700.0},
    {"stop_loss_price": 3700.0},
    {"take_profit_price": 3600.0},
    {"profit_target": 3600.0},
    {"goal_price": 3600.0},
    {"target_level": 3600.0},
    {"exit_price": 3600.0},
    {"entry": 100.0},
    {"entry_level": 100.0},
    {"fill_price": 100.0},
])
def test_ctx_plain_synonym_contradiction_kills(extra):
    assert _kills(gather_evidence(_ctx(price=3685.0, **extra)))


@pytest.mark.parametrize("extra", [
    {"market_price": 3670.0}, {"spot_price": 3670.0},
    {"mid_price": 3670.0}, {"bid": 3670.0},
    {"ask": 3670.0}, {"bid_price": 3670.0},
    {"spot": 3670.0}, {"mid": 3670.0},
])
def test_ctx_price_synonym_breach_kills(extra):
    assert _kills(gather_evidence(_ctx(**extra)))


def test_honest_bid_ask_near_price_passes():
    out = gather_evidence(_ctx(bid=3689.8, ask=3690.2,
                               market_price=3690.0))
    assert not _kills(out)


def test_ctx_zone_top_bottom_top_level_read():
    out = gather_evidence(_ctx(
        price=3685.0, zone_bottom=3688.0, zone_top=3692.0))
    level = [e for e in out if e.name == "level_integrity"]
    assert level and level[0].value < 0


@pytest.mark.parametrize("extra", [
    {"still_valid": False}, {"is_valid": False},
    {"valid": False}, {"alive": False},
    {"expired": True}, {"is_expired": True},
    {"breached": True}, {"invalidation_breached": True},
    {"still_valid": "no"}, {"validity": "dead"},
])
def test_ctx_verdict_synonym_kills(extra):
    assert _kills(gather_evidence(_ctx(**extra)))


# ---------------------------------------------------------- nested wrappers
@pytest.mark.parametrize("extra", [
    {"setup": {"invalidation": 3700.0}},
    {"setup": {"stop_loss": 3700.0}},
    {"geometry": {"invalidation": 3700.0,
                  "target": 3600.0}},
    {"plan": {"stop": 3700.0, "target": 3600.0}},
    {"trade": {"entry_price": 100.0}},
    {"position": {"stop_loss": 3700.0}},
    {"setup": {"still_valid": False}},
    {"invalidation": {"level": 3700.0}},
    {"invalidation": {"price": 3700.0}},
    {"target": {"price": 3600.0}},
    {"target": {"take_profit": 3600.0}},
])
def test_nested_wrapper_contradiction_kills(extra):
    base = _ctx(price=3685.0)
    base.update(extra)
    assert _kills(gather_evidence(base))


def test_nested_price_wrapper_breach_kills():
    base = _ctx()
    base["price"] = {"value": 3670.0}
    assert _kills(gather_evidence(base))
    base["price"] = {"last": 3670.0}
    assert _kills(gather_evidence(base))


@pytest.mark.parametrize("zone", [
    {"zone": {"bottom": 3688.0, "top": 3692.0}},
    {"bounds": {"bottom": 3688.0, "top": 3692.0}},
    {"range": [3688.0, 3692.0]},
    {"band": [3688.0, 3692.0]},
    {"zone_bottom": 3688.0, "zone_top": 3692.0},
])
def test_nested_zone_wrapper_read(zone):
    out = gather_evidence(_ctx(price=3685.0, zone=zone))
    level = [e for e in out if e.name == "level_integrity"]
    assert level and level[0].value < 0


def test_namespace_ctx_and_zone_stored_read():
    out = gather_evidence(SimpleNamespace(**_ctx(price=3670.0)))
    assert _kills(out)
    out = gather_evidence(_ctx(
        price=3685.0,
        zone=SimpleNamespace(bottom=3688.0, top=3692.0)))
    level = [e for e in out if e.name == "level_integrity"]
    assert level and level[0].value < 0


def test_lying_namespace_getter_stored_wins():
    class Lying:
        def __init__(self):
            self.__dict__.update(_ctx(price=3670.0))

        @property
        def price(self):
            return 3690.0

    assert _kills(gather_evidence(Lying()))


def test_producer_mutating_nested_wrapper_caller_safe():
    setup = {"invalidation": 3680.0}
    zone = {"bounds": {"bottom": 3688.0, "top": 3692.0}}

    def vandal(c):
        try:
            c["setup"]["invalidation"] = 3000.0
            c["zone"]["bounds"]["bottom"] = 3000.0
        except Exception:  # noqa: BLE001,S110
            pass
        c["price"] = 9999.0
        return Evidence("session", 0.0)

    V.register_producer(vandal)
    try:
        out = gather_evidence(_ctx(
            price=3685.0, setup=setup, zone=zone))
        level = [e for e in out
                 if e.name == "level_integrity"]
        assert level and level[0].value < 0
        assert setup == {"invalidation": 3680.0}
        assert zone == {"bounds": {"bottom": 3688.0,
                                    "top": 3692.0}}
    finally:
        V._PRODUCERS.remove(vandal)


# ---------------------------------------------------------- huge int / unit / epsilon
@pytest.mark.parametrize("extra", [
    {"price": 10 ** 400}, {"price": -10 ** 400},
    {"invalidation": 10 ** 400}, {"target": 10 ** 400},
    {"level": 10 ** 400}, {"atr": 10 ** 400},
    {"direction": 10 ** 400},
    {"zone": (10 ** 400, 10 ** 401)},
])
def test_huge_int_geometry_incoherent_not_abstain(extra):
    assert _kills(gather_evidence(_ctx(**extra)))


@pytest.mark.parametrize("extra", [
    {"price": "3670 USD"}, {"price": "$3670"},
    {"price": "3670.0 dollars"},
    {"invalidation": "3700 USD"},
    {"target": "3600 pts"},
])
def test_unit_dress_breach_or_incoherence_kills(extra):
    base = _ctx(price=3685.0)
    base.update(extra)
    assert _kills(gather_evidence(base))


def test_unit_dress_zone_far_edge_read():
    out = gather_evidence(_ctx(
        price=3685.0,
        zone={"bottom": "3688 USD", "top": "3692 USD"}))
    level = [e for e in out if e.name == "level_integrity"]
    assert level and level[0].value < 0


def test_epsilon_breach_hair_kills():
    assert _kills(gather_evidence(
        _ctx(price=3680.0 - 1e-9)))
    # Exactly at invalidation is not through it.
    assert not _kills(gather_evidence(_ctx(price=3680.0)))


# ---------------------------------------------------------- restore synonyms
@pytest.mark.parametrize("rec", [
    {"log_odds": 3.0, "still_valid": False},
    {"log_odds": 3.0, "is_valid": False},
    {"log_odds": 3.0, "validity": "dead"},
    {"log_odds": 3.0, "expired_at": 123},
    {"log_odds": 3.0, "invalidation_breached": True},
    {"log_odds": 3.0, "breached": True},
    {"log_odds": 3.0, "setup": {"alive": False}},
    {"log_odds": 3.0, "state": {"alive": False}},
    {"log_odds": 3.0, "verdict": {"alive": False}},
    {"log_odds": 3.0, "alive": {"value": False}},
    {"log_odds": 3.0, "setup": {"still_valid": False}},
])
def test_restore_plain_and_nested_dead(rec):
    assert not ValidityState.from_dict(rec).alive


# ---------------------------------------------------------- evidence containers
@pytest.mark.parametrize("evidence", [
    {"structure": KILL},
    [[KILL]],
    ([KILL],),
    [{KILL}],
    {"extra": [KILL]},
])
def test_nested_dict_evidence_dissent_not_hidden(evidence):
    assert not rejudge(ValidityState(prior=0.9), evidence,
                       EvidenceWeights()).alive


def test_extra_dict_dissent_not_hidden():
    out = gather_evidence(_ctx(extra={"structure": KILL}))
    assert _kills(out)


# ---------------------------------------------------------- validator
@pytest.mark.parametrize("kind", [
    "momentum_entry", "chase_entry", "immediate_entry",
    "now_entry", {"kind": "breakout"},
    {"setup_kind": "breakout"},
])
def test_aggressive_plain_kind_never_rest_limit(kind):
    assert choose_entry_type(kind, STRONG) is \
        EntryType.MARKET_ON_CONFIRM


@pytest.mark.parametrize("kind", [
    "pullback_entry", "retest_entry", "limit_entry",
    "zone_entry", "patient_entry",
])
def test_patient_plain_kind_rest_limit(kind):
    assert choose_entry_type(kind, WEAK) is \
        EntryType.LIMIT_AT_ZONE


def test_validator_direction_plain_synonyms():
    frame = pd.DataFrame({
        "open": [3690.0], "high": [3692.0],
        "low": [3688.0], "close": [3691.0]})
    assert confirm_at_poi(frame, "long", 3688.0,
                          3692.0).confirmed
    assert confirm_at_poi(frame, "buy", 3688.0,
                          3692.0).confirmed
    assert _kills(gather_evidence(
        _ctx(direction="long", price=3670.0)))


def test_validator_huge_direction_bounded_error():
    frame = pd.DataFrame({
        "open": [3690.0], "high": [3692.0],
        "low": [3688.0], "close": [3691.0]})
    with pytest.raises(ValueError) as exc:
        confirm_at_poi(frame, 10 ** 400, 3688.0, 3692.0)
    assert len(str(exc.value)) < 200


@pytest.mark.parametrize("cols", [
    {"opening": [3690.0], "highest": [3692.0],
     "lowest": [3688.0], "closing": [3691.0]},
    {"open_price": [3690.0], "high_price": [3692.0],
     "low_price": [3688.0], "close_price": [3691.0]},
])
def test_frame_plain_column_synonyms(cols):
    assert confirm_at_poi(pd.DataFrame(cols), 1, 3688.0,
                          3692.0).confirmed


def test_validator_unit_poi_never_confirms():
    frame = pd.DataFrame({
        "open": [3690.0], "high": [3692.0],
        "low": [3688.0], "close": [3691.0]})
    assert not confirm_at_poi(
        frame, 1, "3688 USD", "3692 USD").confirmed
    assert not confirm_at_poi(
        frame, 1, {"bottom": 3688.0}, 3692.0).confirmed


# ---------------------------------------------------------- exit vocabulary / journal
@pytest.mark.parametrize("reason,expected", [
    ("take_profit_hit", "tp3"),
    ("profit_target_hit", "tp3"),
    ("invalidation_level_hit", "invalidation"),
    ("breached_invalidation", "invalidation"),
    ("setup_invalidated", "invalidation"),
    ("closed_at_stop", "sl"),
    ("closed_at_target", "tp3"),
    ("expired_setup", "time_stop"),
    ("setup_expired", "time_stop"),
    ("validity_expired", "time_stop"),
    ("stop_loss_level_hit", "sl"),
    ("target_price_hit", "tp3"),
])
def test_exit_plain_synonyms(reason, expected):
    assert normalize_exit_reason(reason) == expected


def test_journal_nested_setup_incoherent_refused():
    entry = build_journal_entry(
        {"setup": {"direction": 1,
                   "entry": {"price": 3690.0,
                             "stop": 3700.0,
                             "target": 3600.0}}},
        reason="sl", realized=-1.0, exit_price=3680.0)
    assert entry["realized_r"] is None


def test_journal_still_valid_false_win_refused():
    entry = build_journal_entry(
        {"direction": 1, "still_valid": False,
         "entry": {"price": 3690.0, "stop": 3680.0,
                   "target": 3720.0}},
        reason="tp1", realized=1.5, exit_price=3705.0)
    assert entry["realized_r"] is None


@pytest.mark.parametrize("exit_price", [
    10 ** 400, "3680 USD", {"price": 3680.0},
])
def test_journal_unreadable_exit_price_refused(exit_price):
    entry = build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3690.0, "stop": 3680.0,
                   "target": 3720.0}},
        reason="sl", realized=-1.0, exit_price=exit_price)
    assert entry["realized_r"] is None
    assert entry["exit_price"] is None


def test_realized_huge_int_bounded_error():
    with pytest.raises(ValueError) as exc:
        realized_r([{"fraction": 0.5, "r": 10 ** 400}], 1.0)
    assert len(str(exc.value)) < 300


def test_partial_unit_and_nested_never_mint_r():
    assert partial_r(entry_price="3690 USD", stop=3680.0,
                     direction=1, exit_price=3705.0) == 0.0
    assert partial_r(entry_price=3690.0, stop=3680.0,
                     direction=1,
                     exit_price={"price": 3705.0}) == 0.0
    assert partial_r(entry_price=3690.0, stop=3680.0,
                     direction=1, exit_price=3705.0) == \
        pytest.approx(1.5)


# ---------------------------------------------------------- secrets synonyms
SECRET_TEXTS = [
    "passphrase is hunter2secret",
    "private_key is abcdef1234567890",
    "seed_phrase is abcdef1234567890",
    "mnemonic is abcdef1234567890",
    "access_key=abcdef1234567890",
    "otp is 123456",
    "pin is 1234",
    "account_number=123456789",
]


@pytest.mark.parametrize("text", SECRET_TEXTS)
def test_secret_synonyms_never_journal(text):
    secret = text.split()[-1].split("=")[-1]
    ev = Evidence("structure", -1.0, text, force=-4.0)
    assert secret not in ev.detail
    assert normalize_exit_reason(text) == "unknown"
    entry = build_journal_entry(
        {"direction": 1, "regime": text,
         "narrative": [text],
         "entry": {"price": 3690.0, "stop": 3680.0,
                   "target": 3720.0, "note": text}},
        reason="sl", realized=-1.0, exit_price=3680.0)
    assert secret not in str(entry)
    conf = POIConfirmation(
        True, "rejection", text, detail=text,
        shapes=["rejection"], bar_indices={"rejection": text})
    assert secret not in conf.detail


def test_pin_bar_detail_not_redacted():
    ev = Evidence("structure", 0.5, "pin_bar confirmed")
    assert "pin_bar" in ev.detail


# ---------------------------------------------------------- composed / honest
def test_honest_valid_setup_still_passes_geo11():
    out = gather_evidence(_ctx(
        bid=3689.8, ask=3690.2,
        zone={"bottom": 3688.0, "top": 3692.0},
        still_valid=True, expiry=0))
    assert not _kills(out)
    assert rejudge(ValidityState(prior=0.9), out,
                   EvidenceWeights()).alive
    entry = build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3690.0, "stop": 3680.0,
                   "target": 3720.0}},
        reason="take_profit_hit", realized=1.5,
        exit_price=3705.0)
    assert entry["exit_reason"] == "tp3"
    assert entry["realized_r"] == pytest.approx(1.5)


def test_composed_nested_breach_dies_journals_geo11():
    out = gather_evidence(_ctx(
        price=3685.0,
        setup={"invalidation_level": 3700.0},
        extra={"structure": KILL}))
    assert not rejudge(ValidityState(prior=0.9), out,
                       EvidenceWeights()).alive
    entry = build_journal_entry(
        {"direction": 1, "still_valid": False,
         "entry": {"price": 3690.0, "stop": 3680.0,
                   "target": 3720.0}},
        reason="invalidation_level_hit", realized=-1.0,
        exit_price=3680.0)
    assert entry["exit_reason"] == "invalidation"
    assert entry["realized_r"] is None
