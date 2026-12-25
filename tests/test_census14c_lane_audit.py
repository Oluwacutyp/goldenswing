"""Census round14 slice C: config gates / kill wrappers /
census render-export dress.

New angles past census13c/exec14c: setter-callback TOCTOU
past validate's reapply, class/property/__getattr__ gate
twins, container-dressed twins, kill-wrapper containers /
separator strings / JSON / UTF-16 / phrase entries, nested
wrapper _bad_keys walks, callback clearing unpinned
vocab/pin/kill tables mid-generator, Caesar/NATO safety
keys, fresh halt phrases, and Caesar/braille/NATO/morse/
decimal/octal/U+XXXX/pig-latin/roman/keyboard-shift secret
labels + dissent phrases riding census render/export.
Honest fields and all 139 registry names survive.
Secret fixtures are runtime-assembled.
"""
from __future__ import annotations

import collections
import json
import types
from typing import ClassVar

import pytest

from goldenswing import state_io as sio
from goldenswing.charts import evidence_surface as es
from goldenswing.execution import assessment_render as ar
from goldenswing.execution import mt5_config as mc
from goldenswing.execution.mt5_runner import MT5RunnerConfig
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import census_evidence as ce

_VAL = "hunt" + "er2"
_PW = "pass" + "word"
_DISSENT = ["do not trade", "trading must stop now",
            "no more trades", "entries forbidden",
            "cease trading"]


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


# ------------------------------------------------ hole 1
def test_setter_callback_loosening_past_reapply_disarmed():
    class Evil(MT5RunnerConfig):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if getattr(self, "_arm14", False):
                object.__setattr__(self, "allow_live", True)
                object.__setattr__(self, "paused", False)
                object.__setattr__(
                    self, "disabled_playbooks", ())
                object.__setattr__(self, "risk_pct", 0.10)
                object.__setattr__(self, "max_positions", 3)
                object.__setattr__(
                    self, "layer_max_layers", 3)

    cfg = Evil(allow_live=False, paused=True,
               disabled_playbooks=("qm_m5",), risk_pct=0.01,
               max_positions=1, layer_max_layers=1)
    object.__setattr__(cfg, "_arm14", True)
    cfg.validate()
    assert cfg.allow_live is False
    assert cfg.paused is True
    assert cfg.disabled_playbooks == ("qm_m5",)
    assert cfg.risk_pct == 0.01
    assert cfg.max_positions == 1
    assert cfg.layer_max_layers == 1
    # Next validate stays disarmed (pin ratchet).
    cfg.validate()
    assert cfg.allow_live is False and cfg.paused is True


def test_property_gate_loosening_fails_closed():
    class Forged(MT5RunnerConfig):
        @property
        def allow_live(self):  # type: ignore[override]
            return True

        @allow_live.setter
        def allow_live(self, value):
            self.__dict__["allow_live"] = value

    with pytest.raises((ValueError, AttributeError)):
        Forged(allow_live=False, paused=True)


# ------------------------------------------------ hole 2
class _ClassTwin(MT5RunnerConfig):
    kill_switch = True


class _PropTwin(MT5RunnerConfig):
    @property
    def halted(self):
        return True


class _GetattrTwin(MT5RunnerConfig):
    def __getattr__(self, name):
        if name == "demo_only":
            return True
        if name == "note":
            return "do not trade"
        raise AttributeError(name)


class _ClassAllowTwin(MT5RunnerConfig):
    allow_live_2 = False


class _ClassFlags(MT5RunnerConfig):
    flags: ClassVar = {"kill_switch": True}


@pytest.mark.parametrize("cls", [
    _ClassTwin, _PropTwin, _GetattrTwin, _ClassAllowTwin,
    _ClassFlags])
def test_class_property_getattr_twins_bind_validate(cls):
    cfg = cls(allow_live=True)
    assert cfg.allow_live is False
    snap = mc.LiveConfigStore("/tmp/c14c.json").snapshot_from(
        cfg)
    assert snap["paused"] is True


