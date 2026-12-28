"""Canonical overlap semantics for the QM rerun scripts.

The QM rerun scripts each said "non-overlap" while meaning
different things: checklist and candles-QM spaced touches by
max_hold_bars (dropping trades that had already exited, and
the touch exactly at touch+hold), validity spaced by the
actual exit bar, and candles bias/pullback spaced by a fixed
48-bar hold.  Kept n / overlap_dropped from those scripts
were not cross-comparable, and nothing in the output said so.

Canonical rule (exit_bar_v1): greedy by touch bar; a trade is
kept only when its touch is strictly after the previous kept
trade's actual exit bar.  Every producer here knows its exit
bar (QM _simulate returns it; the candles walk knows where it
stopped), so no script needs the max-hold proxy.  Rows
measured under max-hold/fixed-hold spacing are stale: re-run,
never relabel.

Scope is part of the semantics and is named in every output:
population_once_subsets_inherit (greedy once over the whole
population; subsets are drawn from kept) vs per_subset_bucket
(each bucket greedy-spaced on its own, so a bucket can keep a
trade the baseline dropped).  Same rule, different scope:
kept counts still do not compare across scopes.
"""
from __future__ import annotations

EXIT_BAR_RULE = "exit_bar_strictly_after_previous_exit"
EXIT_BAR_GROUP = "exit_bar_v1"
# Legacy spacing, named so old rows can be recognised as a
# different measurement, never dressed as exit-bar.
FIXED_HOLD_RULE = "fixed_hold_spacing_strictly_after_touch_plus_hold"

SCOPES = (
    "population_once_subsets_inherit",
    "per_subset_bucket",
)


def overlap_fields(scope):
    """Machine-readable overlap basis for an output row."""
    if scope not in SCOPES:
        raise ValueError(f"unknown overlap scope {scope!r}")
    return {
        "overlap_rule": EXIT_BAR_RULE,
        "overlap_scope": scope,
        "overlap_boundary":
            "next_touch_strictly_after_previous_exit",
        # Scope is part of comparability: same rule,
        # different scope must never group together.
        "overlap_comparable_group":
            f"{EXIT_BAR_GROUP}:{scope}",
        "overlap_tie_break":
            "same_touch_shortest_exit_first_then_input_order",
    }


def _plain_index(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(
            f"overlap {name} must be a plain int >= 0, "
            f"got {value!r}: refusing to guess spacing")
    return value


def greedy_exit_bar(triples):
    """Kept items from (touch, exit, item) triples.

    Greedy by touch; same-touch ties break by shortest
    exit first (deterministic under input reordering), then
    input order for identical touch+exit.
    Junk touch/exit or exit before touch refuses by name
    instead of silently spacing on a proxy.
    """
    rows = []
    for triple in triples or []:
        if type(triple) not in (tuple, list) \
                or len(triple) != 3:
            raise ValueError(
                f"overlap row must be (touch, exit, item), "
                f"got {triple!r}")
        touch, exit_bar, item = triple
        touch = _plain_index(touch, "touch")
        exit_bar = _plain_index(exit_bar, "exit")
        if exit_bar < touch:
            raise ValueError(
                f"overlap exit {exit_bar} before touch "
                f"{touch}: refusing to space on it")
        rows.append((touch, exit_bar, item))
    rows.sort(key=lambda row: (row[0], row[1]))
    kept, last_exit = [], -1
    for touch, exit_bar, item in rows:
        if touch > last_exit:
            kept.append(item)
            last_exit = exit_bar
    return kept
