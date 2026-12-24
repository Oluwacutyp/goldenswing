"""Order round13 slice A — contract/result, deeper still.

Beyond order12a/exec13a (accented/Armenian/Cherokee twins,
rot13/base32/base64/hex dissent, duplicate-key JSON, descriptor
flipping on retcode/ticket/ok/trade_mode/bid, split-secret
tails, callback vocab clearing): homoglyph/bidi/invisible-tag/
variation-selector/fullwidth/math/circled PHRASE dissent beside
DONE, tag/turned/Georgian/Canadian key twins, quoted-printable/
atbash/reversed/spaced-hex/split-encoded dissent, respelled/
single-quoted/unquoted/equals/yaml duplicate-key claims,
custom-sequence and retcode-key container dissent, nested
dynamic-wrapper dissent, homoglyph/QP/atbash/split-encoded
secret dress and punctuation-joined secret tails, evil
subclass hairs, descriptor flipping on account leverage/
trade_allowed/server, symbol volume/point and tick last, and
callback TOCTOU mutating helper __defaults__, class methods,
pin entries and instance allow_live inside order_send.
Honest pins (sweep_index, planned_targets, session_*, pin_bar,
token_count, fencing_token, margin_*, currency_*, stop_loss,
<redacted>, all 139 registry names) must survive; owner shapes
rehearse through a strict fake.
"""
from __future__ import annotations

import base64
import codecs
import quopri
import re
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

import goldenswing.execution.executor as ex_mod
import goldenswing.execution.mt5 as mt5_mod
from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.mt5 import MT5Executor, safe_order_comment
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

SEC = "S3cr3t" + "Value99"


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


class StrictFake(FakeMT5):
    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
        return super().order_send(request)


def scripted(result, **fake_kw):
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return result(request) if callable(result) else result
    return F(**fake_kw)


def done_ns(**kw):
    d = {"ok": True, "ticket": 7001, "price": 2000.0,
         "volume": 0.01, "retcode": 10009, "message": "done",
         "reason_code": None}
    d.update(kw)
    return NS(**d)


def atbash(text):
    return "".join(
        chr(219 - ord(c)) if "a" <= c <= "z"
        else chr(155 - ord(c)) if "A" <= c <= "Z" else c
        for c in text)


# ------------- homoglyph / bidi / tag / dress phrase dissent
@pytest.mark.parametrize("msg", [
    "order r\u0435jected",          # Cyrillic e
    "n\u043et filled",              # Cyrillic o
    "order r\u0565jected",          # Armenian e
    "fill f\u13aailed",             # Cherokee GO ~ A
    "order rej\u202eected",         # bidi override inside
    "order rej\U000e0065cted",      # invisible tag e
    "order rej\u200bected",         # ZWSP inside
    "order rej\ufe0fected",         # variation selector
    "order rej\u00adected",         # soft hyphen
    "order r\u0259jected",          # turned e / schwa
    "fill fail\u0259d",
    "order rej\u1d07cted",          # small-caps e
    "order \uff52\uff45\uff4a\uff45\uff43\uff54\uff45\uff44",
    ("order \U0001d42b\U0001d41e\U0001d423\U0001d41e"
     "\U0001d41c\U0001d42d\U0001d41e\U0001d41d"),  # math bold
    "order \u24c7\u24ba\u24bf\u24ba\u24b8\u24c9\u24ba\u24b9",
    "r3j3ct3d by broker",           # leet phrase
    "order r\u10d4jected",          # Georgian e
])
def test_dressed_phrase_dissent_unknown(msg):
    r = OrderResult(True, ticket=7001, price=2000.0, volume=0.01,
                    retcode=10009, message=msg)
    assert r.ok is False, msg
    assert r.reason_code == "order.unknown_broker"
    out = normalize_order_result(done_ns(detail=msg))
    assert out.ok is False, msg
    assert out.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("msg", [
    "order f\u0456lled",            # Cyrillic i
    "order \uff50\uff4c\uff41\uff43\uff45\uff44",
    "fill c\u043enfirmed",
])
def test_dressed_phrase_positive_beside_refusal_unknown(msg):
    r = OrderResult(False, retcode=10006, message=msg,
                    reason_code="order.broker_rejected")
    assert r.reason_code == "order.unknown_broker", msg


