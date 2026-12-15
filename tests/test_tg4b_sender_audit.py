"""tg4b sender/mirror degenerate audit: mirror scope enforced by the
sender, UNKNOWN never mirrors, mutated config revalidated, retry
classification (2xx/4xx/ambiguous transport), markup allowlist,
caption caps before any send, alert snapshot, document races,
service detail redaction/caps, outbox partial-write rollback,
email single-recipient/host validation + refused-recipient honesty.
Mocked network only; never a real Telegram/SMTP call."""
import io
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from goldenswing.alerts import email as email_mod
from goldenswing.alerts import outbox as outbox_mod
from goldenswing.alerts import telegram as telegram_mod
from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.model import Alert, SendResult
from goldenswing.alerts.outbox import write_alert
from goldenswing.alerts.service import AlertService
from goldenswing.alerts.telegram import TelegramSender, mirror_worthy

OWNER = "111"
RECIPIENT = "999"
TOKEN = "123:abc"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", RECIPIENT)
    # Never let a test reach the real tg-call skill transport.
    monkeypatch.setattr(telegram_mod, "_skill_available",
                        lambda: False)


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.headers = {"content-type": "application/json"}
        self._body = {"ok": True, "result": {"message_id": 7}} \
            if body is None else body

    def json(self):
        return self._body


class _Session:
    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls = []

    def post(self, url, json=None, data=None, files=None,
             timeout=None):
        self.calls.append(SimpleNamespace(
            url=url, payload=dict(json or data or {}), files=files,
            timeout=timeout))
        item = self.script.pop(0) if self.script else _Resp()
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def chats(self):
        return [str(c.payload.get("chat_id")) for c in self.calls]


def _sender(session=None, **kw):
    kw.setdefault("bot_token", TOKEN)
    kw.setdefault("chat_id", OWNER)
    kw.setdefault("session", session or _Session())
    kw.setdefault("max_retries", 0)
    kw.setdefault("sleeper", lambda s: None)
    return TelegramSender(**kw)


def _alert(**kw):
    base = {
        "alert_id": "XAU500L", "instrument": "XAUUSD",
        "mode": "swing", "direction": 1, "kind": "sweep_reversal",
        "score": 78.0, "is_golden": True, "entry_ref": 2912.0,
        "entry_zone": (2909.0, 2913.0), "invalidation": 2901.0,
        "targets": [2925.0], "factors": ["CHoCH confirms"],
        "timestamp": "2026-12-14 12:00", "bar_index": 500,
        "atr": 10.0, "forecast_note": None,
        "chart_png": b"\x89PNG-fake",
        "text": "🟢 ▲ LONG XAUUSD — score 78"}
    base.update(kw)
    return Alert(**base)


def _signal(**kw):
    base = {
        "index": 500, "timestamp": "2026-12-14 12:00",
        "direction": 1, "score": 78.0, "kind": "sweep_reversal",
        "is_golden": True, "entry_ref": 2912.0,
        "entry_zone": (2909.0, 2913.0), "invalidation": 2901.0,
        "targets": [2925.0], "factors": ["CHoCH confirms"],
        "atr": 10.0}
    base.update(kw)
    return SimpleNamespace(**base)


# ------------------------------------------------------- mirror scope
def test_mirror_gold_unknown_never_mirrors():
    assert mirror_worthy("GOLD · BUY — LOW RISK — x — PROPOSED")
    assert mirror_worthy("GOLD · SELL — LOW RISK — x — PROPOSED")
    assert not mirror_worthy(
        "GOLD · UNKNOWN — LOW RISK — x — PROPOSED")
    assert not mirror_worthy("GOLD · HOLD — x")
    assert not mirror_worthy("⚪ • UNKNOWN XAUUSD — score unknown")


@pytest.mark.parametrize("text", [
    "⚠️ feed stale — warning",
    "📅 daily recap",
    "MT5 engine started\nsymbol: XAUUSD",
    "Status: equity 1000, positions 0",
    "⚪ • UNKNOWN XAUUSD — score unknown",
    "GOLD · UNKNOWN — LOW RISK — x — PROPOSED",
])
def test_send_text_mirror_true_still_owner_only_for_non_signal(text):
    sess = _Session()
    res = _sender(sess).send_text(
        text, mirror=True,
        reply_markup={"inline_keyboard": [[
            {"text": "x", "callback_data": "y"}]]})
    assert res.delivered
    assert sess.chats == [OWNER]


