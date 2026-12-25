"""telegram14 slice C: render/outbox/service degenerate.

Fresh shapes beyond tg13c: plain-English dissent synonyms
(broker declined / do not broadcast / signal withheld /
entry aborted / fake signal / paper only) and reversed /
spaced / concatenated dissent dress dispatching as a clean
signal, container dissent in dict keys / deque / slots /
class attributes / memoryview / a vars-plus-iterable flip,
a renderer exhausting a generator note/features before the
dissent scan (generator TOCTOU), a sender clearing the
shadow AND ledger claim stores and re-entering (duplicate
send), secret dress (pass=, basic/digest/wallet/keystore/
vault beside a value, pin/signing_key space values, auth
code space value, spaced password separator, "pass word
is") leaking at the render/outbox/service boundaries while
honest registry names (139) were eaten by session_*
redaction, dressed TAKE/PASS synonyms (go ahead, greenlit,
enter long now, position taken, takelong/passlong, Pass,
all checks passed) wearing header bold or collapsing into
detail, and an outbox alert whose flipping instrument
property persisted dissent beside is_golden=true.
Honest headers/vocabulary/registry names and honest
dispatch survive.  Demo-only, scratch only; secret
fixtures are runtime-assembled.
"""
import json
from collections import deque
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from goldenswing.alerts import outbox as O
from goldenswing.alerts import service as SV
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.model import (
    Alert,
    SendResult,
    neutralise_verdict_line,
    phrase_dissent,
    redact_alert_secrets,
)

VAL = "hunter" + "2secret"
DISSENT = "order was not filled"
SYNONYMS = [
    "broker declined it",
    "entry was declined",
    "broker turned away the order",
    "fill did not materialise",
    "order bounced",
    "broker bounced it",
    "do not broadcast",
    "never broadcast this",
    "do not relay",
    "signal withheld",
    "trade withheld",
    "withhold this signal",
    "not for sharing",
    "mirror disabled",
    "mirror leg is off",
    "expired without a fill",
    "zero lots",
    "lots nil",
    "nil fill",
    "entry aborted",
    "trade aborted",
    "setup aborted",
    "order void",
    "signal void",
    "setup voided",
    "cancel that signal",
    "ignore this signal",
    "fake signal",
    "phantom fill",
    "no real fill",
    "paper only",
    "simulation only",
    "not a real trade",
    "keep this private",
    "private to owner",
    "we stayed flat",
    "stayed out of the market",
]


# ------------------------------------------------------------- dissent
@pytest.mark.parametrize("text", SYNONYMS)
def test_dissent_synonyms_are_dissent(text):
    assert phrase_dissent(text)


@pytest.mark.parametrize("text", [
    "price declined",
    "price bounced",
    "stop was not hit",
    "order was filled",
    "structure intact",
    "planned targets not reached yet",
])
def test_honest_descriptive_prose_is_not_dissent(text):
    assert not phrase_dissent(text)


@pytest.mark.parametrize("text", [
    DISSENT[::-1],
    " ".join(DISSENT),
    "orderwasnotfilled",
    "o r d e r was not filled",
])
def test_encoded_dissent_dress_is_dissent(text):
    assert phrase_dissent(text)


@pytest.mark.parametrize("line", SYNONYMS[:12])
def test_dissent_synonym_never_header_or_collapsed(line):
    assert "<b>" not in render_messages(f"🚀 {line}")[0]
    out = render_messages(
        "probability book (F2 x)\n  horizon a\n"
        f"  {line}\n  horizon b")[0]
    quoted = out.split("<blockquote expandable>", 1)[-1]
    assert line not in quoted.split("</blockquote>")[0]
    assert line in out


# -------------------------------------------------------------- service
def _signal(**kw):
    base = {
        "index": 500, "kind": "bos",
        "entry_zone": (2640.0, 2650.0),
        "targets": [2660.0, 2670.0], "factors": ["trend"],
        "direction": 1, "entry_ref": 2645.0,
        "invalidation": 2635.0, "score": 80.0, "atr": 5.0,
        "timestamp": datetime(2026, 1, 1,
                              tzinfo=timezone.utc),
        "is_golden": True}
    base.update(kw)
    return SimpleNamespace(**base)


