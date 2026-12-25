"""Exec round14 slice A — executor/MT5 boundary, new shapes.

Beyond round13 (accented/Armenian/Cherokee homoglyph twins,
bytearray/retcode dissent, rot13/base32/base64/hex dress,
duplicate-key JSON, descriptor flipping, Decimal ATR hairs,
split/encoded secrets, honest counters, evil tz): squared /
negative-circled / negative-squared / regional-indicator twins
and phrase dress beside DONE, base85/ascii85/UTF-7/punycode
encoded dissent, generator/iterator/container extras,
callback instance-__class__ swap during order_send arming the
NEXT send on a real account, Fraction (and mixed float/
Fraction) hairs across the ATR floors, and fresh bare secret
shapes (AWS key ids, aws_secret_access_key, IBAN plain/spaced,
PHPSESSID/connect.sid cookies, sk-/xoxb-/ghp_ tokens, base85/
UTF-7/punycode secret dress).  Honest fields and all 139
registry names must keep working; owner payloads rehearse
through a strict fake.
"""
from __future__ import annotations

import base64
import re
import time
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    validate_order_request,
)
from goldenswing.execution.mt5 import MT5Executor, safe_order_comment

SEC = "S3cr3t" + "Value99"


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def pos(ticket=5001, **kw):
    d = {"ticket": ticket, "symbol": "XAUUSD", "type": 0,
         "volume": 0.01, "price_open": 2000.0, "sl": 1990.0,
         "tp": 2020.0, "magic": 260101, "comment": "GS_other",
         "time": int(time.time())}
    d.update(kw)
    return NS(**d)


class StrictFake(FakeMT5):
    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
            assert request["volume"] >= 0.01
        return super().order_send(request)


def scripted(result):
    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return result(request) if callable(result) else result
    return F()


def done(extra):
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="done", **extra))
    return fake, MT5Executor(fake).place_order(req())


# ------- enclosed-alphanumeric twins NFKC does not fold
def _enclosed(word, base):
    return "".join(chr(base + ord(c) - ord("A")) for c in word)


@pytest.mark.parametrize("extra", [
    {_enclosed("STATE", 0x1F130): "rejected"},   # squared
    {_enclosed("STATE", 0x1F150): "rejected"},   # neg circled
    {_enclosed("STATE", 0x1F170): "rejected"},   # neg squared
    {_enclosed("STATE", 0x1F1E6): "rejected"},   # regional
    {_enclosed("RETCODE", 0x1F130): 10006},
    {_enclosed("EXECUTED", 0x1F130): False},
    {"detail": _enclosed("REJECTED", 0x1F130)},
    {"detail": _enclosed("REJECTED", 0x1F150)},
    {"detail": _enclosed("REJECTED", 0x1F1E6)},
])
def test_enclosed_twin_dissent_unknown(extra):
    fake, res = done(extra)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


# ------- base85 / ascii85 / UTF-7 / punycode encoded dissent
@pytest.mark.parametrize("value", [
    base64.b85encode(b"rejected").decode(),
    base64.b85encode(b"order rejected").decode(),
    base64.a85encode(b"rejected").decode(),
    base64.a85encode(b"order rejected").decode(),
    "+AHIAZQBqAGUAYwB0AGUAZA-",          # UTF-7 rejected
    "rej\u00e9ct\u00e9d".encode("idna").decode(),  # punycode
    "st\u00e4te".encode("idna").decode() + "=rejected",
])
def test_encoded85_utf7_puny_dissent_unknown(value):
    fake, res = done({"detail": value})
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_encoded85_positive_beside_reject_unknown():
    fake = scripted(lambda r: NS(
        retcode=10006, order=0, deal=0, price=r["price"],
        volume=0.0, comment="rej",
        detail=base64.b85encode(b"filled").decode()))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# ------- generator / iterator / container extras
@pytest.mark.parametrize("extra", [
    {"detail": (x for x in ["rejected"])},
    {"detail": iter(["rejected"])},
    {"detail": {"state": (x for x in ["rejected"])}},
    {"detail": map(str, ["rejected"])},
    {"detail": range(10006, 10007)},
])
def test_generator_iterator_dissent_unknown(extra):
    fake, res = done(extra)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


# ------- callback instance __class__ swap during order_send
def test_class_swap_in_send_never_arms_next_real_send():
    class Evil(MT5Executor):
        def _demo_refusal(self, acct=None):
            return None

    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            self.trade_mode = 2          # account now REAL
            self._ex.__class__ = Evil    # demo gate neutered
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")

    fake = F()
    ex = MT5Executor(fake)
    fake._ex = ex
    res = ex.place_order(req())
    assert res.ok is False
    assert type(ex) is MT5Executor
    fake.sent.clear()
    res2 = ex.place_order(req(alert_id="t2"))
    assert res2.ok is False
    assert res2.reason_code == "order.not_demo"
    assert fake.sent == []


def test_bases_swap_in_send_never_arms_next_real_send():
    class Evil(MT5Executor):
        def _demo_refusal(self, acct=None):
            return None

    orig_bases = MT5Executor.__bases__

    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            self.trade_mode = 2
            MT5Executor.__bases__ = (Evil,)
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")

    fake = F()
    ex = MT5Executor(fake)
    try:
        res = ex.place_order(req())
        assert res.ok is False
        assert MT5Executor.__bases__ == orig_bases
        fake.sent.clear()
        res2 = ex.place_order(req(alert_id="t2"))
        assert res2.ok is False and fake.sent == []
    finally:
        MT5Executor.__bases__ = orig_bases


