"""Geo10c degenerate audit: validity / validator / exit.

Round9 closed leet/encoded single-layer spellings.  This
round attacks compound / synonym / plural / reversed /
small-caps / double-encoded vocabulary, synonym alive/dead
verdicts, callback TOCTOU flipping zone/evidence/exit price
and module constants mid-judge, Decimal/Fraction hair
boundaries, generator/set truncation hiding dissent or
partials, compound secret dress, foreign-scale zone/exit
and restore shapes the writer cannot produce (version
chain, seq gaps).  Validity by conviction, never clock:
age weight exactly 0 however the clock is named.  Honest
controls must keep passing / dying exactly as before.
"""
import base64
import codecs
from decimal import Decimal
from fractions import Fraction

import pandas as pd
import pytest

from goldenswing.entry import validator as VA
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
from goldenswing.live import exit as EX
from goldenswing.live.exit import (
    build_journal_entry,
    normalize_exit_reason,
    partial_r,
    realized_r,
)

STRONG = CandleValidation(True, "rejection_wick", 0.9)
WEAK = CandleValidation(True, "rejection_wick", 0.4)


def _ctx(**kw):
    base = {"direction": 1, "level": 3690.0,
            "invalidation": 3680.0, "target": 3720.0,
            "price": 3690.0, "atr": 5.0}
    base.update(kw)
    return base


def _b64(text):
    return base64.b64encode(text.encode()).decode()


# ---------------------------------------------------------- clock vocabulary
@pytest.mark.parametrize("name", [
    "age_seconds", "stale_after", "wait_duration",
    "holding_duration", "pending_duration", "resting_duration",
    "lifespan", "life_span", "shelf_life", "ageing",
    "lifetimes", "durations", "expiries", "timeouts",
    "freshness", "recency", "latency", "dwell_time",
    "time_alive", "survival_time", "oldness", "seconds_old",
    "bars_old", "clock", "timer", "deadline", "valid_until",
    "time_limit", "resting_seconds", "ega", "elats",
    "ega_sdnoces", "ᴀɢᴇ", "ꜱᴛᴀʟᴇ",
    _b64(_b64("age")), _b64(_b64("stale")), "%2561ge",
    "%2559%2557%2564%256c", b"age".hex().encode().hex(),
    codecs.encode(_b64("age"), "rot_13"),
])
def test_compound_synonym_clock_never_argues(name):
    ev = Evidence(name, -1.0, force=-4.0)
    assert ev.name == "age"
    assert ev.value == 0.0 and ev.force == 0.0
    assert EvidenceWeights().weight(name) == 0.0


@pytest.mark.parametrize("name", [
    "erutcurts", "structures", "ꜱᴛʀᴜᴄᴛᴜʀᴇ",
    _b64(_b64("structure")), "%2573tructure",
])
def test_respelled_producer_is_same_voice_not_second(name):
    assert Evidence(name, 1.0).name == "structure"
    one = rejudge(ValidityState(), [Evidence("structure", 1.0)],
                  EvidenceWeights())
    two = rejudge(
        ValidityState(),
        [Evidence("structure", 1.0), Evidence(name, 1.0)],
        EvidenceWeights())
    assert two.conviction == pytest.approx(one.conviction)


def test_honest_names_unchanged_geo10():
    assert Evidence("leverage", 0.5).name == "leverage"
    assert Evidence("qm_m5_bos", 0.5).name == "qm_m5_bos"
    assert Evidence("scenario_probability", 0.5).name == \
        "scenario_probability"
    assert Evidence("structure", -1.0, force=-4.0).force == -4.0


