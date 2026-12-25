"""Order round14 slice A — contract/result, new degenerate shapes.

Beyond order13a/exec14a (homoglyph/bidi/tag/fullwidth/math/
circled/enclosed twins, QP/atbash/reversed/spaced-hex/split-
base64/b85/a85/utf7/punycode/entity/% dissent, duplicate-key
dress, container lies, descriptor flips, callback TOCTOU,
Fraction hairs, AWS/IBAN/JWT/session secrets): Morse,
uuencode, ROT47, Caesar (non-13), NATO-phonetic, binary/
octal/decimal-code, Braille, Bacon, base58 and \\u{...}
encoded dissent; single-letter spaced/dotted message dress;
partial-fill and unknown/ambiguous-state phrase + extra-field
dress beside both DONE and a refusal; fresh bare secret
shapes (Stripe/SendGrid/GitLab/npm/PyPI/Slack-app/Databricks/
HF, Azure AccountKey/SharedAccessKey, redis password URL,
Luhn card, SSN shape, 0x64-hex, WIF, sshpass, webhook URLs,
seed-phrase tail, encoded secret dress).  Honest pins and
all 139 registry names must survive; owner shapes rehearse
through a strict fake, demo pass / live refuse.
"""
from __future__ import annotations

import io
import re
import uu
import warnings
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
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


_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".",
    "f": "..-.", "g": "--.", "h": "....", "i": "..", "j": ".---",
    "k": "-.-", "l": ".-..", "m": "--", "n": "-.", "o": "---",
    "p": ".--.", "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--..", "0": "-----", "1": ".----",
    "2": "..---", "3": "...--", "4": "....-", "5": ".....",
    "6": "-....", "7": "--...", "8": "---..", "9": "----."}


def morse(text):
    return " ".join(_MORSE.get(c, "/") for c in text.lower())


def rot47(text):
    return "".join(
        chr(33 + ((ord(c) - 33 + 47) % 94))
        if 33 <= ord(c) <= 126 else c for c in text)


def caesar(text, shift):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + shift) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + shift) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey", "x": "xray",
    "y": "yankee", "z": "zulu"}


def nato(text):
    return " ".join(_NATO[c] for c in text if c in _NATO)


_BRAILLE = {
    "a": "⠁", "b": "⠃", "c": "⠉", "d": "⠙", "e": "⠑",
    "f": "⠋", "g": "⠛", "h": "⠓", "i": "⠊", "j": "⠚",
    "k": "⠅", "l": "⠇", "m": "⠍", "n": "⠝", "o": "⠕",
    "p": "⠏", "q": "⠟", "r": "⠗", "s": "⠎", "t": "⠞",
    "u": "⠥", "v": "⠧", "w": "⠺", "x": "⠭", "y": "⠽",
    "z": "⠵"}


def braille(text):
    return "".join(_BRAILLE.get(c, " ") for c in text)


def bacon(text):
    return " ".join(
        "".join("B" if b == "1" else "A"
                for b in format(ord(c) - 97, "05b"))
        for c in text if "a" <= c <= "z")


def base58(raw: bytes) -> str:
    alphabet = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
                "abcdefghijkmnopqrstuvwxyz")
    num = int.from_bytes(raw, "big")
    out = ""
    while num:
        num, rem = divmod(num, 58)
        out = alphabet[rem] + out
    return out


def uuencoded(text):
    buf = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        uu.encode(io.BytesIO(text.encode()), buf, name="x")
    return buf.getvalue().decode()


