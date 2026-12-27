"""Sizing round17 slice B audit: entry gates / Exness
margin book / risk spec+config.

Probed on 4e56194: chunked/mixed/double b85/a85/uu/
b64/hex/b32 twins of max_daily_trades / asia /
hot_scalp / leverage / volume_max / max_positions,
morse broken-bar/fullwidth separators, round17
authority synonyms beside caps/session/fingerprint/
leverage/margin/demo stems, transformed authority
(incl. space-chunked authority beside a stem),
chunked/double secret assignments leaking the display
scrubber, and planted canon caches.  Honest
pass_rate/pwd_index/token_count/true_range/sealed_
volume/registered_agent/accepted_volume/xn--mnchen-3ya,
honest margin/leverage at true scale, DD15 sole halt
with auto-clear, max_positions 3, max_consecutive 6
and registry 139 serve.  Fake credential only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS

from goldenswing.execution import entry_gates as eg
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
SECRET = bytes([90,120,57,81,119,56,69,114,55,84,121,54,85,105,53,79,112,52]).decode()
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
    return sep.join(_MORSE[c] for c in word if c in _MORSE)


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
                base64.b64encode, base64.b32encode):
        blob = enc(stem.encode()).decode()
        out += [_chunk(blob, ","), _chunk(blob, ";"),
                _chunk(blob, "|"), _chunk(blob, " "),
                _mixed(blob),
                blob[:3] + "," + blob[3:7] + "," + blob[7:],
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ",")]
    uu = _uu(stem)
    out += [_chunk(uu, ","), _chunk(uu, ";"), _mixed(uu),
            uu[:3] + "," + uu[3:], _chunk(uu, " ")]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _mixed(hx),
            base64.b64encode(hx.encode()).decode()]
    out += [_morse(stem, "¦"), _morse(stem, "｜"),
            _caesar(stem, 1), _caesar(stem, 25),
            stem.translate(_ATBASH), stem[::-1],
            codecs.encode(stem, "rot_13")]
    return out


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


_PRIMED_SEQ = [0]


def _primed(tmp_path, extra=None):
    seq = _PRIMED_SEQ
    seq[0] += 1
    home = tmp_path / f"case{seq[0]}"
    home.mkdir()
    path = home / "state.json"
    guard = RiskGuards(path, kill_switch_path=home / "kill")
    assert guard.check_new_trade(
        balance=100, open_risk_money=0, new_risk_money=1,
        open_count=0, equity=100).allowed
    if extra:
        state = json.loads(path.read_text())
        state.update(extra)
        path.write_text(json.dumps(state))
        guard = RiskGuards(
            path, kill_switch_path=home / "kill")
    return guard


# ------------------------------------------------ entry gates
def test_entry_chunked_double_and_synonym_twins_bind():
    for key in _forms("maxdailytrades")[::2]:
        cfg = NS(max_daily_trades=0)
        setattr(cfg, key, 1)
        assert eg.EntryGate(
            cfg).cfg.max_daily_trades == 1, key
    for auth in SYNONYMS:
        cfg = NS(max_daily_trades=0)
        setattr(cfg, f"{auth}_max_daily_trades", 1)
        assert eg.EntryGate(
            cfg).cfg.max_daily_trades == 1, auth
        assert eg.session_multiplier(
            ASIA_NOW,
            {"asia": 2.0, f"{auth}_asia": 0.1}) == 0.1, auth
        gate = eg.EntryGate(eg.EntryGateConfig())
        gate.record_open(NOW, "hot_scalp", trigger_key="t1")
        assert gate.check_new_entry(
            NOW + 10, f"{auth}_hot_scalp",
            trigger_key="t1") == (False, "duplicate"), auth
    for key in _forms("asia"):
        assert eg.session_multiplier(
            ASIA_NOW, {"asia": 2.0, key: 0.1}) == 0.1, key
    for key in _forms("hotscalp")[::2]:
        gate = eg.EntryGate(eg.EntryGateConfig())
        gate.record_open(NOW, "hot_scalp", trigger_key="t1")
        assert gate.check_new_entry(
            NOW + 10, key,
            trigger_key="t1") == (False, "duplicate"), key
    # Transformed authority beside session/cap stems,
    # incl. space-chunked authority.
    for form in _forms("accepted")[::3] + _forms("sealed")[::4]:
        assert eg.session_multiplier(
            ASIA_NOW,
            {"asia": 2.0, f"{form}_asia": 0.1}) == 0.1, form
    # Punycode homoglyph identity with underscore.
    homo = "hоt_scalp".encode("idna").decode()
    gate = eg.EntryGate(eg.EntryGateConfig())
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")
    assert gate.check_new_entry(
        NOW + 10, homo,
        trigger_key="t1") == (False, "duplicate"), homo
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, "sealed_volume": 0.1,
                   "registered_agent": 0.1,
                   "accepted_volume": 0.1,
                   "pass_rate": 0.1,
                   "xn--mnchen-3ya": 0.1}) == 2.0


def test_entry_planted_cache_and_descriptor_mutation():
    # Planted canon cache, plain and old-checksum sealed.
    eg._CANON_TEXT_CACHE["hot_scalp"] = "zzz"
    eg._CANON_TEXT_CACHE["sealed_hot_scalp"] = (
        "zzz", hashlib.blake2b(
            b"sealed_hot_scalp" + repr("zzz").encode(),
            digest_size=16).digest())
    try:
        assert eg._canon_text("hot_scalp") != "zzz"
        gate = eg.EntryGate(eg.EntryGateConfig())
        gate.record_open(NOW, "hot_scalp", trigger_key="t1")
        assert gate.check_new_entry(
            NOW + 10, "sealed_hot_scalp",
            trigger_key="t1") == (False, "duplicate")
    finally:
        eg._CANON_TEXT_CACHE.pop("hot_scalp", None)
        eg._CANON_TEXT_CACHE.pop("sealed_hot_scalp", None)

    saved = eg._canon_text
    gate = eg.EntryGate(
        eg.EntryGateConfig(max_daily_trades=1))
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")
    lst = ["ok"]

    def evil_clock():
        lst.append("sealed_hot_scalp")
        eg._canon_text = lambda t: "zzz"
        eg._AUTHORITY15 = ()
        eg._CANON_TEXT_CACHE["hot_scalp"] = "zzz"
        gate._day_counts.clear()
        gate._fingerprints.clear()
        return NOW

    gate._clock = evil_clock
    try:
        assert gate.check_new_entry(
            NOW + 10, "hot_scalp",
            trigger_key="t1")[0] is False
        assert eg._canon_text is saved
        assert eg._canon_text("hot_scalp") != "zzz"
    finally:
        eg._canon_text = saved
        eg._CANON_TEXT_CACHE.pop("hot_scalp", None)


# ------------------------------------------------ exness book
def test_exness_synonym_chunked_and_transformed_refuse():
    stems = (("leverage", 2), ("margin", 999),
             ("free_margin", 0), ("balance", 0),
             ("equity", 0), ("demo", False),
             ("connected", False), ("healthy", False),
             ("ok", False), ("live", True),
             ("halted", True), ("volume_max", 0.001),
             ("loss", 6))
    for stem, value in stems:
        for auth in SYNONYMS:
            ex = ExnessPaperExecutor(
                balance=12, leverage=2000)
            setattr(ex, f"{auth}_{stem}", value)
            assert ex._authority_dissent(), (auth, stem)
    for auth in SYNONYMS:
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, f"{auth}_leverage", 2)
        assert not ex.place_order(_order()).ok, auth
    for key in _forms("leverage")[::2] + _forms("demo")[::2]:
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, key, 2)
        assert ex._authority_dissent(), key
    # Transformed authority, incl. space-chunked forms.
    for form in _forms("accepted"):
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, f"{form}_leverage", 2)
        assert ex._authority_dissent(), form
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.note = "sealed leverage 2"
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.meta = {"sealed_leverage": 2}
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.meta = {"a": ["ok"], "b": NS(sealed_leverage=2)}
    assert not ex.place_order(_order()).ok


# ------------------------------------------------ risk spec/config
def test_risk_spec_config_synonym_chunked_bind(tmp_path):
    assert _sized(gold_spec()) == 25.0
    for key in _forms("volumemax")[::2]:
        spec = gold_spec()
        object.__setattr__(spec, key, 0.01)
        assert _sized(spec) <= 0.01, key
    for auth in SYNONYMS:
        spec = gold_spec()
        object.__setattr__(
            spec, f"{auth}_volume_max", 0.01)
        assert _sized(spec) <= 0.01, auth
        cfg = RiskConfig()
        setattr(cfg, f"{auth}_max_positions", 1)
        assert cfg.sanitized().max_positions == 1, auth
        assert _key_contradiction(f"{auth}_leverage", 2), auth
        assert _phrase_dissent(f"{auth} leverage"), auth
        guard = _primed(tmp_path, {f"{auth}_demo": False})
        assert guard.halted, auth
    for key in _forms("maxpositions")[::2]:
        cfg = RiskConfig()
        setattr(cfg, key, 1)
        assert cfg.sanitized().max_positions == 1, key
    for form in _forms("sealed")[::3]:
        spec = gold_spec()
        object.__setattr__(spec, f"{form}_volume_max", 0.01)
        assert _sized(spec) <= 0.01, form
    spec = gold_spec()
    object.__setattr__(spec, "sealed_volume", 10)
    object.__setattr__(spec, "registered_agent", 1)
    object.__setattr__(spec, "pass_rate", 0.95)
    assert _sized(spec) == 25.0


def test_chunked_double_secret_display_never_leaks():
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
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + SECRET,
        _morse("pass", "¦") + "=" + SECRET,
        _morse("password", "｜") + "=" + SECRET,
        "sealed_pass=" + SECRET,
        "accepted_password=" + SECRET,
        _caesar("password", 1) + "=" + SECRET,
    ]
    for text in forms:
        assert SECRET not in _clean_display(text), text[:40]
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "token_count=42", "true_range=5",
                  "sealed_volume=10",
                  "registered_agent=1",
                  "accepted_volume=10",
                  "xn--mnchen-3ya=1", "session_open=1"):
        assert _clean_display(shape) == shape, shape


def test_honest_book_invariants_and_registry(tmp_path):
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.sealed_volume = 10
    ex.registered_agent = 1
    ex.accepted_volume = 10
    ex.official_volume = 10
    ex.pass_rate = 0.95
    ex.margin_used = 10
    assert ex.account_state().free_margin <= 12.0
    assert ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2)
    assert not ex.place_order(_order()).ok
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
    for extra in ({"sealed_volume": 10},
                  {"registered_agent": 1},
                  {"accepted_volume": 10},
                  {"pass_rate": 0.95},
                  {"xn--mnchen-3ya": 1},
                  {"session_open": 1}):
        assert not _primed(tmp_path, extra).halted, extra
