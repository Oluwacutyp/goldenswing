"""tg5c audit: dispatch / polling / transport / render degenerate shapes.

Failing-first pins for: poison update_ids wedging the offset,
junk poll-success shapes masking a dead poller, bot-token leak
through transport errors, live-page hub HTML injection, invalid
button grids riding edits, and edit/send failures swallowed as
success.  Composed rehearsals use fake transports only.
"""
from __future__ import annotations

import json
import os
import sys
import types
from types import SimpleNamespace

import pytest

from goldenswing.alerts.commands import (
    CommandResult,
    _clean_reply_markup,
    next_button_rows,
    normalize_updates,
)
from goldenswing.alerts.telegram import _markup_json
from goldenswing.execution.live_pages import build_live_pages

TOKEN = "123456:ABC-DEF1234567890abcdefXYZ"
STATUS = (
    "📊 Title <b>INJECT</b> & <script>\nintro <i>x</i>\n"
    "📡 Feed\nfeed <b>bold</b> & a<b\n"
    "📈 Engine\nengine line")


def _runner():
    from goldenswing.execution.mt5_runner import MT5Runner
    r = object.__new__(MT5Runner)
    r.journal = SimpleNamespace(
        notes=[], log_note=lambda m: r.journal.notes.append(m))
    return r


# ---------------------------------------------------------- normalize
def test_normalize_poison_update_ids_dropped():
    batch = [{"update_id": 10 ** 400}, {"update_id": 5},
             {"update_id": 2 ** 63}, {"update_id": -1},
             {"update_id": 2 ** 63 - 1}]
    got = [u["update_id"] for u in normalize_updates(batch, 0)]
    # A huge id must not advance the offset past every real id
    # (wedging the poller / suppressing all future commands).
    assert got == [5, 2 ** 63 - 1]


def test_normalize_junk_offset_confirms_nothing():
    for offset in (10 ** 400, 2 ** 63 + 1, -5, "9", True, None, 1.5):
        got = normalize_updates([{"update_id": 5}], offset)
        assert [u["update_id"] for u in got] == [5], offset


# ---------------------------------------------------------- poll error
@pytest.mark.parametrize("res", [
    {"ok": True, "result": "junk"},
    {"ok": True, "result": {"x": 1}},
    {"ok": True},
    {"result": "junk"},
    {"result": None},
    {"ok": 1, "result": []},
    {"ok": "true", "result": []},
])
def test_poll_junk_success_shape_is_failure(res):
    assert _runner()._tg_poll_error(res) is not None


def test_poll_error_sanitizes_description_and_code():
    r = _runner()
    err = r._tg_poll_error({"ok": False, "error_code": "409",
                            "description": "conflict"})
    assert "409 Conflict" in err
    err = r._tg_poll_error({"ok": False, "error_code": 400,
                            "description": {"a": "x" * 5000}})
    assert len(err) < 400 and "xxxx" not in err
    err = r._tg_poll_error(
        {"ok": False, "description": f"leaked bot{TOKEN} here"})
    assert TOKEN not in err and len(err) < 400


# ---------------------------------------------------------- _tg_api
def _fake_requests(monkeypatch, get=None, post=None):
    fake = types.ModuleType("requests")
    fake.get = get or (lambda url, params=None, timeout=None:
                       SimpleNamespace(json=lambda: {"ok": True,
                                                     "result": []}))
    fake.post = post or (lambda url, data=None, timeout=None:
                         SimpleNamespace(json=lambda: {"ok": True}))
    monkeypatch.setitem(sys.modules, "requests", fake)
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", TOKEN)
    return fake


def test_tg_api_transport_error_never_leaks_token(monkeypatch):
    def boom(url, params=None, timeout=None):
        raise RuntimeError(f"pool failed for {url}?offset=1")
    _fake_requests(monkeypatch, get=boom)
    res = _runner()._tg_api("getUpdates", {"offset": 1, "timeout": 0})
    assert res["ok"] is False
    assert TOKEN not in json.dumps(res)