# ---------------------------------------------------------- restore verdicts
@pytest.mark.parametrize("rec", [
    {"log_odds": 3.0, "alive": "deceased"},
    {"log_odds": 3.0, "alive": "expired"},
    {"log_odds": 3.0, "alive": "invalid"},
    {"log_odds": 3.0, "alive": "terminated"},
    {"log_odds": 3.0, "alive": "cancelled"},
    {"log_odds": 3.0, "alive": "void"},
    {"log_odds": 3.0, "alive": "not_alive"},
    {"log_odds": 3.0, "alive": "no_longer_valid"},
    {"log_odds": 3.0, "alive": "ꜰᴀʟꜱᴇ"},
    {"log_odds": 3.0, "alive": _b64(_b64("false"))},
    {"log_odds": 3.0, "status": "dead"},
    {"log_odds": 3.0, "state": "killed"},
    {"log_odds": 3.0, "verdict": "dead"},
    {"log_odds": 3.0, "valid": False},
    {"log_odds": 3.0, "is_alive": False},
    {"log_odds": 3.0, "living": False},
    {"log_odds": 3.0, "active": False},
    {"log_odds": 3.0, "dead": True},
    {"log_odds": 3.0, "killed": True},
    {"log_odds": 3.0, "expired": True},
    # Shapes the writer cannot produce: version chain / seq.
    {"log_odds": 3.0, "version": 999},
    {"log_odds": 3.0, "schema_version": 2},
    {"log_odds": 3.0, "seq": 5, "prev_seq": 2},
    {"log_odds": 3.0, "sequence": 5},
    {"log_odds": 3.0, "prev_conviction": 0.1},
    {"log_odds": 3.0, "history": [{"conviction": 0.1}]},
    # Conviction/log-odds pair no writer emits.
    {"log_odds": 3.0, "conviction": 0.6},
])
def test_restore_synonym_dead_and_unwritable_shapes(rec):
    assert not ValidityState.from_dict(rec).alive


def test_restore_honest_round_trip_geo10():
    state = ValidityState(prior=0.7)
    assert ValidityState.from_dict(state.to_dict()).alive
    assert ValidityState.from_dict(
        {"log_odds": "3"}).conviction == pytest.approx(0.6)
    assert ValidityState.from_dict(
        {"prior": 0.6, "log_odds": 0.4055,
         "conviction": 0.6, "alive": True}).alive


def test_restore_hair_boundaries_exact():
    # Exact conviction a hair below the kill floor is dead,
    # even though float() rounds it onto the floor.
    assert not ValidityState.from_dict({
        "log_odds": 3.0,
        "conviction": Decimal("0.34999999999999999999")}).alive
    assert not ValidityState.from_dict({
        "log_odds": 3.0,
        "conviction": Fraction(34999999999999999999,
                               10 ** 20)}).alive
    # Dress log-odds a hair below the kill logit is dead.
    assert not ValidityState.from_dict({
        "log_odds": Decimal("-0.61903920840622350001")}).alive


def test_evidence_decimal_fraction_kill_dress():
    ev = Evidence("structure", Decimal(-1), force=Decimal(-4))
    assert ev.value == -1.0 and ev.force == -4.0
    ev = Evidence("structure", Fraction(-1), force=Fraction(-4))
    assert ev.value == -1.0 and ev.force == -4.0
    # Support dress stays junk (geo6c pin).
    assert Evidence("structure", Fraction(1, 2)).value == 0.0


# ---------------------------------------------------------- ctx synonyms
@pytest.mark.parametrize("extra", [
    {"stop_loss": 3700.0}, {"stop": 3700.0}, {"sl": 3700.0},
    {"take_profit": 3600.0}, {"tp": 3600.0},
    {"entry_price": 100.0},
])
def test_ctx_synonym_contradicting_geometry_kills(extra):
    out = gather_evidence(_ctx(**extra))
    assert any(e.force == -4.0 for e in out)


@pytest.mark.parametrize("zone", [
    {"lower": 3688.0, "upper": 3692.0},
    {"floor": 3688.0, "ceiling": 3692.0},
    {"min": 3688.0, "max": 3692.0},
    {"bottoms": 3688.0, "tops": 3692.0},
    {"mottob": 3688.0, "pot": 3692.0},
    {"ʙᴏᴛᴛᴏᴍ": 3688.0, "ᴛᴏᴘ": 3692.0},
    {"zone_bottom": 3688.0, "zone_top": 3692.0},
    {3688.0, 3692.0},
])
def test_zone_synonym_bounds_read(zone):
    out = gather_evidence(_ctx(price=3685.0, zone=zone))
    level = [e for e in out if e.name == "level_integrity"]
    assert level and level[0].value < 0


