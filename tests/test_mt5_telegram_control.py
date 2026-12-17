"""MT5 Telegram control: inline buttons, /config /set, confirm flow,
owner-only enforcement, blocked-leg stats, playbook wiring.

Covers: _get_playbooks instantiates all 16 H1-roster playbooks
(qm_m5/qm_d1 run on their native clocks since funnel §2/§3) and
(demotion wiring, ROSTER S2) every live one of them is
execute-eligible by default while a demoted one is graded but
never orders; the per-playbook kill switch is the other
opt-out; judas_swing fires live into a real order on realistic
geometry; callback_query handling (answer + act + message
edited); Pause / Resume / Trim / Cancel pending / Refresh
buttons; config get/set (valid applies + persists + survives a
simulated restart; invalid rejected, never applied); confirm
required for every mutation; non-owner chat/callback refused;
no secret leakage in any output.
"""
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.alerts.commands import CommandContext
from goldenswing.alerts.markup import render_messages
from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5_commands import (
    mt5_control_keyboard, mt5_control_with_next, mt5_router,
    parse_mt5_callback)
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.playbook_registry import (
    AUCTION_SPECS, REVERSION_SPECS, ROSTER_SPECS, SESSION_SPECS,
    TREND_SPECS, VOL_SPECS)
from goldenswing.execution.risk import gold_spec
from goldenswing.live.hierarchy import TimeframeStack

OWNER = "12345"
OWNER_INT = 12345
FAKE_TOKEN = "123456:FAKE-TOKEN-VALUE-abcdef"


class FakeExecutor:
    def __init__(self):
        self.orders: list = []
        self.closes: list[tuple] = []
        self.cancels: list[int] = []
        self._positions: list = []
        self._ticket = 9000
        self._pendings: list = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def account_state(self):
        return {"equity": 10000.0, "trade_mode": 0}

    def place_order(self, request):
        self._ticket += 1
        self.orders.append(request)
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref,
                           volume=request.volume)

    def modify_sl(self, ticket, sl, tp=None):
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        self.closes.append((ticket, volume))
        self._positions = [p for p in self._positions
                           if p.ticket != ticket]
        return OrderResult(True, ticket=ticket)

    def pending_orders(self, symbol=None):
        return list(self._pendings)

    def cancel_pending(self, ticket):
        self.cancels.append(ticket)
        return OrderResult(True, ticket=ticket)


class FakeSender:
    def __init__(self):
        self.texts: list[str] = []
        self.markups: list = []
        self.documents: list = []

    def send_text(self, text, silent=False, reply_markup=None):
        self.texts.append(text)
        self.markups.append(reply_markup)
        return SimpleNamespace(delivered=True, detail="ok")

    def send_document(self, path, caption=None):
        self.documents.append((str(path), caption))
        return SimpleNamespace(delivered=True, detail="ok")


def _runner(tmp_path, *, executor=None, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        poll_interval_seconds=0,
        # sizing: dynamic risk rule only (the fixed_lots
        # override was revoked by owner ruling 2026-10-23)
        # News pause OFF: the order path's news check reads the
        # REAL wall-clock calendar — these tests must not fail on
        # a real news day (e.g. PPI).  The pause itself is covered
        # by test_news_calendar.py.
        news_pause_enabled=False,
        **cfg_kw)
    runner = MT5Runner(cfg, executor=executor or FakeExecutor())
    runner.feed = SimpleNamespace(
        account_state=lambda: {"equity": 10000.0, "balance": 10000.0,
                               "free_margin": 10000.0,
                               "trade_mode": 0},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0,
        poll_status=lambda: {"ok": True})
    return runner


def _h1():
    idx = pd.date_range("2026-01-01", periods=40, freq="h", tz="UTC")
    return pd.DataFrame(
        {"open": [2000.0] * 40, "high": [2001.0] * 40,
         "low": [1999.0] * 40, "close": [2000.0] * 40,
         "volume": [100.0] * 40,
         # MT5 bar convention: spread in POINTS (30 pts = 0.30
         # price at point 0.01) — the repo-wide test convention;
         # required input for the ruling-6 friction gate, which
         # reads the newest bar's spread when no tick is set.
         "spread": [30] * 40},
        index=idx)


def _verdict(**over):
    v = {"allowed": True, "blocked_leg": "", "legs": {},
         "bias_d1": 1, "bias_h4": 1, "direction": 1,
         "zone": {"bottom": 1990.0, "top": 2010.0},
         "trigger": "bos", "entry": 2000.0, "stop": 1990.0,
         "target": 2030.0, "risk": 10.0, "session": {},
         "entry_clock": "M15", "amd_phase": "markup",
         "qm": {"status": "none"}, "volume": {"volume_ratio": 1.0}}
    v.update(over)
    return v


def _judas_sig():
    return SimpleNamespace(
        direction=1, score=80.0, entry_ref=2000.0, invalidation=1990.0,
        targets=[2030.0], atr=10.0, index=5, factors=[], kind="judas",
        live_context={"sweep_idx": 0, "trigger_idx": 1, "confirm_idx": 2,
                      "retest_idx": 3, "direction": 1,
                      "sweep_session": "london", "sweep_level": 2000.0,
                      "sweep_extreme": 1990.0, "entry": 2000.0,
                      "stop": 1990.0, "invalidation": 1990.0})


def _turtle_sig():
    return SimpleNamespace(
        direction=1, score=80.0, entry_ref=2000.0, invalidation=1990.0,
        targets=[2030.0], atr=10.0, index=5, factors=[], kind="turtle",
        live_context={"sweep_idx": 0, "trigger_idx": 1, "confirm_idx": 2,
                      "retest_idx": 3, "direction": 1,
                      "fvg_formed_idx": 2, "entry": 2000.0,
                      "stop": 1990.0, "invalidation": 1990.0})


def _judas_frame():
    """Realistic judas-swing geometry (40 H1 bars): a decline from
    2058, a defended staircase of higher lows (swing lows 1958 /
    1972 / 1986, each held on closes), then the London raid — bar
    35 wicks to 1979 THROUGH the 1986 pivot and closes back at
    1993 — and a three-bar displacement reclaim into bar 39.

    The old harness fed 40 perfectly flat bars: no pivots, no leg,
    no arrival — the Asymmetry Score has nothing to measure there
    (total ~42, all of it location/session/macro context) and the
    per-style floor correctly declines.  This frame gives the
    scorer the playbook's actual setup: structure 26 / location
    14 / session 10 / macro 5 -> total ~65 >= the 50 floor."""
    rows = [
        (2052, 2058, 2044, 2046, 900), (2046, 2050, 2036, 2038, 920),
        (2038, 2042, 2028, 2030, 940), (2030, 2034, 2018, 2020, 960),
        (2020, 2024, 2008, 2010, 980), (2010, 2014, 1998, 2000, 1000),
        (2000, 2004, 1988, 1990, 1020), (1990, 1993, 1978, 1980, 1040),
        (1980, 1983, 1966, 1968, 1060), (1968, 1974, 1958, 1966, 1150),
        (1966, 1978, 1963, 1975, 1080), (1975, 1985, 1970, 1982, 1030),
        (1982, 1990, 1976, 1988, 1010), (1988, 1993, 1982, 1985, 960),
        (1985, 1995, 1984, 1993, 1020), (1993, 2001, 1989, 1999, 1050),
        (1999, 2004, 1993, 1996, 990), (1996, 2002, 1988, 1990, 960),
        (1990, 1994, 1979, 1981, 1010), (1981, 1990, 1972, 1986, 1060),
        (1986, 1996, 1983, 1994, 1030), (1994, 2002, 1990, 2000, 1050),
        (2000, 2006, 1994, 1998, 1000), (1998, 2003, 1991, 1993, 970),
        (1993, 2000, 1989, 1997, 1010), (1997, 2005, 1992, 2002, 1040),
        (2002, 2007, 1995, 1999, 990), (1999, 2003, 1986, 1990, 1020),
        (1990, 1998, 1989, 1996, 1030), (1996, 2004, 1993, 2001, 1050),
        (2001, 2008, 1996, 2004, 1020), (2004, 2009, 1998, 2001, 1000),
        (2001, 2006, 1995, 2003, 990), (2003, 2008, 1999, 2005, 1010),
        (2005, 2007, 1996, 1998, 1080), (1998, 2000, 1979, 1993, 1400),
        (1993, 2003, 1989, 2001, 1350), (2001, 2009, 1997, 2007, 1300),
        (2007, 2012, 2002, 2009, 1250), (2009, 2013, 2003, 2006, 1500),
    ]
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": [float(r[4]) for r in rows]},
        index=idx)