# ------------- encoded dissent beyond order13a/exec14a
@pytest.mark.parametrize("value", [
    morse("rejected"),
    morse("order rejected"),
    uuencoded("rejected"),
    rot47("rejected"),
    rot47("order rejected"),
    caesar("rejected", 1),
    caesar("rejected", 3),
    caesar("order rejected", 7),
    caesar("rejected", 25),
    nato("rejected"),
    " ".join(format(ord(c), "08b") for c in "rejected"),
    "".join("\\" + format(ord(c), "03o") for c in "rejected"),
    " ".join(str(ord(c)) for c in "rejected"),
    braille("rejected"),
    bacon("rejected"),
    base58(b"rejected"),
    base58(b"order rejected"),
    "".join("\\u{" + format(ord(c), "x") + "}"
            for c in "rejected"),
    "r e j e c t e d",
    "r.e.j.e.c.t.e.d",
    "r-e-j-e-c-t-e-d",
])
def test_encoded14_dissent_unknown(value):
    out = normalize_order_result(done_ns(detail=value))
    assert out.ok is False, value
    assert out.reason_code == "order.unknown_broker"
    r = OrderResult(True, ticket=7001, price=2000.0, volume=0.01,
                    retcode=10009, message=value)
    assert r.ok is False, value
    assert r.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("value", [
    morse("filled"),
    rot47("filled"),
    caesar("filled", 3),
    nato("filled"),
    braille("filled"),
])
def test_encoded14_positive_beside_refusal_unknown(value):
    out = normalize_order_result(NS(
        ok=False, ticket=None, price=0.0, volume=0.0,
        retcode=10006, message="rej",
        reason_code="order.broker_rejected", detail=value))
    assert out.reason_code == "order.unknown_broker", value


def test_encoded14_dissent_through_mt5_send():
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5002, price=r["price"],
        volume=r["volume"], comment=morse("rejected")))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


# ------------- partial / unknown-state dress, both ways
@pytest.mark.parametrize("msg", [
    "partially filled",
    "partial fill",
    "part filled",
    "order partially executed",
    "done partial",
    "unknown state",
    "state unknown",
    "outcome unknown",
    "execution unknown",
    "ambiguous outcome",
    "pending confirmation",
    "awaiting confirmation",
    "in progress",
    "no response",
    "maybe filled",
    "possibly filled",
    "indeterminate",
])
def test_partial_unknown_phrase_unknown_both_ways(msg):
    r = OrderResult(True, ticket=7001, price=2000.0, volume=0.01,
                    retcode=10009, message=msg)
    assert r.ok is False, msg
    assert r.reason_code == "order.unknown_broker"
    out = normalize_order_result(done_ns(detail=msg))
    assert out.ok is False, msg
    assert out.reason_code == "order.unknown_broker"
    r2 = OrderResult(False, retcode=10006, message=msg,
                     reason_code="order.broker_rejected")
    assert r2.reason_code == "order.unknown_broker", msg
    out2 = normalize_order_result(NS(
        ok=False, ticket=None, price=0.0, volume=0.0,
        retcode=10006, message="rej",
        reason_code="order.broker_rejected", detail=msg))
    assert out2.reason_code == "order.unknown_broker", msg


@pytest.mark.parametrize("extra", [
    {"filled_volume": 0.0},
    {"filled_volume": 0.005},
    {"executed_volume": 0.005},
    {"remaining_volume": 0.005},
    {"volume_remaining": 0.005},
    {"unfilled_volume": 0.005},
    {"partial": True},
    {"is_partial": True},
    {"partial_fill": True},
    {"complete": False},
    {"is_complete": False},
    {"state": "partially_filled"},
    {"state": "partial"},
    {"detail": {"filled_volume": 0.0}},
    {"detail": {"remaining_volume": 0.005}},
    {"detail": {"partial": True}},
])
def test_partial_extra_dissent_unknown(extra):
    out = normalize_order_result(done_ns(**extra))
    assert out.ok is False, extra
    assert out.reason_code == "order.unknown_broker"
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5002, price=r["price"],
        volume=r["volume"], comment="done", **extra))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False, extra
    assert res.reason_code == "order.unknown_broker"


def test_honest_partial_extras_survive():
    out = normalize_order_result(done_ns(
        filled_volume=0.01, executed_volume=0.01,
        remaining_volume=0.0, unfilled_volume=0.0,
        partial=False, is_partial=False, complete=True,
        is_complete=True,
        detail={"filled_volume": 0.01, "remaining_volume": 0.0,
                "sweep_index": 3, "planned_targets": [2020.0],
                "session_open": True, "pin_bar": True,
                "token_count": 5, "fencing_token": 7,
                "margin_free": 10000.0, "margin_level": 0.0,
                "currency_base": "XAU",
                "currency_profit": "USD",
                "stop_loss": 1990.0, "note": "<redacted>"}))
    assert out.ok is True


