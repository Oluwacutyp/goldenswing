"""GS /status live edit — one message, not 7–9 dumps.

Owner order (2026-12-04 ~19:12 MST): "I'm tired of the 7 to 9 dumps".
Mechanism: a multi-part result cannot be edited in place
(``_edit_command_result`` falls back to ``_reply_command``), and
``TelegramSender.send_text`` sends EVERY ``render_messages`` part as
its own message — so /status (7–9 parts live) dumps 7–9 fresh
messages into the chat, on both the typed path and the Refresh tap.

The fix: the status hub becomes ONE message that edits in place —
compact hub + one button per section; tapping a section edits the
SAME message to that section; Refresh re-edits; Back returns to the
hub. Nothing is dropped: every section stays reachable, and a
section longer than one message paginates inside the same message.
Taps re-render the command fresh (no in-memory page store), so a
page tap works even after a restart. The same shape covers every
other multi-part result that hits the same fallback (config, health,
assess, generic cmd results).
"""
from __future__ import annotations

import json

from test_mt5_telegram_control import (
    OWNER,
    OWNER_INT,
    FakeApi,
    FakeSender,
    _callback,
    _poll_with,
    _runner,
    _update_from,
)

from goldenswing.alerts.markup import _is_header, render_messages
from goldenswing.execution.mt5_commands import _mt5_status


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", OWNER)
    (tmp_path / "mt5_journal.jsonl").write_text("", encoding="utf-8")
    runner = _runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]
    api = FakeApi([])
    runner._tg_api = api
    return runner, sender, api


def _edits(api):
    return [p for m, p in api.calls if m == "editMessageText"]


def _answers(api):
    return [p for m, p in api.calls if m == "answerCallbackQuery"]


def _markup_of(markup):
    if isinstance(markup, str):
        return json.loads(markup)
    return markup or {}


def _page_callbacks(markup):
    kb = _markup_of(markup)
    return [(b["text"], b["callback_data"])
            for row in kb.get("inline_keyboard", [])
            for b in row
            if b.get("callback_data", "").startswith("mt5:page:")]


def _datas(markup):
    kb = _markup_of(markup)
    return [b["callback_data"] for row in kb.get("inline_keyboard", [])
            for b in row]


def _hub_edit(runner, api):
    runner._handle_callback_query(_callback("mt5:refresh"), {})
    edits = _edits(api)
    assert len(edits) == 1, f"expected exactly 1 hub edit, got {edits}"
    return edits[0]


# ------------------------------------------------------------ the defect
def test_status_hub_renders_one_part_details_multi_part(
        tmp_path, monkeypatch):
    """Characterization pin: the condensed hub renders to 1 part —
    the whole hub is one message, never a dump — and a long Market
    Read cannot push it past 1, because detail-only content lives
    in the Details view, which is the multi-part one."""
    runner, _, _ = _setup(tmp_path, monkeypatch)
    result = _mt5_status(runner._command_context(), [])
    assert len(render_messages(result.text or "")) == 1
    runner.market_read_line = lambda: "\n".join(
        f"mark-{k} " + "filler words here " * 12 for k in range(90))
    result = _mt5_status(runner._command_context(), [])
    assert len(render_messages(result.text or "")) == 1
    details = _mt5_status(runner._command_context(), ["details"])
    assert len(render_messages(details.text or "")) >= 3


def test_refresh_edits_one_hub_message(tmp_path, monkeypatch):
    """Refresh edits ONE message in place — no dumps. On base this
    fails: no edit at all, the full status goes out via the sender."""
    runner, sender, api = _setup(tmp_path, monkeypatch)
    edit = _hub_edit(runner, api)
    assert edit["message_id"] == 5
    assert sender.texts == []  # nothing dumped
    assert len(render_messages(edit["text"])) == 1
    assert "MT5 ENGINE STATUS" in edit["text"]
    assert "engine:" in edit["text"]
    assert "<b>RUNNING</b>" in edit["text"]  # state word bold now
    assert "Today (trading day)" in edit["text"]
    assert "feed" in edit["text"].lower()
    # The condensed hub fits one message, so it carries no section
    # buttons — the sections are in the text.  The control rows
    # survive, and the rest lives behind one Details button.
    assert _page_callbacks(edit["reply_markup"]) == []
    datas = _datas(edit["reply_markup"])
    assert "mt5:cmd:/status details" in datas
    assert "mt5:refresh" in datas
    assert "mt5:cmd:/trades" in datas
    assert "mt5:cmd:/playbooks" in datas
    assert any(p["text"] == "refreshed" for p in _answers(api))


