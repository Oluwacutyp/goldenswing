"""Clock handoff: a fired setup keeps its own clock through evaluation.

Audit 2026-12-08 (f5cd0df2), critical finding: the signal path
resolved each playbook's evaluation clock from the registry
(``_trigger_tf_of(pb.name)``) instead of the fired setup's stored
trigger clock.  A D1-formed trend setup firing on H4 was re-read
on H1; an M5 mean-reversion instance was re-read on M15.  A
setup's clock is its identity — the evaluation must not silently
switch it.

The fix prefers the fire's entry clock over the registry default
in ``_run_signal_path``.  These tests pin that: a fire on H4
evaluates playbooks on H4 (not the registry H1), and a fire with
no clock still falls back to the registry default.
"""
import pandas as pd
from test_mt5_tick_clock import _runner, _tick


def _pend(entry_clock):
    setup = {"bias_h4": 1, "bias_d1": 1, "regime": "trend",
             "h4_context": "aligned", "size_mult": 1.0}
    return {"direction": 1, "trigger": "bos",
            "zone": {"top": 2002.0, "bottom": 1998.0},
            "stop": 1991.85, "target": 2021.7,
            "h1_open": pd.Timestamp("2026-10-14 09:00", tz="UTC"),
            "entry_clock": entry_clock, "setup": setup}


def _eval_clocks(runner, pend):
    """Run a live-signal fire and capture playbook eval clocks."""
    seen = []
    orig = runner._emit_eval

    def _capture(*, playbook, evaluation_clock, **kw):
        seen.append((playbook, evaluation_clock))
        return orig(playbook=playbook, evaluation_clock=evaluation_clock,
                    **kw)

    runner._emit_eval = _capture
    try:
        runner._run_live_signal(pend, _tick("2026-10-14 08:05", 2000.3),
                                {})
    finally:
        runner._emit_eval = orig
    # Only real playbook evaluations, not the __signal_path__ record.
    return [clock for (pb, clock) in seen
            if not pb.startswith("__")]


def test_fire_on_h4_evaluates_on_h4_not_registry_h1(tmp_path):
    runner = _runner(tmp_path)
    clocks = _eval_clocks(runner, _pend("H4"))
    assert clocks, "no playbook evaluations recorded"
    assert all(c == "h4_trigger" for c in clocks), clocks


def test_fire_without_clock_falls_back_to_registry(tmp_path):
    runner = _runner(tmp_path)
    clocks = _eval_clocks(runner, _pend(None))
    assert clocks, "no playbook evaluations recorded"
    # No fire clock: the registry default (H1 for the roster) applies.
    assert "h1_trigger" in clocks, clocks
