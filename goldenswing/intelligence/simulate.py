"""Simulated execution (blueprint §14, §6 lifecycle).

The setup is tracked through SIMULATED execution on replayed bars:
fill at the entry level, then stop / targets / invalidation / expiry.
This is research/replay only — it never touches the live executor
and never submits an order.  The 4bd5a5dd execution-isolation
boundary (research/replay signals refused at the submission
boundary) stays in force; this module has no executor reference.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .data import (
    MAX_PRICE,
    closed_bars,
    exact_int,
    finite_number,
    sound_bars,
    to_utc,
    valid_tf,
)
from .setup import Setup, _validate_geometry, validate_setup

_EXITS = ("target", "stop", "invalidated", "expired")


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

    def __post_init__(self):
        if not isinstance(self.filled, bool) or self.exit not in _EXITS:
            raise ValueError("outcome filled/exit malformed")
        for name in ("fill_price", "exit_price"):
            v = getattr(self, name)
            if v is not None:
                f = finite_number(v)
                if f is None or not 0 < f <= MAX_PRICE:
                    raise ValueError(f"outcome {name} malformed")
                setattr(self, name, f)
        for name in ("fill_ts", "exit_ts"):
            v = getattr(self, name)
            if v is not None:
                setattr(self, name, to_utc(v))
        if self.r_net is not None:
            r = finite_number(self.r_net)
            if r is None:
                raise ValueError("outcome r_net must be finite or None")
            self.r_net = r
        if exact_int(self.bars_held, 0, 10**9) is None:
            raise ValueError("outcome bars_held must be an exact count")
        if not self.filled and (self.fill_price is not None
                                or self.fill_ts is not None
                                or self.r_net is not None):
            raise ValueError("unfilled outcome carries fill facts")

    def as_dict(self) -> dict:
        # Re-validate: forged fields are refused, not serialized.
        SimulatedOutcome(**{k: getattr(self, k) for k in (
            "filled", "fill_price", "fill_ts", "exit", "exit_price",
            "exit_ts", "r_net", "bars_held")})
        return {
            "filled": self.filled,
            "fill_price": self.fill_price,
            "fill_ts": (to_utc(self.fill_ts).isoformat()
                        if self.fill_ts is not None else None),
            "exit": self.exit,
            "exit_price": self.exit_price,
            "exit_ts": (to_utc(self.exit_ts).isoformat()
                        if self.exit_ts is not None else None),
            "r_net": self.r_net,
            "bars_held": self.bars_held,
        }


def _r_multiple(px, entry, risk, direction):
    """Finite R or absent: a tiny-risk gap overflowed to -inf."""
    try:
        r = direction * (px - entry) / risk
    except (OverflowError, ZeroDivisionError):
        return None
    f = finite_number(r)
    return round(f, 2) if f is not None else None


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

    Honest accounting: bars_held counts bars actually examined,
    an expiry the data never reached has exit_ts None, and a
    non-finite R is absent — nothing is fabricated to fill the
    record."""
    as_of = to_utc(as_of)
    validate_setup(setup)  # None/forged/True-direction/NaN stop
    bars = exact_int(max_bars, 1, 100000)
    if bars is None:
        raise ValueError("max_bars must be an exact count 1..100000")
    max_bars = bars
    if not isinstance(frames, dict):
        raise ValueError("frames must be a dict of timeframe frames")  # noqa: TRY004 - named refusal, not TypeError
    entry_tf = setup.role_map.entry_tf
    if not valid_tf(entry_tf):
        raise ValueError(f"unknown entry timeframe {entry_tf!r}")
    frame = closed_bars(frames.get(entry_tf), entry_tf, as_of)
    # Replay stream = closed bars (to as_of) + forward bars (after).
    # If no forward frame is supplied, load it — the decision never
    # reads it; only the outcome tracking does.
    if forward is None:
        from .data import load_forward
        forward = load_forward(as_of, entry_tf, hours=8.0)
    formed = to_utc(setup.formed_ts)
    if formed > as_of:
        # A setup formed after the decision instant cannot be
        # simulated from it — that is lookahead, not a replay.
        raise ValueError(
            f"setup formed {formed} after as_of {as_of}")
    forward = sound_bars(forward)
    if len(forward):
        # Forward means after as_of.  A pre-as_of bar supplied
        # as forward (a gap bar backfilled into the replay)
        # is lookahead into the decision window: absent.
        forward = forward[forward.index > as_of]
        frame = pd.concat([frame, forward]).sort_index()
        frame = frame[~frame.index.duplicated(keep="first")]
    direction, entry, stop, targets = _validate_geometry(
        setup.direction, setup.entry, setup.stop, setup.targets)
    # A setup may carry no targets (some detector signals have no
    # pools ahead) — then the exit can only be the stop or expiry;
    # the simulation records that honestly instead of crashing.
    # Targets are nearest-first (validated/sorted), never ignored
    # because a forged order put the far one first.
    target = targets[0] if targets else None
    risk = abs(entry - stop)
    if finite_number(risk) is None or risk <= 0:
        raise ValueError("setup risk distance is not finite positive")

    # Fill: first bar at/after formation whose range touches entry.
    fill_idx = None
    for i, (ts, row) in enumerate(frame.iterrows()):
        if ts < formed:
            continue
        touched = row["low"] <= entry if direction > 0 \
            else row["high"] >= entry
        if touched:
            fill_idx = i
            break
    if fill_idx is None:
        return SimulatedOutcome(filled=False, fill_price=None,
                                fill_ts=None, exit="expired",
                                exit_price=None, exit_ts=None,
                                r_net=None, bars_held=0)
    fill_ts = frame.index[fill_idx]
    end_idx = min(fill_idx + max_bars, len(frame))  # exclusive
    for j in range(fill_idx, end_idx):
        ts, row = frame.index[j], frame.iloc[j]
        op = float(row["open"])
        stop_hit = row["low"] <= stop if direction > 0 \
            else row["high"] >= stop
        target_hit = target is not None and (
            row["high"] >= target if direction > 0
            else row["low"] <= target)
        if stop_hit:
            gap = j > fill_idx and (
                op < stop if direction > 0 else op > stop)
            px = op if gap else stop
            return SimulatedOutcome(
                filled=True, fill_price=entry, fill_ts=fill_ts,
                exit="stop", exit_price=px, exit_ts=ts,
                r_net=_r_multiple(px, entry, risk, direction),
                bars_held=j - fill_idx)
        if target_hit:
            gap = j > fill_idx and (
                op > target if direction > 0 else op < target)
            px = op if gap else target
            return SimulatedOutcome(
                filled=True, fill_price=entry, fill_ts=fill_ts,
                exit="target", exit_price=px, exit_ts=ts,
                r_net=_r_multiple(px, entry, risk, direction),
                bars_held=j - fill_idx)
    # Expiry: only claim the horizon bar if the data reached it.
    examined = end_idx - 1
    reached = fill_idx + max_bars <= len(frame)
    return SimulatedOutcome(
        filled=True, fill_price=entry, fill_ts=fill_ts,
        exit="expired", exit_price=None,
        exit_ts=frame.index[examined] if reached else None,
        r_net=None, bars_held=max(examined - fill_idx, 0))
