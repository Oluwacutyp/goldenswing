"""Order round18 slice B audit: manager/management/
reconcile.

The non-consumption probed on 992717d9 was: mixed/
varying seams, chunk-reversed, transform-of-encoded,
qp/hex-pair/0x/codepoint groups, doubled/skeleton/
pig-latin/letter-spaced and morse ~*#:\\ dress of
stoploss/stillopen/tp1/verdict, authority-18 synonyms
(decreed..bonded) beside stop/volume/lots/ticket/
magic/price/comment/position/demo and tp1/risk legs,
dressed authority-18 twins, and secret label dress.
Honest pass_rate/pwd_index/token_count/true_range/
real/official/sealed/decreed volume (agreeing where a
volume leg is exact, telemetry elsewhere),
sworn_session, guaranteed_range, registered_agent,
xn--mnchen-3ya, session_open, comma prose, bare
authority agreeing, all 139 registry names and honest
order values at true scale stand.  Fake credential
only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from types import SimpleNamespace as NS

SECRET = bytes([
    122, 120, 57, 113, 45, 52, 56, 49, 53, 45, 119, 111,
    98, 98, 108, 101]).decode()
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled",
          "pledged", "bonded")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")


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
    out, i, k = [], 0, 0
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
    """Round18 dress families, sampled every third."""
    out = {}
    for name, enc in _ENC.items():
        blob = enc(stem)
        out[name + "-mixed"] = _mixed(blob)
        out[name + "-mixed3"] = _mixed(blob, width=3)
        out[name + "-mixed~*#"] = _mixed(
            blob, ("~", "*", "#"))
        out[name + "-mixed/:."] = _mixed(
            blob, ("/", ":", "."))
        out[name + "-width"] = _mixed_width(blob)
        out[name + "-chunkrev"] = ",".join(
            _chunk(blob).split(",")[::-1])
        for sep in "~*#":
            out[name + "-chunk" + sep] = _chunk(blob, sep)
    b64 = _ENC["b64"](stem)
    out["caesar-b64"] = _caesar(b64)
    out["atbash-b64"] = b64.translate(_ATBASH)
    out["rev-b64"] = b64[::-1]
    out["rot13-b85"] = codecs.encode(
        _ENC["b85"](stem), "rot_13")
    out["rot47-b64"] = _rot47(b64)
    out["caesar-hex"] = _caesar(_ENC["hex"](stem))
    out["qp"] = "".join(f"={ord(c):02x}" for c in stem)
    out["hexpair:"] = ":".join(
        f"{ord(c):02x}" for c in stem)
    out["hexpair-"] = "-".join(
        f"{ord(c):02x}" for c in stem)
    out["0xhex"] = "0x" + _ENC["hex"](stem)
    out["dec"] = " ".join(str(ord(c)) for c in stem)
    out["dec,"] = ",".join(str(ord(c)) for c in stem)
    out["bin"] = " ".join(f"{ord(c):08b}" for c in stem)
    out["oct"] = " ".join(f"{ord(c):o}" for c in stem)
    out["doubled"] = "".join(c * 2 for c in stem)
    out["skeleton"] = "".join(
        c for c in stem if c not in "aeiou") or stem
    out["piglatin"] = stem[1:] + stem[0] + "ay"
    out["letterspaced_"] = "_".join(stem)
    out["letterspaced."] = ".".join(stem)
    table = {"c": "\u0441", "o": "\u043e",
             "a": "\u0430", "e": "\u0435",
             "p": "\u0440", "x": "\u0445",
             "s": "\u0455", "i": "\u0456",
             "t": "\u0442", "k": "\u043a",
             "m": "\u043c", "h": "\u04bb",
             "b": "\u0432"}
    for i, c in enumerate(stem):
        if c in table:
            out["puny"] = (stem[:i] + table[c]
                           + stem[i + 1:]).encode(
                               "idna").decode()
            break
    for sep in ("~", "*", "#", ":", "\\"):
        out["morse" + sep] = _morse(stem, sep)
    out["morse-underscore"] = _morse(
        stem, "~").replace("-", "_")
    return [form for i, form in enumerate(out.values())
            if i % 3 == 0]


def _secret_forms():
    payload = f"pass={SECRET}"
    out = []
    for enc in _ENC.values():
        blob = enc(payload)
        out.append(_mixed(blob, ("~", "*", "#")))
        out.append(",".join(_chunk(blob).split(",")[::-1]))
        out.append(_mixed_width(blob))
    out.append(_caesar(_ENC["b64"](payload)))
    out.append(_ENC["b64"](payload)[::-1])
    out.append(_rot47(_ENC["b64"](payload)))
    for form in _forms("password"):
        out.append(form + "=" + SECRET)
    for auth in AUTH18:
        out.append(f"{auth}_pass={SECRET}")
    return out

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


def test_manager_round18_dressed_stems():
    for form in _forms("stoploss"):
        assert _open(_req(**{form: 1900.0})).closed, form
    for form in _forms("stillopen"):
        assert _open(_req(note=form)).closed, form


def test_manager_authority18_order_stems():
    for auth in AUTH18:
        assert _open(_req(
            **{f"{auth}_stop_loss": 1900.0})).closed, auth
        assert not _open(_req(
            **{f"{auth}_stop_loss": 1990.0})).closed, auth
        assert _open(_req(
            **{f"{auth}_volume": 1.0})).closed, auth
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


def test_manager_dressed_authority18_step_apply():
    for form in _forms("decreed"):
        assert _open(_req(
            **{form + "_stop_loss": 1900.0})).closed, form
    assert _open(_req(**{
        f"{_caesar('decreed')}_{_caesar('stoploss')}":
        1900.0})).closed
    pos = _open(_req())
    bar = {"open": 2000.0, "high": 2025.0,
           "low": 1995.0, "close": 2010.0,
           "decreed_high": 3000.0}
    assert ExitStepper().step(pos, bar, 2) == []
    assert pos.partial_done is False
    pos = _open(_req())
    event = ExitEvent("close", "stop", 0.01, 1990.0)
    event.decreed_filled = False
    ExitStepper.apply(pos, event)
    assert pos.closed is False and pos.volume == 0.01


def test_management_round18_authority_twins():
    for form in _forms("tp1"):
        if form == "tp1":
            continue
        assert _no_favour(
            _eval({**_PLAN, form: 1900.0})), form
    for auth in AUTH18:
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
    for form in _forms("decreed"):
        assert _no_favour(_eval(
            {**_PLAN, form + "_tp1": 1900.0})), form


def test_reconcile_round18_authority_twins():
    for form in _forms("verdict"):
        assert rc._record_dissent(
            {**_CLEAR, form: 1}) is True, form
    for auth in AUTH18:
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
    for form in _forms("decreed"):
        assert rc._record_dissent(
            {**_CLEAR, form + "_demo": False}) is True, form


def test_round18_secret_never_leaks():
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
        "a": NS(decreed_stop_loss=1900.0)})).closed
    assert _no_favour(_eval(
        {**_PLAN, "meta": NS(decreed_tp1=1900.0)}))
    assert rc._record_dissent(
        {**_CLEAR, "meta": NS(decreed_demo=False)}) is True
    for module, key, probe in (
            (mgrmod, "decreed_stop_loss",
             lambda: _open(_req(
                 decreed_stop_loss=1900.0)).closed),
            (mg, "decreed_tp1",
             lambda: _no_favour(_eval(
                 {**_PLAN, "decreed_tp1": 1900.0}))),
            (rc, "decreed_demo",
             lambda: rc._record_dissent(
                 {**_CLEAR, "decreed_demo": False})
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
        decreed_volume=0.01, sworn_session=1,
        guaranteed_range=5.0, registered_agent=1,
        session_open=1,
        note="volume rose, session open xn--mnchen-3ya"))
    assert pos.closed is False and pos.stop0 == 1990.0
    action = _eval({**_PLAN, "pass_rate": 0.95,
                    "true_range": 5.0,
                    "sealed_volume": 10,
                    "decreed_volume": 10,
                    "sworn_session": 1,
                    "registered_agent": 1,
                    "note": "xn--mnchen-3ya volume rose, "
                            "session open"})
    assert action.partials == ["tp1"]
    assert rc._record_dissent({**_CLEAR,
        "note": "closed stray manually",
        "pass_rate": 0.95, "true_range": 5.0,
        "sealed_volume": 1.0, "decreed_volume": 1.0,
        "sworn_session": 1, "registered_agent": 1,
        "xn--mnchen-3ya": "x"}) is False
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    assert not _open(_req(
        decreed_stop_loss=1990.0)).closed
    assert _open(_req(
        decreed_stop_loss=1990.000001)).closed
    assert _eval({**_PLAN, "decreed_tp1": 2010.0}
                 ).partials == ["tp1"]
    assert _no_favour(_eval(
        {**_PLAN, "decreed_tp1": 2010.000001}))
