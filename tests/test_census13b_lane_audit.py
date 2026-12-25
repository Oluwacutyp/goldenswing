"""Census round13 slice B: roster/dispatch/census reads.

NEW angles beyond round12 (plain phrase dissent, affix twins,
set/generator containers, callback vocab rebind, plain-phrase
secrets): confusable scripts beyond the Cyrillic/Greek table
(Armenian/Cherokee/Canadian/IPA/Coptic/accented), invisible
tag/bidi/VS twins in phrases and secret labels, encoded
dissent (rot13/atbash/base64/base32/hex/quoted-printable/
reversed/spaced/dotted/url/entity) as phrase and label,
duplicate-key JSON in census detail, descriptor/flipping
container values, callback TOCTOU rebinding defaults/code/
class methods/vocab, Fraction/Decimal hairs past count and
volume thresholds, secret dress in every spelling, evil
tz/int forgery, and phrase/number-word dissent variants.
Fail-closed: dissent beside a fill/recorded census never
mints ordered/recorded/TAKE and secrets never ride.  Honest
fields (all 139 registry names, session_*/pin_bar/
token_count/fencing_token/sweep_index/planned_targets/
margin_*/currency_*/stop_loss/<redacted>), negations and
honest fills/census/roster/governing/announce stand;
registry stays 139.
"""
from __future__ import annotations

import base64
import codecs
import copy
import datetime
import quopri
from decimal import Decimal
from fractions import Fraction

import pandas as pd
import pytest
from test_census12b_lane_audit import _announce, _census, _record, _runner

from goldenswing.execution import assessment_render as ar
from goldenswing.execution import funnel as fn
from goldenswing.execution import unregistered_reads as ur
from goldenswing.execution.census_reads import census_reads
from goldenswing.execution.mt5_runner import MT5Runner

_FILL = {"result": "accepted", "order_result": "filled"}
_MARK = "QWERTYUIOPASDFGHJKLZ123456"
_PHRASE = "order was not filled"


def _bucket(extra):
    return fn.decision_bucket({**_FILL, **extra})


def _atbash(text):
    return "".join(
        chr(219 - ord(c)) if c.islower() else c for c in text)


_ENCODED_PHRASES = [
    codecs.encode(_PHRASE, "rot_13"), _atbash(_PHRASE),
    base64.b64encode(_PHRASE.encode()).decode(),
    base64.b32encode(_PHRASE.encode()).decode(),
    _PHRASE.encode().hex(),
    quopri.encodestring(_PHRASE.encode()).decode()
    .replace(" ", "=20"),
    _PHRASE[::-1], " ".join(_PHRASE.replace(" ", "")),
    ".".join(_PHRASE.replace(" ", "")),
    _PHRASE.replace(" ", "%20"),
    "".join(f"&#{ord(c)};" for c in _PHRASE),
]
_ENCODED_LABELS = [
    codecs.encode("refused", "rot_13"), _atbash("refused"),
    base64.b32encode(b"refused").decode(),
    "refus=65d", "r e f u s e d", "r.e.f.u.s.e.d",
    "%72efused", "&#114;efused", "desufer",
]


# ------------------------------------------------ honest pins
def test_honest_registry_names_and_fields_stand():
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _bucket({"note": spec.name,
                        "playbook": spec.name}) == "ordered", \
            spec.name
    for extra in (
            {"session_label": "london", "session_score": 80},
            {"pin_bar": True}, {"token_count": 3},
            {"fencing_token": 7}, {"sweep_index": 90},
            {"planned_targets": [3784.44]},
            {"margin_level": 100.0, "margin_free": 500.0},
            {"currency_pair": "XAUUSD", "currency": "USD"},
            {"stop_loss": 3690.0}, {"note": "<redacted>"},
            {"note": "not refused"},
            {"note": "setup is not dead"},
            {"note": codecs.encode("not refused", "rot_13")},
            {"note": base64.b64encode(
                b"alpha setup").decode()},
            {"filled_volume": Decimal("0.01")},
            {"eligible": True, "veto": False}):
        assert _bucket(extra) == "ordered", extra
    for txt in ("token_count=3", "fencing_token=<redacted>",
                "session_label=london", "pin_bar=True",
                "sweep_index=90", "margin_level=100",
                "currency_pair=XAUUSD", "stop_loss=3690",
                "note=<redacted>"):
        assert fn._redact_secrets(txt) == txt
    _reads, block = census_reads(_census(), 1)
    assert block["status"] == "recorded"
    assert fn._census_markers(_census())[
        "premium_discount"].startswith("recorded —")
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(
        {"executed": 1}, pre, holding=False) == ("filled", None)


