"""tg3 slice A audit: bot-suffix gate, recipient /start DM-only,
sensitive replies to owner DM, edited-message mutation guard,
strict mirror, id bounds, callback caps, API ok strictness,
junk-target refusal, mirror boundary + recipient parsing."""
import json
from types import SimpleNamespace

import pytest

from goldenswing.alerts.callbacks import (
    AlertAction,
    CallbackRegistry,
    make_callback_data,
    parse_callback_data,
)
from goldenswing.alerts.commands import (
    CommandContext,
    CommandResult,
    CommandRouter,
    _alert_recipient_ids,
    _valid_tg_id,
    is_owner_callback,
)
from goldenswing.alerts.telegram import ErrorDeduper, TelegramSender, mirror_worthy

OWNER = 111
GROUP = -100123
RECIPIENT = 999


def _upd(text, chat=OWNER, sender=OWNER, edited=False):
    msg = {"message_id": 1, "date": 1, "text": text,
           "from": {"id": sender}, "chat": {"id": chat}}
    return {"edited_message" if edited else "message": msg}


def _router(calls, **kw):
    def handler(ctx, args):
        calls.append(args)
        return CommandResult(text="ok")
    registry = {name: ("d", handler) for name in
                ("/status", "/db", "/harvest", "/help", "/pause",
                 "/set", "/start")}
    kw.setdefault("owner_chat_id", str(OWNER))
    kw.setdefault("owner_user_id", str(OWNER))
    return CommandRouter(registry=registry, **kw)


# ---------------------------------------------------------- 1 suffix
def test_other_bot_suffix_ignored(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)
    calls = []
    res, chat = _router(calls).dispatch(
        _upd("/status@OtherBot"), CommandContext())
    assert (res, chat) == (None, None) and calls == []


