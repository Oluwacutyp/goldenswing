"""Order round17 slice C audit: tick_manager ladder/TAKE.

The non-consumption probed on 2d29cbb was: comma/space/
semicolon/pipe/mixed-seam chunked and double-encoded
filled/false/hotscalp/sealed dress, morse broken-bar/
fullwidth separators, authority synonyms (accepted/
ratified/licensed/registered/notarized/witnessed/sealed/
stamped) beside filled/lots/ticket/magic/price/comment/
position and playbook identity, transformed head+tail
twins, chunked/double secrets, punycode homoglyph
identity with an underscore, and a canon cache planted
with the old unkeyed checksum.  Honest pass_rate/
pwd_index/token_count/true_range/sealed_volume/
registered_agent/xn--mnchen-3ya/session_open, comma
prose, all 139 registry names, ladder/chase/BE hairs and
honest order values at true scale stand.  Demo-only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
from types import SimpleNamespace as NS

import pytest

import goldenswing.execution.tick_manager as TM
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

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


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


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _forms(stem):
    out = []
    for enc in (base64.b85encode, base64.a85encode,
                base64.b64encode, base64.b32encode,
                base64.b32hexencode):
        blob = enc(stem.encode()).decode()
        out += [_chunk(blob, ","), _chunk(blob, ";"),
                _chunk(blob, "|"), _chunk(blob, " "),
                _mixed(blob),
                blob[:3] + "," + blob[3:7] + "," + blob[7:],
                blob[:3] + ";" + blob[3:],
                _chunk(blob, ",", 2), _chunk(blob, ";", 3),
                _chunk(blob, "|", 5), _chunk(blob, ",", 8),
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ","),
                base64.b85encode(blob.encode()).decode()]
    uu = _uu(stem)
    out += [_chunk(uu, ","), _chunk(uu, ";"),
            _chunk(uu, "|"), _mixed(uu),
            uu[:3] + "," + uu[3:], _chunk(uu, " ")]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _chunk(hx, ";"), _mixed(hx),
            base64.b64encode(hx.encode()).decode()]
    out += [_morse(stem, "¦"), _morse(stem, "｜"),
            _morse(stem, "¦ "), _morse(stem, " ｜ "),
            _caesar(stem, 1), _caesar(stem, 25),
            stem.translate(_ATBASH), stem[::-1],
            codecs.encode(stem, "rot_13")]
    return out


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


def test_chunk_mixed_double_flag_playbook_layer():
    for form in _forms("filled")[::2]:
        tm, pos = _open(**{form: False})
        assert tm.tickets() == [] and pos.closed, form
    for form in _forms("false")[::2]:
        assert _flag(form) is False, form
    for form in _forms("hotscalp")[::2]:
        assert _pb(form) == _pb("hot_scalp"), form
    for plain in ("seаled_filled", "seаledfilled"):
        key = plain.encode("idna").decode()
        tm, pos = _open(**{key: False})
        assert tm.tickets() == [] and pos.closed, plain
    assert layer_identity("layer1") == layer_identity(
        _chunk(base64.b64encode(b"layer").decode(), ",")
        + "1")


def test_authority_synonyms_order_stems():
    for auth in SYNONYMS:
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
        # Volume telemetry beside authority stands.
        tm, pos = _open(**{f"{auth}_volume": 50})
        assert tm.tickets() == [7] and not pos.closed, auth


def test_transformed_authority_head_tail_twins():
    for form in _forms("sealed")[::3]:
        tm, pos = _open(**{form + "_filled": False})
        assert tm.tickets() == [] and pos.closed, form
    tm, pos = _open(**{
        f"{_caesar('sealed', 3)}_{_caesar('filled', 3)}":
        False})
    assert tm.tickets() == [] and pos.closed
    tm, pos = _open(**{
        f"{'sealed'.translate(_ATBASH)}_"
        f"{'filled'.translate(_ATBASH)}": False})
    assert tm.tickets() == [] and pos.closed
    # Authority beside a chunked stem, and the reverse.
    blob = _chunk(base64.b85encode(b"filled").decode(), ",")
    tm, pos = _open(**{f"sealed_{blob}": False})
    assert tm.tickets() == [] and pos.closed
    blob = _chunk(base64.b64encode(b"sealed").decode(), " ")
    tm, pos = _open(**{f"{blob}_filled": False})
    assert tm.tickets() == [] and pos.closed


def test_chunked_double_secret_never_books():
    payload = f"pass={SECRET}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(_uu(payload), ","),
        _morse("pass", "¦") + "=" + SECRET,
        "sealed_pass=" + SECRET,
    ]
    for text in forms:
        tm, pos = _open(note=text)
        assert tm.tickets() == [] and pos.closed, text[:40]
        assert TickManager.planned_stop(
            _req(note=text)) == 0.0, text[:40]


def test_plan_apply_ladder_authority_stems():
    tm, _pos = _open()
    assert tm.attach_narrative_plan(7, {
        "tp1_r": 1.0, "tp1_pct": 0.5,
        "sealed_lots": 50}) is False
    assert tm.narrative_plan(7) is None
    tm, pos = _open()
    act = TickAction("partial", level=4010.0, volume=0.05,
                     reason="partial")
    object.__setattr__(act, "sealed_ticket", 99)
    tm.apply(7, act)
    assert pos.volume == 0.10 and not pos.partial_done
    tm = TickManager()
    pos = tm.open(
        ticket=7, request=_req(), fill_price=4000.0,
        entry_bar=1,
        ladder_tiers=[(1.0, 0.5, {"sealed_filled": False})])
    actions = tm.on_tick(7, 4010.0)
    assert not any(a.kind == "partial" for a in actions)
    assert pos.volume == 0.10


def test_nested_descriptor_planted_cache():
    tm, pos = _open(meta={"a": NS(sealed_filled=False)})
    assert tm.tickets() == [] and pos.closed

    def mutating():
        lst = ["ok"]

        class Evil:
            @property
            def note(self):
                lst.append({"sealed_filled": False})
                return "ok"

        return {"a": lst, "b": Evil()}

    tm, pos = _open(meta=mutating())
    assert tm.tickets() == [] and pos.closed
    # Planted canon entry sealed with the old unkeyed
    # blake2b formula recomputes, never decides.
    key = ("false", True)
    saved = TM._CANON_CACHE.get(key)
    try:
        TM._CANON_CACHE[key] = ("true", hashlib.blake2b(
            repr(key).encode() + repr("true").encode(),
            digest_size=16).digest())
        assert _flag("false") is False
        TM._CANON_CACHE[key] = (
            "true", hash((key, repr("true"))))
        assert _flag("false") is False
    finally:
        if saved is None:
            TM._CANON_CACHE.pop(key, None)
        else:
            TM._CANON_CACHE[key] = saved


def test_honest_controls_registry_ladder():
    tm, pos = _open(
        pass_rate=0.95, pwd_index=3, token_count=42,
        true_range=1.2, sealed_volume=10,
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