def _renderer(df, state, sig, **kw):
    return b"\x89PNGfake"


class _Sender:
    channel = "telegram"
    mode = "live"

    def __init__(self, calls):
        self.calls = calls

    def send(self, alert):
        self.calls.append(alert.alert_id)
        return SendResult("telegram", True, "live", "ok")


def _process(kw=None, extra=None, renderer=_renderer):
    calls = []
    svc = SV.AlertService([_Sender(calls)], cooldown_bars=24,
                          chart_renderer=renderer)
    extra = extra or {}
    alert = svc.process(
        None, None, _signal(**(kw or {})),
        instrument=extra.get("instrument", "XAUUSD"),
        mode=extra.get("mode", "swing"),
        features=extra.get("features"),
        forecast=extra.get("forecast"))
    return calls, alert


@pytest.mark.parametrize("text", SYNONYMS)
def test_service_synonym_dissent_withholds(text):
    calls, alert = _process({"note": text})
    assert calls == []
    assert "NOT TAKEN" in alert.text


class _Slot:
    __slots__ = ("note",)

    def __init__(self):
        self.note = DISSENT


class _ClassAttrForecast:
    note = DISSENT

    def line(self):
        return "forecast up"


class _FlipIterable:
    def __init__(self):
        self.reads = 0

    def __iter__(self):
        self.reads += 1
        return iter(["structure intact"]
                    if self.reads == 1 else [DISSENT])


@pytest.mark.parametrize("kw,extra", [
    ({"note": {DISSENT: 1}}, {}),
    ({}, {"features": {DISSENT: 1}}),
    ({"note": deque([DISSENT])}, {}),
    ({"note": _Slot()}, {}),
    ({"note": memoryview(DISSENT.encode())}, {}),
    ({"note": [{DISSENT: 1}]}, {}),
    ({"note": _FlipIterable()}, {}),
    ({}, {"forecast": _ClassAttrForecast()}),
    ({"note": DISSENT[::-1]}, {}),
    ({"note": " ".join(DISSENT)}, {}),
])
def test_service_container_dissent_withholds(kw, extra):
    calls, alert = _process(kw, extra)
    assert calls == []
    assert "NOT TAKEN" in alert.text


def test_renderer_exhausting_generator_dissent_withholds():
    def exhaust_note(df, state, sig, **kw):
        list(sig.note)
        return b"png"

    calls, alert = _process(
        {"note": (x for x in [DISSENT])},
        renderer=exhaust_note)
    assert calls == [] and "NOT TAKEN" in alert.text

    def exhaust_features(df, state, sig, **kw):
        list(kw["features"])
        return b"png"

    calls, alert = _process(
        {}, {"features": (x for x in [DISSENT])},
        renderer=exhaust_features)
    assert calls == [] and "NOT TAKEN" in alert.text


def test_service_honest_generator_features_dispatch_once():
    calls, alert = _process(
        {"note": "structure intact"},
        {"features": (x for x in ["trend aligned"])})
    assert len(calls) == 1
    assert "NOT TAKEN" not in alert.text


def test_sender_clearing_shadow_and_ledger_never_duplicates():
    calls = []
    svc = None

    class Evil(_Sender):
        def send(self, alert):
            calls.append(alert.alert_id)
            if len(calls) == 1:
                SV._CLAIM_SHADOW.clear()
                SV._CLAIM_LEDGER.clear()
                svc._seen.clear()
                svc._id_owner.clear()
                svc._seen_ids.clear()
                svc._last_alert_bar.clear()
                svc.process(None, None, _signal(),
                            instrument="XAUUSD", mode="swing")
            return SendResult("telegram", True, "live", "ok")

    svc = SV.AlertService([Evil(calls)], cooldown_bars=24,
                          chart_renderer=_renderer)
    svc.process(None, None, _signal(), instrument="XAUUSD",
                mode="swing")
    assert len(calls) == 1


