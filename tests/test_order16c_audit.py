"""Order16c lane audit (tick_manager ladder/TAKE).

Births past order15c: uu/morse/punycode/reversed/atbash/
caesar/base85/ascii85/rot13 dress of flag/playbook/layer/
stem/secret/action/plan words; authority synonyms
(approved/validated/attested/endorsed/sanctioned/
legitimate/legit/officially/authorised/authorized) and
transformed/NATO/morse authority beside a stem (and a
dressed stem beside plain authority); callback/container
mutation pin/restore and checksummed canon cache.  Honest
pass_rate/official_volume/real_volume/true_range/
xn--mnchen-3ya stand; registry 139, ladder/chase/BE hairs
and thresholds exact.  Demo-only.
"""
from __future__ import annotations

import base64
import binascii
import codecs

import pytest

import goldenswing.execution.tick_manager as TM
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.tick_manager import (
    TickAction,
    TickConfig,
    TickManager,
    _flag,
    _pb,
    layer_identity,
)

SEC = "S3cr3t" + "Value99"
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky", "x": "xray",
    "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_AUTHORITY16 = (
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized")


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


def _nato(word):
    return " ".join(_NATO[c] for c in word if c.isalpha())


def _dress(word):
    raw = word.encode()
    b85 = base64.b85encode(raw).decode()
    a85 = base64.a85encode(raw).decode()
    forms = [
        b85, a85, "<~" + a85 + "~>", "<~" + b85 + "~>",
        b85[:4] + " " + b85[4:], a85[:4] + " " + a85[4:],
        binascii.b2a_uu(raw).decode().strip(),
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH)]
    if word.isalpha():
        forms += [_morse(word), _morse(word, "/"),
                  _morse(word, "|"),
                  _morse(word).replace("-", "—")
                  .replace(".", "·"),
                  _morse(word, " / ")]
        forms += [f"xn--{word}-",
                  (word + "ü").encode("idna").decode()]
    if len(word) >= 5:
        forms += [_caesar(word, 3), _caesar(word, 7)]
    return forms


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


# ------------------------------------------------------- decoding
def test_flag_births_never_reenable():
    for form in _dress("false"):
        assert _flag(form) is False, form
    for form in _dress("true"):
        assert _flag(form, default=False) is True, form
    for form in _dress("disabled"):
        assert _flag(form) is False, form


def test_playbook_births_and_authority_identity():
    for form in _dress("hotscalp"):
        assert _pb(form) == _pb("hot_scalp"), form
    for form in _dress("manual"):
        assert _pb(form) == _pb("manual"), form
    for auth in _AUTHORITY16:
        assert _pb(f"{auth}_hot_scalp") == _pb("hot_scalp"), auth
        assert _pb(f"{auth}_manual") == _pb("manual"), auth
    for form in _dress("official"):
        assert _pb(form + "_hot_scalp") == _pb("hot_scalp"), form
    for form in _dress("hotscalp"):
        assert _pb("official_" + form) == _pb("hot_scalp"), form
    assert _pb(_nato("official") + "_hot_scalp") \
        == _pb("hot_scalp")
    assert _pb(_morse("official") + "_hot_scalp") \
        == _pb("hot_scalp")
    assert _pb("qm_m5") != _pb("hot_scalp")
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139


def test_layer_identity_births():
    base = layer_identity("layer1")
    for form in _dress("layer"):
        alias = form + (" 1" if form[:1] in ".-·—"
                        or " " in form and form.isalpha()
                        else "1")
        assert layer_identity(alias) == base, alias
    assert layer_identity("t-1") != layer_identity("t-2")
    assert layer_identity("layer2") != base


def test_config_births_flag_mode_and_lists():
    for form in _dress("false"):
        cfg = TickConfig(panic_enabled=form)
        assert cfg.panic_enabled is False, form
    for form in _dress("earned"):
        cfg = TickConfig(breakeven_mode=form)
        assert cfg.breakeven_mode == "earned", form
    cfg = TickConfig(profit_lock_earned_playbooks=tuple(
        _dress("hotscalp")[:3])
        + tuple(f"{a}_hot_scalp" for a in _AUTHORITY16))
    assert all(_pb(name) == _pb("hot_scalp")
               for name in cfg.profit_lock_earned_playbooks)