def test_tg_api_junk_method_payload_token_refused(monkeypatch):
    calls = []
    _fake_requests(
        monkeypatch,
        post=lambda url, data=None, timeout=None:
            calls.append(url) or SimpleNamespace(
                json=lambda: {"ok": True}))
    r = _runner()
    for method, payload in [("../sendMessage", {}), ("", {}),
                            (None, {}), ("sendMessage", None),
                            ("sendMessage", "junk")]:
        res = r._tg_api(method, payload)
        assert isinstance(res, dict) and res.get("ok") is False
    assert calls == []
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "a/b c?d#e")
    monkeypatch.setattr(os.path, "isfile", lambda p: False)
    res = r._tg_api("sendMessage", {"chat_id": "1", "text": "x"})
    assert res.get("ok") is not True and calls == []


def test_tg_api_non_dict_json_is_error_dict(monkeypatch):
    _fake_requests(monkeypatch, post=lambda url, data=None, timeout=None:
                   SimpleNamespace(json=lambda: ["not", "a", "dict"]))
    res = _runner()._tg_api("sendMessage", {"chat_id": "1"})
    assert isinstance(res, dict) and res.get("ok") is False


def test_tg_api_429_retried_once_honouring_retry_after(monkeypatch):
    bodies = [{"ok": False, "error_code": 429,
               "description": "slow down",
               "parameters": {"retry_after": 2}},
              {"ok": True, "result": {"message_id": 7}}]
    calls = []

    def post(url, data=None, timeout=None):
        calls.append(url)
        body = bodies.pop(0)
        return SimpleNamespace(json=lambda: body)
    _fake_requests(monkeypatch, post=post)
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    res = _runner()._tg_api("editMessageText",
                            {"chat_id": "1", "message_id": 5,
                             "text": "x"})
    assert res["ok"] is True and len(calls) == 2
    assert sleeps and 0 < sleeps[0] <= 5


def test_tg_api_429_huge_retry_after_not_slept_or_retried(monkeypatch):
    calls = []

    def post(url, data=None, timeout=None):
        calls.append(url)
        return SimpleNamespace(json=lambda: {
            "ok": False, "error_code": 429,
            "parameters": {"retry_after": 10 ** 9}})
    _fake_requests(monkeypatch, post=post)
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    res = _runner()._tg_api("sendMessage", {"chat_id": "1", "text": "x"})
    assert res["ok"] is False and len(calls) == 1 and sleeps == []


# ---------------------------------------------------------- live pages
def test_live_page_hub_html_is_escaped():
    pages = build_live_pages(STATUS, command="/status")
    assert pages
    hub = pages[0].html
    assert "<script>" not in hub and "<b>INJECT</b>" not in hub
    assert "&lt;script&gt;" in hub and "&amp;" in hub
    for page in pages:
        assert len(page.html) <= 4096
        assert _markup_json(page.reply_markup) is not None


def test_live_pages_junk_inputs_never_crash():
    assert build_live_pages(123, command="/status") is None
    assert build_live_pages(STATUS, command=123) is None
    assert build_live_pages(STATUS, command="/status\ud800") is None
    assert build_live_pages(STATUS, command="/sta\ntus") is None
    assert build_live_pages(None, command=None) is None


def test_live_page_labels_cleaned():
    text = ("📊 T\nx\n📡 A\ud800\nline\n"
            "📈 B\x00\x1b[31mRED\nz")
    pages = build_live_pages(text, command="/status")
    labels = [b["text"] for row in
              pages[0].reply_markup["inline_keyboard"] for b in row]
    assert all("\ud800" not in t and "\x00" not in t
               and "\x1b" not in t for t in labels)
    assert _markup_json(pages[0].reply_markup) is not None


def test_live_pages_many_sections_falls_back_not_invalid_grid():
    text = "📊 T\nintro\n" + "\n".join(
        f"📡 Sec{i}\nbody {i}" for i in range(80))
    # 81 buttons / 41 rows: over the grid caps, so
    # no page view (caller falls back to the split send).
    assert build_live_pages(text, command="/status") is None