def _m15_from_h1(h1):
    """M15 interpolated from the H1 closes (4 bars per H1 bar).

    The live stack always carries M15; an H1-only stack is a
    partial stack the engine never trades from, and it changes
    the gates: the funding/STATE-4 confirmation machine falls
    back to the H1 frame (its entry clock is M15) and reads
    wait_fvg on the H1 chain, deferring a judas signal whose
    own sweep/displacement/retest already confirmed.  With a
    real M15 in the stack the machine evaluates its own clock
    and the signal proceeds (probe: executed 0 -> 1)."""
    import numpy as np

    idx = pd.date_range(h1.index[0], periods=len(h1) * 4,
                        freq="15min", tz=getattr(h1.index, "tz", None))
    close = np.interp(np.arange(len(idx)),
                      np.arange(len(h1)) * 4 + 3,
                      h1["close"].to_numpy(dtype=float))
    open_ = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame(
        {"open": open_,
         "high": np.maximum(open_, close) + 0.5,
         "low": np.minimum(open_, close) - 0.5,
         "close": close, "volume": 250.0}, index=idx)


def _run_path(runner, verdict=None, stats=None, frame=None):
    h1 = frame if frame is not None else _h1()
    runner._stack = TimeframeStack.from_frames(
        {"H1": h1, "M15": _m15_from_h1(h1)})
    if not runner._last_tick:
        # The live desk ALWAYS has a current quote at the order
        # boundary (ticks drive every evaluation); the harness
        # completes that world — a 0.30 spread on this file's
        # 2000-level geometry, the input the ruling-6 friction
        # gate measures.  Tests that set their own tick keep it.
        runner._last_tick = {
            "mid": 2000.0, "bid": 1999.85, "ask": 2000.15,
            "spread": 0.3,
            "time": h1.index[-1] + pd.Timedelta(hours=1)}
    stats = stats if stats is not None else {
        "signals": 0, "gated": 0, "executed": 0}
    runner._run_signal_path(h1, len(h1) - 1, [], 2.0,
                            verdict or _verdict(), stats)
    return stats


def _update(text, chat_id=OWNER, update_id=1):
    # Real Telegram DM updates always carry from.id (tg5b: a
    # sender-less update no longer passes the legacy gate).
    return {"update_id": update_id,
            "message": {"message_id": 1,
                        "from": {"id": chat_id, "is_bot": False},
                        "chat": {"id": chat_id, "type": "private"},
                        "text": text}}


def _callback(data, chat_id=OWNER_INT, from_id=OWNER_INT,
              update_id=1, message_id=5, query_id="q1"):
    return {"update_id": update_id,
            "callback_query": {
                "id": query_id,
                "from": {"id": from_id},
                "message": {"message_id": message_id,
                            "chat": {"id": chat_id, "type": "private"}},
                "data": data}}


class FakeApi:
    """Captures Bot API calls; serves one queued update per poll."""

    def __init__(self, updates):
        self.updates = list(updates)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method, payload):
        self.calls.append((method, payload))
        if method == "getUpdates":
            if self.updates:
                return {"result": [self.updates.pop(0)]}
            return {"result": []}
        return {"ok": True, "result": {}}


# ------------------------------------------------------- playbook wiring

def test_get_playbooks_instantiates_trigger_path_set(tmp_path):
    # FUNNEL §2/§3 (origination, owner order 2026-11-25,
    # all-live half-2): the H1 trigger path is the registry's
    # ROSTER_SPECS PLUS the five families (29 playbooks).
    # qm_m5 is NOT here: it left the H1 roster for its native M5
    # route (_run_qm_m5), exactly as qm_d1 runs on the D1 route;
    # feeding either the H1 frame was the verified timeframe
    # defect.  The all-sixteen pin is stale: the families ride
    # the trigger path under their own routes now.
    runner = _runner(tmp_path)
    names = {pb.name for pb in runner._get_playbooks()}
    assert names == {
        s.name for s in ROSTER_SPECS + VOL_SPECS + TREND_SPECS
        + AUCTION_SPECS + REVERSION_SPECS + SESSION_SPECS}
    assert "qm_m5" not in names and "qm_d1" not in names
    # No shadow tier (owner order 2026-12-10): the default
    # config carries NO execute list — None means every
    # evaluated playbook executes.
    assert runner.cfg.execute_playbooks is None
    assert all(runner._executes(n) for n in names
               if n in EXECUTE_PLAYBOOK_NAMES)
    assert {"turtle_soup", "v_reversal", "retracement_trap",
            "order_block"} <= names
    # The native routes remain execute-eligible by default.
    assert runner._executes("qm_m5") and runner._executes("qm_d1")


def test_judas_swing_fires_live_into_real_order(tmp_path):
    runner = _runner(tmp_path)
    judas = [pb for pb in runner._get_playbooks()
             if pb.name == "judas_swing"][0]
    judas.live_signal = lambda *a, **k: [_judas_sig()]
    stats = _run_path(runner, frame=_judas_frame())
    # The judas signal cleared the score floor on its real geometry
    # and placed exactly one market order.  (Assertions are scoped
    # to judas's own alert_id: on realistic data other playbooks
    # legitimately act too — inversion parks a pending limit on
    # this frame — so raw order/executed totals are not judas's.)
    judas_orders = [o for o in runner.executor.orders
                    if o.alert_id.startswith("MT5-judas_swing-")]
    assert len(judas_orders) == 1
    assert stats["executed"] >= 1
    assert runner._signal_counts.get("judas_swing") == 1
    recs = [r for r in runner.journal.records()
            if r.get("type") == "signal"
            and r.get("playbook") == "judas_swing"]
    assert len(recs) == 1 and recs[0]["decision"] == "accepted"
    assert recs[0]["score_breakdown"]["total"] >= 50.0


