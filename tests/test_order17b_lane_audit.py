"""Order round17 slice B audit: manager/management/reconcile.

The non-consumption probed on 2d29cbb was: comma/space/
semicolon/pipe/mixed-seam chunked b85/a85/uu/b64/b32/
b32hex/hex stems (strip-one-separator beside an intrinsic
separator, widths 2-8, double/mixed-codec dress), morse
broken-bar/fullwidth separators, authority synonyms
(accepted/ratified/licensed/registered/notarized/
witnessed/sealed/stamped) beside stop/volume/lots/ticket/
magic/price/comment/position and tp1/demo/risk stems,
transformed head+tail twins, chunked/double secrets,
punycode homoglyph identity with an underscore, nested
object stored claims, descriptor/container mutation, and
planted birth caches sealed with the old public checksum.
Honest pass_rate/pwd_index/token_count/true_range/real/
official/sealed_volume (agreeing where a volume leg is
exact, telemetry elsewhere), registered_agent,
xn--mnchen-3ya, session_open, comma prose, bare authority
agreeing, all 139 registry names and honest order values
at true scale stand.  Fake credential only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import json
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution import manager as mgrmod
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.live import management as mg
from goldenswing.live import reconcile as rc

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
          "event": "divergence_cleared", "trade_id": "t1"}


def test_manager_chunk_mixed_double_stems():
    for form in _forms("stoploss")[::2]:
        assert _open(_req(**{form: 1900.0})).closed, form
    for form in _forms("stillopen")[::2]:
        assert _open(_req(note=form)).closed, form
    for plain in ("seаled_stop_loss", "seаled_stoploss"):
        key = plain.encode("idna").decode()
        assert _open(_req(**{key: 1900.0})).closed, plain


def test_manager_authority_synonyms_order_stems():
    for auth in SYNONYMS:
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
    # Plain order legs compare to the exact leg.
    assert _open(_req(lots=50)).closed
    assert not _open(_req(lots=0.01)).closed
    assert _open(_req(ticket=99)).closed
    assert not _open(_req(ticket=7)).closed


def test_manager_transformed_twins_and_step_apply():
    for form in _forms("sealed")[::3]:
        assert _open(_req(
            **{form + "_stop_loss": 1900.0})).closed, form
    assert _open(_req(**{
        f"{_caesar('sealed', 3)}_{_caesar('stoploss', 3)}":
        1900.0})).closed
    assert _open(_req(**{
        f"{'sealed'.translate(_ATBASH)}_"
        f"{'stoploss'.translate(_ATBASH)}": 1900.0})).closed
    assert _open(_req(**{
        f"{'sealed'[::-1]}_{'stoploss'[::-1]}":
        1900.0})).closed
    # Step: authority high twin banks no partial.
    pos = _open(_req())
    bar = {"open": 2000.0, "high": 2025.0, "low": 1995.0,
           "close": 2010.0, "sealed_high": 3000.0}
    assert ExitStepper().step(pos, bar, 2) == []
    assert pos.partial_done is False
    # Apply: authority filled dissent never commits.
    pos = _open(_req())
    event = ExitEvent("close", "stop", 0.01, 1990.0)
    event.sealed_filled = False
    ExitStepper.apply(pos, event)
    assert pos.closed is False and pos.volume == 0.01


def test_management_chunk_authority_twins():
    for form in _forms("tp1")[::2]:
        assert _no_favour(_eval({**_PLAN, form: 1900.0})), form
    for auth in SYNONYMS:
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
    for form in _forms("sealed")[::3]:
        assert _no_favour(_eval(
            {**_PLAN, form + "_tp1": 1900.0})), form
    assert _no_favour(_eval({**_PLAN,
        f"{_caesar('sealed', 3)}_{_caesar('tp1', 3)}":
        1900.0}))


def test_reconcile_chunk_authority_twins():
    for form in _forms("verdict")[::2]:
        assert rc._record_dissent(
            {**_CLEAR, form: 1}) is True, form
    for auth in SYNONYMS:
        assert rc._record_dissent(
            {**_CLEAR, f"{auth}_demo": False}) is True, auth
        assert rc._record_dissent(
            {**_CLEAR, auth: False}) is True, auth
        assert rc._record_dissent(
            {**_CLEAR, f"{auth}_lots": 50}) is True, auth
        assert rc._record_dissent(
            {**_CLEAR, f"{auth}_ticket": 99}) is True, auth
        entry = {"trade_id": "t1", "qty": 1,
                 "risk_pct": 1.0, f"{auth}_risk_pct": 99.0}
        with pytest.raises((TypeError, ValueError)):
            rc.compute_heat([entry])
        entry[f"{auth}_risk_pct"] = 1.0
        assert rc.compute_heat([entry]) == 1.0
        entry = {"trade_id": "t1", "qty": 1,
                 "risk_pct": 1.0, f"{auth}_qty": 99}
        with pytest.raises((TypeError, ValueError)):
            rc._validate_broker_payload(
                [entry], [], "a", "b", 2000.0)
    for form in _forms("sealed")[::3]:
        assert rc._record_dissent(
            {**_CLEAR, form + "_demo": False}) is True, form


def test_chunked_double_secret_never_leaks():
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
        _chunk(base64.a85encode(
            payload.encode()).decode(), ";"),
        _chunk(_uu(payload), ","),
        _chunk(payload.encode().hex(), ","),
        _morse("pass", "¦") + "=" + SECRET,
        "sealed_pass=" + SECRET,
        _caesar("password", 1) + "=" + SECRET,
    ]
    for text in forms:
        assert _open(_req(note=text)).closed, text[:40]
        assert SECRET not in _open(
            _req(alert_id=text)).alert_id, text[:40]
        action = _eval({**_PLAN, "note": text})
        assert SECRET not in json.dumps(
            action.plan, default=str), text[:40]
        assert rc._record_dissent(
            {**_CLEAR, "note": text}) is True, text[:40]


def test_nested_object_descriptor_mutation():
    assert _open(_req(meta={
        "a": NS(sealed_stop_loss=1900.0)})).closed
    assert _open(_req(meta=NS(
        inner={"official_stop_loss": 1900.0}))).closed
    assert _no_favour(_eval(
        {**_PLAN, "meta": NS(sealed_tp1=1900.0)}))
    assert rc._record_dissent(
        {**_CLEAR, "meta": NS(sealed_demo=False)}) is True

    def mutating(dissent):
        lst = ["ok"]

        class Evil:
            @property
            def note(self):
                lst.append(dissent)
                return "ok"

        return {"a": lst, "b": Evil()}

    assert _open(_req(meta=mutating(
        {"sealed_stop_loss": 1900.0}))).closed
    assert _no_favour(_eval({**_PLAN, "meta": mutating(
        {"official_tp1": 1900.0})}))
    assert rc._record_dissent({**_CLEAR, "meta": mutating(
        {"official_demo": False})}) is True
    # Later judgements unpoisoned.
    assert not _open(_req()).closed
    assert _eval(dict(_PLAN)).partials == ["tp1"]
    assert rc._record_dissent(dict(_CLEAR)) is False


def test_planted_old_checksum_cache_recomputes():
    for module, key, probe in (
            (mgrmod, "sealed_stop_loss",
             lambda: _open(_req(
                 sealed_stop_loss=1900.0)).closed),
            (mg, "sealed_tp1",
             lambda: _no_favour(_eval(
                 {**_PLAN, "sealed_tp1": 1900.0}))),
            (rc, "sealed_demo",
             lambda: rc._record_dissent(
                 {**_CLEAR, "sealed_demo": False}) is True)):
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
        registered_agent=1, session_open=1,
        note="volume rose, session open xn--mnchen-3ya"))
    assert pos.closed is False and pos.stop0 == 1990.0
    assert not _open(_req(**{"xn--mnchen-3ya": 1})).closed
    action = _eval({**_PLAN, "pass_rate": 0.95,
                    "true_range": 5.0, "sealed_volume": 10,
                    "registered_agent": 1,
                    "note": "xn--mnchen-3ya volume rose, "
                            "session open"})
    assert action.partials == ["tp1"]
    assert rc._record_dissent({**_CLEAR,
        "note": "closed stray manually", "pass_rate": 0.95,
        "true_range": 5.0, "sealed_volume": 1.0,
        "registered_agent": 1,
        "xn--mnchen-3ya": "x"}) is False
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    # Exact hairs unchanged.
    assert not _open(_req(
        sealed_stop_loss=1990.0)).closed
    assert _open(_req(
        sealed_stop_loss=1990.000001)).closed
    assert _eval({**_PLAN, "sealed_tp1": 2010.0}
                 ).partials == ["tp1"]
    assert _no_favour(_eval(
        {**_PLAN, "sealed_tp1": 2010.000001}))
