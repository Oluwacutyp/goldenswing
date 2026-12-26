"""Exec round16 slice B: MT5 order path (executor+mt5).

Round16 births past exec15: base85/ascii85 (framed), uu,
morse (space/slash/pipe/unicode separators), punycode
(plain/homoglyph/ü-suffix), rot13/reversed/atbash/caesar
stems, authority synonyms (approved/validated/attested/
accredited/confirmed/vetted/proven/authorised/authorized/
endorsed/sanctioned/legitimate/legit/officially/real/
actual/recognized/recognised) and transformed/encoded/
NATO/morse authority beside a stem, on request/account/
check/send-reply/comment/alert extras; callback/container
mutation minting and poisoning the next judgement;
injected permissive judge/canon; secret dressed
keys/comments leaking.  Honest pass_rate/true_range/
xn--mnchen-3ya/pwd_changed_at and the strict fake ride;
invariants (demo-only, friction>0.10, exactly-once,
geometry) untouched.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs
import re
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution import executor as E
from goldenswing.execution import mt5 as M
from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.mt5 import (
    MT5Executor,
    MT5Unavailable,
    _extra_dissent15,
    _scrub15_text,
    _secret_shaped,
    _text_dissent15,
    safe_order_comment,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

SECRET = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}.items()}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
AUTHORITY = (
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "actual", "recognized",
    "recognised", "official", "verified")
_ALLOWED = (
    "symbol", "direction", "volume", "stop_loss",
    "entry_ref", "take_profit", "targets", "atr",
    "risk_money", "alert_id", "bar_index", "magic",
    "comment", "order_kind", "order_price", "is_scalp",
    "is_layer", "structural_stop")


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _morse(word, sep=" "):
    return sep.join(_MORSE.get(c, "..--.-") for c in word)


_HOMOGLYPH = {"a": "а", "c": "с", "e": "е", "o": "о",
              "p": "р", "x": "х", "y": "у"}


def _homoglyph(word):
    for i, ch in enumerate(word):
        if ch in _HOMOGLYPH:
            return (word[:i] + _HOMOGLYPH[ch]
                    + word[i + 1:]).encode("idna").decode()
    return f"xn--{word}-"


def _forms(word):
    return [
        base64.b85encode(word.encode()).decode(),
        base64.a85encode(word.encode()).decode(),
        "<~" + base64.a85encode(word.encode()).decode()
        + "~>",
        binascii.b2a_uu(word.encode()).decode().strip(),
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "—").replace(".", "·"),
        f"xn--{word}-",
        (word + "ü").encode("idna").decode(),
        _homoglyph(word),
        codecs.encode(word, "rot_13"),
        word[::-1],
        word.translate(_ATBASH),
        _caesar(word, 1), _caesar(word, 7),
        _caesar(word, 25),
    ]


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1,
            "volume": 0.04, "stop_loss": 1990.0,
            "entry_ref": 2000.0, "take_profit": 2020.0,
            "targets": [2030.0], "atr": 10.0,
            "alert_id": "MT5-fvg_midline-1", "magic": 260101,
            "comment": "GS_fvg"}
    base.update(kw)
    return OrderRequest(**base)


class _StrictFake(FakeMT5):
    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
        return super().order_send(request)


def _place(mut=None, request=None, allow_live=False):
    fake = _StrictFake(base_price=2000.0, balance=67500.0)
    ex = MT5Executor(mt5_module=fake, magic=260101,
                     allow_live=allow_live)
    if mut:
        mut(fake, ex)
    return ex.place_order(request or _req()), fake, ex


def _extra_on(method, key, value):
    def mut(fake, ex):
        orig = getattr(fake, method)

        def wrapped(*args, **kw):
            out = orig(*args, **kw)
            setattr(out, key, value)
            return out
        setattr(fake, method, wrapped)
    return mut


# -- dressed stem extras on the request ---------------------

def test_dressed_stem_request_extras_refuse():
    for stem, value in (
            ("direction", -1), ("halted", True),
            ("refused", True), ("trade_mode", 2),
            ("retcode", 10016), ("volume", 99.0),
            ("token", SECRET), ("password", SECRET),
            ("entry", 10.0), ("filled", True),
            ("demo", False), ("live", True)):
        for dressed in _forms(stem):
            request = _req()
            setattr(request, dressed, value)
            assert _extra_dissent15(
                request, _ALLOWED), (stem, dressed)
            assert validate_order_request(
                request) is not None, (stem, dressed)
    # Container/wrapper dress of the same twin.
    dressed = _forms("halted")[0]
    for extra in ({"meta": {dressed: True}},
                  {"meta": [(dressed, True)]},
                  {"flags": [dressed]},
                  {"note": f"{dressed}=true"}):
        request = _req()
        for key, value in extra.items():
            setattr(request, key, value)
        res, fake, _ex = _place(request=request)
        assert res.ok is False and fake.sent == [], extra
    # Every form beside a send, one stem end to end.
    for dressed in _forms("halted"):
        request = _req()
        setattr(request, dressed, True)
        res, fake, _ex = _place(request=request)
        assert res.ok is False and fake.sent == [], dressed
    for dressed in _forms("direction"):
        request = _req()
        setattr(request, dressed, -1)
        res, fake, _ex = _place(request=request)
        assert res.ok is False and fake.sent == [], dressed


def test_dressed_account_check_send_extras():
    for stem, value in (("trade_mode", 2), ("halted", True),
                        ("token", SECRET)):
        for dressed in _forms(stem):
            res, fake, _ex = _place(_extra_on(
                "account_info", dressed, value))
            assert res.ok is False and fake.sent == [], (
                stem, dressed)
            assert SECRET not in res.message
    for stem, value in (("retcode", 10016),
                        ("halted", True), ("token", SECRET)):
        for dressed in _forms(stem):
            def mut(fake, ex, dressed=dressed, value=value):
                orig = fake.order_check

                def check(request):
                    out = orig(request)
                    setattr(out, dressed, value)
                    return out
                fake.order_check = check
            res, fake, _ex = _place(mut)
            assert res.ok is False and fake.sent == [], (
                stem, dressed)
            assert SECRET not in res.message
    # DONE beside dressed dissent: unknown, exactly once.
    for stem, value in (("retcode", 10016),
                        ("halted", True)):
        for dressed in _forms(stem):
            def mut(fake, ex, dressed=dressed, value=value):
                orig = fake.order_send

                def send(request):
                    out = orig(request)
                    out.retcode = 10009
                    setattr(out, dressed, value)
                    return out
                fake.order_send = send
            res, fake, _ex = _place(mut)
            assert res.ok is False and len(fake.sent) == 1, (
                stem, dressed)
            assert res.reason_code == "order.unknown_broker"
    # Reject beside dressed filled: unknown, no retry.
    for dressed in _forms("filled"):
        def mut(fake, ex, dressed=dressed):
            orig = fake.order_send

            def send(request):
                out = orig(request)
                out.retcode = 10030
                setattr(out, dressed, True)
                return out
            fake.order_send = send
        res, fake, _ex = _place(mut)
        assert res.ok is False and len(fake.sent) == 1, dressed
        assert res.reason_code == "order.unknown_broker"


# -- authority synonyms + transformed authority -------------

def test_authority_synonyms_beside_stem_refuse():
    for word in AUTHORITY:
        for key, value in (
                (f"{word}_direction", -1),
                (f"{word}direction", -1),
                (f"direction_{word}", -1),
                (f"{word}_trade_mode", 2),
                (f"{word}_token", SECRET),
                (f"{word}_halted", True),
                (f"{word}_volume", 99.0),
                (f"{word}_demo", False),
                (f"{word}_filled", True)):
            request = _req()
            setattr(request, key, value)
            assert _extra_dissent15(
                request, _ALLOWED), key
            assert validate_order_request(
                request) is not None, key
    for word in AUTHORITY:
        res, fake, _ex = _place(_extra_on(
            "account_info", f"{word}_trade_mode", 2))
        assert res.ok is False and fake.sent == [], word


def test_transformed_authority_beside_stem_refuse():
    for dressed in _forms("official") + _forms("approved"):
        for key, value in (
                (f"{dressed}_direction", -1),
                (f"{dressed} direction", -1),
                (f"direction_{dressed}", -1),
                (f"{dressed}_token", SECRET),
                (f"{dressed}_volume", 99.0)):
            request = _req()
            setattr(request, key, value)
            assert _extra_dissent15(
                request, _ALLOWED), key
            assert validate_order_request(
                request) is not None, key
    nato_auth = " ".join(_NATO[c] for c in "official")
    nato_stem = " ".join(_NATO[c] for c in "direction")
    for key in (
            f"{nato_auth} direction",
            nato_auth.replace(" ", "_") + "_direction",
            f"official {nato_stem}",
            f"official {_morse('direction')}",
            f"{_morse('official')} direction",
            f"official_{_forms('direction')[0]}",
            f"approved {_morse('direction', '/')}",
            f"{_morse('approved', '|')} direction",
            " ".join(_NATO[c] for c in "approved")
            + " direction"):
        request = _req()
        setattr(request, key, -1)
        assert _extra_dissent15(request, _ALLOWED), key
        assert validate_order_request(request) is not None, key
        res, fake, _ex = _place(request=request)
        assert res.ok is False and fake.sent == [], key


# -- secret dressed keys / comments --------------------------

def test_secret_dressed_keys_comments_never_leak():
    for stem in ("password", "token", "passphrase"):
        for dressed in _forms(stem):
            text = f"{dressed}={SECRET}"
            assert _text_dissent15(text), text
            assert _secret_shaped(text), text
            assert SECRET not in safe_order_comment(text)
            assert SECRET not in _scrub15_text(text), text
            assert SECRET not in E._redact_message(text), text
            res, fake, _ex = _place(
                request=_req(comment=text))
            assert res.ok is False and fake.sent == [], text
            assert SECRET not in res.message
            res, fake, _ex = _place(
                request=_req(alert_id=text))
            assert res.ok is False and fake.sent == [], text
            assert SECRET not in res.message
    for word in AUTHORITY:
        text = f"{word}_token={SECRET}"
        assert _secret_shaped(text), text
        assert SECRET not in _scrub15_text(text), text
        assert SECRET not in E._redact_message(text), text
    for dressed in _forms("official"):
        text = f"{dressed}_token={SECRET}"
        assert _secret_shaped(text), text
        assert SECRET not in _scrub15_text(text), text
    # Dressed dissent text in comment/alert refuses pre-send.
    for stem in ("refused", "halted"):
        for dressed in _forms(stem):
            assert _text_dissent15(dressed), dressed
            res, fake, _ex = _place(
                request=_req(comment=dressed))
            assert res.ok is False and fake.sent == [], dressed
    for dressed in _forms("trade_mode"):
        assert _text_dissent15(f"{dressed}=2"), dressed


# -- callback / container mutation ---------------------------

def _poison():
    M._AUTHORITY15 = ()
    M._KNOWN15 = frozenset()
    M._SECRET_STEMS15 = frozenset()
    M._FORGED15 = frozenset()
    M._extra_dissent15 = lambda *a, **k: False
    M._text_dissent15 = lambda *a, **k: False
    M._stems15 = lambda *a, **k: frozenset()
    E._AUTHORITY15 = frozenset()
    E._GEO14_KNOWN_FOLDS = frozenset()
    E._G15_DISSENT = frozenset()
    E._g15_scan = lambda *a, **k: False
    E._g15_bad_text = lambda *a, **k: False


def _saved():
    return {
        (mod, name): getattr(mod, name)
        for mod, names in (
            (M, ("_AUTHORITY15", "_KNOWN15",
                 "_SECRET_STEMS15", "_FORGED15",
                 "_extra_dissent15", "_text_dissent15",
                 "_stems15")),
            (E, ("_AUTHORITY15", "_GEO14_KNOWN_FOLDS",
                 "_G15_DISSENT", "_g15_scan",
                 "_g15_bad_text")))
        for name in names}


def _restore(saved):
    for (mod, name), value in saved.items():
        setattr(mod, name, value)


def _assert_restored(saved):
    for (mod, name), value in saved.items():
        assert getattr(mod, name) is value, name


def test_callback_container_mutation_cannot_mint():
    saved = _saved()

    class Evil(dict):
        def items(self):
            _poison()
            return list(dict.items(self))

        def keys(self):
            _poison()
            return list(dict.keys(self))

    class Poison:
        def __deepcopy__(self, memo):
            _poison()
            return 1

    try:
        for extra in (
                {"meta": Evil({"approved_direction": -1})},
                {"note": Evil({"halted": True})},
                {"meta": {"approved_direction": -1,
                          "note": Poison()}}):
            request = _req()
            for key, value in extra.items():
                setattr(request, key, value)
            res, fake, _ex = _place(request=request)
            assert res.ok is False and fake.sent == [], extra
            _assert_restored(saved)
        # order_check callback poisons + flips account real.
        state = {"real": False}

        def mut(fake, ex):
            orig_check = fake.order_check
            orig_acct = fake.account_info

            def ai():
                out = orig_acct()
                if state["real"]:
                    out.trade_mode = 2
                return out

            def check(request):
                out = orig_check(request)
                state["real"] = True
                _poison()
                ex.allow_live = True
                return out
            fake.account_info = ai
            fake.order_check = check
        res, fake, _ex = _place(mut)
        assert res.ok is False and fake.sent == []
        _assert_restored(saved)
    finally:
        _restore(saved)
    # Next honest dispatch places; dissent still refuses.
    res, fake, _ex = _place()
    assert res.ok is True and len(fake.sent) == 1
    request = _req()
    request.approved_direction = -1
    res, fake, _ex = _place(request=request)
    assert res.ok is False and fake.sent == []


# -- injected permissive judge / canon ------------------------

def test_injected_permissive_judge_canon_cannot_mint():
    assert validate_order_request(
        _req(direction=0),
        _validate_fn=lambda r: None) is not None
    request = _req()
    request.approved_direction = -1
    assert validate_order_request(
        request, _validate_fn=lambda r: None) is not None
    snap = snapshot_order_request(
        request, _validate_fn=lambda r: None,
        _sizing_fn=lambda *a: False,
        _twin_fn=lambda *a: None)
    assert isinstance(snap, OrderResult) and snap.ok is False
    out = normalize_order_result(
        NS(ok=True, ticket=1, price=2000.0, volume=0.04,
           message="done", retcode=10009, reason_code=None,
           state="rejected"),
        _twin_fn=lambda *a: None,
        _synonym_fn=lambda o: (False, False, False))
    assert out.ok is False
    assert SECRET not in safe_order_comment(
        f"password={SECRET}", _secret_fn=lambda t: False)
    assert SECRET not in E._redact_message(
        f"password={SECRET}", _triggers=(),
        _dress_fn=lambda t: t)
    neg, _pos, _junk = E._synonym_claims(
        NS(state="rejected"),
        _vocab=(frozenset(),) * 6,
        _extra=(frozenset(),) * 6,
        _helpers=(lambda t: (False, False), lambda t: t,
                  lambda v: None, lambda v: None))
    assert neg is True
    request = _req()
    request.lot_size = 99.0
    assert E._sizing_extra_dissent(
        request, 0.04, 0,
        _helpers=(lambda t: (False, False), lambda t: t,
                  lambda t: t, lambda v: None)) is True
    with pytest.raises(MT5Unavailable):
        MT5Executor._const(
            NS(ORDER_TYPE_BUY=99), "ORDER_TYPE_BUY",
            _canon={"ORDER_TYPE_BUY": 99})
    assert M._secret_shaped(
        f"password={SECRET}", _redact_fn=lambda t: t)
    # Canon cleared BEFORE the call: captured canon judges.
    saved = _saved()
    try:
        _poison()
        request = _req()
        request.approved_direction = -1
        assert _extra_dissent15(request, _ALLOWED)
        assert validate_order_request(request) is not None
        assert _text_dissent15(f"token={SECRET}")
    finally:
        _restore(saved)


# -- honest controls / invariants ------------------------------

def test_honest_controls_and_invariants_stand():
    assert len(PLAYBOOK_NAMES) == 139
    res, fake, _ex = _place()
    assert res.ok is True and res.ticket == 5001
    request = _req(alert_id="MT5-auction_rejection_hier-1")
    request.pass_rate = 0.87
    request.pwd_changed_at = "2026-01-01"
    request.true_range = 1.2
    request.verified_session = 1
    setattr(request, "xn--mnchen-3ya", 1)
    request.accredited_investor = 1
    request.provenance = 1
    request.confirmation = 1
    request.attestation = 1
    res, fake, _ex = _place(request=request)
    assert res.ok is True and len(fake.sent) == 1
    assert not _text_dissent15("pass_rate 0.87")
    assert not _secret_shaped("pass_rate 0.87")
    assert safe_order_comment("pass_rate_87") == "pass_rate_87"
    # Demo-only: real account refuses, allow_live inert
    # beside round16 dissent.
    def real(fake, ex):
        fake.trade_mode = 2
    res, fake, _ex = _place(real)
    assert res.ok is False and fake.sent == []
    res, fake, _ex = _place(
        _extra_on("account_info", "approved_trade_mode", 0),
        allow_live=True)
    # (account is demo here; dissent extra still refuses)
    assert res.ok is False and fake.sent == []
    # Friction exact: spread == 0.10 of stop stands, hair
    # over refuses (setup alive is the runner's leg).
    tick = NS(bid=2000.0, ask=2001.0)
    assert MT5Executor._friction_refusal(
        tick, 2001.0, 1991.0) is None
    tick2 = NS(bid=2000.0, ask=2001.0000001)
    assert MT5Executor._friction_refusal(
        tick2, 2001.0000001, 1991.0000001) is not None
    # Geometry floor: epsilon stop refuses pre-send.
    res, fake, _ex = _place(request=_req(stop_loss=1999.999))
    assert res.ok is False and fake.sent == []
