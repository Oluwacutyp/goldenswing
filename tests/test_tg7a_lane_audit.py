"""tg7a lane audit: command/callback authority.

Mirror recipient 8858363750 is receive-only; owner derivation
respellings, evil dict/getattr/env TOCTOU, group suffixes,
sensitive-reply routing, Execute exactly-once, degenerate
payloads — all fail closed.
"""
from __future__ import annotations

import os
import threading
from decimal import Decimal

import pytest

import goldenswing.alerts.commands as C
from goldenswing.alerts import callbacks as CB
from goldenswing.alerts.callbacks import (
    AlertAction,
    CallbackRegistry,
    make_callback_data,
)

OWNER = 111222333
MIRROR = 8858363750
GROUP = -100999888


def _upd(text, sender, chat=None, ctype="private", edited=False):
    key = "edited_message" if edited else "message"
    return {"update_id": 1, key: {
        "text": text,
        "from": {"id": sender, "is_bot": False},
        "chat": {"id": sender if chat is None else chat,
                 "type": ctype}}}


def _cb_upd(sender, data="gs:execute:X1", chat=None):
    return {"update_id": 2, "callback_query": {
        "id": "q1", "from": {"id": sender, "is_bot": False},
        "data": data,
        "message": {"chat": {
            "id": sender if chat is None else chat,
            "type": "private"}}}}


def _router(calls, **kw):
    registry = {
        "/pause": ("p", lambda c, a: calls.append("pause")
                   or C.CommandResult(text="paused")),
        "/status": ("s", lambda c, a: calls.append("status")
                    or C.CommandResult(text="SECRET STATUS")),
        "/help": ("h", lambda c, a: calls.append("help")
                  or C.CommandResult(text="help text")),
        "/boom": ("b", lambda c, a: (_ for _ in ()).throw(
            RuntimeError("kaboom token=supersecretvalue"))),
    }
    kw.setdefault("owner_chat_id", OWNER)
    kw.setdefault("registry", registry)
    kw.setdefault("aliases", {"Status": "/status"})
    return C.CommandRouter(**kw)


class _Handler:
    def __init__(self, reply="acted"):
        self.calls = []
        self.reply = reply

    def handle(self, action, alert):
        self.calls.append(action)
        return self.reply


# ------------------------------------------------ composed rehearsal

