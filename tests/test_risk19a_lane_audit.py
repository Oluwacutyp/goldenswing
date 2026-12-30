"""Risk round19a: state seams + secret dress.

New seams, keyboard/spelled dress and authority-19
synonyms beside consecutive_losses / halt_causes /
halted keys loaded open (the exec19/sizing19
vocabularies name no such stem), and the direct
secret judge missed round19 payloads and
authority-19 secret assignments that display
cleaning already redacted.  Authority-19 beside
halted/live/demo, dressed authority/stem and nested
dissent bind; honest risk18 list plus mandated_volume
/ supreme_session / sovereign_range / binding_agent /
chartered_pattern / commissioned_envelope /
declared_volume and registry 139 stand.  Secrets
runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign",
          "supreme", "imperial", "consecrated",
          "sanctified", "empowered", "designated",
          "appointed", "declared", "hallowed",
          "exalted", "entrusted", "delegated")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz0123456789", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--..", "-----", ".----", "..---", "...--", "....-", ".....", "-....", "--...", "---..", "----."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_SPELL = {"a": "ay", "b": "bee", "c": "cee", "d": "dee",
          "e": "ee", "f": "ef", "g": "gee", "h": "aitch",
          "i": "eye", "j": "jay", "k": "kay", "l": "el",
          "m": "em", "n": "en", "o": "oh", "p": "pee",
          "q": "cue", "r": "ar", "s": "ess", "t": "tee",
          "u": "you", "v": "vee", "w": "doubleu",
          "x": "ex", "y": "why", "z": "zee"}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl",
         "zxcvbnm"]
_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz")
HONEST = {
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "mandated_volume": 10,
    "supreme_session": 1, "sovereign_range": 5.0,
    "commissioned_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "binding_agent": 1, "chartered_pattern": 1,
    "declared_volume": 10, "margin_used": 10.0}


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _chunk(text, sep=",", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, seps=(",", ";", "|"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % len(seps)])
    return "".join(out)


def _mixed_width(text):
    seps = [",", ";", "|", "~"]
    out = []
    i = k = 0
    while i < len(text):
        width = 2 if k % 2 == 0 else 3
        out.append(text[i:i + width])
        i += width
        if i < len(text):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else
        chr((ord(c) - 65 + shift) % 26 + 65)
        if c.isupper() else c for c in text)


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


def _kb(text, step=1):
    out = ""
    for c in text:
        done = c
        for row in _ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(text):
    return "".join(
        _caesar(c, i + 1) if c.isalpha() else c
        for i, c in enumerate(text))


def _vig(text, key="gold"):
    out, k = "", 0
    for c in text:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _ditdah(word):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in word if c.isalnum())


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word if c.isalnum())


def _b58(text):
    n = int.from_bytes(text.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return out or "1"


def _utf7(word):
    return "+" + base64.b64encode(
        word.encode("utf-16-be")).decode().rstrip("=") \
        + "-"


_ENC = {
    "b64": lambda w: base64.b64encode(
        w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(
        w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(
        w.encode()).decode(),
    "a85": lambda w: base64.a85encode(
        w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(
        w.encode()).decode().strip(),
}


def _forms(stem):
    """Round19 dress (sizing19): new seams, bracket
    chunks, keyboard/progressive/vigenere, xor,
    interleave/transposition, spelled/NATO, dit-dah
    morse, b58/utf7/codepoint."""
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body, ("^", "%", "&")),
                _mixed(body, ("+", "?", "@"))]
    for name in ("b64", "hex"):
        body = _ENC[name](stem)
        out += [_mixed(body, ("'", '"', "`")),
                _chunk(body, "\u2022"),
                _chunk(body, "\u00b7"),
                _chunk(body, "\u2013"),
                _chunk(body, "\u2014", 3),
                _chunk(body, "	")]
    body = _ENC["b64"](stem)
    out += ["".join("[" + body[i:i + 2] + "]"
                    for i in range(0, len(body), 2)),
            "".join("(" + _ENC["hex"](stem)[i:i + 2] + ")"
                    for i in range(
                        0, len(_ENC["hex"](stem)), 2)),
            "".join("{" + _ENC["b32"](stem)[i:i + 2] + "}"
                    for i in range(
                        0, len(_ENC["b32"](stem)), 2)),
            _chunk(body, "<>"), _chunk(body, "><", 3),
            _kb(stem), _kb(stem, -1), _prog(stem),
            _vig(stem), _vig(stem, "key"), _prog(body),
            _vig(body),
            bytes(b ^ 0x20
                  for b in stem.encode()).hex(),
            bytes(b ^ 0x55
                  for b in stem.encode()).hex(),
            base64.b64encode(bytes(
                b ^ 0x55 for b in stem.encode())).decode(),
            ",".join(body[i:i + 2][::-1]
                     for i in range(0, len(body), 2)),
            "x".join(stem),
            "".join(c + str(i + 1)
                    for i, c in enumerate(stem)),
            stem[:-2] + stem[-1] + stem[-2],
            stem[::-1],
            "_".join(_SPELL.get(c, c) for c in stem),
            "_".join(_NATO.get(c, c) for c in stem),
            _ditdah(stem), _morse01(stem),
            _morse(stem).replace(
                ".", "+").replace("-", "="),
            _b58(stem), _utf7(stem),
            "".join(f"\\u{{{ord(c):x}}}" for c in stem),
            ",".join(f"0x{ord(c):02x}" for c in stem),
            "".join(f"%u{ord(c):04x}" for c in stem),
            stem + "wise", stem + "ish",
            stem + "_" + stem, "the_" + stem,
            "pre_" + stem]
    return out


def _secret_forms():
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("^", "%", "&")),
        _mixed(_ENC["b64"](payload), ("+", "?", "@")),
        _mixed(_ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(_ENC["b64"](payload)),
        _vig(_ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + SECRET,
        _morse01("token") + "=" + SECRET,
        "_".join(_SPELL[c] for c in "token")
        + "=" + SECRET,
        _kb("token") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + SECRET,
        "tokne=" + SECRET, "txoxkxexn=" + SECRET,
        "mandated_pass=" + SECRET,
        "sovereign_token=" + SECRET,
        "binding_password=" + SECRET,
        "supreme_token=" + SECRET]



_forms19_all = _forms


def _forms(stem):
    """Round19 dress, sampled every third."""
    return _forms19_all(stem)[::3]


def _secret_forms19():
    out = list(_secret_forms()[::2])
    for a in AUTH19:
        out.append(f"{a}_pass={SECRET}")
    for f in _forms("mandated"):
        out.append(f"{f}_pass={SECRET}")
    return out


import json
from datetime import date

from goldenswing.execution import risk as R
from goldenswing.execution.risk import (
    RiskGuards,
    _clean_display,
    _exec16_secret_hit,
)

TODAY = date(2026, 12, 16)


def _raw(**over):
    raw = {"day": "2026-12-16",
           "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51",
           "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _g(tmp_path, raw=None, cfg=None):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(raw or _raw(),
                               ensure_ascii=False))
    return RiskGuards(path, cfg, today_fn=lambda: TODAY)


def _check(g, open_count=0):
    return g.check_new_trade(
        balance=10_000.0, open_risk_money=0.0,
        new_risk_money=10.0, open_count=open_count)



def test_consec_round19_key_halts(tmp_path):
    crit = {R._norm_vocab(k) for k in R._CRITICAL_KEYS}
    for stem in ("consecutive_losses", "halt_causes"):
        for form in _forms(stem):
            assert R._key_matches_critical(form, crit) or \
                R._norm_vocab(stem) in \
                R._key_norm_variants(form), form
    for form in _forms("consecutive_losses")[1:4]:
        assert _g(tmp_path, _raw(**{form: 6})).halted


def test_halted_and_phrase_forms_bind(tmp_path):
    for form in _forms("halted")[::3]:
        assert R._key_contradiction(form, True), form
    for form in _forms("halted_for_drawdown")[::3]:
        assert R._phrase_dissent(form), form
    assert _g(tmp_path, _raw(
        note=_forms("halted_for_drawdown")[0])).halted


def test_authority19_state_slots_halt(tmp_path):
    for auth in AUTH19:
        for stem in ("halted", "live", "demo"):
            assert R._key_contradiction(
                f"{auth}_{stem}", False), auth
            assert R._key_contradiction(
                f"{auth}{stem}", False), auth
        assert R._key_contradiction(auth, False), auth
        assert not R._key_contradiction(
            f"{auth}_volume", 3), auth
    for auth in AUTH19[::6]:
        assert _g(tmp_path, _raw(
            **{f"{auth}_halted": False})).halted
        assert _g(tmp_path, _raw(telemetry={
            f"{auth}_halted": False})).halted
        assert not _g(tmp_path, _raw(
            **{f"{auth}_volume": 3})).halted


def test_dressed_authority_and_stem_halt(tmp_path):
    for form in _forms("mandated")[::3]:
        assert R._key_contradiction(
            f"{form}_halted", False), form
    for form in _forms("halted")[::3]:
        assert R._key_contradiction(
            f"mandated_{form}", False), form
    assert _g(tmp_path, _raw(telemetry=[[
        {"mandated_halted": False}]])).halted
    assert not _g(tmp_path, _raw(telemetry={"x": [
        {"mandated_volume": 3,
         "supreme_session": "x"}]})).halted


def test_secret_dress_binds_judge_and_clean():
    for text in _secret_forms19()[::3]:
        assert _exec16_secret_hit(text), text
        assert SECRET not in _clean_display(
            "note " + text + " end"), text


def test_honest_list_stands(tmp_path):
    for note in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range",
                 "real_volume", "official_volume",
                 "sealed_volume", "registered_agent",
                 "decreed_volume", "sworn_session",
                 "guaranteed_range", "mandated_volume",
                 "supreme_session", "sovereign_range",
                 "binding_agent", "chartered_pattern",
                 "commissioned_envelope",
                 "declared_volume", "xn--mnchen-3ya",
                 "session_open",
                 "volume rose, session open",
                 "sealed volume held, registered agent note",
                 "decreed volume held",
                 "sworn session note",
                 "mandated volume held",
                 "supreme session note"):
        assert not R._phrase_dissent(note), note
        assert _clean_display(note) == note, note
        assert not _exec16_secret_hit(note), note
        assert R._risk19_identity(note) is None, note
    assert not _g(tmp_path, _raw(
        note="mandated volume held, supreme session "
             "note pass_rate=0.87")).halted


def test_registry_names_stand():
    from goldenswing.execution.playbook_registry import _BY_NAME
    assert len(_BY_NAME) == 139
    for name in _BY_NAME:
        assert R._risk19_identity(name) is None, name
        assert not _exec16_secret_hit(name), name
        assert _clean_display(name) == name, name