def test_live_playbook_accepted_kill_switch_disables(tmp_path):
    """No shadow tier (owner order 2026-12-10): turtle_soup is
    live — its signal is evaluated and ACCEPTED (decision=
    "accepted"), not shadow-blocked.  The only opt-out is the
    per-playbook kill switch (disabled_playbooks): the same
    playbook, disabled, is not evaluated at all.  (The judas
    0-orders issue this once deferred to was the H1-only stack
    forcing the STATE-4 machine onto its H1 fallback — fixed
    in _run_path by carrying a real M15, like the live stack.)"""
    runner = _runner(tmp_path)
    turtle = [pb for pb in runner._get_playbooks()
              if pb.name == "turtle_soup"][0]
    turtle.live_signal = lambda *a, **k: [_turtle_sig()]
    _run_path(runner, frame=_judas_frame())
    assert runner._signal_counts.get("turtle_soup") == 1
    recs = [r for r in runner.journal.records()
            if r.get("type") == "signal"
            and r.get("playbook") == "turtle_soup"]
    assert recs and recs[0]["decision"] == "accepted"
    # Kill switch: the same playbook, disabled, is not evaluated.
    runner2 = _runner(tmp_path)
    runner2.cfg.disabled_playbooks = ("turtle_soup",)
    turtle2 = [pb for pb in runner2._get_playbooks()
               if pb.name == "turtle_soup"][0]
    turtle2.live_signal = lambda *a, **k: [_turtle_sig()]
    _run_path(runner2, frame=_judas_frame())
    assert runner2._signal_counts.get("turtle_soup") is None
    assert not any(o.alert_id.startswith("MT5-turtle_soup-")
                   for o in runner2.executor.orders)


def test_disabled_playbook_not_evaluated(tmp_path):
    runner = _runner(tmp_path)
    runner.cfg.disabled_playbooks = ("judas_swing",)
    judas = [pb for pb in runner._get_playbooks()
             if pb.name == "judas_swing"][0]
    judas.live_signal = lambda *a, **k: [_judas_sig()]
    _run_path(runner)
    assert runner.executor.orders == []
    assert runner._signal_counts.get("judas_swing") is None


# ------------------------------------------------------- blocked-leg stats

def test_counter_bias_signal_scored_by_floor_counted_in_status(tmp_path):
    """Choke (a) removed: gate 0 no longer BLOCKS on the MT5 path.
    A counter-bias verdict (the legacy shape still carries
    allowed=False / blocked_leg='d1_bias'; D1 bias is AGAINST this
    long) does not gate the signal — the verdict is demoted to
    Macro CONTEXT.  The signal is scored like any other, the Macro
    component shows the disagreement (aligned 0.5: D1 against, H4
    with).  The per-style floor total (42 < 50) is weighed as
    evidence, not a veto; the decline here is the judgment
    core's abstention, booked under judgment_core — never under
    a hierarchy leg."""
    runner = _runner(tmp_path)
    # Reader wait gate isolated: subject is counter-bias scoring
    # + blocked-leg accounting.
    runner.cfg.reader_enabled = False
    judas = [pb for pb in runner._get_playbooks()
             if pb.name == "judas_swing"][0]
    judas.live_signal = lambda *a, **k: [_judas_sig()]
    blocked = _verdict(allowed=False, blocked_leg="d1_bias",
                       bias_d1=-1,
                       legs={"d1_bias": {"passed": False,
                                         "reason": "D1 bias down"}})
    _run_path(runner, verdict=blocked)
    assert runner.executor.orders == []
    legs = runner.blocked_stats()["legs"]
    assert legs.get("d1_bias") is None     # gate 0 counts nothing
    assert legs.get("judgment_core") == 1  # judgment decided
    recs = [r for r in runner.journal.records()
            if r.get("type") == "signal"
            and r.get("playbook") == "judas_swing"]
    assert [r["decision"] for r in recs] == [
        "accepted", "judgment_refused"]
    breakdown = recs[0]["score_breakdown"]
    assert breakdown["total"] < 50.0
    # The counter-bias is visible as scored context, not a veto:
    # macro aligned 0.5 (D1 -1 against the long, H4 +1 with it).
    assert breakdown["macro"]["subs"]["aligned"] == 0.5
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    # The blocked-legs section lives behind Details now — the hub
    # no longer carries it.
    res, _ = mt5_router(OWNER).dispatch(_update("/status details"), ctx)
    assert "why no trades" in res.text
    assert "judgment core" in res.text     # plain-words leg, counted
    assert "judas_swing" in res.text       # last-blocked names it
    assert "d1_bias" not in res.text       # no hierarchy leg exists
    # The status screen IS the hub: no self-Back row (owner
    # complaint 2026-10-26 — the old pin carried the bug).  The
    # first next action is Details now, as its own row.
    res, _ = mt5_router(OWNER).dispatch(_update("/status"), ctx)
    expected = mt5_control_with_next(
        "/playbooks", "/health", "/trades", back=False)
    expected["inline_keyboard"].append(
        [{"text": "📑 Details",
          "callback_data": "mt5:cmd:/status details"}])
    assert res.reply_markup == expected


def test_pause_blocks_orders_and_counts_paused_leg(tmp_path):
    runner = _runner(tmp_path)
    runner.cfg.paused = True
    judas = [pb for pb in runner._get_playbooks()
             if pb.name == "judas_swing"][0]
    judas.live_signal = lambda *a, **k: [_judas_sig()]
    _run_path(runner)
    assert runner.executor.orders == []
    assert runner.blocked_stats()["legs"].get("paused") == 1


# ------------------------------------------------------- config get / set

def test_config_shows_safe_keys_only(tmp_path):
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    res, _ = mt5_router(OWNER).dispatch(_update("/config"), ctx)
    # PREMISE CORRECTION (owner ruling 2026-10-23): /config no
    # longer carries a fixed_lots key — sizing is dynamic-only
    # and reported as the risk rule.
    assert "sizing" in res.text and "dynamic" in res.text
    assert "fixed_lots" not in res.text
    assert "max_layers" in res.text
    assert "manipulation_filter" in res.text
    assert "pending_validity" in res.text
    assert "judas_swing: on" in res.text
    for banned in ("token", "secret", "password", "allow_live",
                   "GS_TELEGRAM", "api_key", "login"):
        assert banned not in res.text.lower()


def _set_and_confirm(runner, text):
    """Dispatch /set, extract the Confirm token, confirm it."""
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    res, _ = mt5_router(OWNER).dispatch(_update(text), ctx)
    assert res.reply_markup is not None
    data = res.reply_markup["inline_keyboard"][0][0]["callback_data"]
    action, token = parse_mt5_callback(data)
    assert action == "confirm"
    ok, msg = runner.confirm_pending(token)
    assert ok, msg
    return msg


def test_set_valid_applies_and_persists(tmp_path):
    # PREMISE CORRECTION (owner ruling 2026-10-23): the original
    # exercised /set fixed_lots — that key is revoked (see the
    # rejects test).  The applies-and-persists flow is pinned on
    # max_layers, a surviving safe key.
    runner = _runner(tmp_path)
    _set_and_confirm(runner, "/set max_layers 1")
    assert runner.cfg.layer_max_layers == 1
    stored = json.loads((tmp_path / "mt5_config.json").read_text())
    assert stored["max_layers"] == 1
    assert "fixed_lots" not in stored
    # Simulated restart: a fresh runner loads the persisted value.
    runner2 = _runner(tmp_path)
    assert runner2.cfg.layer_max_layers == 1


def test_set_playbook_and_filter_persist(tmp_path):
    runner = _runner(tmp_path)
    _set_and_confirm(runner, "/set playbook.judas_swing off")
    assert "judas_swing" in runner.cfg.disabled_playbooks
    _set_and_confirm(runner, "/set manipulation_filter off")
    assert runner.cfg.manipulation_filter is False
    # Owner 2026-12-12: bar-count expiry is gone — /set refuses
    # the key with the reason, never silently accepts a no-op.
    ctx = CommandContext(journal=runner.journal,
                         mt5_control=runner)
    res, _ = mt5_router(OWNER).dispatch(
        _update("/set pending_expiry_bars 12"), ctx)
    assert "validity" in res.text
    assert res.reply_markup is None
    _set_and_confirm(runner, "/set max_layers 1")
    assert runner.cfg.layer_max_layers == 1
    runner2 = _runner(tmp_path)
    assert "judas_swing" in runner2.cfg.disabled_playbooks
    assert runner2.cfg.manipulation_filter is False
    assert runner2.cfg.pending_expiry_bars == 4  # deprecated
    assert runner2.cfg.layer_max_layers == 1