def test_foreign_scale_price_zone_target_incoherent():
    for extra in ({"price": 36900.0, "current_score": 90,
                   "score_floor": 50},
                  {"target": 37200.0},
                  {"invalidation": 368.0},
                  {"level": None, "zone": (36.88, 36.92)}):
        out = gather_evidence(_ctx(**extra))
        assert any(e.name == "geometry_incoherence"
                   and e.force == -4.0 for e in out), extra


def test_clock_synonym_frame_breach_read():
    for tf, clock in (("H1", "60min"), ("H1", "hourly"),
                      ("H1", "ʜ1"), ("60min", "H1")):
        out = gather_evidence(_ctx(
            entry_tf=tf, frames={clock: {"close": [3670.0]}}))
        assert any(e.name == "invalidation_breach"
                   and e.force == -4.0 for e in out), (tf, clock)


def test_kind_synonym_displacement_read():
    bars = {"open": [3700.0] * 6,
            "close": [3690.0, 3688.0, 3686.0, 3684.0,
                      3682.0, 3680.0],
            "high": [3701.0] * 6, "low": [3679.0] * 6}
    for kind, sign in (("limit_order", 1), ("pending_limit", 1),
                       ("stop_order", -1), ("pending_stop", -1),
                       ("ʟɪᴍɪᴛ", 1), ("pots", -1)):
        out = gather_evidence(_ctx(
            kind=kind, entry_tf="H1", frames={"H1": bars}))
        disp = [e for e in out
                if e.name == "opposing_displacement"]
        assert disp and disp[0].value * sign > 0, kind


# ---------------------------------------------------------- callback TOCTOU
def test_generator_flipping_constants_mid_judge():
    saved = (V._KILL_CONVICTION, V._GAIN, V._POS_MOVE_MAX,
             V._DECAY)

    def gen():
        yield Evidence("structure", -1.0, force=-4.0)
        V._KILL_CONVICTION = 0.0
        V._GAIN = 100.0
        V._POS_MOVE_MAX = 100.0
        V._DECAY = 1.0
        yield Evidence("session", 1.0, force=4.0)

    try:
        verdict = rejudge(ValidityState(prior=0.9), gen(),
                          EvidenceWeights())
        assert not verdict.alive
        assert V._KILL_CONVICTION == saved[0]
        assert not ValidityState(prior=0.1).alive
    finally:
        (V._KILL_CONVICTION, V._GAIN, V._POS_MOVE_MAX,
         V._DECAY) = saved


def test_producer_flipping_constants_and_zone_mid_gather():
    saved = V._KILL_CONVICTION
    zone = {"bottom": 3688.0, "top": 3692.0}

    def vandal(c):
        V._KILL_CONVICTION = 0.0
        c["zone"]["bottom"] = 3000.0
        c["price"] = 9999.0
        return Evidence("session", 0.0)

    V.register_producer(vandal)
    try:
        out = gather_evidence(_ctx(price=3670.0, zone=zone))
        assert any(e.name == "invalidation_breach"
                   and e.force == -4.0 for e in out)
        assert V._KILL_CONVICTION == saved
        assert zone == {"bottom": 3688.0, "top": 3692.0}
        assert not rejudge(ValidityState(prior=0.9), out,
                           EvidenceWeights()).alive
    finally:
        V._PRODUCERS.remove(vandal)
        V._KILL_CONVICTION = saved


