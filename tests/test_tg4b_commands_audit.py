"""tg4b degenerate audit: commands/callbacks authority, routing,
replay, argument parsing and error-dump redaction.

Mocked executor/transport only — no real Telegram, no orders.
"""
import threading
import time
from types import SimpleNamespace

import pytest

from goldenswing.alerts.callbacks import CallbackResult
from goldenswing.alerts.commands import CommandContext, CommandResult, CommandRouter
from goldenswing.execution import mt5_commands as M
from goldenswing.execution.mt5_commands import (
    MT5_COMMANDS,
    mt5_command,
    mt5_router,
    parse_mt5_callback,
)
from goldenswing.execution.mt5_config import parse_set
from goldenswing.execution.mt5_runner import MT5Runner

OWNER = 111
GROUP = -100123
RECIPIENT = 8858363750
FAKE_TOKEN = "123456789:AAEfakefakefakefakefakefakefake12"


def _upd(text, chat=OWNER, sender=OWNER, edited=False, **kw):
    msg = {"message_id": 1, "date": 1, "text": text,
           "from": {"id": sender}, "chat": {"id": chat}}
    msg.update(kw)
    return {"edited_message" if edited else "message": msg}


def _cb(data, chat=GROUP, sender=OWNER, message_id=5):
    return {"update_id": 1, "callback_query": {
        "id": "q1", "from": {"id": sender},
        "message": {"message_id": message_id,
                    "chat": {"id": chat, "type": "supergroup"}},
        "data": data}}


class _Sender:
    chat_id = str(OWNER)

    def __init__(self):
        self.calls = []

    def send_text(self, text, silent=False, reply_markup=None,
                  chat_id=None):
        self.calls.append(("text", text, chat_id, reply_markup))
        return SimpleNamespace(delivered=True, detail="ok")

    def send_document(self, path, caption=None, chat_id=None,
                      reply_markup=None):
        self.calls.append(("doc", str(path), chat_id, caption))
        return SimpleNamespace(delivered=True, detail="ok")

    def send_photo(self, photo, caption=None, chat_id=None,
                   reply_markup=None):
        self.calls.append(("photo", caption, chat_id, reply_markup))
        return SimpleNamespace(delivered=True, detail="ok")


def _stub_runner():
    r = MT5Runner.__new__(MT5Runner)
    r.notes = []
    r.journal = SimpleNamespace(log_note=r.notes.append)
    r._confirm_tokens = {}
    r._command_router = mt5_router(str(GROUP), owner_user_id=str(OWNER))
    r.senders = [_Sender()]
    r.api = []
    r._tg_api = lambda m, p: r.api.append((m, p)) or {"ok": True}
    r._command_context = lambda: CommandContext(
        journal=None, mt5_control=r)
    r.get_live_config = lambda: {"playbooks": {}, "paused": False}
    r.blocked_stats = dict
    r.pause_engine = lambda: "paused ok"
    return r


def _group_payloads(r):
    out = [p for _m, p in r.api
           if str(p.get("chat_id")) == str(GROUP)]
    out += [c for c in r.senders[0].calls
            if str(c[2]) == str(GROUP)]
    return out


