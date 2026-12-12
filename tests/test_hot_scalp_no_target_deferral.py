"""Survey finding 1.5: Hot Scalp kills setups with no target.

When no opposing structure exists yet — no confirmed swing beyond
the zone edge and no recent bar beyond it in the last 60 M5 bars —
the sleeve used to TERMINATE the setup as "blocked" /
geometry.no_target, even though the judge's own doctrine says "no
target is not a trade-existence fact".  A level at a fresh extreme
has no target YET: the honest shape is to keep the level and retry
on later ticks, when a new bar may have formed a swing beyond the
edge.  Invalidation and TTL still kill it.

A targetless candidate is NOT promoted here, deliberately: the
runner's order-target fallback would manufacture a 0.0 target,
which the earned profit-lock reads as a real TP1 (instant earn on
a long).  Genuine targetless promotion needs the runner to return
an empty ladder for a targetless candidate — outside this sleeve.
"""
import numpy as np
import pandas as pd

from goldenswing.live.hot_scalp import HotScalpConfig, HotScalpResearchEngine
from goldenswing.live.setup_store import SetupStore


def _frame(tf_minutes, start, count, *, base=100.0, high_cap=None):
    idx = pd.date_range(start, periods=count, freq=f"{tf_minutes}min")
    k = np.arange(count, dtype=float)
    close = base + 0.025 * np.sin(k / 2.0)
    open_ = close - 0.02 * np.cos(k)
    high = np.full(count, 103.0)
    low = np.full(count, 99.0)
    if high_cap is not None:
        # No bar may print a high above the cap: no opposing
        # structure exists beyond the zone edge.
        high = np.full(count, high_cap)
    high = np.maximum(high, np.maximum(open_, close) + 0.1)
    low = np.minimum(low, np.minimum(open_, close) - 0.1)
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close, "volume": np.full(count, 100.0)},
                        index=idx)


_SID = "hs-no-target-deferral-1"


def _engine(tmp_path, *, multi_target=True):
    store = SetupStore(tmp_path / "hot-scalp.sqlite")
    setup = {
        "setup_id": _SID, "symbol": "XAUUSD",
        "strategy": "breakout_retest", "direction": 1,
        "formation_ts": "2026-10-27T00:40:00+00:00",
        "armed_ts": "2026-10-27T00:50:00+00:00",
        "expires_at": "2026-10-27T01:25:00+00:00",
        "level": 100.2, "zone_low": 100.0, "zone_high": 100.25,
        "stop": 99.0, "structure_ts": "2026-10-27T00:40:00+00:00",
        "context_direction": 1, "atr_m5": 0.5,
        "description": "no-target-deferral test setup",
    }
    store.arm(setup)
    cfg = HotScalpConfig(min_m1_bars=100, min_m5_bars=100,
                         min_m15_bars=100,
                         multi_target_planning_enabled=multi_target)
    engine = HotScalpResearchEngine(store, cfg, instance_id="process-A")
    # M5 highs capped at 100.15: nothing beyond the zone edge
    # (100.25), so no hierarchy exists at the touch.
    frames = {
        "M1": _frame(1, "2026-10-27T00:00:00Z", 50),
        "M5": _frame(5, "2026-10-27T00:00:00Z", 10, high_cap=100.15),
        "M15": _frame(15, "2026-10-26T12:15:00Z", 50),
    }
    return store, engine, frames


def _run(engine, frames, ticks):
    output = []
    for tick in ticks:
        output.extend(engine.on_tick(symbol="XAUUSD", tick=tick,
                                     frames=frames, now=tick["time"]))
    return output


def _frames_with_structure(frames):
    """Same frames, but the last M5 bar prints a high beyond the
    zone edge — structure has formed, so a hierarchy exists."""
    m5 = frames["M5"].copy()
    # high 103: target must clear the 1.50R planned floor
    m5.iloc[-1] = [100.6, 103.0, 100.5, 100.8, 100.0]
    return {**frames, "M5": m5}


_TICKS = [
    # t1: below the zone (scan only).  t2: in the zone -> touched.
    # t3: cross of the level with a NORMAL spread -> promotion attempt.
    {"time": "2026-10-27T00:50:10Z", "mid": 99.95,
     "bid": 99.94, "ask": 99.96},
    {"time": "2026-10-27T00:50:20Z", "mid": 100.15,
     "bid": 100.14, "ask": 100.16},
    {"time": "2026-10-27T00:50:30Z", "mid": 100.30,
     "bid": 100.29, "ask": 100.31},
    # t4: back inside the zone -> re-trigger.
    {"time": "2026-10-27T00:50:40Z", "mid": 100.20,
     "bid": 100.19, "ask": 100.21},
]