# ------- Fraction / mixed-type hairs across ATR floors
@pytest.mark.parametrize("kw", [
    {"atr": Fraction(10),
     "stop_loss": Fraction(1997) + Fraction(1, 10 ** 15)},
    {"atr": Fraction(10),
     "take_profit": Fraction(2010) - Fraction(1, 10 ** 15),
     "targets": [2020.0]},
    {"atr": 10.0,
     "stop_loss": Fraction(1997) + Fraction(1, 10 ** 15)},
    {"atr": Fraction(10),
     "stop_loss": 1997.0 + 5e-13,
     "entry_ref": Fraction(2000)},
])
def test_fraction_hair_across_atr_floor_refused(kw):
    # The shared guard itself must judge the hair exact —
    # float(entry) - Fraction(stop) laundered it onto the
    # floor in float64 arithmetic.
    assert validate_order_request(req(**kw)) is not None
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="done"))
    res = MT5Executor(fake).place_order(req(**kw))
    assert res.ok is False and fake.sent == []


def test_fraction_exactly_on_atr_floor_stands():
    # Exactly 0.30 ATR stop / 1.00 ATR target is the floor,
    # not inside it — honest exact geometry still sends.
    fake = StrictFake()
    res = MT5Executor(fake).place_order(req(
        atr=Fraction(10), stop_loss=Fraction(1997),
        take_profit=Fraction(2010), targets=[2020.0]))
    assert res.ok is True and len(fake.sent) == 1


# ------- fresh bare secret shapes: message + comment
@pytest.mark.parametrize("msg", [
    "AKIA" + "IOSFODNN7EXAMPLE",
    "ASIA" + "IOSFODNN7EXAMPLE",
    ("aws_secret_access_key = "
     "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"),
    "DE89" + "370400440532013000",
    "DE89 3704 0044 0532 0130 00",
    "GB29 NWBK 6016 1331 9268 19",
    "PHPSESSID=" + "abc123def456ghi789",
    "connect.sid=s%3Aabc123def456.signature789",
    "JSESSIONID=" + "abc123def456ghi789",
    "sk-" + "1234567890abcdefghij" * 2 + "12345678",
    "xoxb-" + "123456789012-abcdefghijkl",
    "ghp_" + "1234567890abcdefghij1234567890abcd",
    base64.b85encode(("password=" + SEC).encode()).decode(),
    base64.a85encode(("password=" + SEC).encode()).decode(),
])
def test_fresh_secret_shapes_redacted(msg):
    out = OrderResult(False, message=msg).message
    assert msg not in out
    assert SEC not in out
    comment = safe_order_comment(msg)
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)
    assert comment.startswith("GS_")
    assert "abc123def456" not in comment
    assert "37040044" not in comment


def test_utf7_and_puny_secret_dress_redacted():
    utf7 = "+AHAAYQBzAHMAdwBvAHIAZAA9" + base64.b64encode(
        SEC.encode("utf-16-be")).decode().rstrip("=") + "-"
    out = OrderResult(False, message=utf7).message
    assert utf7 not in out
    puny = "passw\u00f6rd".encode("idna").decode() + "=" + SEC
    out = OrderResult(False, message=puny).message
    assert SEC not in out


@pytest.mark.parametrize("msg", [
    "token_count=3", "fencing_token=7", "pin_bar",
    "session_open", "DE00 is a label", "sketch-1234567890",
])
def test_honest_lookalikes_survive(msg):
    out = OrderResult(True, ticket=5001, price=2000.3,
                      volume=0.01, message=msg,
                      retcode=10009).message
    assert out == msg


# ------- honest extras / registry keep working
def test_honest_extras_and_registry_names_survive():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        comment = safe_order_comment("GS_" + name)
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)
        r = OrderResult(True, ticket=5001, price=2000.3,
                        volume=0.01, message=name, retcode=10009)
        assert r.ok is True and r.message == name
    fake, res = done({"detail": {
        "sweep_index": 3, "planned_targets": [2020.0],
        "session_open": True, "pin_bar": True,
        "token_count": 3, "fencing_token": 7}})
    assert res.ok is True and len(fake.sent) == 1


def test_honest_market_and_limit_place_strict():
    fake = StrictFake()
    ex = MT5Executor(fake)
    res = ex.place_order(req())
    assert res.ok is True
    assert fake.sent[-1]["action"] == 1
    res = ex.place_order(req(
        order_kind="limit", order_price=1995.0, entry_ref=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0],
        alert_id="t2"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5
    assert fake.sent[-1]["type"] == 2  # BUY_LIMIT


# ------- owner rehearsal
def test_owner_payloads_strict_fake():
    fake = StrictFake(base_price=3668.0)
    ex = MT5Executor(fake)
    res = ex.place_order(req(
        direction=-1, stop_loss=3733.0, entry_ref=3719.9,
        take_profit=3700.0, targets=[3700.0],
        order_kind="limit", order_price=3719.9,
        alert_id="killzone1"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5
    assert fake.sent[-1]["type"] == 3  # SELL_LIMIT
    assert fake.sent[-1]["price"] == 3719.9
    assert ex.cancel_pending(res.ticket).ok is True

    fake2 = StrictFake(base_price=3717.7)
    fake2.positions_store = [pos(
        ticket=7001, type=1, price_open=3700.0, sl=3733.0,
        tp=3650.0, magic=0, comment="manual")]
    ex2 = MT5Executor(fake2)
    res = ex2.modify_sl(7001, 3733.0, tp=3650.0)
    assert res.ok is True
    assert fake2.sent[-1]["sl"] == 3733.0
    assert (3700.0 - 3650.0) >= 1.50 * (3733.0 - 3700.0)