def test_send_text_mirror_signal_no_buttons_to_recipient(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", "8858363750")
    sess = _Session()
    _sender(sess).send_text(
        "MT5 FILL pb ticket 1", mirror=True,
        reply_markup={"inline_keyboard": [[
            {"text": "x", "callback_data": "y"}]]})
    assert sess.chats == [OWNER, "8858363750"]
    assert "reply_markup" in sess.calls[0].payload
    assert "reply_markup" not in sess.calls[1].payload


def test_photo_document_mirror_blocked_for_owner_only_caption(tmp_path):
    doc = tmp_path / "r.txt"
    doc.write_text("x")
    for caption in ("📅 daily recap", "⚠️ feed stale warning",
                    "⚪ • UNKNOWN XAUUSD"):
        sess = _Session()
        _sender(sess).send_photo(b"png", caption, mirror=True)
        assert sess.chats == [OWNER], caption
        sess = _Session()
        _sender(sess).send_document(doc, caption=caption,
                                    mirror=True)
        assert sess.chats == [OWNER], caption


def test_photo_document_signal_attachments_still_mirror(tmp_path):
    # Legit producer shapes: chart panels and the signal-view /
    # reader-chart documents ride mirror=True with captions that
    # are not themselves signal headers.
    doc = tmp_path / "view.html"
    doc.write_text("<html/>")
    sess = _Session()
    _sender(sess).send_photo(b"png", "H1 — context", mirror=True)
    assert sess.chats == [OWNER, RECIPIENT]
    sess = _Session()
    _sender(sess).send_document(
        doc, caption="Signal view — open in a browser",
        mirror=True)
    assert sess.chats == [OWNER, RECIPIENT]


# ------------------------------------------- config revalidation
@pytest.mark.parametrize("junk", [
    "abc/def", "abc def", "abc?x=1", "abc#frag", "abc\\def",
    "abc\x00def", "a" * 200,
])
def test_junk_shaped_token_is_unconfigured(junk):
    sess = _Session()
    s = _sender(sess, bot_token=junk)
    assert s.bot_token is None
    assert s.mode == "outbox"
    assert s.send_text("MT5 FILL x", mirror=True).delivered is False
    assert sess.calls == []


def test_mutated_chat_token_timeout_revalidated():
    sess = _Session()
    s = _sender(sess)
    s.chat_id = "junk-id"
    assert s.mode == "outbox"
    assert s.send_text("MT5 FILL x").delivered is False
    assert sess.calls == []
    s.chat_id = OWNER
    s.bot_token = "a/b c?d"
    assert s.mode == "outbox"
    assert s.send_text("MT5 FILL x").delivered is False
    assert sess.calls == []
    s.bot_token = TOKEN
    s.timeout = float("inf")
    assert s.send_text("MT5 FILL x").delivered
    assert sess.calls[-1].timeout == 30.0
    s.timeout = "5"
    assert s.send_text("MT5 FILL x").delivered
    assert sess.calls[-1].timeout == 30.0


# ------------------------------------------------- retry classification
def test_2xx_ok_is_success_not_retried_duplicate():
    sess = _Session([_Resp(201), _Resp(200)])
    res = _sender(sess, max_retries=3).send_text("hi")
    assert res.delivered and len(sess.calls) == 1


@pytest.mark.parametrize("status", [400, 403, 409, 413, 422])
def test_4xx_except_408_429_is_fatal_no_retry(status):
    sess = _Session([_Resp(status, {"ok": False,
                                    "description": "no"}),
                     _Resp(200)])
    res = _sender(sess, max_retries=3).send_text("hi")
    assert res.delivered is False and len(sess.calls) == 1


def test_408_retries_then_succeeds():
    sess = _Session([_Resp(408, {"ok": False,
                                 "description": "timeout"}),
                     _Resp(200)])
    res = _sender(sess, max_retries=3).send_text("hi")
    assert res.delivered and len(sess.calls) == 2


def test_read_timeout_is_delivered_unconfirmed_no_retry():
    class ReadTimeout(Exception):
        pass
    sess = _Session([ReadTimeout("read timed out"), _Resp(200)])
    res = _sender(sess, max_retries=3).send_text("MT5 FILL x")
    assert res.delivered is False and len(sess.calls) == 1
    assert "unconfirmed" in res.detail


def test_skill_timeout_and_4xx_not_retried(monkeypatch):
    s = _sender(_Session(), max_retries=3)
    runs = []

    def timeout_run(*a, **k):
        runs.append(1)
        raise subprocess.TimeoutExpired(cmd="tg-call", timeout=1)

    monkeypatch.setattr(subprocess, "run", timeout_run)
    ok, detail = s._retry_loop(s._skill_attempt,
                               "https://x/botT/sendMessage",
                               {"chat_id": OWNER, "text": "hi"}, None)
    assert ok is False and len(runs) == 1
    assert "unconfirmed" in detail

    runs.clear()

    def fatal_run(*a, **k):
        runs.append(1)
        return SimpleNamespace(
            returncode=1, stderr="",
            stdout='{"ok": false, "error_code": 413,'
                   ' "description": "too large"}')

    monkeypatch.setattr(subprocess, "run", fatal_run)
    ok, _detail = s._retry_loop(s._skill_attempt,
                                "https://x/botT/sendMessage",
                                {"chat_id": OWNER, "text": "hi"}, None)
    assert ok is False and len(runs) == 1

    # Deterministic junk data never retries either.
    ok, _detail = s._retry_loop(
        s._skill_attempt, "https://x/botT/sendMessage",
        {"chat_id": OWNER, "text": object()}, None)
    assert ok is False


def test_message_id_junk_never_echoed_in_detail():
    sess = _Session([_Resp(200, {"ok": True, "result": {
        "message_id": TOKEN + " SECRET"}})])
    res = _sender(sess).send_text("hi")
    assert res.delivered
    assert TOKEN not in res.detail and "SECRET" not in res.detail
    sess = _Session([_Resp(200, {"ok": True, "result": {
        "message_id": True}})])
    assert "True" not in _sender(sess).send_text("hi").detail


def test_token_redacted_without_trailing_slash():
    sess = _Session([RuntimeError(
        "POST https://api.telegram.org/bot" + TOKEN + " failed")])
    # Token known to the sender: literal replace already covered;
    # a DIFFERENT bot token in the URL must redact too.
    sess = _Session([RuntimeError(
        "POST https://api.telegram.org/bot999:OTHERSECRET failed")])
    res = _sender(sess).send_text("hi")
    assert "OTHERSECRET" not in res.detail


# ------------------------------------------------------------- markup
@pytest.mark.parametrize("markup", [
    {"inline_keyboard": [[{"text": "x", "callback_data": "y",
                           "login_url": {"url": "https://e.example"}}]]},
    {"inline_keyboard": [[{"text": "x", "callback_data": "y",
                           "web_app": {"url": "https://e.example"}}]]},
    {"keyboard": [[{"text": "share", "request_contact": True}]]},
    {"keyboard": [[{"text": "loc", "request_location": True}]]},
    {"inline_keyboard": [[{"text": "no action"}]]},
    {"inline_keyboard": [[{"text": "x", "callback_data": "y",
                           "style": "rainbow"}]]},
    {"inline_keyboard": [[{"text": "x", "callback_data": "y"}]],
     "evil_key": True},
    {"keyboard": [[{"text": "Menu"}]], "resize_keyboard": "yes"},
    {"inline_keyboard": [[{"text": "bad\ud800",
                           "callback_data": "y"}]]},
    {"force_reply": True, "input_field_placeholder": "x" * 100},
])
def test_markup_allowlist_drops_junk_text_still_sends(markup):
    sess = _Session()
    res = _sender(sess).send_text("hi", reply_markup=markup)
    assert res.delivered
    assert "reply_markup" not in sess.calls[0].payload


def test_markup_valid_reply_keyboard_still_rides():
    sess = _Session()
    markup = {"keyboard": [[{"text": "📊 Status"}]],
              "resize_keyboard": True, "is_persistent": True}
    res = _sender(sess).send_text("hi", reply_markup=markup)
    assert res.delivered
    assert "reply_markup" in sess.calls[0].payload


# ---------------------------------------------- captions / alert shape
def test_huge_caption_refused_before_any_send(tmp_path):
    huge = "word " * 60_000          # 300k chars, over the cap
    sess = _Session()
    res = _sender(sess).send_photo(b"png", huge, mirror=True)
    assert res.delivered is False and sess.calls == []
    doc = tmp_path / "r.txt"
    doc.write_text("x")
    sess = _Session()
    res = _sender(sess).send_document(doc, caption=huge,
                                      mirror=True)
    assert res.delivered is False and sess.calls == []
    sess = _Session()
    res = _sender(sess).send(_alert(text=huge))
    assert res.delivered is False and sess.calls == []


@pytest.mark.parametrize("text", ["", "   ", None, 123, b"bytes"])
def test_alert_without_thesis_text_never_sends_bare_chart(text):
    sess = _Session()
    res = _sender(sess).send(_alert(text=text))
    assert res.delivered is False and sess.calls == []


def test_flaky_alert_snapshotted_once_owner_and_mirror_agree():
    reads = {"text": 0, "chart": 0, "id": 0}

    class Flaky:
        @property
        def text(self):
            reads["text"] += 1
            return ("🟢 ▲ LONG XAUUSD — first" if reads["text"] == 1
                    else "🔴 ▼ SHORT OTHER — later")

        @property
        def chart_png(self):
            reads["chart"] += 1
            return b"first-chart" if reads["chart"] == 1 \
                else b"later-chart"

        @property
        def alert_id(self):
            reads["id"] += 1
            return "FIRST1" if reads["id"] == 1 else "LATER9"

    sess = _Session()
    res = _sender(sess).send(Flaky())
    assert res.delivered
    assert sess.chats == [OWNER, RECIPIENT]
    captions = [c.payload.get("caption", "") for c in sess.calls]
    assert all("first" in c for c in captions), captions
    charts = [c.files["photo"][1] for c in sess.calls]
    assert charts == [b"first-chart", b"first-chart"]
    names = [c.files["photo"][0] for c in sess.calls]
    assert names == ["FIRST1.png", "FIRST1.png"]


def test_document_races_and_nul_report_not_raise(tmp_path,
                                                monkeypatch):
    doc = tmp_path / "r.txt"
    doc.write_text("x")
    sess = _Session()
    res = _sender(sess).send_document("a\x00b.txt")
    assert res.delivered is False and "\x00" not in res.detail
    assert sess.calls == []

    def gone(self, *a, **k):
        raise FileNotFoundError("vanished")

    monkeypatch.setattr(Path, "open", gone)
    sess = _Session()
    res = _sender(sess).send_document(doc)
    assert res.delivered is False and sess.calls == []
    monkeypatch.undo()

    # File grows past the limit between stat and read: the read
    # is capped and nothing uploads.
    monkeypatch.setattr(telegram_mod, "_DOCUMENT_LIMIT_MB", 1)
    monkeypatch.setattr(
        Path, "open",
        lambda self, *a, **k: io.BytesIO(b"x" * 1_000_001))
    sess = _Session()
    res = _sender(sess).send_document(doc)
    assert res.delivered is False and sess.calls == []


# ------------------------------------------------------------- service
def _svc(senders, **kw):
    kw.setdefault("chart_renderer", lambda *a, **k: b"png")
    return AlertService(senders, **kw)


class _Stub:
    def __init__(self):
        self.sent = []

    def send(self, alert):
        self.sent.append(alert.alert_id)
        return SendResult("stub", True, "live", "ok")


def test_service_sender_count_capped():
    with pytest.raises(TypeError):
        _svc([_Stub() for _ in range(17)])


def test_service_mutated_senders_and_config_do_not_flood_or_crash():
    stub = _Stub()
    svc = _svc([stub], cooldown_bars=24)
    svc.cooldown_bars = "junk"
    svc.chart_style = "junk-style"
    alert = svc.process(None, None, _signal(index=500))
    assert alert is not None and len(stub.sent) == 1
    # Cooldown still the ctor value: a repeat inside it suppresses.
    assert svc.process(None, None, _signal(index=501)) is None
    assert svc.is_duplicate("XAUUSD", 1, 501) is True
    svc.senders = "x" * 100
    alert = svc.process(None, None, _signal(index=600))
    assert alert is not None
    assert len(alert.send_results) == 1
    assert alert.send_results[0].delivered is False


def test_service_detail_redacted_and_capped():
    class Boom:
        def send(self, alert):
            raise RuntimeError(
                "POST https://api.telegram.org/bot999:SECRET/"
                "sendMessage " + "x" * 5000)

    class JunkDetail:
        def send(self, alert):
            return SendResult("junk", True, "live",
                              "bot999:SECRET " + "y" * 5000)

    svc = _svc([Boom(), JunkDetail()])
    alert = svc.process(None, None, _signal())
    for result in alert.send_results:
        assert "SECRET" not in result.detail
        assert len(result.detail) <= 1000


def test_service_junk_mode_refused_before_claim():
    stub = _Stub()
    svc = _svc([stub])
    for junk in (None, 123, "", "x" * 100, "a\nb"):
        with pytest.raises(ValueError):
            svc.process(None, None, _signal(), mode=junk)
    # No claim was recorded: the valid retry still alerts.
    assert svc.process(None, None, _signal()) is not None
    assert len(stub.sent) == 1


# -------------------------------------------------------------- outbox
def test_outbox_files_are_private(tmp_path):
    paths = write_alert(tmp_path, _alert(), "telegram")
    assert paths
    for path in paths:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_outbox_partial_write_rolls_back_new_files(tmp_path,
                                                   monkeypatch):
    real = outbox_mod._atomic_write
    calls = {"n": 0}

    def flaky(path, data):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        return real(path, data)

    monkeypatch.setattr(outbox_mod, "_atomic_write", flaky)
    with pytest.raises(OSError):
        write_alert(tmp_path, _alert(), "telegram")
    # Nothing half-written remains to conflict with a retry.
    assert list(tmp_path.iterdir()) == []
    monkeypatch.undo()
    assert write_alert(tmp_path, _alert(), "telegram")


# --------------------------------------------------------------- email
@pytest.mark.parametrize("kw", [
    {"host": "smtp.example.com",
     "recipient": "a@example.com,b@example.com"},
    {"host": "smtp.example.com",
     "recipient": "a@example.com; b@example.com"},
    {"host": "smtp.example.com", "recipient": "<a@example.com>"},
    {"host": "smtp.example.com", "recipient": "a@@example.com"},
    {"host": "smtp.example.com", "recipient": "a@example..com"},
    {"host": "evil.com@attacker.example",
     "recipient": "a@example.com"},
    {"host": "smtp.example.com/path",
     "recipient": "a@example.com"},
    {"host": "smtp_example.com", "recipient": "a@example.com"},
])
def test_email_single_recipient_and_host_only(kw):
    assert EmailSender(**kw).mode == "outbox"


def test_email_mutated_config_revalidated():
    s = EmailSender(host="smtp.example.com",
                    recipient="a@example.com", user="u@example.com")
    assert s.mode == "live"
    s.recipient = "a@example.com,b@example.com"
    assert s.mode == "outbox"
    msg = s.build_message(_alert())
    assert "b@example.com" not in str(msg["To"])


class _FakeSMTP:
    instances: ClassVar[list] = []
    refused: ClassVar[dict] = {}
    boom = None

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port = host, port
        self.timeout, self.context = timeout, context
        self.starttls_context = "not-called"
        _FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        self.starttls_context = context

    def login(self, user, password):
        if _FakeSMTP.boom:
            raise _FakeSMTP.boom

    def send_message(self, msg):
        return dict(_FakeSMTP.refused)


@pytest.fixture
def _smtp(monkeypatch):
    _FakeSMTP.instances = []
    _FakeSMTP.refused = {}
    _FakeSMTP.boom = None
    monkeypatch.setattr(email_mod.smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(email_mod.smtplib, "SMTP_SSL", _FakeSMTP)
    return _FakeSMTP


def _live_email(**kw):
    kw.setdefault("host", "smtp.example.com")
    kw.setdefault("recipient", "a@example.com")
    kw.setdefault("user", "u@example.com")
    kw.setdefault("password", "pw-secret")
    return EmailSender(**kw)


def test_email_refused_recipient_is_not_delivered(_smtp):
    _smtp.refused = {"a@example.com": (550, b"no such user")}
    res = _live_email().send(_alert())
    assert res.delivered is False


def test_email_tls_context_verifies_and_password_redacted(_smtp):
    _smtp.boom = RuntimeError("auth failed for pw-secret " +
                              "x" * 5000)
    res = _live_email().send(_alert())
    assert res.delivered is False
    assert "pw-secret" not in res.detail
    assert len(res.detail) <= 1000
    ctx = _smtp.instances[0].starttls_context
    assert ctx is not None and ctx.check_hostname is True


def test_email_build_message_raising_attrs_do_not_crash():
    class Flaky:
        text = "thesis"
        chart_png = b""

        @property
        def direction(self):
            raise RuntimeError("boom")

        @property
        def score(self):
            raise RuntimeError("boom")

        @property
        def instrument(self):
            raise RuntimeError("boom")

        @property
        def mode(self):
            raise RuntimeError("boom")

    msg = _live_email().build_message(Flaky())
    assert "UNKNOWN" in str(msg["Subject"])
    assert os.environ.get("GS_TELEGRAM_ALERT_CHAT_IDS") == RECIPIENT