# ------------------------------------------- recipient / suffix authority
def test_mirror_recipient_has_no_command_authority(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_ALERT_CHAT_IDS", raising=False)
    calls = []
    reg = {"/status": ("d", lambda c, a: calls.append(a) or
                       CommandResult(text="secret")),
           "/pause": ("d", lambda c, a: calls.append(a) or
                      CommandResult(text="paused"))}
    r = CommandRouter(owner_chat_id=str(GROUP),
                      owner_user_id=str(OWNER), registry=reg)
    for cmd in ("/status", "/pause"):
        res, chat = r.dispatch(
            _upd(cmd, chat=RECIPIENT, sender=RECIPIENT),
            CommandContext())
        assert (res, chat) == (None, None), cmd
    assert calls == []
    # /start welcome only in the recipient's own DM.
    res, chat = r.dispatch(
        _upd("/start", chat=RECIPIENT, sender=RECIPIENT),
        CommandContext())
    assert res is not None and chat == str(RECIPIENT)
    res, chat = r.dispatch(
        _upd("/start", chat=GROUP, sender=RECIPIENT),
        CommandContext())
    assert (res, chat) == (None, None)


@pytest.mark.parametrize("text,username,runs", [
    ("/pause@OtherBot", "ThisBot", False),
    ("/pause@ThisBot", "ThisBot", True),
    ("/pause@thisbot", "@ThisBot", True),
    ("/pause@ThisBot", None, False),
    ("/pause@", "ThisBot", False),
    ("/pause@ThisBot@x", "ThisBot", False),
])
def test_suffixed_command_only_for_this_bot(text, username, runs,
                                            monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)
    calls = []
    reg = {"/pause": ("d", lambda c, a: calls.append(a) or
                      CommandResult(text="staged"))}
    r = CommandRouter(owner_chat_id=str(OWNER),
                      owner_user_id=str(OWNER), registry=reg,
                      bot_username=username)
    res, _chat = r.dispatch(_upd(text), CommandContext())
    assert (res is not None) is runs
    assert bool(calls) is runs


def test_channel_post_and_junk_updates_ignored():
    r = _stub_runner()._command_router
    for upd in ({"channel_post": {"text": "/pause",
                                  "chat": {"id": OWNER}}},
                {"inline_query": {"query": "/pause",
                                  "from": {"id": OWNER}}},
                None, [], {"message": "junk"},
                {"message": {"text": "/pause"}}):
        assert r.dispatch(upd, CommandContext()) == (None, None)


# ------------------------------------------- callback routing (group leak)
def test_callback_cmd_result_goes_to_owner_dm_not_group():
    r = _stub_runner()
    r._handle_callback_query(_cb("mt5:cmd:/trades"))
    assert _group_payloads(r) == []
    assert any(str(c[2]) == str(OWNER)
               for c in r.senders[0].calls)


def test_callback_staging_and_token_go_to_owner_dm_not_group():
    r = _stub_runner()
    r._handle_callback_query(_cb("mt5:trim"))
    assert _group_payloads(r) == []
    sent = [p for m, p in r.api if m == "sendMessage"]
    assert sent and str(sent[0]["chat_id"]) == str(OWNER)
    assert "mt5:confirm:" in sent[0]["reply_markup"]


def test_callback_confirm_result_goes_to_owner_dm_not_group():
    r = _stub_runner()
    token = r.request_confirm("pause")
    r._handle_callback_query(_cb(f"mt5:confirm:{token}"))
    assert _group_payloads(r) == []
    assert any("paused ok" in str(p.get("text", ""))
               for _m, p in r.api if str(p.get("chat_id")) == str(OWNER)) \
        or any("paused ok" in str(c[1])
               for c in r.senders[0].calls
               if str(c[2]) == str(OWNER))


def test_callback_without_message_still_delivers_to_dm():
    r = _stub_runner()
    upd = {"callback_query": {"id": "q1", "from": {"id": OWNER},
                              "data": "mt5:cmd:/trades"}}
    r._handle_callback_query(upd)
    assert any(str(c[2]) == str(OWNER)
               for c in r.senders[0].calls)


def test_recipient_callback_refused_and_token_not_consumed():
    r = _stub_runner()
    token = r.request_confirm("pause")
    r._handle_callback_query(
        _cb(f"mt5:confirm:{token}", sender=RECIPIENT))
    assert token in r._confirm_tokens
    assert _group_payloads(r) == []


# ------------------------------------------- replay / duplicate taps
def test_duplicate_staging_reuses_one_confirm_token():
    r = _stub_runner()
    t1 = r.request_confirm("trim")
    t2 = r.request_confirm("trim")
    assert t1 == t2
    assert len(r._confirm_tokens) == 1
    assert len(t1) >= 16          # not a 32-bit token


def test_confirm_replay_second_tap_acts_once():
    r = _stub_runner()
    acted = []
    r.pause_engine = lambda: acted.append(1) or "paused ok"
    token = r.request_confirm("pause")
    r._handle_callback_query(_cb(f"mt5:confirm:{token}", chat=OWNER))
    r._handle_callback_query(_cb(f"mt5:confirm:{token}", chat=OWNER))
    assert acted == [1]


def test_page_tap_cache_miss_never_reruns_write_handler():
    r = _stub_runner()
    calls = []
    old = MT5_COMMANDS["/harvest"]
    MT5_COMMANDS["/harvest"] = (
        "d", lambda c, a: calls.append(a) or
        CommandResult(text="harvested"))
    try:
        r._handle_callback_query(_cb("mt5:page:/harvest:0"))
    finally:
        MT5_COMMANDS["/harvest"] = old
    assert calls == []


def test_duplicate_write_cmd_tap_suppressed():
    r = _stub_runner()
    calls = []
    old = MT5_COMMANDS["/harvest"]
    MT5_COMMANDS["/harvest"] = (
        "d", lambda c, a: calls.append(a) or
        CommandResult(text="harvested"))
    try:
        r._handle_callback_query(_cb("mt5:cmd:/harvest", chat=OWNER))
        r._handle_callback_query(_cb("mt5:cmd:/harvest", chat=OWNER))
    finally:
        MT5_COMMANDS["/harvest"] = old
    assert len(calls) == 1


@pytest.mark.parametrize("data", [
    None, 123, b"mt5:pause", "", "mt5:", "mt5: pause",
    "mt5:pause:extra", "mt5:unknown", "mt5:confirm:",
    "mt5:confirm:tok en", "mt5:cmd:status", "mt5:cmd:",
    "mt5:page:/status", "mt5:page:/status:-1",
    "mt5:page:/status:1x", "gs:execute:abc",
    "mt5:cmd:/" + "x" * 80,
])
def test_parse_mt5_callback_forgery_shapes_refused(data):
    assert parse_mt5_callback(data) is None


@pytest.mark.parametrize("data,want", [
    ("mt5:pause", ("pause", None)),
    ("mt5:confirm:abc123", ("confirm", "abc123")),
    ("mt5:cmd:/status", ("cmd", "/status")),
    ("mt5:cmd:/assess all", ("cmd", "/assess all")),
    ("mt5:page:/status:2", ("page", "/status:2")),
])
def test_parse_mt5_callback_real_shapes(data, want):
    assert parse_mt5_callback(data) == want


# ------------------------------------------- ack / busy routing + resolve
def _busy_runner():
    r = _stub_runner()
    sem = threading.BoundedSemaphore(1)
    sem.acquire()
    r._command_worker_sem = sem
    return r


def test_busy_reply_owner_goes_to_dm_stranger_gets_nothing():
    r = _busy_runner()
    r._dispatch_command_with_ack(
        _upd("/status", chat=GROUP), CommandContext(),
        r._command_router)
    assert _group_payloads(r) == []
    assert any(str(c[2]) == str(OWNER) for c in r.senders[0].calls)

    r2 = _busy_runner()
    r2._dispatch_command_with_ack(
        _upd("/status", chat=GROUP, sender=RECIPIENT),
        CommandContext(), r2._command_router)
    assert r2.senders[0].calls == [] and r2.api == []


def test_busy_reply_other_bot_suffix_gets_nothing(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_BOT_USERNAME", "ThisBot")
    r = _busy_runner()
    r._dispatch_command_with_ack(
        _upd("/status@OtherBot", chat=GROUP), CommandContext(),
        r._command_router)
    assert r.senders[0].calls == [] and r.api == []


def test_resolve_command_line_mirrors_router_alias_and_suffix(
        monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_BOT_USERNAME", "ThisBot")
    r = _stub_runner()
    router = r._command_router
    assert r._resolve_command_line(
        _upd("⏸️  Pause", chat=GROUP), router) == "/pause"
    assert r._resolve_command_line(
        _upd("/status@OtherBot", chat=GROUP), router) is None
    assert r._resolve_command_line(
        _upd("/status@ThisBot", chat=GROUP), router) == "/status"
    assert r._resolve_command_line(
        _upd("/pause", chat=GROUP, edited=True), router) is None


def test_slow_command_ack_goes_to_owner_dm_not_group():
    r = _stub_runner()
    r._command_ack_after_s = 0.01
    old = MT5_COMMANDS["/status"]

    def slow(ctx, args):
        time.sleep(0.3)
        return CommandResult(text="slow status")

    MT5_COMMANDS["/status"] = ("d", slow)
    try:
        r._dispatch_command_with_ack(
            _upd("/status", chat=GROUP), CommandContext(),
            r._command_router)
        acks = [p for m, p in r.api if m == "sendMessage"]
        assert acks and all(str(p["chat_id"]) == str(OWNER)
                            for p in acks)
        time.sleep(0.5)
    finally:
        MT5_COMMANDS["/status"] = old


# ------------------------------------------- argument parsing
@pytest.mark.parametrize("handler,args", [
    (M._mt5_trades, ["-5"]), (M._mt5_trades, ["1_0"]),
    (M._mt5_trades, ["٥"]), (M._mt5_trades, ["5", "junk"]),
    (M._mt5_trades, ["nan"]), (M._mt5_trades, ["inf"]),
    (M._mt5_ticks, ["-1"]), (M._mt5_ticks, ["1_0"]),
    (M._mt5_ticks, ["1", "junk"]),
    (M._mt5_d1, ["-1"]), (M._mt5_d1, ["+5"]),
    (M._mt5_d1, ["5", "junk"]),
    (M._mt5_recap, ["daily", "junk"]),
    (M._mt5_harvest, ["all", "junk"]),
    (M._mt5_assess, ["all", "junk"]),
])
def test_mt5_numeric_args_strict(handler, args):
    res = handler(CommandContext(), args)
    assert "usage:" in (res.text or "")


def test_mt5_numeric_args_huge_clamp_not_crash():
    res = M._mt5_trades(CommandContext(), ["9" * 5000])
    assert "usage:" not in (res.text or "")   # clamped to 20


@pytest.mark.parametrize("args", [
    ["2025-12-01", "2025-12-02", "1", "extra"],
    ["2025-12-01", "2025-12-02", "1_0"],
    ["2025-12-01", "2025-12-02", "-1"],
    ["2025-12-01", "2025-12-02", "nan"],
])
def test_export_all_args_strict(args):
    with pytest.raises(ValueError):
        M._export_all_parse_args(args)


@pytest.mark.parametrize("key,value", [
    ("max_layers", "+2"), ("max_layers", "٢"),
    ("max_layers", "1_0"), ("max_layers", "nan"),
    ("monthly_target", "1_000"), ("monthly_target", "nan"),
    ("monthly_target", "inf"), ("monthly_target", "1e999"),
    ("monthly_target", "-5"), ("monthly_target", "0"),
])
def test_parse_set_numeric_strict(key, value):
    change, error = parse_set(key, value)
    assert change is None and error


# ------------------------------------------- error dumps / redaction
def test_command_result_redacts_token_shapes():
    res = CommandResult(
        text=f"failed https://api.telegram.org/bot{FAKE_TOKEN}/x "
             f"token={FAKE_TOKEN}",
        caption=f"cap {FAKE_TOKEN}")
    assert FAKE_TOKEN not in res.text
    assert FAKE_TOKEN not in (res.caption or "")


def test_callback_result_redacts_token_shapes():
    res = CallbackResult(True, message=f"boom {FAKE_TOKEN}")
    assert FAKE_TOKEN not in res.message


def test_confirm_failure_redacted():
    r = _stub_runner()

    def boom():
        raise RuntimeError(f"transport bot{FAKE_TOKEN} died")

    r.pause_engine = boom
    token = r.request_confirm("pause")
    ok, text = r.confirm_pending(token)
    assert not ok and FAKE_TOKEN not in text


def test_callback_handler_error_journal_redacted():
    r = _stub_runner()
    old = MT5_COMMANDS["/trades"]

    def boom(ctx, args):
        raise RuntimeError(f"transport bot{FAKE_TOKEN} died")

    MT5_COMMANDS["/trades"] = ("d", boom)
    try:
        r._handle_callback_query(_cb("mt5:cmd:/trades", chat=OWNER))
    finally:
        MT5_COMMANDS["/trades"] = old
    assert FAKE_TOKEN not in "\n".join(r.notes)
    assert FAKE_TOKEN not in str(r.api)


def test_markup_callback_data_token_shape_dropped():
    res = CommandResult(text="hi", reply_markup={"inline_keyboard": [[
        {"text": "x", "callback_data": f"mt5:cmd:/x{FAKE_TOKEN}"},
        {"text": "ok", "callback_data": "mt5:cmd:/status"}]]})
    datas = [b["callback_data"]
             for row in res.reply_markup["inline_keyboard"]
             for b in row]
    assert datas == ["mt5:cmd:/status"]


# ------------------------------------------- registry integrity
def test_mt5_command_duplicate_and_unreachable_refused():
    before = MT5_COMMANDS["/status"]
    with pytest.raises(ValueError):
        @mt5_command("/status", "shadow")
        def _shadow(ctx, args):
            return CommandResult(text="shadow")
    assert MT5_COMMANDS["/status"] is before
    for bad in ("/Bad Name", "/status!", "/", "/a" * 40):
        with pytest.raises(ValueError):
            mt5_command(bad, "x")(lambda c, a: None)
        MT5_COMMANDS.pop(bad, None)
