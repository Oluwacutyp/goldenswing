"""Order round19 slice B audit: manager/management/
reconcile.

Round19 probed on fa8e7d5d: new seams, bracket
chunks, keyboard/progressive/vigenere, xor,
interleave/transposition, spelled/NATO, dit-dah
morse, b58/utf7/codepoint dress of
stoploss/stillopen/tp1/verdict, authority-19 synonyms
(mandated..delegated) beside stop/volume/lots/ticket/
magic/price/comment/position/demo and tp1/risk legs,
dressed authority-19 twins, and secret label dress.
Honest pass_rate/pwd_index/token_count/true_range/
real/official/sealed/mandated volume (agreeing where a
volume leg is exact, telemetry elsewhere;
credentialed_volume stays refused, credential secret
stem), supreme_session, sovereign_range,
binding_agent, chartered_pattern, commissioned_
envelope, declared_volume, sworn_session,
registered_agent,
xn--mnchen-3ya, session_open, comma prose, bare
authority agreeing, all 139 registry names and honest
order values at true scale stand.  Fake credential
only, runtime-assembled.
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


import json

import pytest

from goldenswing.execution import manager as mgrmod
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import (
    ExitEvent,
    ExitStepper,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.live import management as mg
from goldenswing.live import reconcile as rc


def _req(**kw):
    req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.01,
        entry_ref=2000.0, stop_loss=1990.0,
        take_profit=2020.0)
    for key, value in kw.items():
        setattr(req, key, value)
    return req


def _open(req):
    return ExitStepper().open(
        ticket=7, request=req, fill_price=2000.0,
        entry_bar=1)


_PLAN = {"confirm_kind": "clean", "breakeven_at_r": 1.0,
         "tp1": 2010.0, "tp1_r": 1.0, "tp1_pct": 0.5,
         "tp2": 2020.0, "tp2_r": 2.0, "tp2_pct": 0.25,
         "time_stop_h1": 12, "trail_step_atr": 0.5}


def _eval(plan, **kw):
    args = {"plan": plan, "direction": 1,
            "entry_price": 2000.0, "stop": 1990.0,
            "current_price": 2012.0, "elapsed_h1": 1,
            "atr": 10.0}
    args.update(kw)
    return mg.evaluate_management(**args)


def _no_favour(action):
    return (action.breakeven is False
            and action.partials == []
            and action.new_sl is None
            and action.upgraded is False)


_CLEAR = {"v": 1, "seq": 2, "type": "review",
          "event": "divergence_cleared",
          "trade_id": "t1"}


def test_manager_round19_dressed_stems():
    for form in _forms("stoploss"):
        assert _open(_req(**{form: 1900.0})).closed, form
    for form in _forms("stillopen"):
        assert _open(_req(note=form)).closed, form


def test_manager_authority19_order_stems():
    for auth in AUTH19:
        assert _open(_req(
            **{f"{auth}_stop_loss": 1900.0})).closed, auth
        assert not _open(_req(
            **{f"{auth}_stop_loss": 1990.0})).closed, auth
        assert _open(_req(
            **{f"{auth}_volume": 1.0})).closed, auth
        if auth != "credentialed":
            assert not _open(_req(
                **{f"{auth}_volume": 0.01})).closed, auth
        assert _open(_req(
            **{f"{auth}_lots": 50})).closed, auth
        assert not _open(_req(
            **{f"{auth}_lots": 0.01})).closed, auth
        assert _open(_req(
            **{f"{auth}_ticket": 99})).closed, auth
        assert not _open(_req(
            **{f"{auth}_ticket": 7})).closed, auth
        assert _open(_req(
            **{f"{auth}_magic": 99})).closed, auth
        assert _open(_req(
            **{f"{auth}_price": 1900.0})).closed, auth
        assert not _open(_req(
            **{f"{auth}_price": 2000.0})).closed, auth
        assert _open(_req(
            **{f"{auth}_comment": "x"})).closed, auth
        assert _open(_req(
            **{f"{auth}_position": 99})).closed, auth
        assert _open(_req(
            **{f"{auth}_demo": False})).closed, auth
        assert _open(_req(**{auth: False})).closed, auth
        assert not _open(_req(**{auth: True})).closed, auth
        assert SECRET not in _open(_req(
            alert_id=f"{auth}_pass={SECRET}")).alert_id


def test_manager_dressed_authority19_step_apply():
    for form in _forms("mandated"):
        assert _open(_req(
            **{form + "_stop_loss": 1900.0})).closed, form
    assert _open(_req(**{
        f"{_caesar('mandated')}_{_caesar('stoploss')}":
        1900.0})).closed
    pos = _open(_req())
    bar = {"open": 2000.0, "high": 2025.0,
           "low": 1995.0, "close": 2010.0,
           "mandated_high": 3000.0}
    assert ExitStepper().step(pos, bar, 2) == []
    assert pos.partial_done is False
    pos = _open(_req())
    event = ExitEvent("close", "stop", 0.01, 1990.0)
    event.mandated_filled = False
    ExitStepper.apply(pos, event)
    assert pos.closed is False and pos.volume == 0.01


def test_management_round19_authority_twins():
    for form in _forms("tp1"):
        if form == "tp1":
            continue
        assert _no_favour(
            _eval({**_PLAN, form: 1900.0})), form
    for auth in AUTH19:
        assert _no_favour(_eval(
            {**_PLAN, f"{auth}_tp1": 1900.0})), auth
        assert _eval({**_PLAN, f"{auth}_tp1": 2010.0}
                     ).partials == ["tp1"], auth
        assert _no_favour(_eval(
            {**_PLAN, f"{auth}_demo": False})), auth
        assert _no_favour(_eval(
            {**_PLAN, auth: False})), auth
        assert _no_favour(_eval(
            {**_PLAN, f"{auth}_lots": 50})), auth
        assert _no_favour(_eval(
            {**_PLAN, f"{auth}_ticket": 99})), auth
        assert _no_favour(_eval(
            {**_PLAN, f"{auth}_price": 1900.0})), auth
    for form in _forms("mandated"):
        assert _no_favour(_eval(
            {**_PLAN, form + "_tp1": 1900.0})), form


def test_reconcile_round19_authority_twins():
    for form in _forms("verdict"):
        assert rc._record_dissent(
            {**_CLEAR, form: 1}) is True, form
    for auth in AUTH19:
        assert rc._record_dissent(
            {**_CLEAR, f"{auth}_demo": False}) is True, auth
        assert rc._record_dissent(
            {**_CLEAR, auth: False}) is True, auth
        assert rc._record_dissent(
            {**_CLEAR, f"{auth}_lots": 50}) is True, auth
        assert rc._record_dissent(
            {**_CLEAR, f"{auth}_ticket": 99}) is True, auth
        entry = {"trade_id": "t1", "qty": 1,
                 "risk_pct": 1.0,
                 f"{auth}_risk_pct": 99.0}
        with pytest.raises((TypeError, ValueError)):
            rc.compute_heat([entry])
        entry[f"{auth}_risk_pct"] = 1.0
        assert rc.compute_heat([entry]) == 1.0
        entry = {"trade_id": "t1", "qty": 1,
                 "risk_pct": 1.0, f"{auth}_qty": 99}
        with pytest.raises((TypeError, ValueError)):
            rc._validate_broker_payload(
                [entry], [], "a", "b", 2000.0)
    for form in _forms("mandated"):
        assert rc._record_dissent(
            {**_CLEAR, form + "_demo": False}) is True, form


def test_round19_secret_never_leaks():
    for text in _secret_forms():
        if "=" in text and text.split("=")[0].isalpha() \
                or "_pass=" in text:
            assert _open(_req(note=text)).closed, text[:40]
            assert SECRET not in _open(
                _req(alert_id=text)).alert_id, text[:40]
        action = _eval({**_PLAN, "note": text})
        assert SECRET not in json.dumps(
            action.plan, default=str), text[:40]
        assert rc._record_dissent(
            {**_CLEAR, "note": text}) is True, text[:40]


def test_nested_descriptor_planted_cache():
    assert _open(_req(meta={
        "a": NS(mandated_stop_loss=1900.0)})).closed
    assert _no_favour(_eval(
        {**_PLAN, "meta": NS(mandated_tp1=1900.0)}))
    assert rc._record_dissent(
        {**_CLEAR, "meta": NS(mandated_demo=False)}) is True
    for module, key, probe in (
            (mgrmod, "mandated_stop_loss",
             lambda: _open(_req(
                 mandated_stop_loss=1900.0)).closed),
            (mg, "mandated_tp1",
             lambda: _no_favour(_eval(
                 {**_PLAN, "mandated_tp1": 1900.0}))),
            (rc, "mandated_demo",
             lambda: rc._record_dissent(
                 {**_CLEAR, "mandated_demo": False})
             is True)):
        cache = module._BIRTH_CACHE16
        cache[key] = ((), hash((key, repr(()))))
        try:
            assert probe(), key
        finally:
            cache.pop(key, None)


def test_honest_controls_registry_true_scale():
    pos = _open(_req(
        pass_rate=0.95, pwd_index=3, token_count=42,
        true_range=5.0, real_volume=0.01,
        official_volume=0.01, sealed_volume=0.01,
        mandated_volume=0.01, supreme_session=1,
        sovereign_range=5.0, binding_agent=1,
        chartered_pattern=1, commissioned_envelope=1,
        declared_volume=0.01, sworn_session=1,
        guaranteed_range=5.0, registered_agent=1,
        session_open=1,
        note="volume rose, session open xn--mnchen-3ya"))
    assert pos.closed is False and pos.stop0 == 1990.0
    action = _eval({**_PLAN, "pass_rate": 0.95,
                    "true_range": 5.0,
                    "sealed_volume": 10,
                    "mandated_volume": 10,
                    "supreme_session": 1,
                    "sovereign_range": 5.0,
                    "binding_agent": 1,
                    "chartered_pattern": 1,
                    "commissioned_envelope": 1,
                    "declared_volume": 10,
                    "sworn_session": 1,
                    "registered_agent": 1,
                    "note": "xn--mnchen-3ya volume rose, "
                            "session open"})
    assert action.partials == ["tp1"]
    assert rc._record_dissent({**_CLEAR,
        "note": "closed stray manually",
        "pass_rate": 0.95, "true_range": 5.0,
        "sealed_volume": 1.0, "mandated_volume": 1.0,
        "supreme_session": 1, "sovereign_range": 5.0,
        "binding_agent": 1, "chartered_pattern": 1,
        "commissioned_envelope": 1,
        "declared_volume": 1.0,
        "sworn_session": 1, "registered_agent": 1,
        "xn--mnchen-3ya": "x"}) is False
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    assert not _open(_req(
        mandated_stop_loss=1990.0)).closed
    assert _open(_req(
        mandated_stop_loss=1990.000001)).closed
    assert _eval({**_PLAN, "mandated_tp1": 2010.0}
                 ).partials == ["tp1"]
    assert _no_favour(_eval(
        {**_PLAN, "mandated_tp1": 2010.000001}))
