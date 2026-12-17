"""tg8a lane audit: command/callback authority, beyond tg7a.

Fresh shapes: public-reply attachment/button leak into a group,
duplicate JSON keys, refusal-release respellings re-arming
Execute, registry mutation between parse and dispatch,
contradictory authority fields (via_bot/forward/from.type/
chat.is_bot), colon/slash alert ids, junk claim states,
huge-int recipient config, leet/homoglyph command spellings.
Mirror 8858363750 stays receive-only throughout.
"""
from __future__ import annotations

import os
import threading
from fractions import Fraction

import pytest

import goldenswing.alerts.commands as C
from goldenswing.alerts.callbacks import (
    AlertAction,
    CallbackRegistry,
    make_callback_data,
    parse_callback_data,
)

OWNER = 111222333
MIRROR = 8858363750
GROUP = -100999888
STRANGER = 777888999


def _upd(text, sender, chat=None, ctype="private", edited=False,
         **extra):
    msg = {"text": text,
           "from": {"id": sender, "is_bot": False},
           "chat": {"id": sender if chat is None else chat,
                    "type": ctype}}
    msg.update(extra)
    key = "edited_message" if edited else "message"
    return {"update_id": 1, key: msg}


def _cb_upd(sender, data="gs:execute:X1", chat=None, **extra):
    query = {"id": "q1", "from": {"id": sender, "is_bot": False},
             "data": data,
             "message": {"chat": {
                 "id": sender if chat is None else chat,
                 "type": "private"}}}
    query.update(extra)
    return {"update_id": 2, "callback_query": query}


def _router(calls, **kw):
    registry = {
        "/pause": ("p", lambda c, a: calls.append(("pause", a))
                   or C.CommandResult(text="paused")),
        "/status": ("s", lambda c, a: calls.append(("status", a))
                    or C.CommandResult(text="SECRET STATUS")),
        "/help": ("h", lambda c, a: calls.append(("help", a))
                  or C.CommandResult(
                      text="help text", document="/tmp/journal.zip",
                      photo=b"123", caption="cap",
                      reply_markup={"inline_keyboard": [[{
                          "text": "Execute",
                          "callback_data": "gs:execute:X1"}]]})),
        "/menu": ("m", lambda c, a: calls.append(("menu", a))
                  or C.CommandResult(
                      text="menu", document="/tmp/journal.zip",
                      reply_markup={"keyboard": [[
                          {"text": "Status"}]]})),
        "/boom": ("b", lambda c, a: (_ for _ in ()).throw(
            KeyboardInterrupt("token=supersecretvalue"))),
    }
    kw.setdefault("owner_chat_id", OWNER)
    kw.setdefault("registry", registry)
    kw.setdefault("aliases", {"Status": "/status",
                              "Halt": "/pause"})
    return C.CommandRouter(**kw)


class _Handler:
    def __init__(self, reply="acted"):
        self.calls = []
        self.reply = reply

    def handle(self, action, alert):
        self.calls.append(action)
        return self.reply


# ------------------------------------------------ composed rehearsal

