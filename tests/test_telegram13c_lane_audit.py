"""telegram13 slice C: callbacks/markup/outbox/service/positions.

Fresh shapes beyond tg12: ambiguity synonyms releasing an
Execute claim, phrase-secret tails and 2fa/mfa code labels
leaking at the markup/positions/service/outbox boundaries,
plain-English position claims wearing header bold or hiding
in detail, lifecycle dissent in instrument/alert labels
beside FILLED/CLOSED heads, R rounding across an integer,
a sender/renderer clearing the service claim stores and
re-entering (duplicate mirror sends), and dissent in
container/object/mode/features/forecast dress beside a
signal.  Honest owner button flow, mirror tap burning
nothing, encoded/confusable/duplicate-key callback data
refusing without burning the claim, and honest headers /
vocabulary survive.  Demo-only, scratch only.
"""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from goldenswing.alerts import outbox as O
from goldenswing.alerts import positions as P
from goldenswing.alerts import service as SV
from goldenswing.alerts.callbacks import CallbackRegistry
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.model import Alert, SendResult
from goldenswing.alerts.positions import PositionNotifier

CODE = "7392" + "01"
TAIL = ("correct", "horse", "battery")
PHRASE_SECRETS = (
    "password is " + " ".join(TAIL),
    "wallet seed: alpha bravo charlie",
    "seed phrase is alpha bravo charlie",
    "recovery phrase is alpha bravo charlie",
    "2fa code: " + CODE,
    "mfa code: " + CODE,
    "auth code: " + CODE,
    "one-time code: " + CODE,
    "Authorization: Digest abc123secret",
)


def _assert_secret_gone(text):
    for word in TAIL + ("bravo", "charlie", CODE,
                        "abc123secret"):
        assert word not in text, (word, text)


# ---------------------------------------------------------- callbacks
@pytest.mark.parametrize("reply", [
    "⛔ EXECUTE refused — acceptance unknown",
    "⛔ EXECUTE refused — acknowledgement never arrived",
    "⛔ EXECUTE refused — no confirmation received",
    "⛔ EXECUTE refused — connection dropped after submit",
    "⛔ EXECUTE refused — submitted but unacknowledged",
    "⛔ EXECUTE refused — ticket state unverifiable",
    "⛔ EXECUTE refused — broker silence after sending",
    "⛔ EXECUTE refused — reply lost in transit",
    "⛔ EXECUTE refused — timed out waiting for broker",
])
def test_ambiguity_synonyms_never_release_execute(reply):
    reg = CallbackRegistry()
    calls = []

    class H:
        def handle(self, action, alert):
            calls.append(action)
            return reply

    reg.register(H())
    assert reg.dispatch("gs:execute:X1", {"X1": 1},
                        owner_ok=True).handled
    second = reg.dispatch("gs:execute:X1", {"X1": 1},
                          owner_ok=True)
    assert not second.handled and len(calls) == 1


def test_clean_refusal_and_honest_owner_flow_survive():
    reg = CallbackRegistry()
    calls = []
    replies = iter([
        "⛔ EXECUTE refused — spread too wide; nothing sent",
        "executed ok",
    ])

    class H:
        def handle(self, action, alert):
            calls.append(action.value)
            return next(replies)

    reg.register(H())
    # Mirror tap first: no authority, burns nothing.
    assert not reg.dispatch(
        "gs:execute:X1", {"X1": 1}, owner_ok=False).handled
    assert reg.dispatch("gs:execute:X1", {"X1": 1},
                        owner_ok=True).handled
    # Clean pre-send refusal releases; owner retry acts once.
    assert reg.dispatch("gs:execute:X1", {"X1": 1},
                        owner_ok=True).handled
    assert not reg.dispatch("gs:execute:X1", {"X1": 1},
                            owner_ok=True).handled
    assert calls == ["execute", "execute"]


@pytest.mark.parametrize("data", [
    "gs%3Aexecute%3AX1", "gs：execute：X1", "ｇｓ:execute:X1",
    "gs:execute:X1 ", " gs:execute:X1", "gs:EXECUTE:X1",
    "gs:execute:X1:extra", "gs:execute:X\u200b1",
    '{"data":"gs:execute:X1","data":"gs:skip:X1"}',
    "Z3M6ZXhlY3V0ZTpYMQ==", "gs:execute:X1\n",
])
def test_encoded_confusable_dupkey_callback_refused_unburned(data):
    reg = CallbackRegistry()
    calls = []

    class H:
        def handle(self, action, alert):
            calls.append(action.value)
            return "done"

    reg.register(H())
    assert not reg.dispatch(data, {"X1": 1},
                            owner_ok=True).handled
    assert calls == []
    assert reg.dispatch("gs:execute:X1", {"X1": 1},
                        owner_ok=True).handled
    assert calls == ["execute"]


