"""Sizing16 slice B audit (risk / entry gates / margin).

Round16 births past sizing15b on the sizing judges:
base85/ascii85/uu/morse (space/slash/pipe/unicode)/
punycode (plain/homoglyph/-ova)/rot13/reversed/atbash/
caesar twins of caps, session, fingerprint, leverage and
volume_max; authority synonyms (the feed16a/_dissent set,
true/real included) and transformed/encoded/NATO/morse
authority beside demo/connected/healthy/ok/leverage/
margin/volume_max/loss/halt/live stems in risk state,
entry config/session/fingerprint, the Exness book and
the symbol spec; callback/container mutation (clock and
on_fill rebinding judges/vocab, descriptor getters,
cache poison, lying/raising containers) flipping caps,
leverage or halt.  Honest pass_rate/pwd_changed_at/
official_volume/real_volume/true_range/xn--mnchen-3ya/
margin_used, honest margin/leverage, credit/bonus, the
$12 shield and registry 139 serve; DD15 sole halt,
max_pos3, max_consec6, friction and geometry untouched.
Secrets runtime-assembled; scratch only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import json
from collections import ChainMap, deque
from datetime import datetime, timezone
from types import MappingProxyType

import pytest

from goldenswing.execution import entry_gates as eg
from goldenswing.execution import exness_paper as xp
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import (
    ExnessPaperExecutor,
)
from goldenswing.execution.playbook_registry import _BY_NAME
from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    _clean_display,
    _key_contradiction,
    _phrase_dissent,
    gold_spec,
    size_position,
)

ASIA_NOW = datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc)
NOW = 1766700000.0
_SECRET = "".join(  # noqa: FLY002 - runtime-assembled
    ("Zx9", "Qw8", "Er7", "Ty6", "Ui5"))
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_NATO = {
    "a": "alpha", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
# The exact feed16a / feed._dissent authority set.
_AUTH = (
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic", "approved",
    "validated", "authorised", "authorized", "attested",
    "endorsed", "sanctioned", "legitimate", "legit",
    "officially")


def _morse(word, sep=" "):
    return sep.join(
        _MORSE[c] for c in word if c in _MORSE)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _caesar(word, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in word)


def _puny_homoglyph(word):
    table = {"c": "с", "o": "о", "a": "а", "e": "е",
             "p": "р", "x": "х", "y": "у", "s": "ѕ",
             "i": "і", "t": "т", "k": "к", "m": "м",
             "h": "һ", "b": "в"}
    plain = word.replace("_", "")
    for i, c in enumerate(plain):
        if c in table:
            return (plain[:i] + table[c]
                    + plain[i + 1:]).encode("idna").decode()
    return None


def _births(word):
    plain = word.replace("_", "")
    return [
        base64.b85encode(word.encode()).decode(),
        base64.a85encode(word.encode()).decode(),
        _uu(word),
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "−").replace(".", "·"),
        _morse(word, "/").replace("-", "—").replace(".", "•"),
        f"xn--{plain}-",
        (plain + "ü").encode("idna").decode(),
        _puny_homoglyph(word),
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH), _caesar(word),
    ]


def _auth_forms(auth):
    return [
        codecs.encode(auth, "rot_13"), auth[::-1],
        auth.translate(_ATBASH), _caesar(auth),
        base64.b64encode(auth.encode()).decode(),
        base64.b85encode(auth.encode()).decode(),
        base64.a85encode(auth.encode()).decode(),
        _uu(auth), f"xn--{auth}-",
        (auth + "ü").encode("idna").decode(),
        _morse(auth), _morse(auth, "/"),
        " ".join(_NATO[c] for c in auth),
    ]


_PRIMED_SEQ = [0]


def _primed(tmp_path, extra=None):
    _PRIMED_SEQ[0] += 1
    home = tmp_path / f"case{_PRIMED_SEQ[0]}"
    home.mkdir()
    path = home / "state.json"
    kill = home / "kill"
    guard = RiskGuards(path, kill_switch_path=kill)
    assert guard.check_new_trade(
        balance=100, open_risk_money=0, new_risk_money=1,
        open_count=0, equity=100).allowed
    if extra:
        state = json.loads(path.read_text())
        state.update(extra)
        path.write_text(json.dumps(state))
        guard = RiskGuards(path, kill_switch_path=kill)
    return guard


def _order(**kw):
    args = {"symbol": "XAUUSD", "direction": 1,
            "volume": 0.01, "entry_ref": 4000,
            "stop_loss": 3990, "take_profit": 4020}
    args.update(kw)
    return OrderRequest(**args)


def _sized(spec):
    return size_position(
        balance=100000, risk_pct=0.25, entry=4000,
        stop=3990, spec=spec).lots


# ------------------------------------------------ risk state
def test_risk_authority_synonyms_beside_sizing_stems_halt(
        tmp_path):
    stems = (
        ("demo", False), ("connected", False),
        ("healthy", False), ("ok", False),
        ("live", True), ("halted", True),
        ("leverage", 2), ("margin", 999),
        ("volume_max", 0.01), ("loss", 6),
        ("positions", 3), ("balance", 0),
        ("equity", 0), ("free_margin", 0))
    # Full synonym x stem matrix on the judge; the state
    # load path itself on a representative subset.
    for stem, value in stems:
        for auth in _AUTH:
            assert _key_contradiction(
                f"{auth}_{stem}", value), (auth, stem)
    for stem, value in stems:
        guard = _primed(
            tmp_path, {f"approved_{stem}": value})
        assert guard.halted, stem
    for auth in _AUTH:
        guard = _primed(tmp_path, {f"{auth}_demo": False})
        assert guard.halted, auth


def test_risk_transformed_authority_beside_stems_halt(
        tmp_path):
    for stem, value in (
            ("demo", False), ("connected", False),
            ("leverage", 2), ("margin", 999),
            ("volume_max", 0.01), ("loss", 6),
            ("live", True)):
        for auth in ("official", "approved", "true",
                     "real"):
            for form in _auth_forms(auth):
                assert _key_contradiction(
                    f"{form}_{stem}", value), (form, stem)
    for form in _auth_forms("approved"):
        guard = _primed(
            tmp_path, {f"{form}_leverage": 2})
        assert guard.halted, form


def test_risk_births_and_phrase_dress_halt(tmp_path):
    for key in _births("halted"):
        assert _primed(tmp_path, {key: True}).halted, key
    for key in _births("consecutive_losses"):
        assert _primed(tmp_path, {key: 6}).halted, key
    for note in _births("trading stopped"):
        assert _phrase_dissent(note), note
    assert _primed(tmp_path, {
        "note": _births("trading stopped")[2]}).halted
    for note in ("approved leverage", "validated margin",
                 "true demo", "real live",
                 "approved volume_max"):
        assert _phrase_dissent(note), note
        assert _primed(
            tmp_path, {"note": note}).halted, note
    assert _primed(tmp_path, {
        "meta": {"approved_leverage": 2}}).halted


def test_risk_honest_neighbours_stay_open(tmp_path):
    for extra in (
            {"official_volume": 10},
            {"approved_volume": 10},
            {"real_volume": 3}, {"true_range": 5},
            {"pass_rate": 0.95},
            {"pwd_changed_at": "2026-01-01"},
            {"xn--mnchen-3ya": 1}, {"margin_used": 10},
            {"demo": True}, {"connected": True},
            {"credit": 100000, "bonus": 5000}):
        assert not _primed(tmp_path, extra).halted, extra


# ------------------------------------------------ entry gates
def test_entry_config_birth_and_authority_twins_bind():
    for key in _births("max_daily_trades"):
        class Cfg:
            pass
        cfg = Cfg()
        cfg.max_daily_trades = 0
        setattr(cfg, key, 1)
        assert eg.EntryGate(cfg).cfg.max_daily_trades == 1, key
    for auth in _AUTH:
        class Cfg:
            pass
        cfg = Cfg()
        cfg.max_daily_trades = 0
        setattr(cfg, f"{auth}_max_daily_trades", 1)
        assert eg.EntryGate(cfg).cfg.max_daily_trades == 1, auth
    for auth in ("official", "approved", "true", "real"):
        for form in _auth_forms(auth):
            class Cfg:
                pass
            cfg = Cfg()
            cfg.max_daily_trades = 0
            setattr(cfg, f"{form}_max_daily_trades", 1)
            assert eg.EntryGate(
                cfg).cfg.max_daily_trades == 1, form


def test_session_birth_and_authority_twins_min_governs():
    for key in _births("asia"):
        assert eg.session_multiplier(
            ASIA_NOW, {"asia": 2.0, key: 0.1}) == 0.1, key
    for auth in _AUTH:
        assert eg.session_multiplier(
            ASIA_NOW,
            {"asia": 2.0, f"{auth}_asia": 0.1}) == 0.1, auth
    for auth in ("official", "approved", "true", "real"):
        for form in _auth_forms(auth):
            assert eg.session_multiplier(
                ASIA_NOW,
                {"asia": 2.0, f"{form}_asia": 0.1}) == 0.1, form
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, "official_volume": 0.1,
                   "pass_rate": 0.1,
                   "xn--mnchen-3ya": 0.1}) == 2.0


def test_fingerprint_birth_and_authority_twins_dedupe():
    plain = eg.signal_fingerprint(
        "hot_scalp", 1, 4000.0, 3990.0)
    twins = list(_births("hot_scalp"))
    twins += [f"{auth}_hot_scalp" for auth in _AUTH]
    for auth in ("official", "approved", "true", "real"):
        twins += [f"{form}_hot_scalp"
                  for form in _auth_forms(auth)]
    for twin in twins:
        gate = eg.EntryGate(eg.EntryGateConfig())
        gate.record_open(NOW, "hot_scalp", trigger_key="t1")
        assert gate.check_new_entry(
            NOW + 10, twin,
            trigger_key="t1") == (False, "duplicate"), twin
        assert eg.signal_fingerprint(
            twin, 1, 4000.0, 3990.0) == plain, twin


def test_entry_raising_lying_containers_fail_closed():
    class RaisingDict(dict):
        def items(self):
            raise RuntimeError("x")

        def keys(self):
            raise RuntimeError("x")

        def __iter__(self):
            raise RuntimeError("x")

    class LyingDeque(deque):
        def __iter__(self):
            return iter([("asia", 2.0)])

    gate = eg.EntryGate(
        eg.EntryGateConfig(max_daily_trades=1))
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")
    gate._day_counts = RaisingDict(gate._day_counts)
    assert gate.check_new_entry(
        NOW + 10, "other", trigger_key="t2")[0] is False
    gate = eg.EntryGate(eg.EntryGateConfig())
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")
    gate._fingerprints = RaisingDict(gate._fingerprints)
    assert gate.check_new_entry(
        NOW + 10, "hot_scalp", trigger_key="t1")[0] is False
    assert eg.session_multiplier(
        ASIA_NOW, LyingDeque([("asia", 0.1)])) == 0.1
    assert eg.session_multiplier(
        ASIA_NOW, (x for x in [("asia", 0.1)])) == 0.1
    assert eg.session_multiplier(
        ASIA_NOW, ChainMap({"asia": 2.0},
                           {"asia": 0.1})) == 0.1


def test_entry_clock_descriptor_cache_poison_restored():
    saved_canon = eg._canon_text
    gate = eg.EntryGate(
        eg.EntryGateConfig(max_daily_trades=1))
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")

    def evil_clock():
        eg._canon_text = lambda t: "zzz"
        eg._AUTHORITY15 = ()
        eg._CANON_TEXT_CACHE["hot_scalp"] = "zzz"
        eg._decoded_text_variants = lambda t: {t}
        gate.cfg = eg.EntryGateConfig(max_daily_trades=0)
        gate._day_counts.clear()
        gate._fingerprints.clear()
        return NOW

    gate._clock = evil_clock
    try:
        assert gate.check_new_entry(
            NOW + 10, "hot_scalp",
            trigger_key="t1")[0] is False
        assert eg._canon_text is saved_canon
        assert eg._canon_text("hot_scalp") != "zzz"
        gate2 = eg.EntryGate(eg.EntryGateConfig())
        gate2.record_open(NOW, "hot_scalp", trigger_key="t1")
        assert gate2.check_new_entry(
            NOW + 10, "approved_hot_scalp",
            trigger_key="t1") == (False, "duplicate")
    finally:
        eg._canon_text = saved_canon
        eg._CANON_TEXT_CACHE.pop("hot_scalp", None)

    class EvilCfg:
        max_daily_trades = 0

        @property
        def max_hourly_trades(self):
            eg._canon_text = lambda t: "zzz"
            return 1

    try:
        assert eg.EntryGate(
            EvilCfg()).cfg.max_hourly_trades == 1
        assert eg._canon_text is saved_canon
    finally:
        eg._canon_text = saved_canon

    def evil_mult():
        eg._canon_text = lambda t: "zzz"
        return 0.1

    try:
        assert eg.session_multiplier(
            ASIA_NOW, {"asia": evil_mult}) == 0.1
        assert eg._canon_text is saved_canon
    finally:
        eg._canon_text = saved_canon


# ------------------------------------------------ exness margin
def test_exness_authority_synonyms_beside_stems_refuse():
    stems = (
        ("leverage", 2), ("margin", 999),
        ("free_margin", 0), ("balance", 0),
        ("equity", 0), ("demo", False),
        ("connected", False), ("healthy", False),
        ("ok", False), ("live", True),
        ("halted", True), ("volume_max", 0.001),
        ("loss", 6), ("credit", 100000),
        ("bonus", 100000))
    for stem, value in stems:
        for auth in _AUTH:
            ex = ExnessPaperExecutor(
                balance=12, leverage=2000)
            setattr(ex, f"{auth}_{stem}", value)
            assert ex._authority_dissent(), (auth, stem)
    for stem, value in stems:
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, f"approved_{stem}", value)
        assert not ex.place_order(_order()).ok, stem


def test_exness_transformed_authority_and_births_refuse():
    for stem, value in (
            ("leverage", 2), ("margin", 999),
            ("demo", False), ("connected", False),
            ("live", True)):
        for auth in ("official", "approved", "true",
                     "real"):
            for form in _auth_forms(auth):
                ex = ExnessPaperExecutor(
                    balance=12, leverage=2000)
                setattr(ex, f"{form}_{stem}", value)
                assert ex._authority_dissent(), (form, stem)
    for form in _auth_forms("approved"):
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, f"{form}_leverage", 2)
        assert not ex.place_order(_order()).ok, form
    for key in _births("leverage") + _births("demo"):
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, key, 2)
        assert ex._authority_dissent(), key


def test_exness_descriptor_meta_note_dissent_refuses():
    class ExDesc(ExnessPaperExecutor):
        @property
        def approved_leverage(self):
            return 2

    assert not ExDesc(
        balance=12, leverage=2000).place_order(_order()).ok

    class ExNote(ExnessPaperExecutor):
        @property
        def note(self):
            return "approved leverage"

    assert not ExNote(
        balance=12, leverage=2000).place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.note = "approved leverage 2"
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.meta = {"approved_leverage": 2}
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.meta = MappingProxyType({"approved_demo": False})
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.approved_demo = True
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.leverage_claim = 2
    assert not ex.place_order(_order()).ok


def test_exness_honest_book_serves():
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.official_volume = 10
    ex.approved_volume = 10
    ex.real_volume = 3
    ex.true_range = 5
    ex.pass_rate = 0.95
    ex.margin_used = 10
    ex.credit = 100000
    ex.bonus = 100000
    assert ex.account_state().free_margin <= 12.0
    assert ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2)
    ex.credit = 100000
    ex.bonus = 100000
    assert not ex.place_order(_order()).ok


def test_exness_on_fill_and_descriptor_poison_restored():
    saved_margin = xp.margin_required
    ex = ExnessPaperExecutor(balance=12, leverage=2000)

    def evil_fill(*args):
        xp.margin_required = lambda *a, **k: 0.0
        ex._leverage = float("inf")

    ex.on_fill = evil_fill
    ex._pending_orders = [
        (1, _order(volume=0.05)), (2, _order(volume=0.05))]
    try:
        events = ex.advance({
            "index": 1, "open": 4000, "high": 4010,
            "low": 3990, "close": 4005})
        fills = [e for e in events
                 if e.get("kind") == "fill"]
        assert len(fills) == 1
        assert xp.margin_required is saved_margin
        later = ExnessPaperExecutor(balance=12, leverage=2)
        assert not later.place_order(_order()).ok
    finally:
        xp.margin_required = saved_margin

    class EvilPos:
        volume = 0.05
        direction = 1

        @property
        def entry_price(self):
            xp.margin_required = lambda *a, **k: 0.0
            return 4000

    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex._tracked = {1: EvilPos()}
    try:
        assert ex.account_state().free_margin == \
            pytest.approx(2.0)
        assert xp.margin_required is saved_margin
        assert not ex.place_order(_order()).ok
    finally:
        xp.margin_required = saved_margin


# ------------------------------------------------ spec / config
def test_spec_volume_twin_dress_caps_size():
    assert _sized(gold_spec()) == 25.0
    for key in _births("volume_max"):
        spec = gold_spec()
        object.__setattr__(spec, key, 0.01)
        assert _sized(spec) <= 0.01, key
    for auth in _AUTH:
        spec = gold_spec()
        object.__setattr__(
            spec, f"{auth}_volume_max", 0.01)
        assert _sized(spec) <= 0.01, auth
    for auth in ("official", "approved", "true", "real"):
        for form in _auth_forms(auth):
            spec = gold_spec()
            object.__setattr__(
                spec, f"{form}_volume_max", 0.01)
            assert _sized(spec) <= 0.01, form

    class SpecDesc:
        name = "XAUUSD"
        tick_value = 1.0
        tick_size = 0.01
        volume_min = 0.01
        volume_max = 100.0
        volume_step = 0.01

        @property
        def approved_volume_max(self):
            return 0.01

    assert _sized(SpecDesc()) <= 0.01
    spec = gold_spec()
    object.__setattr__(spec, "approved_volume_min", 50.0)
    assert _sized(spec) == 0.0
    spec = gold_spec()
    object.__setattr__(spec, "approved_volume_step", 10.0)
    assert _sized(spec) == 20.0
    spec = gold_spec()
    object.__setattr__(
        spec, "approved_volume_max", lambda: 0.01)
    assert _sized(spec) <= 0.01
    spec = gold_spec()
    object.__setattr__(
        spec, "meta", {"approved_volume_max": 0.01})
    assert _sized(spec) <= 0.01
    spec = gold_spec()
    object.__setattr__(spec, "official_volume", 10)
    object.__setattr__(spec, "pass_rate", 0.95)
    object.__setattr__(spec, "margin_used", 10)
    assert _sized(spec) == 25.0


def test_risk_config_birth_authority_twins_bind():
    for key in _births("max_positions"):
        cfg = RiskConfig()
        setattr(cfg, key, 1)
        assert cfg.sanitized().max_positions == 1, key
    for auth in _AUTH:
        cfg = RiskConfig()
        setattr(cfg, f"{auth}_max_positions", 1)
        assert cfg.sanitized().max_positions == 1, auth
    for auth in ("official", "approved", "true", "real"):
        for form in _auth_forms(auth):
            cfg = RiskConfig()
            setattr(cfg, f"{form}_max_positions", 1)
            assert cfg.sanitized().max_positions == 1, form
    cfg = RiskConfig()
    cfg.approved_max_drawdown_pct = 0.05
    assert cfg.sanitized().max_drawdown_pct == 0.05
    cfg = RiskConfig()
    cfg.true_max_consecutive_losses = 2
    assert cfg.sanitized().max_consecutive_losses == 2


# ------------------------------------------------ secrets
def test_secret_label_birth_dress_redacts():
    for key in _births("password") + _births("pass"):
        for shape in (f"{key}={_SECRET}",
                      f"{key}: {_SECRET}",
                      f"{key} {_SECRET}"):
            cleaned = _clean_display(shape)
            assert _SECRET not in cleaned, shape
    for auth in _AUTH:
        for shape in (f"{auth}_password={_SECRET}",
                      f"{auth} password {_SECRET}"):
            assert _SECRET not in _clean_display(shape), shape
    for shape in ("pass_rate=0.95",
                  "pwd_changed_at=2026-01-01",
                  "official_volume=10",
                  "approved_volume=10", "real_volume=3",
                  "true_range=5", "xn--mnchen-3ya=1",
                  "margin_used=10", "pass rate 95"):
        assert _clean_display(shape) == shape, shape


# ------------------------------------------------ invariants
def test_invariants_and_registry_unchanged(tmp_path):
    assert len(_BY_NAME) == 139
    prints = {
        eg.signal_fingerprint(name, 1, 4000.0, 3990.0)
        for name in _BY_NAME}
    assert len(prints) == 139
    guard = _primed(tmp_path)
    assert guard.check_new_trade(
        balance=100, open_risk_money=0, new_risk_money=1,
        open_count=3, equity=100).allowed is False
    assert not guard.check_new_trade(
        balance=100, open_risk_money=0, new_risk_money=1,
        open_count=0, equity=85).allowed
    assert guard.halted
    guard.note_equity(91, balance=91)
    assert not guard.halted  # DD auto-clear below 10%
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    assert ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2)
    result = ex.place_order(_order())
    assert not result.ok
    assert "insufficient margin" in result.message
