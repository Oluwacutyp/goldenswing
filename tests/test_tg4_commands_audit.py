"""tg4 audit: reply routing inversion, callback authority, journal
full-scan refusal, exception redaction, backtest arg parsing,
authority shapes, fmt injection/overflow, CommandResult validation,
recipient /start literal-only, registry validation, snapshot/report
shape honesty, edited-mutating denied trace."""
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts.callbacks import (
    AlertAction,
    CallbackRegistry,
    make_callback_data,
)
from goldenswing.alerts.commands import (
    CommandContext,
    CommandResult,
    CommandRouter,
    command,
    fmt_code,
    fmt_feed_line,
    fmt_pnl,
    fmt_progress,
    fmt_r,
    format_backtest_report,
    is_owner_callback,
    parse_backtest_args,
    read_journal_records,
    start_backtest_from_args,
)

OWNER = 111
GROUP = -100123
RECIPIENT = 999
TOKEN = "123456789:AAEabcdefghijklmnopqrstuvwxyz0123456789"


def _upd(text, chat=OWNER, sender=OWNER, edited=False, **msg_kw):
    msg = {"message_id": 1, "date": 1, "text": text,
           "from": {"id": sender}, "chat": {"id": chat}}
    msg.update(msg_kw)
    return {"edited_message" if edited else "message": msg}


def _router(calls=None, handlers=None, **kw):
    calls = [] if calls is None else calls

    def handler(ctx, args):
        calls.append(args)
        return CommandResult(text="ok-secret")

    names = handlers or ("/help", "/start", "/menu", "/status",
                         "/trades", "/marketread", "/pause")
    registry = {name: ("d", handler) for name in names}
    kw.setdefault("owner_chat_id", str(OWNER))
    kw.setdefault("owner_user_id", str(OWNER))
    return CommandRouter(registry=registry, **kw)


# ------------------------------------------- 1 reply routing inversion
@pytest.mark.parametrize("cmd", ["/status", "/trades", "/marketread",
                                 "/pause", "/frobnicate"])
def test_nonpublic_reply_goes_to_owner_dm(cmd):
    res, chat = _router().dispatch(_upd(cmd, chat=GROUP),
                                   CommandContext())
    assert res is not None and chat == str(OWNER), cmd


@pytest.mark.parametrize("cmd", ["/help", "/start", "/menu"])
def test_public_reply_stays_in_asking_chat(cmd):
    res, chat = _router().dispatch(_upd(cmd, chat=GROUP),
                                   CommandContext())
    assert res is not None and chat == str(GROUP), cmd


def test_error_and_malformed_replies_go_to_owner_dm():
    def boom(ctx, args):
        raise RuntimeError("kablam")

    r = CommandRouter(
        owner_chat_id=str(OWNER), owner_user_id=str(OWNER),
        registry={"/boom": ("d", boom), "/junk": "junk",
                  "/badret": ("d", lambda c, a: "hi")})
    for cmd in ("/boom", "/junk", "/badret"):
        res, chat = r.dispatch(_upd(cmd, chat=GROUP), CommandContext())
        assert res is not None and chat == str(OWNER), cmd


def test_alias_reply_routing_follows_target():
    r = _router(aliases={"Status": "/status", "Help": "/help"})
    assert r.dispatch(_upd("Status", chat=GROUP),
                      CommandContext())[1] == str(OWNER)
    assert r.dispatch(_upd("Help", chat=GROUP),
                      CommandContext())[1] == str(GROUP)


# ---------------------------------------------- 2 callback authority
class _Handler:
    def __init__(self, reply="did it", exc=None):
        self.calls = []
        self.reply = reply
        self.exc = exc

    def handle(self, action, alert):
        self.calls.append(action)
        if self.exc is not None:
            raise self.exc
        return self.reply


def _registry(handler):
    reg = CallbackRegistry()
    reg.register(handler)
    return reg


def test_callback_dispatch_fail_closed_without_owner_verdict():
    handler = _Handler()
    reg = _registry(handler)
    data = make_callback_data(AlertAction.EXECUTE, "XAU1L")
    for kw in ({}, {"owner_ok": False}, {"owner_ok": None},
               {"owner_ok": "yes"}, {"owner_ok": 1}):
        res = reg.dispatch(data, {"XAU1L": object()}, **kw)
        assert res.handled is False, kw
        assert "not authorized" in res.message, kw
    assert handler.calls == []
    res = reg.dispatch(data, {"XAU1L": object()}, owner_ok=True)
    assert res.handled is True and handler.calls == [AlertAction.EXECUTE]


