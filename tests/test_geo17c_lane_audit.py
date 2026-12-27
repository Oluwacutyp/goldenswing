"""Geo17 slice C: alert/signal/shared round17.

Alert/signal/shared judges read comma/mixed-seam
chunked, double, morse-bar, puny-homoglyph and
authority17 geometry dress clean on 1ad1fbd, and
chunked secret assignments rode alert/signal text.
Honest telemetry, registry 139, T1 1.50R/ladder floors
stand.  Secrets runtime-assembled.
"""
import base64
from collections import ChainMap, deque
from types import MappingProxyType

from goldenswing.alerts.model import neutralise_verdict_line, redact_alert_secrets
from goldenswing.charts.signal_model import label_spec
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import shared_mechanisms as SH

_SECRET = "hunter" + "2secret" + "x9"


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _chunk(text, sep=",", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, width=2):
    seps = [",", " ", ";", "|"]
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % 4])
    return "".join(out)


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....", "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.", "--.-", ".-.", "...", "-", "..-", "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep):
    return sep.join(_MORSE[c] for c in word)


_DRESSED = [
    _chunk(_b85("target too close")),
    _mixed(_b85("refused"), 3),
    _chunk(_b85(_b85("refused")), "|", 3),
    _morse("target_too_close", "¦"),
    _morse("halted", "｜"),
    "se\u0430led_target".encode("idna").decode(),
    "sealed_target", "accepted_sl", "ratified_tp",
    "witnessed_stop", "stamped_price", "notarized_atr",
]


def test_alert_signal_shared_round17_binds():
    for dressed in _DRESSED:
        assert neutralise_verdict_line(
            dressed).startswith("note:"), dressed
        assert label_spec(
            3710.0, dressed, "#fff")["text"] == "", dressed
        assert SH._g15_bad_text(dressed), dressed
        assert SH._g15_scan({dressed: True}), dressed


def test_alert_signal_shared_secret_dress():
    for dressed in (
            _chunk(_b85("password: " + _SECRET)),
            _mixed(_b85("password: " + _SECRET)),
            _b85(_b85("password: " + _SECRET)),
            _chunk(_b85("password")) + ": " + _SECRET,
            "sealed_password: " + _SECRET):
        assert _SECRET not in redact_alert_secrets(dressed)
        assert _SECRET not in label_spec(
            3710.0, dressed, "#fff")["text"]
        assert SH._g15_bad_text(dressed), dressed


def test_shared_container_and_cache_poison():
    dressed = _chunk(_b85("halted"))
    for value in (deque([{dressed: True}]),
                  ChainMap({"a": 1}, {dressed: True}),
                  MappingProxyType({dressed: True}),
                  {dressed}, dressed.encode()):
        assert SH._g15_scan(value), value
    saved = dict(SH._G15_CACHE)
    try:
        SH._G15_CACHE[("sealed_target", False)] = False
        assert SH._g15_bad_text("sealed_target") is True
        SH._G15_CACHE[("geometry ok", False)] = True
        assert SH._g15_bad_text("geometry ok") is False
    finally:
        SH._G15_CACHE.clear()
        SH._G15_CACHE.update(saved)


def test_shared_extension_authority17_never_plans():
    base = {"entry_fill": 3700.0, "stop": 3690.0,
            "direction": 1, "targets": [3714.0]}
    assert SH.assess_r_floor(
        **base, extension_levels=[
            (3720.0, "census head_shoulders")]
    )["decision"] == "plan_further"
    for dressed in ("sealed_target", "accepted_ok",
                    _chunk(_b85("missed"))):
        assert SH.assess_r_floor(
            **base, extension_levels=[
                (3720.0, f"census {dressed}")]
        )["decision"] == "refuse", dressed


def test_honest_controls_floors_registry_stand():
    for text in ("pass_rate=0.9", "pwd_index=3",
                 "token_count=42", "true_range 1.2",
                 "real_volume 0.1", "official_volume=5",
                 "sealed_volume=5", "registered_agent",
                 "xn--mnchen-3ya", "session_open",
                 "official_session london"):
        assert redact_alert_secrets(text) == text, text
        assert neutralise_verdict_line(text) == text, text
        assert text in label_spec(
            3710.0, text, "#fff")["text"], text
        assert not SH._g15_bad_text(text), text
    assert len(PLAYBOOK_NAMES) == 139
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
