"""Sizing round19 slice B audit: entry gates / Exness
margin book / risk spec+config.

Probed RED on a3a3f717 (sampled BC beside probe A
236/674/18): new-seam, bracket, keyboard/
progressive/vigenere, xor, interleave/transposition,
spelled/NATO, dit-dah morse and b58/utf7 twins of
max_daily_trades / asia / hot_scalp / leverage /
volume_max / max_positions, authority-19 synonyms
beside cap/session/fingerprint/leverage/demo stems,
transformed authority, authority beside a dressed
stem, bare authority-19 and dressed secret labels.
Honest pass_rate/pwd_index/token_count/true_range/
mandated_volume/supreme_session/sovereign_range/
registered_agent/xn--mnchen-3ya, honest margin/
leverage at true scale, DD15 sole halt with
auto-clear, max_positions 3, max_consecutive 6 and
registry 139 serve.  Fake credential only.
"""
from __future__ import annotations

import base64
import binascii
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
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign",
          "supreme", "imperial", "consecrated",
          "sanctified", "empowered", "designated",
          "appointed", "declared", "hallowed",
          "exalted", "entrusted", "delegated")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATB = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_SPELL = {"a": "ay", "b": "bee", "c": "cee", "d": "dee",
          "e": "ee", "f": "ef", "g": "gee", "h": "aitch",
          "i": "eye", "j": "jay", "k": "kay", "l": "el",
          "m": "em", "n": "en", "o": "oh", "p": "pee",
          "q": "cue", "r": "ar", "s": "ess", "t": "tee",
          "u": "you", "v": "vee", "w": "doubleu",
          "x": "ex", "y": "why", "z": "zee"}
_NATO = {"a": "alpha", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whiskey", "x": "xray",
         "y": "yankee", "z": "zulu"}
_ROWS = ["1234567890", "qwertyuiop", "asdfghjkl",
         "zxcvbnm"]
_B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz")
HONEST = {
    "pass_rate": 0.95, "pwd_index": 3,
    "token_count": 42, "true_range": 5.0,
    "real_volume": 3, "official_volume": 10,
    "sealed_volume": 10, "registered_agent": 1,
    "accepted_volume": 10, "mandated_volume": 10,
    "supreme_session": 1, "sovereign_range": 5.0,
    "commissioned_envelope": 1,
    "xn--mnchen-3ya": 1, "session_open": 1,
    "binding_agent": 1, "chartered_pattern": 1,
    "declared_volume": 10, "margin_used": 10.0}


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


def _kb(text, step=1):
    out = ""
    for c in text:
        done = c
        for row in _ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


def _prog(text):
    return "".join(
        _caesar(c, i + 1) if c.isalpha() else c
        for i, c in enumerate(text))


def _vig(text, key="gold"):
    out, k = "", 0
    for c in text:
        if c.isalpha():
            out += _caesar(c, ord(key[k % len(key)]) - 97)
            k += 1
        else:
            out += c
    return out


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _ditdah(word):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in word)


def _morse01(word):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in word)


