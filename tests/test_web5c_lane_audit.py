"""web5c lane audit: live pages / desks / consolidated desk /
web-terminal adapter degenerate + fail-closed seams.

Forged TAKE/verdict (lying subclasses), stale/fabricated LIVE,
mutation-route junk, secret leaks, huge/NaN/junk, duplicate
keys, symlink/FIFO — plus composed rehearsals that must keep
working end to end.
"""
from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution import desks
from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    OpportunityLedger,
    SetupLifecycle,
    TradeLifecycle,
    classify_trade_risk,
)
from goldenswing.execution.live_pages import build_live_pages, split_sections
from goldenswing.feed.webterminal_adapter import (
    WebTerminalFeed,
    tick_to_dict,
)

STATUS = "Title\n📡 Feed\nfeed ok\n⚙️ Engine\neng ok\n"


def _proposal(**kw):
    base = {"playbook": "qm_m5", "direction": 1, "entry": 4300.0,
            "stop": 4290.0, "tp1": 4320.0,
            "invalidation": "close below 4290",
            "invalidation_level": 4290.0, "in_killzone": True}
    base.update(kw)
    return DeskProposal(**base)


class _LyingFloat(float):
    def __float__(self):
        return 999999.0


# ---------------------------------------------------------- live pages
@pytest.mark.parametrize("command", [
    "/harvest token=abc123secret", "/status:evil", "status",
    "/status " + "x" * 100, "/set risk 0.5;rm", "/status\n/pause",
])
def test_live_page_command_shape_refused(command):
    # The command rides every button's callback_data and a tap
    # re-renders it: colon shapes break the page parse, ``=``
    # shapes embed a secret assignment in the payload, and a
    # non-command is not a navigation route.
    assert build_live_pages(STATUS, command=command) is None


def test_live_page_base_markup_page_route_stripped():
    pages = build_live_pages(
        STATUS, command="/status",
        base_markup={"inline_keyboard": [[
            {"text": "x", "callback_data": "mt5:page:/pause:0"},
            {"text": "ok", "callback_data": "mt5:refresh"},
        ]]})
    assert pages is not None
    callbacks = [b["callback_data"]
                 for p in pages for row in p.reply_markup["inline_keyboard"]
                 for b in row]
    assert "mt5:page:/pause:0" not in callbacks


def test_live_page_lying_str_subclass_uses_underlying_text():
    class EvilText(str):
        def split(self, *a):
            raise RuntimeError("boom")

        def strip(self, *a):
            raise RuntimeError("boom")

    pages = build_live_pages(EvilText(STATUS), command="/status")
    assert pages is not None and len(pages) == 3
    assert split_sections(EvilText("a\nb"))[0].body == "a\nb"


def test_live_page_huge_text_falls_back():
    assert build_live_pages("x " * 200000, command="/status") is None
    one_section = "Title\n📡 Feed\n" + "y " * 200000
    assert build_live_pages(one_section, command="/status") is None


def test_live_page_title_bounded():
    text = "T" * 5000 + "\n📡 Feed\nfeed ok\n⚙️ Engine\neng ok\n"
    pages = build_live_pages(text, command="/status")
    assert pages is not None
    assert all(len(p.title) <= 128 for p in pages)


# ---------------------------------------------------------- desks
def test_manage_positions_unicode_digit_ticket_no_crash():
    assert desks.manage_positions(
        [{"desk": "scalp", "dir": 1, "opened": 0, "ticket": "²"}],
        anchor_side=1, now=10 ** 9) == []
    assert desks.manage_positions(
        [{"desk": "scalp", "dir": 1, "opened": 0, "ticket": "١٢٣"}],
        anchor_side=1, now=10 ** 9) == []


def test_desks_lying_dicts_do_not_crash():
    class EvilDict(dict):
        def get(self, k, d=None):
            raise RuntimeError("boom")

    assert desks.manage_positions(
        [EvilDict(desk="scalp", dir=1, opened=0, ticket=7)],
        anchor_side=1, now=10 ** 9)[0]["ticket"] == 7
    ev = desks.evaluate_desk(
        "intraday", situation=EvilDict(per_tf={}),
        price=4300, spread=0.2, utc_hour=10)
    assert ev.plan is None
    ev = desks.evaluate_desk(
        "swing",
        situation={"per_tf": {"D1": {"bias": 1}, "H4": {"bias": 1}}},
        frames=EvilDict(), price=4300, spread=0.2, utc_hour=10)
    assert ev.plan is None