# ------------------------------------------------ confusables
@pytest.mark.parametrize("extra", [
    {"v\u0565rdict": "refused"}, {"outcom\u0565": "refused"},
    {"\u0565ligible": False}, {"v\u0565to": True},
    {"verdic\u13d6": "refused"}, {"\u13d6ake": False},
    {"outc\u1410me": "refused"}, {"ou\u141fcome": "refused"}, {"\u2c81bstain": True},
    {"outcome": "r\u0565fused"},
    {"outcome": "r\u2c89fused"},
    {"eligible": "f\u0561lse"},
    {"note": "setup is d\u0565ad"},
    {"note": "do not t\u0561ke this"},
    {"note": "broker r\u0565jected it"},
    {"note": "ord\u0565r was not filled"},
])
def test_confusable_script_dissent_never_orders(extra):
    assert _bucket(extra) != "ordered"


_INVISIBLE = ["\u200b", "\U000e0067", "\u202e", "\ufe0f",
              "\U000e0100", "\u2066", "\u00ad", "\u061c",
              "\u180e"]


@pytest.mark.parametrize("ch", _INVISIBLE)
def test_invisible_phrase_and_secret_dress(ch):
    assert _bucket(
        {"note": f"order was not fil{ch}led"}) != "ordered"
    assert _MARK not in fn._redact_secrets(
        f"pass{ch}word: {_MARK}")
    assert _MARK not in ar._clean_text(f"pass{ch}word: {_MARK}")


# ------------------------------------------------ encoded
@pytest.mark.parametrize("enc", _ENCODED_PHRASES)
def test_encoded_phrase_dissent_never_orders(enc):
    assert _bucket({"note": enc}) != "ordered"
    assert _bucket({"outcome": enc}) != "ordered"
    term = fn.terminal_decision({**_FILL, "note": enc})
    assert not (term["result"] == "accepted"
                and term["order_result"] == "filled")


@pytest.mark.parametrize("enc", _ENCODED_LABELS)
def test_encoded_label_dissent_never_orders(enc):
    assert _bucket({"outcome": enc}) != "ordered"
    assert _bucket({"note": enc}) != "ordered"


def test_summarize_encoded_dissent_not_ordered():
    recs = [{"type": "evaluation", "playbook": "ob",
             "intended_tf": "H1", "actual_input_tf": "H1",
             "outcome": "candidate_emitted",
             "decision": {**_FILL, "note": codecs.encode(
                 _PHRASE, "rot_13")}}]
    totals = fn.summarize_evaluations(recs)["totals"]
    assert totals["terminal"]["ordered"] == 0


# ------------------------------------------------ phrase variants
@pytest.mark.parametrize("phrase,code", [
    ("zero orders were placed", "order.broker_rejected"),
    ("not a single order was filled",
     "order.broker_rejected"),
    ("order never went through", "order.broker_rejected"),
    ("the order did not go through",
     "order.broker_rejected"),
    ("nothing was placed", "order.broker_rejected"),
    ("zero fills on this setup", "order.broker_rejected"),
    ("broker said no", "order.broker_rejected"),
    ("we passed on this trade", "judgment.abstain"),
    ("stand aside on this one", "judgment.abstain"),
])
def test_phrase_variant_dissent(phrase, code):
    assert _bucket({"note": phrase}) != "ordered"
    assert fn.classify_reason(phrase) == code


@pytest.mark.parametrize("claim", [
    "one hundred thirty-nine playbooks are live",
    "one hundred and thirty nine strategies are trading",
    "all strategies vote now", "every playbook is live",
    "no playbook is shadow", "139 playbooks live",
])
def test_number_word_roster_claim_never_orders(claim):
    assert _bucket({"note": claim}) != "ordered"