def test_section_back_refresh_flow(tmp_path, monkeypatch):
    """Hub → Details → section → Back → Refresh, all edits to the
    SAME message, nothing dumped at any step.  The hub itself fits
    one message, so section navigation lives in the Details view
    (the multi-part one)."""
    runner, sender, api = _setup(tmp_path, monkeypatch)
    hub = _hub_edit(runner, api)
    details_cb = next(d for d in _datas(hub["reply_markup"])
                      if d == "mt5:cmd:/status details")
    runner._handle_callback_query(_callback(details_cb), {})
    assert sender.texts == []
    edits = _edits(api)
    assert len(edits) == 2
    assert edits[1]["message_id"] == 5
    assert "MT5 STATUS DETAILS" in edits[1]["text"]
    forecast_cb = next(cb for text, cb in _page_callbacks(
        edits[1]["reply_markup"]) if "Forecast" in text)
    runner._handle_callback_query(_callback(forecast_cb), {})
    assert sender.texts == []
    edits = _edits(api)
    assert len(edits) == 3
    assert edits[2]["message_id"] == 5
    assert "🔮 Forecast" in edits[2]["text"]
    assert len(render_messages(edits[2]["text"])) == 1
    # The section page carries a way back to the Details hub.
    hub_cb = next(d for d in _datas(edits[2]["reply_markup"])
                  if d == "mt5:page:/status details:0")
    runner._handle_callback_query(_callback(hub_cb), {})
    edits = _edits(api)
    assert len(edits) == 4
    assert edits[3]["message_id"] == 5
    assert "MT5 STATUS DETAILS" in edits[3]["text"]
    assert _page_callbacks(edits[3]["reply_markup"])
    # Refresh re-renders the hub in place.
    runner._handle_callback_query(_callback("mt5:refresh"), {})
    edits = _edits(api)
    assert len(edits) == 5
    assert edits[4]["message_id"] == 5
    assert "MT5 ENGINE STATUS" in edits[4]["text"]
    assert sender.texts == []


def test_every_section_reachable_from_hub(tmp_path, monkeypatch):
    """Every Details section button lands on its own section, same
    message.  (The hub's own 6 sections are in the hub text.)"""
    runner, sender, api = _setup(tmp_path, monkeypatch)
    hub = _hub_edit(runner, api)
    details_cb = next(d for d in _datas(hub["reply_markup"])
                      if d == "mt5:cmd:/status details")
    runner._handle_callback_query(_callback(details_cb), {})
    details = _edits(api)[1]
    result = _mt5_status(runner._command_context(), ["details"])
    headers = [ln for ln in result.text.split("\n") if _is_header(ln)]
    pages = _page_callbacks(details["reply_markup"])
    assert len(pages) == len(headers) - 1
    for (text, cb), header in zip(pages, headers[1:]):
        plain = text.removesuffix("…")
        assert plain in header  # button names its section (maybe cut)
        api.calls.clear()
        runner._handle_callback_query(_callback(cb), {})
        edits = _edits(api)
        assert len(edits) == 1, f"{cb} produced {edits}"
        assert edits[0]["message_id"] == 5
        assert header in edits[0]["text"], f"{cb} lacks {header!r}"
        # edits carry rendered HTML; the Telegram invariant is
    # the payload length itself (re-rendering HTML escapes
    # it again and doubles the count — battery 2026-12-13).
    assert len(edits[0]["text"]) <= 4096
    assert sender.texts == []


def test_long_section_paginates_in_place(tmp_path, monkeypatch):
    """A section longer than one message paginates inside the SAME
    message (Prev/Next), instead of dumping.  Market Read lives
    behind Details now, so the walk starts there."""
    runner, sender, api = _setup(tmp_path, monkeypatch)
    blocks = []
    for mark in ("mark-a", "mark-b", "mark-c"):
        blocks.append("\n".join(
            f"{mark} " + "filler words here " * 12 for _ in range(30)))
    runner.market_read_line = lambda: "\n\n".join(blocks)
    hub = _hub_edit(runner, api)
    details_cb = next(d for d in _datas(hub["reply_markup"])
                      if d == "mt5:cmd:/status details")
    runner._handle_callback_query(_callback(details_cb), {})
    details = _edits(api)[1]
    read_cb = next(cb for text, cb in _page_callbacks(
        details["reply_markup"]) if "Market Read" in text)
    runner._handle_callback_query(_callback(read_cb), {})
    edits = _edits(api)
    assert len(edits) == 3
    assert edits[2]["message_id"] == 5
    assert "mark-a" in edits[2]["text"]
    assert len(render_messages(edits[2]["text"])) == 1
    nav = _page_callbacks(edits[2]["reply_markup"])
    nxt = next(cb for text, cb in nav if "Next" in text)
    runner._handle_callback_query(_callback(nxt), {})
    edits = _edits(api)
    assert len(edits) == 4
    assert edits[3]["message_id"] == 5
    assert "mark-b" in edits[3]["text"] or "mark-c" in edits[3]["text"]
    assert len(render_messages(edits[3]["text"])) == 1
    # Walk Next until the last block appears (bounded — the section
    # is ~20KB, so several pages; the count is the renderer's, not
    # the test's). Every step stays on the same message, one part,
    # nothing dumped.
    seen_c = False
    for _ in range(10):
        nav = _page_callbacks(edits[-1]["reply_markup"])
        nxts = [cb for text, cb in nav if "Next" in text]
        if not nxts:
            break
        runner._handle_callback_query(_callback(nxts[0]), {})
        edits = _edits(api)
        assert edits[-1]["message_id"] == 5
        assert len(render_messages(edits[-1]["text"])) == 1
        if "mark-c" in edits[-1]["text"]:
            seen_c = True
            break
    assert seen_c, "Next never reached the last block"
    assert sender.texts == []


