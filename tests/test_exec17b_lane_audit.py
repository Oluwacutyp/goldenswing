"""Exec round17 slice B: MT5 order path (executor+mt5).

Round17 births probed on 77f1abd: comma/mixed-seam
chunked encodings, morse broken-bar/fullwidth
separators, caesar/atbash/reversed halted labels,
authority synonyms accepted/ratified/licensed/
registered/notarized/witnessed/sealed/stamped beside
demo/live/halted/direction/pass, chunked/double
secret payload+label, punycode homoglyph identity,
planted mt5 judge cache.  Honest pass_rate/pwd_index/
token_count/official_volume/sealed_volume/
xn--mnchen-3ya/session/true_range and 139 names ride.
Fake credential value only; scratch only.
"""
import base64
import binascii
import codecs
from types import SimpleNamespace as NS

from goldenswing.execution import executor as E
from goldenswing.execution import mt5 as M
from goldenswing.execution.executor import (
    OrderRequest,
    validate_order_request,
)
from goldenswing.execution.mt5_config import (
    EXECUTE_PLAYBOOK_NAMES,
)

VALUE = "zx9q-4815-wobble"
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text)


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), 4):
        if i:
            out += seps[(i // 4 - 1) % 4]
        out += text[i:i + 4]
    return out


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _forms(stem):
    out = []
    for enc in (base64.b85encode, base64.a85encode,
                base64.b64encode, base64.b32encode):
        blob = enc(stem.encode()).decode()
        out += [_chunk(blob, ","), _chunk(blob, ";"),
                _chunk(blob, "|"), _mixed(blob),
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ","),
                blob[:3] + "," + blob[3:7] + ","
                + blob[7:]]
    uu = binascii.b2a_uu(stem.encode()).decode().strip()
    out += [_chunk(uu, ","), _chunk(uu, ";"),
            _chunk(uu, "|"), _mixed(uu)]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _chunk(hx, ";"),
            _mixed(hx),
            base64.b64encode(hx.encode()).decode()]
    return out


def _assert_dissent(text):
    assert E._g15_bad_text(text), text
    assert M._text_dissent15(text), text
    assert M._extra_dissent15({"note": text}), text


def _req(**kw):
    base = {"alert_id": "T1", "symbol": "XAUUSD",
            "direction": 1, "order_kind": "market",
            "volume": 0.10, "stop_loss": 1990.0,
            "take_profit": 2020.0, "order_price": 0.0,
            "magic": 260101, "is_layer": False}
    base.update(kw)
    return NS(**base)


def test_chunk_seams_double_and_transforms_refused():
    for text in _forms("halted"):
        _assert_dissent(text)
    for sep in ("¦", "｜", "¦ ", " ｜ "):
        _assert_dissent(_morse("halted", sep))
    for text in (_caesar("halted", 1),
                 _caesar("halted", 25),
                 "halted".translate(_ATBASH),
                 "halted"[::-1],
                 codecs.encode("halted", "rot_13")):
        _assert_dissent(text)


def test_authority_synonyms_beside_stem_refused():
    for word in SYNONYMS:
        for stem in ("demo", "live", "halted",
                     "direction", "entry", "order",
                     "xauusd", "eligible", "pass"):
            for key in (f"{word}_{stem}", f"{word} {stem}",
                        f"{word}{stem}", f"{stem}_{word}"):
                assert M._text_dissent15(key), key
                assert stem in E._exec16_stem_readings(
                    key), key
            _assert_dissent(f"{word}_{stem}")
        for key in (codecs.encode(word, "rot_13")
                    + "_demo",
                    word[::-1] + "_demo",
                    _caesar(word, 1) + "_demo",
                    word.translate(_ATBASH) + "_demo",
                    f"{word}_" + codecs.encode(
                        "demo", "rot_13"),
                    f"{word}_" + base64.b85encode(
                        b"demo").decode(),
                    f"{word}_" + _chunk(
                        base64.b85encode(
                            b"demo").decode(), ",")):
            _assert_dissent(key)
        assert not M._text_dissent15(f"{word}_volume")
        assert not E._g15_bad_text(f"{word}_volume")
    # Dressed synonym extra on the request itself.
    request = _req()
    request.sealed_direction = -1
    assert validate_order_request(request) is not None
    request = _req()
    request.accepted_demo = True
    assert validate_order_request(request) is not None


def test_chunked_double_secret_never_leaks():
    payload = f"pass={VALUE}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + VALUE,
        base64.b64encode(base64.b64encode(
            b"pass")).decode() + "=" + VALUE,
        _morse("pass", "¦") + "=" + VALUE,
        _morse("password", "｜") + "=" + VALUE,
        "sealed_pass=" + VALUE,
        "accepted_password=" + VALUE,
    ]
    for text in forms:
        assert VALUE not in E._redact_message(text), \
            text[:40]
        assert M._secret_shaped(text), text[:40]
        assert M._text_dissent15(text), text[:40]
        assert E._g15_bad_text(text), text[:40]


def test_punycode_homoglyph_identity_refused():
    for forged, stem in (("h\u0430lted", "halted"),
                         ("se\u0430led_demo", "demo"),
                         ("p\u0430ssword", "password")):
        key = forged.encode("idna").decode()
        assert key.startswith("xn--"), key
        _assert_dissent(key)
        assert stem in E._exec16_stem_readings(key), key


def test_planted_mt5_judge_cache_recomputes():
    text = _chunk(
        base64.b64encode(b"halted").decode(), ",")
    M._G15_CACHE[(text, False)] = False
    try:
        assert M._g15_bad_text(text), text
    finally:
        M._G15_CACHE.pop((text, False), None)
    M._G15_CACHE[("pass_rate", False)] = True
    try:
        assert not M._g15_bad_text("pass_rate")
    finally:
        M._G15_CACHE.pop(("pass_rate", False), None)


def test_honest_controls_and_139():
    for text in ("pass_rate", "pwd_index", "token_count",
                 "official_volume", "sealed_volume",
                 "accepted_volume", "registered_agent",
                 "xn--mnchen-3ya", "session",
                 "true_range", "official_session",
                 "sealed envelope arrived",
                 "accepted volume rose"):
        assert not E._g15_bad_text(text), text
        assert not M._text_dissent15(text), text
        if text not in ("pwd_index", "token_count"):
            assert not M._secret_shaped(text), text
    assert not M._secret_shaped("pwd_index=3")
    assert not M._secret_shaped("token_count=12")
    assert validate_order_request(_req()) is None
    request = _req()
    request.pass_rate = 0.87
    request.pwd_index = 3
    request.token_count = 12
    request.sealed_volume = 1.0
    assert validate_order_request(request) is None
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not E._g15_bad_text(name), name
        assert not M._text_dissent15(name), name
    assert OrderRequest is not None