def test_set_rejects_invalid_and_dangerous(tmp_path):
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    router = mt5_router(OWNER)
    cases = [
        "/set fixed_lots 0.05",        # revoked key (owner ruling
                                       # 2026-10-23): not a safe key
        "/set fixed_lots abc",         # revoked key, any value
        "/set max_layers 9",           # out of range
        "/set pending_expiry_bars 0",  # out of range
        "/set manipulation_filter maybe",
        "/set playbook.bogus on",      # no such playbook
        "/set allow_live true",        # live-trading permission: never
        "/set token FAKESECRET123",    # credential key: never
        "/set pause on",               # pause is not a /set key
        "/set",                        # usage
    ]
    for text in cases:
        res, _ = router.dispatch(_update(text), ctx)
        assert "rejected" in res.text or "usage" in res.text, text
        assert res.reply_markup is None  # no confirm staged
        assert "FAKESECRET123" not in res.text  # value never echoed
    assert not hasattr(runner.cfg, "fixed_lots")
    assert runner.cfg.layer_max_layers == 3
    assert runner.cfg.disabled_playbooks == ()
    assert runner.cfg.paused is False


# ------------------------------------------------------- confirm flow

def _drain_command_workers(runner, timeout=30.0):
    """Wait until every typed-command worker has delivered.

    Typed commands dispatch on a worker thread and the poller
    returns after the ack window (0.25s) with the worker owning
    delivery — under battery CPU contention a /status render
    outlives that window, so asserting sender.texts right
    after a poll raced the worker and read [] (battery36).
    Acquiring every worker slot proves no worker is in flight;
    a worker stuck past the timeout leaves the asserts to
    fail honestly on the missing reply."""
    import time

    from goldenswing.execution.mt5_runner import (
        _MAX_COMMAND_WORKERS,
        _command_worker_sem,
    )
    sem = _command_worker_sem(runner)
    deadline = time.monotonic() + timeout
    acquired = 0
    try:
        while acquired < _MAX_COMMAND_WORKERS:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not sem.acquire(
                    timeout=remaining):
                break
            acquired += 1
    finally:
        for _ in range(acquired):
            sem.release()


def _poll_with(runner, api):
    import os
    # The router reads GS_TELEGRAM_CHAT_ID per call; restore afterwards
    # so the env does not leak into other tests in the same process.
    old = os.environ.get("GS_TELEGRAM_CHAT_ID")
    os.environ["GS_TELEGRAM_CHAT_ID"] = OWNER
    try:
        runner.senders = [FakeSender()]
        runner._tg_api = api
        runner._tg_synced = True
        runner._tg_offset = 0
        runner._last_poll = 0.0
        runner._poll_telegram_commands()
        _drain_command_workers(runner)
    finally:
        if old is None:
            os.environ.pop("GS_TELEGRAM_CHAT_ID", None)
        else:
            os.environ["GS_TELEGRAM_CHAT_ID"] = old


def test_pause_requires_confirm_tap(tmp_path):
    runner = _runner(tmp_path)
    api = FakeApi([_callback("mt5:pause")])
    _poll_with(runner, api)
    # Pause button only staged the confirmation — nothing acted.
    assert runner.cfg.paused is False
    assert len(runner._confirm_tokens) == 1
    token = next(iter(runner._confirm_tokens))
    sends = [p for m, p in api.calls if m == "sendMessage"]
    assert sends and "Confirm" in sends[0]["text"]
    assert any(m == "answerCallbackQuery" for m, _ in api.calls)
    # Cancel aborts: still not paused.
    api2 = FakeApi([_callback(f"mt5:cancel:{token}")])
    _poll_with(runner, api2)
    assert runner.cfg.paused is False
    assert runner._confirm_tokens == {}
    edits = [p for m, p in api2.calls if m == "editMessageText"]
    assert edits and "cancelled" in edits[0]["text"].lower()


def test_confirm_tap_executes_pause_then_resume(tmp_path):
    runner = _runner(tmp_path)
    api = FakeApi([_callback("mt5:pause")])
    _poll_with(runner, api)
    token = next(iter(runner._confirm_tokens))
    api2 = FakeApi([_callback(f"mt5:confirm:{token}")])
    _poll_with(runner, api2)
    assert runner.cfg.paused is True
    edits = [p for m, p in api2.calls if m == "editMessageText"]
    assert edits and "PAUSED" in edits[0]["text"]
    # Resume: same two-step dance.
    api3 = FakeApi([_callback("mt5:resume")])
    _poll_with(runner, api3)
    assert runner.cfg.paused is True  # still paused: no Confirm yet
    token2 = next(iter(runner._confirm_tokens))
    api4 = FakeApi([_callback(f"mt5:confirm:{token2}")])
    _poll_with(runner, api4)
    assert runner.cfg.paused is False


def test_trim_button_trims_only_on_confirm(tmp_path):
    from goldenswing.execution.executor import OrderRequest
    runner = _runner(tmp_path)
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=1990.0, entry_ref=2000.0,
                       targets=[2030.0], atr=10.0, bar_index=5)
    runner.tick_manager.open(ticket=101, request=req, fill_price=2000.0,
                             entry_bar=6)
    runner.tick_manager.add_layer(101, entry=2010.0, volume=0.01,
                                  sl=2000.0, alert_id="x",
                                  playbook="judas_swing")
    # Broker truth (order6c trim reconciliation): the broker
    # holds the tracked 0.02 lots.
    from goldenswing.execution.executor import Position
    runner.executor._positions.append(Position(
        ticket=101, symbol="XAUUSD", direction=1, volume=0.02,
        entry_price=2000.0, sl=1987.5, tp=2030.0,
        magic=runner.cfg.magic, alert_id=""))
    api = FakeApi([_callback("mt5:trim")])
    _poll_with(runner, api)
    assert runner.executor.closes == []  # no Confirm yet
    token = next(iter(runner._confirm_tokens))
    api2 = FakeApi([_callback(f"mt5:confirm:{token}")])
    _poll_with(runner, api2)
    assert runner.executor.closes == [(101, 0.01)]
    edits = [p for m, p in api2.calls if m == "editMessageText"]
    assert edits and "trimmed" in edits[0]["text"].lower()


def test_cancel_pending_button_cancels_only_on_confirm(tmp_path):
    from goldenswing.execution.executor import PendingOrder
    runner = _runner(tmp_path)
    order = PendingOrder(ticket=777, symbol="XAUUSD", kind="limit",
                         direction=1, price=2000.0, volume=0.01,
                         sl=1990.0, tp=2030.0, magic=260101,
                         alert_id="MT5-judas_swing-5")
    runner._track_pending_order(
        order, playbook="judas_swing", zone=None, invalidation=1990.0,
        placed_bar=0, sig=None, verdict=None, track_request=None)
    api = FakeApi([_callback("mt5:cancel_pending")])
    _poll_with(runner, api)
    assert runner.executor.cancels == []  # no Confirm yet
    token = next(iter(runner._confirm_tokens))
    api2 = FakeApi([_callback(f"mt5:confirm:{token}")])
    _poll_with(runner, api2)
    assert runner.executor.cancels == [777]
    assert runner._pending_orders == {}


