"""Store setups fire on their OWN triggers (origination 2026-11-28).

The trigger machine armed ``self._pending`` ONLY from the hierarchy
live setup — a family setup armed in the store could only bind
opportunistically to a hierarchy-driven fire in the same direction.
``MT5Runner._evaluate_store_setup_triggers`` (phase 3, right after
the hierarchy pending's confirm shot) watches each armed store
setup's own entry zone on its own entry clock: a just-closed
entry-clock bar touching the zone (wick = touch) plus the POI
confirmation family confirming fires it through the production
``_run_live_signal`` — seam, judgment, binding and lifecycle
unchanged.

What this file pins:
- the translator: zone/buf/bias from the setup + the MEASURED
  live setup (never assumed equal to the direction);
- a store setup fires with NO hierarchy pending involved (the
  exact gap: the pending is never armed in these tests);
- no fire without a zone touch; no fire when the entry-clock bar
  closed beyond the invalidation (the setup is invalidated);
- a wick-only touch (close outside the zone) still fires when the
  confirmation family confirms — the probe's close-in-zone rule
  would have missed it;
- one fire per setup per entry-clock bar (last_fired_bar);
- a setup whose entry clock did not close gets no shot.
"""
from __future__ import annotations

import pandas as pd
import pytest
from test_mt5_tick_clock import _frames, _runner, _tick

from goldenswing.execution import setup_lifecycle as _setup_lc
from goldenswing.execution.mt5_runner import _store_setup_as_hierarchy
from goldenswing.execution.setup_lifecycle import (
    STAGE_REJECTED,
    TrackedSetup,
)
from goldenswing.live.hierarchy import live_setup


def _live_zone(runner):
    setup = live_setup(runner._stack)
    assert setup is not None
    return setup


def _store_setup(runner, *, playbook="inversion", direction=1,
                 zone=None, invalidation=None, trigger_tf="M15",
                 setup_id="test-store-1"):
    live = _live_zone(runner)
    zone = zone if zone is not None else [live["zone"]["bottom"],
                                          live["zone"]["top"]]
    if invalidation is None:
        invalidation = (zone[0] - live["buf"] if direction > 0
                        else zone[1] + live["buf"])
    setup = TrackedSetup(
        setup_id=setup_id, parent_setup_id=setup_id, playbook=playbook,
        route="h1_roster", direction=direction,
        entry_zone=[float(zone[0]), float(zone[1])],
        entry_ref=float((zone[0] + zone[1]) / 2),
        invalidation=float(invalidation), trigger_tf=trigger_tf)
    assert runner._setup_store.register(
        setup, ts="2026-10-14 07:45:00+00:00") is True
    runner._transition_setup(setup, _setup_lc.STAGE_ARMED, "test arm")
    return setup


def _breaker_feed():
    """The 08:45 tick's feed: the M15 bars through the 08:30
    breaker bar (the same bars the hierarchy confirm test uses),
    everything else empty."""
    new_m15 = _frames(m15_n=24, shift_hours=-2)["M15"].iloc[20:23]

    class FakeFeed:
        def fetch_new_all(self, cursors, tfs=None):
            empty = pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"])
            return {"M15": new_m15, "H1": empty, "M30": empty,
                    "M5": empty, "H4": empty, "D1": empty}

    return FakeFeed()


def _armed(runner, setup_id):
    got = runner._setup_store.get(setup_id)
    assert got is not None
    return got


# ---------------------------------------------------------- translator

def test_translator_long_uses_bottom_edge_for_buf():
    setup = TrackedSetup(
        setup_id="x", parent_setup_id="x", playbook="inversion",
        route="h1_roster", direction=1,
        entry_zone=[1990.0, 1995.0], entry_ref=1992.0,
        invalidation=1988.0, trigger_tf="M15")
    live = {"bias_h4": 1, "h4_context": "aligned",
            "h4_highs": [2000.0], "h4_lows": [1985.0],
            "regime": "trend", "bias_d1": 1, "size_mult": 1.0}
    out = _store_setup_as_hierarchy(setup, live)
    assert out["zone"] == {"top": 1995.0, "bottom": 1990.0}
    # Long: the stop side is the zone bottom.
    assert out["buf"] == pytest.approx(2.0)
    assert out["bias_h4"] == 1
    assert out["h4_context"] == "aligned"
    assert out["h4_highs"] == [2000.0]
    assert out["h4_lows"] == [1985.0]
    assert out["regime"] == "trend"
    assert out["bias_d1"] == 1
    # Survey finding 1.7: the translator carries no size_mult any
    # more — the regime never sizes an order (the input dict may
    # still carry one; it is dropped, not passed through).
    assert "size_mult" not in out
    assert out["entry_clock"] == "M15"
    assert "arm" not in out  # no continuation arm on a store setup