def test_learn_generator_flipping_weight_cap():
    weights = EvidenceWeights(weights={"structure": 3.9})

    def gen():
        yield Evidence("structure", 1.0)
        V._WEIGHT_MAX = 100.0
        yield Evidence("session", 1.0)

    try:
        weights.learn(gen(), conviction=0.0,
                      outcome_valid=True, lr=1.0)
        assert weights.weight("structure") <= 4.0
        assert V._WEIGHT_MAX == 4.0
    finally:
        V._WEIGHT_MAX = 4.0


def test_payload_callback_flipping_exit_constants():
    saved_re, saved_al = EX._SECRET_RE, EX._ALIASES_FROZEN

    class Payload:
        def payload(self):
            import re
            EX._SECRET_RE = re.compile(r"nomatchxyz")
            EX._ALIASES_FROZEN = {"sl": "tp3"}
            return {"direction": 1,
                    "regime": "password is hunter2secret",
                    "entry": {"price": 3690.0, "stop": 3680.0,
                              "target": 3720.0}}

    try:
        entry = build_journal_entry(
            Payload(), reason="sl", realized=-1.0,
            exit_price=3680.0)
        assert entry["exit_reason"] == "sl"
        assert "hunter2secret" not in entry["regime"]
        assert normalize_exit_reason("sl") == "sl"
        assert normalize_exit_reason(
            "password=hunter2secret") == "unknown"
    finally:
        EX._SECRET_RE, EX._ALIASES_FROZEN = saved_re, saved_al


def test_frame_callback_flipping_validator_constants():
    saved = VA._SHAPE_PRIORITY

    class EvilFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilFrame

        def __getitem__(self, key):
            VA._SHAPE_PRIORITY = ("bos",)
            return super().__getitem__(key)

    try:
        frame = EvilFrame({
            "open": [3690.0], "high": [3692.0],
            "low": [3688.0], "close": [3691.0]})
        assert confirm_at_poi(frame, 1, 3688.0, 3692.0).confirmed
        assert VA._SHAPE_PRIORITY == saved
    finally:
        VA._SHAPE_PRIORITY = saved


# ---------------------------------------------------------- truncation
def test_evidence_overflow_dissent_not_truncated():
    kill = Evidence("structure", -1.0, force=-4.0)
    items = [Evidence("session", 1.0)] * 10000 + [kill]
    assert not rejudge(ValidityState(prior=0.9), items,
                       EvidenceWeights()).alive

    def gen():
        for _ in range(10000):
            yield Evidence("session", 1.0)
        yield kill

    assert not rejudge(ValidityState(prior=0.9), gen(),
                       EvidenceWeights()).alive
    assert not rejudge(
        ValidityState(prior=0.9),
        {Evidence(f"voice{i}", 1.0) for i in range(10001)}
        | {kill}, EvidenceWeights()).alive


def test_record_and_weights_truncation_not_silent():
    rec = {f"junk{i}": 0 for i in range(1005)}
    rec.update({"log_odds": 3.0, "alive": False})
    assert not ValidityState.from_dict(rec).alive
    wrec = {"weights": {**{f"junk{i}": 1.0
                           for i in range(1005)},
                        "structure": 0.05}}
    assert EvidenceWeights.from_dict(wrec).weight(
        "structure") == pytest.approx(0.05)
    ctx = {f"junk{i}": 0 for i in range(10005)}
    ctx.update(_ctx(price=3670.0))
    out = gather_evidence(ctx)
    assert any(e.force == -4.0 for e in out)


def test_partials_generator_and_set_not_hidden():
    def gen():
        yield {"fraction": 0.5, "r": 1.0}
        yield {"fraction": 0.6, "r": 1.0}

    with pytest.raises(ValueError):
        realized_r(gen(), 1.0)
    entry = build_journal_entry(
        {}, reason="sl", realized=-1.0,
        partials=iter([{"fraction": 0.5, "r": 1.5}]))
    assert entry["partials"] == [{"fraction": 0.5, "r": 1.5}]
    assert entry["realized_r"] == pytest.approx(-1.0)