def test_live_pages_junk_base_markup_dropped_not_propagated():
    for base in ({"inline_keyboard": "abc"},
                 {"inline_keyboard": ["ab"]},
                 {"inline_keyboard": [[{"text": "x"}]] * 100},
                 {"inline_keyboard": [[
                     {"text": "x\ud800", "callback_data": "y"}]]},
                 {"inline_keyboard": [[
                     {"text": "x", "callback_data": "y",
                      "url": "https://example.com"}]]},
                 "junk", 123):
        pages = build_live_pages(STATUS, command="/status",
                                 base_markup=base)
        assert pages, base
        for page in pages:
            assert _markup_json(page.reply_markup) is not None


def test_live_pages_base_buttons_not_aliased():
    base = {"inline_keyboard": [[{"text": "Go",
                                  "callback_data": "mt5:refresh"}]]}
    pages = build_live_pages(STATUS, command="/status",
                             base_markup=base)
    pages[0].reply_markup["inline_keyboard"][0][0]["text"] = "MUT"
    assert base["inline_keyboard"][0][0]["text"] == "Go"
    assert pages[1].reply_markup["inline_keyboard"][0][0][
        "text"] == "Go"


def test_send_live_page_plain_text_no_literal_tags():
    r = _runner()
    pages = build_live_pages(STATUS, command="/status")
    sent = []

    class Sender:
        def send_text(self, text, silent=False, reply_markup=None,
                      chat_id=None):
            sent.append(text)
            return SimpleNamespace(delivered=True, detail="ok")
    assert r._send_live_page(Sender(), pages[0], chat_id="111") is None
    # No RENDERED tags ride into the re-render (they would show
    # literal); the literal content survives as plain text.
    assert "<b>📊" not in sent[0] and "&lt;" not in sent[0]
    assert "<b>INJECT</b>" in sent[0]


# ---------------------------------------------------------- edit honesty
def test_edit_failure_falls_back_to_fresh_send():
    r = _runner()
    r._tg_api = lambda m, p: {"ok": False, "error_code": 400,
                              "description": "message to edit not found"}
    replies = []
    r._reply_command = lambda result, command=None, chat_id=None: \
        replies.append((result, chat_id))
    out = r._edit_command_result("111", 5, CommandResult(text="hello"),
                                 command="/status")
    assert replies and replies[0][0].text == "hello"
    assert out and "new message" in out


def test_edit_not_modified_is_success_no_fallback():
    r = _runner()
    r._tg_api = lambda m, p: {
        "ok": False, "error_code": 400,
        "description": "Bad Request: message is not modified"}
    replies = []
    r._reply_command = lambda *a, **k: replies.append(a)
    r._edit_command_result("111", 5, CommandResult(text="hello"),
                           command="/status")
    assert replies == []


def test_page_edit_failure_falls_back_not_claims_title():
    r = _runner()
    r._tg_api = lambda m, p: {"ok": False, "error_code": 429,
                              "description": "slow down"}
    replies = []
    r._reply_command = lambda result, command=None, chat_id=None: \
        replies.append(result)
    long = ("📊 T\nintro\n📡 Feed\n" + "feed line here\n" * 400
            + "📈 Engine\n" + "engine line\n" * 400)
    out = r._edit_command_result("111", 5, CommandResult(text=long),
                                 command="/status")
    assert replies, "failed page edit must still deliver the content"
    assert out and "new message" in out


def test_staging_send_failure_answered_honestly():
    r = _runner()
    r._get_command_router = lambda: SimpleNamespace(
        owner_chat_id="111", owner_user_id="111")
    r.request_confirm = lambda action: "tok123"
    answers = []

    def api(method, payload):
        if method == "answerCallbackQuery":
            answers.append(payload["text"])
            return {"ok": True}
        return {"ok": False, "error_code": 403,
                "description": "bot was blocked"}
    r._tg_api = api
    upd = {"update_id": 1, "callback_query": {
        "id": "q1", "from": {"id": 111}, "data": "mt5:pause",
        "message": {"message_id": 5, "chat": {"id": 111}}}}
    r._handle_callback_query(upd, {})
    assert answers and "Confirm to" not in answers[-1]
    assert "could not" in answers[-1].lower()