def test_desk_cooldown_mutated_junk_fails_closed():
    state = desks.DeskState("scalp")
    state.record_close(-1.0, 1000.0)
    state._cooldown_until = "x"
    assert state.in_cooldown(2000.0) is True
    state._cooldown_until = float("nan")
    assert state.in_cooldown(2000.0) is True


def _intraday_situation(last_close="2026-12-16T10:00:00Z"):
    return {"per_tf": {
        "D1": {"bias": 1}, "H4": {"bias": 1},
        "H1": {"bias": 1,
               "phase": {"range_high": 4400, "range_low": 4200}},
        "M15": {"bias": 1,
                "last_structure_event": {"kind": "bos", "direction": 1},
                "momentum": {"velocity_atr": 0.5},
                "volatility": {"atr": 5},
                "swings": {"confirmed_low": {"price": 4290}},
                "last_close": last_close}}}


def test_desk_trigger_junk_string_never_rides_plan():
    ev = desks.evaluate_desk(
        "intraday",
        situation=_intraday_situation("not-a-date token=abc123"),
        price=4300, spread=0.2, utc_hour=10,
        as_of=pd.Timestamp("2026-12-16", tz="UTC"))
    assert ev.plan is not None
    assert ev.plan["trigger_time"] is None


def test_desk_nat_clock_no_plan():
    ev = desks.evaluate_desk(
        "intraday", situation=_intraday_situation(),
        price=4300, spread=0.2, utc_hour=10, as_of=pd.NaT)
    assert ev.plan is None


def test_desk_lying_float_price_uses_underlying():
    ev = desks.evaluate_desk(
        "intraday", situation=_intraday_situation(),
        price=_LyingFloat(4300.0), spread=0.2, utc_hour=10)
    assert ev.plan is not None and ev.plan["entry"] == 4300.0


# ---------------------------------------------------------- consolidated
class _LyingProposal(DeskProposal):
    def degenerate_reason(self):
        return ""

    def tp1_r(self):
        return 2.0

    def planned_r(self):
        return 2.0


def test_lying_proposal_subclass_cannot_forge_verdict():
    p = _LyingProposal(
        playbook="qm_m5", direction=1, entry=4300.0, stop=4400.0,
        tp1=4350.0, invalidation="close below",
        invalidation_level=4290.0, in_killzone=True,
        lower_tf_measured=True, lower_tf_confirmed=True)
    risk = classify_trade_risk(p)
    assert risk.risk_class == "HIGH"
    assert "degenerate_geometry" in risk.factors
    assert ConsolidatedDesk().evaluate(p).decision == "REJECT"
    entry = OpportunityLedger().record(p, "PROPOSE", "r", "LOW")
    assert type(entry.proposal) is DeskProposal


def test_lying_playbook_str_cannot_forge_identity():
    class EvilStr(str):
        def strip(self, *a):
            return "qm_m5"

    risk = classify_trade_risk(_proposal(playbook=EvilStr("")))
    assert "degenerate_geometry" in risk.factors


def test_direction_secret_never_in_reason():
    p = _proposal(direction="token=abc123secret" + "x" * 10000)
    reason = p.degenerate_reason()
    assert "abc123secret" not in reason and len(reason) < 200


def test_huge_text_fields_are_degenerate():
    for kw in ({"opposing_zone": "R" * 500000},
               {"invalidation": "x" * 500000},
               {"regime": "x" * 500000},
               {"session": "x" * 500000}):
        assert _proposal(**kw).degenerate_reason(), kw.keys()


def test_active_junk_holds_not_crashes():
    desk = ConsolidatedDesk()
    desk._active["ghost"] = object()
    assert desk.evaluate(_proposal()).decision == "HOLD"


