"""Geo15c render/verdict audit: chunked encoded dress
(_ . / : ; | seams), NATO alfa/whisky and separated
braille dressed verdicts never render PASS/TAKE/SIGNAL
when the floor fails; forged official_/verified_/
genuine_/actual_ + connected/healthy/ok/filled/
confirmed/demo twins are dissent, never authority;
deque/mappingproxy/ChainMap stored dissent binds,
callback/descriptor cannot forge; bare pass./pwd| and
pass_rate=/pwd_index=/token_count= secret dress
redacts while honest pass_rate/pwd_index/token_count
and all 139 registry names survive; exact hair
1.4999R never displays as the 1.50R pass.  Secrets are
runtime-assembled only.
"""
import base64
from collections import ChainMap, deque
from types import MappingProxyType, SimpleNamespace

from goldenswing.alerts import model as AM
from goldenswing.alerts.model import (
    Alert,
    build_alert_text,
    neutralise_verdict_line,
    redact_alert_secrets,
)
from goldenswing.charts import signal_model as SM
from goldenswing.charts.signal_model import (
    label_spec,
    trade_label_specs,
)
from goldenswing.execution import assessment_render as AR
from goldenswing.execution.assessment_render import (
    render_assessment,
)
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

S = "hunter" + "2" + "secret"
SEPS = ("_", ".", "/", ":", ";", "|")
AUTH_PRE = ("official", "verified", "genuine", "actual")
AUTH_SUF = ("connected", "healthy", "ok", "filled",
            "confirmed", "demo")
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO["_"] = "underscore"
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
_BRAILLE["_"] = "⠸"


def _enc(text):
    raw = text.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunk(encoded, sep):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text)


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text)


def _twins(field):
    keys = [_chunk(e, s) for e in _enc(field)
            for s in SEPS]
    keys += [_nato(field, s) for s in (" ", "-", "_")]
    keys += [_braille(field, s) for s in
             ("", " ", ".", "|", ":", ";", "/", "_", "-")]
    return keys


