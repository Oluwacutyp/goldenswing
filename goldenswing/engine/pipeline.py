"""Deterministic pipeline: ingest -> merge -> bar aggregation -> transition.

One BarClosed = one atomic transition + one committed journal frame.
Effects are NEVER executed inside the transition: the transition
returns an ordered effect list, the caller journals first (persist
then act), then routes effects.  Replay runs the same transition
with effects discarded.

Merge: total order by (timestamp, source_id, source_seq).  Dedup by
(source_id, source_seq) — an exact re-delivery dedups, a conflicting
one (same key, different content) is a strict error, never a silent
first-wins.  Watermark advances in ARRIVAL order:
``max_seen_timestamp - skew``; an event arriving below the current
watermark is late-dropped and reported, never stalling progress on
a dead feed.  Junk shapes (bool/NaN/inf/string timestamps, fractional
or negative seqs, missing fields) are strict ValueErrors: a coerced
0.0/0 manufactured a phantom event at the epoch that deduped against
real ones.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field


class PipelineInputError(ValueError, TypeError):
    """Junk pipeline input, refused strict (both a value and a
    type failure, so either caller guard catches it)."""


@dataclass
class MergedEvent:
    timestamp: float
    source_id: str
    source_seq: int
    kind: str
    data: dict = field(default_factory=dict)


def _finite_number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(float(value)):
        raise PipelineInputError(f"{name} must be a finite number, got {value!r}")
    return float(value)


def _validate_event(e) -> MergedEvent:
    if not isinstance(e, dict):
        raise PipelineInputError(f"event must be a dict, got {type(e).__name__}")
    if "timestamp" not in e:
        raise PipelineInputError("event missing timestamp")
    timestamp = _finite_number(e["timestamp"], "timestamp")
    source_id = e.get("source_id")
    if not isinstance(source_id, str) or not source_id.strip():
        raise PipelineInputError(f"source_id must be a non-empty string, "
                         f"got {source_id!r}")
    if "source_seq" not in e:
        raise PipelineInputError("event missing source_seq")
    seq = e["source_seq"]
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise PipelineInputError(f"source_seq must be a non-negative int, "
                         f"got {seq!r}")
    kind = e.get("kind", e.get("event_type", ""))
    if not isinstance(kind, str):
        raise PipelineInputError(f"kind must be a string, got {kind!r}")
    data = e.get("data", e.get("payload", {}))
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise PipelineInputError(f"event data must be a dict, got {data!r}")
    return MergedEvent(timestamp=timestamp, source_id=source_id,
                       source_seq=seq, kind=kind,
                       data=copy.deepcopy(data))


def merge_events(events: list[dict], *, skew_s: float = 1.0) -> dict:
    """Merge raw events into total order. Returns dict with keys:
    ordered (list[MergedEvent]), dropped_late (list), watermark (float).
    """
    skew = _finite_number(skew_s, "skew_s")
    if skew < 0:
        raise PipelineInputError(f"skew_s must be >= 0, got {skew_s!r}")
    if not isinstance(events, (list, tuple)):
        raise PipelineInputError("events must be a list")
    seen: dict[tuple[str, int], MergedEvent] = {}
    ordered: list[MergedEvent] = []
    dropped_late: list[MergedEvent] = []
    max_seen: float | None = None
    for raw in events:
        event = _validate_event(raw)
        key = (event.source_id, event.source_seq)
        prior = seen.get(key)
        if prior is not None:
            if prior == event:
                continue  # exact re-delivery
            raise PipelineInputError(
                f"conflicting duplicate event {key}: "
                f"{prior!r} vs {event!r}")
        seen[key] = event
        # Watermark from what had arrived BEFORE this event: an
        # event older than max_seen - skew arrived too late to be
        # ordered honestly, so it is dropped and reported.
        if max_seen is not None and event.timestamp < max_seen - skew:
            dropped_late.append(event)
            continue
        ordered.append(event)
        max_seen = event.timestamp if max_seen is None \
            else max(max_seen, event.timestamp)
    ordered.sort(key=lambda m: (m.timestamp, m.source_id, m.source_seq))
    watermark = (max_seen - skew) if max_seen is not None else -skew
    return {"ordered": ordered, "dropped_late": dropped_late,
            "watermark": watermark}


def aggregate_bars(ticks: list[dict], *, timeframe_s: float = 3600.0) -> list[dict]:
    """Aggregate ticks into OHLC bars keyed by floor(timestamp / tf).

    Open/close are by TIMESTAMP order, not arrival order (an
    out-of-order tick feed inverted them).  A tick missing its
    timestamp or price is junk, never a bar at epoch/price 0.
    """
    timeframe = _finite_number(timeframe_s, "timeframe_s")
    if timeframe <= 0:
        raise PipelineInputError(f"timeframe_s must be > 0, got {timeframe_s!r}")
    if not isinstance(ticks, (list, tuple)):
        raise PipelineInputError("ticks must be a list")
    parsed: list[tuple[float, float]] = []
    for tick in ticks:
        if not isinstance(tick, dict):
            raise PipelineInputError(f"tick must be a dict, got {tick!r}")
        if "timestamp" not in tick:
            raise PipelineInputError("tick missing timestamp")
        ts = _finite_number(tick["timestamp"], "tick timestamp")
        if ts < 0:
            raise PipelineInputError(f"tick timestamp must be >= 0, got {ts!r}")
        if "price" in tick:
            raw_price = tick["price"]
        elif "mid" in tick:
            raw_price = tick["mid"]
        else:
            raise PipelineInputError("tick missing price")
        price = _finite_number(raw_price, "tick price")
        if price <= 0:
            raise PipelineInputError(f"tick price must be > 0, got {price!r}")
        parsed.append((ts, price))
    parsed.sort(key=lambda item: item[0])
    buckets: dict[int, dict] = {}
    for ts, price in parsed:
        bucket = int(ts // timeframe)
        bar = buckets.get(bucket)
        if bar is None:
            buckets[bucket] = {"open_time": bucket * timeframe,
                               "open": price, "high": price,
                               "low": price, "close": price,
                               "count": 1}
        else:
            bar["high"] = max(bar["high"], price)
            bar["low"] = min(bar["low"], price)
            bar["close"] = price
            bar["count"] += 1
    return [buckets[k] for k in sorted(buckets)]


def transition(state: dict, bar_closed: dict) -> tuple[dict, list[dict]]:
    """Pure single transition for one closed bar.

    Returns (new_state, effects).  Effects are descriptions only;
    the caller journals first, then executes.  Replay calls this
    with the same inputs and discards effects.  A duplicate or
    backwards bar (open_time at or before the state's watermark /
    an existing bar) is refused: replaying a bar must never
    double-count it into the state.  The state and bar are deep
    copies — mutating the result never reaches the caller's dicts.
    """
    if not isinstance(state, dict):
        raise PipelineInputError(f"state must be a dict, got {state!r}")
    if not isinstance(bar_closed, dict) or "open_time" not in bar_closed:
        raise PipelineInputError("bar_closed must be a dict with open_time")
    open_time = _finite_number(bar_closed["open_time"], "bar open_time")
    if open_time < 0:
        raise PipelineInputError(f"bar open_time must be >= 0, got {open_time!r}")
    for name in ("open", "high", "low", "close"):
        if name in bar_closed:
            value = _finite_number(bar_closed[name], f"bar {name}")
            if value <= 0:
                raise PipelineInputError(f"bar {name} must be > 0, got {value!r}")
    if {"open", "high", "low", "close"} <= set(bar_closed) and (
            bar_closed["high"] < max(bar_closed["open"],
                                     bar_closed["close"])
            or bar_closed["low"] > min(bar_closed["open"],
                                       bar_closed["close"])
            or bar_closed["high"] < bar_closed["low"]):
        raise PipelineInputError(f"bar OHLC inconsistent: {bar_closed!r}")
    bars_in = state.get("bars", [])
    if not isinstance(bars_in, (list, tuple)):
        raise PipelineInputError("state bars must be a list")
    existing_times = []
    for bar in bars_in:
        if not isinstance(bar, dict) or "open_time" not in bar:
            raise PipelineInputError(f"state bar missing open_time: {bar!r}")
        existing_times.append(
            _finite_number(bar["open_time"], "state bar open_time"))
    watermark = state.get("watermark")
    if watermark is not None:
        watermark = _finite_number(watermark, "state watermark")
    last = max([t for t in existing_times]
               + ([watermark] if watermark is not None else []),
               default=None)
    if last is not None and open_time <= last:
        raise PipelineInputError(
            f"bar open_time {open_time} is duplicate/backwards "
            f"(state already at {last})")
    bar_count = state.get("bar_count", len(bars_in))
    if isinstance(bar_count, bool) or not isinstance(bar_count, int) \
            or bar_count < 0:
        raise PipelineInputError(f"state bar_count junk: {bar_count!r}")
    new_state = copy.deepcopy(state)
    bars = copy.deepcopy(list(bars_in))
    bars.append(copy.deepcopy(bar_closed))
    new_state["bars"] = bars
    new_state["watermark"] = open_time
    new_state["bar_count"] = bar_count + 1
    effects = [{"type": "bar_closed",
                "open_time": bar_closed.get("open_time"),
                "bar_count": new_state["bar_count"]}]
    return new_state, effects