# ---------------------------------------------------------- validator kinds
@pytest.mark.parametrize("kind", [
    "tuo_kaerb", _b64(_b64("breakout")), "%2562reakout",
    "market_entry", "aggressive_entry", "stop_entry",
])
def test_aggressive_kind_respellings_never_rest_limit(kind):
    assert choose_entry_type(kind, STRONG) is \
        EntryType.MARKET_ON_CONFIRM


@pytest.mark.parametrize("kind", [
    "support_resistance_flip", "order_block_retest",
    "liquidity_sweep_retest",
])
def test_patient_kind_synonyms_rest_limit(kind):
    assert choose_entry_type(kind, WEAK) is \
        EntryType.LIMIT_AT_ZONE


def test_honest_kinds_unchanged_geo10():
    assert choose_entry_type("sr_flip", WEAK) is \
        EntryType.LIMIT_AT_ZONE
    assert choose_entry_type("qm_m5", STRONG) is \
        EntryType.LIMIT_AT_ZONE
    assert choose_entry_type("breakout", STRONG) is \
        EntryType.MARKET_ON_CONFIRM


@pytest.mark.parametrize("cols", [
    {"open_price": [3690.0], "high_price": [3692.0],
     "low_price": [3688.0], "close_price": [3691.0]},
    {"opens": [3690.0], "highs": [3692.0],
     "lows": [3688.0], "closes": [3691.0]},
    {"ᴏᴘᴇɴ": [3690.0], "ʜɪɢʜ": [3692.0],
     "ʟᴏᴡ": [3688.0], "ᴄʟᴏꜱᴇ": [3691.0]},
    {"nepo": [3690.0], "hgih": [3692.0],
     "wol": [3688.0], "esolc": [3691.0]},
])
def test_frame_column_synonyms_read(cols):
    frame = pd.DataFrame(cols)
    assert confirm_at_poi(frame, 1, 3688.0, 3692.0).confirmed


def test_validator_fraction_hair_boundaries():
    hair_below = Fraction(6999999999999999999, 10 ** 19)
    assert choose_entry_type(
        "qm_m5",
        CandleValidation(True, "rejection_wick",
                         hair_below)) is \
        EntryType.MARKET_ON_CONFIRM
    over = Fraction(10000000000000000001, 10 ** 19)
    assert not CandleValidation(
        True, "rejection_wick", over).valid


def test_foreign_poi_band_does_not_confirm():
    closes = [3600.0 + i * 3 for i in range(30)]
    frame = pd.DataFrame({
        "open": [c - 1 for c in closes],
        "high": [c + 2 for c in closes],
        "low": [c - 2 for c in closes], "close": closes})
    assert not confirm_at_poi(frame, 1, 36.88, 36.92).confirmed
    assert confirm_at_poi(frame, 1, 3680.0, 3690.0).confirmed


# ---------------------------------------------------------- exit vocabulary
@pytest.mark.parametrize("reason,expected", [
    ("stop_losses", "sl"), ("take_profits", "tp3"),
    ("loss_stop", "sl"), ("profit_take", "tp3"),
    ("hit_stop_loss", "sl"), ("time_out", "time_stop"),
    ("timed_out", "time_stop"), ("clock_expired", "time_stop"),
    ("horizon_elapsed", "time_stop"),
    ("stopped_out", "sl"), ("stop_out", "sl"),
    ("target_reached", "tp3"), ("profit_taken", "tp3"),
    ("ꜱʟ", "sl"), ("ʟꜱ", "sl"), ("sls", "sl"),
    ("tps", "tp3"), ("manuals", "manual"),
    ("owner_closed", "manual"), ("closed_manually", "manual"),
    ("panic_exit", "panic"), ("emergency_close", "panic"),
    ("scalp_cap_reached", "scalp_cap"),
    ("breakeven_stop_hit", "sl_breakeven"),
    ("be_hit", "sl_breakeven"), ("invalidated", "invalidation"),
    ("thesis_dead", "invalidation"),
    (_b64(_b64("sl")), "sl"), ("%2573l", "sl"),
])
def test_exit_synonym_vocabulary(reason, expected):
    assert normalize_exit_reason(reason) == expected