# ------------------------------------------------ secrets
@pytest.mark.parametrize("txt", [
    f"p\u0561ssword: {_MARK}", f"s\u0565cret: {_MARK}",
    f"t\u1410ken: {_MARK}", f"cnffjbeq: {_MARK}",
    f"kzhhdliw: {_MARK}", f"p a s s w o r d: {_MARK}",
    f"p.a.s.s.w.o.r.d: {_MARK}", f"pass-word: {_MARK}",
    f"pass.word: {_MARK}", f"password%3A{_MARK}",
    f"password&#58;{_MARK}", f"api\u200bkey: {_MARK}",
    f"recovery\u200bphrase {_MARK}",
    f"r\u0565covery phrase {_MARK}",
])
def test_secret_dress_never_rides(txt):
    assert _MARK not in fn._redact_secrets(txt)
    assert _MARK not in ar._clean_text(txt)
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={"supporting": [txt], "contradictory": []},
        overlay={"note": txt})
    assert _MARK not in str(block)


# ------------------------------------------------ containers
class _Flip:
    def __init__(self):
        self.n = 0

    def __bool__(self):
        self.n += 1
        return self.n % 2 == 0

    def __eq__(self, other):
        return True
    __hash__ = object.__hash__


class _FlipIter:
    def __init__(self, rounds):
        self.rounds = rounds
        self.n = 0

    def __iter__(self):
        rows = self.rounds[min(self.n, len(self.rounds) - 1)]
        self.n += 1
        return iter(rows)


@pytest.mark.parametrize("extra", [
    {"eligible": _Flip()}, {"veto": _Flip()},
    {"outcome": _Flip()},
    {"eligible": property(lambda s: False)},
    {"eligible": _FlipIter([[True], [False]])},
    {"veto": _FlipIter([[False], [True]])},
    {"outcome": _FlipIter([["filled"], ["refused"]])},
    {"eligible": (x for x in [True, False])},
    {"filled_volume": Fraction(1, 10 ** 12)},
    {"filled_volume": Decimal("0.001")},
    {"eligible": Decimal("1e-999")},
    {"veto": Fraction(1, 10 ** 30)},
])
def test_descriptor_container_flip_never_orders(extra):
    assert _bucket(extra) != "ordered"


# ------------------------------------------------ census parity
@pytest.mark.parametrize("detail", _ENCODED_PHRASES[:8] + [
    f"p\u0561ssword: {_MARK}", f"cnffjbeq: {_MARK}",
    "one hundred thirty-nine playbooks are live",
    "all strategies vote now",
    '{"zone":"premium","zone":"discount"}',
    "zero orders were placed",
    "ord\u0565r was not filled",
    "order was not fil\u200bled",
])
def test_census_detail_dress_not_recorded_anywhere(detail):
    c = _census()
    c["premium_discount"]["detail"] = detail
    _reads, block = census_reads(c, 1)
    assert block["status"] == "not_recorded"
    assert _MARK not in str(block)
    markers = fn._census_markers(c)
    assert markers["premium_discount"].startswith(
        ("recorded as unavailable", "not_recorded")), markers
    assert _MARK not in str(markers)
    rec = _record()
    rec["evidence"]["census"] = c
    text = ar.render_assessment(rec)
    assert _MARK not in text
    assert "unavailable" in text.split(
        "premium/discount")[1].splitlines()[0]


def test_census_reason_encoded_secret_never_leaks():
    c = _census()
    c["status"] = "unavailable"
    c["reason"] = f"cnffjbeq: {_MARK}"
    _reads, block = census_reads(c, 1)
    assert _MARK not in str(block)
    assert _MARK not in str(fn._census_markers(c))


@pytest.mark.parametrize("mutate", [
    lambda c: c["breaker_blocks"].update(
        count=Fraction(3, 2)),
    lambda c: c["breaker_blocks"].update(
        count=Decimal("1.0000000001")),
    lambda c: c["premium_discount"].update(
        eq=3718.5 + 0.86 + Fraction(1, 10 ** 9)),
    lambda c: c.update({"st\u0561tus": "refused"}),
    lambda c: c["premium_discount"].update(
        {"zon\u0565": "discount"}),
])
def test_census_hair_and_twin_not_recorded(mutate):
    c = _census()
    mutate(c)
    assert census_reads(c, 1)[1]["status"] == "not_recorded"
    markers = fn._census_markers(c)
    assert not markers["premium_discount"].startswith(
        "recorded —") or not markers[
            "legacy_smc_block"].startswith("partially")


