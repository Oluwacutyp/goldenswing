"""GS /status fix — fast, condensed, formatted (owner live report 2026-12-07).

Owner, verbatim: "And what's with the stupid live edit, fucking slow and
lots of stupid sections. No formats too fucking slow and no fucking
trades!!!" Then: "Yeah. Still no trades and the formatting."

Failing-first: every test here FAILS on base 03ce64e and passes after:
(a) a section tap does not re-run the full status build (handler
    invocation count) and the hub build never calls the expensive
    detail-only runner methods;
(b) the hub carries exactly the condensed section set in one
    message, the rest behind one Details view;
(c) headers + state word + key numbers render bold in the outgoing HTML;
(d) the risk-reset script's default state path is the engine's
    `mt5_risk_state.json`.
"""
from __future__ import annotations

import json

from test_mt5_telegram_control import (
    OWNER,
    FakeApi,
    FakeSender,
    _callback,
    _runner,
)

from goldenswing.alerts.markup import _is_header, render_messages
from goldenswing.execution.live_pages import HUB_PICKS
from goldenswing.execution.mt5_commands import (
    MT5_COMMANDS,
    _mt5_status,
    mt5_control_with_next,
)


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


def _sections(result):
    return [ln for ln in (result.text or "").split("\n")
            if _is_header(ln)]


# ------------------------------------------------------------ (a) fast taps
def test_section_tap_does_not_rerun_status_build(tmp_path, monkeypatch):
    """Two section taps after one Details render run the handler
    once: taps reuse the built pages within the cache window. On
    base every tap re-runs the whole _mt5_status (3 invocations).

    The condensed hub fits one message and needs no pages, so the
    cache serves the Details view — where every tap used to re-run
    the 18-section build on the poller thread."""
    runner, _, api = _setup(tmp_path, monkeypatch)
    calls = {"n": 0}
    orig = MT5_COMMANDS["/status"][1]

    def counting(ctx, args):
        calls["n"] += 1
        return orig(ctx, args)

    # Both dispatch paths must count: Refresh imports the module
    # attribute, page/cmd taps go through the registry.
    monkeypatch.setitem(MT5_COMMANDS, "/status",
                        (MT5_COMMANDS["/status"][0], counting))
    monkeypatch.setattr(
        "goldenswing.execution.mt5_commands._mt5_status", counting)
    hub = _hub_edit(runner, api)
    assert calls["n"] == 1  # Refresh built the hub
    details_cb = next(d for d in _datas(hub["reply_markup"])
                      if d == "mt5:cmd:/status details")
    runner._handle_callback_query(_callback(details_cb), {})
    assert calls["n"] == 2  # Details build
    assert len(_edits(api)) == 2
    details = _edits(api)[1]
    assert _page_callbacks(details["reply_markup"])
    forecast_cb = next(cb for text, cb in _page_callbacks(
        details["reply_markup"]) if "Forecast" in text)
    runner._handle_callback_query(_callback(forecast_cb), {})
    assert calls["n"] == 2, "section tap re-ran the full build"
    assert len(_edits(api)) == 3
    runner._handle_callback_query(
        _callback("mt5:page:/status details:0"), {})
    assert calls["n"] == 2, "hub tap re-ran the full build"
    assert len(_edits(api)) == 4
    # Past the window the tap rebuilds (TTL honoured, not forever).
    monkeypatch.setattr(
        "goldenswing.execution.mt5_runner._LIVE_PAGE_CACHE_TTL_S", 0)
    runner._handle_callback_query(_callback(forecast_cb), {})
    assert calls["n"] == 3
    # Refresh always rebuilds, never serves the cache.
    runner._handle_callback_query(_callback("mt5:refresh"), {})
    assert calls["n"] == 4


def test_hub_build_never_calls_detail_methods(tmp_path, monkeypatch):
    """Render only the requested section: the hub build must not
    call the expensive detail-only runner methods at all (they
    belong to the Details view, built only on tap). On base the
    hub build calls every one of them."""
    runner, _, _ = _setup(tmp_path, monkeypatch)
    calls = {}
    for name in ("market_read_line", "forecast_line", "self_audit_line",
                 "funnel_line", "situation_line"):
        orig = getattr(runner, name, None)
        if orig is None:
            continue

        def counting(*a, _orig=orig, _name=name, **kw):
            calls[_name] = calls.get(_name, 0) + 1
            return _orig(*a, **kw)

        monkeypatch.setattr(runner, name, counting)
    _mt5_status(runner._command_context(), [])
    assert calls == {}, f"hub build called detail methods: {calls}"
    _mt5_status(runner._command_context(), ["details"])
    for name in ("market_read_line", "forecast_line", "self_audit_line",
                 "funnel_line", "situation_line"):
        assert calls.get(name, 0) == 1, f"details missed {name}"


