"""Survey finding 1.8: the post-print reaction gate is gone.

For ~30 minutes after an EXTREME print's window closes, an entry
needed the first post-print structure (a displacement / structure
shift in the funding report).  Without it the order was refused:
"the desk trades the reaction, it does not front-run it."

What a trader does instead: trade the tape after news.  A
post-news entry does not need a displacement print first — the
level, the stop and the structure already read are the trade.

The news PAUSE itself (no new entries inside a high-impact
window) is the owner's gate and is untouched: an entry inside the
window still refuses on both versions.

Math pinned here (fake feed equity 10000, k = 0.01, C = 1.0):
risk $100 over the buffered stop (entry 96, invalidation 100,
ATR 2.0, buffer 0.25x ATR -> stop 100.5, distance 4.5) sizes
0.22 lots at the doctrine size before the owner's session leg
(lane 7).  The reaction tick 14:25 UTC is an overlap session
(owner mult 1.2x), so the placing tests expect 0.22 x 1.2 =
0.26 lots; the after-window tick 15:00 UTC is newyork (1.1x),
so it expects 0.24 lots.  Both multipliers are the owner's
session leg — verified live from session_of/session_multiplier,
not assumed.

The finding is latent: 0 occurrences in the 10-day replay
window and 0 news notes in the Hot Scalp Nov 26-27 replay — no
EXTREME print fell in either.  These unit tests carry the proof.
"""
from __future__ import annotations

import time as _time
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from test_funnel_m5 import _qm_runner
from test_p3_trader import _flat_h1

from goldenswing.live.news import NewsCalendar, NewsEvent

# NFP print Wed 2026-10-14 13:30 UTC.  Pause window 13:15-14:15.
# Reaction window 14:15-14:45.  Tick 14:25 sits inside the
# reaction window and outside the pause.
PRINT = datetime(2026, 10, 14, 13, 30, tzinfo=timezone.utc)
TICK = datetime(2026, 10, 14, 14, 25, tzinfo=timezone.utc)
PAUSE_TICK = datetime(2026, 10, 14, 13, 30, tzinfo=timezone.utc)
AFTER_TICK = datetime(2026, 10, 14, 15, 0, tzinfo=timezone.utc)


def _reaction_calendar(now=TICK):
    """Real NewsCalendar, clock pinned at ``now``, one NFP print
    in its cache — reaction_state(TICK) is the NFP.  The clock
    must follow the test's tick: execution_state() reads the
    calendar clock, not the tick datetime."""
    cal = NewsCalendar(clock=lambda: now)
    cal._cached = [NewsEvent("NFP", PRINT)]
    cal._cached_at = _time.time()
    return cal


def _order_runner(tmp_path, *, tick_time="2026-10-14 14:25:00",
                  **cfg_kw):
    """Direct _place_live_order harness (test_sizing_doctrine
    shape), with the news pause ON and the reaction calendar in.
    The thesis keeper is off: it is not sizing."""
    tick = pd.Timestamp(tick_time, tz="UTC").to_pydatetime()
    kw = {"news_pause_enabled": True,
          "judgment_thesis_active_enabled": False,
          "news_calendar": _reaction_calendar(tick)}
    kw.update(cfg_kw)
    runner = _qm_runner(tmp_path, **kw)
    runner._stack = SimpleNamespace(frames={"H1": _flat_h1(30, 95.0)})
    runner._last_tick = {"mid": 95.0, "bid": 94.9, "ask": 95.1,
                         "spread": 0.2,
                         "time": pd.Timestamp(tick_time, tz="UTC")}
    return runner


def _sig():
    return SimpleNamespace(
        direction=-1, index=0, score=60.0, entry_ref=96.0,
        invalidation=100.0, targets=[89.0], atr=2.0, factors=[],  # 1.50R floor: 90 paid 1.41R net
        kind="qm")


_GREEN_ZONE = {"score": 90.0, "displacement_atr": 2.5, "tf": "W1"}


def _place(runner, *, funding=None):
    stats: dict = {}
    runner._place_live_order(SimpleNamespace(name="qm_m5"), _sig(),
                             stats, funding=funding,
                             zone_d=dict(_GREEN_ZONE))
    return stats


def _notes(runner):
    return [r.get("text", "") for r in runner.journal.records()
            if r.get("type") == "note"]


# ------------------------------------------------------- the gate itself

def test_post_print_entry_without_structure_places(tmp_path):
    """The finding: inside the reaction window, with NO first
    displacement / structure print yet (funding None), the order
    was REFUSED on unfixed code (gate_reaction).  After the fix it
    places at the doctrine size — the tape is the trade."""
    runner = _order_runner(tmp_path)
    stats = _place(runner, funding=None)
    assert len(runner.executor.orders) == 1
    # 0.22 doctrine lots x the owner's overlap session leg 1.2.
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.26)
    assert stats.get("gate_reaction", 0) == 0
    assert any("trading the tape after NFP" in t
               for t in _notes(runner))


def test_post_print_entry_with_structure_places(tmp_path):
    """Guard: the old sanctioned shape (structure HAS printed)
    still places — on both versions.  The funding read survives
    as evidence in the journal note."""
    funding = SimpleNamespace(
        events=[SimpleNamespace(kind="displacement")])
    runner = _order_runner(tmp_path)
    stats = _place(runner, funding=funding)
    assert len(runner.executor.orders) == 1
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.26)
    assert stats.get("gate_reaction", 0) == 0
    assert any("structure printed" in t for t in _notes(runner))


def test_pause_inside_window_still_refuses(tmp_path):
    """Guard: the owner's news PAUSE is untouched.  Inside the
    window (tick at the print itself) the order still refuses —
    on both versions — with the news-pause reason, not the
    reaction gate."""
    runner = _order_runner(tmp_path, tick_time="2026-10-14 13:30:00")
    stats = _place(runner, funding=None)
    assert len(runner.executor.orders) == 0
    assert stats.get("gate_news", 0) == 1
    assert any("news pause" in t for t in _notes(runner))


def test_entry_after_reaction_window_places(tmp_path):
    """Guard: after the reaction window closes (15:00, an hour
    past the window end) the order places on both versions —
    the gate never reached this far."""
    runner = _order_runner(tmp_path, tick_time="2026-10-14 15:00:00")
    stats = _place(runner, funding=None)
    assert len(runner.executor.orders) == 1
    # 0.22 doctrine lots x the owner's newyork session leg 1.1.
    assert runner.executor.orders[0]["volume"] == pytest.approx(0.24)
    assert stats.get("gate_reaction", 0) == 0
    assert not any("post-print reaction" in t
                   for t in _notes(runner))


def test_reaction_state_still_reads_the_window(tmp_path):
    """Guard: reaction_state() itself is unchanged — the desk
    still knows it is inside a reaction window (the read stays,
    only the refusal goes)."""
    cal = _reaction_calendar()
    st = cal.reaction_state(TICK)
    assert st is not None and st.title == "NFP"
    assert cal.reaction_state(AFTER_TICK) is None
    assert cal.reaction_state(PAUSE_TICK) is None