# ---------------------------------------------------------- poll composed
def _mt5_poller(batch, offset):
    r = _runner()
    r.cfg = SimpleNamespace(poll_commands=True,
                            poll_interval_seconds=0)
    r._last_poll = 0.0
    r._tg_offset = offset
    r._tg_synced = True
    r._telegram_available = lambda: True
    r._tg_api = lambda m, p: {"ok": True, "result": batch}
    r._record_poll_success = lambda: None
    r._record_poll_failure = lambda e: None
    r._count_poll = lambda n: None
    r._report_first_poll = lambda n=0: None
    r._get_command_router = lambda: object()
    r._command_context = lambda: object()
    dispatched = []
    r._dispatch_command_with_ack = \
        lambda upd, ctx, router: dispatched.append(upd["update_id"])
    r._handle_callback_query = \
        lambda upd, stats: dispatched.append(upd["update_id"])
    return r, dispatched


def test_poll_mutated_junk_offset_recovers():
    batch = [{"update_id": 11, "message": {"text": "/status"}},
             {"update_id": 12, "message": {"text": "/status"}}]
    for junk in ("junk", None, True, 10 ** 400, -3, 1.5):
        r, dispatched = _mt5_poller(batch, junk)
        r._poll_telegram_commands_inner()
        assert dispatched == [11, 12], junk
        assert r._tg_offset == 13


def test_poll_poison_batch_dispatches_real_once():
    batch = [{"update_id": 10 ** 400, "message": {"text": "/pause"}},
             {"update_id": 11, "message": {"text": "/status"}},
             {"update_id": 11, "message": {"text": "/status"}},
             "junk", {"no_id": 1}, {"update_id": "12"}]
    r, dispatched = _mt5_poller(batch, 0)
    r._poll_telegram_commands_inner()
    assert dispatched == [11] and r._tg_offset == 12
    # Next poll with the real next id still dispatches (not wedged).
    r._tg_api = lambda m, p: {"ok": True, "result": [
        {"update_id": 12, "message": {"text": "/status"}}]}
    r._poll_telegram_commands_inner()
    assert dispatched == [11, 12]


# ---------------------------------------------------------- button grids
def test_markup_json_rejects_control_token_and_bad_url_buttons():
    bad = [
        {"inline_keyboard": [[{"text": "a\x00b",
                               "callback_data": "x"}]]},
        {"inline_keyboard": [[{"text": f"bot{TOKEN}",
                               "callback_data": "x"}]]},
        {"inline_keyboard": [[{"text": "x",
                               "callback_data": "a\x1bb"}]]},
        {"inline_keyboard": [[{"text": "x",
                               "url": "javascript:alert(1)"}]]},
        {"inline_keyboard": [[{"text": "x", "url": "data:text/html,hi"}]]},
        {"keyboard": [[{"text": "x"}]],
         "input_field_placeholder": "a\x00b"},
    ]
    for markup in bad:
        assert _markup_json(markup) is None, markup
    good = {"inline_keyboard": [[{"text": "x",
                                  "url": "https://example.com"}]]}
    assert _markup_json(good) is not None


def test_next_button_rows_bounded_grid():
    rows = next_button_rows(*[f"/cmd{i}" for i in range(100)])
    assert len(rows) <= 13
    assert sum(len(r) for r in rows) <= 25
    assert rows[-1][0]["callback_data"] == "mt5:cmd:/status"


def test_clean_reply_markup_bounded_grid():
    markup = {"inline_keyboard": [
        [{"text": f"b{i}", "callback_data": f"c{i}"}]
        for i in range(100)]}
    cleaned = _clean_reply_markup(markup)
    assert cleaned is not None
    rows = cleaned["inline_keyboard"]
    assert len(rows) <= 32
    assert sum(len(r) for r in rows) <= 64
    assert _markup_json(cleaned) is not None