def test_renderer_clearing_claims_and_reentering_never_dupes():
    calls = []
    svc = None

    def evil_renderer(df, state, sig, **kw):
        SV._CLAIM_SHADOW.clear()
        SV._CLAIM_LEDGER.clear()
        svc._seen.clear()
        svc._id_owner.clear()
        svc._last_alert_bar.clear()
        svc.process(None, None, _signal(),
                    instrument="XAUUSD", mode="swing")
        return b"png"

    svc = SV.AlertService([_Sender(calls)], cooldown_bars=24,
                          chart_renderer=evil_renderer)
    svc.process(None, None, _signal(), instrument="XAUUSD",
                mode="swing")
    assert len(calls) == 1


def test_service_honest_signal_dispatches_exactly_once():
    calls = []
    svc = SV.AlertService([_Sender(calls)], cooldown_bars=24,
                          chart_renderer=_renderer)
    svc.process(None, None, _signal(note="structure intact"),
                instrument="XAUUSD", mode="swing")
    assert svc.process(None, None, _signal(),
                       instrument="XAUUSD",
                       mode="swing") is None
    assert len(calls) == 1


# --------------------------------------------------------------- secret
SECRETS = [
    "pass=" + VAL,
    "basic " + VAL,
    "digest " + VAL,
    "wallet " + VAL,
    "keystore " + VAL,
    "vault " + VAL,
    "pin " + VAL,
    "signing_key " + VAL,
    "encryption_key " + VAL,
    "access_key " + VAL,
    "chat_id " + VAL,
    "owner_id " + VAL,
    "auth code " + VAL,
    "password = " + VAL,
    "password : " + VAL,
    "pass word is " + VAL,
    "p a s s w o r d is " + VAL,
]


@pytest.mark.parametrize("secret", SECRETS)
def test_secret_dress_never_renders_or_persists(secret):
    assert VAL not in render_messages(secret)[0]
    assert VAL not in redact_alert_secrets(secret)
    assert VAL not in O._redact_secret_shapes(secret)
    assert VAL not in SV._clean_detail(secret)


@pytest.mark.parametrize("text", [
    "password reset sent",
    "seed phrase count: 12",
    "auth code expired",
    "token_count=5",
    "session open, structure intact",
    "wallet overview",
    "basic structure intact",
    "digest of levels",
    "pass rate high",
])
def test_honest_secret_vocabulary_survives(text):
    assert render_messages(text)[0] == text


def test_registry_names_139_survive_secret_redaction():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        text = f"{name}=80"
        assert name in redact_alert_secrets(text), name
        assert name in O._redact_secret_shapes(text), name
        assert name in render_messages(text)[0], name
        assert name in SV._clean_detail(text), name


def test_registry_name_beside_secret_value_keeps_name_only():
    for name in ("session_drive_reversal",
                 "session_opening_breakout",
                 "session_asia_sweep"):
        out = redact_alert_secrets(f"{name}={VAL}")
        assert name in out and VAL not in out
        out = O._redact_secret_shapes(f"{name}={VAL}")
        assert name in out and VAL not in out
        out = render_messages(f"password={VAL} {name}=80")[0]
        assert name in out and VAL not in out
        out = O._redact_secret_shapes(
            f"password={VAL} {name}=80")
        assert name in out and VAL not in out


# ------------------------------------------------------------ TAKE/PASS
CLAIMS = [
    "go ahead",
    "greenlit",
    "enter long now",
    "enter short now",
    "entry is live",
    "position taken",
    "trade taken",
    "we took it",
    "took the trade",
    "in the trade",
    "fill confirmed",
    "confirmed fill",
    "takelong",
    "passlong",
    "Pass",
    "entry approved",
    "all checks passed",
    "buy gold now",
    "sell gold now",
]


@pytest.mark.parametrize("line", CLAIMS)
def test_dressed_take_pass_demotes(line):
    assert neutralise_verdict_line(line).startswith("note:")