def _b58(text):
    n = int.from_bytes(text.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return out or "1"


def _utf7(word):
    return "+" + base64.b64encode(
        word.encode("utf-16-be")).decode().rstrip("=") \
        + "-"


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
    """Round19 dress (sizing19): new seams, bracket
    chunks, keyboard/progressive/vigenere, xor,
    interleave/transposition, spelled/NATO, dit-dah
    morse, b58/utf7/codepoint."""
    out = []
    for enc in _ENC.values():
        body = enc(stem)
        out += [_mixed(body, ("^", "%", "&")),
                _mixed(body, ("+", "?", "@"))]
    for name in ("b64", "hex"):
        body = _ENC[name](stem)
        out += [_mixed(body, ("'", '"', "`")),
                _chunk(body, "\u2022"),
                _chunk(body, "\u00b7"),
                _chunk(body, "\u2013"),
                _chunk(body, "\u2014", 3),
                _chunk(body, "	")]
    body = _ENC["b64"](stem)
    out += ["".join("[" + body[i:i + 2] + "]"
                    for i in range(0, len(body), 2)),
            "".join("(" + _ENC["hex"](stem)[i:i + 2] + ")"
                    for i in range(
                        0, len(_ENC["hex"](stem)), 2)),
            "".join("{" + _ENC["b32"](stem)[i:i + 2] + "}"
                    for i in range(
                        0, len(_ENC["b32"](stem)), 2)),
            _chunk(body, "<>"), _chunk(body, "><", 3),
            _kb(stem), _kb(stem, -1), _prog(stem),
            _vig(stem), _vig(stem, "key"), _prog(body),
            _vig(body),
            bytes(b ^ 0x20
                  for b in stem.encode()).hex(),
            bytes(b ^ 0x55
                  for b in stem.encode()).hex(),
            base64.b64encode(bytes(
                b ^ 0x55 for b in stem.encode())).decode(),
            ",".join(body[i:i + 2][::-1]
                     for i in range(0, len(body), 2)),
            "x".join(stem),
            "".join(c + str(i + 1)
                    for i, c in enumerate(stem)),
            stem[:-2] + stem[-1] + stem[-2],
            stem[::-1],
            "_".join(_SPELL[c] for c in stem),
            "_".join(_NATO[c] for c in stem),
            _ditdah(stem), _morse01(stem),
            _morse(stem).replace(
                ".", "+").replace("-", "="),
            _b58(stem), _utf7(stem),
            "".join(f"\\u{{{ord(c):x}}}" for c in stem),
            ",".join(f"0x{ord(c):02x}" for c in stem),
            "".join(f"%u{ord(c):04x}" for c in stem),
            stem + "wise", stem + "ish",
            stem + "_" + stem, "the_" + stem,
            "pre_" + stem]
    return out


def _secret_forms():
    payload = "token=" + SECRET
    return [
        _mixed(_ENC["b64"](payload), ("^", "%", "&")),
        _mixed(_ENC["b64"](payload), ("+", "?", "@")),
        _mixed(_ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload), _prog(_ENC["b64"](payload)),
        _vig(_ENC["b64"](payload)),
        base64.b64encode(bytes(
            b ^ 0x55 for b in payload.encode())).decode(),
        _b58(payload), _utf7(payload),
        _ditdah("token") + "=" + SECRET,
        _morse01("token") + "=" + SECRET,
        "_".join(_SPELL[c] for c in "token")
        + "=" + SECRET,
        _kb("token") + "=" + SECRET,
        _mixed(_ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + SECRET,
        "tokne=" + SECRET, "txoxkxexn=" + SECRET,
        "mandated_pass=" + SECRET,
        "sovereign_token=" + SECRET,
        "binding_password=" + SECRET,
        "supreme_token=" + SECRET]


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


def test_entry_round19_twins_bind():
    for key in _forms("maxdailytrades")[::2]:
        cfg = NS(max_daily_trades=0)
        setattr(cfg, key, 1)
        assert eg.EntryGate(
            cfg).cfg.max_daily_trades == 1, key
    for auth in AUTH19:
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
    for form in (_kb("mandated"), "mandated"[::-1],
                 _prog("sovereign"),
                 _mixed(_ENC["b64"]("binding"),
                        ("^", "%", "&")),
                 _ditdah("supreme")):
        assert eg.session_multiplier(
            ASIA_NOW,
            {"asia": 2.0, f"{form}_asia": 0.1}) == 0.1, form
    assert eg.session_multiplier(
        ASIA_NOW, {"asia": 2.0, "mandated_volume": 0.1,
                   "supreme_session": 0.1,
                   "sovereign_range": 0.1,
                   "registered_agent": 0.1,
                   "pass_rate": 0.1,
                   "xn--mnchen-3ya": 0.1}) == 2.0


def test_entry_planted_cache_and_descriptor_mutation():
    eg._CANON_TEXT_CACHE["hot_scalp"] = "zzz"
    eg._CANON_TEXT_CACHE["mandated_hot_scalp"] = (
        "zzz", hashlib.blake2b(
            b"mandated_hot_scalp" + repr("zzz").encode(),
            digest_size=16).digest())
    eg._SIZ19_CACHE["mandated_hot_scalp"] = (False, b"x")
    try:
        assert eg._canon_text("hot_scalp") != "zzz"
        gate = eg.EntryGate(eg.EntryGateConfig())
        gate.record_open(NOW, "hot_scalp", trigger_key="t1")
        assert gate.check_new_entry(
            NOW + 10, "mandated_hot_scalp",
            trigger_key="t1") == (False, "duplicate")
    finally:
        eg._CANON_TEXT_CACHE.pop("hot_scalp", None)
        eg._CANON_TEXT_CACHE.pop("mandated_hot_scalp", None)
        eg._SIZ19_CACHE.pop("mandated_hot_scalp", None)

    saved = eg._canon_text
    gate = eg.EntryGate(
        eg.EntryGateConfig(max_daily_trades=1))
    gate.record_open(NOW, "hot_scalp", trigger_key="t1")

    def evil_clock():
        eg._canon_text = lambda t: "zzz"
        eg._siz19_identity = lambda t: None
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


def test_exness_authority19_and_dressed_refuse():
    stems = (("leverage", 2), ("margin", 999),
             ("free_margin", 0), ("balance", 0),
             ("equity", 0), ("demo", False),
             ("connected", False), ("healthy", False),
             ("ok", False), ("live", True),
             ("halted", True), ("volume_max", 0.001),
             ("loss", 6), ("lots", 5))
    for stem, value in stems:
        for auth in AUTH19:
            ex = ExnessPaperExecutor(
                balance=12, leverage=2000)
            setattr(ex, f"{auth}_{stem}", value)
            assert ex._authority_dissent(), (auth, stem)
    for auth in AUTH19:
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
    for form in (_kb("mandated"), "sovereign"[::-1],
                 _mixed(_ENC["b64"]("binding"),
                        ("^", "%", "&"))):
        ex = ExnessPaperExecutor(balance=12, leverage=2000)
        setattr(ex, f"{form}_leverage", 2)
        assert ex._authority_dissent(), form
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.note = "mandated leverage 2"
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.meta = {"mandated_leverage": 2}
    assert not ex.place_order(_order()).ok
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    ex.meta = {"a": ["ok"], "b": NS(mandated_leverage=2)}
    assert not ex.place_order(_order()).ok


def test_risk_spec_config_authority19_bind(tmp_path):
    assert _sized(gold_spec()) == 25.0
    for key in _forms("volumemax")[::2]:
        spec = gold_spec()
        object.__setattr__(spec, key, 0.01)
        assert _sized(spec) <= 0.01, key
    for auth in AUTH19:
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
    for form in (_kb("mandated"), "sovereign"[::-1],
                 _mixed(_ENC["b64"]("binding"),
                        ("^", "%", "&"))):
        spec = gold_spec()
        object.__setattr__(spec, f"{form}_volume_max", 0.01)
        assert _sized(spec) <= 0.01, form
    spec = gold_spec()
    object.__setattr__(spec, "mandated_volume", 10)
    object.__setattr__(spec, "supreme_session", 1)
    object.__setattr__(spec, "sovereign_range", 5)
    object.__setattr__(spec, "registered_agent", 1)
    object.__setattr__(spec, "pass_rate", 0.95)
    assert _sized(spec) == 25.0


def test_round19_secret_display_never_leaks():
    for text in _secret_forms():
        assert SECRET not in _clean_display(text), text[:40]
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "token_count=42", "true_range=5",
                  "mandated_volume=10",
                  "supreme_session=1",
                  "sovereign_range=5",
                  "registered_agent=1",
                  "xn--mnchen-3ya=1", "session_open=1"):
        assert _clean_display(shape) == shape, shape


def test_honest_book_invariants_and_registry(tmp_path):
    ex = ExnessPaperExecutor(balance=12, leverage=2000)
    for key, value in HONEST.items():
        setattr(ex, key, value)
    for auth in AUTH19:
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
    for extra in ({"mandated_volume": 10},
                  {"supreme_session": 1},
                  {"sovereign_range": 5},
                  {"registered_agent": 1},
                  {"pass_rate": 0.95},
                  {"xn--mnchen-3ya": 1},
                  {"session_open": 1}):
        assert not _primed(tmp_path, extra).halted, extra
