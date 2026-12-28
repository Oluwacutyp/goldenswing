"""Risk round18c: spec twins + descriptor containers.

A spec meta / authority-named descriptor stating a
tighter volume cap sized at the looser exact cap;
authority-18 and dressed spec twins bind tighter
only, planted twin-cache entries recompute, honest
nested telemetry and registry/invariants stand.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import json
from datetime import date

from goldenswing.execution import risk as R
from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    size_position,
)

TODAY = date(2026, 12, 16)


def _j(*parts):
    return "".join(parts)


_SEC = _j("hun", "ter", "2xyz", "99")
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled",
          "pledged", "bonded")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz0123456789_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "-----",
     ".----", "..---", "...--", "....-", ".....",
     "-....", "--...", "---..", "----.", "..--.-"]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcba"
    "ZYXWVUTSRQPONMLKJIHGFEDCBA")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c in _MORSE)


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


_ENC = {"b64": lambda w: base64.b64encode(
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
            w.encode()).decode().strip()}


def _forms(stem):
    """Round18 dress, sampled every 3rd: mixed/varying
    seams ~*#/:., chunk-reversed, transform-of-encoded,
    qp/hex-pair/0x/codepoint, doubled/skeleton/
    pig-latin/letter-spaced, morse ~*#:\\ + underscore,
    punycode homoglyph."""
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
    table = {"c": "с", "o": "о", "a": "а", "e": "е",
             "p": "р", "x": "х", "s": "ѕ", "i": "і",
             "t": "т", "k": "к", "m": "м", "h": "һ",
             "b": "в"}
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
    return [f for i, f in enumerate(out.values())
            if i % 3 == 0]


def _secret_forms():
    payload = f"pass={_SEC}"
    out = []
    for enc in _ENC.values():
        blob = enc(payload)
        out.append(_mixed(blob, ("~", "*", "#")))
        out.append(",".join(
            _chunk(blob).split(",")[::-1]))
        out.append(_mixed_width(blob))
    out.append(_caesar(_ENC["b64"](payload)))
    out.append(_ENC["b64"](payload)[::-1])
    out.append(_rot47(_ENC["b64"](payload)))
    for f in _forms("password"):
        out.append(f + "=" + _SEC)
    for a in AUTH18:
        out.append(f"{a}_pass={_SEC}")
    for f in _forms("decreed"):
        out.append(f"{f}_pass={_SEC}")
    return out


def _raw(**over):
    raw = {"day": "2026-12-16",
           "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51",
           "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _g(tmp_path, raw=None, cfg=None):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(raw or _raw(),
                               ensure_ascii=False))
    return RiskGuards(path, cfg, today_fn=lambda: TODAY)


def _check(g, open_count=0):
    return g.check_new_trade(
        balance=10_000.0, open_risk_money=0.0,
        new_risk_money=10.0, open_count=open_count)



class _Spec:
    name = "XAUUSD"
    tick_value = 1.0
    tick_size = 0.01
    volume_min = 0.01
    volume_max = 50.0
    volume_step = 0.01


def _lots(spec):
    return size_position(
        balance=100_000, risk_pct=0.03, entry=4000,
        stop=3990, spec=spec).lots


def test_authority18_spec_twin_binds():
    for auth in AUTH18:
        spec = _Spec()
        spec.meta = {f"{auth}_volume_max": 0.01}
        assert _lots(spec) == 0.01
    for auth in AUTH18[::6]:
        spec = _Spec()
        setattr(spec, f"{auth}_volume_max", 0.01)
        assert _lots(spec) == 0.01


def test_dressed_spec_twin_binds():
    for form in _forms("volume_max")[::3]:
        spec = _Spec()
        spec.meta = {form: 0.01}
        assert _lots(spec) == 0.01
    for form in _forms("decreed")[::3]:
        spec = _Spec()
        spec.meta = {f"{form}_volume_max": 0.01}
        assert _lots(spec) == 0.01


def test_descriptor_spec_container_binds():
    for name, value in (
            ("meta", {"sealed_volume_max": 0.01}),
            ("meta", {"decreed_volume_max": 0.01}),
            ("meta", {"volume_max": 0.01}),
            ("decreed", {"volume_max": 0.01}),
            ("sworn", {"volume_max": 0.01}),
            ("sealed", {"volume_max": 0.01}),
            ("decreed_volume_max", 0.01)):
        cls = type("S", (_Spec,), {
            name: property(lambda self, v=value: v)})
        assert _lots(cls()) == 0.01
    spec = _Spec()
    spec.decreed = {"volume_max": 0.01}
    assert _lots(spec) == 0.01


def test_honest_spec_telemetry_stands():
    spec = _Spec()
    spec.meta = {"decreed_volume": 3,
                 "sworn_session": "x",
                 "pass_rate": 0.87}
    assert _lots(spec) == 3.0
    cls = type("S", (_Spec,), {
        "meta": property(lambda self: {
            "decreed_volume": 3, "pass_rate": 0.87})})
    assert _lots(cls()) == 3.0


def test_planted_twin_cache_recomputes():
    import hashlib

    saved = dict(R._SPEC_TWIN_CACHE)
    try:
        for key in ("decreed_volume_max",
                    "sworn_volume_max"):
            for planted in (
                    (), ("volume_min",),
                    ((), hashlib.sha256(b"").hexdigest()),
                    (("volume_min",), "0" * 64),
                    "volume_max"):
                R._SPEC_TWIN_CACHE.clear()
                R._SPEC_TWIN_CACHE.update(saved)
                R._SPEC_TWIN_CACHE[key] = planted
                spec = _Spec()
                setattr(spec, key, 0.01)
                assert _lots(spec) == 0.01
    finally:
        R._SPEC_TWIN_CACHE.clear()
        R._SPEC_TWIN_CACHE.update(saved)


def test_looser_spec_twin_never_loosens():
    spec = _Spec()
    spec.meta = {"decreed_volume_max": 99.0}
    assert _lots(spec) == 3.0


def test_registry_and_invariants():
    from goldenswing.execution.playbook_registry import _BY_NAME
    assert len(_BY_NAME) == 139
    cfg = RiskConfig()
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_positions == 3
    assert cfg.max_consecutive_losses == 6
