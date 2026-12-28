"""Canonical overlap semantics for QM and variant scripts.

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
    "per_shape_variant",
    "per_variant",
    "per_direction",
    "per_cell",
    "per_playbook",
    "all_candidates",
    "population",
)

# Every spacing a variant/replay row can actually carry,
# named so unlike populations never share a comparable
# group. Only exit_bar_v1 is canonical; the rest are
# honest labels for different measurements, never a
# relabel into exit-bar.
RULES = {
    EXIT_BAR_GROUP: (
        EXIT_BAR_RULE,
        "next_touch_strictly_after_previous_exit",
        "same_touch_shortest_exit_first_then_input_order"),
    "exit_time_per_variant_v1": (
        "entry_end_strictly_after_previous_exit_time",
        "next_entry_end_strictly_after_previous_exit_time",
        "setup_iteration_order_per_variant"),
    "fixed_hold_48_same_direction_v1": (
        "fixed_48_bar_spacing_same_direction_only",
        "next_entry_at_least_48_bars_after_previous_same_"
        "direction_entry_opposite_direction_unspaced",
        "entry_iteration_order"),
    "stride_8_forward_window_v1": (
        "every_8th_bar_stride_8_bar_forward_window",
        "sampled_bars_8_apart_forward_windows_may_touch_"
        "not_exit_spaced",
        "bar_order_stride_from_first_kept"),
    "unspaced_all_candidates_v1": (
        "unspaced_all_candidates_no_overlap_rule_applied",
        "none_overlapping_candidates_all_counted",
        "none"),
    "producer_one_active_v1": (
        "producer_one_active_entry_strictly_after_exit",
        "next_entry_strictly_after_previous_exit",
        "producer_candidate_order"),
    "sequential_exit_bar_v1": (
        "sequential_entry_strictly_after_previous_exit",
        "next_entry_strictly_after_previous_exit",
        "sorted_by_entry_then_input_order"),
    "sequential_setup_time_exit_bar_v1": (
        "sequential_entry_strictly_after_previous_exit",
        "next_entry_strictly_after_previous_exit",
        "sorted_by_setup_time_set_ties_unordered"),
    "candidate_pool_producer_spacing_v1": (
        "candidate_pool_producer_spacing_not_respaced_here",
        "producer_spacing_varies_by_playbook_some_one_"
        "active_some_unspaced_pool_not_respaced",
        "producer_candidate_order"),
    "sequential_entry_at_or_after_exit_v1": (
        "sequential_entry_at_or_after_previous_exit",
        "next_entry_at_or_after_previous_exit_entry_at_"
        "exit_bar_allowed_not_exit_bar_v1",
        "sorted_by_entry_then_input_order"),
    "producer_spacing_inherited_v1": (
        "producer_spacing_inherited_not_respaced_here",
        "producer_spacing_varies_by_playbook_not_respaced",
        "producer_candidate_order"),
    "engine_managed_spacing_unknown_v1": (
        "engine_managed_position_spacing_unknown_rule",
        "engine_position_and_risk_management_not_a_"
        "simple_overlap_rule",
        "engine_order"),
    "busy_suppression_entry_plus_1_v1": (
        "busy_suppression_through_entry_plus_1_only",
        "next_entry_after_entry_plus_1_exits_may_overlap_"
        "freely_not_nonoverlap",
        "entry_iteration_order"),
    "one_per_cluster_dedupe_v1": (
        "one_per_cluster_or_bar_direction_dedupe",
        "dedupe_only_not_exit_spaced",
        "cluster_iteration_order"),
    "one_active_8bar_cooldown_v1": (
        "one_active_plus_8_bar_cooldown",
        "next_entry_after_exit_and_8_bar_cooldown_from_"
        "last_signal_bar_closed_this_bar_blocks",
        "producer_candidate_order"),
    "cooldown_5_signal_suppression_v1": (
        "signal_cooldown_5_bars_suppression",
        "signals_within_5_bars_of_previous_suppressed_"
        "exits_may_overlap_not_unspaced",
        "signal_iteration_order"),
    "sequential_formed_after_exit_v1": (
        "sequential_formed_bar_strictly_after_previous_exit",
        "next_formed_bar_strictly_after_previous_exit",
        "sorted_by_formed_bar_then_input_order"),
}

# Rule/scope combos that contradict themselves refuse:
# unspaced cannot claim a spacing scope, exit-bar cannot
# claim all-candidates, fixed/stride keep their scopes.
_ALLOWED_SCOPES = {
    EXIT_BAR_GROUP: {"population_once_subsets_inherit",
                     "per_subset_bucket"},
    "exit_time_per_variant_v1": {"per_shape_variant",
                                 "per_variant"},
    "fixed_hold_48_same_direction_v1": {"per_direction"},
    "stride_8_forward_window_v1": {
        "population_once_subsets_inherit"},
    "unspaced_all_candidates_v1": {
        "all_candidates", "per_subset_bucket",
        "population_once_subsets_inherit", "population"},
    "producer_one_active_v1": {
        "population", "population_once_subsets_inherit",
        "per_playbook", "per_variant"},
    "sequential_exit_bar_v1": {
        "per_subset_bucket", "per_variant", "per_cell",
        "population", "population_once_subsets_inherit"},
    "sequential_setup_time_exit_bar_v1": {"per_variant"},
    "candidate_pool_producer_spacing_v1": {
        "all_candidates", "per_subset_bucket",
        "population_once_subsets_inherit", "per_playbook"},
    "sequential_entry_at_or_after_exit_v1": {
        "population", "population_once_subsets_inherit",
        "per_subset_bucket", "per_playbook", "per_variant"},
    "producer_spacing_inherited_v1": {
        "per_playbook", "population",
        "population_once_subsets_inherit",
        "per_subset_bucket", "all_candidates"},
    "engine_managed_spacing_unknown_v1": {
        "population", "per_playbook",
        "population_once_subsets_inherit"},
    "busy_suppression_entry_plus_1_v1": {
        "population", "population_once_subsets_inherit",
        "per_subset_bucket"},
    "one_per_cluster_dedupe_v1": {
        "population", "per_subset_bucket"},
    "one_active_8bar_cooldown_v1": {
        "population", "population_once_subsets_inherit",
        "per_subset_bucket"},
    "sequential_formed_after_exit_v1": {
        "population", "population_once_subsets_inherit",
        "per_subset_bucket", "per_variant"},
    "cooldown_5_signal_suppression_v1": {
        "population", "population_once_subsets_inherit",
        "per_subset_bucket"},
}


def overlap_fields(scope, rule):
    """Machine-readable overlap basis for an output row."""
    if type(scope) is not str or scope not in SCOPES:
        raise ValueError(f"unknown overlap scope {scope!r}")
    if type(rule) is not str or rule not in RULES:
        raise ValueError(f"unknown overlap rule {rule!r}")
    if scope not in _ALLOWED_SCOPES[rule]:
        raise ValueError(
            f"overlap rule {rule!r} cannot claim scope "
            f"{scope!r}: refusing contradictory basis")
    rule_name, boundary, tie_break = RULES[rule]
    return {
        "overlap_rule": rule_name,
        "overlap_scope": scope,
        "overlap_boundary": boundary,
        # Rule and scope are both part of comparability:
        # same label, different spacing must never group.
        "overlap_comparable_group": f"{rule}:{scope}",
        "overlap_tie_break": tie_break,
    }


def stamp_overlap(row, scope, rule):
    """Copy of row with its overlap basis named; a row
    already carrying a conflicting basis refuses."""
    if type(row) is not dict:
        raise ValueError(
            "summary row is not a plain dict: refusing "
            "to name its overlap basis")
    fields = overlap_fields(scope, rule)
    for key, value in fields.items():
        if key in row and row[key] != value:
            raise ValueError(
                f"row already names {key}={row[key]!r}, "
                "not this overlap basis: refusing to "
                "relabel")
    return {**row, **fields}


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
