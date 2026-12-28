"""Sizing round18 slice B audit: entry gates / Exness
margin book / risk spec+config.

Probed on 7c37b6a7 (sampled BC RED beside probe A
890/1548/19): mixed/varying-seam, chunk-reversed,
transform-of-encoded, codepoint, doubled/skeleton/
pig-latin and morse-new-separator twins of
max_daily_trades / asia / hot_scalp / leverage /
volume_max / max_positions, authority-18 synonyms
beside cap/session/fingerprint/leverage/demo stems,
transformed authority, authority beside a dressed
stem, bare authority-18 and dressed secret labels.
Honest pass_rate/pwd_index/token_count/true_range/
decreed_volume/sworn_session/guaranteed_range/
registered_agent/xn--mnchen-3ya, honest margin/
leverage at true scale, DD15 sole halt with
auto-clear, max_positions 3, max_consecutive 6 and
registry 139 serve.  Fake credential only.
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

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
HONEST = {
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "decreed_volume": 10,
    "sworn_session": 1, "guaranteed_range": 5.0,
    "decreed_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "margin_used": 10.0}


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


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
    """Round18 dress (sizing18): mixed/varying seams,
    chunk-reversed, transform-of-encoded, qp/hex-pair/
    codepoint groups, doubled/skeleton/pig-latin/
    letter-spaced, morse new separators + underscore
    code, punycode homoglyph."""
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body), _mixed(body, width=3),
                _mixed(body, ("~", "*", "#")),
                _mixed(body, ("/", ":", ".")),
                _mixed_width(body),
                ",".join(_chunk(body).split(",")[::-1])]
        out += [_chunk(body, sep) for sep in "~*#"]
    body = _ENC["b64"](stem)
    out += [_caesar(body), body.translate(_ATB),
            body[::-1],
            codecs.encode(_ENC["b85"](stem), "rot_13"),
            _rot47(body), _caesar(_ENC["hex"](stem)),
            "".join(f"={ord(c):02x}" for c in stem),
            ":".join(f"{ord(c):02x}" for c in stem),
            "-".join(f"{ord(c):02x}" for c in stem),
            "0x" + _ENC["hex"](stem),
            " ".join(str(ord(c)) for c in stem),
            ",".join(str(ord(c)) for c in stem),
            " ".join(f"{ord(c):08b}" for c in stem),
            " ".join(f"{ord(c):o}" for c in stem),
            "".join(c * 2 for c in stem),
            "".join(c for c in stem if c not in "aeiou")
            or stem,
            stem[1:] + stem[0] + "ay",
            "_".join(stem), ".".join(stem)]
    table = {"c": "\u0441", "o": "\u043e",
             "a": "\u0430", "e": "\u0435",
             "p": "\u0440", "x": "\u0445",
             "s": "\u0455", "i": "\u0456",
             "t": "\u0442", "k": "\u043a",
             "m": "\u043c", "h": "\u04bb",
             "b": "\u0432"}
    for i, c in enumerate(stem):
        if c in table:
            out.append((stem[:i] + table[c]
                        + stem[i + 1:]).encode(
                            "idna").decode())
            break
    out += [_morse(stem, sep)
            for sep in ("~", "*", "#", ":", "\\")]
    out.append(_morse(stem, "~").replace("-", "_"))
    return out


def _secret_forms():
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("~", "*", "#")),
        ",".join(_chunk(_ENC["b64"](payload)).split(
            ",")[::-1]),
        _mixed(_ENC["hex"](payload), ("~", "*", "#")),
        _caesar(_ENC["b64"](payload)),
        _ENC["b64"](payload)[::-1],
        _rot47(_ENC["b64"](payload)),
        _morse("token", "*") + "=" + SECRET,
        _morse("password", "~") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("~", "*", "#"))
        + "=" + SECRET,
        "ttookkeenn=" + SECRET,
        "tkn=" + SECRET,
        ",".join(str(ord(c)) for c in "token")
        + "=" + SECRET,
        "".join(f"={ord(c):02x}" for c in payload),
        "decreed_pass=" + SECRET,
        "sworn_token=" + SECRET,
        "guaranteed_password=" + SECRET,
        "bonded_token=" + SECRET,
        "oken-tay=" + SECRET,
        "t_o_k_e_n=" + SECRET,
    ]


ASIA_NOW = datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc)
NOW = 1766700000.0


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


def test_entry_round18_twins_bind():
    for key in _forms("maxdailytrades")[::2]:
        cfg = NS(max_daily_trades=0)
        setattr(cfg, key, 1)
        assert eg.EntryGate(
            cfg).cfg.max_daily_trades == 1, key
    for auth in AUTH18:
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
        if key == "s":
            continue  # skeleton of asia is one letter
        assert eg.session_multiplier(
            ASIA_NOW, {"asia": 2.0, key: 0.1}) == 0.1, key
    for key in _forms("hotscalp")[::2]:
        gate = eg.EntryGate(eg.EntryGateConfig())
        gate.record_open(NOW, "hot_scalp", trigger_key="t1")
        assert gate.check_new_entry(
            NOW + 10, key,
            trigger_key="t1") == (False, "duplicate"), key
    for form in (_caesar("decreed"), "decreed"[::-1],
                 "sworn".translate(_ATB),
                 _mixed(_ENC["b64"]("guaranteed"),
                        ("~", "*", "#")),
                 _morse("bonded", "~")):
        assert eg.session_multiplier(
            ASIA_NOW,
            {"asia": 2.0, f"{form}_asia": 0.1}) == 0.1, form
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, "decreed_volume": 0.1,
                   "sworn_session": 0.1,
                   "guaranteed_range": 0.1,
                   "registered_agent": 0.1,
                   "pass_rate": 0.1,
                   "xn--mnchen-3ya": 0.1}) == 2.0


def test_entry_planted_cache_and_descriptor_mutation():
    eg._CANON_TEXT_CACHE["hot_scalp"] = "zzz"
    eg._CANON_TEXT_CACHE["decreed_hot_scalp"] = (
        "zzz", hashlib.blake2b(
            b"decreed_hot_scalp" + repr("zzz").encode(),
            digest_size=16).digest())
    eg._SIZ18_CACHE["decreed_hot_scalp"] = (False, b"x")
    try:
        assert eg._canon_text("hot_scalp") != "zzz"
        gate = eg.EntryGate(eg.EntryGateConfig())
        gate.record_open(NOW, "hot_scalp", trigger_key="t1")
        assert gate.check_new_entry(
            NOW + 10, "decreed_hot_scalp",
            trigger_key="t1") == (False, "duplicate")
    finally:
        eg._CANON_TEXT_CACHE.pop("hot_scalp", None)
        eg._CANON_TEXT_CACHE.pop("decreed_hot_scalp", None)
        eg._SIZ18_CACHE.pop("decreed_hot_scalp", None)

    saved = eg._canon_text
    gate = eg.EntryGate(
        eg.EntryGateConfig(max_daily_trades=1))
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")

    def evil_clock():
        eg._canon_text = lambda t: "zzz"
        eg._siz18_identity = lambda t: None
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


def test_exness_authority18_and_dressed_refuse():
    stems = (("leverage", 2), ("margin", 999),
             ("free_margin", 0), ("balance", 0),
             ("equity", 0), ("demo", False),
             ("connected", False), ("healthy", False),
             ("ok", False), ("live", True),
             ("halted", True), ("volume_max", 0.001),
             ("loss", 6), ("lots", 5))
    for stem, value in stems:
        for auth in AUTH18:
            ex = ExnessPaperExecutor(
                balance=12, leverage=2000)
            setattr(ex, f"{auth}_{stem}", value)
            assert ex._authority_dissent(), (auth, stem)
    for auth in AUTH18:
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, auth, 1)
        assert ex._authority_dissent(), auth
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, f"{auth}_leverage", 2)
        assert not ex.place_order(_order()).ok, auth
    for key in _forms("leverage")[::2] \
            + _forms("demo")[::2] \
            + _forms("lots")[::3]:
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, key, 2)
        assert ex._authority_dissent(), key
    for form in (_caesar("decreed"), "sworn"[::-1],
                 _mixed(_ENC["b64"]("guaranteed"),
                        ("~", "*", "#"))):
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, f"{form}_leverage", 2)
        assert ex._authority_dissent(), form
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.note = "decreed leverage 2"
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.meta = {"decreed_leverage": 2}
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.meta = {"a": ["ok"], "b": NS(decreed_leverage=2)}
    assert not ex.place_order(_order()).ok


def test_risk_spec_config_authority18_bind(tmp_path):
    assert _sized(gold_spec()) == 25.0
    for key in _forms("volumemax")[::2]:
        spec = gold_spec()
        object.__setattr__(spec, key, 0.01)
        assert _sized(spec) <= 0.01, key
    for auth in AUTH18:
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
    for form in (_caesar("decreed"), "sworn"[::-1],
                 _mixed(_ENC["b64"]("guaranteed"),
                        ("~", "*", "#"))):
        spec = gold_spec()
        object.__setattr__(spec, f"{form}_volume_max", 0.01)
        assert _sized(spec) <= 0.01, form
    spec = gold_spec()
    object.__setattr__(spec, "decreed_volume", 10)
    object.__setattr__(spec, "sworn_session", 1)
    object.__setattr__(spec, "guaranteed_range", 5)
    object.__setattr__(spec, "registered_agent", 1)
    object.__setattr__(spec, "pass_rate", 0.95)
    assert _sized(spec) == 25.0


def test_round18_secret_display_never_leaks():
    for text in _secret_forms():
        assert SECRET not in _clean_display(text), text[:40]
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "token_count=42", "true_range=5",
                  "decreed_volume=10",
                  "sworn_session=1",
                  "guaranteed_range=5",
                  "registered_agent=1",
                  "xn--mnchen-3ya=1", "session_open=1"):
        assert _clean_display(shape) == shape, shape


def test_honest_book_invariants_and_registry(tmp_path):
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    for key, value in HONEST.items():
        setattr(ex, key, value)
    for auth in AUTH18:
        setattr(ex, f"{auth}_volume", 10)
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
    for extra in ({"decreed_volume": 10},
                  {"sworn_session": 1},
                  {"guaranteed_range": 5},
                  {"registered_agent": 1},
                  {"pass_rate": 0.95},
                  {"xn--mnchen-3ya": 1},
                  {"session_open": 1}):
        assert not _primed(tmp_path, extra).halted, extra