def test_refresh_button_delivers_fresh_status(tmp_path):
    # Live edit (owner order 2026-12-04 — no more 7–9-message dumps):
    # refresh edits the tapped message in place with the condensed
    # hub (one message, six sections) instead of dumping fresh
    # split messages through the send path.  Section-page buttons
    # live in the Details view now — the hub fits one message.
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    api = FakeApi([_callback("mt5:refresh")])
    _poll_with(runner, api)
    sender = runner.senders[0]
    assert sender.texts == []  # nothing dumped
    edits = [p for m, p in api.calls if m == "editMessageText"]
    assert len(edits) == 1
    assert "MT5 ENGINE STATUS" in edits[0]["text"]
    assert len(render_messages(edits[0]["text"])) == 1
    assert "mt5:cmd:/status details" in json.dumps(
        json.loads(edits[0]["reply_markup"]))
    assert any(m == "answerCallbackQuery" for m, _ in api.calls)


def test_poller_routes_callback_query_updates(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", OWNER)
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    api = FakeApi([_callback("mt5:refresh")])
    runner._tg_api = api
    runner._tg_synced = True
    runner._tg_offset = 0
    runner._last_poll = 0.0
    runner._poll_telegram_commands()
    # The refresh result is delivered as a live-page hub edit in
    # place (owner order 2026-12-04) — no split-send dump.
    assert not runner.senders[0].texts
    assert [p for m, p in api.calls if m == "editMessageText"]
    assert any(m == "answerCallbackQuery" for m, _ in api.calls)


# ------------------------------------------------------- owner-only

def test_non_owner_callback_refused_and_acts_on_nothing(tmp_path):
    runner = _runner(tmp_path)
    api = FakeApi([_callback("mt5:pause", from_id=99999,
                             chat_id=99999)])
    _poll_with(runner, api)
    assert runner.cfg.paused is False
    assert runner._confirm_tokens == {}
    answers = [p for m, p in api.calls if m == "answerCallbackQuery"]
    assert answers and "not authorized" in answers[0]["text"]
    assert not any(m == "sendMessage" for m, _ in api.calls)


def test_non_owner_command_silently_ignored(tmp_path):
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    res, chat = mt5_router(OWNER).dispatch(
        _update("/set max_layers 1", chat_id="99999"), ctx)
    assert res is None and chat is None
    assert runner.cfg.layer_max_layers == 3


def test_non_owner_status_gets_nothing(tmp_path):
    ctx = CommandContext(journal=None)
    res, chat = mt5_router(OWNER).dispatch(
        _update("/status", chat_id="99999"), ctx)
    assert res is None


# ------------------------------------------------- sender-keyed owner gate
# The owner taps in the alert-bot GROUP chat, not his DM: chat.id is
# the group, from.id is his user id.  A chat-only gate drops every
# one of his commands there, silently (the 2026-12-03 defect: two
# "Status" taps delivered, zero replies, while a forecast arrived
# in the same chat).  GS_TELEGRAM_OWNER_ID makes the gate
# sender-keyed; without it the legacy chat-id check still applies.

ALERT_CHAT = "-1004381594376"


def _update_from(text, chat_id, from_id, update_id=1):
    return {"update_id": update_id,
            "message": {"message_id": 1,
                        "chat": {"id": chat_id, "type": "group"},
                        "from": {"id": from_id},
                        "text": text}}


def test_owner_tap_in_alert_chat_answers_with_owner_user_id(tmp_path):
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner,
                         live_positions=[], pending_orders=[])
    res, _ = mt5_router(OWNER, owner_user_id=OWNER_INT).dispatch(
        _update_from("\U0001f4ca Status", ALERT_CHAT, OWNER_INT), ctx)
    assert res is not None and res.text


def test_owner_tap_in_alert_chat_dropped_without_owner_user_id(tmp_path):
    # Legacy fallback, unchanged: chat id configured to his user id,
    # no owner user id set, tap in the group chat -> still dropped.
    # (This is the defect shape; the fix is to SET the user id.)
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner,
                         live_positions=[], pending_orders=[])
    res, _ = mt5_router(OWNER).dispatch(
        _update_from("\U0001f4ca Status", ALERT_CHAT, OWNER_INT), ctx)
    assert res is None


def test_owner_tap_answers_with_user_id_and_no_chat_id(tmp_path):
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner,
                         live_positions=[], pending_orders=[])
    res, _ = mt5_router(None, owner_user_id=OWNER_INT).dispatch(
        _update_from("/status", ALERT_CHAT, OWNER_INT), ctx)
    assert res is not None and res.text


def test_stranger_in_owner_chat_refused_with_owner_user_id(tmp_path):
    # With the user id configured, the chat id alone no longer
    # admits anyone: a stranger tapping in the owner chat is silent.
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner,
                         live_positions=[], pending_orders=[])
    res, _ = mt5_router(OWNER, owner_user_id=OWNER_INT).dispatch(
        _update_from("/status", OWNER, 99999), ctx)
    assert res is None


def test_gated_out_command_journals_chat_sender_text(tmp_path):
    denied: list = []
    router = mt5_router(
        OWNER, owner_user_id=OWNER_INT,
        on_denied=lambda c, s, t: denied.append((c, s, t)))
    ctx = CommandContext(journal=None)
    res, _ = router.dispatch(
        _update_from("/status", ALERT_CHAT, 99999), ctx)
    assert res is None
    assert denied == [(ALERT_CHAT, "99999", "/status")]
    # A plain non-command message is not a gated-out command: no line.
    router.dispatch(_update_from("hello", ALERT_CHAT, 99999), ctx)
    assert len(denied) == 1


# ------------------------------------------- owner user derived from owner chat
# The startup line kept printing "owner user unset" while an owner chat
# was already configured — and the owner chat IS him (a positive id is
# a 1:1 DM chat with his own account). The gate must derive the owner
# user from the owner chat when no GS_TELEGRAM_OWNER_ID is set, so his
# taps in the alert-bot group chat stop being dropped. A negative
# (group) chat id must NOT derive. (Owner order 2026-12-04.)

def _poll_with_chat_only(runner, api, chat_env=OWNER):
    # Like _poll_with_owner_id but with NO owner user id set: the
    # router must derive it from the chat id (or derive nothing).
    import os
    old_chat = os.environ.get("GS_TELEGRAM_CHAT_ID")
    old_owner = os.environ.get("GS_TELEGRAM_OWNER_ID")
    os.environ["GS_TELEGRAM_CHAT_ID"] = chat_env
    os.environ.pop("GS_TELEGRAM_OWNER_ID", None)
    try:
        runner._command_router = None  # router reads env at build
        runner.senders = [FakeSender()]
        runner._tg_api = api
        runner._tg_synced = True
        runner._tg_offset = 0
        runner._last_poll = 0.0
        runner._poll_telegram_commands()
        _drain_command_workers(runner)
    finally:
        if old_chat is None:
            os.environ.pop("GS_TELEGRAM_CHAT_ID", None)
        else:
            os.environ["GS_TELEGRAM_CHAT_ID"] = old_chat
        if old_owner is None:
            os.environ.pop("GS_TELEGRAM_OWNER_ID", None)
        else:
            os.environ["GS_TELEGRAM_OWNER_ID"] = old_owner


