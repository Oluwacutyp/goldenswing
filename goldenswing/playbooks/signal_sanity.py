"""Shared fail-closed sanity for individual-playbook live gates.

``check_live_signal`` is the independent re-verification gate: if
the scanner regressed and minted a corrupt signal, this is where
it dies.  Round5 slice C found the individual playbooks each
re-implementing (or skipping) that check with fail-open shapes —
NaN comparisons reading as pass, ``int(1.9)``/``float("3700")``
coercion fabricating facts, presence-only fact checks, wrong-side
stops sailing through, junk signal/ctx raising instead of
refusing, and whole families inheriting the base ``(True, "")``.

One shared implementation, used by every individual playbook:
exact types only (bool/text never coerce), finite positive
prices, direction exactly +/-1, invalidation/broker stop on the
loss side, targets ahead, signal bar inside the context frame.
Playbook-specific fact checks layer on top with the same exact
readers.  Nothing here invents a band or a score floor — geometry
floors and validated bands stay with their owners.
"""
from __future__ import annotations

import copy
import math
from fractions import Fraction

import numpy as np

#: Exact scalar types (plain or numpy/Fraction producer values).
#: A subclass overriding __eq__/__float__ fabricates facts: an
#: EvilInt(2) read as direction +1, a broker_stop whose __eq__
#: answers True to 0 skipped the stop check entirely.
_EXACT_NUMBERS = (int, float, Fraction, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _plain_copy(value, _seen=frozenset()):
    if isinstance(value, dict):
        if id(value) in _seen:
            return {}
        seen = _seen | {id(value)}
        return {_plain_copy(k, seen): _plain_copy(v, seen)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        if id(value) in _seen:
            return [] if isinstance(value, list) else ()
        seen = _seen | {id(value)}
        items = [_plain_copy(v, seen) for v in value]
        return items if isinstance(value, list) else tuple(items)
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    try:
        return copy.deepcopy(value)
    except Exception:  # noqa: BLE001 - uncopyable rides by ref
        return value


def exact_int(value) -> int | None:
    """An exact integer (never bool/float/text), else None."""
    if type(value) not in _EXACT_INTS:
        return None
    return int(value)


def bar_index(value) -> int | None:
    """A non-negative exact bar index, else None."""
    out = exact_int(value)
    return out if out is not None and 0 <= out <= 10 ** 7 else None


def fin(value) -> float | None:
    """An exact finite number (never bool/text), else None."""
    if type(value) not in _EXACT_NUMBERS:
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def fin_pos(value) -> float | None:
    out = fin(value)
    return out if out is not None and 0 < out <= 10 ** 7 else None


def direction_of(value) -> int:
    """Exactly +1/-1 (int or exact float), else 0."""
    if type(value) not in _EXACT_NUMBERS:
        return 0
    out = float(value)
    if not math.isfinite(out) or out not in (1.0, -1.0):
        return 0
    return int(out)


def context_of(signal, context) -> dict:
    """Setup facts: explicit context, else the signal's own
    live_context, else {} — a junk shape is absent, never a
    crash and never iterated as facts."""
    # Plain unaliased facts: a dict subclass lies per read and
    # caller mutation after the gate rewrites the setup.
    if isinstance(context, dict) and context:
        return _plain_copy(context)
    live = getattr(signal, "live_context", None)
    if isinstance(live, dict):
        return _plain_copy(live)
    return _plain_copy(context) if isinstance(context, dict) else {}


def instrument_ok(ctx, instruments, label: str) -> tuple[bool, str]:
    instrument = getattr(ctx, "instrument", None)
    if type(instrument) is not str \
            or type(instruments) not in (tuple, list, set,
                                         frozenset) \
            or instrument not in [x for x in instruments
                                  if type(x) is str]:
        return False, (f"validated universe is {label}, "
                       f"got {instrument!r}")
    return True, ""


def signal_sane(signal, ctx=None) -> tuple[bool, str]:
    """The signal itself is a tradable shape: exact direction and
    bar, finite positive entry/invalidation on opposite sides of
    the trade, targets ahead, finite score/ATR.  ``ctx`` (when it
    carries a frame) bounds the signal bar to bars that exist —
    a future index is a different signal, not this one."""
    if signal is None or isinstance(signal, (str, bytes, dict,
                                              list, tuple)):
        return False, "signal is not a signal"
    if ctx is not None and type(
            getattr(ctx, "instrument", None)) is not str:
        return False, "context carries no instrument"
    d = direction_of(getattr(signal, "direction", None))
    if d == 0:
        return False, "signal direction degenerate"
    index = bar_index(getattr(signal, "index", None))
    if index is None:
        return False, "signal bar degenerate"
    df = getattr(ctx, "df", None) if ctx is not None else None
    if df is not None:
        try:
            n = len(df)
        except Exception:  # noqa: BLE001 - unreadable frame
            return False, "context frame unreadable"
        # An empty frame bounds every index out: ``if n and``
        # admitted a future bar against no chart at all.
        if index >= n:
            return False, "signal bar beyond available chart state"
    entry = fin_pos(getattr(signal, "entry_ref", None))
    invalidation = fin_pos(getattr(signal, "invalidation", None))
    if entry is None or invalidation is None:
        return False, "signal entry/invalidation unmeasured"
    risk = (entry - invalidation) * d
    if not math.isfinite(risk) or risk <= 0:
        return False, "invalidation on the wrong side of entry"
    if risk <= entry * 1e-9:
        return False, "epsilon risk (degenerate geometry)"
    broker_stop = getattr(signal, "broker_stop", 0.0)
    # Exact unset only: an object whose __eq__ answers True to
    # 0 skipped this check while carrying a wrong-side stop.
    if broker_stop is not None and not (
            type(broker_stop) in _EXACT_NUMBERS
            and float(broker_stop) == 0.0):
        stop = fin_pos(broker_stop)
        if stop is None or not math.isfinite((entry - stop) * d) \
                or (entry - stop) * d <= entry * 1e-9:
            return False, "broker stop on the wrong side of entry"
    targets = getattr(signal, "targets", None)
    if targets is None:
        targets = []
    if type(targets) not in (list, tuple):
        return False, "signal targets degenerate"
    prev = entry
    for target in targets:
        value = fin_pos(target)
        # A ladder climbs away from entry: unsorted/duplicate/
        # epsilon rungs double-bank one level or bank nothing.
        if value is None \
                or not math.isfinite((value - prev) * d) \
                or (value - prev) * d <= entry * 1e-9:
            return False, "target not ahead of entry"
        prev = value
    score = fin(getattr(signal, "score", None))
    if score is None or not 0 <= score <= 100:
        return False, "signal score unmeasured"
    atr = fin(getattr(signal, "atr", 0.0))
    if atr is None or atr < 0:
        return False, "signal ATR unmeasured"
    return True, ""


def facts_match_signal(signal, context: dict,
                       direction_key: str = "direction"
                       ) -> tuple[bool, str]:
    """Context direction (when declared) is the signal's own —
    facts describing the opposite trade verify nothing."""
    if not isinstance(context, dict) \
            or type(direction_key) is not str:
        return False, "setup facts unreadable"
    context = _plain_copy(context)
    if direction_key in context:
        d = direction_of(context.get(direction_key))
        if d == 0 or d != direction_of(
                getattr(signal, "direction", None)):
            return False, "setup facts direction != signal direction"
    return True, ""


def geometry_facts_ok(context: dict, direction: int
                      ) -> tuple[bool, str]:
    """Entry/stop/invalidation/target facts (when declared) are
    exact finite positive prices on the trade's sides.  A fact
    set describing wrong-side geometry verifies nothing, however
    clean its indices look."""
    if not isinstance(context, dict):
        return False, "setup facts unreadable"
    context = _plain_copy(context)
    d = direction_of(direction)
    if d == 0:
        return False, "setup facts direction degenerate"
    entry = fin_pos(context.get("entry")) \
        if "entry" in context else None
    if "entry" in context and entry is None:
        return False, "entry fact degenerate"
    for key in ("stop", "invalidation"):
        if key in context:
            value = fin_pos(context.get(key))
            if value is None:
                return False, f"{key} fact degenerate"
            if entry is not None and (
                    not math.isfinite((entry - value) * d)
                    or (entry - value) * d <= entry * 1e-9):
                return False, f"{key} on the wrong side of entry"
    if "target" in context:
        value = fin_pos(context.get("target"))
        if value is None:
            return False, "target fact degenerate"
        if entry is not None and (
                not math.isfinite((value - entry) * d)
                or (value - entry) * d <= entry * 1e-9):
            return False, "target not ahead of entry"
    return True, ""


def append_unique_setup(out: list, setup: dict) -> bool:
    """Append a setup unless this bar already emitted the same
    trade (same direction + entry).  Multiple pending records
    for one level (three sweeps of one Asia edge, two false
    breaks of one swing) confirming/retesting on the same bar
    are ONE trade — emitting each triple-counts R in batch and
    stacks duplicate live signals.  First record wins."""
    if type(out) is not list or not isinstance(setup, dict):
        return False
    setup = _plain_copy(setup)
    key = (direction_of(setup.get("direction")),
           fin_pos(setup.get("entry")))
    if key[0] == 0 or key[1] is None:
        return False
    for existing in out:
        if not isinstance(existing, dict):
            continue
        if (direction_of(existing.get("direction")),
                fin_pos(existing.get("entry"))) == key:
            return False
    out.append(setup)
    return True