def test_translator_short_uses_top_edge_and_measured_bias():
    setup = TrackedSetup(
        setup_id="x", parent_setup_id="x", playbook="inversion",
        route="h1_roster", direction=-1,
        entry_zone=[1990.0, 1995.0], entry_ref=1992.0,
        invalidation=1998.0, trigger_tf="H1",
        live_context={"regime": "range"})
    # MEASURED H4 bias disagrees with the direction (a pullback):
    # the translator must report the measured bias, never assume
    # it equals the direction.
    live = {"bias_h4": 1, "h4_context": "pullback",
            "h4_highs": [2000.0], "h4_lows": [1985.0],
            "regime": "trend", "bias_d1": 1, "size_mult": 0.5}
    out = _store_setup_as_hierarchy(setup, live)
    # Short: the stop side is the zone top.
    assert out["buf"] == pytest.approx(3.0)
    assert out["bias_h4"] == 1
    assert out["h4_context"] == "pullback"
    assert out["regime"] == "range"  # the setup's own regime wins
    # Survey finding 1.7: the translator carries no size_mult any
    # more — the input's 0.5x is dropped, not passed through.
    assert "size_mult" not in out
    assert out["entry_clock"] == "H1"


def test_translator_no_live_setup_records_no_bias():
    # Survey finding 2.3: with no live setup at all there is no
    # measured bias — the translator records ABSENT (None), never
    # the setup's direction restated as a bias.  The old code
    # fell back to the direction, and the judgment's htf_bias
    # read then voted for the candidate out of nothing.
    setup = TrackedSetup(
        setup_id="x", parent_setup_id="x", playbook="inversion",
        route="h1_roster", direction=-1,
        entry_zone=[1990.0, 1995.0], entry_ref=1992.0,
        invalidation=1998.0, trigger_tf="M15")
    out = _store_setup_as_hierarchy(setup, None)
    assert out["bias_h4"] is None
    assert out["h4_context"] == ""
    assert out["h4_highs"] == [] and out["h4_lows"] == []
    assert out["regime"] == "trend"
    assert out["bias_d1"] is None


def test_translator_flat_bias_is_measured_not_absent():
    # A measured flat (0) is a value, not an absence: the live
    # setup's 0 passes through as 0 (the judgment maps it to no
    # vote on its own — the translator must not turn it into
    # None, and must never turn it into the direction).
    setup = TrackedSetup(
        setup_id="x", parent_setup_id="x", playbook="inversion",
        route="h1_roster", direction=1,
        entry_zone=[1990.0, 1995.0], entry_ref=1992.0,
        invalidation=1988.0, trigger_tf="M15")
    live = {"bias_h4": 0, "h4_context": "flat",
            "h4_highs": [], "h4_lows": [],
            "regime": "range", "bias_d1": 0}
    out = _store_setup_as_hierarchy(setup, live)
    assert out["bias_h4"] == 0
    assert out["bias_d1"] == 0
    assert out["regime"] == "range"


# ------------------------------------------------------- the store fire