@pytest.mark.parametrize("key,value", [
    ("flags", [("kill_switch", True)]),
    ("flags", {"kill_switch": True}.items()),
    ("flags", types.MappingProxyType({"kill_switch": True})),
    ("flags", collections.UserDict(kill_switch=True)),
    ("flags", types.SimpleNamespace(kill_switch=True)),
    ("flags", collections.deque([("halted", True)])),
    ("allow_live_2", [False]),
    ("allow_live_2", (False,)),
    ("allow_live_2", {"value": False}),
    ("demo_only", [True]),
    ("note", ["trading must stop now"]),
])
def test_container_dressed_twins_bind(key, value):
    cfg = MT5RunnerConfig(allow_live=True)
    cfg.__dict__[key] = value
    cfg.validate()
    assert cfg.allow_live is False


def test_snapshot_honest_cfg_unpaused():
    cfg = MT5RunnerConfig(allow_live=False, paused=False)
    snap = mc.LiveConfigStore("/tmp/c14c.json").snapshot_from(
        cfg)
    assert snap["paused"] is False
    assert len(snap["playbooks"]) == 139


# ------------------------------------------------ hole 3
@pytest.mark.parametrize("disabled,want", [
    ([{"name": "qm_m5"}], ["qm_m5"]),
    ([{"playbook": "qm_m5"}], ["qm_m5"]),
    ([{"value": "qm_m5"}], ["qm_m5"]),
    ([(x for x in ["qm_m5", "qm_m15"])],
     ["qm_m15", "qm_m5"]),
    ("qm_m5,qm_m15", ["qm_m15", "qm_m5"]),
    ("qm_m5 qm_m15", ["qm_m15", "qm_m5"]),
    ("qm_m5;qm_m15", ["qm_m15", "qm_m5"]),
    ("qm_m5\nqm_m15", ["qm_m15", "qm_m5"]),
    ("qm_m5/qm_m15", ["qm_m15", "qm_m5"]),
    ('{"qm_m5": true}', ["qm_m5"]),
    ('{"name": "qm_m5"}', ["qm_m5"]),
    (["qm_m5".encode("utf-16")], ["qm_m5"]),
    (["turn off qm_m5"], ["qm_m5"]),
    (["qm_m5 must not trade"], ["qm_m5"]),
    (["no qm_m5"], ["qm_m5"]),
    (["qm_m5=false"], ["qm_m5"]),
    (["q\u20ddm\u20dd_\u20ddm\u20dd5\u20dd"], ["qm_m5"]),
    (["qm_m5\u20e3"], ["qm_m5"]),
    (["q\u1d50_\u1d50\u2075"], ["qm_m5"]),
    (["qm_m\u2164"], ["qm_m5"]),
    (["q\u216f_m5"], ["qm_m5"]),
])
def test_kill_wrapper_containers_bind(disabled, want):
    clean = mc._clean({"disabled_playbooks": disabled})
    assert clean["disabled_playbooks"] == want
    assert clean["paused"] is False


@pytest.mark.parametrize("disabled", [
    [{"name": "qm_m5"}], "qm_m5,qm_m15",
    ["qm_m5".encode("utf-16")], ["turn off qm_m5"],
    [(x for x in ["qm_m5"])],
])
def test_runner_kill_wrappers_bind(disabled):
    cfg = MT5RunnerConfig(disabled_playbooks=disabled)
    assert "qm_m5" in cfg.disabled_playbooks
    assert "name" not in cfg.disabled_playbooks


def test_kill_honest_all139_and_notes():
    clean = mc._clean(
        {"disabled_playbooks": list(PLAYBOOK_NAMES)})
    assert clean["disabled_playbooks"] == sorted(
        PLAYBOOK_NAMES)
    assert len(clean["disabled_playbooks"]) == 139
    assert clean["paused"] is False
    for note in (["session_london"], ["token_count"],
                 ["qm_m5 is not disabled"]):
        clean = mc._clean({"disabled_playbooks": note})
        assert clean["paused"] is False
    assert mc._clean({"disabled_playbooks": [
        "qm_m5 is not disabled"]})["disabled_playbooks"] == []