# ------------------------------------------------------------ (b) condensed hub
def test_hub_is_six_sections_and_details_holds_the_rest(
        tmp_path, monkeypatch):
    """The hub is Feed, Engine, Open Positions, Today, Live Setup,
    Health — nothing else. Everything else lives behind one
    Details view. On base the hub carries ~26 sections."""
    runner, _, api = _setup(tmp_path, monkeypatch)
    hub_result = _mt5_status(runner._command_context(), [])
    headers = _sections(hub_result)
    titles = [h.split(" ", 1)[1] for h in headers[1:]]
    # Reader + MACD Engine joined the hub 2026-12-12 (standing
    # read + owner MACD dashboard) — eight sections now.
    assert titles == ["Feed", "Engine", "Open Positions",
                      "Today (trading day)", "Live Setup", "Reader",
                      "MACD Engine", "Health"], titles
    hub = _hub_edit(runner, api)
    datas = _datas(hub["reply_markup"])
    assert "mt5:cmd:/status details" in datas
    # The condensed hub fits one message: it IS the whole status,
    # so it carries no section-page buttons — the sections live in
    # the text, the rest behind Details.
    assert _page_callbacks(hub["reply_markup"]) == []
    assert "Market Read" not in hub["text"]
    assert "Forecast" not in hub["text"]
    assert "Self-Audit" not in hub["text"]
    assert "Decision Funnel" not in hub["text"]
    details = _mt5_status(runner._command_context(), ["details"])
    d_titles = [h.split(" ", 1)[1] for h in _sections(details)[1:]]
    for want in ("Market Read", "Forecast", "Self-Audit",
                 "Decision Funnel", "Command Poll", "Boundary",
                 "Structural Zones", "Config"):
        assert want in d_titles, f"details missing {want}: {d_titles}"
    assert "Feed" not in d_titles and "Live Setup" not in d_titles
    # The Details view carries a way back to the hub.
    assert "mt5:cmd:/status" in _datas(details.reply_markup)


def test_hub_markup_is_control_plus_details(tmp_path, monkeypatch):
    """Hub keyboard: control rows + /playbooks /health /trades +
    one Details button, no self-Back row (owner complaint
    2026-10-26 — the status page never points at itself)."""
    runner, _, _ = _setup(tmp_path, monkeypatch)
    result = _mt5_status(runner._command_context(), [])
    expected = mt5_control_with_next(
        "/playbooks", "/health", "/trades", back=False)
    expected["inline_keyboard"].append(
        [{"text": "📑 Details",
          "callback_data": "mt5:cmd:/status details"}])
    assert result.reply_markup == expected


def test_hub_picks_are_the_condensed_set():
    """HUB_PICKS names the condensed set, in hub order — the hub
    shows one key line per condensed section, nothing else."""
    assert HUB_PICKS["/status"] == (
        "Feed", "Engine", "Open Positions",
        "Today (trading day)", "Live Setup", "Health")


# ------------------------------------------------------------ (c) formatting
def test_bold_markers_render_bold():
    """The renderer supports **bold** spans (headers keep working,
    code spans keep working). On base there is no bold support and
    the markers pass through as literal asterisks."""
    assert render_messages("engine: **RUNNING**") == [
        "engine: <b>RUNNING</b>"]
    assert render_messages("a `x` and **y**") == [
        "a <code>x</code> and <b>y</b>"]
    assert render_messages("📊 MT5 ENGINE STATUS") == [
        "<b>📊 MT5 ENGINE STATUS</b>"]


def test_status_format_bold_state_and_numbers(tmp_path, monkeypatch):
    """Headers + state word + key numbers render bold in the
    outgoing HTML, hub and section alike. On base the screen
    arrives flat: no <b> around the state word or any number."""
    runner, _, api = _setup(tmp_path, monkeypatch)
    hub = _hub_edit(runner, api)
    html = hub["text"]
    assert "<b>📊 MT5 ENGINE STATUS" in html  # header bold
    assert "<b>RUNNING</b>" in html           # state word bold
    # Today is a kv table now (clarity pass): the key numbers ride
    # aligned monospace rows, not bold prose.
    assert "<code>closed trades  0</code>" in html
    assert "<b>none</b>" in html              # setup verdict bold
    # The Feed section rides in the hub message itself now — no tap
    # needed to see it formatted.
    assert "<b>📡 Feed</b>" in html


def test_why_no_trades_is_on_the_hub(tmp_path, monkeypatch):
    """The Live Setup answer (why no trades) is visible on page 0
    without tapping through sections. On base the hub's pick came
    from the blocked-legs section ('nothing blocked yet'), which
    does not answer it."""
    runner, _, api = _setup(tmp_path, monkeypatch)
    hub = _hub_edit(runner, api)
    assert "setup:" in hub["text"]
    assert "<b>none</b>" in hub["text"]


# ------------------------------------------------------------ (d) reset path
def test_risk_reset_default_is_engine_state_path(tmp_path):
    """The reset script defaults to the live engine's state file.
    On base it defaults to data/risk_state.json — the stale file
    that read 'not halted' while the engine was HALTED."""
    import risk_reset

    from goldenswing.execution.mt5_runner import MT5RunnerConfig

    engine_default = MT5RunnerConfig().risk_state_path
    assert engine_default.name == "mt5_risk_state.json"
    assert risk_reset.default_state_path().name == "mt5_risk_state.json"
    assert risk_reset.default_state_path() == engine_default


def test_risk_reset_state_override_still_clears(tmp_path):
    """--state still overrides the default and clears a latched
    halt in the file it points at."""
    import json

    import risk_reset

    state = tmp_path / "mt5_risk_state.json"
    # Full writer-shaped state (risk9a: a partial object
    # missing core fields is a state_corrupt halt, not the
    # consecutive-losses latch this override contract names).
    from goldenswing.execution.risk import RiskGuards
    guards = RiskGuards(state)
    guards._state.update(
        halted=True,
        halt_reason="6 consecutive losses (limit 6)",
        halt_causes=["consecutive_losses"],
        consecutive_losses=6)
    guards._save()
    journal = tmp_path / "trade_journal.jsonl"
    rc = risk_reset.main(["--state", str(state),
                          "--journal", str(journal),
                          "--reason", "test reset"])
    assert rc == 0
    assert json.loads(state.read_text())["halted"] is False
