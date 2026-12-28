"""Order round18 slice C audit: tick_manager ladder.

The non-consumption probed on 992717d9 was: mixed/
varying seams, chunk-reversed, transform-of-encoded,
qp/hex-pair/0x/codepoint groups, doubled/skeleton/
pig-latin/letter-spaced and morse ~*#:\\ dress of
filled/false/hotscalp, authority-18 synonyms
(decreed..bonded) beside filled/lots/ticket/magic/
price/comment/position/sl/tp and playbook identity,
dressed authority-18 twins, and secret label dress.
Honest pass_rate/pwd_index/token_count/true_range/
sealed/decreed volume, sworn_session,
registered_agent, xn--mnchen-3ya, session_open, comma
prose, all 139 registry names, ladder hairs and honest
order values at true scale stand.  Demo-only; fake
credential only, runtime-assembled.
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


def test_round18_dressed_flag_playbook_layer():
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


def test_authority18_order_stems():
    for auth in AUTH18:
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
        tm, pos = _open(**{f"{auth}_volume": 50})
        assert tm.tickets() == [7] and not pos.closed, auth


def test_dressed_authority18_twins():
    for form in _forms("decreed"):
        tm, pos = _open(**{form + "_filled": False})
        assert tm.tickets() == [] and pos.closed, form
    tm, pos = _open(**{
        f"{_caesar('decreed')}_{_caesar('filled')}":
        False})
    assert tm.tickets() == [] and pos.closed
    blob = _chunk(base64.b85encode(b"filled").decode(),
                  "~")
    tm, pos = _open(**{f"decreed_{blob}": False})
    assert tm.tickets() == [] and pos.closed


def test_round18_secret_never_books():
    for text in _secret_forms():
        tm, pos = _open(note=text)
        assert tm.tickets() == [] and pos.closed, text[:40]
        assert TickManager.planned_stop(
            _req(note=text)) == 0.0, text[:40]


def test_plan_apply_ladder_authority18():
    tm, _pos = _open()
    assert tm.attach_narrative_plan(7, {
        "tp1_r": 1.0, "tp1_pct": 0.5,
        "decreed_lots": 50}) is False
    assert tm.narrative_plan(7) is None
    tm, pos = _open()
    act = TickAction("partial", level=4010.0,
                     volume=0.05, reason="partial")
    object.__setattr__(act, "decreed_ticket", 99)
    tm.apply(7, act)
    assert pos.volume == 0.10 and not pos.partial_done
    tm = TickManager()
    pos = tm.open(
        ticket=7, request=_req(), fill_price=4000.0,
        entry_bar=1,
        ladder_tiers=[(1.0, 0.5,
                       {"decreed_filled": False})])
    actions = tm.on_tick(7, 4010.0)
    assert not any(a.kind == "partial" for a in actions)
    assert pos.volume == 0.10


def test_nested_descriptor_dissent():
    tm, pos = _open(meta={"a": NS(decreed_filled=False)})
    assert tm.tickets() == [] and pos.closed

    def mutating():
        lst = ["ok"]

        class Evil:
            @property
            def note(self):
                lst.append({"decreed_filled": False})
                return "ok"

        return {"a": lst, "b": Evil()}

    tm, pos = _open(meta=mutating())
    assert tm.tickets() == [] and pos.closed


def test_honest_controls_registry_ladder():
    tm, pos = _open(
        pass_rate=0.95, pwd_index=3, token_count=42,
        true_range=1.2, sealed_volume=10,
        decreed_volume=10, sworn_session=1,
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
