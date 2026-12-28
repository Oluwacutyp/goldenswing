"""Order round18 slice A audit: placement machine.

Round17/Exec18 closed plain/comma dress and authority
synonyms beside order stems.  The non-consumption
probed on 992717d9 was: mixed/varying seams (~*#/:.),
chunk-reversed, transform-of-encoded (caesar/atbash/
reversed/rot13-b85/rot47), qp/hex-pair/0x/codepoint
groups, doubled/skeleton/pig-latin/letter-spaced and
morse ~*#:\\ + underscore dress of disconnected/
shadowonly/officialdemo, dressed authority-18 beside
demo/lots, and secret label dress.  Honest pass_rate/
pwd_index/token_count/true_range/real/official/sealed/
decreed volume, sworn_session, guaranteed_range,
registered_agent, xn--mnchen-3ya, session_open, comma
prose, bare authority naming no stem, all 139 registry
names and friction geometry stand.  Fake credential
only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from types import SimpleNamespace as NS

SECRET = bytes([
    122, 120, 57, 113, 45, 52, 56, 49, 53, 45, 119, 111,
    98, 98, 108, 101]).decode()
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled",
          "pledged", "bonded")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c.isalpha())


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
    out, i, k = [], 0, 0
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
    """Round18 dress families, sampled every third."""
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
    table = {"c": "\u0441", "o": "\u043e",
             "a": "\u0430", "e": "\u0435",
             "p": "\u0440", "x": "\u0445",
             "s": "\u0455", "i": "\u0456",
             "t": "\u0442", "k": "\u043a",
             "m": "\u043c", "h": "\u04bb",
             "b": "\u0432"}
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
    return [form for i, form in enumerate(out.values())
            if i % 3 == 0]


def _secret_forms():
    payload = f"pass={SECRET}"
    out = []
    for enc in _ENC.values():
        blob = enc(payload)
        out.append(_mixed(blob, ("~", "*", "#")))
        out.append(",".join(_chunk(blob).split(",")[::-1]))
        out.append(_mixed_width(blob))
    out.append(_caesar(_ENC["b64"](payload)))
    out.append(_ENC["b64"](payload)[::-1])
    out.append(_rot47(_ENC["b64"](payload)))
    for form in _forms("password"):
        out.append(form + "=" + SECRET)
    for auth in AUTH18:
        out.append(f"{auth}_pass={SECRET}")
    return out

import goldenswing.execution.placement as P
from goldenswing.execution.placement import (
    Placement,
    friction_verdict,
    match_adoption,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_REGISTRY,
)

NOW = 1_700_000_000.0


def _placement(comment="GS_T1", **kw):
    base = {"alert_id": "T1", "symbol": "XAUUSD",
            "direction": 1, "order_kind": "market",
            "volume": 0.10, "stop_loss": 1990.0,
            "take_profit": 2020.0, "order_price": 0.0,
            "magic": 260101, "is_layer": False}
    base.update(kw)
    return Placement.from_request(
        NS(**base), comment=comment, now=NOW)


def _scrubbed(text):
    assert _placement(comment=text).record()[
        "comment"] == "", text


def _unknown():
    p = _placement()
    assert p.transition("placing")
    assert p.transition("unknown")
    return p


def _row(**kw):
    row = {"ticket": 7, "symbol": "XAUUSD",
           "direction": 1, "volume": 0.10,
           "comment": "GS_T1", "magic": 260101,
           "open_time": NOW + 30}
    row.update(kw)
    return row


def test_round18_dressed_stems_never_mint():
    for stem in ("shadowonly", "officialdemo",
                 "halted", "disconnected"):
        for form in _forms(stem):
            _scrubbed(form)


def test_authority18_beside_order_stems():
    for auth in AUTH18:
        for stem in ("demo", "order", "xauusd",
                     "lots", "sl", "tp", "price",
                     "comment", "magic", "ticket",
                     "position", "filled", "stop",
                     "target"):
            _scrubbed(f"{auth}_{stem}")
            _scrubbed(f"{auth}{stem}")
        assert match_adoption(
            _unknown(), [_row(**{f"{auth}_lots": 50})]
        ) is None
        assert match_adoption(
            _unknown(),
            [_row(**{f"{auth}_ticket": 99})]) is None
        # Bare authority naming no stem stays honest,
        # as does authority beside volume telemetry.
        for honest in (auth, f"{auth}_volume",
                       f"{auth} volume"):
            assert _placement(comment=honest).record()[
                "comment"] == honest, honest


def test_dressed_authority18_twins():
    for form in _forms("decreed"):
        _scrubbed(f"{form}_demo")
        _scrubbed(f"{form}_lots")
    _scrubbed(f"{_caesar('decreed')}_"
              f"{_caesar('demo')}")
    _scrubbed(f"{'decreed'[::-1]}_{'demo'[::-1]}")


def test_round18_secret_never_leaks():
    for text in _secret_forms():
        _scrubbed(text)
        assert SECRET not in str(
            _placement(comment=text).record()), text[:40]


def test_honest_controls_registry_friction():
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "official_volume", "real_volume",
                   "sealed_volume", "decreed_volume",
                   "sworn_session", "guaranteed_range",
                   "registered_agent",
                   "xn--mnchen-3ya", "session_open",
                   "volume rose, session open",
                   "decreed volume held",
                   "sworn session note",
                   "asia sweep reclaim"):
        assert _placement(comment=honest).record()[
            "comment"] == honest, honest
        assert not P._phrase_dissent(honest), honest
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len(set(PLAYBOOK_REGISTRY)) == 139
    assert friction_verdict(
        spread=1.0, stop_distance=10.0)[0]
    ok, why = friction_verdict(
        spread=1.000001, stop_distance=10.0)
    assert not ok and "setup stays alive" in why
    assert match_adoption(_unknown(), [_row()]) is not None