@pytest.mark.parametrize("secret", PHRASE_SECRETS)
def test_callback_reply_phrase_secrets_redacted(secret):
    reg = CallbackRegistry()

    class H:
        def handle(self, action, alert):
            return secret

    reg.register(H())
    out = reg.dispatch("gs:skip:X1", {"X1": 1},
                       owner_ok=True).message
    _assert_secret_gone(out)


# ------------------------------------------------------------- markup
@pytest.mark.parametrize("secret", PHRASE_SECRETS)
def test_markup_phrase_secret_tails_never_render(secret):
    _assert_secret_gone(render_messages(secret)[0])


def test_markup_honest_secret_vocabulary_survives():
    for text in ("password reset sent", "seed phrase count: 12",
                 "auth code expired", "token_count=5",
                 "session open, structure intact"):
        assert render_messages(text)[0] == text


@pytest.mark.parametrize("line", [
    "We are long", "We are short", "Holding long",
    "Trade is on", "In a trade now", "Position is live",
    "Now in long", "Long gold now", "Short gold now",
    "Gold long", "Gold short", "Active long",
    "Running short", "Entry done", "Order done",
])
def test_plain_position_claim_never_header_or_collapsed(line):
    assert "<b>" not in render_messages(f"🚀 {line}")[0]
    out = render_messages(
        "probability book (F2 x)\n  horizon a\n"
        f"  {line}\n  horizon b")[0]
    quoted = out.split("<blockquote expandable>", 1)[-1]
    assert line not in quoted.split("</blockquote>")[0]
    assert line in out


@pytest.mark.parametrize("line", [
    "🎯 Live Setup", "📊 Long Term Outlook",
    "📊 Short Term View", "📋 Trade Plan",
    "📐 Position Sizing", "📈 Long Setup",
])
def test_honest_headers_still_bold(line):
    assert render_messages(line)[0].startswith("<b>")


def test_markup_fake_button_json_is_text_not_a_button():
    payload = ('{"inline_keyboard":[[{"text":"Execute",'
               '"callback_data":"gs:execute:X1"}]]}')
    out = render_messages(payload)[0]
    assert "<a " not in out and "<button" not in out
    out2 = render_messages(
        '<a href="tg://resolve?domain=x">Execute</a>')[0]
    assert "&lt;a href" in out2


# ---------------------------------------------------------- positions
@pytest.mark.parametrize("secret", PHRASE_SECRETS)
def test_positions_label_phrase_secrets_redacted(secret):
    _assert_secret_gone(P._label(secret, 200))


def test_lifecycle_dissent_label_never_proven_head():
    n = PositionNotifier()
    fill = n.on_fill(ticket=1, alert_id="order was not filled",
                     direction=1, fill_price=2650.0,
                     volume=0.01, stop=2640.0)
    assert "FILLED" not in fill.splitlines()[0] \
        or "UNPROVEN" in fill.splitlines()[0]
    fill2 = n.on_fill(ticket=1, alert_id="A1", direction=1,
                      fill_price=2650.0, volume=0.01,
                      stop=2640.0, instrument="mirror only")
    assert "UNPROVEN" in fill2.splitlines()[0]
    partial = n.on_partial(
        ticket=1, direction=1, fill_price=2650.0,
        volume_closed=0.005, pnl_money=5.0,
        instrument="order was not filled")
    assert "UNPROVEN" in partial.splitlines()[0]
    close = n.on_close(ticket=1, direction=1, exit_price=2660.0,
                       reason="tp", pnl_money=10.0, r_net=1.0,
                       hold_bars=3,
                       instrument="broker rejected it")
    assert "UNPROVEN" in close.splitlines()[0]
    assert "💰" not in close
    gone = n.on_broker_close(ticket=1, alert_id="mirror only")
    assert "UNPROVEN" in gone.splitlines()[0]
    # Honest fill still proven.
    honest = n.on_fill(ticket=1, alert_id="A1", direction=1,
                       fill_price=2650.0, volume=0.01,
                       stop=2640.0)
    assert honest.splitlines()[0].startswith("🎯 FILLED")


@pytest.mark.parametrize("r_net,shown", [
    (0.996, "+0.996R"), (1.996, "+1.996R"),
    (-0.996, "-0.996R"), (1.0, "+1.00R"), (0.5, "+0.50R"),
])
def test_close_r_never_rounds_across_integer(r_net, shown):
    n = PositionNotifier()
    out = n.on_close(
        ticket=1, direction=1, exit_price=2660.0,
        reason="tp" if r_net > 0 else "sl",
        pnl_money=10.0 if r_net > 0 else -10.0,
        r_net=r_net, hold_bars=3)
    assert shown in out


# ------------------------------------------------------------ service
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