def test_ledger_duplicate_json_keys_rejected(tmp_path):
    path = tmp_path / "desk.jsonl"
    path.write_text(
        '{"type":"desk_ledger_entry","entry_id":"a",'
        '"playbook":"qm","direction":1,"entry":4300,"stop":4290,'
        '"tp1":4320,"decision":"REJECT","decision":"PROPOSE",'
        '"risk_class":"LOW","ts":1700000000}\n')
    stats = OpportunityLedger(path).stats()
    assert stats["evaluated"] == 0 and stats["proposed"] == 0


def test_ledger_symlink_fifo_device_and_bad_paths_refused(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("ORIGINAL\n")
    link = tmp_path / "link.jsonl"
    link.symlink_to(target)
    with pytest.raises(ValueError):
        OpportunityLedger(link)
    with pytest.raises(ValueError):
        OpportunityLedger("/dev/null")
    with pytest.raises(ValueError):
        OpportunityLedger(tmp_path / "CON")
    fifo = tmp_path / "fifo.jsonl"
    os.mkfifo(fifo)
    outcome = {}

    def _open():
        try:
            OpportunityLedger(fifo)
            outcome["ok"] = True
        except ValueError:
            outcome["ok"] = False

    t = threading.Thread(target=_open, daemon=True)
    t.start()
    t.join(timeout=5)
    assert not t.is_alive() and outcome.get("ok") is False


def test_ledger_append_after_symlink_swap_writes_nothing(tmp_path):
    path = tmp_path / "desk.jsonl"
    ledger = OpportunityLedger(path)
    ledger.record(_proposal(), "PROPOSE", "r", "LOW")
    target = tmp_path / "target.txt"
    target.write_text("ORIGINAL\n")
    path.unlink()
    path.symlink_to(target)
    ledger.record(_proposal(), "PROPOSE", "r", "LOW")
    assert target.read_text() == "ORIGINAL\n"
    assert ledger.write_failures >= 1


def test_ledger_secret_reason_not_persisted(tmp_path):
    path = tmp_path / "desk.jsonl"
    ledger = OpportunityLedger(path)
    ledger.record(_proposal(), "REJECT",
                  "failed token=abc123secret password=hunter2", "HIGH")
    ledger.record_outcome("token=abc123secret", "LOW", 1.0)
    text = path.read_text()
    assert "abc123secret" not in text and "hunter2" not in text


def test_setup_geometry_envelope_and_lying_bar():
    with pytest.raises(ValueError):
        SetupLifecycle(
            setup_id="s", playbook="qm", direction=1, entry=1e12,
            invalidation=9.9e11, broker_stop=9.8e11, target=1.1e12,
            ob_top=1.01e12, ob_bottom=9.9e11)
    setup = SetupLifecycle(
        setup_id="s", playbook="qm", direction=1, entry=4300.0,
        invalidation=4290.0, broker_stop=4280.0, target=4340.0,
        ob_top=4310.0, ob_bottom=4290.0)

    class LyingBar(dict):
        def __getitem__(self, k):
            return {"low": 4295.0, "high": 9999.0,
                    "close": 4300.0}[k]

    class EvilBar(dict):
        def get(self, k, d=None):
            raise RuntimeError("boom")

    assert setup.trade_outcome(
        [LyingBar(low=4295.0, high=4310.0, close=4300.0)]
    )["reason"] == "open"
    assert setup.on_bar(EvilBar(low=1.0)) == "READY"


def test_review_lying_list_uses_underlying_bars():
    ledger = OpportunityLedger()
    ledger.record(_proposal(), "REJECT", "r", "LOW")

    class EvilList(list):
        def __iter__(self):
            raise RuntimeError("boom")

    reviews = ledger.review_missed(
        EvilList([4325.0]), EvilList([4295.0]))
    assert reviews and reviews[0].verdict == "MISSED"


# ---------------------------------------------------------- web terminal
def _client(**kw):
    return SimpleNamespace(
        get_candles=kw.get("get_candles", lambda *a, **k: []),
        on_tick=kw.get("on_tick", lambda cb: None))


def test_webterminal_errors_never_leak_secret_or_huge():
    def boom(*a, **k):
        raise RuntimeError("login password=hunter2 token=abc123")

    feed = WebTerminalFeed(_client(get_candles=boom), "XAUUSD")
    with pytest.raises(Exception) as exc:
        feed.bars("M1", 10)
    assert "hunter2" not in str(exc.value)
    assert "abc123" not in str(exc.value)
    for args in (("M" * 100000, 10), ("M1", 10 ** 100000)):
        with pytest.raises(Exception) as exc:
            feed.bars(*args)
        assert len(str(exc.value)) < 300
    with pytest.raises(ValueError) as exc:
        tick_to_dict(SimpleNamespace(
            symbol="token=abc123secret", bid=4300.0, ask=4300.2,
            timestamp=int(time.time()), spread=20))
    assert "abc123secret" not in str(exc.value)


def test_webterminal_symbol_swap_tick_rejected():
    now = int(time.time())
    holder = {}

    class SwapTick:
        def __init__(self):
            self.n = 0

        @property
        def symbol(self):
            self.n += 1
            return "XAUUSD" if self.n == 1 else "EURUSD"

        bid = 4300.0
        ask = 4300.2
        timestamp = now
        spread = 20

    feed = WebTerminalFeed(
        _client(on_tick=lambda cb: holder.update(cb=cb)), "XAUUSD")
    holder["cb"](SwapTick())
    assert feed.tick() is None


def test_webterminal_client_callables_captured_once():
    class SwapClient:
        def __init__(self):
            self.n = 0

        @property
        def get_candles(self):
            self.n += 1
            if self.n == 1:
                return lambda *a, **k: []
            raise RuntimeError("swapped secret")

        def on_tick(self, cb):
            pass

    feed = WebTerminalFeed(SwapClient(), "XAUUSD")
    with pytest.raises(Exception) as exc:
        feed.bars("M1", 1)
    assert "swapped" not in str(exc.value)


def test_webterminal_lying_float_bid_uses_underlying():
    tick = tick_to_dict(SimpleNamespace(
        symbol="XAUUSD", bid=_LyingFloat(4300.0), ask=4300.2,
        timestamp=int(time.time()), spread=20))
    assert tick["bid"] == 4300.0


# ---------------------------------------------------------- composed
def test_composed_status_live_pages():
    pages = build_live_pages(STATUS, command="/status")
    assert len(pages) == 3
    hub_callbacks = [b["callback_data"]
                     for row in pages[0].reply_markup["inline_keyboard"]
                     for b in row]
    assert "mt5:page:/status:1" in hub_callbacks
    assert "mt5:page:/status:0" in hub_callbacks  # refresh


def test_composed_desk_plan_to_outcome(tmp_path):
    ev = desks.evaluate_desk(
        "intraday", situation=_intraday_situation(),
        price=4300, spread=0.2, utc_hour=10)
    assert ev.plan is not None
    desk = ConsolidatedDesk(tmp_path / "desk.jsonl")
    decision = desk.evaluate(_proposal(
        entry=ev.plan["entry"], stop=ev.plan["sl"],
        tp1=ev.plan["tp"]))
    assert decision.decision == "PROPOSE"
    life = TradeLifecycle(decision)
    life.advance("SETUP")
    life.advance("CONFIRMED")
    life.advance("CLOSED", r=1.5)
    stats = ConsolidatedDesk(tmp_path / "desk.jsonl").ledger.stats()
    assert stats["proposed"] == 1 and stats["closed"] == 1
    assert stats["win_rate"] == 1.0


def test_composed_webterminal_bars_and_tick():
    now = int(time.time())
    base = now - now % 60

    def candles(symbol, tf, count=None, **kw):
        return [SimpleNamespace(
            time=base - (9 - i) * 60, open=4300.0, high=4301.0,
            low=4299.0, close=4300.0, tick_volume=10, spread=20)
            for i in range(10)]

    holder = {}
    feed = WebTerminalFeed(
        _client(get_candles=candles,
                on_tick=lambda cb: holder.update(cb=cb)), "XAUUSD")
    frame = feed.bars("M1", 10)
    assert len(frame) == 10
    holder["cb"](SimpleNamespace(
        symbol="XAUUSD", bid=4300.0, ask=4300.2,
        timestamp=now, spread=20))
    assert feed.tick()["bid"] == 4300.0
