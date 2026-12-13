"""Telegram surfaces lane audit: reply routing, mirror scope,
callback photo results, edited-command ack, button colour."""
import time
from typing import ClassVar

from goldenswing.alerts.commands import CommandContext, CommandResult, CommandRouter
from goldenswing.alerts.telegram import TelegramSender, mirror_worthy


class _Resp:
    status_code = 200
    headers: ClassVar[dict] = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _Session:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, data=None, files=None, timeout=None):
        self.calls.append((url, json or data or {}))
        return _Resp()


def test_mirror_scope_is_content_not_chart_presence():
    # A chart must not turn an owner-only recap/warning into a
    # recipient copy (daily recap rides chart_png).
    assert mirror_worthy("📅 daily recap", has_chart=True) is False
    assert mirror_worthy("⚠️ feed stale", has_chart=True) is False
    # A signal whose chart build failed still mirrors.
    assert mirror_worthy("✅ TAKE — ob LONG") is True
    # Trade lifecycle beyond fill/close/layer/pending/breakeven.
    for text in ("MT5 PARTIAL pb ticket 1", "MT5 PROFIT LOCK pb",
                 "MT5 PANIC CLOSE pb", "MT5 SCALP CAP pb",
                 "MT5 LAYER STOP pb", "MT5 DESK loss desk_x ticket 1"):
        assert mirror_worthy(text) is True, text


def test_sender_chat_id_override_targets_one_chat(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", "8858363750")
    session = _Session()
    sender = TelegramSender(bot_token="x", chat_id="111",
                            session=session, sleeper=lambda s: None)
    sender.send_text("welcome", chat_id="8858363750")
    chats = [str(p.get("chat_id")) for _u, p in session.calls]
    assert chats == ["8858363750"]


class _Journal:
    def log_note(self, *_a):
        pass


class _FakeSender:
    mode = "live"

    def __init__(self):
        self.texts = []

    def send_text(self, text, silent=False, reply_markup=None,
                  chat_id=None):
        self.texts.append((text, chat_id))
        from goldenswing.alerts.model import SendResult
        return SendResult("telegram", True, "live", "ok")


def _runner(sender):
    from goldenswing.execution.mt5_runner import MT5Runner
    runner = object.__new__(MT5Runner)
    runner.journal = _Journal()
    runner.senders = [sender]
    runner._command_latency = None
    return runner


def test_recipient_start_welcome_lands_in_recipient_chat(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", "8858363750")
    sender = _FakeSender()
    runner = _runner(sender)
    router = CommandRouter(owner_chat_id="111", registry={},
                           owner_user_id="111")
    upd = {"update_id": 1, "message": {
        "message_id": 1, "date": 1, "text": "/start",
        "from": {"id": 8858363750},
        "chat": {"id": 8858363750, "type": "private"}}}
    runner._dispatch_command_with_ack(upd, CommandContext(), router)
    assert sender.texts, "welcome never sent"
    text, chat_id = sender.texts[0]
    assert "receive-only" in text
    assert str(chat_id) == "8858363750"


def test_callback_cmd_photo_result_is_sent_not_edited_empty(monkeypatch):
    sender = _FakeSender()
    runner = _runner(sender)
    sent = []
    runner._reply_command = lambda result, command=None, chat_id=None: \
        sent.append((result, command, chat_id))
    runner._tg_api = lambda method, payload: {"ok": True}
    runner._get_command_router = lambda: CommandRouter(
        owner_chat_id="111", registry={}, owner_user_id="111")
    runner._command_context = lambda: CommandContext()
    monkeypatch.setitem(
        __import__("goldenswing.execution.mt5_commands",
                   fromlist=["MT5_COMMANDS"]).MT5_COMMANDS,
        "/desk", ("desk", lambda ctx, args: CommandResult(
            photo=b"png", caption="desk card")))
    upd = {"update_id": 2, "callback_query": {
        "id": "q", "from": {"id": 111}, "data": "mt5:cmd:/desk",
        "message": {"message_id": 9, "chat": {"id": 111}}}}
    runner._handle_callback_query(upd, {})
    assert sent and sent[0][0].photo == b"png"
    assert str(sent[0][2]) == "111"


def test_edited_slow_command_still_gets_ack():
    sender = _FakeSender()
    runner = _runner(sender)
    runner._command_ack_after_s = 0.05
    api = []
    runner._tg_api = lambda method, payload: api.append(
        (method, payload)) or {"ok": True}

    def slow(ctx, args):
        time.sleep(0.3)
        return CommandResult(text="done")

    router = CommandRouter(
        owner_chat_id="111", owner_user_id="111",
        registry={"/status": ("s", slow)})
    upd = {"update_id": 3, "edited_message": {
        "message_id": 1, "date": 1, "edit_date": 2, "text": "/status",
        "from": {"id": 111}, "chat": {"id": 111, "type": "private"}}}
    runner._dispatch_command_with_ack(upd, CommandContext(), router)
    assert api and api[0][0] == "sendMessage"
    assert str(api[0][1]["chat_id"]) == "111"
    # Let the worker finish so it cannot leak into other tests.
    for _ in range(50):
        if sender.texts:
            break
        time.sleep(0.05)


def test_semantic_buttons_carry_platform_colour():
    from goldenswing.execution.mt5_commands import (
        mt5_confirm_keyboard,
        mt5_control_keyboard,
    )
    confirm = mt5_confirm_keyboard("tok")["inline_keyboard"][0]
    styles = {b["text"]: b.get("style") for b in confirm}
    assert any(v == "success" for v in styles.values())
    assert any(v == "danger" for v in styles.values())
    control = [b for row in mt5_control_keyboard()["inline_keyboard"]
               for b in row]
    by_data = {b["callback_data"]: b.get("style") for b in control}
    assert by_data["mt5:resume"] == "success"
    assert by_data["mt5:cancel_pending"] == "danger"
    assert by_data["mt5:pause"] == "danger"
