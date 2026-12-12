"""Survey finding 1.6: a level lives until price invalidates it.

The 45-minute TTL killed a Hot Scalp setup on a clock, whether or
not the level had been invalidated — and the same clock ran through
the arming strategies (an unfilled FVG older than 45 minutes could
not arm; a structure event older than 45 minutes could not arm).
Time is not invalidation: a level that is still respected at 46
minutes is still a level.  The TTL is now a staleness note
(journaled once, never terminating); arming is judged on structure,
not age.  The reaction-strength skip and the active-cap drop, both
silent before, are journaled too.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.live.hot_scalp import (
    HotScalpConfig,
    HotScalpResearchEngine,
    build_hot_scalp_setups,
)
from goldenswing.live.setup_store import SetupStore


def _frame(tf_minutes, start, count, *, base=100.0):
    idx = pd.date_range(start, periods=count, freq=f"{tf_minutes}min")
    k = np.arange(count, dtype=float)
    close = base + 0.025 * np.sin(k / 2.0)
    open_ = close - 0.02 * np.cos(k)
    # 104: opposing high must clear the 1.50R planned floor
    high = np.full(count, 104.0)
    low = np.full(count, 99.0)
    high = np.maximum(high, np.maximum(open_, close) + 0.1)
    low = np.minimum(low, np.minimum(open_, close) - 0.1)
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close, "volume": np.full(count, 100.0)},
                        index=idx)


def _frames():
    return {
        "M1": _frame(1, "2026-10-27T00:00:00Z", 50),
        "M5": _frame(5, "2026-10-27T00:00:00Z", 10),
        "M15": _frame(15, "2026-10-26T12:15:00Z", 50),
    }


def _long_setup(**over):
    setup = {
        "setup_id": "hs-ttl-1", "symbol": "XAUUSD",
        "strategy": "breakout_retest", "direction": 1,
        "formation_ts": "2026-10-27T00:40:00+00:00",
        "armed_ts": "2026-10-27T00:50:00+00:00",
        "expires_at": "2026-10-27T01:25:00+00:00",
        "level": 100.2, "zone_low": 100.0, "zone_high": 100.25,
        "stop": 99.0, "structure_ts": "2026-10-27T00:40:00+00:00",
        "context_direction": 1, "atr_m5": 0.5,
        "description": "ttl test setup waiting for live reclaim",
    }
    setup.update(over)
    return setup


def _engine(tmp_path, cfg=None):
    store = SetupStore(tmp_path / "hot-scalp.sqlite")
    engine = HotScalpResearchEngine(
        store, cfg or HotScalpConfig(
            min_m1_bars=100, min_m5_bars=100, min_m15_bars=100),
        instance_id="process-A")
    return store, engine


def _run_ticks(engine, ticks, frames=None):
    out = []
    for tick in ticks:
        out.extend(engine.on_tick(symbol="XAUUSD", tick=tick,
                                  frames=frames or _frames(),
                                  now=tick["time"]))
    return out


# ------------------------------------------------------------------ TTL


def test_stale_setup_still_candidates(tmp_path):
    """A setup past its nominal 45-minute horizon is NOT dead: it
    is noted stale once and still candidates when the trigger fires.
    On unfixed code the first tick past the horizon expires it and
    no candidate ever appears."""
    store, engine = _engine(tmp_path)
    store.arm(_long_setup(expires_at="2026-10-27T00:45:00+00:00"))
    out = _run_ticks(engine, [
        {"time": "2026-10-27T00:50:10Z", "mid": 99.95,
         "bid": 99.94, "ask": 99.96},
        {"time": "2026-10-27T00:50:20Z", "mid": 100.15,
         "bid": 100.14, "ask": 100.16},
        {"time": "2026-10-27T00:50:30Z", "mid": 100.30,
         "bid": 100.29, "ask": 100.31},
    ])
    assert not any(e.get("event") == "setup_expired" for e in out)
    stale = [e for e in out if e.get("event") == "setup_stale"
             and e.get("setup_id") == "hs-ttl-1"]
    assert len(stale) == 1, f"expected one stale note, got {stale}"
    assert stale[0]["reason_code"] == "setup.stale"
    candidates = [e for e in out if e.get("event") == "candidate"
                  and e.get("setup_id") == "hs-ttl-1"]
    assert len(candidates) == 1, \
        f"stale setup never candidate: {candidates}"


def test_stale_noted_once(tmp_path):
    """Four ticks past the horizon journal exactly one stale note —
    the note marks the level's age, it does not flood one event per
    tick, and the setup stays live."""
    store, engine = _engine(tmp_path)
    store.arm(_long_setup(expires_at="2026-10-27T00:45:00+00:00"))
    out = _run_ticks(engine, [
        {"time": "2026-10-27T00:50:10Z", "mid": 99.95,
         "bid": 99.94, "ask": 99.96},
        {"time": "2026-10-27T00:50:20Z", "mid": 99.96,
         "bid": 99.95, "ask": 99.97},
        {"time": "2026-10-27T00:50:30Z", "mid": 99.94,
         "bid": 99.93, "ask": 99.95},
        {"time": "2026-10-27T00:50:40Z", "mid": 99.97,
         "bid": 99.96, "ask": 99.98},
    ])
    assert not any(e.get("event") == "setup_expired" for e in out)
    stale = [e for e in out if e.get("event") == "setup_stale"]
    assert len(stale) == 1, f"expected one stale note, got {stale}"
    assert store.get("hs-ttl-1")["status"] == "armed"


def test_stale_setup_still_invalidates(tmp_path):
    """Age never outranks structure: a stale setup whose M1 close
    breaches its stop is invalidated, not expired.  On unfixed code
    the expiry branch runs first and the setup expires instead."""
    store, engine = _engine(tmp_path)
    store.arm(_long_setup(expires_at="2026-10-27T00:45:00+00:00"))
    frames = _frames()
    frames["M1"] = frames["M1"].copy()
    frames["M1"].iloc[-1, frames["M1"].columns.get_loc("close")] = 98.5
    out = _run_ticks(engine, [
        {"time": "2026-10-27T00:50:10Z", "mid": 100.30,
         "bid": 100.29, "ask": 100.31},
    ], frames=frames)
    assert any(e.get("event") == "setup_invalidated"
               and e.get("setup_id") == "hs-ttl-1" for e in out)
    assert not any(e.get("event") == "setup_expired" for e in out)


def test_claim_trigger_ignores_the_clock(tmp_path):
    """Store-level proof: a touched setup past its nominal horizon
    still claims its trigger.  On unfixed code the claim fails and
    the setup is terminated as expired before the trigger."""
    store = SetupStore(tmp_path / "s.sqlite")
    store.arm(_long_setup(expires_at="2026-10-27T00:45:00+00:00"))
    assert store.mark_touched("hs-ttl-1", "2026-10-27T00:50:00+00:00")
    claim = store.claim_trigger("hs-ttl-1", "process-A",
                                "2026-10-27T00:50:30+00:00")
    assert claim is not None, "claim refused on a clock, not structure"
    assert claim["fencing_token"] == 1
    assert store.get("hs-ttl-1")["status"] == "claimed"


# ------------------------------------------------------- arming on age


def test_old_unfilled_fvg_still_arms():
    """An unfilled FVG is fresh by definition: the 23:30 imbalance
    (80 minutes old at the scan) arms a continuation setup once a
    recent same-direction event confirms the move.  On unfixed code
    the 45-minute FVG age check and the 30-minute event-pairing
    window both refuse it — only the three youngest FVGs arm."""
    from tests.test_hot_scalp_engine import _trend_frame

    frames = {
        "M1": _trend_frame(1, "2026-10-27T00:49:00Z"),
        "M5": _trend_frame(5, "2026-10-27T00:45:00Z"),
        "M15": _trend_frame(15, "2026-10-27T00:30:00Z"),
    }
    setups = build_hot_scalp_setups(
        "XAUUSD", frames, "2026-10-27T00:50:30Z", HotScalpConfig())
    pullbacks = [s for s in setups
                 if s["strategy"] == "pullback_continuation"]
    assert any(s["formation_ts"].startswith("2026-10-26T23:30")
               for s in pullbacks), \
        f"80-minute-old FVG did not arm: {pullbacks}"
    assert len(pullbacks) == 8, \
        f"expected the 8 most recent unfilled FVGs, got {len(pullbacks)}"


def test_old_event_still_arms():
    """18:45 UTC 26 Nov (real Dukascopy bars): the genuine quiet bear
    break at 17:25 is visible and inside the 18-bar structure
    window — it arms a breakout-retest setup.  On unfixed code the
    45-minute event age check refuses it and nothing arms at all.
    The 17:45 phantom (an UP bar misread as a bear break) still
    arms nothing: no setup traces to 17:45."""
    from tests.test_hot_scalp_msb_reversal import _frames as _real_frames

    frames = _real_frames("hot_scalp_26nov_reversal", "2026-11-26T18:45:00Z")
    setups = build_hot_scalp_setups(
        "XAUUSD", frames, "2026-11-26T18:45:00Z", HotScalpConfig())
    assert setups, "genuine 17:25 break still arms nothing"
    assert all(s["direction"] == -1 for s in setups), \
        f"unexpected long fade armed: {setups}"
    assert any(s["strategy"] == "breakout_retest"
               and s["formation_ts"].startswith("2026-11-26T17:30")
               for s in setups), f"17:25 break did not arm: {setups}"
    assert not any(str(s.get("structure_ts", "")).startswith(
        "2026-11-26T17:45") for s in setups), \
        f"17:45 phantom armed a setup: {setups}"


# ------------------------------------------------- cap + reaction journal


def test_cap_drop_is_journaled_and_nearest_kept(tmp_path):
    """The active cap is a per-scan triage bound, not a judgment on
    the levels: with room for one setup the NEAREST level to the
    last M5 close (104.878) is kept — the 103.181 pullback — and the
    other three are journaled as dropped with their distance.  On
    unfixed code the NEWEST setup is kept (the 102.947 breakout
    retest) and the drops are silent."""
    _, engine = _engine(tmp_path, HotScalpConfig(
        min_m1_bars=100, min_m5_bars=100, min_m15_bars=100,
        max_active_setups=1))
    from tests.test_hot_scalp_engine import _trend_frame

    frames = {
        "M1": _trend_frame(1, "2026-10-27T00:49:00Z"),
        "M5": _trend_frame(5, "2026-10-27T00:45:00Z"),
        "M15": _trend_frame(15, "2026-10-27T00:30:00Z"),
    }
    out = _run_ticks(engine, [
        {"time": "2026-10-27T00:50:30Z", "mid": 100.0,
         "bid": 99.99, "ask": 100.01},
    ], frames=frames)
    armed = [e for e in out if e.get("event") == "setup_armed"]
    assert len(armed) == 1, f"expected one armed setup, got {armed}"
    assert armed[0]["setup"]["strategy"] == "pullback_continuation"
    assert armed[0]["setup"]["level"] == pytest.approx(
        103.181, abs=1e-3)
    # The scan now builds 9 setups (the 8 most recent unfilled
    # FVGs arm, not just the 3 youngest), keeps the nearest one,
    # and journals the other 8 as dropped.
    dropped = [e for e in out if e.get("event") == "setup_dropped"]
    assert len(dropped) == 8, f"expected eight drops, got {dropped}"
    assert all(d["reason_code"] == "setup.active_cap" for d in dropped)
    assert sorted(d["level"] for d in dropped) == pytest.approx(
        [101.983, 102.088, 102.222, 102.463, 102.571, 102.810,
         102.917, 102.947], abs=1e-3)


def test_weak_reaction_skip_is_journaled(tmp_path):
    """A trigger that fires on a weak forming-bar reaction is still
    blocked — but the block leaves a trace: one trigger_skipped
    event per setup per forming minute, then the setup candidates
    once the reaction firms up.  On unfixed code the skip is
    silent (no event at all) and only the candidate shows."""
    store, engine = _engine(tmp_path)
    store.arm(_long_setup())
    out = _run_ticks(engine, [
        # t0: above the zone, sets the forming-bar high; t1: touch.
        {"time": "2026-10-27T00:50:05Z", "mid": 101.0,
         "bid": 100.99, "ask": 101.01},
        {"time": "2026-10-27T00:50:10Z", "mid": 100.15,
         "bid": 100.14, "ask": 100.16},
        # t2: arrival in the zone, reaction 0.059 — too weak.
        {"time": "2026-10-27T00:50:15Z", "mid": 100.20,
         "bid": 100.19, "ask": 100.21},
        # t3: cross, reaction 0.106 — still weak, same minute:
        # no second skip event.
        {"time": "2026-10-27T00:50:20Z", "mid": 100.24,
         "bid": 100.23, "ask": 100.25},
        # t4: back below the level; t5: cross with reaction 0.73.
        {"time": "2026-10-27T00:50:25Z", "mid": 99.90,
         "bid": 99.89, "ask": 99.91},
        {"time": "2026-10-27T00:50:30Z", "mid": 100.70,
         "bid": 100.69, "ask": 100.71},
    ])
    skipped = [e for e in out if e.get("event") == "trigger_skipped"
               and e.get("setup_id") == "hs-ttl-1"]
    assert len(skipped) == 1, f"expected one skip note, got {skipped}"
    assert skipped[0]["reason_code"] == "trigger.weak_reaction"
    assert skipped[0]["trigger_mode"] == "arrival"
    assert skipped[0]["reaction_strength"] == pytest.approx(
        0.059, abs=1e-3)
    assert skipped[0]["required"] == pytest.approx(0.55)
    candidates = [e for e in out if e.get("event") == "candidate"
                  and e.get("setup_id") == "hs-ttl-1"]
    assert len(candidates) == 1, \
        f"setup never candidate after the weak skip: {candidates}"