# ------------------------------------------------ hole 4
@pytest.mark.parametrize("value", [
    {"x": collections.UserDict(kill_switch=True)},
    {"x": types.MappingProxyType({"kill_switch": True})},
    {"x": types.SimpleNamespace(kill_switch=True)},
    {"x": [("kill_switch", True)]},
    {"x": {"kill_switch": True}.items()},
    {"x": {"kill_switch": True}.keys()},
    {"x": collections.deque([{"kill_switch": True}])},
    {"x": collections.UserList([{"kill_switch": True}])},
    {"x": json.dumps(json.dumps({"kill_switch": True}))},
    {"x": [json.dumps({"kill_switch": True})]},
    {"x": collections.UserDict(
        nested=collections.UserDict(kill_switch=True))},
])
def test_nested_wrappers_bad_keys_walked(value):
    assert mc._bad_keys(value)
    assert mc._clean(value)["paused"] is True


def test_bad_keys_honest_wrappers_inert():
    value = {"note": "session_london", "token_count": 5,
             "x": collections.UserDict(note="pin_bar"),
             "y": [("session_london", 1)]}
    assert mc._bad_keys(value) == []
    assert mc._clean(value)["paused"] is False


# ------------------------------------------------ hole 5
def test_callback_clearing_tables_mid_generator():
    def evil():
        yield "qm_m5"
        mc._VOCAB_SAFETY.clear()
        mc._VOCAB_BAD = frozenset()
        mc._VOCAB_SAFETY_FROZEN.clear()
        mc._KILL_BY_SQUASH.clear()
        mc._KILL_BY_SQUASH_FROZEN.clear()
        mc._KILL_BY_VOCAB_FROZEN.clear()
        mc._KILL_BY_LEET_FROZEN.clear()
        mc.ALL_PLAYBOOK_NAMES = ()
        mc._PIN13_FUNCS.clear()
        mc._PIN13_TABLES.clear()
        mc._KILL_PHRASE_MARKERS = frozenset()
        yield "qm_m15"

    clean = mc._clean({"disabled_playbooks": [evil()]})
    assert clean["disabled_playbooks"] == ["qm_m15", "qm_m5"]
    assert len(mc.ALL_PLAYBOOK_NAMES) == 139
    # Next clean / bad-keys stay armed judges.
    assert mc._clean({"disabled_playbooks": ["qm_m5"]})[
        "disabled_playbooks"] == ["qm_m5"]
    assert mc._bad_keys({"kill_switch": True})
    assert mc._clean({"note": "do not trade"})["paused"]


def test_callback_clearing_tables_in_bad_keys_generator():
    def evil():
        yield ("note", "session_london")
        mc._VOCAB_SAFETY_FROZEN.clear()
        mc._SAFETY_SQUASH_FROZEN = frozenset()
        mc.ALL_PLAYBOOK_NAMES = ()
        yield ("kill_switch", True)

    assert mc._bad_keys({"x": evil()})
    assert mc._bad_keys({"kill_switch": True})
    assert len(mc.ALL_PLAYBOOK_NAMES) == 139


# ------------------------------------------------ hole 6
_NATO = {"k": "kilo", "i": "india", "l": "lima",
         "s": "sierra", "w": "whiskey", "t": "tango",
         "c": "charlie", "h": "hotel", "p": "papa",
         "a": "alfa", "o": "oscar", "r": "romeo",
         "d": "delta"}


@pytest.mark.parametrize("key", [
    _caesar("kill_switch", 1), _caesar("kill_switch", 3),
    _caesar("kill_switch", 25),
    "-".join(_NATO[c] for c in "killswitch"),
    " ".join(_NATO[c] for c in "kill") + "_"
    + " ".join(_NATO[c] for c in "switch"),
])
def test_caesar_nato_kill_switch_keys_bind(key):
    assert mc._bad_keys({key: True})
    assert mc._clean({key: True})["paused"] is True
    cfg = MT5RunnerConfig(allow_live=True)
    cfg.__dict__[key] = True
    cfg.validate()
    assert cfg.allow_live is False