# ------------- fresh secret shapes + encoded secret dress
@pytest.mark.parametrize("msg", [
    "sk_live_" + "1234567890abcdefghijklmnop",
    "rk_live_" + "1234567890abcdefghijklmnop",
    "SG." + "1234567890abcdefghijkl" + "."
    + "1234567890abcdefghijklmnopqrstuvwxyzABCDE",
    "glpat-" + "1234567890abcdefghij",
    "npm_" + "1234567890abcdefghijklmnopqrstuvwxyz",
    "pypi-" + "AgEIcHlwaS5vcmc1234567890",
    "xapp-" + "1-A123456-1234567890-abcdef",
    "dapi" + "1234567890abcdef1234567890abcdef",
    "hf_" + "1234567890abcdefghijklmnopqrstuvwxyz",
    "AccountKey=" + "abc123def456ghi789jkl012mno345"
    "pqr678stu901vwx234yz==",
    "SharedAccessKey=" + "abc123def456ghi789jkl012mno345"
    "pqr678stu901=",
    "redis://:" + SEC + "@host:6379",
    "4111 1111 1111 1111",
    "4111111111111111",
    "5500 0055 5555 5559",
    "123-45-6789",
    "0x" + "a1" * 32,
    "sshpass -p " + SEC,
    ("https://hooks.slack.com/services/T12345678/B12345678/"
     "abcdefghijklmnopqrstuvwx"),
    ("https://discord.com/api/webhooks/123456789/"
     "abcdefghijklmnopqrstuvwx_yz-1234567890"),
    ("seed phrase: legal winner thank year wave sausage "
     "worth useful legal winner thank yellow"),
    ("mnemonic: legal winner thank year wave sausage "
     "worth useful legal winner thank yellow"),
])
def test_fresh14_secret_shapes_redacted(msg):
    out = OrderResult(False, message=msg).message
    assert msg not in out, msg
    assert SEC not in out
    assert "thank year wave" not in out
    comment = safe_order_comment(msg)
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)
    assert comment.startswith("GS_"), (msg, comment)
    assert SEC not in comment
    assert "4111" not in comment
    assert validate_order_request(req(comment=msg)) is not None


@pytest.mark.parametrize("msg", [
    morse("password " + SEC.lower()),
    rot47("password=" + SEC),
    caesar("password=" + SEC, 3),
    " ".join(format(ord(c), "08b")
             for c in "password=" + SEC),
    nato("password") + " " + SEC,
    braille("password") + "=" + SEC,
    uuencoded("password=" + SEC),
])
def test_encoded14_secret_dress_not_leaked(msg):
    out = OrderResult(False, message=msg).message
    assert msg not in out, msg
    assert SEC not in out
    comment = safe_order_comment(msg)
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)
    assert comment.startswith("GS_"), (msg, comment)
    assert SEC not in comment


@pytest.mark.parametrize("msg", [
    "token_count=3", "fencing_token=7", "pin_bar",
    "session_open", "DE00 is a label", "sketch-1234567890",
    "margin free 10000", "currency USD", "stop loss 1990",
    "4111 1111 1111 1112",  # not Luhn-valid: a label, stands
])
def test_honest14_lookalikes_survive(msg):
    out = OrderResult(True, ticket=5001, price=2000.3,
                      volume=0.01, message=msg,
                      retcode=10009).message
    assert out == msg


# ------------- honest pins / registry / owner shapes
def test_all_registry_names_honest_identity14():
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


def test_owner_honest_done_and_killzone_limit14():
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
        alert_id="killzone14a"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5
    assert fake.sent[-1]["type"] == 3  # SELL_LIMIT
    assert fake.sent[-1]["price"] == 3719.9


def test_demo_default_and_explicit_allow_live14():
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