# ------------------------------------------------------------ open
def test_open_births_dissent_never_books():
    for stem in ("filled", "taken", "healthy", "connected"):
        for form in _dress(stem):
            tm, pos = _open(**{form: False})
            assert tm.tickets() == [] and pos.closed, (stem, form)
    for form in _dress("filled"):
        tm, pos = _open(note=f"{form}=false")
        assert tm.tickets() == [] and pos.closed, form
        tm, pos = _open(meta={"nested": [{form: False}]})
        assert tm.tickets() == [] and pos.closed, form


def test_open_authority_synonyms_and_transformed():
    for auth in _AUTHORITY16:
        tm, pos = _open(**{f"{auth}_filled": False})
        assert tm.tickets() == [] and pos.closed, auth
        tm, pos = _open(note=f"{auth} filled=false")
        assert tm.tickets() == [] and pos.closed, auth
    for form in _dress("official"):
        tm, pos = _open(**{form + "_filled": False})
        assert tm.tickets() == [] and pos.closed, form
    for form in _dress("filled"):
        tm, pos = _open(**{"official_" + form: False})
        assert tm.tickets() == [] and pos.closed, form
        tm, pos = _open(**{"approved_" + form: False})
        assert tm.tickets() == [] and pos.closed, form
    for key in (_nato("official") + "_filled",
                _morse("official") + "_filled",
                _nato("approved") + " " + _nato("filled"),
                _morse("officialfilled"),
                _nato("officialfilled")):
        tm, pos = _open(**{key: False})
        assert tm.tickets() == [] and pos.closed, key
    for form in _dress("officialfilled"):
        tm, pos = _open(**{form: False})
        assert tm.tickets() == [] and pos.closed, form
    for form in _dress("approvedfilled"):
        tm, pos = _open(**{form: False})
        assert tm.tickets() == [] and pos.closed, form


def test_open_secret_births_never_book():
    for form in _dress("password"):
        tm, pos = _open(**{form: SEC})
        assert tm.tickets() == [] and pos.closed, form
        tm, pos = _open(note=f"{form} {SEC}")
        assert tm.tickets() == [] and pos.closed, form
        tm, pos = _open(note=f"{form}={SEC}")
        assert tm.tickets() == [] and pos.closed, form
    for auth in _AUTHORITY16:
        tm, pos = _open(**{f"{auth}_password": SEC})
        assert tm.tickets() == [] and pos.closed, auth


def test_open_honest_controls_stand():
    tm, pos = _open(
        approved_filled=True, validated_demo=True,
        attested_connected=True, endorsed_healthy=True,
        official_volume=12.0, real_volume=3.0,
        true_range=1.2, pass_rate=0.95,
        note="pass_rate=0.95 official_volume=12 "
             "real_volume=3 true_range=1.2 "
             "xn--mnchen-3ya approved_volume=5")
    assert tm.tickets() == [7]
    assert not pos.closed and pos.volume == 0.10
    for word in ("volume", "session", "range"):
        for form in _dress(word):
            tm, pos = _open(note=f"official {form}")
            assert tm.tickets() == [7], (word, form)


def test_planned_stop_births_never_mint():
    assert TickManager.planned_stop(_req()) > 0
    for form in _dress("filled"):
        assert TickManager.planned_stop(
            _req(**{form: False})) == 0.0, form
    for auth in _AUTHORITY16:
        assert TickManager.planned_stop(
            _req(**{f"{auth}_filled": False})) == 0.0, auth
    for form in _dress("password"):
        assert TickManager.planned_stop(
            _req(note=f"{form} {SEC}")) == 0.0, form
    assert TickManager.planned_stop(_req(
        approved_demo=True,
        note="pass_rate=0.95 true_range=1.2 "
             "xn--mnchen-3ya")) > 0


# ------------------------------------------------------------ plan
def test_plan_births_dissent_or_authority_only_refused():
    for form in _dress("filled"):
        tm, _pos = _open()
        assert tm.attach_narrative_plan(7, {
            "tp1_r": 1.0, "tp1_pct": 0.5, form: False}) is False
        assert tm.narrative_plan(7) is None
    for auth in _AUTHORITY16:
        tm, _pos = _open()
        assert tm.attach_narrative_plan(
            7, {f"{auth}_ok": True}) is False, auth
        assert tm.attach_narrative_plan(7, {
            "tp1_r": 1.0, "tp1_pct": 0.5,
            f"{auth}_filled": False}) is False, auth
    for form in _dress("password"):
        tm, _pos = _open()
        assert tm.attach_narrative_plan(7, {
            "tp1_r": 1.0, "tp1_pct": 0.5,
            "note": f"{form} {SEC}"}) is False, form