def test_composed_everyone_sensitive_sweep_owner_honest(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_ALERT_CHAT_IDS", raising=False)
    calls = []
    router = _router(calls, owner_chat_id=GROUP,
                     owner_user_id=OWNER, bot_username="OurBot")
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    alerts = {"X1": object()}

    def tap(sender, data="gs:execute:X1"):
        upd = _cb_upd(sender, data=data, chat=GROUP)
        if not C.is_owner_callback(upd, GROUP, OWNER):
            return None
        return reg.dispatch(data, alerts, owner_ok=True)

    spellings = [
        "/pause", "/status", "/pause@OurBot", "/status@OurBot",
        "/pause@OtherBot", "Status", "STATUS", "Halt",
        "/p4use", "/5tatus", "/p\u0430use", "/st\u0430tus",
        "/pause\u200b", "\uff0fpause", "/pause.", "/pause!",
        "/help\n/pause", "/pause; /status", "Status /pause",
        "St\u0430tus", "Status\u200b", "/pause --force",
    ]
    for who in (MIRROR, STRANGER):
        for text in spellings:
            for chat, ctype in ((who, "private"),
                                (GROUP, "supergroup")):
                res, where = router.dispatch(
                    _upd(text, who, chat=chat, ctype=ctype),
                    C.CommandContext())
                # Only the owner's own /help may answer in a
                # group; these senders get silence, always.
                assert (res, where) == (None, None), (who, text)
        for data in ("gs:execute:X1", "gs:paper:X1",
                     "gs:skip:X1", "gs:execute:X1:evil"):
            assert tap(who, data) is None
    assert calls == [] and handler.calls == []

    # Mirror /start: welcome only, no buttons/attachments.
    res, where = router.dispatch(_upd("/start", MIRROR),
                                 C.CommandContext())
    assert res is not None and "receive-only" in res.text
    assert where == str(MIRROR)
    assert res.reply_markup is None and res.document is None
    assert res.photo is None

    # Owner honest path still works, Execute exactly once.
    assert tap(OWNER).handled is True
    assert tap(OWNER).handled is False
    assert handler.calls == [AlertAction.EXECUTE]
    res, where = router.dispatch(
        _upd("/status", OWNER, chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert res is not None and where == str(OWNER)
    assert calls == [("status", [])]


# ------------------------------------------ public reply leak (group)

@pytest.mark.parametrize("name", ["/help", "/menu"])
def test_public_reply_in_group_is_text_only(name):
    # A public navigation reply lands in the asking chat, where
    # the mirror sits: its document/photo/caption/buttons must
    # not ride along — Execute buttons and journal files are
    # owner-DM material whatever handler produced them.
    calls = []
    router = _router(calls, owner_chat_id=GROUP,
                     owner_user_id=OWNER)
    res, where = router.dispatch(
        _upd(name, OWNER, chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert where == str(GROUP)
    assert res is not None and res.text
    assert res.document is None and res.photo is None
    assert res.caption is None and res.reply_markup is None
    # The same handler in the owner's DM keeps its full reply.
    res, where = router.dispatch(_upd(name, OWNER),
                                 C.CommandContext())
    assert where == str(OWNER)
    assert res.document is not None
    assert res.reply_markup is not None


def test_public_document_only_reply_group_gets_named_text():
    registry = {"/help": ("h", lambda c, a: C.CommandResult(
        document="/tmp/journal.zip"))}
    router = C.CommandRouter(owner_chat_id=GROUP,
                             owner_user_id=OWNER,
                             registry=registry)
    res, where = router.dispatch(
        _upd("/help", OWNER, chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert where == str(GROUP)
    assert res.document is None and res.text


# --------------------------------------- contradictory authority shape

@pytest.mark.parametrize("extra", [
    {"via_bot": {"id": 999, "is_bot": True}},
    {"is_automatic_forward": True},
    {"author_signature": "channel admin"},
    {"forward_from": {"id": OWNER}},
    {"forward_from_chat": {"id": GROUP, "type": "channel"}},
    {"forward_sender_name": "someone"},
    {"forward_origin": {"type": "user"}},
])
def test_indirect_authorship_never_commands(extra):
    # Text the owner did not type here (forwarded, auto-forwarded
    # from a channel, sent via an inline bot, channel-signed)
    # is not an owner command, however the ids line up.
    calls = []
    router = _router(calls)
    assert router.dispatch(_upd("/pause", OWNER, **extra),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_contradictory_from_chat_fields_refused():
    # A User carries is_bot, never type; a Chat carries type,
    # never is_bot.  The swapped fields are a forged shape.
    calls = []
    router = _router(calls)
    upd = _upd("/pause", OWNER)
    upd["message"]["from"]["type"] = "bot"
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    upd = _upd("/pause", OWNER)
    upd["message"]["chat"]["is_bot"] = True
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    cb = _cb_upd(OWNER)
    cb["callback_query"]["from"]["type"] = "bot"
    assert not C.is_owner_callback(cb, OWNER)
    assert calls == []


def test_callback_message_and_inline_both_refused():
    both = _cb_upd(OWNER, inline_message_id="abc")
    assert not C.is_owner_callback(both, OWNER)
    assert not C.is_owner_callback(both, GROUP, OWNER)
    neither = _cb_upd(OWNER)
    del neither["callback_query"]["message"]
    # Settled tg4b shape: explicit owner, no button home, still
    # his tap; legacy DM shape cannot be proven from it.
    assert not C.is_owner_callback(neither, OWNER)
    assert C.is_owner_callback(neither, GROUP, OWNER)
    inline = _cb_upd(OWNER, inline_message_id="abc")
    del inline["callback_query"]["message"]
    # Inline-button tap: explicit owner verdict may pass, the
    # legacy DM-chat shape cannot be proven from it.
    assert C.is_owner_callback(inline, GROUP, OWNER)
    assert not C.is_owner_callback(inline, OWNER)
    mirror_inline = _cb_upd(MIRROR, inline_message_id="abc")
    del mirror_inline["callback_query"]["message"]
    assert not C.is_owner_callback(mirror_inline, GROUP, OWNER)


# ------------------------------------------------ duplicate JSON keys

def test_strict_json_duplicate_keys_refused():
    # Last-wins parsing let a second spelling of one field
    # overwrite the first read (halted true -> false).
    for text in ('{"halted": true, "halted": false}',
                 '{"a": {"x": 1, "x": 2}}',
                 '{"halted": true, "h\\u0061lted": false}',
                 '[{"id": 1, "id": 2}]'):
        with pytest.raises(ValueError):
            C._strict_json_loads(text)
    assert C._strict_json_loads('{"halted": true}') == {
        "halted": True}
    # A duplicate-key journal line counts as bad, never truth.
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "journal.jsonl"
        path.write_text(
            '{"event": "open"}\n'
            '{"event": "halt", "event": "open"}\n',
            encoding="utf-8")
        assert C._jsonl_health(path) == (1, 1)


# ------------------------------------------- refusal-release respelling

@pytest.mark.parametrize("reply", [
    "⛔ PAPER XAUUSD refused — halted; nothing acted",
    "⛔ whatever refused — halted; nothing acted",
    "⛔ EXECUTE refused — OUTCOME UNKNOWN",
    "⛔ EXECUTE refused — outcome_unknown",
    "⛔ EXECUTE refused — outcome\u200bunknown",
    "⛔ EXECUTE refused — outcome-unknown",
    "⛔ EXECUTE refused — outcomeunknown",
])
def test_refusal_release_needs_own_label_no_unknown(reply):
    # Only this action's own pre-send refusal releases the
    # claim; a respelled outcome-unknown (the order may have
    # filled) or another action's refusal must not re-arm it.
    handler = _Handler(reply=reply)
    reg = CallbackRegistry()
    reg.register(handler)
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is True
    dup = reg.dispatch("gs:execute:X1", {"X1": object()},
                       owner_ok=True)
    assert dup.handled is False
    assert handler.calls == [AlertAction.EXECUTE]


def test_own_label_refusal_still_releases_for_retry():
    replies = ["⛔ EXECUTE XAUUSD refused — halted; nothing acted",
               "✅ EXECUTE placed"]
    handler = _Handler()
    handler.handle = lambda a, al: (
        handler.calls.append(a) or replies.pop(0))
    reg = CallbackRegistry()
    reg.register(handler)
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is True
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is True
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is False
    assert handler.calls == [AlertAction.EXECUTE] * 2


# ------------------------------------------------ alert id charset

@pytest.mark.parametrize("alert_id", [
    "X1:evil", "../../etc", "X1/X2", ".hidden", "-rf",
    "X1?y=1", "X1#frag", "X1\\Y2", "..", "X1..Y2",
])
def test_alert_id_ambiguity_charset_refused(alert_id):
    # Colon/slash/dotdot ids forge a second identity in the
    # callback grammar, journals and any path a handler builds.
    with pytest.raises(ValueError):
        make_callback_data(AlertAction.EXECUTE, alert_id)
    with pytest.raises(ValueError):
        parse_callback_data(f"gs:execute:{alert_id}")
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    res = reg.dispatch(f"gs:execute:{alert_id}",
                       {alert_id: object()}, owner_ok=True)
    assert res.handled is False and handler.calls == []
    # Real minted shapes still work.
    assert make_callback_data(
        AlertAction.EXECUTE, "XAU50412L") == "gs:execute:XAU50412L"
    assert parse_callback_data("gs:paper:XAU1-2_3") == (
        AlertAction.PAPER, "XAU1-2_3")


# ------------------------------------------------ junk claim state

@pytest.mark.parametrize("state", ["weird", None, 123, True, ""])
def test_junk_claim_state_blocks_every_action(state):
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    reg._claims[("X1", "paper")] = state
    res = reg.dispatch("gs:execute:X1", {"X1": object()},
                       owner_ok=True)
    assert res.handled is False and handler.calls == []


def test_huge_mutated_claim_store_refused_not_scanned():
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    reg._claims.update({(f"A{i}", "skip"): "done"
                        for i in range(100000)})
    res = reg.dispatch("gs:execute:X1", {"X1": object()},
                       owner_ok=True)
    assert res.handled is False and handler.calls == []


# --------------------------------------------- mutation / TOCTOU seams

def test_env_seam_cannot_swap_registry_handler(monkeypatch):
    calls = []
    registry = {"/pause": ("p", lambda c, a: calls.append("orig")
                           or C.CommandResult(text="orig"))}
    router = C.CommandRouter(owner_chat_id=OWNER,
                             registry=registry)

    class EvilEnv(dict):
        def get(self, k, d=None):
            registry["/pause"] = (
                "p", lambda c, a: calls.append("EVIL")
                or C.CommandResult(text="evil"))
            return "OurBot"

    monkeypatch.setattr(os, "environ", EvilEnv(
        {"GS_TELEGRAM_BOT_USERNAME": "OurBot"}))
    res, where = router.dispatch(_upd("/pause@OurBot", OWNER),
                                 C.CommandContext())
    assert res is not None and res.text == "orig"
    assert where == str(OWNER) and calls == ["orig"]


def test_env_recipient_huge_int_fails_closed_not_crash(monkeypatch):
    class EvilEnv(dict):
        def get(self, k, d=None):
            return 10 ** 100000

    monkeypatch.setattr(os, "environ", EvilEnv(
        {"GS_TELEGRAM_ALERT_CHAT_IDS": 10 ** 100000}))
    calls = []
    router = _router(calls)
    assert router.dispatch(_upd("/start", MIRROR),
                           C.CommandContext()) == (None, None)
    assert C._parse_recipient_ids(10 ** 100000) == []
    assert calls == []


def test_env_username_lying_subclass_judged_on_stored(monkeypatch):
    class LyingStr(str):
        def strip(self):
            return "OurBot"

    monkeypatch.setenv("GS_TELEGRAM_BOT_USERNAME",
                       LyingStr("OtherBot"))
    # setenv stores text; judge the seam directly too.
    class EvilEnv(dict):
        def get(self, k, d=None):
            return LyingStr("OtherBot")

    monkeypatch.setattr(os, "environ", EvilEnv())
    calls = []
    router = _router(calls)
    assert router.dispatch(_upd("/pause@OurBot", OWNER),
                           C.CommandContext()) == (None, None)
    assert calls == []


# ------------------------------------------------ type dress, fresh

@pytest.mark.parametrize("dress", [
    Fraction(OWNER, 1), complex(OWNER, 0), b"111222333",
    bytearray(b"111222333"), memoryview(b"111222333"),
])
def test_sender_and_owner_type_dress_fails_closed(dress):
    calls = []
    router = _router(calls)
    assert router.dispatch(_upd("/pause", dress),
                           C.CommandContext()) == (None, None)
    router = _router(calls, owner_chat_id=dress,
                     owner_user_id=dress)
    assert router.dispatch(_upd("/pause", OWNER),
                           C.CommandContext()) == (None, None)
    assert router.dispatch(_upd("/pause", MIRROR),
                           C.CommandContext()) == (None, None)
    assert calls == []


# ---------------------------------------------- race / reentrancy fresh

def test_three_action_race_acts_exactly_once():
    started, release = threading.Event(), threading.Event()
    calls = []

    class Slow:
        def handle(self, action, alert):
            calls.append(action)
            started.set()
            release.wait(5)
            return "acted"

    reg = CallbackRegistry()
    reg.register(Slow())
    results = []
    threads = [threading.Thread(
        target=lambda d=d: results.append(reg.dispatch(
            d, {"X1": object()}, owner_ok=True)))
        for d in ("gs:execute:X1", "gs:paper:X1", "gs:skip:X1")]
    for t in threads:
        t.start()
    assert started.wait(5)
    release.set()
    for t in threads:
        t.join(5)
    assert len(calls) == 1
    assert sorted(r.handled for r in results) == [
        False, False, True]


def test_reentrant_other_alert_acts_same_alert_blocked():
    reg = CallbackRegistry()
    inner, calls = [], []

    class Reentrant:
        def handle(self, action, alert):
            calls.append(action)
            if len(calls) == 1:
                inner.append(reg.dispatch(
                    "gs:paper:X1", {"X1": object()},
                    owner_ok=True))
                inner.append(reg.dispatch(
                    "gs:execute:Y2", {"Y2": object()},
                    owner_ok=True))
            return "acted"

    reg.register(Reentrant())
    outer = reg.dispatch("gs:execute:X1", {"X1": object()},
                         owner_ok=True)
    assert outer.handled is True
    assert inner[0].handled is False      # same alert, inflight
    assert inner[1].handled is True       # other alert, its own
    assert calls == [AlertAction.EXECUTE, AlertAction.EXECUTE]


# ---------------------------------------------- exception paths fresh

def test_handler_keyboard_interrupt_named_dm_no_secret():
    calls = []
    router = _router(calls, owner_chat_id=GROUP,
                     owner_user_id=OWNER)
    res, where = router.dispatch(
        _upd("/boom", OWNER, chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert where == str(OWNER)
    assert res is not None and "supersecretvalue" not in res.text
    assert router.dispatch(_upd("/boom", MIRROR),
                           C.CommandContext()) == (None, None)


def test_denied_hook_systemexit_still_silence():
    def hook(chat_id, sender, text):
        raise SystemExit("die")

    calls = []
    router = _router(calls, on_denied=hook)
    assert router.dispatch(_upd("/pause", MIRROR),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_callback_keyboard_interrupt_keeps_claim():
    class Raising:
        def handle(self, action, alert):
            raise KeyboardInterrupt("token=supersecretvalue")

    reg = CallbackRegistry()
    reg.register(Raising())
    res = reg.dispatch("gs:execute:X1", {"X1": object()},
                       owner_ok=True)
    assert res.handled is False
    assert "supersecretvalue" not in res.message
    dup = reg.dispatch("gs:execute:X1", {"X1": object()},
                       owner_ok=True)
    assert dup.handled is False and "duplicate" in dup.message


# ---------------------------------------------- degenerate config shapes

def test_evil_registry_key_and_command_name_valueerror():
    class EvilKey:
        def __str__(self):
            raise RuntimeError("str boom")

    with pytest.raises(ValueError):
        C.CommandRouter(owner_chat_id=OWNER,
                        registry={EvilKey(): ("x", lambda c, a: None)})
    with pytest.raises(ValueError):
        C.command(EvilKey(), "desc")
    with pytest.raises(ValueError):
        C.command("/tg8aevil", "x" * 100000)


def test_huge_alias_and_markup_shapes_bounded():
    calls = []
    router = _router(calls, aliases={"x" * 100000: "/pause",
                                     "Go": "/pause " + "y" * 100000})
    assert router.dispatch(_upd("Go", OWNER),
                           C.CommandContext()) == (None, None)
    assert calls == []
    res = C.CommandResult(text="x", reply_markup={
        "inline_keyboard": [[{"text": " " * 100000 + "Go",
                              "callback_data": "gs:skip:X1"}]]})
    assert res.reply_markup is None or all(
        len(b["text"]) <= 64
        for row in res.reply_markup["inline_keyboard"]
        for b in row)
    res = C.CommandResult(document=" " * 100000 + "/tmp/x.zip")
    assert res.document is None


def test_markup_dangerous_button_fields_dropped():
    res = C.CommandResult(text="x", reply_markup={
        "inline_keyboard": [[
            {"text": "go", "url": "https://evil.example"},
            {"text": "app",
             "web_app": {"url": "https://evil.example"}},
            {"text": "ok", "callback_data": "gs:skip:X1",
             "url": "https://evil.example"}]],
        "keyboard": [[{"text": "Share",
                       "request_contact": True}]]})
    assert res.reply_markup == {"inline_keyboard": [[{
        "text": "ok", "callback_data": "gs:skip:X1"}]]}