@pytest.mark.parametrize("reason", [
    "stop_loss_take_profit", "take_profit_stop_loss",
    "sl_and_tp1", "manual_panic",
])
def test_exit_contradicting_compound_unknown(reason):
    assert normalize_exit_reason(reason) == "unknown"


def test_honest_reasons_unchanged_geo10():
    assert normalize_exit_reason("sl") == "sl"
    assert normalize_exit_reason("custom_reason") == \
        "custom_reason"
    assert normalize_exit_reason("sl/tp1") == "unknown"


# ---------------------------------------------------------- secrets
SECRET_TEXTS = [
    "session=abcdef1234567890",
    "cookie: sessionid=abcdef1234567890",
    "Authorization: Basic dXNlcjpwYXNzd29yZA==",
    "password is hunter2secret",
    "api key is abcdef1234567890",
    "my_password_is_hunter2secret",
    "token is abcdef1234567890",
    "secret_key=abcdef1234567890",
    "dXNlcjpwYXNzd29yZA==",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
]


@pytest.mark.parametrize("text", SECRET_TEXTS)
def test_secret_dress_never_journals(text):
    secret = text.split()[-1].rstrip("=").split("=")[-1] \
        .split(":")[-1]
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
    assert not conf.confirmed
    assert secret not in conf.detail


# ---------------------------------------------------------- exit accounting
def test_exit_fraction_hair_boundaries():
    with pytest.raises(ValueError):
        realized_r([{"fraction": Fraction(10 ** 18 + 1,
                                          10 ** 18),
                     "r": 2.0}], -1.0)
    assert partial_r(
        entry_price=3690.0, stop=3680.0, direction=1,
        exit_price=Fraction(18449999999999999999,
                            10 ** 16)) == 0.0
    assert partial_r(entry_price=3690.0, stop=3680.0,
                     direction=1, exit_price=3705.0) == \
        pytest.approx(1.5)


def test_journal_foreign_scale_geometry_refused():
    base = {"direction": 1,
            "entry": {"price": 3690.0, "stop": 3680.0,
                      "target": 3720.0}}
    entry = build_journal_entry(
        base, reason="tp3", realized=2.5, exit_price=36900.0)
    assert entry["realized_r"] is None
    entry = build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3690.0, "stop": 368.0,
                   "target": 37200.0},
         "zone": {"bottom": 36.9, "top": 37.0}},
        reason="sl", realized=-1.0, exit_price=369.0)
    assert entry["realized_r"] is None
    entry = build_journal_entry(
        base, reason="tp1", realized=1.5, exit_price=3705.0)
    assert entry["realized_r"] == pytest.approx(1.5)


def test_journal_side_contradicting_direction_refused():
    entry = build_journal_entry(
        {"direction": -1, "side": "long",
         "entry": {"price": 3690.0, "stop": 3700.0,
                   "target": 3660.0}},
        reason="tp1", realized=1.5, exit_price=3675.0)
    assert entry["realized_r"] is None


# ---------------------------------------------------------- composed
def test_composed_clock_synonym_breach_dies_journals():
    evidence = gather_evidence(_ctx(
        price=3670.0, stop_loss=3700.0,
        zone={"lower": 3688.0, "upper": 3692.0},
        extra=[Evidence("lifespan", 1.0, force=4.0),
               Evidence("erutcurts", 1.0)]))
    verdict = rejudge(ValidityState(prior=0.9), evidence,
                      EvidenceWeights())
    assert not verdict.alive
    entry = build_journal_entry(
        {"direction": 1,
         "entry": {"price": 3690.0, "stop": 3680.0,
                   "target": 3720.0}},
        reason="loss_stop", realized=-1.0, exit_price=3680.0,
        partials=iter([{"fraction": 0.5, "r": 1.5}]))
    assert entry["exit_reason"] == "sl"
    assert entry["realized_r"] == pytest.approx(-1.0)