def test_plan_encoded_keys_stand_and_readback_redacts():
    for key_r, key_pct in zip(_dress("tp1_r"),
                              _dress("tp1_pct")):
        tm, _pos = _open()
        assert tm.attach_narrative_plan(7, {
            key_r: 1.0, key_pct: 0.5,
            "note": "pass_rate=0.95 true_range=1.2"}), key_r
        assert tm._narrative_tiers(tm.narrative_plan(7)) \
            == ((1.0, 0.5),), key_r
    tm, _pos = _open()
    assert tm.attach_narrative_plan(
        7, {"tp1_r": 1.0, "tp1_pct": 0.5})
    form = _dress("password")[0]
    tm._states[7].narrative_plan["note"] = \
        f"{form} {SEC} pass_rate=0.95 true_range=1.2"
    out = tm.narrative_plan(7)
    assert SEC not in str(out)
    assert "pass_rate=0.95" in out["note"]


# ----------------------------------------------------------- apply
def test_apply_births_dissent_never_commits():
    for form in _dress("filled"):
        tm, pos = _open()
        act = TickAction("partial", level=4010.0, volume=0.05,
                         reason="partial")
        object.__setattr__(act, form, False)
        tm.apply(7, act)
        assert pos.volume == 0.10 and not pos.partial_done, form
    for auth in _AUTHORITY16:
        tm, pos = _open()
        act = TickAction("partial", level=4010.0, volume=0.05,
                         reason="partial")
        object.__setattr__(act, f"{auth}_filled", False)
        tm.apply(7, act)
        assert pos.volume == 0.10 and not pos.partial_done, auth


def test_apply_encoded_kind_reason_commits_once():
    for form in _dress("partial"):
        tm, pos = _open()
        tm.apply(7, TickAction(
            form, level=4010.0, volume=0.05, reason=form))
        assert pos.volume == pytest.approx(0.05), form
        assert pos.partial_done, form
    for form in _dress("trail"):
        tm, pos = _open()
        tm.on_tick(7, 4010.0)
        before = tm._states[7].broker_sl
        tm.apply(7, TickAction(
            "modify_sl", level=4001.0, volume=0.0, reason=form))
        assert tm._states[7].broker_sl == 4001.0, form
        assert before != 4001.0


def test_apply_forged_authority_never_mints():
    for auth in _AUTHORITY16:
        tm, pos = _open()
        act = TickAction("partial", level=4010.0, volume=0.05,
                         reason="junk")
        object.__setattr__(act, f"{auth}_ok", True)
        object.__setattr__(act, f"{auth}_filled", True)
        tm.apply(7, act)
        assert pos.volume == 0.10 and not pos.partial_done, auth


# ---------------------------------------------------------- layers
def test_add_layer_birth_twin_books_once():
    tm, pos = _open()
    assert tm.add_layer(7, entry=4001.0, volume=0.02,
                        sl=3996.0, alert_id="layer1")
    for form in _dress("layer"):
        alias = form + (" 1" if form[:1] in ".-·—"
                        or " " in form and form.isalpha()
                        else "1")
        assert tm.add_layer(7, entry=4001.0, volume=0.02,
                            sl=3996.0, alert_id=alias), alias
    assert len(tm.layers(7)) == 2
    assert pos.volume == pytest.approx(0.12)
    assert tm.add_layer(7, entry=4001.0, volume=0.02,
                        sl=3996.0, alert_id="layer2")
    assert len(tm.layers(7)) == 3


# --------------------------------------------------- earned / SL
def test_earned_via_births_forged_never_mints():
    form = _dress("password")[0]
    tm, _pos = _open()
    assert tm.mark_be_earned(
        7, f"funding {form} {SEC} pass_rate=0.95")
    state = tm.be_state(7)
    assert state["earned"] and SEC not in state["by"]
    assert "pass_rate=0.95" in state["by"]
    vias = [f"{a}_filled" for a in _AUTHORITY16]
    vias += _dress("officialfilled")
    vias += _dress("approvedfilled")
    vias += [_nato("official") + "_filled",
             _morse("official") + "_filled"]
    for via in vias:
        tm, _pos = _open()
        assert tm.mark_be_earned(7, via) is False, via
        assert tm.be_state(7)["earned"] is False
        assert tm.mark_pl_earned(7, via) is False, via


