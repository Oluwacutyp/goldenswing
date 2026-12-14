"""tg2 lane audit: group chat-only gate + mirror recipient dedupe.

Defects (probed on main 13085d3):
- CommandRouter with a GROUP owner chat id and no owner user id
  answered ANY group member — mirror recipient 8858363750 got
  /status answered and a stranger's /pause dispatched.  A group id
  names a room, not the owner.
- GS_TELEGRAM_ALERT_CHAT_IDS with a repeated id mirrored every
  signal to that recipient once per spelling.
"""
from goldenswing.alerts.commands import CommandContext, CommandRouter, is_owner_callback
from goldenswing.alerts.telegram import TelegramSender, mirror_worthy

GROUP = "-1004381594376"
RECIPIENT = 8858363750
OWNER = 111222333


def _msg(text, chat_id, from_id):
    return {"message": {"text": text, "chat": {"id": chat_id},
                        "from": {"id": from_id}}}


def test_recipient_in_group_no_authority_without_owner_user_id():
    router = CommandRouter(owner_chat_id=GROUP, owner_user_id=None)
    for text in ("/status", "/pause", "/help"):
        res, chat = router.dispatch(
            _msg(text, int(GROUP), RECIPIENT), CommandContext())
        assert res is None and chat is None, text


def test_stranger_in_group_no_authority_without_owner_user_id():
    router = CommandRouter(owner_chat_id=GROUP, owner_user_id=None)
    res, _ = router.dispatch(
        _msg("/pause", int(GROUP), 424242), CommandContext())
    assert res is None


def test_recipient_start_welcomed_only_in_own_dm():
    # tg3: the welcome is DM-only — a recipient /start in a
    # group must not make the bot announce itself to the room.
    router = CommandRouter(owner_chat_id=GROUP, owner_user_id=None)
    res, chat = router.dispatch(
        _msg("/start", int(GROUP), RECIPIENT), CommandContext())
    assert res is None and chat is None
    res, chat = router.dispatch(
        _msg("/start", RECIPIENT, RECIPIENT), CommandContext())
    assert res is not None and "receive-only" in res.text
    assert chat == str(RECIPIENT)


def test_owner_dm_chat_only_still_answers():
    router = CommandRouter(owner_chat_id=str(OWNER),
                           owner_user_id=None)
    res, chat = router.dispatch(
        _msg("/help", OWNER, OWNER), CommandContext())
    assert res is not None and chat == str(OWNER)


def test_dm_junk_sender_refused_chat_only():
    router = CommandRouter(owner_chat_id=str(OWNER),
                           owner_user_id=None)
    res, _ = router.dispatch(
        _msg("/help", OWNER, RECIPIENT), CommandContext())
    assert res is None


def test_owner_user_id_still_commands_from_group():
    router = CommandRouter(owner_chat_id=GROUP,
                           owner_user_id=str(OWNER))
    res, _ = router.dispatch(
        _msg("/help", int(GROUP), OWNER), CommandContext())
    assert res is not None
    res, _ = router.dispatch(
        _msg("/help", int(GROUP), RECIPIENT), CommandContext())
    assert res is None


def test_recipient_callback_refused_group_mode():
    upd = {"callback_query": {
        "id": "1", "from": {"id": RECIPIENT},
        "data": "mt5:pause",
        "message": {"chat": {"id": int(GROUP)}, "message_id": 5}}}
    assert is_owner_callback(upd, GROUP, None) is False
    assert is_owner_callback(upd, GROUP, str(OWNER)) is False


def test_duplicate_recipient_ids_mirror_once(monkeypatch):
    monkeypatch.setenv(
        "GS_TELEGRAM_ALERT_CHAT_IDS",
        "8858363750,8858363750, 8858363750 ,+8858363750")
    sender = TelegramSender(bot_token="x", chat_id=str(OWNER))
    assert sender.extra_chat_ids == ["8858363750"]


def test_owner_id_in_recipient_list_not_mirrored(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS",
                       f"{OWNER},8858363750")
    sender = TelegramSender(bot_token="x", chat_id=str(OWNER))
    assert sender.extra_chat_ids == ["8858363750"]


def test_mirror_scope_pins():
    assert mirror_worthy("✅ TAKE — ob LONG") is True
    assert mirror_worthy("MT5 FILL ticket 1") is True
    assert mirror_worthy("MT5 CLOSE ticket 1") is True
    assert mirror_worthy("📊 MT5 ENGINE STATUS") is False
    assert mirror_worthy("⚠️ feed stale") is False
    assert mirror_worthy("📅 daily recap", has_chart=True) is False
    assert mirror_worthy("MT5 FILLER junk") is False
