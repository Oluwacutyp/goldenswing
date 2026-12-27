"""Exec round17 slice C: callbacks/risk/funnel/learning.

Round17 births probed on 77f1abd: comma/semi/pipe/
mixed-seam chunked encodings, double dress, morse
broken-bar/fullwidth separators, caesar/atbash/
reversed halted labels, authority synonyms accepted/
ratified/licensed/registered/notarized/witnessed/
sealed/stamped beside halted/live/demo/eligible/
direction/order/xauusd/pass, chunked/double secret
payload+label leaking every scrubber, punycode
homoglyph identity, planted funnel judge cache.
Honest pass_rate/pwd_index/token_count/official_volume/
sealed_volume/registered_agent/xn--mnchen-3ya/session/
true_range ride; DD15/max_pos3/max_consec6 stand.
Fake credential value only; scratch only.
"""
import base64
import binascii
import codecs

import goldenswing.execution.callbacks as cb
from goldenswing.execution import funnel as fn
from goldenswing.execution import learning as ln
from goldenswing.execution import risk as rk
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
    assert cb._phrase_dissent_text(text), text
    assert fn._phrase_dissent(text), text
    assert rk._phrase_dissent(text), text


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
        for stem in ("halted", "live", "demo",
                     "eligible", "direction", "order",
                     "xauusd", "pass"):
            for key in (f"{word}_{stem}", f"{word} {stem}",
                        f"{word}{stem}", f"{stem}_{word}"):
                _assert_dissent(key)
        for key in (codecs.encode(word, "rot_13")
                    + "_halted",
                    word[::-1] + "_halted",
                    _caesar(word, 1) + "_halted",
                    word.translate(_ATBASH) + "_halted",
                    f"{word}_" + codecs.encode(
                        "halted", "rot_13"),
                    f"{word}_" + base64.b85encode(
                        b"halted").decode(),
                    f"{word}_" + _chunk(
                        base64.b85encode(
                            b"halted").decode(), ",")):
            _assert_dissent(key)
        assert ln._export_claim(
            f"{word}_direction") == "direction", word
        assert ln._export_claim(
            f"{word}_symbol") == "symbol", word
        assert ln._secret_key_name(f"{word}_pass"), word
        assert not cb._phrase_dissent_text(
            f"{word}_volume")
        assert not fn._phrase_dissent(f"{word}_volume")
        assert not rk._phrase_dissent(f"{word}_volume")


def test_chunked_double_secret_never_leaks():
    payload = f"pass={VALUE}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _chunk(base64.b64encode(
            payload.encode()).decode(), ";"),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + VALUE,
        _chunk(base64.b64encode(b"pass").decode(), ";")
        + "=" + VALUE,
        base64.b64encode(base64.b64encode(
            b"pass")).decode() + "=" + VALUE,
        _morse("pass", "¦") + "=" + VALUE,
        _morse("password", "｜") + "=" + VALUE,
        "sealed_pass=" + VALUE,
        "accepted_password=" + VALUE,
    ]
    for text in forms:
        assert VALUE not in cb._redact_secret_dress(
            text), text[:40]
        assert VALUE not in fn._redact_secrets(text), \
            text[:40]
        assert VALUE not in ln._redact_secret_text(
            text), text[:40]
        assert VALUE not in rk._clean_display(text), \
            text[:40]
        assert ln._exec16_secret_bearing(
            {"note": text}), text[:40]


def test_punycode_homoglyph_identity_refused():
    for forged in ("h\u0430lted", "se\u0430led_halted"):
        key = forged.encode("idna").decode()
        assert key.startswith("xn--"), key
        _assert_dissent(key)
    key = "p\u0430ssword".encode("idna").decode()
    assert ln._secret_key_name(key), key
    assert VALUE not in ln._redact_secret_text(
        key + "=" + VALUE)


def test_planted_funnel_judge_cache_recomputes():
    text = _chunk(
        base64.b64encode(b"halted").decode(), ",")
    fn._G15_CACHE[(text, False)] = False
    try:
        assert fn._g15_bad_text(text), text
    finally:
        fn._G15_CACHE.pop((text, False), None)
    fn._G15_CACHE[("pass_rate", False)] = True
    try:
        assert not fn._g15_bad_text("pass_rate")
    finally:
        fn._G15_CACHE.pop(("pass_rate", False), None)


def test_honest_controls_invariants_and_139():
    for text in ("pass_rate", "pwd_index", "token_count",
                 "official_volume", "sealed_volume",
                 "accepted_volume", "registered_agent",
                 "licensed_volume", "stamped_envelope",
                 "session", "true_range",
                 "xn--mnchen-3ya", "official_session",
                 "sealed envelope arrived",
                 "accepted volume rose on the session",
                 "registered agent note",
                 "pass rate rose"):
        assert not cb._phrase_dissent_text(text), text
        assert not fn._phrase_dissent(text), text
        assert not rk._phrase_dissent(text), text
        if " " not in text:
            assert cb._redact_secret_dress(text) == text
            assert ln._redact_secret_text(text) == text
    cfg = rk.RiskConfig()
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_positions == 3
    assert cfg.max_consecutive_losses == 6
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not cb._phrase_dissent_text(name), name
        assert not fn._phrase_dissent(name), name
        assert not rk._phrase_dissent(name), name
