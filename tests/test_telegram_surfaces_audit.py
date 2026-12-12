"""Telegram surfaces audit (2026-12-12): simulated updates.

Defects pinned failing-first:
1. Mirror fan-out mutated ``sender.chat_id`` — a concurrent owner
   command reply during fan-out could land in the alert
   recipient's chat (and vice versa).
2. First-poll stale drain judged a callback tap by the MESSAGE
   date — a fresh tap on an old status message during a restart
   was drained unanswered.
3. Edited commands (owner fixes a typo) were ignored silently.
"""
import threading
from typing import ClassVar

from goldenswing.alerts.commands import CommandContext, CommandRouter
from goldenswing.alerts.telegram import TelegramSender


class _Resp:
    status_code = 200
    headers: ClassVar[dict] = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _BlockingSession:
    """Blocks the recipient copy until the owner reply is sent."""

    def __init__(self):
        self.calls = []
        self.recipient_entered = threading.Event()
        self.release = threading.Event()

    def post(self, url, json=None, data=None, files=None, timeout=None):
        payload = json or data or {}
        self.calls.append((payload.get("chat_id"),
                           payload.get("text", "")))
        if str(payload.get("chat_id")) == "8858363750":
            self.recipient_entered.set()
            self.release.wait(timeout=5)
        return _Resp()


def test_fan_out_never_cross_delivers_owner_reply(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", "8858363750")
    session = _BlockingSession()
    sender = TelegramSender(bot_token="t", chat_id="111",
                            session=session, sleeper=lambda s: None)
    t = threading.Thread(
        target=lambda: sender.send_text("MT5 FILL gold", mirror=True))
    t.start()
    assert session.recipient_entered.wait(timeout=5)
    # Owner command reply while the recipient copy is in flight.
    sender.send_text("status owner-only")
    session.release.set()
    t.join(timeout=5)
    by_text = {}
    for chat, text in session.calls:
        by_text.setdefault(text, []).append(str(chat))
    owner_chats = [c for txt, chats in by_text.items()
                   if "status" in txt for c in chats]
    assert owner_chats == ["111"], session.calls


def test_callback_tap_on_old_message_is_not_stale():
    from goldenswing.execution.mt5_runner import MT5Runner
    runner = object.__new__(MT5Runner)
    runner._tg_process_started_ts = 1_000_000.0
    upd = {"update_id": 5,
           "callback_query": {
               "id": "q1", "from": {"id": 111}, "data": "mt5:refresh",
               "message": {"message_id": 9, "date": 10,
                           "chat": {"id": 111}}}}
    assert runner._tg_update_is_stale(upd) is False
    # A pre-ownership message command still drains.
    msg = {"update_id": 6,
           "message": {"message_id": 9, "date": 10,
                       "chat": {"id": 111}, "text": "/status"}}
    assert runner._tg_update_is_stale(msg) is True


def test_edited_command_dispatches():
    registry = {"/status": ("s", lambda ctx, args: _result())}
    router = CommandRouter(owner_chat_id="111", registry=registry,
                           owner_user_id="111")
    upd = {"update_id": 7,
           "edited_message": {"message_id": 3, "date": 10,
                              "edit_date": 20,
                              "from": {"id": 111},
                              "chat": {"id": 111, "type": "private"},
                              "text": "/status"}}
    result, chat_id = router.dispatch(upd, CommandContext())
    assert result is not None and result.text == "ok"
    assert chat_id == "111"


def _result():
    from goldenswing.alerts.commands import CommandResult
    return CommandResult(text="ok")