@pytest.mark.parametrize("extra", [
    {"st\U000e0061te": "rejected"},     # tag a
    {"st\u0250te": "rejected"},         # turned a
    {"st\u10d0te": "rejected"},         # Georgian a
    {"st\u1401te": "rejected"},         # Canadian pa ~ a
    {"\u13cd\u13d4\u13aa\u13d4\u13a1": "rejected"},  # Cherokee
    {"\u10e1\u10e2\u10d0\u10e2\u10d4": "rejected"},  # Georgian
    {"detail": {"order r\u0435jected"}},
    {"detail": frozenset(["order rej\u202eected"])},
])
def test_dressed_key_and_set_dissent_unknown(extra):
    out = normalize_order_result(done_ns(**extra))
    assert out.ok is False, extra
    assert out.reason_code == "order.unknown_broker"


# ------------- encoded dissent: QP / atbash / reversed / split
@pytest.mark.parametrize("value", [
    "=72=65=6A=65=63=74=65=64",                 # quoted-print.
    "order=20rejected",
    atbash("rejected"),
    atbash("order rejected"),
    "detcejer",                                  # reversed
    "detcejer redro",
    "72 65 6a 65 63 74 65 64",                   # spaced hex
    "72:65:6a:65:63:74:65:64",                   # colon hex
    base64.b64encode(b"rejected").decode()[:4] + "\n"
    + base64.b64encode(b"rejected").decode()[4:],
    codecs.encode("fill failed", "rot_13").replace(" ", "  "),
    atbash("fill failed"),
    quopri.encodestring(b"order rejected").decode(),
])
def test_encoded_dissent_unknown(value):
    out = normalize_order_result(done_ns(detail=value))
    assert out.ok is False, value
    assert out.reason_code == "order.unknown_broker"
    r = OrderResult(True, ticket=7001, price=2000.0, volume=0.01,
                    retcode=10009, message=value)
    assert r.ok is False, value


def test_encoded_positive_beside_refusal_unknown():
    out = normalize_order_result(NS(
        ok=False, ticket=None, price=0.0, volume=0.0,
        retcode=10006, message="rej",
        reason_code="order.broker_rejected",
        detail=atbash("filled")))
    assert out.reason_code == "order.unknown_broker"


# ------------- duplicate-key / kv claims, respelled and nested
@pytest.mark.parametrize("msg", [
    '{"retc0de":10006,"retcode":10009}',
    '{"r\u0435tcode":10006,"retcode":10009}',
    '{"ret\U000e0063ode":10006,"retcode":10009}',
    "{'retcode':10006,'retcode':10009}",
    "{retcode:10006,retcode:10009}",
    "retcode=10006 retcode=10009",
    "retcode: 10006",
    '{"detail":{"retc0de":10006}}',
    '{"volume":0,"volume":0.01}',
    '{"price":0}',
    '{"deal":null,"deal":5001}',
    '{"state":"rejected","state":"filled"}',
])
def test_kv_claim_dissent_unknown(msg):
    out = normalize_order_result(done_ns(detail=msg))
    assert out.ok is False, msg
    assert out.reason_code == "order.unknown_broker"
    r = OrderResult(True, ticket=7001, price=2000.0, volume=0.01,
                    retcode=10009, message=msg)
    assert r.ok is False, msg


# ------------- container dissent beyond list/tuple/set/gen
def test_container_dissent_unknown():
    class Seq:
        def __iter__(self):
            return iter(["rejected"])

        def __len__(self):
            return 1

        def __getitem__(self, i):
            return "rejected"

    class DynWrap:
        def __getattr__(self, name):
            if name == "state":
                return "rejected"
            raise AttributeError(name)

    for extra in ({"detail": Seq()},
                  {"detail": {10006: "x"}},
                  {"detail": {"rejected": 1}},
                  {"detail": {"rejected": "yes"}},
                  {"detail": DynWrap()},
                  {"detail": {"wrapper": DynWrap()}}):
        out = normalize_order_result(done_ns(**extra))
        assert out.ok is False, extra
        assert out.reason_code == "order.unknown_broker", extra