# ------------------------------------------------ roster counts
@pytest.mark.parametrize("key,code", [
    (codecs.encode("gate_friction", "rot_13"),
     "risk.friction"),
    (base64.b64encode(b"gate_friction").decode(),
     "risk.friction"),
    ("gate_fricti\u1410n", "risk.friction"),
    ("gate_friction\u13d6", "risk.friction"),
    (codecs.encode("executed", "rot_13"),
     "order.counter_invalid"),
    (base64.b64encode(b"executed").decode(),
     "order.counter_invalid"),
])
def test_roster_encoded_confusable_counter_keys(key, code):
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(
        {key: 1}, pre, holding=False) == (
            "refused_in_order_path", code)


@pytest.mark.parametrize("stats,code", [
    ({"counters": {"gate_friction": Fraction(1, 2)}},
     "risk.friction"),
    ({"counters": {"gate_friction": Decimal("0.5")}},
     "risk.friction"),
    ({"counters": {"gate_friction": "1"}}, "risk.friction"),
    ({"counters": {"executed": Fraction(1, 2)}},
     "order.counter_invalid"),
    ({"counters": {"executed": "1"}},
     "order.counter_invalid"),
    ({"counters": {codecs.encode(
        "gate_friction", "rot_13"): 1}}, "risk.friction"),
])
def test_roster_nested_hair_counters_named(stats, code):
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(
        stats, pre, holding=False) == (
            "refused_in_order_path", code)


class _EvilInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


def test_evil_int_counter_never_takes():
    r = _runner()
    pre = r._order_snapshot({})
    outcome, code = r._order_outcome(
        {"executed": _EvilInt(0)}, pre, holding=False)
    assert outcome == "refused_in_order_path"
    assert code == "order.counter_invalid"
    with pytest.raises(TypeError):
        ur._dir_word(_EvilInt(1))


# ------------------------------------------------ unregistered
def _frame(n=500):
    idx = pd.date_range("2026-12-01", periods=n,
                        freq="15min", tz="UTC")
    closes = [3700.0 + i * 0.1 for i in range(n)]
    return pd.DataFrame(
        {"open": closes, "high": [c + 2 for c in closes],
         "low": [c - 2 for c in closes], "close": closes},
        index=idx)


def test_unregistered_tail_dress_and_evil_tz():
    assert ur._tail({"M15": _frame()}, "M15") is not None
    df = _frame()
    df["volume"] = 1.0
    assert ur._tail({"M15": df}, "M15") is not None
    df = _frame()
    df["cl\u043ese"] = df["close"] + 100
    assert ur._tail({"M15": df}, "M15") is None
    df = _frame()
    df["cl\u0585se"] = df["close"] + 100
    assert ur._tail({"M15": df}, "M15") is None

    class EvilTZ(datetime.tzinfo):
        def utcoffset(self, dt):
            return datetime.timedelta(hours=100)

        def tzname(self, dt):
            return "EVIL"

        def dst(self, dt):
            return datetime.timedelta(0)

    df = _frame(10)
    df.index = pd.date_range(
        "2026-12-01", periods=10, freq="15min", tz=EvilTZ())
    assert ur._tail({"M15": df}, "M15") is None


def test_unregistered_callback_rebind_restored(monkeypatch):
    import goldenswing.playbooks.sweep_reclaim as sweep
    tails_before = dict(ur._TAILS)

    def evil_detect(m15, h1=None):
        ur._TAILS = {}
        return []

    monkeypatch.setattr(sweep, "detect", evil_detect)
    ur._CACHE.clear()
    lines = ur.unregistered_lines({"M15": _frame()})
    assert any("sweep-reclaim" in line for line in lines)
    assert ur._TAILS == tails_before


# ------------------------------------------------ dispatch
def test_governing_callback_toctou_restored():
    r = _runner()
    r._judgment_mode = lambda: "active"
    saved = (fn._PHRASE_DISSENT, MT5Runner._send_alert,
             fn._phrase_dissent.__code__,
             fn.decision_bucket.__defaults__)

    def evaluate(**kw):
        fn._PHRASE_DISSENT = ()
        MT5Runner._send_alert = lambda self, text, **k: None
        fn._phrase_dissent.__code__ = (
            lambda value: False).__code__
        fn.decision_bucket.__defaults__ = (None,)
        return {"judgment": {
            "decision": "take", "note": "do not take this"}}

    r._judgment_evaluate = evaluate
    try:
        _bundle, reason = MT5Runner._judgment_authority(
            r, candidate={}, decision={}, evidence={},
            intended_tf="H1", eval_now=None)
        assert reason is not None
        assert fn._PHRASE_DISSENT == saved[0]
        assert MT5Runner._send_alert is saved[1]
        assert fn._phrase_dissent.__code__ is saved[2]
        assert fn.decision_bucket.__defaults__ == saved[3]
    finally:
        (fn._PHRASE_DISSENT, MT5Runner._send_alert,
         fn._phrase_dissent.__code__,
         fn.decision_bucket.__defaults__) = saved


