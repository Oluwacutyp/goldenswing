"""Geometry19 slice C: alerts/charts/shared/funnel.

Authority-19 beside geometry stems, new-seam chunked
secret dress and dressed twins bind in alert/chart/
shared/funnel judges; honest telemetry, registry 139
and T1 1.50R ladder floors stand.  Secret assembled.
"""
import base64
from collections import ChainMap, deque
from types import MappingProxyType

from goldenswing.alerts.model import neutralise_verdict_line, redact_alert_secrets
from goldenswing.charts.signal_model import label_spec
from goldenswing.execution import funnel as FU
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import shared_mechanisms as SH

_SECRET = "zx9q" + "-4815-" + "wobble"
_AUTH19 = ("mandated", "commissioned", "inaugurated",
           "proclaimed", "chartered", "credentialed",
           "legitimized", "legitimised", "conclusive",
           "irrevocable", "binding", "sovereign",
           "supreme", "imperial", "consecrated",
           "sanctified", "empowered", "designated",
           "appointed", "declared", "hallowed",
           "exalted", "entrusted", "delegated")


def _mixed(text, seps=("^", "%", "&"), width=2):
    out = [text[i:i + width]
           for i in range(0, len(text), width)]
    return "".join(
        chunk + (seps[i % len(seps)]
                 if i < len(out) - 1 else "")
        for i, chunk in enumerate(out))


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


_DRESSED = [f"{a}_target" for a in _AUTH19] + [
    "mandated_Z)+*", "supreme_sl", "sovereign_tp",
    "binding_stop", "chartered_price", "declared_atr",
    _mixed(_b85("refused")),
]


def test_alert_signal_shared_round19_binds():
    for dressed in _DRESSED:
        assert neutralise_verdict_line(
            dressed).startswith("note:"), dressed
        assert label_spec(
            3710.0, dressed, "#fff")["text"] == "", dressed
        assert SH._g15_bad_text(dressed), dressed
        assert SH._g15_scan({dressed: True}), dressed


def test_alert_signal_shared_secret_dress19():
    payload = "pass=" + _SECRET
    for dressed in (
            _mixed(_b85(payload)),
            _mixed(_b64(payload), ("+", "?", "@")),
            _mixed(_b85("password")) + "=" + _SECRET,
            "mandated_pass=" + _SECRET,
            "txoxkxexn=" + _SECRET):
        assert _SECRET not in redact_alert_secrets(dressed)
        assert _SECRET not in label_spec(
            3710.0, dressed, "#fff")["text"]
        assert SH._g15_bad_text(dressed), dressed


def test_shared_container_cache_poison19():
    dressed = _mixed(_b85("halted"))
    for value in (deque([{dressed: True}]),
                  ChainMap({"a": 1}, {dressed: True}),
                  MappingProxyType({dressed: True}),
                  {dressed}, dressed.encode()):
        assert SH._g15_scan(value), value
    saved = dict(SH._G15_CACHE)
    try:
        SH._G15_CACHE[("mandated_target", False)] = False
        assert SH._g15_bad_text(
            "mandated_target") is True
        SH._G15_CACHE[("geometry ok", False)] = True
        assert SH._g15_bad_text("geometry ok") is False
    finally:
        SH._G15_CACHE.clear()
        SH._G15_CACHE.update(saved)


def test_shared_extension_authority19_never_plans():
    base = {"entry_fill": 3700.0, "stop": 3690.0,
            "direction": 1, "targets": [3714.0]}
    assert SH.assess_r_floor(
        **base, extension_levels=[
            (3720.0, "census head_shoulders")]
    )["decision"] == "plan_further"
    for dressed in ("mandated_target", "supreme_ok",
                    _mixed(_b85("missed"))):
        assert SH.assess_r_floor(
            **base, extension_levels=[
                (3720.0, f"census {dressed}")]
        )["decision"] == "refuse", dressed


def test_funnel_round19_binds():
    for dressed in _DRESSED:
        assert FU._g15_bad_text(dressed), dressed
    payload = "pass=" + _SECRET
    for dressed in (_mixed(_b85(payload)),
                    _mixed(_b64(payload), ("+", "?", "@")),
                    "txoxkxexn=" + _SECRET,
                    "mandated_Z)+*"):
        assert FU._g15_bad_text(dressed), dressed
    for text in ("pass_rate=0.87", "mandated_volume=5",
                 "supreme_session", "geometry ok"):
        assert not FU._g15_bad_text(text), text


def test_honest_controls19_alert_signal_shared_stand():
    for text in ("pass_rate=0.9", "pwd_index=3",
                 "token_count=42", "true_range 1.2",
                 "real_volume 0.1", "official_volume=5",
                 "sealed_volume=5", "decreed_volume=5",
                 "mandated_volume=5", "supreme_session",
                 "sovereign_range=1.2", "binding_agent",
                 "chartered_pattern",
                 "commissioned_envelope",
                 "declared_volume=5",
                 "mandated volume held",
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