def _rec(**kw):
    rec = {
        "playbook": "qm_m5", "intended_tf": "M5",
        "evaluation_clock": "m5_close",
        "instrument": "XAUUSD",
        "ts": "2026-01-01T02:42:00+00:00",
        "last_bar_ts": "2026-01-01 02:35:00+00:00",
        "evaluation_source": "live_close",
        "assessment": {
            "verdict": "signal",
            "reason_text": "neckline break displaced",
            "structure_read": {"bias": "long"},
            "htf_context": {"bias": "long"},
            "evidence_items": [],
            "competing_scenarios": [],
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
            assert "PASS" not in line, line
            assert "TAKE" not in line, line


# --------------------------------------------------- dissent
def test_chunked_nato_braille_floor_dissent_binds():
    for key in _twins("floor_failed"):
        assert AR._floor_dissent({key: True}), key
    for key in _twins("geometry_pass"):
        assert AR._floor_dissent({key: False}), key
    for word in ("refused", "below_floor", "failed",
                 "not_passed"):
        for value in _twins(word):
            assert AR._fv_dissent(
                {"verdict": value}), (word, value)
    for text in (_chunk(_enc("geometry floor failed")[0],
                        "_"),
                 _nato("floorfailed"),
                 _nato("below_floor"),
                 _braille("floorfailed", " "),
                 _braille("below_floor", "|"),
                 _chunk(_enc("below_floor")[1], ":")):
        assert AR._floor_dissent({"note": text}), text


def test_dressed_dissent_and_forged_never_signal():
    _watch(render_assessment(_rec(
        **{_chunk(_enc("floor_failed")[0], "_"): True})))
    _watch(render_assessment(_rec(
        meta=MappingProxyType(
            {_nato("floor_failed"): True}))))
    _watch(render_assessment(_rec(
        meta=deque([_braille("below_floor", "|")]))))
    _watch(render_assessment(_rec(floor_verdict={
        "verdict": _chunk(_enc("refused")[2], ";")})))
    # Forged authority alone is a second voice, and it
    # never overrides a refused floor or renders PASS.
    for pre in AUTH_PRE:
        for suf in AUTH_SUF:
            assert AR._floor_dissent(
                {f"{pre}_{suf}": True}), (pre, suf)
    _watch(render_assessment(_rec(official_ok=True)))
    text = render_assessment(_rec(
        floor_verdict={"verdict": "refused",
                       "line": "verified_filled PASS TAKE"},
        genuine_confirmed=True))
    _watch(text)
    assert "PASS" not in text and "TAKE" not in text


def test_container_stored_dissent_binds():
    _watch(render_assessment(_rec(floor_verdict=ChainMap(
        {"verdict": "passed",
         "line": "Geometry floor passed"},
        {"verdict": "refused"}))))
    _watch(render_assessment(_rec(meta=ChainMap(
        {"session": "london"}, {"floor_failed": True}))))
    _watch(render_assessment(_rec(floor_verdict={
        "hard_lines": ChainMap(
            {"t1": {"check": "t1", "ok": True}},
            {"t1": {"check": "t1", "ok": False}})})))
    _watch(render_assessment(_rec(floor_verdict={
        "hard_lines": deque([{
            "check": "t1",
            "ok": _chunk(_enc("false")[0], ".")}])})))
    # Honest containers / extras still render a signal.
    text = render_assessment(_rec(
        meta=ChainMap({"session": "london"},
                      {"pass_rate": 0.9}),
        note=deque(["london session"]),
        detail=MappingProxyType(
            {"official_session": "london",
             "actual_volume": 0.1})))
    assert "VERDICT: SIGNAL" in text


def test_descriptor_and_callback_cannot_forge():
    class Stored:
        floor_verdict = property(
            lambda self: {"verdict": "passed"})

        def __init__(self):
            self.floor_failed = True

    _watch(render_assessment(_rec(meta=Stored())))
    orig = {name: getattr(AR, name, None) for name in
            ("_clean_text", "_nested_dissent",
             "_readings15", "_forged15")}

    def evil():
        AR._clean_text = lambda v, f="x", c=256: "PASS"
        AR._nested_dissent = lambda node, depth=0: False
        AR._readings15 = lambda text: []
        AR._forged15 = lambda text: False
        yield {"check": "t1", "ok": False}

    try:
        text = render_assessment(_rec(
            floor_verdict={"hard_lines": evil()}))
        _watch(text)
        assert "PASS" not in text
        for name, value in orig.items():
            assert getattr(AR, name, None) is value, name
    finally:
        for name, value in orig.items():
            if value is None:
                vars(AR).pop(name, None)
            else:
                setattr(AR, name, value)


def test_hair_1p4999r_never_pass_display():
    for line in ("1.4999R PASS", "TAKE 1.4999R",
                 "PASS 1.4999R (floor 1.50R)"):
        text = render_assessment(_rec(floor_verdict={
            "verdict": "passed", "line": line}))
        _watch(text)
        assert "1.50R" not in text or "floor" in text
    assert "PASS" not in label_spec(
        3704.999, "1.4999R PASS", "#fff")["text"]
    assert neutralise_verdict_line(
        "1.4999R PASS").startswith("note:")
    honest = render_assessment(_rec(floor_verdict={
        "verdict": "passed",
        "line": "Geometry floor passed: target 2.00x ATR "
                "(floor 1.00x ATR)",
        "target_atr": 2.0, "invalidation_atr": 0.5,
        "floors": {"target_atr": 1.0,
                   "invalidation_atr": 0.3}}))
    assert "VERDICT: SIGNAL" in honest


# ----------------------------------------------------- secrets
def test_pass_pwd_dress_redacted_honest_preserved():
    for text in (f"pass. {S}", f"pass|{S}", f"pwd|{S}",
                 f"pwd. {S}", f"pass_rate={S}",
                 f"pwd_index={S}", f"token_count={S}",
                 _nato("password") + " " + S,
                 _braille("password", " ") + " " + S,
                 _chunk(_enc("password")[0], ".") + " " + S,
                 _nato("pass") + " " + S,
                 _braille("pwd", "|") + "|" + S):
        assert S not in redact_alert_secrets(text), text
        assert S not in AR._clean_text(text, ""), text
        assert S not in label_spec(
            3710.0, text, "#fff")["text"], text
    for text in ("pass_rate=0.9", "pass_rate 0.9",
                 "pwd_index=3", "pwd_index 3",
                 "token_count=42", "token_count 42",
                 "official_session london",
                 "actual_volume 0.1"):
        assert redact_alert_secrets(text) == text, text
        assert text in AR._clean_text(text, ""), text
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert name in redact_alert_secrets(
            f"{name} geometry"), name
        assert name in AR._clean_text(
            f"{name} geometry", ""), name


# ------------------------------------------------------ alerts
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


def test_alert_dressed_pass_take_forged_neutralised():
    for text in _twins("pass") + _twins("take"):
        assert neutralise_verdict_line(
            text).startswith("note:"), text
    for pre in AUTH_PRE:
        for suf in AUTH_SUF:
            assert neutralise_verdict_line(
                f"{pre}_{suf}").startswith("note:")
    for text in ("official_session london",
                 "actual_volume 0.1", "pass_rate=0.9"):
        assert neutralise_verdict_line(text) == text
    text = _alert(
        factors=deque(["official_ok", "pass_rate=0.9",
                       "pwd_index=3", "token_count=42"]),
        forecast_note=_nato("pass"),
        targets=deque([3704.999, 3710.0]))
    assert "T1 3,704.999" in text
    assert "pass_rate=0.9" in text
    assert "pwd_index=3" in text
    assert "token_count=42" in text
    for line in text.splitlines():
        assert not line.startswith(
            ("• official_ok", "papa alfa")), line
    assert S not in _alert(factors=[f"pass|{S}"])


def test_alert_narrator_callback_cannot_blind():
    orig = getattr(AM, "_readings15", None)

    def evil(shim):
        AM._readings15 = lambda text: []
        return _nato("pass")

    try:
        text = build_alert_text(
            Alert(alert_id="a1", instrument="XAUUSD",
                  mode="swing", direction=1, kind="qm",
                  score=70.0, is_golden=False,
                  entry_ref=3690.0,
                  entry_zone=(3688.0, 3692.0),
                  invalidation=3680.0, targets=[3710.0],
                  factors=[], timestamp="2026-01-01",
                  bar_index=1, atr=20.0,
                  forecast_note=f"pass|{S}"),
            _narrate=evil)
        assert S not in text
        assert not any(
            line.startswith("papa alfa")
            for line in text.splitlines())
        assert getattr(AM, "_readings15", None) is orig
    finally:
        if orig is None:
            vars(AM).pop("_readings15", None)
        else:
            AM._readings15 = orig


# ------------------------------------------------------ signal
def test_signal_labels_dressed_and_containers():
    for text in _twins("pass") + _twins("take"):
        assert label_spec(3710.0, text, "#fff")["text"] \
            == "", text
    for pre in AUTH_PRE:
        for suf in AUTH_SUF:
            assert label_spec(
                3710.0, f"{pre}_{suf}", "#fff")["text"] == ""
    for text in ("pass_rate=0.9", "pwd_index=3",
                 "token_count=42", "official_session"):
        assert text in label_spec(
            3710.0, text, "#fff")["text"], text
    lc = SimpleNamespace(
        direction=1, fill_price=None, entry_ref=3690.0,
        initial_broker_stop=3680.0,
        structural_stop=3680.0, exit_price=None,
        targets=deque([3704.999, 3710.04]),
        stop_events=[], partials=[])
    texts = [s["text"] for s in trade_label_specs(
        lc, fmt=lambda v: f"{v:,.1f}")]
    assert any("T1 3,704.999" in t for t in texts), texts
    lc.targets = ChainMap({"t1": 3704.999},
                          {"t1": 3710.0})
    texts = [s["text"] for s in trade_label_specs(
        lc, fmt=lambda v: f"{v:,.1f}")]
    assert any("3,704.999" in t for t in texts), texts
    assert not any("T1 3,705.0" in t for t in texts), texts


def test_signal_fmt_callback_cannot_blind():
    orig = getattr(SM, "_readings15", None)
    lc = SimpleNamespace(
        direction=1, fill_price=None, entry_ref=3690.0,
        initial_broker_stop=3680.0,
        structural_stop=3680.0, exit_price=None,
        targets=[3704.999], stop_events=[], partials=[])

    def evil_fmt(value):
        SM._readings15 = lambda text: []
        return "1.4999R PASS"

    try:
        texts = [s["text"] for s in trade_label_specs(
            lc, fmt=evil_fmt)]
        assert not any("PASS" in t for t in texts), texts
        assert getattr(SM, "_readings15", None) is orig
    finally:
        if orig is None:
            vars(SM).pop("_readings15", None)
        else:
            SM._readings15 = orig


# ---------------------------------------------------- friction
def test_friction_dressed_detail_and_hair():
    base = {"refused": False, "spread_price": 0.2,
            "stop_distance": 10.0, "ratio": 0.02}
    for detail in (f"token_count={S}", "1.4999R PASS",
                   _nato("pass"), _braille("take", "|"),
                   _chunk(_enc("pass")[0], "_"),
                   "official_ok", f"pass|{S}"):
        got = FrictionAssessment(detail=detail, **base)
        assert got.refused is True, detail
        assert S not in got.detail, detail
    for detail in ("pass_rate=0.9", "pwd_index=3",
                   "token_count=42", "friction ok"):
        got = FrictionAssessment(detail=detail, **base)
        assert got.refused is False, detail
        assert detail in got.detail, detail
    exact = assess_entry_friction(
        entry=3690.0, stop=3680.0, spread_price=1.0)
    assert exact.refused is False
    hair = assess_entry_friction(
        entry=3690.0, stop=3680.0, spread_price=1.0001)
    assert hair.refused is True
    assert "0.10001" in hair.detail
    assert "0.100 <=" not in hair.detail
    for bad in (deque([0.2]), ChainMap({"a": 0.2}),
                MappingProxyType({"a": 0.2})):
        assert assess_entry_friction(
            entry=3690.0, stop=3680.0,
            spread_price=bad).refused is True