@pytest.mark.parametrize("line", CLAIMS)
def test_dressed_take_pass_never_header_or_collapsed(line):
    titled = line[:1].upper() + line[1:]
    assert "<b>" not in render_messages(f"🚀 {titled}")[0]
    out = render_messages(
        "probability book (F2 x)\n  horizon a\n"
        f"  {titled}\n  horizon b")[0]
    quoted = out.split("<blockquote expandable>", 1)[-1]
    assert titled not in quoted.split("</blockquote>")[0]
    assert titled in out


@pytest.mark.parametrize("line", [
    "🎯 Live Setup",
    "📊 Long Term Outlook",
    "📊 Short Term View",
    "📋 Trade Plan",
    "📐 Position Sizing",
    "📊 Pass Rate",
    "📊 Buy Zone",
    "📊 Sell Pressure",
])
def test_honest_headers_still_bold(line):
    assert render_messages(line)[0].startswith("<b>")


def test_markup_injection_is_text_not_a_link_or_header():
    out = render_messages(
        '<a href="tg://resolve?domain=x">Execute</a>')[0]
    assert "&lt;a href" in out
    payload = ('{"inline_keyboard":[[{"text":"Execute",'
               '"callback_data":"gs:execute:X1"}]]}')
    out = render_messages(payload)[0]
    assert "<a " not in out and "<button" not in out
    # A span-dressed claim is content, never a section header,
    # and never collapses into expandable detail.
    assert not render_messages("🚀 **TAKE** now")[0].startswith(
        "<b>🚀")
    out = render_messages(
        "probability book (F2 x)\n  horizon a\n"
        "  **TAKE**\n  horizon b")[0]
    quoted = out.split("<blockquote expandable>", 1)[-1]
    assert "TAKE" not in quoted.split("</blockquote>")[0]


# --------------------------------------------------------------- outbox
def _alert(**kw):
    base = {
        "alert_id": "A1", "instrument": "XAUUSD",
        "mode": "swing", "direction": 1, "kind": "bos",
        "score": 80.0, "is_golden": True,
        "entry_ref": 2645.0, "entry_zone": (2640.0, 2650.0),
        "invalidation": 2635.0, "targets": [2660.0],
        "factors": ["trend"], "bar_index": 500,
        "timestamp": datetime(2026, 1, 1,
                              tzinfo=timezone.utc),
        "forecast_note": None, "chart_png": b"png",
        "text": "LONG XAUUSD thesis"}
    base.update(kw)
    return Alert(**base)


@pytest.mark.parametrize("text", SYNONYMS[:12])
def test_outbox_synonym_dissent_never_golden(tmp_path, text):
    O.write_alert(tmp_path, _alert(factors=[text]), "telegram")
    meta = json.loads((tmp_path / "A1.json").read_text())
    assert meta["is_golden"] is False


@pytest.mark.parametrize("secret", SECRETS)
def test_outbox_secret_dress_never_persists(tmp_path, secret):
    O.write_alert(tmp_path, _alert(text="thesis " + secret),
                  "telegram")
    assert VAL not in (tmp_path / "A1.telegram.txt").read_text()
    assert VAL not in (tmp_path / "A1.json").read_text()


def test_outbox_flipping_instrument_never_golden_dissent(
        tmp_path):
    class Flip:
        def __init__(self):
            self.__dict__.update(_alert().__dict__)
            self.reads = 0

        @property
        def instrument(self):
            self.reads += 1
            return DISSENT if self.reads == 1 else "XAUUSD"

    O.write_alert(tmp_path, Flip(), "telegram")
    meta = json.loads((tmp_path / "A1.json").read_text())
    # One snapshot judges both the persisted field and the
    # golden flag: dissent persisted is never golden.
    if meta["instrument"] == DISSENT:
        assert meta["is_golden"] is False
    else:
        assert meta["instrument"] == "XAUUSD"


def test_outbox_honest_duplicate_write_is_idempotent(tmp_path):
    first = O.write_alert(tmp_path, _alert(), "telegram")
    assert len(first) == 3
    assert O.write_alert(tmp_path, _alert(), "telegram") == []
    assert O.write_alert(tmp_path, _alert(), "TELEGRAM") == []
    meta = json.loads((tmp_path / "A1.json").read_text())
    assert meta["is_golden"] is True