def test_store_setup_fires_without_hierarchy_pending(tmp_path):
    """The gap, pinned: an armed store setup fires on its own
    trigger with the hierarchy pending NEVER armed."""
    runner = _runner(tmp_path, m15_n=20, shift_hours=-2)
    live = _live_zone(runner)
    _store_setup(runner, playbook="inversion")
    fired = []
    runner._run_live_signal = lambda pend, tick, st: fired.append(
        pend)
    runner.feed = _breaker_feed()
    stats: dict = {"bars": 0}
    assert runner._pending is None
    runner._refresh_bars(_tick("2026-10-14 08:45", 2000.5), stats)
    # No hierarchy pending was ever armed — the fire is the store
    # setup's own.
    assert runner._pending is None
    assert len(fired) == 1
    pend = fired[0]
    assert pend["trigger"] == "bos"
    assert pend["direction"] == 1
    assert pend["entry_clock"] == "M15"
    assert pend["entry"] == pytest.approx(2000.5)
    # The arming setup rides along with MEASURED H4 context.
    assert pend["setup"]["zone"] == {
        "top": live["zone"]["top"], "bottom": live["zone"]["bottom"]}
    assert pend["setup"]["bias_h4"] == 1
    assert pend["setup"]["h4_context"] == "aligned"
    # Stop lands exactly on the setup's invalidation.
    assert pend["stop"] == pytest.approx(
        live["zone"]["bottom"] - live["buf"], abs=1e-9)
    assert stats.get("triggers", 0) == 1
    assert _armed(runner, "test-store-1").last_fired_bar == \
        str(pd.Timestamp("2026-10-14 08:30", tz="UTC"))
    journal = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "store trigger fired bos +1" in journal
    assert "inversion setup test-store-1" in journal


def test_store_setup_no_fire_without_touch(tmp_path):
    runner = _runner(tmp_path, m15_n=20, shift_hours=-2)
    # Zone far above the bars, with the invalidation BELOW the
    # current price (a long setup's stop sits below its zone; an
    # invalidation above the price would already be dead — the
    # Close Rule, same as _upkeep_setups — so the no-touch case
    # needs a live invalidation).
    _store_setup(runner, playbook="inversion",
                         zone=[2010.0, 2012.0], invalidation=1990.0,
                         setup_id="test-far")
    fired = []
    runner._run_live_signal = lambda pend, tick, st: fired.append(
        pend)
    runner.feed = _breaker_feed()
    runner._refresh_bars(_tick("2026-10-14 08:45", 2000.5), {})
    assert fired == []
    assert _armed(runner, "test-far").stage == _setup_lc.STAGE_ARMED
    assert _armed(runner, "test-far").last_fired_bar is None


def test_store_setup_close_beyond_invalidation_invalidates(tmp_path):
    """Wick touches the zone but the bar CLOSED beyond the
    invalidation: the Close Rule kills the setup, no fire."""
    runner = _runner(tmp_path, m15_n=20, shift_hours=-2)
    live = _live_zone(runner)
    _store_setup(runner, playbook="inversion")
    # Replace the breaker bar with one whose wick dips into the
    # zone but whose close is below the invalidation (long).
    inv = live["zone"]["bottom"] - live["buf"]
    bar = _frames(m15_n=24, shift_hours=-2)["M15"].iloc[[22]].copy()
    bar.loc[bar.index[0], ["open", "high", "low", "close"]] = [
        1999.0, 2000.0, 1996.0, 1997.0]
    assert 1997.0 < inv  # closed beyond the invalidation
    assert float(bar["low"].iloc[0]) <= live["zone"]["top"] \
        and float(bar["high"].iloc[0]) >= live["zone"]["bottom"]

    class FakeFeed:
        def fetch_new_all(self, cursors, tfs=None):
            empty = pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"])
            return {"M15": bar, "H1": empty, "M30": empty,
                    "M5": empty, "H4": empty, "D1": empty}

    fired = []
    runner._run_live_signal = lambda pend, tick, st: fired.append(
        pend)
    runner.feed = FakeFeed()
    runner._refresh_bars(_tick("2026-10-14 08:45", 2000.5), {})
    assert fired == []
    assert _armed(runner, "test-store-1").stage == \
        _setup_lc.STAGE_INVALIDATED


