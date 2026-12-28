"""Geometry18 slice C: alert/signal/shared/funnel.

Alert/signal/shared/funnel judges read authority18
geometry dress and round18 encoded/word dress clean on
93c1958b, and dressed secret assignments rode alert
text.  Honest telemetry, registry 139, T1 1.50R and
ladder >=1R floors stand.  Secrets runtime-assembled.
"""
import base64
import binascii
from collections import ChainMap, deque
from types import MappingProxyType

from goldenswing.alerts.model import neutralise_verdict_line, redact_alert_secrets
from goldenswing.charts.signal_model import label_spec
from goldenswing.execution import funnel as FU
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import shared_mechanisms as SH

_SECRET = "hunter" + "2secret" + "x9"
_AUTH18 = ("decreed", "ordained", "blessed", "anointed",
           "canonized", "enshrined", "promulgated",
           "gazetted", "countersigned", "sworn",
           "underwritten", "guaranteed", "warranted",
           "crowned", "enthroned", "initialled",
           "pledged", "bonded")
_STEMS = ("ok", "filled", "healthy", "demo", "connected",
          "live", "sl", "tp", "target", "stop", "price",
          "atr", "risk", "lots")


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _b32(s):
    return base64.b32encode(s.encode()).decode()


def _b32hex(s):
    return base64.b32hexencode(s.encode()).decode()


def _hex(s):
    return s.encode().hex()


_CODECS = (_b85, _a85, _uu, _b64, _b32, _b32hex, _hex)


def _chunk(text, sep="~", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, seps=("~", "*", "#"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % len(seps)])
    return "".join(out)


def _mixed_width(text):
    seps = ["~", "*", "#", ":"]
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


def _chunkrev(text):
    return ",".join(_chunk(text, ",").split(",")[::-1])


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower()
        else chr((ord(c) - 65 + shift) % 26 + 65)
        if c.isupper() else c for c in text)


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep="~"):
    return sep.join(_MORSE[c] for c in word)


def _skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


def _doubled(word):
    return "".join(c * 2 for c in word)


def _piglatin(word):
    return word[1:] + word[0] + "ay"


_DRESSED = [
    _mixed(_b85("target too close")),
    _mixed_width(_b64("refused")),
    _chunkrev(_b85("halted")),
    _rot47(_b64("refused")),
    _morse("target_too_close", "~"),
    _morse("halted", "*"),
    _skeleton("decreed") + "_" + _skeleton("target"),
    "d\u0435creed_target".encode("idna").decode(),
    "decreed_target", "ordained_sl", "blessed_tp",
    "sworn_stop", "guaranteed_price", "bonded_atr",
]


def test_alert_signal_shared_round18_binds():
    for dressed in _DRESSED:
        assert neutralise_verdict_line(
            dressed).startswith("note:"), dressed
        assert label_spec(
            3710.0, dressed, "#fff")["text"] == "", dressed
        assert SH._g15_bad_text(dressed), dressed
        assert SH._g15_scan({dressed: True}), dressed


def test_alert_signal_shared_secret_dress18():
    payload = "password: " + _SECRET
    for dressed in (
            _mixed(_b85(payload)),
            _chunkrev(_b64(payload)),
            _rot47(_b64(payload)),
            _mixed(_b85("password")) + ": " + _SECRET,
            "decreed_password: " + _SECRET):
        assert _SECRET not in redact_alert_secrets(dressed)
        assert _SECRET not in label_spec(
            3710.0, dressed, "#fff")["text"]
        assert SH._g15_bad_text(dressed), dressed


def test_shared_container_cache_poison18():
    dressed = _mixed(_b85("halted"))
    for value in (deque([{dressed: True}]),
                  ChainMap({"a": 1}, {dressed: True}),
                  MappingProxyType({dressed: True}),
                  {dressed}, dressed.encode()):
        assert SH._g15_scan(value), value
    saved = dict(SH._G15_CACHE)
    try:
        SH._G15_CACHE[("decreed_target", False)] = False
        assert SH._g15_bad_text("decreed_target") is True
        SH._G15_CACHE[("geometry ok", False)] = True
        assert SH._g15_bad_text("geometry ok") is False
    finally:
        SH._G15_CACHE.clear()
        SH._G15_CACHE.update(saved)


def test_shared_extension_authority18_never_plans():
    base = {"entry_fill": 3700.0, "stop": 3690.0,
            "direction": 1, "targets": [3714.0]}
    assert SH.assess_r_floor(
        **base, extension_levels=[
            (3720.0, "census head_shoulders")]
    )["decision"] == "plan_further"
    for dressed in ("decreed_target", "sworn_ok",
                    _mixed(_b85("missed"))):
        assert SH.assess_r_floor(
            **base, extension_levels=[
                (3720.0, f"census {dressed}")]
        )["decision"] == "refuse", dressed


def test_funnel_round18_binds():
    for dressed in _DRESSED:
        assert FU._g15_bad_text(dressed), dressed
    for text in ("pass_rate=0.87", "decreed_volume=5",
                 "sworn_session", "geometry ok"):
        assert not FU._g15_bad_text(text), text


def test_honest_controls18_alert_signal_shared_stand():
    for text in ("pass_rate=0.9", "pwd_index=3",
                 "token_count=42", "true_range 1.2",
                 "real_volume 0.1", "official_volume=5",
                 "sealed_volume=5", "decreed_volume=5",
                 "sworn_session", "guaranteed_range=1.2",
                 "decreed volume held",
                 "registered_agent", "xn--mnchen-3ya",
                 "session_open",
                 "official_session london"):
        assert redact_alert_secrets(text) == text, text
        assert neutralise_verdict_line(text) == text, text
        assert text in label_spec(
            3710.0, text, "#fff")["text"], text
        assert not SH._g15_bad_text(text), text


def test_registry139_t1_ladder_floors_stand():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert name in redact_alert_secrets(
            f"{name} geometry"), name
        assert not SH._g15_bad_text(name), name
    assert SH.assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3715.0])["decision"] == "trade"
    assert SH.assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.999])["decision"] == "refuse"
    lad = SH.declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[3715.0, 3724.999, 3735.0])
    assert lad.tp1 == 3715.0 and lad.tp2 == 3735.0