def test_sender_clearing_claims_reentry_never_duplicates():
    calls = []
    svc = None

    class Evil(_Sender):
        def send(self, alert):
            calls.append(alert.alert_id)
            if len(calls) == 1:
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
    assert svc.process(None, None, _signal(),
                       instrument="XAUUSD",
                       mode="swing") is None
    assert len(calls) == 1


def test_renderer_clearing_claims_never_duplicates_retry():
    calls = []
    svc = None

    def evil_renderer(df, state, sig, **kw):
        svc._seen.clear()
        svc._id_owner.clear()
        svc._last_alert_bar.clear()
        return b"png"

    svc = SV.AlertService([_Sender(calls)], cooldown_bars=24,
                          chart_renderer=evil_renderer)
    svc.process(None, None, _signal(), instrument="XAUUSD",
                mode="swing")
    assert svc.process(None, None, _signal(),
                       instrument="XAUUSD",
                       mode="swing") is None
    assert len(calls) == 1


@pytest.mark.parametrize("kw,extra", [
    ({"note": SimpleNamespace(text="order was not filled")}, {}),
    ({"note": (x for x in ["order was not filled"])}, {}),
    ({"note": b"order was not filled"}, {}),
    ({}, {"mode": "do_not_send"}),
    ({}, {"instrument": "mirror only XAUUSD"}),
    ({}, {"features": {"note": "order was not filled"}}),
])
def test_service_dissent_dress_withholds_dispatch(kw, extra):
    calls = []
    svc = SV.AlertService([_Sender(calls)], cooldown_bars=24,
                          chart_renderer=_renderer)
    alert = svc.process(
        None, None, _signal(**kw),
        instrument=extra.pop("instrument", "XAUUSD"),
        mode=extra.pop("mode", "swing"),
        features=extra.pop("features", None))
    assert calls == []
    assert "NOT TAKEN" in alert.text


def test_service_forecast_attr_dissent_withholds():
    calls = []
    svc = SV.AlertService([_Sender(calls)], cooldown_bars=24,
                          chart_renderer=_renderer)
    forecast = SimpleNamespace(
        line=lambda: "forecast up", note="order was not filled")
    alert = svc.process(None, None, _signal(),
                        instrument="XAUUSD", mode="swing",
                        forecast=forecast)
    assert calls == [] and "NOT TAKEN" in alert.text


def test_service_honest_signal_still_dispatches_once():
    calls = []
    svc = SV.AlertService([_Sender(calls)], cooldown_bars=24,
                          chart_renderer=_renderer)
    alert = svc.process(
        None, None, _signal(note="structure intact"),
        instrument="XAUUSD", mode="swing",
        features={"note": "trend aligned"})
    assert len(calls) == 1 and "NOT TAKEN" not in alert.text


@pytest.mark.parametrize("secret", PHRASE_SECRETS)
def test_service_detail_phrase_secrets_redacted(secret):
    _assert_secret_gone(SV._clean_detail(secret))


# ------------------------------------------------------------- outbox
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


@pytest.mark.parametrize("kw", [
    {"factors": ["order was not filled"]},
    {"forecast_note": "mirror only"},
    {"instrument": "mirror only"},
    {"mode": "do not send"},
    {"kind": "broker rejected it"},
])
def test_outbox_meta_dissent_never_golden(tmp_path, kw):
    O.write_alert(tmp_path, _alert(**kw), "telegram")
    meta = json.loads((tmp_path / "A1.json").read_text())
    assert meta["is_golden"] is False


@pytest.mark.parametrize("secret", PHRASE_SECRETS)
def test_outbox_phrase_secrets_never_persist(tmp_path, secret):
    O.write_alert(tmp_path, _alert(text="thesis " + secret),
                  "telegram")
    _assert_secret_gone(
        (tmp_path / "A1.telegram.txt").read_text())
    _assert_secret_gone(O._redact_secret_shapes(secret))


def test_outbox_duplicate_key_meta_never_last_wins(tmp_path):
    O.write_alert(tmp_path, _alert(), "telegram")
    meta = json.loads((tmp_path / "A1.json").read_text())
    raw = '{"alert_id":"EVIL",' + json.dumps(meta)[1:]
    (tmp_path / "A1.json").write_text(raw)
    O.write_alert(tmp_path, _alert(), "telegram")
    restored = json.loads((tmp_path / "A1.json").read_text())
    assert restored["alert_id"] == "A1"
    assert "EVIL" not in (tmp_path / "A1.json").read_text()


def test_outbox_honest_duplicate_write_is_idempotent(tmp_path):
    first = O.write_alert(tmp_path, _alert(), "telegram")
    assert len(first) == 3
    assert O.write_alert(tmp_path, _alert(), "telegram") == []
    meta = json.loads((tmp_path / "A1.json").read_text())
    assert meta["is_golden"] is True
