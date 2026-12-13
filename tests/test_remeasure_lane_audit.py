"""Re-measurement lane audit (post day-boundary fix, 2026-12-13).

The day-boundary fix (5f4ccff) changed reader killzone/session/
daily snapshots and features VWAP/Ichimoku-D1/MTF-D1 from UTC to
the NY trading day.  Every registered earner was driven over the
MT5 export under both definitions: only the featurized-states
consumers moved (sweep_reversal, sweep_reversal_ha_hier,
trendline_retest), and all three still earn under the correct
definitions — registry unchanged at 125, nothing unregistered.

This guard pins the affected surface: if a new playbook starts
consuming featurized states, its measured basis must be taken
under the trading-day definitions, not inherited.
"""
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
    PLAYBOOK_REGISTRY,
)


def test_registry_unchanged_125():
    assert len(PLAYBOOK_NAMES) == 125


def test_featurized_states_consumers_pinned():
    needs = {spec.name for spec in PLAYBOOK_REGISTRY
             if getattr(spec.playbook_class, "needs_states", False)}
    assert needs == {"fvg_midline", "sweep_reversal",
                     "trendline_retest"}