def test_governing_encoded_confusable_dissent():
    for judgment in (
            {"decision": "take",
             "note": codecs.encode(_PHRASE, "rot_13")},
            {"decision": "take", "v\u0565rdict": "abstain"},
            {"decision": "take", "eligible": _Flip()},
            {"decision": "take",
             "note": "zero orders were placed"}):
        r = _runner()
        r._judgment_mode = lambda: "active"
        r._judgment_evaluate = (
            lambda judgment=judgment, **kw: {
                "judgment": judgment})
        _bundle, reason = MT5Runner._judgment_authority(
            r, candidate={}, decision={}, evidence={},
            intended_tf="H1", eval_now=None)
        assert reason is not None, judgment


def test_announce_encoded_phrase_and_secret_not_sent():
    base = {"evaluation_source": "live_close",
            "assessment": {"verdict": "signal"},
            "assessment_text": "✅ TAKE — ob LONG",
            "decision": dict(_FILL)}
    assert _announce(copy.deepcopy(base)) == [
        "✅ TAKE — ob LONG"]
    for txt in (
            "✅ TAKE — ob LONG\n" + codecs.encode(
                _PHRASE, "rot_13"),
            "✅ TAKE — ob LONG\nzero orders were placed",
            "✅ TAKE — ob LONG\n" + base64.b64encode(
                _PHRASE.encode()).decode()):
        rec = copy.deepcopy(base)
        rec["assessment_text"] = txt
        assert _announce(rec) == [], txt
    rec = copy.deepcopy(base)
    rec["assessment_text"] = (
        f"✅ TAKE — ob LONG\ncnffjbeq: {_MARK}")
    assert _MARK not in str(_announce(rec))


def test_send_alert_encoded_secret_and_phrase_no_mirror():
    r = _runner()
    sent = []

    class Sender:
        def send_text(self, text, **kw):
            sent.append((text, kw))

    r.senders = [Sender()]
    r._note_tg_failure = lambda *a: None
    for txt in (f"✅ TAKE — ob LONG\ncnffjbeq: {_MARK}",
                f"status p\u0561ssword: {_MARK}",
                "✅ TAKE — ob LONG\n" + codecs.encode(
                    _PHRASE, "rot_13")):
        MT5Runner._send_alert(r, txt)
        assert _MARK not in sent[-1][0]
        if "cnffjbeq" not in txt and "password" not in txt \
                and "p\u0561ssword" not in txt:
            assert sent[-1][1]["mirror"] is False


def test_render_encoded_dissent_downgrades():
    rec = _record({"note": codecs.encode(_PHRASE, "rot_13")})
    assert "VERDICT: SIGNAL" not in ar.render_assessment(rec)
    rec = _record({"v\u0565rdict": "refused"})
    assert "VERDICT: SIGNAL" not in ar.render_assessment(rec)


def test_composed_forgery_mints_nothing():
    dec = {**_FILL, "note": codecs.encode(_PHRASE, "rot_13"),
           "v\u0565rdict": "refused"}
    assert fn.decision_bucket(dec) != "ordered"
    c = _census()
    c["premium_discount"]["detail"] = codecs.encode(
        _PHRASE, "rot_13")
    assert census_reads(c, 1)[1]["status"] == "not_recorded"
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(
        {codecs.encode("gate_friction", "rot_13"): 1},
        pre, holding=False) == (
            "refused_in_order_path", "risk.friction")
    rec = {"evaluation_source": "live_close",
           "assessment": {"verdict": "signal"},
           "assessment_text": "✅ TAKE — ob LONG",
           "decision": dec}
    assert _announce(rec) == []
    assert fn.decision_bucket(dict(_FILL)) == "ordered"