def test_callback_exception_redacted_and_bounded():
    handler = _Handler(exc=RuntimeError(
        f"POST https://api.telegram.org/bot{TOKEN}/sendMessage "
        + "x" * 5000))
    reg = _registry(handler)
    res = reg.dispatch(make_callback_data(AlertAction.SKIP, "XAU1L"),
                       {"XAU1L": object()}, owner_ok=True)
    assert res.handled is False
    assert TOKEN not in res.message and "AAEabc" not in res.message
    assert len(res.message) <= 340


def test_callback_reply_cleaned_and_bounded():
    handler = _Handler(reply="ok\x00\ud800" + "y" * 5000)
    res = _registry(handler).dispatch(
        make_callback_data(AlertAction.PAPER, "XAU1L"),
        {"XAU1L": object()}, owner_ok=True)
    assert res.handled is True
    assert "\x00" not in res.message and "\ud800" not in res.message
    assert len(res.message) <= 1000


# --------------------------------------- 3 journal full-scan refusal
class _IndexJournal:
    index_ready = True

    def __init__(self, size=10 ** 9):
        self._size = size
        self.records_called = False

    def refresh_index(self):
        return True

    def index_record_count(self):
        return 4242

    def index_bad_lines(self):
        return 3

    def index_last_record(self):
        return {"type": "close", "ts": "2026-01-01"}

    def size_bytes(self):
        return self._size

    def records(self):
        self.records_called = True
        raise AssertionError("full scan called")

    def records_with_health(self):
        self.records_called = True
        raise AssertionError("full scan called")


def test_health_uses_journal_summary_not_full_load(monkeypatch):
    monkeypatch.setattr(C, "_JOURNAL_FULL_SCAN_MAX_BYTES", 1024)
    journal = _IndexJournal()
    ctx = CommandContext(journal=journal,
                         feed_status={"ok": True})
    res = C._health(ctx, [])
    assert "4242" in res.text and journal.records_called is False


def test_read_journal_records_refuses_over_cap_even_index_ready(
        monkeypatch):
    monkeypatch.setattr(C, "_JOURNAL_FULL_SCAN_MAX_BYTES", 1024)
    journal = _IndexJournal()
    records, _bad, error = read_journal_records(
        CommandContext(journal=journal))
    assert records is None and error
    assert journal.records_called is False


def test_journal_summary_index_without_refresh():
    journal = _IndexJournal()
    journal.refresh_index = None
    count, bad, last, error = C.journal_summary(
        CommandContext(journal=journal))
    assert (count, bad, error) == (4242, 3, None)
    assert last["type"] == "close"


# ------------------------------------------ 4 exception redaction
def test_safe_exc_redacts_and_bounds():
    exc = RuntimeError(
        f"https://api.telegram.org/bot{TOKEN}/getUpdates " + "z" * 5000)
    out = C._safe_exc(exc)
    assert TOKEN not in out and len(out) <= 300
    assert out.startswith("RuntimeError:")