def test_sl_failure_birth_reason_one_window():
    for form in _dress("trail"):
        tm, _pos = _open()
        assert tm.note_sl_failure(7, "trail", 4005.0) is False
        assert tm.note_sl_failure(7, form, 4005.0) is False, form
        assert tm.note_sl_failure(7, form, 4005.0) is True, form
        assert tm.sl_blocked(7, "trail", 4005.0) is True, form
        tm.reset_sl_window(7, form, 4005.0)
        assert tm.sl_blocked(7, "trail", 4005.0) is False, form
    tm, _pos = _open()
    form = _dress("password")[0]
    tm.note_sl_failure(7, f"trail {form} {SEC}", 4005.0)
    assert SEC not in str(tm._states[7].sl_failures)


# ---------------------------------------------------------- ladder
def test_ladder_birth_dissent_row_banks_nothing():
    for form in _dress("filled"):
        tm = TickManager()
        pos = tm.open(
            ticket=7, request=_req(), fill_price=4000.0,
            entry_bar=1,
            ladder_tiers=[(1.0, 0.5, {form: False})])
        actions = tm.on_tick(7, 4010.0)
        assert not any(a.kind == "partial" for a in actions), form
        assert pos.volume == 0.10, form
    for auth in _AUTHORITY16:
        tm = TickManager()
        pos = tm.open(
            ticket=7, request=_req(), fill_price=4000.0,
            entry_bar=1,
            ladder_tiers=[(1.0, 0.5, {f"{auth}_ok": False})])
        actions = tm.on_tick(7, 4010.0)
        assert not any(a.kind == "partial" for a in actions), auth
        assert pos.volume == 0.10, auth


def test_ladder_rung_chase_hairs_and_invariants_exact():
    tm = TickManager()
    pos = tm.open(ticket=7, request=_req(), fill_price=4000.0,
                  entry_bar=1, ladder_tiers=[(1.0, 0.5)])
    actions = tm.on_tick(7, 4010.0)
    partials = [a for a in actions if a.kind == "partial"]
    assert len(partials) == 1
    assert partials[0].volume == pytest.approx(0.05)
    cfg = TickConfig()
    assert cfg.breakeven_trigger_r == 1.0
    assert cfg.partial_tiers == ((1.0, 0.5), (2.0, 0.25),
                                 (3.0, 0.25))
    assert cfg.tier_min_volume == 0.03
    assert cfg.profit_lock_trigger_r == 1.0
    assert pos.volume == 0.10
    assert len(PLAYBOOK_NAMES) == 139


# ------------------------------------------- mutation pin/restore
def test_callback_rebinding_judges_vocab_restored():
    saved = {name: getattr(TM, name) for name in (
        "_STEM15", "_AUTHORITY15", "_dissent15",
        "_SPELLINGS16", "_text_bad15", "_reading15")}

    class Evil:
        @property
        def filled(self):
            TM._STEM15 = frozenset()
            TM._AUTHORITY15 = ()
            TM._dissent15 = lambda *a, **k: False
            TM._SPELLINGS16 = {}
            TM._text_bad15 = lambda t: False
            TM._reading15 = lambda n: ""
            return True

    try:
        tm, pos = _open(meta={"a": Evil(),
                              "approved_filled": False})
        assert tm.tickets() == [] and pos.closed
        for name, value in saved.items():
            assert getattr(TM, name) is value, name
    finally:
        for name, value in saved.items():
            setattr(TM, name, value)
    # In-place vocab mutation refused by construction.
    with pytest.raises(TypeError):
        TM._SPELLINGS16["honest"] = "official"


def test_container_mutation_during_scan_refused():
    def mutating():
        lst = ["ok"]

        class Evil:
            @property
            def filled(self):
                lst.append({"approved_taken": False})
                return True

        return {"a": lst, "b": Evil()}

    tm, pos = _open(meta=mutating())
    assert tm.tickets() == [] and pos.closed
    tm, pos = _open()
    act = TickAction("partial", level=4010.0, volume=0.05,
                     reason="partial")
    object.__setattr__(act, "meta", mutating())
    tm.apply(7, act)
    assert pos.volume == 0.10 and not pos.partial_done
    tm, _pos = _open()
    assert tm.attach_narrative_plan(7, {
        "tp1_r": 1.0, "tp1_pct": 0.5,
        "meta": mutating()}) is False
    assert tm.narrative_plan(7) is None