def test_effective_owner_gate():
    # Deferred import: the helper does not exist on base, and the
    # failing-first run must fail these tests, not the whole file.
    from goldenswing.alerts.commands import effective_owner_gate
    # Explicit user id wins, never derived.
    assert effective_owner_gate("12345", "99999") == (
        "12345", "99999", "explicit")
    # Positive chat id (a DM with the owner) derives the user id.
    assert effective_owner_gate("12345", None) == (
        "12345", "12345", "derived")
    assert effective_owner_gate(12345, "") == ("12345", "12345", "derived")
    # Negative chat id is a group: nothing derives, stays chat-only.
    assert effective_owner_gate("-1004381594376", None) == (
        "-1004381594376", None, "group")
    # Nothing configured: unset, never a guess.
    assert effective_owner_gate(None, None) == (None, None, "unset")
    # Junk/empty ids canonicalize to None (tgsurface lane): echoing
    # the junk back is what let owner id "None" match a missing
    # sender.  Unset, never a guess, never a walk-through gate.
    assert effective_owner_gate("", None) == (None, None, "unset")
    assert effective_owner_gate("abc", None) == (None, None, "unset")
    assert effective_owner_gate("0", None) == (None, None, "unset")
    assert effective_owner_gate("None", "None") == (None, None, "unset")


def test_owner_tap_in_group_answers_with_derived_user_id(tmp_path):
    # Message path: chat id is his user id, no owner user id set —
    # on base this tap is dropped (chat-only gate cannot match the
    # group); fixed, the derived user id admits it.
    runner = _runner(tmp_path)
    api = FakeApi([_update_from("\U0001f4ca Status", ALERT_CHAT,
                                OWNER_INT)])
    _poll_with_chat_only(runner, api, chat_env=OWNER)
    texts = runner.senders[0].texts
    assert any("MT5 ENGINE STATUS" in t for t in texts)
    assert not any("command refused" in t for t in texts)


def test_owner_callback_tap_in_group_acts_with_derived_user_id(tmp_path):
    # Callback path: same env, a Refresh tap on a message in the
    # group chat — on base the chat half of the callback gate refuses
    # it (the message is not in the owner chat); fixed, the derived
    # user id is enough and the refresh is delivered.
    runner = _runner(tmp_path)
    api = FakeApi([_callback("mt5:refresh", chat_id=int(ALERT_CHAT),
                             from_id=OWNER_INT)])
    _poll_with_chat_only(runner, api, chat_env=OWNER)
    # The refresh IS delivered — to the owner's DM, not edited
    # into the group message (tg4b: status substance must not
    # land where group members can read it; in-DM taps still
    # edit in place).
    edits = [p for m, p in api.calls if m == "editMessageText"]
    assert not edits
    assert any("MT5 ENGINE STATUS" in t
               for t in runner.senders[0].texts)
    assert any(m == "answerCallbackQuery" for m, _ in api.calls)


def test_group_chat_id_derives_nothing_gate_stays_chat_only(tmp_path):
    # Negative chat id: the helper derives nothing and the router
    # keeps owner_user_id None.  tg2 lane: a group id names a room,
    # not the owner — with no owner user id NOBODY commands from
    # the group (the old chat-only fallback answered any member,
    # mirror recipient included).  The denied notice to the
    # configured chat names the fix (set GS_TELEGRAM_OWNER_ID).
    from goldenswing.alerts.commands import effective_owner_gate
    assert effective_owner_gate(ALERT_CHAT, None) == (
        ALERT_CHAT, None, "group")
    runner = _runner(tmp_path)
    api = FakeApi([_update_from("/status", ALERT_CHAT, 99999)])
    _poll_with_chat_only(runner, api, chat_env=ALERT_CHAT)
    assert runner._get_command_router().owner_user_id is None
    assert not any("MT5 ENGINE STATUS" in t
                   for t in runner.senders[0].texts)
    assert any("GS_TELEGRAM_OWNER_ID" in t
               for t in runner.senders[0].texts)


def test_denied_notice_names_effective_gate_never_unset_when_derived(
        tmp_path):
    # A stranger's tap with a derived gate: the owner-channel notice
    # must name the effective ids — on base it prints
    # "owner user unset" even though the chat id already names him.
    runner = _runner(tmp_path)
    api = FakeApi([_update_from("/status", ALERT_CHAT, 99999)])
    _poll_with_chat_only(runner, api, chat_env=OWNER)
    assert len(runner.senders[0].texts) == 1
    notice = runner.senders[0].texts[0]
    assert "99999" in notice
    assert OWNER in notice
    assert "unset" not in notice


def test_set_but_wrong_owner_id_still_fails_closed(tmp_path):
    # a66523c7 behaviour preserved: an explicit but WRONG owner user
    # id fails closed with the notice naming the configured (wrong)
    # id — derivation never overrides an explicit value.
    runner = _runner(tmp_path)
    api = FakeApi([_update_from("/status", ALERT_CHAT, OWNER_INT)])
    _poll_with_owner_id(runner, api, "77777")
    assert len(runner.senders[0].texts) == 1
    notice = runner.senders[0].texts[0]
    assert "77777" in notice
    assert str(OWNER_INT) in notice
    assert not any(m == "sendMessage" for m, _ in api.calls)


def test_startup_ping_names_derived_owner_user(tmp_path):
    # With a positive chat id and no owner user id, the startup ping
    # must print the EFFECTIVE user id and mark it derived — on base
    # it prints "owner user: unset".
    import os
    old_chat = os.environ.get("GS_TELEGRAM_CHAT_ID")
    old_owner = os.environ.get("GS_TELEGRAM_OWNER_ID")
    os.environ["GS_TELEGRAM_CHAT_ID"] = OWNER
    os.environ.pop("GS_TELEGRAM_OWNER_ID", None)
    try:
        runner = _runner(tmp_path)
        runner.senders = [FakeSender()]
        runner._send_startup_ping({"trade_mode": 0, "equity": 50.34})
    finally:
        if old_chat is None:
            os.environ.pop("GS_TELEGRAM_CHAT_ID", None)
        else:
            os.environ["GS_TELEGRAM_CHAT_ID"] = old_chat
        if old_owner is None:
            os.environ.pop("GS_TELEGRAM_OWNER_ID", None)
        else:
            os.environ["GS_TELEGRAM_OWNER_ID"] = old_owner
    assert runner.senders[0].texts
    ping = runner.senders[0].texts[0]
    assert OWNER in ping
    assert "(from owner chat)" in ping
    assert "unset" not in ping


def _poll_with_owner_id(runner, api, owner_id, chat_env=OWNER):
    import os
    old_chat = os.environ.get("GS_TELEGRAM_CHAT_ID")
    old_owner = os.environ.get("GS_TELEGRAM_OWNER_ID")
    os.environ["GS_TELEGRAM_CHAT_ID"] = chat_env
    os.environ["GS_TELEGRAM_OWNER_ID"] = owner_id
    try:
        runner._command_router = None  # router reads env at build
        runner.senders = [FakeSender()]
        runner._tg_api = api
        runner._tg_synced = True
        runner._tg_offset = 0
        runner._last_poll = 0.0
        runner._poll_telegram_commands()
        _drain_command_workers(runner)
    finally:
        if old_chat is None:
            os.environ.pop("GS_TELEGRAM_CHAT_ID", None)
        else:
            os.environ["GS_TELEGRAM_CHAT_ID"] = old_chat
        if old_owner is None:
            os.environ.pop("GS_TELEGRAM_OWNER_ID", None)
        else:
            os.environ["GS_TELEGRAM_OWNER_ID"] = old_owner


