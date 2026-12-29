"""Order round19 slice C audit: tick_manager ladder.

Round19 probed on fa8e7d5d: new seams, bracket
chunks, keyboard/progressive/vigenere, xor,
interleave/transposition, spelled/NATO, dit-dah
morse, b58/utf7/codepoint dress of
filled/false/hotscalp, authority-19 synonyms
(mandated..delegated) beside filled/lots/ticket/magic/
price/comment/position/sl/tp and playbook identity,
dressed authority-19 twins, and secret label dress.
Honest pass_rate/pwd_index/token_count/true_range/
sealed/mandated volume, supreme_session,
sovereign_range, binding_agent, chartered_pattern,
commissioned_envelope, declared_volume,
sworn_session, registered_agent, xn--mnchen-3ya, session_open, comma
prose, all 139 registry names, ladder hairs and honest
order values at true scale stand.  Demo-only; fake
credential only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
from types import SimpleNamespace as NS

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
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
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
        for c in word if c.isalpha())


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word if c.isalpha())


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
    """Round19 dress, sampled every third (order18)."""
    return _forms19_all(stem)[::3]


import pytest

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.execution.tick_manager import (
    TickAction,
    TickConfig,
    TickManager,
    _flag,
    _pb,
    layer_identity,
)


def _req(**extra):
    req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.10,
        stop_loss=3995.0, entry_ref=4000.0,
        targets=[4010.0], atr=5.0)
    for key, value in extra.items():
        setattr(req, key, value)
    return req


def _open(tm=None, ticket=7, **kw):
    tm = tm or TickManager()
    pos = tm.open(ticket=ticket, request=_req(**kw),
                  fill_price=4000.0, entry_bar=1)
    return tm, pos


def test_round19_dressed_flag_playbook_layer():
    for form in _forms("filled"):
        tm, pos = _open(**{form: False})
        assert tm.tickets() == [] and pos.closed, form
    for form in _forms("false"):
        assert _flag(form) is False, form
    for form in _forms("hotscalp"):
        assert _pb(form) == _pb("hot_scalp"), form
    assert layer_identity("layer1") == layer_identity(
        _chunk(base64.b64encode(b"layer").decode())
        + "1")


def test_authority19_order_stems():
    for auth in AUTH19:
        tm, pos = _open(**{f"{auth}_filled": False})
        assert tm.tickets() == [] and pos.closed, auth
        assert _pb(f"{auth}_hot_scalp") == _pb("hot_scalp")
        for stem, value in (("lots", 50), ("ticket", 99),
                            ("magic", 99), ("price", 1),
                            ("comment", "x"),
                            ("position", 99), ("sl", 1),
                            ("tp", 1)):
            tm, pos = _open(**{f"{auth}_{stem}": value})
            assert tm.tickets() == [] and pos.closed, (
                auth, stem)
        tm, pos = _open(**{auth: False})
        assert tm.tickets() == [] and pos.closed, auth
        if auth != "credentialed":
            tm, pos = _open(**{f"{auth}_volume": 50})
            assert tm.tickets() == [7]                 and not pos.closed, auth


def test_dressed_authority19_twins():
    for form in _forms("mandated"):
        tm, pos = _open(**{form + "_filled": False})
        assert tm.tickets() == [] and pos.closed, form
    tm, pos = _open(**{
        f"{_caesar('mandated')}_{_caesar('filled')}":
        False})
    assert tm.tickets() == [] and pos.closed
    blob = _chunk(base64.b85encode(b"filled").decode(),
                  "~")
    tm, pos = _open(**{f"mandated_{blob}": False})
    assert tm.tickets() == [] and pos.closed


def test_round19_secret_never_books():
    for text in _secret_forms():
        tm, pos = _open(note=text)
        assert tm.tickets() == [] and pos.closed, text[:40]
        assert TickManager.planned_stop(
            _req(note=text)) == 0.0, text[:40]


def test_plan_apply_ladder_authority19():
    tm, _pos = _open()
    assert tm.attach_narrative_plan(7, {
        "tp1_r": 1.0, "tp1_pct": 0.5,
        "mandated_lots": 50}) is False
    assert tm.narrative_plan(7) is None
    tm, pos = _open()
    act = TickAction("partial", level=4010.0,
                     volume=0.05, reason="partial")
    object.__setattr__(act, "mandated_ticket", 99)
    tm.apply(7, act)
    assert pos.volume == 0.10 and not pos.partial_done
    tm = TickManager()
    pos = tm.open(
        ticket=7, request=_req(), fill_price=4000.0,
        entry_bar=1,
        ladder_tiers=[(1.0, 0.5,
                       {"mandated_filled": False})])
    actions = tm.on_tick(7, 4010.0)
    assert not any(a.kind == "partial" for a in actions)
    assert pos.volume == 0.10


def test_nested_descriptor_dissent():
    tm, pos = _open(meta={"a": NS(mandated_filled=False)})
    assert tm.tickets() == [] and pos.closed

    def mutating():
        lst = ["ok"]

        class Evil:
            @property
            def note(self):
                lst.append({"mandated_filled": False})
                return "ok"

        return {"a": lst, "b": Evil()}

    tm, pos = _open(meta=mutating())
    assert tm.tickets() == [] and pos.closed


def test_honest_controls_registry_ladder():
    tm, pos = _open(
        pass_rate=0.95, pwd_index=3, token_count=42,
        true_range=1.2, sealed_volume=10,
        mandated_volume=10, supreme_session=1,
        sovereign_range=5.0, binding_agent=1,
        chartered_pattern=1, commissioned_envelope=1,
        declared_volume=10, sworn_session=1,
        registered_agent=1, session_open=1,
        note="volume rose, session open xn--mnchen-3ya "
             "pass_rate=0.95 true_range=1.2")
    assert tm.tickets() == [7]
    assert not pos.closed and pos.volume == 0.10
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        tm, pos = _open(**{name: 1.0})
        assert tm.tickets() == [7], name
    cfg = TickConfig()
    assert cfg.breakeven_trigger_r == 1.0
    assert cfg.partial_tiers == ((1.0, 0.5), (2.0, 0.25),
                                 (3.0, 0.25))
    assert cfg.tier_min_volume == 0.03
    tm = TickManager()
    pos = tm.open(ticket=7, request=_req(),
                  fill_price=4000.0, entry_bar=1,
                  ladder_tiers=[(1.0, 0.5)])
    actions = tm.on_tick(7, 4010.0)
    partials = [a for a in actions if a.kind == "partial"]
    assert len(partials) == 1
    assert partials[0].volume == pytest.approx(0.05)