def test_suffix_must_match_configured_username(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_BOT_USERNAME", "GoldenSwingBot")
    calls = []
    r = _router(calls)
    for text in ("/status@goldenswingbot", "/status@GoldenSwingBot x",
                 "/status"):
        res, _ = r.dispatch(_upd(text), CommandContext())
        assert res is not None and res.text == "ok", text
    for text in ("/status@OtherBot", "/status@", "/status@GoldenSwing"):
        res, chat = r.dispatch(_upd(text), CommandContext())
        assert (res, chat) == (None, None), text
    assert len(calls) == 3


def test_suffix_ignored_when_no_username_configured(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)
    calls = []
    res, _ = _router(calls).dispatch(
        _upd("/status@GoldenSwingBot"), CommandContext())
    assert res is None and calls == []


def test_bot_username_constructor_param(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_BOT_USERNAME", "EnvBot")
    calls = []
    r = _router(calls, bot_username="@MyBot")
    assert r.dispatch(_upd("/status@mybot"), CommandContext())[0]
    assert r.dispatch(_upd("/status@EnvBot"), CommandContext())[0] is None


# ------------------------------------------------- 2 recipient /start
def test_recipient_start_only_in_own_dm(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", str(RECIPIENT))
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)
    r = _router([])
    res, chat = r.dispatch(_upd("/start", chat=GROUP, sender=RECIPIENT),
                           CommandContext())
    assert (res, chat) == (None, None)
    res, chat = r.dispatch(
        _upd("/start", chat=RECIPIENT, sender=RECIPIENT),
        CommandContext())
    assert res is not None and "receive-only" in res.text
    assert chat == str(RECIPIENT)


# ------------------------------------------- 3 sensitive reply routing
@pytest.mark.parametrize("cmd", ["/db", "/harvest", "/status"])
def test_sensitive_reply_goes_to_owner_dm(cmd):
    calls = []
    res, chat = _router(calls).dispatch(
        _upd(cmd, chat=GROUP), CommandContext())
    assert res is not None and chat == str(OWNER)


def test_nonsensitive_reply_stays_in_asking_chat():
    res, chat = _router([]).dispatch(_upd("/help", chat=GROUP),
                                     CommandContext())
    assert res is not None and chat == str(GROUP)


# ------------------------------------------------------- 4 edited msgs
@pytest.mark.parametrize("cmd", ["/pause", "/set key 1", "/db",
                                 "/harvest", "/frobnicate"])
def test_edited_mutating_command_not_reexecuted(cmd):
    calls = []
    res, chat = _router(calls).dispatch(
        _upd(cmd, edited=True), CommandContext())
    assert (res, chat) == (None, None) and calls == []


def test_edited_readonly_command_still_runs():
    calls = []
    res, chat = _router(calls).dispatch(
        _upd("/status", edited=True), CommandContext())
    assert res is not None and chat == str(OWNER) and len(calls) == 1


def test_edited_alias_to_mutating_not_reexecuted():
    calls = []
    r = _router(calls, aliases={"Pause": "/pause"})
    res, _ = r.dispatch(_upd("Pause", edited=True), CommandContext())
    assert res is None and calls == []
    res, _ = r.dispatch(_upd("Pause"), CommandContext())
    assert res is not None and len(calls) == 1


# ------------------------------------------------------------- sender
class _Resp:
    def __init__(self, body=None, status=200):
        self.status_code = status
        self.headers = {"content-type": "application/json"}
        self._body = {"ok": True, "result": {"message_id": 7}} \
            if body is None else body

    def json(self):
        return self._body


class _Session:
    def __init__(self, body=None, status=200):
        self.calls = []
        self._body, self._status = body, status

    def post(self, url, json=None, data=None, files=None, timeout=None):
        self.calls.append((url, json or data or {}))
        return _Resp(self._body, self._status)

    @property
    def chats(self):
        return [str(p.get("chat_id")) for _u, p in self.calls]


def _sender(monkeypatch, session=None, extra=str(RECIPIENT)):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", extra)
    return TelegramSender(bot_token="tok", chat_id=str(OWNER),
                          session=session or _Session(),
                          max_retries=0, sleeper=lambda s: None)


# ---------------------------------------------- 5 strict mirror + send
@pytest.mark.parametrize("junk", [1, "yes", [True], 1.0])
def test_mirror_must_be_exactly_true(monkeypatch, junk, tmp_path):
    sess = _Session()
    s = _sender(monkeypatch, sess)
    doc = tmp_path / "r.txt"
    doc.write_text("x")
    s.send_text("MT5 FILL pb ticket 1", mirror=junk)
    s.send_photo(b"png", "MT5 FILL pb ticket 1", mirror=junk)
    s.send_document(doc, caption="MT5 FILL pb", mirror=junk)
    assert sess.chats == [str(OWNER)] * 3


def test_mirror_true_fans_out(monkeypatch):
    sess = _Session()
    _sender(monkeypatch, sess).send_text("MT5 FILL pb", mirror=True)
    assert sess.chats == [str(OWNER), str(RECIPIENT)]


def _alert(text):
    return SimpleNamespace(alert_id="XAU1L", text=text,
                           chart_png=b"png")


def test_send_alert_gated_by_mirror_worthy(monkeypatch):
    sess = _Session()
    s = _sender(monkeypatch, sess)
    s.send(_alert("📅 daily recap"))
    assert sess.chats == [str(OWNER)]
    sess.calls.clear()
    s.send(_alert("✅ TAKE — ob LONG"))
    assert sess.chats == [str(OWNER), str(RECIPIENT)]


# ------------------------------------------------------- 6 id bounds
def test_valid_tg_id_bounds_and_ascii():
    assert _valid_tg_id(2**63 - 1) == str(2**63 - 1)
    assert _valid_tg_id(-(2**63)) == str(-(2**63))
    assert _valid_tg_id(2**63) is None
    assert _valid_tg_id(-(2**63) - 1) is None
    assert _valid_tg_id(10**5000) is None          # no crash
    assert _valid_tg_id("9" * 5000) is None        # no crash
    assert _valid_tg_id("١٢٣") is None       # Arabic-Indic digits
    assert _valid_tg_id("１２３") is None       # fullwidth digits
    assert _valid_tg_id("+111") == "111"
    assert _valid_tg_id(" 00111 ") == "111"
    assert _valid_tg_id("-100123") == "-100123"
    assert _valid_tg_id("1_1") is None
    assert _valid_tg_id(True) is None
    assert _valid_tg_id(0) is None


# ------------------------------------------- 7 callback owner gate
def test_owner_callback_group_chat_only_fail_closed():
    upd = {"callback_query": {"id": "1", "from": {"id": GROUP},
                              "message": {"chat": {"id": GROUP}}}}
    assert is_owner_callback(upd, str(GROUP), None) is False


def test_owner_callback_chat_only_needs_message_chat():
    base = {"id": "1", "from": {"id": OWNER}}
    assert is_owner_callback({"callback_query": dict(base)},
                             str(OWNER), None) is False
    upd = {"callback_query": {**base, "message": {"chat": {"id": GROUP}}}}
    assert is_owner_callback(upd, str(OWNER), None) is False
    upd = {"callback_query": {**base, "message": {"chat": {"id": OWNER}}}}
    assert is_owner_callback(upd, str(OWNER), None) is True
    # Sender-keyed mode unchanged: owner tap in a group counts.
    upd = {"callback_query": {**base, "message": {"chat": {"id": GROUP}}}}
    assert is_owner_callback(upd, str(GROUP), str(OWNER)) is True


# ------------------------------------------------- 8 callback parsing
def test_parse_callback_data_caps_and_junk_ids():
    with pytest.raises(ValueError):
        parse_callback_data("gs:skip:" + "x" * 60)     # > 64 bytes
    for bad in ("gs:skip:a b", "gs:skip:a\tb", "gs:skip:a\x00b",
                "gs:skip: a", "gs:skip:a\nb"):
        with pytest.raises(ValueError):
            parse_callback_data(bad)
    for bad_id in ("a b", "a\x00b", " a"):
        with pytest.raises(ValueError):
            make_callback_data(AlertAction.SKIP, bad_id)
    assert parse_callback_data("gs:skip:XAU1L") == \
        (AlertAction.SKIP, "XAU1L")


def test_unknown_alert_result_truncated():
    reg = CallbackRegistry()
    alert_id = "x" * 50
    result = reg.dispatch(f"gs:skip:{alert_id}", {})
    assert result.handled is False
    assert alert_id not in result.message
    assert len(result.message) < 80


# --------------------------------------------- 9 API ok / junk shapes
@pytest.mark.parametrize("body", [{"ok": 1, "result": {"message_id": 1}},
                                  {"ok": "true", "result": {}},
                                  {"result": {"message_id": 1}}])
def test_api_ok_must_be_exactly_true(monkeypatch, body):
    s = _sender(monkeypatch, _Session(body=body))
    assert s.send_text("hello").delivered is False


@pytest.mark.parametrize("result", [None, "junk", [1], 5])
def test_api_result_junk_no_crash(monkeypatch, result):
    s = _sender(monkeypatch, _Session(body={"ok": True,
                                            "result": result}))
    assert s.send_text("hello").delivered is True


def test_skill_attempt_ok_must_be_exactly_true(monkeypatch):
    s = _sender(monkeypatch)
    proc = SimpleNamespace(stdout=json.dumps({"ok": 1, "result": None}),
                           stderr="")
    monkeypatch.setattr("subprocess.run", lambda *a, **k: proc)
    ok, _info = s._skill_attempt("https://x/sendMessage", {})
    assert ok is False
    proc.stdout = json.dumps({"ok": True, "result": None})
    ok, _info = s._skill_attempt("https://x/sendMessage", {})
    assert ok is True


def test_send_none_refused_not_crash(monkeypatch):
    sess = _Session()
    s = _sender(monkeypatch, sess)
    for junk in (None, "text", 42):
        res = s.send(junk)
        assert res.delivered is False
    assert sess.calls == []


@pytest.mark.parametrize("window", [True, "60", 0, -5, float("nan"),
                                    float("inf"), None])
def test_error_deduper_window_strict(window):
    assert ErrorDeduper(window_seconds=window).window_seconds == 600.0


def test_error_deduper_window_valid():
    assert ErrorDeduper(window_seconds=60).window_seconds == 60.0
    assert ErrorDeduper(window_seconds=0.5).window_seconds == 1.0  # tg4 floor


# ------------------------------------------ 10 junk explicit target
@pytest.mark.parametrize("junk", ["None", 0, False, 111.0, "x",
                                  10**30, ""])
def test_junk_explicit_chat_id_refused_never_owner(
        monkeypatch, junk, tmp_path):
    sess = _Session()
    s = _sender(monkeypatch, sess)
    doc = tmp_path / "r.txt"
    doc.write_text("x")
    assert s.send_text("hi", chat_id=junk).delivered is False
    assert s.send_photo(b"png", "hi", chat_id=junk).delivered is False
    assert s.send_document(doc, chat_id=junk).delivered is False
    assert sess.calls == []


def test_valid_explicit_group_target_sends_there(monkeypatch):
    sess = _Session()
    s = _sender(monkeypatch, sess)
    assert s.send_text("hi", chat_id=str(GROUP)).delivered is True
    assert sess.chats == [str(GROUP)]


# --------------------------------- 11 mirror boundary + recipients
@pytest.mark.parametrize("text,want", [
    ("MT5 FILL pb +1 0.01 lots @ 1.0 (ticket 2)", True),
    ("MT5 FILL: ticket 2", True),
    ("MT5 FILL", True),
    ("MT5 CLOSE pb -1", True),
    ("MT5 LAYER STOP pb ticket 2", True),
    ("MT5 PANIC CLOSE pb ticket 2", True),
    ("GOLD · BUY — LOW RISK", True),
    ("✅ TAKE — ob LONG", True),
    ("MT5 FILL!evil", False),
    ("MT5 FILL-evil", False),
    ("MT5 FILL\tevil", False),
    ("MT5 FILLER junk", False),
    ("✅ TAKE—ob", False),
    ("✅ TAKEOVER", False),
    ("GOLD ·BUY", False),
    ("MT5 engine started", False),
    ("📅 daily recap", False),
])
def test_mirror_prefix_boundary(text, want):
    assert mirror_worthy(text) is want


def test_recipient_config_separators_and_no_groups(monkeypatch):
    raw = "999; 888,777\t666 -100123 ,; 999"
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", raw)
    s = TelegramSender(bot_token="tok", chat_id=str(OWNER),
                       session=_Session(), sleeper=lambda s: None)
    assert s.extra_chat_ids == ["999", "888", "777", "666"]
    assert _alert_recipient_ids() == {"999", "888", "777", "666"}


def test_mirror_signal_header_mirrors_unknown_does_not():
    from goldenswing.alerts.telegram import mirror_worthy
    assert mirror_worthy("🟢 ▲ LONG XAUUSD — score 80")
    assert mirror_worthy("🔴 ▼ SHORT XAUUSD — score 80")
    assert not mirror_worthy("⚪ • UNKNOWN XAUUSD — score unknown")
    assert not mirror_worthy("🟢 ▲ LONGX fake")


def test_candidates_wrapper_forwards_exit_mode():
    # STATE-5 ladder arm was unreachable: wrapper dropped kwargs.
    import inspect

    from goldenswing.playbooks.narrative import NarrativePlaybook
    src = inspect.signature(NarrativePlaybook.candidates)
    assert "exit_mode" in src.parameters