def test_poller_answers_owner_tap_in_alert_chat(tmp_path):
    runner = _runner(tmp_path)
    api = FakeApi([_update_from("\U0001f4ca Status", ALERT_CHAT,
                                OWNER_INT)])
    _poll_with_owner_id(runner, api, OWNER)
    assert runner.senders[0].texts


def test_poller_still_silent_for_stranger_tap(tmp_path):
    # DELIBERATELY CHANGED by the Dec-4 command-path fix (was: total
    # silence). A gated-out tap used to leave only a journal line, so
    # a mis-set GS_TELEGRAM_OWNER_ID read as total silence. Now the
    # OWNER channel gets one rate-limited notice naming the sender —
    # but the stranger still gets NO direct reply: dispatch returns
    # None (see test_non_owner_command_silently_ignored), nothing is
    # sent to the sender, and the only sender text is the notice to
    # the configured chat. The FakeApi records no sendMessage.
    runner = _runner(tmp_path)
    api = FakeApi([_update_from("/status", ALERT_CHAT, 99999)])
    _poll_with_owner_id(runner, api, OWNER)
    assert len(runner.senders[0].texts) == 1
    assert "99999" in runner.senders[0].texts[0]
    assert "not the configured owner" in runner.senders[0].texts[0]
    assert not [c for c in api.calls if c[0] == "sendMessage"]


def test_owner_callback_tap_acts_with_owner_user_id(tmp_path):
    # Live shape: the chat id IS the alert group (forecasts land
    # there), the user id is his.  Tapper matches the user id, the
    # message's chat matches the chat id.  tg4b: the hub renders
    # to the owner's DM, never edited into the group message
    # (status is owner-only; the group may hold the mirror
    # recipient).  In-DM taps still edit in place.
    runner = _runner(tmp_path)
    api = FakeApi([_callback("mt5:refresh", chat_id=int(ALERT_CHAT),
                             from_id=OWNER_INT)])
    _poll_with_owner_id(runner, api, OWNER, chat_env=ALERT_CHAT)
    edits = [p for m, p in api.calls if m == "editMessageText"]
    assert not edits
    assert any("MT5 ENGINE STATUS" in t
               for t in runner.senders[0].texts)
    assert any(m == "answerCallbackQuery" for m, _ in api.calls)


def test_stranger_callback_refused_with_owner_user_id(tmp_path):
    runner = _runner(tmp_path)
    api = FakeApi([_callback("mt5:pause", chat_id=int(ALERT_CHAT),
                             from_id=99999)])
    _poll_with_owner_id(runner, api, OWNER, chat_env=ALERT_CHAT)
    assert runner.cfg.paused is False
    assert not runner.senders[0].texts


# ------------------------------------------------------- no secret leakage

def test_no_command_output_leaks_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", FAKE_TOKEN)
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", OWNER)
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner,
                         live_positions=[],
                         pending_orders=[])
    router = mt5_router(OWNER)
    outputs = []
    for text in ("/status", "/config", "/position", "/pending",
                 "/trades", "/help"):
        res, _ = router.dispatch(_update(text), ctx)
        outputs.append(res.text or "")
    blob = "\n".join(outputs)
    assert FAKE_TOKEN not in blob
    assert "123456:" not in blob
    for banned in ("GS_TELEGRAM_BOT_TOKEN", "GS_MT5_PASSWORD",
                   "password", "secret", "api_key"):
        assert banned not in blob.lower()


def test_callback_api_payloads_never_carry_token(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", FAKE_TOKEN)
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", OWNER)
    runner = _runner(tmp_path)
    api = FakeApi([_callback("mt5:refresh"), _callback("mt5:config")])
    _poll_with(runner, api)
    blob = json.dumps(api.calls)
    assert FAKE_TOKEN not in blob
    assert "GS_TELEGRAM_BOT_TOKEN" not in blob


# ------------------------------------------------------- misc commands

def test_position_and_pending_commands_carry_buttons(tmp_path):
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner,
                         pending_orders=[
                             {"ticket": 777, "kind": "limit",
                              "direction": 1, "level": 2000.0,
                              "volume": 0.01, "sl": 1990.0,
                              "playbook": "judas_swing",
                              "expiry_bar": 12}])
    router = mt5_router(OWNER)
    res, _ = router.dispatch(_update("/position"), ctx)
    assert "OPEN POSITIONS" in res.text
    assert res.reply_markup == mt5_control_with_next(
        "/status", "/pending", "/trades")
    res, _ = router.dispatch(_update("/pending"), ctx)
    assert "#777" in res.text and "LIMIT" in res.text
    assert res.reply_markup == mt5_control_with_next(
        "/status", "/position", "/cancel_pending")


def test_pause_resume_cancel_commands_stage_confirm(tmp_path):
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    router = mt5_router(OWNER)
    for cmd in ("/pause", "/resume", "/trim", "/cancel_pending"):
        res, _ = router.dispatch(_update(cmd), ctx)
        assert res.reply_markup is not None, cmd
        assert "Confirm" in res.text
        assert runner._confirm_tokens  # staged, not acted
    assert runner.cfg.paused is False


def test_confirm_token_is_single_use(tmp_path):
    runner = _runner(tmp_path)
    token = runner.request_confirm("pause")
    ok, _ = runner.confirm_pending(token)
    assert ok and runner.cfg.paused is True
    ok2, msg = runner.confirm_pending(token)
    assert not ok2 and "expired" in msg


def test_set_without_live_runner_is_unavailable(tmp_path):
    ctx = CommandContext(journal=None)  # no mt5_control attached
    res, _ = mt5_router(OWNER).dispatch(_update("/set max_layers 1"),
                                        ctx)
    assert "unavailable" in res.text
    res, _ = mt5_router(OWNER).dispatch(_update("/pause"), ctx)
    assert "unavailable" in res.text


# ------------------------------------------------- persistent reply menu

def test_start_and_menu_show_persistent_keyboard(tmp_path):
    from goldenswing.execution.mt5_commands import MENU_KEYBOARD
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    router = mt5_router(OWNER)
    for cmd in ("/start", "/menu"):
        res, _ = router.dispatch(_update(cmd), ctx)
        assert res.reply_markup == MENU_KEYBOARD
        kb = res.reply_markup
        assert kb["is_persistent"] is True
        assert kb["resize_keyboard"] is True
        assert kb["one_time_keyboard"] is False
        rows = [[b["text"] for b in row] for row in kb["keyboard"]]
        # Septorch-style: bottom-menu buttons carry emoji labels.
        assert rows == [["📊 Status", "📈 Positions", "⏳ Pendings"],
                        ["🎯 Playbooks", "⚙️ Config", "📊 Trades"],
                        ["📦 Harvest", "⏸️ Pause", "▶️ Resume"]]


def test_menu_buttons_route_to_handlers(tmp_path):
    runner = _runner(tmp_path)
    # Mirror the live ctx (mt5_runner._command_context): without
    # journal_path/reports_dir, Harvest fell back to cwd/data and
    # packed whatever the checkout happened to hold — and now
    # rightly refuses an empty bundle when it holds nothing.
    ctx = CommandContext(journal=runner.journal, mt5_control=runner,
                         journal_path=tmp_path / "mt5_journal.jsonl",
                         reports_dir=tmp_path / "reports",
                         pending_orders=[])
    router = mt5_router(OWNER)
    cases = {
        "Status": "MT5 ENGINE STATUS",
        "status": "MT5 ENGINE STATUS",  # case-insensitive
        "Positions": "MT5 OPEN POSITIONS",
        "Pendings": "MT5 PENDING ORDERS",
        "Playbooks": "judas_swing",
        "Config": "MT5 LIVE CONFIG",
        "Trades": "no closed MT5 trades yet",
    }
    for label, needle in cases.items():
        res, _ = router.dispatch(_update(label), ctx)
        assert res is not None and needle in (res.text or ""), label
    # Pause / Resume buttons stage the same confirm flow as /pause.
    res, _ = router.dispatch(_update("Pause"), ctx)
    assert res.reply_markup is not None and "Confirm" in res.text
    assert runner._confirm_tokens
    res, _ = router.dispatch(_update("Resume"), ctx)
    assert res.reply_markup is not None and "Confirm" in res.text
    # Harvest button runs the same handler as /harvest.  A real
    # journal file must exist to pack: an empty bundle is now a
    # named refusal, never a success-shaped ZIP.
    (tmp_path / "mt5_journal.jsonl").touch(exist_ok=True)
    res, _ = router.dispatch(_update("Harvest"), ctx)
    assert res.document is not None, res.text