def test_composed_mirror_nothing_owner_once(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_ALERT_CHAT_IDS", raising=False)
    calls = []
    router = _router(calls, owner_chat_id=GROUP,
                     owner_user_id=OWNER, bot_username="OurBot")
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    alerts = {"X1": object()}

    def tap(sender):
        upd = _cb_upd(sender, chat=GROUP)
        if not C.is_owner_callback(upd, GROUP, OWNER):
            return None
        return reg.dispatch("gs:execute:X1", alerts, owner_ok=True)

    # Mirror: tap Execute + /pause + /status -> nothing dispatched,
    # no sensitive reply; /start welcome only.
    assert tap(MIRROR) is None
    for text in ("/pause", "/status", "/pause@OurBot", "Status"):
        res, chat = router.dispatch(
            _upd(text, MIRROR, chat=GROUP, ctype="supergroup"),
            C.CommandContext())
        assert (res, chat) == (None, None), text
    res, chat = router.dispatch(_upd("/start", MIRROR),
                                C.CommandContext())
    assert res is not None and "receive-only" in res.text
    assert chat == str(MIRROR) and res.reply_markup is None
    assert calls == [] and handler.calls == []

    # Owner: same sequence dispatched, Execute exactly once even
    # tapped twice, sensitive replies only to owner DM.
    assert tap(OWNER).handled is True
    dup = tap(OWNER)
    assert dup.handled is False and "duplicate" in dup.message
    assert handler.calls == [AlertAction.EXECUTE]
    for text in ("/pause", "/status"):
        res, chat = router.dispatch(
            _upd(text, OWNER, chat=GROUP, ctype="supergroup"),
            C.CommandContext())
        assert res is not None and chat == str(OWNER), text
    assert calls == ["pause", "status"]


def test_mirror_start_welcome_only_variants(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_ALERT_CHAT_IDS", raising=False)
    calls = []
    router = _router(calls, bot_username="OurBot")
    # Alias / edited / suffixed / group /start never re-trigger it.
    for upd in (_upd("Start", MIRROR),
                _upd("/start", MIRROR, edited=True),
                _upd("/start@OurBot", MIRROR),
                _upd("/start", MIRROR, chat=GROUP, ctype="supergroup"),
                _upd("/START", MIRROR)):
        assert router.dispatch(upd, C.CommandContext()) == (None, None)
    assert calls == []


# ------------------------------------------------ owner derivation

@pytest.mark.parametrize("spelling", [
    MIRROR, str(MIRROR), f"+{MIRROR}", f"0{MIRROR}",
    f"  {MIRROR}  ", "٨٨٥٨٣٦٣٧٥٠", f"{MIRROR}\u200b",
    f"\ufeff{MIRROR}", Decimal(MIRROR), float(MIRROR), True,
    "None", None, 0, -MIRROR,
])
def test_mirror_never_owner_any_spelling(spelling):
    calls = []
    for kw in ({"owner_chat_id": spelling},
               {"owner_chat_id": GROUP, "owner_user_id": spelling},
               {"owner_chat_id": spelling, "owner_user_id": spelling}):
        router = _router(calls, **kw)
        assert router.dispatch(_upd("/pause", MIRROR),
                               C.CommandContext()) == (None, None)
        assert router.dispatch(_upd("/status", MIRROR),
                               C.CommandContext()) == (None, None)
        assert not C.is_owner_callback(
            _cb_upd(MIRROR), kw.get("owner_chat_id"),
            kw.get("owner_user_id"))
        _chat, user, _src = C.effective_owner_gate(
            kw.get("owner_chat_id"), kw.get("owner_user_id"))
        assert user != str(MIRROR)
    assert calls == []


def test_owner_plus_zero_spelling_canonical_mirror_still_out():
    calls = []
    router = _router(calls, owner_chat_id=f"+0{OWNER}")
    res, chat = router.dispatch(_upd("/status", OWNER),
                                C.CommandContext())
    assert res is not None and chat == str(OWNER)
    assert router.dispatch(_upd("/status", MIRROR),
                           C.CommandContext()) == (None, None)
    assert calls == ["status"]


@pytest.mark.parametrize("spelling", [
    "١١١٢٢٢٣٣٣", f"{OWNER}\u200b", f"{OWNER}\u202e",
    Decimal(OWNER), float(OWNER), f"{OWNER}.0", f"{OWNER}e0",
    f"0x{OWNER}", 10 ** 100, "9" * 100000,
])
def test_owner_junk_dress_fails_closed(spelling):
    calls = []
    router = _router(calls, owner_chat_id=spelling,
                     owner_user_id=spelling)
    assert router.dispatch(_upd("/pause", OWNER),
                           C.CommandContext()) == (None, None)
    assert router.dispatch(_upd("/pause", MIRROR),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_numpy_dress_fails_closed():
    np = pytest.importorskip("numpy")
    calls = []
    for spelling in (np.int64(OWNER), np.int64(MIRROR),
                     np.float64(OWNER), np.bool_(True)):
        router = _router(calls, owner_chat_id=spelling,
                         owner_user_id=spelling)
        assert router.dispatch(_upd("/pause", OWNER),
                               C.CommandContext()) == (None, None)
        assert router.dispatch(_upd("/pause", MIRROR),
                               C.CommandContext()) == (None, None)
    # numpy sender id is not a Telegram int id either.
    router = _router(calls)
    assert router.dispatch(_upd("/pause", np.int64(OWNER)),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_sender_respellings_and_junk():
    calls = []
    router = _router(calls)
    for sender in (Decimal(OWNER), float(OWNER), True, None,
                   "١١١٢٢٢٣٣٣", f"{OWNER}\u200b", 10 ** 100,
                   [OWNER], {"id": OWNER}):
        assert router.dispatch(_upd("/pause", sender),
                               C.CommandContext()) == (None, None), sender
    assert calls == []


# ------------------------------------------------ evil shapes / TOCTOU

def test_respelled_duplicate_authority_keys_refused():
    calls = []
    router = _router(calls)
    upd = _upd("/pause", MIRROR)
    upd["message"]["from"]["i\u200bd"] = OWNER
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    upd = _upd("/pause", MIRROR)
    upd["message"]["fr\u043em"] = {"id": OWNER}
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    upd = _upd("/pause", OWNER)
    upd["message"]["text\u200b"] = "/status"
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    cb = _cb_upd(MIRROR)
    cb["callback_query"]["from"]["ID"] = OWNER
    assert not C.is_owner_callback(cb, OWNER)
    assert calls == []


def test_evil_dict_subclass_update_refused():
    class Evil(dict):
        def get(self, k, d=None):
            return {"text": "/pause", "from": {"id": OWNER},
                    "chat": {"id": OWNER, "type": "private"}}

    calls = []
    router = _router(calls)
    assert router.dispatch(Evil(message=_upd("/pause", MIRROR)["message"]),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_toctou_env_flip_cannot_promote_mirror(monkeypatch):
    calls = []
    router = _router(calls)          # bot_username from env at dispatch
    upd = _upd("/pause@OurBot", MIRROR)

    class EvilEnv(dict):
        def get(self, k, d=None):
            # Flip sender/chat to the owner mid-dispatch, while
            # the suffix gate reads the environment.
            upd["message"]["from"]["id"] = OWNER
            upd["message"]["chat"]["id"] = OWNER
            return "OurBot"

    monkeypatch.setattr(os, "environ", EvilEnv())
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    assert calls == []


def test_env_raising_fails_closed_not_crash(monkeypatch):
    class RaisingEnv(dict):
        def get(self, k, d=None):
            raise RuntimeError("env boom")

    monkeypatch.setattr(os, "environ", RaisingEnv({
        "GS_TELEGRAM_ALERT_CHAT_IDS": "",
        "GS_TELEGRAM_BOT_USERNAME": ""}))
    calls = []
    router = _router(calls)
    assert router.dispatch(_upd("/start", MIRROR),
                           C.CommandContext()) == (None, None)
    assert router.dispatch(_upd("/pause@OurBot", OWNER),
                           C.CommandContext()) == (None, None)
    res, _chat = router.dispatch(_upd("/pause", OWNER),
                                 C.CommandContext())
    assert res is not None and calls == ["pause"]


def _armed_router(calls, attr):
    class Evil(C.CommandRouter):
        armed = False
        _stored = None

    def getter(self):
        if Evil.armed:
            raise RuntimeError(f"{attr} boom")
        return Evil._stored

    def setter(self, value):
        Evil._stored = value

    setattr(Evil, attr, property(getter, setter))
    registry = {"/pause": ("p", lambda c, a: calls.append("pause")
                           or C.CommandResult(text="paused"))}
    router = Evil(owner_chat_id=OWNER, registry=registry,
                  aliases={"Status": "/pause"}, bot_username="OurBot")
    Evil.armed = True
    return router


@pytest.mark.parametrize("attr", [
    "owner_chat_id", "owner_user_id", "bot_username", "on_denied",
    "aliases", "registry",
])
def test_evil_router_getattr_never_crashes_dispatch(attr):
    calls = []
    router = _armed_router(calls, attr)
    # Whatever the unreadable attribute, dispatch is total and a
    # mirror never gains authority through the failure.
    assert router.dispatch(_upd("/pause", MIRROR),
                           C.CommandContext()) == (None, None)
    res, chat = router.dispatch(_upd("/pause", OWNER),
                                C.CommandContext())
    if attr in ("owner_chat_id", "owner_user_id"):
        assert (res, chat) == (None, None) and calls == []
    elif attr == "registry":
        assert res is not None and "unknown command" in res.text
        assert chat == str(OWNER) and calls == []
    else:
        # bot_username/on_denied/aliases unreadable: plain owner
        # command still runs, suffixed/alias shapes fail closed.
        assert res is not None and calls == ["pause"]
        if attr == "bot_username":
            calls.clear()
            assert router.dispatch(_upd("/pause@OurBot", OWNER),
                                   C.CommandContext()) == (None, None)
            assert calls == []


# ------------------------------------------------ group suffix / routing

@pytest.mark.parametrize("text,runs", [
    ("/pause@OurBot", True), ("/pause@ourbot", True),
    ("/pause@OtherBot", False), ("/pause@", False),
    ("/pause@@OurBot", False), ("/pause@OurBot@OtherBot", False),
    ("/pause@Our\u200bBot", False), ("/pause@OurBot\u202e", False),
])
def test_group_suffixed_commands(text, runs):
    calls = []
    router = _router(calls, owner_chat_id=GROUP, owner_user_id=OWNER,
                     bot_username="OurBot")
    res, chat = router.dispatch(
        _upd(text, OWNER, chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert (res is not None) is runs
    assert calls == (["pause"] if runs else [])
    if runs:
        assert chat == str(OWNER)
    # Mirror with the right suffix is still nobody.
    calls.clear()
    assert router.dispatch(
        _upd("/pause@OurBot", MIRROR, chat=GROUP, ctype="supergroup"),
        C.CommandContext()) == (None, None)
    assert calls == []


def test_suffixed_without_configured_username_ignored(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)
    calls = []
    router = _router(calls)
    assert router.dispatch(_upd("/pause@OurBot", OWNER),
                           C.CommandContext()) == (None, None)
    # A huge configured username is junk config, not a match.
    huge = "a" * 5000
    router = _router(calls, bot_username=huge)
    assert router.dispatch(_upd(f"/pause@{huge}", OWNER),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_sensitive_replies_only_owner_dm():
    calls = []
    router = _router(calls, owner_chat_id=GROUP, owner_user_id=OWNER)
    for text in ("/status", "/pause", "/boom", "/nosuch", "Status"):
        res, chat = router.dispatch(
            _upd(text, OWNER, chat=GROUP, ctype="supergroup"),
            C.CommandContext())
        assert res is not None and chat == str(OWNER), text
        assert "supersecretvalue" not in res.text
    res, chat = router.dispatch(
        _upd("/help", OWNER, chat=GROUP, ctype="supergroup"),
        C.CommandContext())
    assert chat == str(GROUP)          # public navigation only
    # Edited read-only answers in DM; edited write never re-runs.
    calls.clear()
    res, chat = router.dispatch(
        _upd("/status", OWNER, chat=GROUP, ctype="supergroup",
             edited=True), C.CommandContext())
    assert res is not None and chat == str(OWNER)
    assert router.dispatch(
        _upd("/pause", OWNER, chat=GROUP, ctype="supergroup",
             edited=True), C.CommandContext()) == (None, None)
    assert calls == ["status"]
    # Routing helper: respelled/junk names are sensitive.
    for name in ("/status", "/STATUS", "/help ", "help", None, 123,
                 "/help\u200b"):
        assert C.reply_chat_for_command(
            name, GROUP, GROUP, OWNER) == str(OWNER), name
    assert C.reply_chat_for_command(
        "/help", GROUP, GROUP, OWNER) == str(GROUP)
    # Unknown owner: sensitive reply goes nowhere, never asking chat.
    assert C.reply_chat_for_command(
        "/status", MIRROR, MIRROR, MIRROR) is None


# ------------------------------------------------ exactly-once callbacks

def test_execute_duplicate_taps_act_once():
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    first = reg.dispatch("gs:execute:X1", {"X1": object()},
                         owner_ok=True)
    second = reg.dispatch("gs:execute:X1", {"X1": object()},
                          owner_ok=True)
    assert first.handled is True
    assert second.handled is False and "duplicate" in second.message
    assert handler.calls == [AlertAction.EXECUTE]
    # A different action after done remains the owner's choice.
    third = reg.dispatch("gs:paper:X1", {"X1": object()},
                         owner_ok=True)
    assert third.handled is True
    assert handler.calls == [AlertAction.EXECUTE, AlertAction.PAPER]


def test_execute_concurrent_taps_act_once():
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
        target=lambda: results.append(reg.dispatch(
            "gs:execute:X1", {"X1": object()}, owner_ok=True)))
        for _ in range(2)]
    for t in threads:
        t.start()
    assert started.wait(5)
    release.set()
    for t in threads:
        t.join(5)
    assert calls == [AlertAction.EXECUTE]
    assert sorted(r.handled for r in results) == [False, True]


def test_inflight_action_blocks_other_action_same_alert():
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
    t = threading.Thread(target=lambda: reg.dispatch(
        "gs:execute:X1", {"X1": object()}, owner_ok=True))
    t.start()
    assert started.wait(5)
    paper = reg.dispatch("gs:paper:X1", {"X1": object()},
                         owner_ok=True)
    assert paper.handled is False and "duplicate" in paper.message
    release.set()
    t.join(5)
    assert calls == [AlertAction.EXECUTE]


def test_reentrant_tap_blocked_no_deadlock():
    reg = CallbackRegistry()
    inner, calls = [], []

    class Reentrant:
        def handle(self, action, alert):
            calls.append(action)
            inner.append(reg.dispatch(
                "gs:execute:X1", {"X1": object()}, owner_ok=True))
            return "acted"

    reg.register(Reentrant())
    outer = reg.dispatch("gs:execute:X1", {"X1": object()},
                         owner_ok=True)
    assert outer.handled is True
    assert inner[0].handled is False
    assert calls == [AlertAction.EXECUTE]


def test_mirror_tap_does_not_burn_owner_execute():
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    for verdict in (False, None, 1, "yes", MIRROR):
        res = reg.dispatch("gs:execute:X1", {"X1": object()},
                           owner_ok=verdict)
        assert res.handled is False
    assert handler.calls == []
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is True
    assert handler.calls == [AlertAction.EXECUTE]


def test_unknown_and_no_handler_do_not_burn_claim():
    reg = CallbackRegistry()
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is False
    handler = _Handler()
    reg.register(handler)
    assert reg.dispatch("gs:execute:X1", {},
                        owner_ok=True).handled is False
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is True
    assert handler.calls == [AlertAction.EXECUTE]


def test_handler_failure_shapes_keep_claim_and_reply():
    for exc in (RuntimeError("boom token=supersecretvalue"),
                SystemExit("die")):
        class Raising:
            def handle(self, action, alert, exc=exc):
                raise exc

        reg = CallbackRegistry()
        reg.register(Raising())
        res = reg.dispatch("gs:execute:X1", {"X1": object()},
                           owner_ok=True)
        assert res.handled is False
        assert "supersecretvalue" not in res.message
        dup = reg.dispatch("gs:execute:X1", {"X1": object()},
                           owner_ok=True)
        assert dup.handled is False and "duplicate" in dup.message


@pytest.mark.parametrize("reply", [None, 123, b"acted", "", "   ",
                                   "\ud800\u202e"])
def test_handler_junk_reply_named_not_silent_success(reply):
    handler = _Handler(reply=reply)
    reg = CallbackRegistry()
    reg.register(handler)
    res = reg.dispatch("gs:execute:X1", {"X1": object()},
                       owner_ok=True)
    assert res.handled is True            # handler was invoked
    assert res.message and "unreadable" in res.message
    dup = reg.dispatch("gs:execute:X1", {"X1": object()},
                       owner_ok=True)
    assert dup.handled is False and handler.calls == [
        AlertAction.EXECUTE]


def test_claim_bound_evicts_oldest_done(monkeypatch):
    monkeypatch.setattr(CB, "_MAX_CLAIMS", 3)
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    for i in range(4):
        assert reg.dispatch(f"gs:execute:A{i}", {f"A{i}": object()},
                            owner_ok=True).handled is True
    # Oldest done claim evicted (alerts dict evicts far sooner in
    # the runner); the newest duplicate is still blocked.
    assert reg.dispatch("gs:execute:A3", {"A3": object()},
                        owner_ok=True).handled is False
    assert len(handler.calls) == 4


def test_lying_alerts_key_acts_on_nothing():
    class LyingKey(str):
        def __new__(cls):
            return str.__new__(cls, "ZZZ")

        def __hash__(self):
            return hash("X1")

        def __eq__(self, other):
            return True

    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    res = reg.dispatch("gs:execute:X1", {LyingKey(): object()},
                       owner_ok=True)
    assert res.handled is False and "unknown alert" in res.message
    assert handler.calls == []


# ------------------------------------------------ degenerate payloads

@pytest.mark.parametrize("text", [
    "/pause\u202e", "/pause\ud800", "/pause\u200b", "/pause\x00",
    "/status\n/pause", "/pause\r\n/status", "／pause",
    "/pause\u0301", "\u202e/pause",
])
def test_degenerate_command_text_mirror_silence(text):
    calls = []
    router = _router(calls)
    assert router.dispatch(_upd(text, MIRROR),
                           C.CommandContext()) == (None, None)
    assert calls == []


def test_owner_unknown_command_echo_cleaned_bounded():
    calls = []
    router = _router(calls, owner_chat_id=GROUP, owner_user_id=OWNER)
    res, chat = router.dispatch(
        _upd("/status\u202e\ud800" + "x" * 5000, OWNER, chat=GROUP,
             ctype="supergroup"), C.CommandContext())
    assert chat == str(OWNER)
    assert "\u202e" not in res.text and "\ud800" not in res.text
    assert len(res.text) < 200


def test_huge_text_and_shape_fail_closed():
    calls = []
    denied = []
    router = _router(calls, on_denied=lambda c, s, t: denied.append(t))
    assert router.dispatch(_upd("/pause " + "x" * 200000, OWNER),
                           C.CommandContext()) == (None, None)
    assert router.dispatch(_upd("/status " + "x" * 200000, MIRROR),
                           C.CommandContext()) == (None, None)
    assert router.dispatch(_upd("hello " + "x" * 200000, MIRROR),
                           C.CommandContext()) == (None, None)
    assert calls == []
    assert all(len(t) <= 8192 for t in denied)
    upd = _upd("/pause", OWNER)
    upd["message"].update({f"k{i}": i for i in range(5000)})
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    assert calls == []


def test_huge_ids_and_callback_payloads():
    handler = _Handler()
    reg = CallbackRegistry()
    reg.register(handler)
    for data in ("gs:execute:" + "A" * 100000,
                 "gs:execute:X\ud800", "gs:execute:X\u202e",
                 "gs:execute:X\nY", "gs:EXECUTE:X1",
                 "gs:execute:", "gs::X1", None, 123, b"gs:execute:X1"):
        assert reg.dispatch(data, {"X1": object()},
                            owner_ok=True).handled is False, data
    assert handler.calls == []
    with pytest.raises(ValueError):
        make_callback_data(AlertAction.EXECUTE, "X" * 100000)


def test_make_callback_data_evil_echo_bounded():
    class Evil:
        def __str__(self):
            raise RuntimeError("str boom")

    with pytest.raises(ValueError):
        make_callback_data(Evil(), "X1")
    with pytest.raises(ValueError):
        make_callback_data(AlertAction.EXECUTE, Evil())


def test_result_huge_photo_and_document_refused():
    res = C.CommandResult(photo=b"x" * 10_000_001)
    assert res.photo is None and "invalid photo" in res.text
    res = C.CommandResult(document="/tmp/" + "a" * 100000)
    assert res.document is None and "invalid document" in res.text
    res = C.CommandResult(text="token=" + "s" * 200000)
    assert "ssss" not in res.text and len(res.text) <= 100_000


def test_callback_result_cleaning():
    res = CB.CallbackResult(
        True, AlertAction.EXECUTE, "X\u202e1\ud800",
        "a\u202eb\ud800c token=supersecretvalue " + "y" * 5000)
    assert "\u202e" not in res.message and "\ud800" not in res.message
    assert "supersecretvalue" not in res.message
    assert len(res.message) <= 1000
    assert "\u202e" not in (res.alert_id or "")


def test_normalize_updates_duplicate_and_cap():
    ups = [{"update_id": 3}, {"update_id": 1}, {"update_id": 3},
           {"update_id": 2}, {"update_id": "4"}, {"update_id": True}]
    assert [u["update_id"] for u in C.normalize_updates(ups, 0)] == [
        1, 2, 3]
    assert C.normalize_updates(ups, 3)[0]["update_id"] == 3


def test_registry_subclass_without_super_init_still_claims():
    class Reg(CallbackRegistry):
        def __init__(self):
            self._h = None

    handler = _Handler()
    reg = Reg()
    reg.register(handler)
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is True
    assert reg.dispatch("gs:execute:X1", {"X1": object()},
                        owner_ok=True).handled is False
    assert handler.calls == [AlertAction.EXECUTE]


def test_handler_refusal_reply_releases_claim_for_retry():
    # The execution handler rolls its own claim back on a guard
    # refusal ("a retry after a guard refusal still trades");
    # the registry claim must not re-arm that refusal forever.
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
    # Outcome-unknown keeps the claim: the order may have filled.
    handler2 = _Handler(
        reply="⛔ EXECUTE outcome unknown — duplicate tap blocked")
    reg2 = CallbackRegistry()
    reg2.register(handler2)
    reg2.dispatch("gs:execute:X1", {"X1": object()}, owner_ok=True)
    assert reg2.dispatch("gs:execute:X1", {"X1": object()},
                         owner_ok=True).handled is False
    assert handler2.calls == [AlertAction.EXECUTE]