def test_store_setup_wick_touch_fires(tmp_path):
    """The close is OUTSIDE the zone (above it, long) — the
    probe's close-in-zone rule would miss this touch — but the
    wick dipped into the zone and the confirmation family
    confirms on the bar, so it fires."""
    runner = _runner(tmp_path, m15_n=20, shift_hours=-2)
    # A narrow zone the breaker bar only grazes with its low:
    # bar [1999.0, 2000.8], close 2000.8 — above the zone top.
    _store_setup(runner, playbook="inversion",
                         zone=[1999.0, 1999.5], invalidation=1997.0)
    fired = []
    runner._run_live_signal = lambda pend, tick, st: fired.append(
        pend)
    runner.feed = _breaker_feed()
    runner._refresh_bars(_tick("2026-10-14 08:45", 2000.5), {})
    assert len(fired) == 1
    assert fired[0]["trigger"] == "bos"
    assert fired[0]["direction"] == 1


def test_store_setup_one_fire_per_entry_bar(tmp_path):
    runner = _runner(tmp_path, m15_n=20, shift_hours=-2)
    _store_setup(runner, playbook="inversion")
    fired = []
    runner._run_live_signal = lambda pend, tick, st: fired.append(
        pend)
    runner.feed = _breaker_feed()
    tick = _tick("2026-10-14 08:45", 2000.5)
    runner._refresh_bars(tick, {})
    assert len(fired) == 1
    # The same appended batch re-evaluated must not re-fire: the
    # guard is the bar the setup already fired on.
    runner._evaluate_store_setup_triggers(
        tick, ["M15"], {"M15": 3}, {})
    assert len(fired) == 1


def test_store_setup_no_shot_when_its_clock_did_not_close(tmp_path):
    """An H1 setup gets no confirm shot on an M15-only close —
    the setup fires on ITS OWN entry clock, never another's."""
    runner = _runner(tmp_path, m15_n=20, shift_hours=-2)
    _store_setup(runner, playbook="inversion",
                         trigger_tf="H1", setup_id="test-h1")
    fired = []
    runner._run_live_signal = lambda pend, tick, st: fired.append(
        pend)
    runner.feed = _breaker_feed()
    runner._refresh_bars(_tick("2026-10-14 08:45", 2000.5), {})
    assert fired == []
    assert _armed(runner, "test-h1").stage == _setup_lc.STAGE_ARMED


def test_second_setup_rejected_by_first_fire_does_not_fire(tmp_path):
    """Stale-snapshot guard: an earlier fire in the same phase-3
    pass can route a later setup in the snapshot to a terminal
    stage (REJECTED via _apply_lifecycle_routing) — the loop
    must re-check liveness before firing it, or the dead setup
    fires anyway and binds nothing ("no_armed_instances")."""
    runner = _runner(tmp_path, m15_n=20, shift_hours=-2)
    first = _store_setup(runner, setup_id="test-store-a")
    second = _store_setup(runner, setup_id="test-store-b")
    fired = []

    def _capture(pend, tick, stats):
        # Simulate the routing side effect of the first fire:
        # the second setup is rejected before its turn.  The
        # snapshot list is ordered by (created_ts, setup_id),
        # so the first call is test-store-a's fire.
        if not fired:
            runner._transition_setup(
                second, STAGE_REJECTED,
                "simulated routing rejection")
        fired.append(pend)

    runner._run_live_signal = _capture
    runner.feed = _breaker_feed()
    runner._refresh_bars(_tick("2026-10-14 08:45", 2000.5), {})
    assert len(fired) == 1
    # Store reads are copies now: re-read for fired state.
    assert runner._setup_store.get(
        first.setup_id).last_fired_bar is not None
    assert runner._setup_store.get(
        second.setup_id).last_fired_bar is None


def test_two_armed_setups_both_fire_when_neither_rejected(tmp_path):
    """The liveness re-check must not over-skip: two setups that
    stay armed both fire on the same breaker bar."""
    runner = _runner(tmp_path, m15_n=20, shift_hours=-2)
    first = _store_setup(runner, setup_id="test-store-a")
    second = _store_setup(runner, setup_id="test-store-b")
    fired = []
    runner._run_live_signal = lambda pend, tick, stats: fired.append(pend)
    runner.feed = _breaker_feed()
    runner._refresh_bars(_tick("2026-10-14 08:45", 2000.5), {})
    assert len(fired) == 2
    assert runner._setup_store.get(
        first.setup_id).last_fired_bar is not None
    assert runner._setup_store.get(
        second.setup_id).last_fired_bar is not None