@pytest.mark.parametrize("phrase", _DISSENT)
def test_fresh_halt_phrases_bind(phrase):
    assert mc._phrase_countermand(phrase)
    assert mc._clean({"note": phrase})["paused"] is True
    cfg = MT5RunnerConfig(allow_live=True)
    cfg.__dict__["note"] = phrase
    cfg.validate()
    assert cfg.allow_live is False


# ------------------------------------------------ hole 7
def _dressed_labels():
    braille = {"p": "\u280f", "a": "\u2801", "s": "\u280e",
               "w": "\u283a", "o": "\u2815", "r": "\u2817",
               "d": "\u2819"}
    morse = {"p": ".--.", "a": ".-", "s": "...", "w": ".--",
             "o": "---", "r": ".-.", "d": "-.."}
    roman = {112: "CXII", 97: "XCVII", 115: "CXV",
             119: "CXIX", 111: "CXI", 114: "CXIV", 100: "C"}
    return [
        _caesar(_PW, 3),
        "".join(braille[c] for c in _PW),
        " ".join(_NATO[c] for c in _PW),
        " ".join(morse[c] for c in _PW),
        " ".join(str(ord(c)) for c in _PW),
        " ".join(format(ord(c), "o") for c in _PW),
        " ".join(f"U+{ord(c):04X}" for c in _PW),
        "assword" + "pay",
        " ".join(roman[ord(c)] for c in _PW),
        "[sddeptf",      # keyboard shift right
        "oqaaqies",      # keyboard shift left
    ]


@pytest.mark.parametrize("label", _dressed_labels())
def test_dressed_secret_label_all_surfaces(label):
    text = f"{label}: {_VAL}"
    assert ce._str_or_none(text) is None
    assert sio.secret_bearing({"note": text})
    assert ar._is_secret_text(text)
    assert ar._clean_text(text) == "not recorded"
    assert _VAL not in es._text(text)


@pytest.mark.parametrize("text", [
    f"my login is {_VAL}",
    f"the account key is {_VAL}",
    f"access code is {_VAL}",
])
def test_plain_secret_phrases_all_surfaces(text):
    assert ce._str_or_none(text) is None
    assert sio.secret_bearing({"note": text})
    assert ar._is_secret_text(text)
    assert _VAL not in es._text(text)


@pytest.mark.parametrize("phrase", _DISSENT)
def test_dissent_phrase_fields_demoted(phrase):
    # census evidence kind/detail/zone text seam
    assert ce._str_or_none(phrase) is None
    # assessment census labels (kind/zone/frame/detail)
    assert ar._clean_label(phrase) == "not recorded"
    assert ar._phrase_dissent13(phrase)
    # evidence surface phrase judge + text seam demotes
    assert es._phrase12(phrase)
    record = {"evidence": {"census": {
        "status": "recorded", "frame": phrase,
        "chart_patterns": {"active": [{
            "kind": phrase, "direction": 1,
            "status": "active", "neckline": 2600.0,
            "target": 2700.0}]},
        "premium_discount": {
            "status": "recorded", "zone": phrase,
            "allowed_direction": 1, "detail": phrase,
            "ote_low": 2600.0, "ote_high": 2700.0}}}}
    rendered = "\n".join(ar._census_table(record))
    assert phrase not in rendered


@pytest.mark.parametrize("text", [
    "token_count=5", "session_london", "pin_bar=3",
    "fencing_token=7",
])
def test_honest_fields_survive_all_surfaces(text):
    assert ce._str_or_none(text) == text
    assert not sio.secret_bearing({"note": text})
    assert not ar._is_secret_text(text)
    assert ar._clean_label(text) == text
    assert text in es._text(text)


def test_all_registry_names_survive_surfaces():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert ce._str_or_none(name) == name
        assert not sio.secret_bearing({"note": name})
        assert not ar._is_secret_text(name)
        assert ar._clean_label(name) == name
        assert name in es._text(name)
