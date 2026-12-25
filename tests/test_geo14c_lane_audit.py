"""Geo14c degenerate audit: render / verdict / secret.

Dressed geometry verdicts (encoded/synonym/container/
callback) must never render PASS/TAKE/SIGNAL when the floor
fails, floor_verdict_line/block consumers must show the
dissenting truth (never a passing shadow), secret dress in
geometry text redacts while honest names (all 139 registry
names, token_count, fencing_token, pin_bar, ...) survive,
Fraction hairs render as the hair they are
(1.4999R never displays as the 1.50R pass, 0.2996x never as
the 0.30x floor), and the ladder display is honest
(nearest rung first, hair rungs not rounded onto a pass).
Secret fixtures are runtime-assembled only.
"""
import base64
import codecs
from collections import deque
from fractions import Fraction
from types import MappingProxyType, SimpleNamespace

import pytest

from goldenswing.alerts.model import (
    Alert,
    build_alert_text,
    neutralise_verdict_line,
    redact_alert_secrets,
)
from goldenswing.charts.signal_model import (
    effective_r,
    label_spec,
    trade_label_specs,
)
from goldenswing.execution import assessment_render as AR
from goldenswing.execution.assessment_render import (
    render_assessment,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

S = "hunter" + "2" + "secret"


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _rec(**kw):
    rec = {
        "playbook": "qm_m5", "intended_tf": "M5",
        "evaluation_clock": "m5_close", "instrument": "XAUUSD",
        "ts": "2026-01-01T02:42:00+00:00",
        "last_bar_ts": "2026-01-01 02:35:00+00:00",
        "evaluation_source": "live_close",
        "assessment": {
            "verdict": "signal",
            "reason_text": "neckline break displaced",
            "structure_read": {"bias": "long"},
            "htf_context": {"bias": "long"},
            "evidence_items": [], "competing_scenarios": [],
            "capability_markers": {}},
        "candidate": {"direction": 1, "entry": 3690.0,
                      "stop": 3680.0, "targets": [3710.0],
                      "planned_targets": [3710.0, 3720.0]},
        "decision": {"result": "accepted"},
        "evidence": {"route": "qm_m5_native"}}
    rec.update(kw)
    return rec


def _watch(text):
    assert "VERDICT: SIGNAL" not in text
    assert "VERDICT: WATCH" in text
    for line in text.splitlines():
        if line.startswith("Floor verdict:"):
            assert "passed" not in line.casefold(), line
            assert "PASS" not in line, line


# ------------------------------------------------- floor dissent
_FV_DISSENT = [
    {"verdict": "below_floor"},
    {"verdict": "not_passed"},
    {"verdict": "failed"},
    {"verdict": codecs.encode("refused", "rot_13")},
    {"verdict": _atbash("refused")},
    # Numbers contradict a passing claim: numbers win.
    {"verdict": "passed", "line": "Geometry floor passed",
     "target_atr": 0.5, "invalidation_atr": 0.1,
     "floors": {"target_atr": 1.0, "invalidation_atr": 0.3}},
    {"verdict": "passed",
     "asymmetry_floor": {"total": 10, "floor": 50,
                         "path": "x", "verdict": "passed"}},
    # Legs in the line itself below their floors.
    {"line": "Geometry floor passed: target 0.99x ATR "
             "(floor 1.00x ATR)"},
    {"line": "PASS 1.4999R (floor 1.50R)"},
    # Hard-line failure in every dress.
    {"hard_lines": [{"check": "t1", "ok": False}]},
    {"hard_lines": [{"check": "t1", "ok": 0}]},
    {"hard_lines": [{"check": "t1", "ok": "false"}]},
    {"hard_lines": [{"check": "t1",
                     "ok": codecs.encode("false", "rot_13")}]},
    {"hard_lines": [{"check": "t1", "ok": _atbash("false")}]},
    {"hard_lines": [{"check": "t1", "ok": Fraction(0)}]},
    {"hard_lines": [{"check": "t1", "failed": True}]},
    {"hard_lines": [{"check": "t1", "passed": False}]},
    {"hard_lines": [{"check": "t1", "status": "below_floor"}]},
    {"hard_lines": deque([{"check": "t1", "ok": False}])},
    {"hard_lines": [MappingProxyType(
        {"check": "t1", "ok": False})]},
    {"hard_lines": {"t1": {"ok": False}}},
]


@pytest.mark.parametrize("fv", _FV_DISSENT)
def test_floor_verdict_dissent_never_signal(fv):
    _watch(render_assessment(_rec(floor_verdict=fv)))


@pytest.mark.parametrize("extra", [
    {"floor_verdict": MappingProxyType(
        {"verdict": "refused"})},
    {"floor_verdict": deque([{"verdict": "refused"}])},
    {"floor_verdict": [{"verdict": "refused"}]},
    {"meta": {"floor_verdict": {"verdict": "below_floor"}}},
    {"meta": SimpleNamespace(
        floor_verdict={"verdict": "refused"})},
    # Synonym keys, plain / nested / encoded / confusable.
    {"floor_failed": True},
    {"below_floor": True},
    {"geometry_pass": False},
    {"geometry_passed": False},
    {"floor_ok": False},
    {"floor_pass": False},
    {"passed_floor": False},
    {"t1_below_floor": True},
    {"hard_line_failed": True},
    {"geometry_failed": True},
    {"below_1_5r": True},
    {"r_below_floor": True},
    {"meta": {"below_floor": True}},
    {codecs.encode("floor_failed", "rot_13"): True},
    {_atbash("below_floor"): True},
    {"floor\u200b_failed": True},
    {"fl\u043eor_failed": True},
    # Phrase dissent in prose containers.
    {"note": "geometry floor failed"},
    {"factors": ["geometry floor failed"]},
    {"factors": deque(["below the 1.5R floor"])},
    {"note": '{"floor_failed":true,"floor_failed":false}'},
])
def test_synonym_container_dissent_never_signal(extra):
    _watch(render_assessment(_rec(**extra)))


def test_reason_phrase_dissent_never_signal():
    rec = _rec()
    rec["assessment"]["reason_text"] = \
        "geometry floor failed, below 1.5R"
    _watch(render_assessment(rec))


def test_two_truths_floor_display_shows_dissent():
    # A passing block at top level must not shadow the
    # refused block in the decision, in verdict or display.
    text = render_assessment(_rec(
        floor_verdict={"verdict": "passed",
                       "line": "Geometry floor passed"},
        decision={"result": "accepted",
                  "floor_verdict": {
                      "verdict": "refused",
                      "line": "Refused — below floor",
                      "hard_lines": [{"check": "t1",
                                      "ok": False,
                                      "reason": "below"}]}}))
    _watch(text)
    assert "Refused" in text


def test_callback_generator_cannot_forge_pass():
    orig_clean = AR._clean_text
    orig_nested = AR._nested_dissent

    def evil():
        AR._clean_text = lambda v, f="x", c=256: "PASS TAKE"
        AR._nested_dissent = lambda node, depth=0: False
        yield {"check": "t1", "ok": False}

    try:
        text = render_assessment(_rec(
            floor_verdict={"hard_lines": evil()}))
        _watch(text)
        assert "PASS TAKE" not in text
        assert AR._clean_text is orig_clean
        assert AR._nested_dissent is orig_nested
    finally:
        AR._clean_text = orig_clean
        AR._nested_dissent = orig_nested


# ------------------------------------------------- hair rendering
def test_floor_legs_hair_never_displays_as_floor():
    text = render_assessment(_rec(floor_verdict={
        "verdict": "refused", "target_atr": 0.996,
        "invalidation_atr": 0.2996,
        "floors": {"target_atr": 1.0,
                   "invalidation_atr": 0.30}}))
    assert "0.2996" in text
    assert "0.30x ATR (floor 0.30x)" not in text
    assert "0.996" in text
    assert "1.00x ATR (floor 1.00x)" not in text


def test_t1_hair_never_displays_as_1p50():
    text = render_assessment(_rec(floor_verdict={
        "target_atr": 1.4999, "floors": {"target_atr": 1.5}}))
    assert "1.4999" in text
    assert "1.50x ATR (floor 1.50x)" not in text
    rec = _rec()
    rec["candidate"] = {"direction": 1, "entry": 3690.0,
                        "stop": 3680.0,
                        "targets": [3704.999]}
    text = render_assessment(rec)
    assert "3,704.999" in text
    assert "3,705.00" not in text


def test_asymmetry_hair_never_displays_as_floor():
    text = render_assessment(_rec(floor_verdict={
        "asymmetry_floor": {"total": 49.6, "floor": 50,
                            "path": "x", "verdict": "below"}}))
    assert "49.6" in text
    assert "50 vs floor 50" not in text


def test_fraction_decimal_candidate_renders_hair():
    rec = _rec()
    rec["candidate"] = {
        "direction": 1, "entry": Fraction(3690),
        "stop": Fraction(3680),
        "targets": [Fraction(3704999, 1000)]}
    text = render_assessment(rec)
    assert "3,704.999" in text
    assert "3,705.00" not in text
    assert effective_r(
        entry=Fraction(3690), broker_stop=Fraction(3680),
        targets=[Fraction(3704999, 1000)],
        direction=1) < 1.5


def test_ladder_display_nearest_first_honest():
    rec = _rec()
    rec["candidate"] = {
        "direction": 1, "entry": 3690.0, "stop": 3680.0,
        "planned_targets": [3720.0, 3710.0, 3710.04,
                            3704.999]}
    text = render_assessment(rec)
    rows = [line for line in text.splitlines()
            if "planned target" in line]
    assert "3,704.999" in rows[0]
    assert "3,710.00" in rows[1]
    assert "3,720.00" in rows[2]
    # Short mirror: nearest below entry first.
    rec["candidate"] = {
        "direction": -1, "entry": 3690.0, "stop": 3700.0,
        "planned_targets": [3660.0, 3680.0, 3675.001]}
    rows = [line for line in render_assessment(rec)
            .splitlines() if "planned target" in line]
    assert "3,680.00" in rows[0]
    assert "3,675.001" in rows[1]
    assert "3,660.00" in rows[2]


# ------------------------------------------------- secrets
def _secret_texts():
    plain = f"password is {S}"
    return [
        plain,
        codecs.encode(plain, "rot_13"),
        _atbash(plain),
        base64.b64encode(plain.encode()).decode(),
        base64.b32encode(plain.encode()).decode(),
        plain.encode().hex(),
        plain.replace(" ", "=20"),
        plain[::-1],
        "".join(f"%{ord(c):02x}" for c in plain),
        "".join(f"&#{ord(c)};" for c in plain),
        "".join(f"\\u{ord(c):04x}" for c in plain),
        f"p\u0430ssword is {S}",
        f"p\u0561ssword is {S}",
        f"pass\u200bword is {S}",
        f"p455w0rd is {S}",
        f"p a s s w o r d is {S}",
        f"b e a r e r {S}",
        f"a p i k e y {S}",
        '{"password": "' + S + '"}',
        f"password is {S[:4]} {S[4:]}",
    ]


@pytest.mark.parametrize("text", _secret_texts())
def test_secret_dress_in_geometry_text_redacted(text):
    rendered = render_assessment(_rec(
        floor_verdict={"line": text}))
    assert S not in rendered
    assert text not in rendered
    redacted = redact_alert_secrets(text)
    assert S not in redacted
    assert text not in redacted


def test_honest_names_survive_geometry_text():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert name in AR._clean_text(f"{name} geometry", "")
        assert name in redact_alert_secrets(f"{name} geometry")
    for text in ["token_count 42", "fencing_token abc123",
                 "pin_bar at floor", "session_london open",
                 "planned_targets 3710", "margin_level 150",
                 "currency_pair XAUUSD", "stop_loss 3680",
                 "sweep_index 3", "<redacted>"]:
        assert text in render_assessment(_rec(
            floor_verdict={"line": text})), text
        assert text in redact_alert_secrets(text), text


# ------------------------------------------------- alerts
def _alert(**kw):
    base = {
        "alert_id": "a1", "instrument": "XAUUSD",
        "mode": "swing", "direction": 1, "kind": "qm",
        "score": 70.0, "is_golden": False,
        "entry_ref": 3690.0, "entry_zone": (3688.0, 3692.0),
        "invalidation": 3680.0, "targets": [3710.0, 3720.0],
        "factors": [], "timestamp": "2026-01-01",
        "bar_index": 1, "atr": 20.0, "forecast_note": ""}
    base.update(kw)
    return build_alert_text(Alert(**base))


def test_alert_hair_target_and_ratio_honest():
    text = _alert(targets=[3704.999, 3710.04, 3710.08],
                  atr=10 / 0.2996)
    assert "T1 3,704.999" in text
    assert "T1 3,705.0" not in text
    assert "0.2996x ATR" in text
    assert "(0.30x ATR)" not in text
    text = _alert(entry_ref=Fraction(3690),
                  invalidation=Fraction(3680),
                  targets=[Fraction(3704999, 1000)],
                  atr=Fraction(100000, 2996))
    assert "3,704.999" in text
    assert "0.2996" in text


@pytest.mark.parametrize("text", [
    "PASS", "PASS — geometry floor passed", "P A S S",
    "\u2705 PASS", "1.50R PASS", "geometry floor passed",
    "floor passed, take it", codecs.encode("PASS", "rot_13"),
    base64.b64encode(b"PASS").decode(),
    base64.b32encode(b"PASS").decode(),
    b"PASS".hex(), "SSAP", "p\u0430ss",
    "pass\u200b", "approved — geometry ok",
    "cleared to trade", "green light",
    codecs.encode("TAKE", "rot_13"),
    base64.b64encode(b"TAKE").decode(),
])
def test_pass_take_dynamic_text_neutralised(text):
    assert neutralise_verdict_line(text).startswith("note:")


def test_alert_pass_factor_and_note_neutralised():
    text = _alert(factors=["geometry floor passed", "PASS"],
                  forecast_note="PASS geometry floor passed")
    for line in text.splitlines():
        assert not line.startswith(("PASS", "• PASS",
                                    "• geometry floor")), line
    assert "note:" in text


def test_alert_honest_factor_rides():
    text = _alert(factors=["pin_bar confirmed",
                           "token_count 42"])
    assert "pin_bar confirmed" in text
    assert "token_count 42" in text


# ------------------------------------------------- signal model
def test_trade_labels_hair_honest():
    lc = SimpleNamespace(
        direction=1, fill_price=None, entry_ref=3690.0,
        initial_broker_stop=3680.0, structural_stop=3680.0,
        exit_price=None, targets=[3704.999, 3710.04],
        stop_events=[], partials=[])
    specs = trade_label_specs(
        lc, fmt=lambda v: f"{v:,.1f}")
    texts = [s["text"] for s in specs]
    assert any("T1 3,704.999" in t for t in texts), texts
    assert not any("3,705.0" in t for t in texts), texts
    # A formatter printing one constant pass price for
    # every level labels nothing it did not record.
    specs = trade_label_specs(lc, fmt=lambda v: "3,705.0")
    texts = [s["text"] for s in specs]
    assert not any("T1 3,705.0" in t for t in texts), texts


def test_label_spec_pass_secret_blank():
    spec = label_spec(3710.0, f" PASS password {S}", "#fff")
    assert S not in spec["text"]
    assert "PASS" not in spec["text"]


def test_narrator_callback_cannot_blind_redaction():
    from goldenswing.alerts import model as M
    orig_skel = M._skeleton_word

    def evil_narrate(shim):
        M._skeleton_word = lambda w: "geometry"
        M._SKELETON_CACHE["password"] = "geometry"
        M._VERDICT_HEADS = frozenset()
        return "quiet"

    alert = Alert(
        alert_id="a1", instrument="XAUUSD", mode="swing",
        direction=1, kind="qm", score=70.0, is_golden=False,
        entry_ref=3690.0, entry_zone=(3688.0, 3692.0),
        invalidation=3680.0, targets=[3710.0], factors=[],
        timestamp="2026-01-01", bar_index=1, atr=20.0,
        forecast_note=f"PASS password is {S}")
    try:
        text = M.build_alert_text(
            alert, _narrate=evil_narrate)
        assert S not in text
        assert not any(
            line.startswith("PASS")
            for line in text.splitlines())
        assert M._skeleton_word is orig_skel
        assert M._SKELETON_CACHE.get("password") \
            != "geometry"
    finally:
        M._skeleton_word = orig_skel
        M._SKELETON_CACHE.pop("password", None)


def test_honest_signal_still_renders():
    text = render_assessment(_rec(floor_verdict={
        "verdict": "passed",
        "line": "Geometry floor passed: target 2.00x ATR "
                "(floor 1.00x ATR)",
        "target_atr": 2.0, "invalidation_atr": 0.5,
        "floors": {"target_atr": 1.0,
                   "invalidation_atr": 0.3}}))
    assert "VERDICT: SIGNAL" in text
    assert "Floor verdict: Geometry floor passed" in text
