"""Order16 slice B audit: manager / management / reconcile.

NEW past order15b: uu/morse(separator variants)/punycode/
reversed/atbash/caesar/base85/ascii85/rot13 births of the
stop/TP/plan/clearance stem and of the dissent phrase;
authority synonyms approved/validated/attested/endorsed/
sanctioned/legitimate/legit/officially/authorised/
authorized (dissenting refuses, agreeing stands, never
mints, glued and bare forms); transformed/NATO/morse
authority beside a plain stem and plain authority beside
a transformed stem; callback/container mutation pin and
restore; checksummed birth-reading caches.  Honest
pass_rate/official+real_volume/true_range/xn--mnchen-3ya
stand; exact SL/TP hairs and registry 139 unchanged.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import json
import pathlib
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.execution import manager as mgrmod
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import management as mg
from goldenswing.live import reconcile as rc
from goldenswing.live.management_profiles import ManagementProfile

_SECRET = "".join(["hunt", "er2", "xyz", "987"])  # noqa: FLY002
_AUTH = ("approved", "validated", "attested", "endorsed",
         "sanctioned", "legitimate", "legit", "officially",
         "authorised", "authorized")
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".--": "w",
    ".-..": "l", "--": "m", "-.": "n", "---": "o",
    ".--.": "p", "--.-": "q", ".-.": "r", "...": "s",
    "-": "t", "..-": "u", "...-": "v", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_",
    ".----": "1", "..---": "2", "...--": "3"}.items()}
_NATO = {"a": "alfa", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whisky", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _morse(word, sep=" "):
    return sep.join(
        "/" if c == " " else _MORSE[c] for c in word)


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
        codecs.encode(word, "rot_13"),
        word[::-1],
        word.translate(_ATBASH),
        _caesar(word, 1), _caesar(word, 7),
        _caesar(word, 25),
        "_".join(_NATO[c] for c in word if c.isalpha()),
    ]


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
        ticket=7, request=req, fill_price=2000.0, entry_bar=1)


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


# -------------------------------------- manager authority
@pytest.mark.parametrize("auth", _AUTH)
def test_manager_authority_synonym_dissent_and_agree(auth):
    assert _open(_req(**{f"{auth}_stop_loss": 1900.0})).closed
    assert not _open(
        _req(**{f"{auth}_stop_loss": 1990.0})).closed
    assert _open(_req(**{f"{auth}_take_profit": 1900.0})).closed
    assert _open(_req(**{f"{auth}_volume": 1.0})).closed
    assert not _open(_req(**{f"{auth}_volume": 0.01})).closed
    assert _open(_req(**{f"{auth}_demo": False})).closed
    assert _open(_req(**{f"{auth}_protected": False})).closed
    assert not _open(_req(**{f"{auth}_demo": True})).closed
    # Glued and bare forms are the same claim.
    assert _open(_req(**{auth + "stoploss": 1900.0})).closed
    assert not _open(
        _req(**{auth + "stoploss": 1990.0})).closed
    assert _open(_req(**{"stoploss" + auth: 1900.0})).closed
    assert _open(_req(**{auth: False})).closed
    assert not _open(_req(**{auth: True})).closed


@pytest.mark.parametrize("auth", _AUTH)
def test_manager_authority_never_mints(auth):
    req = _req(**{f"{auth}_stop_loss": 1990.0,
                  f"{auth}_demo": True})
    req.stop_loss = None
    assert _open(req).closed


# -------------------------------------- manager births
@pytest.mark.parametrize("key", _forms("stop_loss")
                         + _forms("stoploss"))
def test_manager_birth_stop_twin_refuses_open(key):
    assert _open(_req(**{key: 1900.0})).closed, key


@pytest.mark.parametrize("key", _forms("stop_loss")[:6])
def test_manager_birth_agreeing_twin_stands(key):
    assert not _open(_req(**{key: 1990.0})).closed, key


@pytest.mark.parametrize("note", _forms("still open")
                         + _forms("stillopen")
                         + _forms("not protected"))
def test_manager_birth_phrase_refuses_open(note):
    assert _open(_req(note=note)).closed, note


@pytest.mark.parametrize("key", _forms("official"))
def test_manager_transformed_authority_refuses(key):
    assert _open(_req(**{key + "_stop_loss": 1900.0})).closed
    assert not _open(
        _req(**{key + "_stop_loss": 1990.0})).closed
    assert _open(_req(**{key + "stoploss": 1900.0})).closed


@pytest.mark.parametrize("key", _forms("stop_loss"))
def test_manager_authority_beside_birth_stem(key):
    assert _open(
        _req(**{"validated_" + key: 1900.0})).closed, key


def test_manager_container_birth_authority_dissent():
    for meta in (
            deque([{"validated_stop_loss": 1900.0}]),
            MappingProxyType({"approvedstoploss": 1900.0}),
            ChainMap({"meta": {_forms("stop_loss")[10]:
                               1900.0}}),
            {"a": [{"note": _forms("still open")[11]}]},
            [{"validated_demo": False}]):
        assert _open(_req(meta=meta)).closed, meta


def test_manager_honest_controls_stand():
    pos = _open(_req(
        note="xn--mnchen-3ya", pass_rate=0.95, pwd_index=3,
        official_volume=0.01, real_volume=0.01,
        true_range=5.0, token_count=12, fencing_token=9,
        session_label="london", pin_bar=True))
    assert pos.closed is False and pos.stop0 == 1990.0
    assert not _open(_req(**{"xn--mnchen-3ya": 1})).closed


# -------------------------------------- manager step/apply
def _step(extra, high=2025.0, low=1995.0):
    pos = _open(_req())
    bar = {"open": 2000.0, "high": high, "low": low,
           "close": 2010.0, **extra}
    return ExitStepper().step(pos, bar, 2), pos


def test_manager_step_authority_birth_high_no_partial():
    events, pos = _step({})
    assert [e.kind for e in events] == ["partial"]
    for auth in _AUTH:
        events, pos = _step({f"{auth}_high": 3000.0})
        assert events == [] and pos.partial_done is False
    for key in _forms("high"):
        events, pos = _step({key: 3000.0})
        assert events == [] and pos.partial_done is False, key
    events, pos = _step({"validated_high": 2025.0})
    assert [e.kind for e in events] == ["partial"]


def test_manager_step_protective_stop_survives_twin():
    events, _pos = _step(
        {"validated_high": 3000.0}, high=2015.0, low=1980.0)
    assert [(e.kind, e.reason) for e in events] == [
        ("close", "stop")]


def test_manager_apply_authority_birth_dissent():
    for auth in _AUTH:
        pos = _open(_req())
        event = ExitEvent("close", "stop", 0.01, 1990.0)
        setattr(event, f"{auth}_filled", False)
        ExitStepper.apply(pos, event)
        assert pos.closed is False and pos.volume == 0.01
    for key in _forms("filled"):
        pos = _open(_req())
        event = ExitEvent("close", "stop", 0.01, 1990.0)
        setattr(event, key, False)
        ExitStepper.apply(pos, event)
        assert pos.closed is False, key
    pos = _open(_req())
    ExitStepper.apply(
        pos, ExitEvent("close", "stop", 0.01, 1990.0))
    assert pos.closed is True


def test_manager_secret_authority_birth_redacted():
    for auth in _AUTH:
        pos = _open(_req(alert_id=f"{auth}_pass={_SECRET}"))
        assert _SECRET not in pos.alert_id, auth
    for label in _forms("pass"):
        pos = _open(_req(alert_id=f"{label}={_SECRET}"))
        assert _SECRET not in pos.alert_id, label
    for key in ("password", "validated_password", "token",
                "api_key", "approved_pass"):
        assert _open(_req(**{key: _SECRET})).closed, key
    pos = _open(_req(alert_id="pass_rate=0.95 pwd_index=3"))
    assert pos.alert_id == "pass_rate=0.95 pwd_index=3"


# -------------------------------------- management
@pytest.mark.parametrize("auth", _AUTH)
def test_management_authority_synonym(auth):
    assert _no_favour(_eval({**_PLAN, f"{auth}_tp1": 1900.0}))
    action = _eval({**_PLAN, f"{auth}_tp1": 2010.0})
    assert action.breakeven is True
    assert action.partials == ["tp1"]
    assert _no_favour(_eval({**_PLAN, f"{auth}_demo": False}))
    assert _no_favour(_eval({**_PLAN, auth + "tp1": 1900.0}))
    assert _no_favour(_eval({**_PLAN, auth: False}))
    plan = {k: v for k, v in _PLAN.items() if k != "tp1"}
    assert _eval({**plan, f"{auth}_tp1": 2010.0}).partials == []


@pytest.mark.parametrize("key", _forms("tp1"))
def test_management_birth_tp1_no_favour(key):
    assert _no_favour(_eval({**_PLAN, key: 1900.0})), key


@pytest.mark.parametrize("note", _forms("still open"))
def test_management_birth_phrase_no_favour(note):
    assert _no_favour(_eval({**_PLAN, "note": note})), note


@pytest.mark.parametrize("key", _forms("official"))
def test_management_transformed_authority(key):
    assert _no_favour(_eval({**_PLAN, key + "_tp1": 1900.0}))


def test_management_tp_rung_digit_and_upgrade():
    # official_tp2 agreeing with tp1 still dissents from tp2.
    assert _no_favour(_eval({**_PLAN, "official_tp2": 2010.0}))
    assert not _no_favour(
        _eval({**_PLAN, "official_tp2": 2020.0}))
    for auth in _AUTH:
        plan = mg.plan_management(
            direction=1, entry_price=2000.0, stop=1990.0,
            late_confirm=True)
        setattr(plan, f"{auth}_tp2", 1900.0)
        mg.upgrade_plan(plan, entry_price=2000.0,
                        stop=1990.0, direction=1)
        assert plan.upgraded is False, auth


def test_management_secret_and_honest():
    for auth in _AUTH:
        action = _eval(
            {**_PLAN, "note": f"{auth}_pass={_SECRET}"})
        assert _SECRET not in json.dumps(
            action.plan, default=str), auth
    for key in ("password", "validated_password", "token"):
        action = _eval({**_PLAN, key: _SECRET})
        assert _SECRET not in json.dumps(
            action.plan, default=str), key
        assert _no_favour(action), key
    action = _eval({**_PLAN, "pass_rate": 0.95,
                    "true_range": 5.0, "official_tp1": 2010.0,
                    "real_volume": 1.0,
                    "note": "xn--mnchen-3ya"})
    assert action.breakeven is True
    assert action.partials == ["tp1"]


# -------------------------------------- reconcile
_OPEN = {"v": 1, "seq": 1, "type": "reconciliation",
         "trade_id": "t1",
         "event": "divergence_position_mismatch",
         "needs_review": True}
_CLEAR = {"v": 1, "seq": 2, "type": "review",
          "event": "divergence_cleared", "trade_id": "t1"}


def _journal(tmp_path, records):
    path = tmp_path / "j.jsonl"
    path.write_text("".join(
        json.dumps(r) + "\n" for r in records))
    return str(path)


@pytest.mark.parametrize("auth", _AUTH)
def test_reconcile_authority_clearance_pending(tmp_path, auth):
    for extra in ({f"{auth}_demo": False},
                  {f"{auth}_protected": True},
                  {f"{auth}_ok": False},
                  {auth + "demo": False},
                  {auth: False}, {auth: True}):
        path = _journal(tmp_path, [_OPEN, {**_CLEAR, **extra}])
        assert "t1" in rc._unresolved_divergences(path), extra


@pytest.mark.parametrize("key", _forms("verdict"))
def test_reconcile_birth_verdict_key_dissent(key):
    assert rc._record_dissent({**_CLEAR, key: 1}) is True, key


@pytest.mark.parametrize("note", _forms("still open"))
def test_reconcile_birth_phrase_pending(tmp_path, note):
    path = _journal(
        tmp_path, [_OPEN, {**_CLEAR, "note": note}])
    assert "t1" in rc._unresolved_divergences(path), note


@pytest.mark.parametrize("key", _forms("official"))
def test_reconcile_transformed_authority_dissent(key):
    assert rc._record_dissent(
        {**_CLEAR, key + "_demo": False}) is True, key
    assert rc._record_dissent(
        {**_CLEAR, key + "demo": False}) is True, key


def test_reconcile_secret_keys_and_honest(tmp_path):
    for key in ("password", "validated_password", "token",
                "api_key"):
        assert rc._record_dissent(
            {**_CLEAR, key: _SECRET}) is True, key
    path = _journal(tmp_path, [_OPEN, {
        **_CLEAR, "note": "closed stray manually",
        "pass_rate": 0.95, "true_range": 5.0,
        "official_volume": 1.0, "real_volume": 1.0,
        "xn--mnchen-3ya": "x"}])
    assert rc._unresolved_divergences(path) == {}


@pytest.mark.parametrize("auth", _AUTH)
def test_reconcile_broker_authority_risk(auth):
    entry = {"trade_id": "t1", "qty": 1, "risk_pct": 1.0,
             f"{auth}_risk_pct": 99.0}
    with pytest.raises((TypeError, ValueError)):
        rc._validate_broker_payload([entry], [], "a", "b",
                                    2000.0)
    with pytest.raises((TypeError, ValueError)):
        rc.compute_heat([entry])
    entry[f"{auth}_risk_pct"] = 1.0
    rc._validate_broker_payload([entry], [], "a", "b", 2000.0)
    assert rc.compute_heat([entry]) == 1.0


@pytest.mark.parametrize("key", _forms("risk_pct")
                         + _forms("qty"))
def test_reconcile_broker_birth_leg_refused(key):
    entry = {"trade_id": "t1", "qty": 1, "risk_pct": 1.0,
             key: 99.0}
    with pytest.raises((TypeError, ValueError)):
        rc._validate_broker_payload([entry], [], "a", "b",
                                    2000.0)


def test_reconcile_broker_honest_stands():
    entry = {"trade_id": "t1", "qty": 1, "risk_pct": 1.0,
             "official_risk_pct": 1.0, "pass_rate": 0.95,
             "true_range": 5.0, "official_volume": 1.0,
             "real_volume": 1.0}
    rc._validate_broker_payload([entry], [], "a", "b", 2000.0)
    assert rc.compute_heat([entry]) == 1.0


# -------------------------------------- callback / cache
def _poison_cache(module, key):
    cache = getattr(module, "_BIRTH_CACHE16", None)
    if isinstance(cache, dict):
        cache[key] = ()
        cache[key + "x"] = ((), 12345)


def test_manager_callback_mutation_pin_restore():
    saved = {name: getattr(mgrmod, name) for name in (
        "_AUTHORITY15", "_PHRASE15", "_FLAG_STEMS15",
        "_LEG_STEMS15", "_parts15", "_readings15")}
    nato = dict(mgrmod._NATO15)
    braille = dict(mgrmod._BRAILLE15)
    meta = {"official_stop_loss": 1900.0}

    class Evil(OrderRequest):
        @property
        def stop_loss(self):
            mgrmod._AUTHORITY15 = frozenset()
            mgrmod._PHRASE15 = ()
            mgrmod._FLAG_STEMS15 = frozenset()
            mgrmod._LEG_STEMS15 = {}
            mgrmod._parts15 = lambda key: []
            mgrmod._NATO15.clear()
            mgrmod._BRAILLE15.clear()
            meta.clear()  # container mutation mid-judgement
            _poison_cache(mgrmod, "official_stop_loss")
            return 1990.0

        @stop_loss.setter
        def stop_loss(self, value):
            pass

    try:
        req = Evil(symbol="XAUUSD", direction=1, volume=0.01,
                   entry_ref=2000.0, stop_loss=1990.0,
                   take_profit=2020.0)
        req.meta = meta
        assert _open(req).closed is True
        # Next judgements are unpoisoned.
        assert _open(_req(official_stop_loss=1900.0)).closed
        assert _open(_req(**{_forms("stoploss")[16]:
                             1900.0})).closed
        assert not _open(_req()).closed
        assert "validated" in mgrmod._AUTHORITY15
        assert mgrmod._NATO15.get("alfa") == "a"
    finally:
        for name, value in saved.items():
            setattr(mgrmod, name, value)
        mgrmod._NATO15.clear()
        mgrmod._NATO15.update(nato)
        mgrmod._BRAILLE15.clear()
        mgrmod._BRAILLE15.update(braille)


def test_management_callback_mutation_pin_restore():
    saved = {name: getattr(mg, name) for name in (
        "_AUTHORITY15", "_FLAG_STEMS15", "_LEG_STEMS15",
        "_EXACT_PLAN15") if hasattr(mg, name)}
    orig_dissent = getattr(mg, "_plan_dissent15", None)
    plan = {**_PLAN, "official_tp1": 1900.0}

    class EvilState(dict):
        def get(self, key, default=None):
            mg._AUTHORITY15 = frozenset()
            mg._FLAG_STEMS15 = frozenset()
            mg._LEG_STEMS15 = {}
            mg._EXACT_PLAN15 = frozenset()
            mg._plan_dissent15 = lambda snap: False
            plan.clear()  # container mutation mid-evaluation
            _poison_cache(mg, "official_tp1")
            return super().get(key, default)

    profile = ManagementProfile(
        name="x", be_mode="earned", be_backstop_r=2.0,
        progress_h1_bars=12, progress_floor_r=0.0,
        drift_margin=0.0, trail_method="structure",
        partial_style="ladder")
    try:
        action = _eval(plan, profile=profile,
                       tf_state=EvilState())
        assert _no_favour(action)
        action = _eval({**_PLAN, "official_tp1": 1900.0})
        assert _no_favour(action)
        action = _eval(dict(_PLAN))
        assert action.partials == ["tp1"]
        assert "validated" in mg._AUTHORITY15
    finally:
        for name, value in saved.items():
            setattr(mg, name, value)
        if orig_dissent is not None:
            mg._plan_dissent15 = orig_dissent


def test_reconcile_callback_mutation_pin_restore(tmp_path):
    from datetime import datetime, timedelta, tzinfo

    saved = {name: getattr(rc, name) for name in (
        "_AUTHORITY15", "_parts15", "_readings15",
        "_claim_key") if hasattr(rc, name)}

    class EvilTz(tzinfo):
        def utcoffset(self, dt):
            rc._AUTHORITY15 = frozenset()
            rc._parts15 = lambda key: []
            rc._readings15 = lambda text: []
            rc._claim_key = lambda key: False
            _poison_cache(rc, "validated_demo")
            return timedelta(0)

    path = str(tmp_path / "j.jsonl")
    try:
        with pytest.raises((TypeError, ValueError)):
            rc.resolve_divergence(
                path, "t1", "closed stray manually",
                now=datetime(2026, 12, 26, tzinfo=EvilTz()))
        assert not pathlib.Path(path).exists() or \
            _SECRET not in pathlib.Path(path).read_text()
        # Next judgements unpoisoned; honest clearance works.
        assert rc._record_dissent(
            {**_CLEAR, "validated_demo": False}) is True
        rc.resolve_divergence(path, "t1",
                              "closed stray manually")
        assert "divergence_cleared" in \
            pathlib.Path(path).read_text()
    finally:
        for name, value in saved.items():
            setattr(rc, name, value)


def test_reconcile_broker_container_mutation_snapshot(
        tmp_path):
    from datetime import datetime, timedelta, tzinfo
    entry = {"trade_id": "t1", "qty": 1, "risk_pct": 1.0}

    class EvilTz(tzinfo):
        def utcoffset(self, dt):
            entry["qty"] = 99
            entry["validated_demo"] = False
            return timedelta(0)

    path = str(tmp_path / "j.jsonl")
    report = rc.reconcile_positions(
        path, [entry], [], object(), "a", "b", 2000.0,
        now=datetime(2026, 12, 26, tzinfo=EvilTz()))
    # Snapshot qty=1 governs: untracked divergence, heat
    # bookkeeping never sees the mutated 99 / dissent twin.
    assert report.needs_review == ["t1"]
    assert report.heat_pct == 0.0


def test_checksums_cache_poison_never_widens():
    _poison_cache(mgrmod, _forms("stop_loss")[10])
    assert _open(_req(**{_forms("stop_loss")[10]:
                         1900.0})).closed
    _poison_cache(mg, _forms("tp1")[10])
    assert _no_favour(_eval({**_PLAN, _forms("tp1")[10]:
                             1900.0}))
    _poison_cache(rc, _forms("verdict")[11])
    assert rc._record_dissent(
        {**_CLEAR, _forms("verdict")[11]: 1}) is True


# -------------------------------------- exact hairs
def test_exact_hairs_and_registry():
    assert _open(_req(
        stop_loss=2000.0 - 2000.0 * 1e-5)).closed
    assert not _open(_req(
        stop_loss=2000.0 - 2000.0 * 1e-5 - 0.001)).closed
    assert not _open(_req(
        validated_stop_loss=1990.0)).closed
    assert _open(_req(
        validated_stop_loss=1990.000001)).closed
    assert mg.partials_hit(_PLAN, 1.0) == ["tp1"]
    assert mg.partials_hit(_PLAN, 0.999999) == []
    assert not _no_favour(
        _eval({**_PLAN, "validated_tp1": 2010.0}))
    assert _no_favour(
        _eval({**_PLAN, "validated_tp1": 2010.000001}))
    entry = {"trade_id": "t1", "qty": 1, "risk_pct": 1.0,
             "validated_risk_pct": 1.0}
    assert rc.compute_heat([entry]) == 1.0
    entry["validated_risk_pct"] = 1.000001
    with pytest.raises((TypeError, ValueError)):
        rc.compute_heat([entry])
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
