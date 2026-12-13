"""Simulated execution (blueprint §14, §6 lifecycle).

The setup is tracked through SIMULATED execution on replayed bars:
fill at the entry level, then stop / targets / invalidation / expiry.
This is research/replay only — it never touches the live executor
and never submits an order.  The 4bd5a5dd execution-isolation
boundary (research/replay signals refused at the submission
boundary) stays in force; this module has no executor reference.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from .data import sound_bars, to_utc
from .setup import Setup


@dataclass
class SimulatedOutcome:
    filled: bool
    fill_price: float | None
    fill_ts: pd.Timestamp | None
    exit: str                      # target | stop | invalidated | expired
    exit_price: float | None
    exit_ts: pd.Timestamp | None
    r_net: float | None
    bars_held: int = 0

    def as_dict(self) -> dict:
        return {
            "filled": self.filled,
            "fill_price": self.fill_price,
            "fill_ts": (pd.Timestamp(self.fill_ts).isoformat()
                        if self.fill_ts is not None else None),
            "exit": self.exit,
            "exit_price": self.exit_price,
            "exit_ts": (pd.Timestamp(self.exit_ts).isoformat()
                        if self.exit_ts is not None else None),
            "r_net": self.r_net,
            "bars_held": self.bars_held,
        }


def simulate_setup(setup: Setup, as_of: pd.Timestamp,
                   frames: dict[str, pd.DataFrame],
                   forward: pd.DataFrame | None = None,
                   max_bars: int = 96) -> SimulatedOutcome:
    """Simulate one setup forward on its entry timeframe's replayed
    bars.  A long limit fills when a bar's low reaches the entry;
    a short limit fills when a bar's high reaches it.  After the
    fill, the first of stop / first target / expiry wins.  Bars are
    replayed from the setup's formation bar onward (the entry was
    touched then); ``forward`` carries the entry timeframe's bars
    AFTER ``as_of`` so the exit can be observed — the decision
    itself never reads them.  ``r_net`` is the exit's R-multiple
    net of the entry-to-stop distance (the playbook's own
    simulation uses the same geometry).
    """
    as_of = to_utc(as_of)
    if setup.direction not in (1, -1):
        raise ValueError("setup direction must be exactly +1/-1")
    if not isinstance(max_bars, (int, float)) \
            or isinstance(max_bars, bool) \
            or not math.isfinite(max_bars) or max_bars <= 0:
        raise ValueError("max_bars must be finite and positive")
    max_bars = int(max_bars)
    entry_tf = setup.role_map.entry_tf
    frame = sound_bars(frames.get(entry_tf)
                       if isinstance(frames, dict) else None)
    # Replay stream = closed bars (to as_of) + forward bars (after).
    # If no forward frame is supplied, load it — the decision never
    # reads it; only the outcome tracking does.
    if forward is None:
        from .data import load_forward
        forward = load_forward(as_of, entry_tf, hours=8.0)
    forward = sound_bars(forward)
    if len(forward):
        frame = pd.concat([frame, forward]).sort_index()
        frame = frame[~frame.index.duplicated(keep="first")]
    direction = setup.direction
    entry, stop = setup.entry, setup.stop
    # A setup may carry no targets (some detector signals have no
    # pools ahead) — then the exit can only be the stop or expiry;
    # the simulation records that honestly instead of crashing.
    target = setup.targets[0] if setup.targets else None
    risk = abs(entry - stop)
    formed = to_utc(setup.formed_ts)

    # Fill: first bar at/after formation whose range touches the entry.
    fill_idx = None
    for i, (ts, row) in enumerate(frame.iterrows()):
        if ts < formed:
            continue
        touched = row["low"] <= entry if direction > 0 else row["high"] >= entry
        if touched:
            fill_idx = i
            break
    if fill_idx is None:
        return SimulatedOutcome(filled=False, fill_price=None,
                                fill_ts=None, exit="expired",
                                exit_price=None, exit_ts=None,
                                r_net=None, bars_held=0)
    fill_ts = frame.index[fill_idx]
    # After the fill, first of stop / target / expiry wins (no
    # target when the setup carries none).
    for j in range(fill_idx, min(fill_idx + max_bars, len(frame))):
        ts, row = frame.index[j], frame.iloc[j]
        op = float(row["open"])
        if direction > 0:
            if row["low"] <= stop:
                px = op if j > fill_idx and op < stop else stop
                return SimulatedOutcome(
                    filled=True, fill_price=entry, fill_ts=fill_ts,
                    exit="stop", exit_price=px, exit_ts=ts,
                    r_net=round((px - entry) / risk, 2),
                    bars_held=j - fill_idx)
            if target is not None and row["high"] >= target:
                px = op if j > fill_idx and op > target else target
                return SimulatedOutcome(
                    filled=True, fill_price=entry, fill_ts=fill_ts,
                    exit="target", exit_price=px, exit_ts=ts,
                    r_net=round((px - entry) / risk, 2),
                    bars_held=j - fill_idx)
        else:
            if row["high"] >= stop:
                px = op if j > fill_idx and op > stop else stop
                return SimulatedOutcome(
                    filled=True, fill_price=entry, fill_ts=fill_ts,
                    exit="stop", exit_price=px, exit_ts=ts,
                    r_net=round((entry - px) / risk, 2),
                    bars_held=j - fill_idx)
            if target is not None and row["low"] <= target:
                px = op if j > fill_idx and op < target else target
                return SimulatedOutcome(
                    filled=True, fill_price=entry, fill_ts=fill_ts,
                    exit="target", exit_price=px, exit_ts=ts,
                    r_net=round((entry - px) / risk, 2),
                    bars_held=j - fill_idx)
    last = frame.index[min(fill_idx + max_bars, len(frame)) - 1]
    return SimulatedOutcome(filled=True, fill_price=entry, fill_ts=fill_ts,
                            exit="expired", exit_price=None, exit_ts=last,
                            r_net=None, bars_held=max_bars)
