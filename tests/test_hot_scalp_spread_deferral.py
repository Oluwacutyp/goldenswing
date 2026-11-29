"""Survey finding 1.3: a wide spread DEFERS a Hot Scalp promotion,
it never deletes the setup.

The sleeve's spread envelope (spread > 0.20 x M1 ATR) used to
TERMINATE the setup as "blocked" / costs.spread_too_wide — the
thesis was deleted, not parked — even though the owner's friction
invariant at the order boundary already refuses the ORDER when the
spread is too wide for the stop, and the order path itself treats
a widened spread as a TRANSIENT refusal (the claim resolves back
to "touched" and the setup may re-trigger).

Spread is a momentary execution condition, not a reason to delete
a level: a wide-spread promotion attempt now leaves the setup
touched, records one deferral event per episode, and retries on
later ticks while the setup is still alive and valid.
"""
import numpy as np
import pandas as pd

from goldenswing.live.hot_scalp import HotScalpConfig, HotScalpResearchEngine
from goldenswing.live.setup_store import SetupStore


def _frame(tf_minutes, start, count, *, base=100.0):
    idx = pd.date_range(start, periods=count, freq=f"{tf_minutes}min")
    k = np.arange(count, dtype=float)
    close = base + 0.025 * np.sin(k / 2.0)
    open_ = close - 0.02 * np.cos(k)
    high = np.full(count, 103.0)
    low = np.full(count, 99.0)
    high = np.maximum(high, np.maximum(open_, close) + 0.1)
    low = np.minimum(low, np.minimum(open_, close) - 0.1)
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close, "volume": np.full(count, 100.0)},
                        index=idx)


_SID = "hs-spread-deferral-1"


def _engine(tmp_path):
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
        "description": "spread-deferral test setup",
    }
    store.arm(setup)
    cfg = HotScalpConfig(min_m1_bars=100, min_m5_bars=100,
                         min_m15_bars=100)
    engine = HotScalpResearchEngine(store, cfg, instance_id="process-A")
    frames = {
        "M1": _frame(1, "2026-10-27T00:00:00Z", 50),
        "M5": _frame(5, "2026-10-27T00:00:00Z", 10),
        "M15": _frame(15, "2026-10-26T12:15:00Z", 50),
    }
    return store, engine, frames


def _run(engine, frames, ticks):
    output = []
    for tick in ticks:
        output.extend(engine.on_tick(symbol="XAUUSD", tick=tick,
                                     frames=frames, now=tick["time"]))
    return output


def test_wide_spread_defers_instead_of_terminating(tmp_path):
    """Wide spread at promotion: the setup stays touched, one
    deferral is journaled, and it promotes when the spread
    normalizes.  On unfixed code the setup is terminated at the
    wide tick and no candidate ever appears."""
    store, engine, frames = _engine(tmp_path)
    # t1: below the zone (scan only).  t2: in the zone -> touched.
    # t3: cross of the level with a WIDE spread (1.01 > 0.20 x ATR1).
    # t4: back inside the zone with a NORMAL spread -> candidate.
    ticks = [
        {"time": "2026-10-27T00:50:10Z", "mid": 99.95,
         "bid": 99.94, "ask": 99.96},
        {"time": "2026-10-27T00:50:20Z", "mid": 100.15,
         "bid": 100.14, "ask": 100.16},
        {"time": "2026-10-27T00:50:30Z", "mid": 100.30,
         "bid": 100.29, "ask": 101.30},
        {"time": "2026-10-27T00:50:40Z", "mid": 100.20,
         "bid": 100.19, "ask": 100.21},
    ]
    wide = _run(engine, frames, ticks[:3])
    assert store.get(_SID)["status"] == "touched", \
        f"wide spread deleted the setup: {store.get(_SID)['status']}"
    blocked = [e for e in wide if e.get("event") == "candidate_blocked"
               and e.get("setup_id") == _SID]
    assert len(blocked) == 1, f"expected one deferral, got {blocked}"
    assert blocked[0]["reason_code"] == "costs.spread_too_wide"
    assert blocked[0].get("deferred") is True
    assert not any(e.get("event") == "candidate"
                   and e.get("setup_id") == _SID for e in wide)

    narrow = _run(engine, frames, ticks[3:])
    candidates = [e for e in narrow if e.get("event") == "candidate"
                  and e.get("setup_id") == _SID]
    assert len(candidates) == 1, \
        f"deferred setup never promoted: {candidates}"


def test_repeated_wide_spread_ticks_emit_one_deferral(tmp_path):
    """Two wide-spread trigger ticks in the same deferral episode
    journal exactly one deferral — the journal records the
    deferral, it does not flood with one event per tick."""
    store, engine, frames = _engine(tmp_path)
    ticks = [
        {"time": "2026-10-27T00:50:10Z", "mid": 99.95,
         "bid": 99.94, "ask": 99.96},
        {"time": "2026-10-27T00:50:20Z", "mid": 100.15,
         "bid": 100.14, "ask": 100.16},
        {"time": "2026-10-27T00:50:30Z", "mid": 100.30,
         "bid": 100.29, "ask": 101.30},
        {"time": "2026-10-27T00:50:35Z", "mid": 100.20,
         "bid": 100.19, "ask": 101.20},
    ]
    output = _run(engine, frames, ticks)
    assert store.get(_SID)["status"] == "touched"
    blocked = [e for e in output if e.get("event") == "candidate_blocked"
               and e.get("setup_id") == _SID
               and e.get("reason_code") == "costs.spread_too_wide"]
    assert len(blocked) == 1, f"expected one deferral, got {len(blocked)}"
    assert not any(e.get("event") == "candidate"
                   and e.get("setup_id") == _SID for e in output)


def test_spread_within_envelope_still_promotes(tmp_path):
    """Boundary guard: a spread inside the envelope promotes on
    the first trigger tick, exactly as before (passes before and
    after the fix)."""
    store, engine, frames = _engine(tmp_path)
    ticks = [
        {"time": "2026-10-27T00:50:10Z", "mid": 99.95,
         "bid": 99.94, "ask": 99.96},
        {"time": "2026-10-27T00:50:20Z", "mid": 100.15,
         "bid": 100.14, "ask": 100.16},
        {"time": "2026-10-27T00:50:30Z", "mid": 100.30,
         "bid": 100.29, "ask": 100.31},
    ]
    output = _run(engine, frames, ticks)
    candidates = [e for e in output if e.get("event") == "candidate"
                  and e.get("setup_id") == _SID]
    assert len(candidates) == 1
    assert store.get(_SID)["status"] == "claimed"
