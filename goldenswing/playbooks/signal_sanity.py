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

import math
import numbers


def exact_int(value) -> int | None:
    """An exact integer (never bool/float/text), else None."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Integral):
        return None
    return int(value)


def bar_index(value) -> int | None:
    """A non-negative exact bar index, else None."""
    out = exact_int(value)
    return out if out is not None and out >= 0 else None


def fin(value) -> float | None:
    """An exact finite number (never bool/text), else None."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def fin_pos(value) -> float | None:
    out = fin(value)
    return out if out is not None and out > 0 else None


def direction_of(value) -> int:
    """Exactly +1/-1 (int or exact float), else 0."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return 0
    out = float(value)
    if not math.isfinite(out) or out not in (1.0, -1.0):
        return 0
    return int(out)


def context_of(signal, context) -> dict:
    """Setup facts: explicit context, else the signal's own
    live_context, else {} — a junk shape is absent, never a
    crash and never iterated as facts."""
    if isinstance(context, dict) and context:
        return context
    live = getattr(signal, "live_context", None)
    if isinstance(live, dict):
        return live
    return context if isinstance(context, dict) else {}


def instrument_ok(ctx, instruments, label: str) -> tuple[bool, str]:
    instrument = getattr(ctx, "instrument", None)
    if not isinstance(instrument, str) \
            or instrument not in instruments:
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
    if ctx is not None and not isinstance(
            getattr(ctx, "instrument", None), str):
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
        except TypeError:
            n = 0
        if n and index >= n:
            return False, "signal bar beyond available chart state"
    entry = fin_pos(getattr(signal, "entry_ref", None))
    invalidation = fin_pos(getattr(signal, "invalidation", None))
    if entry is None or invalidation is None:
        return False, "signal entry/invalidation unmeasured"
    risk = (entry - invalidation) * d
    if risk <= 0:
        return False, "invalidation on the wrong side of entry"
    if risk <= entry * 1e-9:
        return False, "epsilon risk (degenerate geometry)"
    broker_stop = getattr(signal, "broker_stop", 0.0)
    if broker_stop not in (0, 0.0, None):
        stop = fin_pos(broker_stop)
        if stop is None or (entry - stop) * d <= 0:
            return False, "broker stop on the wrong side of entry"
    targets = getattr(signal, "targets", None)
    if targets is None:
        targets = []
    if not isinstance(targets, (list, tuple)):
        return False, "signal targets degenerate"
    for target in targets:
        value = fin_pos(target)
        if value is None or (value - entry) * d <= 0:
            return False, "target not ahead of entry"
    if fin(getattr(signal, "score", None)) is None:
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
            if entry is not None and (entry - value) * d <= 0:
                return False, f"{key} on the wrong side of entry"
    if "target" in context:
        value = fin_pos(context.get("target"))
        if value is None:
            return False, "target fact degenerate"
        if entry is not None and (value - entry) * d <= 0:
            return False, "target not ahead of entry"
    return True, ""


def append_unique_setup(out: list, setup: dict) -> bool:
    """Append a setup unless this bar already emitted the same
    trade (same direction + entry).  Multiple pending records
    for one level (three sweeps of one Asia edge, two false
    breaks of one swing) confirming/retesting on the same bar
    are ONE trade — emitting each triple-counts R in batch and
    stacks duplicate live signals.  First record wins."""
    key = (direction_of(setup.get("direction")),
           fin_pos(setup.get("entry")))
    if key[0] == 0 or key[1] is None:
        return False
    for existing in out:
        if (direction_of(existing.get("direction")),
                fin_pos(existing.get("entry"))) == key:
            return False
    out.append(setup)
    return True