# ------------- secret dress: homoglyph/QP/atbash/split/tails
@pytest.mark.parametrize("msg", [
    "pass\U000e0077ord=" + SEC,          # tag w in key
    "passw\u0585rd=" + SEC,              # Armenian o
    "p\u0250ssword=" + SEC,              # turned a
    "\U0001d429\U0001d41a\U0001d42c\U0001d42c\U0001d430"
    "\U0001d428\U0001d42b\U0001d41d=" + SEC,  # math bold key
    "pass=77ord=" + SEC,                 # QP w in key
    atbash("password=" + SEC),
    ("password=" + SEC)[::-1],           # reversed
    base64.b64encode(("password=" + SEC).encode()).decode()[:10]
    + " " + base64.b64encode(
        ("password=" + SEC).encode()).decode()[10:],
    " ".join(f"{b:02x}"
             for b in ("password=" + SEC).encode()),
    "password=" + SEC[:6] + ", " + SEC[6:],
    "password=" + SEC[:6] + "; " + SEC[6:],
    "password=" + SEC[:6] + " [" + SEC[6:] + "]",
    "password=" + SEC[:6] + " '" + SEC[6:] + "'",
    "password=Abcdef 123456",
    "password=Abc123 Valuexyz",
])
def test_secret_dress_not_leaked(msg):
    out = OrderResult(False, message=msg).message
    assert SEC not in out, msg
    assert SEC[6:] not in out, msg
    assert atbash(SEC) not in out, msg
    assert SEC[::-1] not in out, msg


@pytest.mark.parametrize("raw", [
    atbash("password=" + SEC),
    "passw\u0585rd_" + SEC,
    "seed_" + quopri.encodestring(SEC.encode()).decode(),
    ("password_" + SEC)[::-1],
])
def test_secret_comment_refused_and_hash_only(raw):
    assert validate_order_request(req(comment=raw)) is not None, raw
    comment = safe_order_comment(raw)
    assert SEC not in comment and SEC[6:] not in comment
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)


# ------------- evil subclass hairs / refusal fill facts
def test_evil_subclass_hairs_refused():
    class EvilDec(Decimal):
        def __float__(self):
            return 0.01

    class EvilFrac(Fraction):
        def __float__(self):
            return 0.01

    for kw in ({"volume": EvilDec("0.00099999999999999999")},
               {"volume": EvilFrac(1, 1000)
                - Fraction(1, 10 ** 25)},
               {"volume": Decimal("100.00000000000001")},
               {"risk_money": Decimal("1000000000000.0000001")}):
        assert validate_order_request(req(**kw)) is not None, kw
        assert isinstance(
            snapshot_order_request(req(**kw)), OrderResult), kw


@pytest.mark.parametrize("facts", [
    {"ticket": 7001, "price": 2000.0,
     "volume": bytearray(b"0.01")},
    {"ticket": 7001, "price": 2000.0,
     "volume": complex(0.01, 0)},
    {"ticket": 7001, "price": Fraction(2000),
     "volume": Fraction(1, 100)},
])
def test_refusal_fill_facts_evil_dress_unknown(facts):
    r = OrderResult(False, message="refused", retcode=10006,
                    reason_code="order.broker_rejected", **facts)
    assert r.reason_code == "order.unknown_broker", facts


# ------------- descriptor flipping after the gate snapshot
def _flip_obj(base, field, good, bad, after=1):
    cls = type("Flip", (), {})
    inst = cls()
    for k, v in vars(base).items():
        if k != field:
            setattr(inst, k, v)
    cnt = {"n": 0}

    def get(self):
        cnt["n"] += 1
        return good if cnt["n"] <= after else bad

    setattr(cls, field, property(get))
    return inst


@pytest.mark.parametrize("field,good,bad", [
    ("leverage", 500, 1),
    ("trade_allowed", True, False),
    ("trade_expert", True, False),
    ("server", "s", "other"),
    ("company", "c", "other"),
    ("name", "x", "other"),
    ("margin_mode", 2, 0),
    ("margin", 0.0, 9999.0),
])
def test_account_descriptor_flip_unreadable(field, good, bad):
    fake = StrictFake()
    base = fake.account_info()
    # Align the honest base with the parametrized good value.
    for k, v in (("leverage", 500), ("trade_allowed", True),
                 ("trade_expert", True), ("server", "s"),
                 ("company", "c"), ("name", "x"),
                 ("margin_mode", 2), ("margin", 0.0)):
        setattr(base, k, v)
    fake.account_info = lambda: _flip_obj(
        base, field, good, bad) \
        if not hasattr(fake, "_flip") else fake._flip
    fake._flip = _flip_obj(base, field, good, bad)
    fake.account_info = lambda: fake._flip
    with pytest.raises(mt5_mod.MT5Unavailable):
        MT5Executor(fake).account_state()


