"""Management lane 2026-12-12: trailing never regresses;
time-stop conviction-gated (measured variants in
scripts/management_variants.py)."""
from dataclasses import asdict

from goldenswing.live.management import evaluate_management, plan_management


def _clean():
    return asdict(plan_management(
        direction=1, entry_price=4208.0, stop=4198.0))


def test_trailing_never_regresses_below_current_sl():
    # BE already applied (current_sl=entry); weak structure
    # candidate below entry must not loosen the stop back.
    act = evaluate_management(
        plan=_clean(), direction=1, entry_price=4208.0,
        stop=4198.0, current_price=4212.0, elapsed_h1=1,
        atr=10.0, structure_level=4200.0, current_sl=4208.0)
    assert act.new_sl is None or act.new_sl >= 4208.0


def test_trailing_tightens_from_current_sl():
    act = evaluate_management(
        plan=_clean(), direction=1, entry_price=4208.0,
        stop=4198.0, current_price=4230.0, elapsed_h1=1,
        atr=10.0, structure_level=4225.0, current_sl=4208.0)
    assert act.new_sl == 4220.0


def test_time_stop_needs_absent_evidence():
    # Clock reached but trade working (+0.5R): no exit.
    act = evaluate_management(
        plan=_clean(), direction=1, entry_price=4208.0,
        stop=4198.0, current_price=4213.0, elapsed_h1=12,
        atr=10.0)
    assert act.exit is None
    # Partial banked: no clock exit even back at entry.
    act = evaluate_management(
        plan=_clean(), direction=1, entry_price=4208.0,
        stop=4198.0, current_price=4208.0, elapsed_h1=12,
        atr=10.0, already_taken=("tp1",))
    assert act.exit is None
    # No evidence, at entry: exit stands.
    act = evaluate_management(
        plan=_clean(), direction=1, entry_price=4208.0,
        stop=4198.0, current_price=4208.0, elapsed_h1=12,
        atr=10.0)
    assert act.exit == "time_stop"
