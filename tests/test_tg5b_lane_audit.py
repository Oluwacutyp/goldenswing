"""tg5b degenerate audit: telegram AUTHORITY / commands / callbacks.

Failing-first shapes found on main e77168a:
- legacy chat-only gate passed on a junk/missing sender (any
  unparseable ``from.id`` canonicalized to None, and None was
  accepted as "the owner by chat");
- ``/cmd@@BotName`` executed (the suffix normalizer strips one
  leading ``@``, so a double-@ spelling Telegram never sends
  matched the configured username);
- ``reply_chat_for_command`` raised on an unhashable command
  name and passed junk chat ids through uncanonicalized;
- confirm/cancel token verbs raised on junk token/staging
  shapes, unknown staged actions minted live tokens, and the
  duplicate-staging dedupe conflated ``False``/``0`` and
  ``{"a": True}``/``{"a": 1}`` (bool/int equality).

Plus the composed rehearsal: stranger / mirror recipient /
group attempts at sensitive commands get silence, the
recipient's literal DM ``/start`` gets the welcome only, and
the owner's sensitive group reply routes to his DM.
Mocked handlers only — no real Telegram, no orders.
"""
import pytest

from goldenswing.alerts.commands import (
    CommandContext,
    CommandResult,
    CommandRouter,
    is_owner_callback,
    reply_chat_for_command,
)
from goldenswing.execution.mt5_runner import MT5Runner

OWNER = 111
GROUP = -100123
RECIPIENT = 8858363750
STRANGER = 999


def _reg(calls):
    def handler(name):
        def run(ctx, args):
            calls.append(name)
            return CommandResult(text=f"{name} SECRET")
        return run
    return {name: ("d", handler(name)) for name in
            ("/status", "/pause", "/help", "/start", "/menu")}


def _upd(text, chat=OWNER, sender=OWNER, ctype="private",
         key="message", **msg_kw):
    msg = {"message_id": 1, "date": 1, "text": text,
           "chat": {"id": chat, "type": ctype}}
    if sender is not Ellipsis:
        msg["from"] = {"id": sender, "is_bot": False}
    msg.update(msg_kw)
    return {key: msg}


# ------------------------------------------------ legacy gate on junk
@pytest.mark.parametrize("sender", [
    Ellipsis,          # no from at all
    None, True, 111.0, "١١١", "111_0", 10 ** 30, [], {},
    STRANGER, RECIPIENT, GROUP,
])
def test_legacy_chat_only_gate_refuses_junk_or_missing_sender(sender):
    calls = []
    router = CommandRouter(owner_chat_id=OWNER, registry=_reg(calls))
    res, chat = router.dispatch(
        _upd("/pause", sender=sender), CommandContext())
    assert (res, chat) == (None, None)
    assert calls == []


@pytest.mark.parametrize("from_shape", [
    "junk", 111, [], {"id": None}, {"is_bot": False},
])
def test_legacy_chat_only_gate_refuses_junk_from_shape(from_shape):
    calls = []
    router = CommandRouter(owner_chat_id=OWNER, registry=_reg(calls))
    upd = _upd("/status")
    upd["message"]["from"] = from_shape
    res, chat = router.dispatch(upd, CommandContext())
    assert (res, chat) == (None, None)
    assert calls == []


def test_legacy_chat_only_gate_still_admits_exact_owner():
    calls = []
    router = CommandRouter(owner_chat_id=OWNER, registry=_reg(calls))
    for sender in (OWNER, "111", " 111 ", "+111", "0111"):
        res, chat = router.dispatch(
            _upd("/status", sender=sender), CommandContext())
        assert res is not None and chat == str(OWNER), sender
    assert calls == ["/status"] * 5


# --------------------------------------------------- suffixed commands
@pytest.mark.parametrize("text,runs", [
    ("/status@GoldenSwingBot", True),
    ("/status@goldenswingbot", True),
    ("/status@@GoldenSwingBot", False),
    ("/status@@@GoldenSwingBot", False),
    ("/status@OtherBot", False),
    ("/status@", False),
])
def test_suffixed_command_double_at_never_runs(text, runs):
    calls = []
    router = CommandRouter(
        owner_chat_id=GROUP, owner_user_id=OWNER,
        registry=_reg(calls), bot_username="GoldenSwingBot")
    res, _chat = router.dispatch(
        _upd(text, chat=GROUP, ctype="supergroup"),
        CommandContext())
    assert (res is not None) is runs
    assert calls == (["/status"] if runs else [])


def test_ack_resolver_mirrors_double_at_refusal():
    router = CommandRouter(
        owner_chat_id=GROUP, owner_user_id=OWNER,
        registry=_reg([]), bot_username="GoldenSwingBot")
    runner = MT5Runner.__new__(MT5Runner)
    upd = _upd("/pause@@GoldenSwingBot", chat=GROUP,
               ctype="supergroup")
    assert runner._resolve_command_line(upd, router) is None
    upd = _upd("/pause@GoldenSwingBot", chat=GROUP,
               ctype="supergroup")
    assert runner._resolve_command_line(upd, router) == "/pause"