def test_menu_buttons_owner_only(tmp_path):
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    for label in ("Status", "Pause", "Harvest", "Config"):
        res, chat = mt5_router(OWNER).dispatch(
            _update(label, chat_id="99999"), ctx)
        assert res is None and chat is None, label
    assert runner._confirm_tokens == {}


def test_menu_button_via_poller_is_answered(tmp_path):
    runner = _runner(tmp_path)
    api = FakeApi([{"update_id": 1,
                    "message": {"message_id": 1,
                                "chat": {"id": OWNER_INT,
                                         "type": "private"},
                                # Real Telegram updates always carry
                                # message.from.id; the sender-keyed
                                # gate (derived from the chat id)
                                # denies a senderless update.
                                "from": {"id": OWNER_INT},
                                "text": "Status"}}])
    _poll_with(runner, api)
    sender = runner.senders[0]
    assert sender.texts and "MT5 ENGINE STATUS" in sender.texts[0]


def test_playbooks_command_shows_state_and_counts(tmp_path):
    runner = _runner(tmp_path)
    runner._signal_counts["judas_swing"] = 3
    runner.cfg.disabled_playbooks = ("turtle_soup",)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    res, _ = mt5_router(OWNER).dispatch(_update("/playbooks"), ctx)
    assert "judas_swing: executing, on, signals 3" in res.text
    # turtle_soup is live (no shadow tier) and shows as
    # executing — the kill switch only flips it off.
    assert "turtle_soup: executing, off, signals 0" in res.text
    assert "qm_m5: executing, on" in res.text
    assert res.reply_markup == mt5_control_with_next(
        "/status", "/config", "/set")


def test_reply_menu_and_inline_buttons_coexist(tmp_path):
    """Two surfaces, two messages: /menu sends the reply keyboard,
    /status sends inline buttons — neither clobbers the other."""
    from goldenswing.execution.mt5_commands import MENU_KEYBOARD
    runner = _runner(tmp_path)
    sender = FakeSender()
    runner.senders = [sender]
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    router = mt5_router(OWNER)
    menu_res, _ = router.dispatch(_update("/menu"), ctx)
    runner._reply_command(menu_res)
    status_res, _ = router.dispatch(_update("/status"), ctx)
    runner._reply_command(status_res)
    assert sender.markups[0] == MENU_KEYBOARD
    assert "inline_keyboard" in (sender.markups[1] or {})


# ------------------------------------------------------- poller failure (lane-gs-pollfix)
# A dead getUpdates poller used to look exactly like "no new
# commands": a 409 Conflict (a second process polling the same
# bot) and any transport failure both vanished into [].  These
# tests pin the loud path: journal + console + owner page.


class ConflictApi:
    """Every getUpdates call answers 409 — a second process owns
    the poll (the owner's live symptom: commands dead while
    sends still work)."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method, payload):
        self.calls.append((method, payload))
        if method == "getUpdates":
            return {"ok": False, "error_code": 409,
                    "description": "Conflict: terminated by other "
                    "getUpdates request; make sure that only one "
                    "bot instance is running"}
        return {"ok": True, "result": {}}


class RaisingApi:
    """getUpdates raises — transport dead."""

    def __call__(self, method, payload):
        if method == "getUpdates":
            raise ConnectionError("boom")
        return {"ok": True, "result": {}}


class EmptyApi:
    """getUpdates returns {} — no payload at all."""

    def __call__(self, method, payload):
        return {}


def _journal_notes(runner):
    return [r.get("text", "") for r in runner.journal.records()]


def _poll_many(runner, api, n):
    """Poll n times, keeping each call's sender ( _poll_with
    replaces runner.senders every call)."""
    senders = []
    for _ in range(n):
        _poll_with(runner, api)
        senders.append(runner.senders[0])
    return senders


def test_poll_409_conflict_is_loud_counts_and_pages_owner(tmp_path):
    runner = _runner(tmp_path)
    api = ConflictApi()
    senders = _poll_many(runner, api, 3)
    assert runner._tg_poll_failures == 3
    assert runner._tg_poll_last_error
    assert "409" in runner._tg_poll_last_error
    assert "another process" in runner._tg_poll_last_error
    notes = _journal_notes(runner)
    assert any("409" in n and "another process" in n for n in notes)
    # The owner is paged once, on the 3rd consecutive failure.
    alert_texts = [t for s in senders for t in s.texts
                   if "command poller failing" in t]
    assert len(alert_texts) == 1
    assert "409" in alert_texts[0]
    assert runner._tg_poll_alerted is True
    # A 4th failure does not page again (one page per streak).
    senders4 = _poll_many(runner, api, 1)
    assert runner._tg_poll_failures == 4
    assert not [t for t in senders4[0].texts
                if "command poller failing" in t]


def test_poll_transport_failure_is_loud(tmp_path):
    runner = _runner(tmp_path)
    _poll_with(runner, RaisingApi())
    assert runner._tg_poll_failures == 1
    assert "transport" in runner._tg_poll_last_error
    notes = _journal_notes(runner)
    assert any("transport" in n for n in notes)


def test_poll_empty_response_is_a_failure_not_silence(tmp_path):
    runner = _runner(tmp_path)
    _poll_with(runner, EmptyApi())
    assert runner._tg_poll_failures == 1
    assert "empty response" in runner._tg_poll_last_error


def test_poll_success_resets_failure_streak(tmp_path):
    runner = _runner(tmp_path)
    _poll_many(runner, ConflictApi(), 2)
    assert runner._tg_poll_failures == 2
    _poll_with(runner, FakeApi([]))
    assert runner._tg_poll_failures == 0
    assert runner._tg_poll_last_error == ""
    assert runner._tg_poll_alerted is False
    assert runner._tg_poll_last_ok is not None


def test_poll_line_reports_state(tmp_path):
    runner = _runner(tmp_path)
    assert "ON" in runner.poll_line()
    assert "never" in runner.poll_line()
    _poll_with(runner, ConflictApi())
    line = runner.poll_line()
    assert "FAILING" in line
    assert "409" in line
    assert "1 consecutive failure" in line
    runner.cfg.poll_commands = False
    assert "OFF" in runner.poll_line()


def test_status_renders_poll_and_eval_sections(tmp_path):
    # Command Poll + Live Evaluation live behind Details now.
    runner = _runner(tmp_path)
    ctx = CommandContext(journal=runner.journal, mt5_control=runner)
    res, _ = mt5_router(OWNER).dispatch(_update("/status details"), ctx)
    assert "Command Poll" in res.text
    assert "command polling: ON" in res.text
    assert "Live Evaluation" in res.text
    assert "live evaluation:" in res.text