def test_typed_status_sends_one_hub_message(tmp_path):
    """Typed /status sends ONE hub message, not the split dump."""
    runner = _runner(tmp_path)
    # Real Telegram updates always carry message.from.id; the
    # sender-keyed gate (owner-gate ship) denies a senderless update,
    # so the typed command is sent as the owner, not anonymously.
    api = FakeApi([_update_from("/status", OWNER, OWNER_INT)])
    _poll_with(runner, api)
    sender = runner.senders[0]
    assert len(sender.texts) == 1
    assert len(render_messages(sender.texts[0])) == 1
    assert "MT5 ENGINE STATUS" in sender.texts[0]
    # One-part hub: no section buttons; the rest rides behind Details.
    assert "mt5:cmd:/status details" in _datas(sender.markups[-1])


def test_typed_status_alias_sends_one_hub_message(tmp_path):
    """The 📊 Status reply-keyboard tap resolves to the same hub."""
    runner = _runner(tmp_path)
    api = FakeApi([_update_from("📊 Status", OWNER, OWNER_INT)])
    _poll_with(runner, api)
    sender = runner.senders[0]
    assert len(sender.texts) == 1
    assert len(render_messages(sender.texts[0])) == 1
    assert "MT5 ENGINE STATUS" in sender.texts[0]
    assert "mt5:cmd:/status details" in _datas(sender.markups[-1])


def test_page_tap_rerenders_without_stored_state(tmp_path, monkeypatch):
    """A section tap works on a FRESH runner (no in-memory page
    store): taps re-render the command, so they survive restarts.
    Section taps live in the Details view now."""
    runner, _, api = _setup(tmp_path, monkeypatch)
    hub = _hub_edit(runner, api)
    details_cb = next(d for d in _datas(hub["reply_markup"])
                      if d == "mt5:cmd:/status details")
    runner._handle_callback_query(_callback(details_cb), {})
    details = _edits(api)[1]
    forecast_cb = next(cb for text, cb in _page_callbacks(
        details["reply_markup"]) if "Forecast" in text)
    runner2 = _runner(tmp_path)
    runner2.senders = [FakeSender()]
    api2 = FakeApi([])
    runner2._tg_api = api2
    runner2._handle_callback_query(_callback(forecast_cb), {})
    edits = _edits(api2)
    assert len(edits) == 1
    assert edits[0]["message_id"] == 5
    assert "🔮 Forecast" in edits[0]["text"]
    assert runner2.senders[0].texts == []


def test_unknown_and_out_of_range_page(tmp_path, monkeypatch):
    """An unknown page command answers honestly with no edit; a page
    past the end clamps to the hub instead of failing silently."""
    runner, sender, api = _setup(tmp_path, monkeypatch)
    runner._handle_callback_query(_callback("mt5:page:/bogus:1"), {})
    assert _edits(api) == []
    assert _answers(api) and _answers(api)[0]["text"] == "unknown button"
    runner._handle_callback_query(_callback("mt5:page:/status:99"), {})
    edits = _edits(api)
    assert len(edits) == 1
    assert edits[0]["message_id"] == 5
    assert "MT5 ENGINE STATUS" in edits[0]["text"]
    # The one-part hub carries no section buttons to clamp to.
    assert _page_callbacks(edits[0]["reply_markup"]) == []
    assert sender.texts == []


def test_config_still_edits_in_place(tmp_path, monkeypatch):
    """Regression pin: /config already fits one message, so it keeps
    editing in place exactly as before (no page buttons needed)."""
    runner, sender, api = _setup(tmp_path, monkeypatch)
    runner._handle_callback_query(_callback("mt5:config"), {})
    edits = _edits(api)
    assert len(edits) == 1
    assert edits[0]["message_id"] == 5
    assert "MT5 LIVE CONFIG" in edits[0]["text"]
    # edits carry rendered HTML; the Telegram invariant is
    # the payload length itself (re-rendering HTML escapes
    # it again and doubles the count — battery 2026-12-13).
    assert len(edits[0]["text"]) <= 4096
    assert sender.texts == []