# ------------------------------------------------------ reply routing
def test_reply_chat_for_command_total_on_junk():
    # Unhashable / junk names are not public: owner DM.
    assert reply_chat_for_command(["/help"], GROUP, OWNER) == str(OWNER)
    assert reply_chat_for_command(None, GROUP, OWNER) == str(OWNER)
    assert reply_chat_for_command("/HELP", GROUP, OWNER) == str(OWNER)
    # Public navigation stays in the asking chat, canonicalized.
    assert reply_chat_for_command("/help", GROUP, OWNER) == str(GROUP)
    assert reply_chat_for_command("/menu", str(GROUP), OWNER) \
        == str(GROUP)
    # A junk asking chat never receives anything: owner DM when
    # known, else nowhere (None), never the junk value itself.
    assert reply_chat_for_command("/help", ["x"], OWNER) == str(OWNER)
    assert reply_chat_for_command("/status", ["x"], GROUP) is None
    assert reply_chat_for_command("/help", True, GROUP) is None


# ----------------------------------------------------- confirm tokens
def _bare_runner():
    runner = MT5Runner.__new__(MT5Runner)
    runner._confirm_tokens = {}
    runner.pause_engine = lambda: "paused ok"
    return runner


@pytest.mark.parametrize("junk", [["x"], {"x": 1}, None, 123, b"abc"])
def test_confirm_cancel_junk_token_never_raises_or_consumes(junk):
    runner = _bare_runner()
    token = runner.request_confirm("pause")
    ok, _text = runner.confirm_pending(junk)
    assert ok is False
    assert runner.cancel_confirm(junk) \
        == "nothing to cancel (confirmation already expired)"
    # The live staging survived both junk taps.
    ok, text = runner.confirm_pending(token)
    assert (ok, text) == (True, "paused ok")
    # Replay of the consumed token acts on nothing.
    ok, _text = runner.confirm_pending(token)
    assert ok is False


@pytest.mark.parametrize("staged", [
    "junk", {}, {"arg": None}, {"action": None},
    {"action": ["pause"]}, None,
])
def test_confirm_junk_staging_shape_never_raises(staged):
    runner = _bare_runner()
    runner._confirm_tokens = {"deadbeefcafe": staged}
    ok, text = runner.confirm_pending("deadbeefcafe")
    assert ok is False
    assert "not acted" in text or "expired" in text


def test_request_confirm_refuses_unknown_action():
    runner = _bare_runner()
    for action in ("PAUSE", "explode", "", None, 123, ["pause"]):
        with pytest.raises(ValueError):
            runner.request_confirm(action)
    assert runner._confirm_tokens == {}


def test_request_confirm_dedupe_is_type_strict():
    runner = _bare_runner()
    first = runner.request_confirm("set", {"a": 1})
    assert runner.request_confirm("set", {"a": 1}) == first
    # bool/int equality must not reuse a different staging.
    assert runner.request_confirm("set", {"a": True}) != first
    pause = runner.request_confirm("pause", 0)
    assert runner.request_confirm("pause", False) != pause


# ------------------------------------------------ composed rehearsal
def test_stranger_recipient_group_sensitive_attempts_silence(
        monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_ALERT_CHAT_IDS", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_BOT_USERNAME", "GoldenSwingBot")
    calls = []
    router = CommandRouter(
        owner_chat_id=GROUP, owner_user_id=OWNER,
        registry=_reg(calls),
        aliases={"status": "/status", "pause": "/pause"})
    attempts = []
    for who in (RECIPIENT, STRANGER):
        for chat, ctype in ((who, "private"), (GROUP, "supergroup")):
            for text in ("/status", "/STATUS", "/pause",
                         "/status@GoldenSwingBot", "/help", "/menu",
                         "status", "pause"):
                attempts.append(_upd(text, chat=chat, sender=who,
                                     ctype=ctype))
    # Edited / channel shapes from the owner himself: a mutating
    # edit and any channel post never execute.
    attempts.append(_upd("/pause", key="edited_message"))
    attempts.append(_upd("/pause", key="channel_post"))
    attempts.append(_upd("/status", key="edited_channel_post"))
    for upd in attempts:
        res, chat = router.dispatch(upd, CommandContext())
        assert (res, chat) == (None, None), upd
    assert calls == []
    # The one recipient exception: literal /start in his own DM.
    res, chat = router.dispatch(
        _upd("/start", chat=RECIPIENT, sender=RECIPIENT),
        CommandContext())
    assert res is not None and "receive-only" in res.text
    assert chat == str(RECIPIENT)
    assert calls == []
    # Owner in the group: sensitive reply to his DM, public
    # navigation in the asking chat.
    res, chat = router.dispatch(
        _upd("/status", chat=GROUP, ctype="supergroup"),
        CommandContext())
    assert res is not None and chat == str(OWNER)
    res, chat = router.dispatch(
        _upd("/help", chat=GROUP, ctype="supergroup"),
        CommandContext())
    assert res is not None and chat == str(GROUP)


def test_recipient_callback_never_consumes_confirm_token():
    runner = _bare_runner()
    token = runner.request_confirm("pause")
    for who in (RECIPIENT, STRANGER):
        upd = {"callback_query": {
            "id": "q1", "from": {"id": who, "is_bot": False},
            "message": {"message_id": 5,
                        "chat": {"id": GROUP, "type": "supergroup"}},
            "data": f"mt5:confirm:{token}"}}
        assert is_owner_callback(upd, GROUP, OWNER) is False
    # Token intact for the owner's own tap.
    ok, text = runner.confirm_pending(token)
    assert (ok, text) == (True, "paused ok")