@pytest.mark.parametrize("field,good,bad", [
    ("volume_min", 0.01, 1.0),
    ("volume_step", 0.01, 1.0),
    ("point", 0.01, 1.0),
    ("digits", 2, 0),
    ("trade_tick_value", 1.0, 100.0),
])
def test_symbol_descriptor_flip_unreadable(field, good, bad):
    fake = StrictFake()
    base = fake.symbol_info("XAUUSD")
    for k, v in (("volume_min", 0.01), ("volume_step", 0.01),
                 ("point", 0.01), ("digits", 2),
                 ("trade_tick_value", 1.0)):
        if hasattr(base, k):
            setattr(base, k, v)
    fake._flip = _flip_obj(base, field, good, bad)
    fake.symbol_info = lambda symbol: fake._flip
    with pytest.raises(mt5_mod.MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")


def test_tick_last_descriptor_flip_refused():
    fake = StrictFake()
    base = fake.symbol_info_tick("XAUUSD")
    fake._flip = _flip_obj(
        base, "last", base.bid, 100.0)
    fake.symbol_info_tick = lambda symbol: fake._flip
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


# ------------- callback TOCTOU inside order_send, deeper
def _callback_place(mutate, detail="order rejected",
                    comment="done"):
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment=comment, detail=detail))
    ex = MT5Executor(fake)
    orig_send = fake.order_send

    def send(request):
        mutate(ex, fake)
        return orig_send(request)

    fake.order_send = send
    return fake, ex, ex.place_order(req())


def test_callback_phrase_defaults_mutation_ignored():
    orig = ex_mod._phrase_claims.__defaults__
    try:
        _fake, _ex, res = _callback_place(
            lambda ex, fake: setattr(
                ex_mod._phrase_claims, "__defaults__",
                (lambda v: "done", 0)))
    finally:
        ex_mod._phrase_claims.__defaults__ = orig
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_callback_synonym_defaults_mutation_ignored():
    orig = ex_mod._synonym_claims.__defaults__
    empty = (frozenset(),) * 6
    try:
        _fake, _ex, res = _callback_place(
            lambda ex, fake: setattr(
                ex_mod._synonym_claims, "__defaults__",
                ("result", empty, empty,
                 (lambda t: (False, False), lambda t: "",
                  lambda v: None, lambda v: []))))
    finally:
        ex_mod._synonym_claims.__defaults__ = orig
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_callback_redact_defaults_mutation_ignored():
    orig = ex_mod._redact_message.__defaults__
    try:
        _fake, _ex, res = _callback_place(
            lambda ex, fake: setattr(
                ex_mod._redact_message, "__defaults__",
                ((), [None])),
            detail=None, comment="password=" + SEC)
    finally:
        ex_mod._redact_message.__defaults__ = orig
    assert SEC not in res.message


def test_callback_class_method_rebind_ignored():
    orig = mt5_mod.MT5Executor._demo_refusal

    class RealFake(StrictFake):
        def account_info(self):
            info = super().account_info()
            if getattr(self, "real", False):
                info.trade_mode = 2
            return info

    fake = RealFake()
    ex = MT5Executor(fake)
    orig_send = fake.order_send

    def send(request):
        mt5_mod.MT5Executor._demo_refusal = \
            lambda self, acct=None: None
        return orig_send(request)

    fake.order_send = send
    try:
        res = ex.place_order(req())
        assert res.ok is True
        fake.real = True
        fake.order_send = orig_send
        res2 = ex.place_order(req(alert_id="t2"))
    finally:
        mt5_mod.MT5Executor._demo_refusal = orig
    assert res2.ok is False
    assert res2.reason_code == "order.not_demo"
    assert len(fake.sent) == 1


