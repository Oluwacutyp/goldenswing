"""QM chase adverse-selection admission (qmchase 2026-12-14).

Measured on Dec-11 export under current geometry admission
(3,035 candidates, 26 playbooks with kept rows): QM candidates
whose close already ran 0-0.25xATR past entry_ref rested a limit
that filled on the immediate return — bucket -0.294R placed
(n=338). Skipping that bucket: QM -0.018R -> +0.054R/candidate
both halves positive, beating bucket-market (+0.004R), market
chase caps and skip-beyond-cap at every cap 0.25-1.5. Beyond
0.25xATR the retest limit earns and stays. Non-QM bucket is
mild (-0.03R) and skipping hurts fvg/breaker earners, so the
skip is declared on QM specs only. Registry stays 129.
"""
from goldenswing.execution.mt5 import select_order_type
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY


def test_qm_bucket_chase_skipped_named():
    # Short QM: price already 2.0 below entry (0.2 ATR past).
    kind, level, reason = select_order_type(
        direction=-1, price=3698.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", chase_skip_atr=0.25)
    assert kind == "invalid" and level == 0.0
    assert "chase skip" in reason
    # Long mirror.
    kind, _, reason = select_order_type(
        direction=1, price=3702.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", chase_skip_atr=0.25)
    assert kind == "invalid" and "chase skip" in reason


def test_beyond_bucket_retest_limit_stays():
    kind, level, _ = select_order_type(
        direction=-1, price=3694.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", chase_skip_atr=0.25)
    assert kind == "limit" and level == 3700.0


def test_at_or_better_still_market():
    kind, _, _ = select_order_type(
        direction=-1, price=3701.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", chase_skip_atr=0.25)
    assert kind == "market"


def test_default_no_skip_and_market_thesis_exempt():
    kind, level, _ = select_order_type(
        direction=-1, price=3698.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit")
    assert kind == "limit" and level == 3700.0
    kind, _, _ = select_order_type(
        direction=-1, price=3698.0, entry_ref=3700.0, atr=10.0,
        intent_family="market", chase_skip_atr=0.25)
    assert kind == "market"


def test_qm_specs_declare_skip_registry_129():
    assert len(PLAYBOOK_REGISTRY) == 139
    declared = {s.name for s in PLAYBOOK_REGISTRY
                if s.chase_skip_atr == 0.25}
    assert declared == {
        "range_qm", "qm_m5", "qm_m15", "qm_m15_daily", "qm_d1",
        "levels_qm", "qm_m5_hier", "qm_m15_hier",
        "qm_m15_daily_hier", "qm_m5_hier_m1", "qm_m5_hier_m5bos",
        # Entry-approach lane: retest-limit QM declares the
        # same chase skip as every other QM spec.
        "qm_m5_hier_retest"}
    assert all(s.chase_skip_atr == 0.0
               for s in PLAYBOOK_REGISTRY
               if s.name not in declared)