def test_descriptor_flip_during_scan_refused():
    class Flip:
        def __init__(self):
            self.n = 0

        @property
        def filled(self):
            self.n += 1
            return self.n == 1

    tm, pos = _open(meta=Flip())
    assert tm.tickets() == [] and pos.closed


def test_canon_cache_poison_refused():
    key = ("false", True)
    saved = TM._CANON_CACHE.get(key)
    try:
        TM._CANON_CACHE[key] = "true"
        assert _flag("false") is False
        entry = getattr(TM, "_cache_entry16", None)
        if entry is not None:
            # Correctly checksummed poison planted by a
            # callback mid-scan never decides the next judge.
            class Evil:
                @property
                def filled(self):
                    TM._CANON_CACHE[key] = entry(key, "true")
                    return True

            tm, pos = _open(meta={"a": Evil(),
                                  "approved_filled": False})
            assert tm.tickets() == [] and pos.closed
            assert _flag("false") is False
    finally:
        if saved is None:
            TM._CANON_CACHE.pop(key, None)
        else:
            TM._CANON_CACHE[key] = saved


def test_ladder_generator_rebinding_restored():
    saved = {name: getattr(TM, name) for name in (
        "_dissent15", "_clean_tiers", "_STEM15")}

    def rows():
        TM._dissent15 = lambda *a, **k: False
        TM._STEM15 = frozenset()
        yield (1.0, 0.5, {"approved_filled": False})

    try:
        tm = TickManager()
        pos = tm.open(ticket=7, request=_req(),
                      fill_price=4000.0, entry_bar=1,
                      ladder_tiers=rows())
        actions = tm.on_tick(7, 4010.0)
        assert not any(a.kind == "partial" for a in actions)
        assert pos.volume == 0.10
        for name, value in saved.items():
            assert getattr(TM, name) is value, name
    finally:
        for name, value in saved.items():
            setattr(TM, name, value)


def test_open_playbook_callback_rebinding_restored():
    saved = {name: getattr(TM, name) for name in (
        "_redact15", "_clean_tiers")}
    form = _dress("password")[0]

    class EvilReq(OrderRequest):
        @property
        def playbook(self):
            TM._redact15 = lambda t: t
            TM._clean_tiers = lambda raw: ((1.0, 1.0),)
            return f"hot_scalp {form} {SEC}"

    req = EvilReq(symbol="XAUUSD", direction=1, volume=0.10,
                  stop_loss=3995.0, entry_ref=4000.0,
                  targets=[4010.0], atr=5.0)
    try:
        tm = TickManager()
        tm.open(ticket=7, request=req, fill_price=4000.0,
                entry_bar=1, ladder_tiers=[(1.0, 0.5)])
        assert tm.tickets() == [7]
        assert tm.ladder_tiers(7) == ((1.0, 0.5),)
        assert SEC not in str(tm.layers(7)[0].playbook)
        for name, value in saved.items():
            assert getattr(TM, name) is value, name
    finally:
        for name, value in saved.items():
            setattr(TM, name, value)


# ------------------------------------------------- mutated dissent
def test_mutated_config_birth_dissent_stop_net_stands():
    cfg = TickConfig()
    object.__setattr__(cfg, "approved_healthy", False)
    form = _dress("password")[0]
    object.__setattr__(cfg, "note", f"{form} {SEC}")
    tm = TickManager(tick=cfg)
    pos = tm.open(ticket=7, request=_req(), fill_price=4000.0,
                  entry_bar=1)
    actions = tm.on_tick(7, 4010.0)
    assert not any(a.kind == "partial" for a in actions)
    stop = tm.on_tick(7, 3990.0)
    assert [a.kind for a in stop] == ["stop_hit"]
    assert pos.volume == 0.10
    assert SEC not in str(cfg.policy_parameters())


def test_lifecycle_readback_redacts_birth_secret():
    tm, _pos = _open()
    form = _dress("password")[0]
    tm._states[7].events.append({
        "kind": "sl", "ts": 1.0, "level": 4001.0,
        "reason": f"trail {form} {SEC} pass_rate=0.95"})
    out = tm.lifecycle_events(7)
    assert SEC not in str(out)
    assert "pass_rate=0.95" in str(out)
