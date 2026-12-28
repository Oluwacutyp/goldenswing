"""Risk round18a: state seams + secret dress.

Mixed-seam (~*# rotating) consecutive_losses /
halt_causes keys loaded open (the exec18/sizing18
vocabularies name no such stem), and the direct secret
judge missed mixed-seam payloads, letter-spaced labels
and dressed-authority secret assignments that display
cleaning already redacted.  Authority-18 beside
halted/live/demo, dressed authority/stem and nested
dissent bind; honest risk17 list plus decreed_volume /
sworn_session / guaranteed_range and registry 139
stand.  Secrets runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import json
from datetime import date

from goldenswing.execution import risk as R
from goldenswing.execution.risk import (
    RiskGuards,
    _clean_display,
    _exec16_secret_hit,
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



def test_consec_mixed_seam_key_halts(tmp_path):
    crit = {R._norm_vocab(k) for k in R._CRITICAL_KEYS}
    for form in _forms("consecutive_losses"):
        assert R._key_matches_critical(form, crit) or \
            R._norm_vocab("consecutive_losses") in \
            R._key_norm_variants(form)
    for form in _forms("consecutive_losses")[1:4]:
        assert _g(tmp_path, _raw(**{form: 6})).halted


def test_halted_and_phrase_forms_bind(tmp_path):
    for form in _forms("halted")[::3]:
        assert R._key_contradiction(form, True)
    for form in _forms("halted_for_drawdown")[::3]:
        assert R._phrase_dissent(form)
    assert _g(tmp_path, _raw(
        note=_forms("halted_for_drawdown")[0])).halted


def test_authority18_state_slots_halt(tmp_path):
    for auth in AUTH18:
        for stem in ("halted", "live", "demo"):
            assert R._key_contradiction(
                f"{auth}_{stem}", False)
            assert R._key_contradiction(
                f"{auth}{stem}", False)
        assert R._key_contradiction(auth, False)
        assert not R._key_contradiction(
            f"{auth}_volume", 3)
    for auth in AUTH18[::6]:
        assert _g(tmp_path, _raw(
            **{f"{auth}_halted": False})).halted
        assert _g(tmp_path, _raw(telemetry={
            f"{auth}_halted": False})).halted
        assert not _g(tmp_path, _raw(
            **{f"{auth}_volume": 3})).halted


def test_dressed_authority_and_stem_halt(tmp_path):
    for form in _forms("decreed")[::3]:
        assert R._key_contradiction(
            f"{form}_halted", False)
    for form in _forms("halted")[::3]:
        assert R._key_contradiction(
            f"decreed_{form}", False)
    for plain in ("d\u0435creed_live",
                  "sw\u043ern_live",
                  "gu\u0430ranteed_demo"):
        label = plain.encode("idna").decode()
        assert _g(tmp_path, _raw(
            **{label: False})).halted
    assert _g(tmp_path, _raw(telemetry=[[
        {"decreed_halted": False}]])).halted
    assert not _g(tmp_path, _raw(telemetry={"x": [
        {"decreed_volume": 3,
         "sworn_session": "x"}]})).halted


def test_secret_dress_binds_judge_and_clean():
    for text in _secret_forms()[::3]:
        assert _exec16_secret_hit(text)
        assert _SEC not in _clean_display(
            "note " + text + " end")


def test_honest_list_stands(tmp_path):
    for note in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range",
                 "real_volume", "official_volume",
                 "sealed_volume", "registered_agent",
                 "decreed_volume", "sworn_session",
                 "guaranteed_range", "xn--mnchen-3ya",
                 "session_open",
                 "volume rose, session open",
                 "sealed volume held, registered agent note",
                 "decreed volume held",
                 "sworn session note"):
        assert not R._phrase_dissent(note)
        assert _clean_display(note) == note
        assert not _exec16_secret_hit(note)
        assert R._risk18_identity(note) is None
    assert not _g(tmp_path, _raw(
        note="decreed volume held, sworn session "
             "note pass_rate=0.87")).halted


def test_registry_names_stand():
    from goldenswing.execution.playbook_registry import _BY_NAME
    assert len(_BY_NAME) == 139
    for name in _BY_NAME:
        assert R._risk18_identity(name) is None
        assert not _exec16_secret_hit(name)
        assert _clean_display(name) == name