def test_no_target_defers_instead_of_terminating(tmp_path):
    """No opposing structure at the touch: the setup stays touched,
    one deferral is journaled, and it promotes once a bar forms a
    swing beyond the zone edge.  On unfixed code the setup is
    terminated at the touch and no candidate ever appears."""
    store, engine, frames = _engine(tmp_path)
    wide = _run(engine, frames, _TICKS[:3])
    assert store.get(_SID)["status"] == "touched", \
        f"no target deleted the setup: {store.get(_SID)['status']}"
    blocked = [e for e in wide if e.get("event") == "candidate_blocked"
               and e.get("setup_id") == _SID]
    assert len(blocked) == 1, f"expected one deferral, got {blocked}"
    assert blocked[0]["reason_code"] == "geometry.no_target"
    assert blocked[0].get("deferred") is True
    assert blocked[0]["target_plan"]["plan_kind"] == "no_target"
    assert blocked[0]["target_plan"]["legs"] == []
    assert not any(e.get("event") == "candidate"
                   and e.get("setup_id") == _SID for e in wide)

    structured = _frames_with_structure(frames)
    narrow = _run(engine, structured, _TICKS[3:])
    candidates = [e for e in narrow if e.get("event") == "candidate"
                  and e.get("setup_id") == _SID]
    assert len(candidates) == 1, \
        f"deferred setup never promoted: {candidates}"
    assert candidates[0]["target_reference"] == 103.0


def test_repeated_no_target_ticks_emit_one_deferral(tmp_path):
    """Two no-target trigger ticks in the same deferral episode
    journal exactly one deferral — the journal records the
    deferral, it does not flood with one event per tick."""
    store, engine, frames = _engine(tmp_path)
    ticks = _TICKS[:3] + [
        {"time": "2026-10-27T00:50:35Z", "mid": 100.20,
         "bid": 100.19, "ask": 100.21},
    ]
    output = _run(engine, frames, ticks)
    assert store.get(_SID)["status"] == "touched"
    blocked = [e for e in output if e.get("event") == "candidate_blocked"
               and e.get("setup_id") == _SID
               and e.get("reason_code") == "geometry.no_target"]
    assert len(blocked) == 1, f"expected one deferral, got {blocked}"
    assert blocked[0].get("deferred") is True
    assert not any(e.get("event") == "candidate"
                   and e.get("setup_id") == _SID for e in output)


def test_no_target_defers_on_legacy_path_too(tmp_path):
    """The flag-off legacy planner has its own no-target site
    (_targets_from_structure returns nothing): same deferral, same
    promotion once structure forms."""
    store, engine, frames = _engine(tmp_path, multi_target=False)
    wide = _run(engine, frames, _TICKS[:3])
    assert store.get(_SID)["status"] == "touched", \
        f"no target deleted the setup: {store.get(_SID)['status']}"
    blocked = [e for e in wide if e.get("event") == "candidate_blocked"
               and e.get("setup_id") == _SID]
    assert len(blocked) == 1, f"expected one deferral, got {blocked}"
    assert blocked[0]["reason_code"] == "geometry.no_target"
    assert blocked[0].get("deferred") is True
    assert not any(e.get("event") == "candidate"
                   and e.get("setup_id") == _SID for e in wide)

    structured = _frames_with_structure(frames)
    narrow = _run(engine, structured, _TICKS[3:])
    candidates = [e for e in narrow if e.get("event") == "candidate"
                  and e.get("setup_id") == _SID]
    assert len(candidates) == 1, \
        f"deferred setup never promoted: {candidates}"
    assert candidates[0]["target_reference"] == 103.0


def test_hierarchy_present_still_promotes_without_deferral(tmp_path):
    """Boundary guard: when opposing structure exists at the touch,
    the setup promotes directly with no no_target deferral.  Passes
    before and after the fix."""
    _store, engine, frames = _engine(tmp_path)
    structured = _frames_with_structure(frames)
    output = _run(engine, structured, _TICKS[:3])
    assert not any(e.get("event") == "candidate_blocked"
                   and e.get("setup_id") == _SID
                   and e.get("reason_code") == "geometry.no_target"
                   for e in output)
    candidates = [e for e in output if e.get("event") == "candidate"
                  and e.get("setup_id") == _SID]
    assert len(candidates) == 1, \
        f"expected a candidate, got {candidates}"