def test_handler_embedded_exceptions_redacted(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError(f"bot{TOKEN} " + "q" * 4000)

    monkeypatch.setattr(C, "build_harvest_bundle", boom)
    ctx = CommandContext(journal=object())
    res = C._harvest(ctx, [])
    assert TOKEN not in res.text and len(res.text) < 500

    monkeypatch.setattr(C, "build_state_bundle", boom)
    res = C._statebundle(CommandContext(), [])
    assert TOKEN not in res.text and len(res.text) < 500

    class _BadJournal:
        def records(self):
            raise RuntimeError(f"bot{TOKEN} " + "q" * 4000)

    _records, _bad, error = read_journal_records(
        CommandContext(journal=_BadJournal()))
    assert error and TOKEN not in error and len(error) <= 300


# ------------------------------------------- 5 backtest arg parsing
@pytest.mark.parametrize("args", [
    ["٣٠"], ["²"], ["30", "31"], ["30", "30"], ["sweep", "sweep"],
    ["fvg_limit", "inversion"], ["fvg_limit", "fvg_limit"],
    ["sweep", "fvg_limit"], [None], [30], "30",
])
def test_parse_backtest_args_rejects_junk_dup_conflict(args):
    _days, _pb, error = parse_backtest_args(args)
    assert error, args


def test_parse_backtest_args_huge_digits_capped_no_crash():
    assert parse_backtest_args(["9" * 5000]) == (90, None, None)
    assert parse_backtest_args(["0" * 5000 + "30"]) == (30, None, None)
    assert parse_backtest_args(["90", "sweep"]) == (90, None, None)
    assert parse_backtest_args(["200"]) == (90, None, None)


def test_parse_backtest_args_echo_bounded():
    _days, _pb, error = parse_backtest_args(["bogus" + "x" * 5000])
    assert error and len(error) < 400
    assert "x" * 200 not in error


def test_start_backtest_from_args_huge_and_unicode(monkeypatch):
    started = {}

    def fake_start(ctx, *, days, playbook, drop_back, d1_stale):
        started.update(days=days, playbook=playbook)
        return SimpleNamespace(), None

    monkeypatch.setattr(C, "start_backtest_job", fake_start)
    res = start_backtest_from_args(CommandContext(), ["9" * 5000],
                                   drop_back=False)
    assert started["days"] == 90 and "capped" in res.text
    res = start_backtest_from_args(CommandContext(), ["²"],
                                   drop_back=False)
    assert "unknown" in res.text


# ------------------------------------------------- 6 authority shapes
@pytest.mark.parametrize("msg_kw", [
    {"sender_chat": {"id": GROUP, "type": "supergroup"}},
    {"from": {"id": OWNER, "is_bot": True}},
])
def test_owner_refused_sender_chat_and_bot(msg_kw):
    calls = []
    res, _chat = _router(calls).dispatch(
        _upd("/status", **msg_kw), CommandContext())
    assert res is None and calls == []


@pytest.mark.parametrize("chat_type", ["group", "supergroup", "channel"])
def test_legacy_gate_requires_private_when_type_present(chat_type):
    calls = []
    r = _router(calls, owner_user_id=None)
    upd = _upd("/status", chat=OWNER, sender=OWNER)
    upd["message"]["chat"]["type"] = chat_type
    res, _chat = r.dispatch(upd, CommandContext())
    assert res is None and calls == []
    upd["message"]["chat"]["type"] = "private"
    res, _chat = r.dispatch(upd, CommandContext())
    assert res is not None and len(calls) == 1


def test_sender_keyed_group_type_still_owner():
    upd = _upd("/status", chat=GROUP, sender=OWNER)
    upd["message"]["chat"]["type"] = "supergroup"
    res, chat = _router().dispatch(upd, CommandContext())
    assert res is not None and chat == str(OWNER)


@pytest.mark.parametrize("query_kw", [
    {"sender_chat": {"id": GROUP}},
    {"from": {"id": OWNER, "is_bot": True}},
])
def test_callback_refused_sender_chat_and_bot(query_kw):
    query = {"id": "1", "from": {"id": OWNER},
             "message": {"chat": {"id": GROUP, "type": "supergroup"}}}
    query.update(query_kw)
    assert is_owner_callback({"callback_query": query},
                             str(GROUP), str(OWNER)) is False


def test_callback_legacy_requires_private_when_type_present():
    query = {"id": "1", "from": {"id": OWNER},
             "message": {"chat": {"id": OWNER, "type": "group"}}}
    assert is_owner_callback({"callback_query": query},
                             str(OWNER), None) is False
    query["message"]["chat"]["type"] = "private"
    assert is_owner_callback({"callback_query": query},
                             str(OWNER), None) is True


# ------------------------------------------------------ 7 fmt safety
def test_fmt_overflow_is_unknown_not_crash():
    assert "unknown" in fmt_r(10 ** 400)
    assert "unknown" in fmt_pnl(10 ** 400)
    assert fmt_progress(10 ** 400)
    assert fmt_code(10 ** 5000)


def test_fmt_code_sanitizes_injection():
    out = fmt_code("a`b\nc\rd\x00\ud800" + "x" * 5000)
    assert out.startswith("`") and out.endswith("`")
    assert out.count("`") == 2
    assert "\n" not in out and "\r" not in out and "\x00" not in out
    assert len(out) <= 600


def test_fmt_feed_line_sanitizes_reason_and_junk():
    line = fmt_feed_line(
        {"ok": False, "reason": "down\nFAKE `line` " + "x" * 5000},
        "2026-01-01\nFAKE", 10 ** 400)
    assert "\n" not in line and len(line) < 600
    assert fmt_feed_line("junk", None, None)
    line = fmt_feed_line({"ok": True}, None, None, tick_state="stale",
                         tick_age_s=10 ** 400)
    assert "never" in line


# ------------------------------------------- 8 CommandResult fields
def test_command_result_empty_is_named_failure():
    res = CommandResult()
    assert res.text and "no reply" in res.text
    res = CommandResult(text="   ")
    assert res.text and "no reply" in res.text
    res = CommandResult(text=123)
    assert res.text and "invalid" in res.text


def test_command_result_text_caption_clean_bound():
    res = CommandResult(text="hi\x00\ud800" + "x" * 200000,
                        caption="cap\x00" + "y" * 5000,
                        document=Path("/tmp/x.txt"))
    assert "\x00" not in res.text and "\ud800" not in res.text
    assert len(res.text) <= 100000
    assert len(res.caption) <= 1024


def test_command_result_document_photo_markup_validation():
    res = CommandResult(document=123)
    assert res.document is None and "invalid" in res.text
    res = CommandResult(document="a\x00b")
    assert res.document is None and "invalid" in res.text
    assert CommandResult(document="/tmp/x").document == "/tmp/x"
    assert CommandResult(document=Path("/tmp/x")).document == \
        Path("/tmp/x")
    res = CommandResult(photo=bytearray(b"png"), caption="c")
    assert res.photo == b"png"
    res = CommandResult(photo="png")
    assert res.photo is None and "invalid" in res.text
    res = CommandResult(text="ok", reply_markup="junk")
    assert res.reply_markup is None
    res = CommandResult(text="ok", reply_markup={
        "inline_keyboard": [[{"text": "A", "callback_data": "x" * 100},
                             {"text": "B", "callback_data": "mt5:cmd:/status"},
                             "junk"]]})
    buttons = res.reply_markup["inline_keyboard"][0]
    assert [b["text"] for b in buttons] == ["B"]


def test_command_result_caption_only_and_blank_text_with_doc():
    res = CommandResult(caption="only caption")
    assert res.text == "only caption"
    res = CommandResult(text="  ", document=Path("/tmp/x"),
                        caption="cap")
    assert res.text is None and res.document == Path("/tmp/x")


# ------------------------------------- 9 recipient /start literal
@pytest.fixture
def recipient_env(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", str(RECIPIENT))
    monkeypatch.delenv("GS_TELEGRAM_BOT_USERNAME", raising=False)


def test_recipient_start_literal_non_edited_only(recipient_env):
    r = _router(aliases={"Start": "/start"})
    for upd in (
            _upd("/start", chat=RECIPIENT, sender=RECIPIENT,
                 edited=True),
            _upd("Start", chat=RECIPIENT, sender=RECIPIENT),
            _upd("/start@GoldenSwingBot", chat=RECIPIENT,
                 sender=RECIPIENT),
            _upd("/status", chat=RECIPIENT, sender=RECIPIENT),
            _upd("/pause", chat=RECIPIENT, sender=RECIPIENT)):
        res, chat = r.dispatch(upd, CommandContext())
        assert (res, chat) == (None, None), upd
    res, chat = r.dispatch(
        _upd("/start payload", chat=RECIPIENT, sender=RECIPIENT),
        CommandContext())
    assert res is not None and "receive-only" in res.text
    assert chat == str(RECIPIENT)


def test_recipient_start_refused_bot_and_sender_chat(recipient_env):
    r = _router()
    for msg_kw in ({"sender_chat": {"id": GROUP}},
                   {"from": {"id": RECIPIENT, "is_bot": True}}):
        res, _chat = r.dispatch(
            _upd("/start", chat=RECIPIENT, sender=RECIPIENT, **msg_kw),
            CommandContext())
        assert res is None, msg_kw
    upd = _upd("/start", chat=RECIPIENT, sender=RECIPIENT)
    upd["message"]["chat"]["type"] = "group"
    assert r.dispatch(upd, CommandContext())[0] is None


# ---------------------------------------------- 10 registry names
def test_command_decorator_normalizes_and_refuses_duplicates():
    @command(" /Tg4Probe ", "probe")
    def _probe(ctx, args):
        return CommandResult(text="probe")

    try:
        assert "/tg4probe" in C.COMMANDS
        with pytest.raises(ValueError):
            command("/tg4probe", "again")(lambda c, a: None)
        with pytest.raises(ValueError):
            command("/TG4PROBE", "again")(lambda c, a: None)
    finally:
        C.COMMANDS.pop("/tg4probe", None)


@pytest.mark.parametrize("name", [
    "", "/", "status x", "/sta tus", "/status@bot", "/stätus",
    "/" + "x" * 33, None, 123, "/status\n/pause",
])
def test_command_decorator_refuses_unreachable_names(name):
    with pytest.raises(ValueError):
        command(name, "d")(lambda c, a: None)


def test_router_registry_normalizes_keys():
    handler = lambda c, a: CommandResult(text="ok")
    for key in ("/Status", "status", " /STATUS "):
        r = CommandRouter(owner_chat_id=str(OWNER),
                          owner_user_id=str(OWNER),
                          registry={key: ("d", handler)})
        res, _chat = r.dispatch(_upd("/status"), CommandContext())
        assert res is not None and res.text == "ok", key


def test_router_registry_refuses_duplicates_and_unreachable():
    handler = lambda c, a: CommandResult(text="ok")
    with pytest.raises(ValueError):
        CommandRouter(owner_chat_id=str(OWNER),
                      registry={"/status": ("d", handler),
                                "status": ("d", handler)})
    with pytest.raises(ValueError):
        CommandRouter(owner_chat_id=str(OWNER),
                      registry={"/sta tus": ("d", handler)})


def test_aliases_stripped_and_validated():
    calls = []
    r = _router(calls, aliases={"  Pause  ": " /pause ",
                                "Junk": "not-a-command",
                                "": "/pause"})
    res, _chat = r.dispatch(_upd("Pause"), CommandContext())
    assert res is not None and len(calls) == 1
    assert r.dispatch(_upd("Junk"), CommandContext()) == (None, None)
    with pytest.raises(ValueError):
        _router(aliases={"Pause": "/pause", " pause ": "/status"})


# ------------------------------------- 11 snapshot + backtest report
def test_snapshot_caps_newest_and_validates_shape(tmp_path):
    engine = tmp_path / "engine"
    engine.mkdir()
    snaps = [{"watermark": i, "snapshot_root": "ab" * 32,
              "chain_n": "cd" * 32} for i in range(50)]
    snaps += ["junk", {"watermark": "x"}, {"nope": 1}]
    (engine / "manifest.json").write_text(
        json.dumps({"snapshots": snaps}))
    ctx = CommandContext(journal_path=tmp_path / "j.jsonl")
    res = C._snapshot(ctx, [])
    assert "N=`49`" in res.text and "N=`40`" in res.text
    assert "N=`39`" not in res.text
    assert "invalid" in res.text or "omitted" in res.text


@pytest.mark.parametrize("manifest", [
    [], {"snapshots": {}}, {"snapshots": "junk"},
    {"snapshots": ["junk", 42]},
])
def test_snapshot_junk_shape_named_not_crash(tmp_path, manifest):
    engine = tmp_path / "engine"
    engine.mkdir()
    (engine / "manifest.json").write_text(json.dumps(manifest))
    ctx = CommandContext(journal_path=tmp_path / "j.jsonl")
    res = C._snapshot(ctx, [])
    assert res.text
    assert "empty" in res.text or "unreadable" in res.text \
        or "invalid" in res.text


def test_backtest_report_nan_and_junk_finite_or_unknown():
    report = {
        "window": {"ticks": "junk", "start": "2026\nFAKE",
                   "end_open": None},
        "trades": {"closed": "junk", "win_rate": math.nan,
                   "total_r": math.nan, "total_dollar": math.inf,
                   "profit_factor": math.inf,
                   "max_drawdown_r": "junk",
                   "open_at_end": None,
                   "open_at_end_unrealized_r": math.nan,
                   "avg_r": 10 ** 400},
        "per_playbook": {"pb`x\nFAKE": {"trades": "junk",
                                        "total_r": math.nan,
                                        "total_dollar": "junk"},
                         "junkpb": "not-a-dict"},
    }
    summary, _md = format_backtest_report(report, days=30,
                                         playbook=None, d1_stale=False)
    low = summary.lower()
    assert "nan" not in low and "inf" not in low.replace("∞", "")
    assert "unknown" in low
    assert "∞" in summary                     # PF inf is real
    assert "\nFAKE" not in summary
    summary2, _md2 = format_backtest_report(
        {"trades": {"profit_factor": math.nan}}, days=30,
        playbook=None, d1_stale=False)
    assert "nan" not in summary2.lower()
    assert "unknown" in summary2.lower()
    summary3, _md3 = format_backtest_report(
        "not-a-dict", days="junk", playbook=None, d1_stale=False)
    assert "unknown" in summary3.lower()


# ------------------------------------- 12 edited mutating trace
def test_edited_mutating_denied_trace_never_executes():
    calls, denied = [], []
    r = _router(calls, on_denied=lambda c, s, t: denied.append((c, s, t)))
    res, chat = r.dispatch(_upd("/pause", edited=True),
                           CommandContext())
    assert (res, chat) == (None, None) and calls == []
    assert len(denied) == 1 and denied[0][2] == "/pause"
    # Stranger edited mutating: traced too, still never runs.
    res, _chat = r.dispatch(
        _upd("/pause", chat=GROUP, sender=RECIPIENT, edited=True),
        CommandContext())
    assert res is None and calls == [] and len(denied) == 2
    # Edited read-only owner command still runs, no trace.
    res, _chat = r.dispatch(_upd("/status", edited=True),
                            CommandContext())
    assert res is not None and len(denied) == 2