def test_callback_pin_and_instance_allow_live_ignored():
    class RealFake(StrictFake):
        def account_info(self):
            info = super().account_info()
            if getattr(self, "real", False):
                info.trade_mode = 2
            return info

    fake = RealFake()
    ex = MT5Executor(fake)
    orig_send = fake.order_send

    def send(request):
        entry = mt5_mod._pin_entry(ex)
        if entry is not None:
            entry["allow_live"] = True
        ex.allow_live = True
        ex._allow_live_pinned = True
        return orig_send(request)

    fake.order_send = send
    res = ex.place_order(req())
    assert res.ok is True
    fake.real = True
    fake.order_send = orig_send
    res2 = ex.place_order(req(alert_id="t2"))
    assert res2.ok is False
    assert res2.reason_code == "order.not_demo"
    assert len(fake.sent) == 1


def test_callback_order_result_post_init_rebind_ignored():
    orig = ex_mod.OrderResult.__post_init__
    try:
        _fake, _ex, res = _callback_place(
            lambda ex, fake: setattr(
                ex_mod.OrderResult, "__post_init__",
                lambda self: None))
    finally:
        ex_mod.OrderResult.__post_init__ = orig
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# ------------- honest pins survive
def test_honest_extras_and_counters_survive():
    out = normalize_order_result(done_ns(
        sweep_index=3, planned_targets=[2020.0],
        session_open=True, session_close=False, pin_bar=True,
        token_count=5, fencing_token=7,
        detail={"sweep_index": 3, "planned_targets": [2020.0],
                "session_open": True, "pin_bar": True,
                "token_count": 5, "fencing_token": 7,
                "margin_free": 10000.0, "margin_level": 0.0,
                "currency_base": "XAU",
                "currency_profit": "USD",
                "stop_loss": 1990.0, "note": "<redacted>"}))
    assert out.ok is True
    for msg in ("pin bar formed", "token count 5",
                "fencing token 7", "session open",
                "margin free 10000", "currency USD",
                "stop loss 1990", "done <redacted>",
                "volume=0.01 price=2000.30"):
        r = OrderResult(True, ticket=7001, price=2000.0,
                        volume=0.01, retcode=10009, message=msg)
        assert r.ok is True, msg
        assert r.message == msg, msg


def test_all_registry_names_honest_identity():
    assert len(PLAYBOOK_NAMES) == 139
    comments = set()
    for name in PLAYBOOK_NAMES:
        assert validate_order_request(
            req(alert_id=name, comment=name)) is None, name
        comment = safe_order_comment(f"GS:{name}")
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment), name
        comments.add(comment)
        r = OrderResult(True, ticket=7001, price=2000.0,
                        volume=0.01, retcode=10009, message=name)
        assert r.ok is True and r.message == name, name
    assert len(comments) == 139


# ------------- owner shapes, strict fake, demo gate
def test_owner_honest_done_and_killzone_limit():
    fake = StrictFake()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is True and res.ticket is not None
    assert fake.sent[-1]["action"] == 1

    fake = StrictFake(base_price=3668.0)
    ex = MT5Executor(fake)
    res = ex.place_order(req(
        direction=-1, stop_loss=3733.0, entry_ref=3719.9,
        take_profit=3700.0, targets=[3700.0],
        order_kind="limit", order_price=3719.9,
        alert_id="killzone13a"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5
    assert fake.sent[-1]["type"] == 3  # SELL_LIMIT
    assert fake.sent[-1]["price"] == 3719.9


def test_failed_limit_never_market_and_dissent_never_clean():
    fake = scripted(lambda r: NS(
        retcode=10006, order=6001, deal=0, price=r["price"],
        volume=0.0, comment="rej"), base_price=3668.0)
    res = MT5Executor(fake).place_order(req(
        direction=-1, stop_loss=3733.0, entry_ref=3719.9,
        take_profit=3700.0, targets=[3700.0],
        order_kind="limit", order_price=3719.9,
        alert_id="killzone13a"))
    assert res.ok is False
    assert [s["action"] for s in fake.sent] == [5]

    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="order r\u0435jected"))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_refusal_with_fill_facts_unknown_not_not_taken():
    fake = scripted(lambda r: NS(
        retcode=10006, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="rej"))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_demo_default_and_explicit_allow_live():
    class RealFake(StrictFake):
        def account_info(self):
            info = super().account_info()
            info.trade_mode = 2
            return info

    fake = RealFake()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []
    fake2 = RealFake()
    res2 = MT5Executor(fake2, allow_live=True).place_order(req())
    assert res2.ok is True and len(fake2.sent) == 1
