"""MT5 playbook expansion: live routes + new real-trader setups.

Demotion wiring (ROSTER S2 / TREND S4): every playbook the
runner evaluates is graded, but a playbook whose class carries
live=False is shadow — evaluated + logged, never ordered (see
tests/test_gs_demoted_no_order.py).  The A14 doctrine this file
originally pinned ("no shadow tier remains; the demo engine is
live") is superseded by the evidence demotions: the shadow tier
is back, as a grading tier, and _executes() is False for it.
``execute_playbooks`` defaults to None (= every evaluated
playbook MINUS the shadow tier); an explicit tuple remains the
owner's narrowing override, and ``disabled_playbooks`` is the
per-playbook kill switch.  The anchor (sweep_reversal +
fvg_limit) and each new setup get their tests here: signal
fires on the right structure, does not fire on chop, no
repainting (batch candidates == live_signal signal set).
"""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd

from goldenswing.execution.mt5_config import (
    EXECUTE_PLAYBOOK_NAMES, SHADOW_PLAYBOOK_NAMES)
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.playbook_registry import (
    AUCTION_SPECS, REVERSION_SPECS, ROSTER_SPECS, SESSION_SPECS,
    TREND_SPECS, VOL_SPECS)
from goldenswing.execution.risk import gold_spec
from goldenswing.playbooks.base import EngineContext


def _ctx(df):
    return EngineContext(df=df, states=[], years=2.0, instrument="XAUUSD")


class _FakeExecutor:
    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return []

    def account_state(self):
        return {"equity": 10000.0}


def _runner(tmp_path, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False,
        **cfg_kw)
    runner = MT5Runner(cfg, executor=_FakeExecutor())
    runner.feed = SimpleNamespace(
        account_state=lambda: {"equity": 10000.0, "balance": 10000.0,
                               "free_margin": 10000.0},
        poll_status=lambda: {"ok": True})
    return runner


def _df(rows, freq="h"):
    idx = pd.date_range("2026-01-01", periods=len(rows), freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": [1000.0] * len(rows)},
        index=idx,
    )


def test_mt5_execute_set_defaults_to_all_evaluated(tmp_path):
    """A14: no validated-subset execute list any more — the default
    config executes EVERY playbook the runner evaluates (no shadow
    tier remains; the demo engine is live).  An explicit tuple
    remains the owner's narrowing override."""
    from goldenswing.playbooks import (
        FVGLimitPlaybook,
        FVGMidlinePlaybook,
        InversionPlaybook,
        JudasSwingPlaybook,
        KillzoneOpenPlaybook,
        SweepReversalPlaybook,
        TrendlineRetestPlaybook,
    )

    # Default: execute_playbooks is None — "all evaluated".
    assert MT5RunnerConfig().execute_playbooks is None
    runner = _runner(tmp_path)
    evaluated = {pb.name for pb in runner._get_playbooks()}
    # FUNNEL §2/§3 (origination, owner order 2026-11-25,
    # all-live half-2): the trigger path is the registry's roster
    # PLUS the five families (29) — qm_m5 left for its native M5
    # route (_run_qm_m5), like qm_d1 on the D1 route.  Both native
    # routes stay execute-eligible by default.  The 16-roster pin
    # is stale: the families ride the trigger path now.
    assert evaluated == {
        s.name for s in ROSTER_SPECS + VOL_SPECS + TREND_SPECS
        + AUCTION_SPECS + REVERSION_SPECS + SESSION_SPECS}
    # Evaluated set == execute set under the default config —
    # MINUS the shadow tier (demotion wiring): a demoted
    # playbook is still evaluated + graded, but never orders.
    # (turtle_soup, v_reversal, retracement_trap, order_block
    # and the other ROSTER-demoted playbooks are in the
    # evaluated set and NOT in the execute set.)
    assert all(runner._executes(name)
               for name in EXECUTE_PLAYBOOK_NAMES)
    assert all(not runner._executes(name)
               for name in SHADOW_PLAYBOOK_NAMES)
    assert runner._executes("qm_m5") and runner._executes("qm_d1")
    # An explicit tuple narrows execution to exactly its members;
    # evaluation is unaffected (the kill switch is separate).
    narrowed = _runner(tmp_path, execute_playbooks=("judas_swing",))
    assert narrowed._executes("judas_swing")
    assert not narrowed._executes("turtle_soup")
    assert not narrowed._executes("qm_m5")
    assert {pb.name for pb in narrowed._get_playbooks()} == evaluated
    # Playbook class facts the expansion originally pinned (these
    # describe the playbooks themselves, not the runner's execute
    # set): the promoted anchor + sleeves are live-capable…
    for cls in (SweepReversalPlaybook, FVGMidlinePlaybook,
                TrendlineRetestPlaybook, FVGLimitPlaybook,
                KillzoneOpenPlaybook,
                JudasSwingPlaybook):
        assert cls.live is True
    # ...and the ROSTER-demoted playbook is not: inversion was
    # demoted to shadow (live=False) by the ROSTER S2 audit —
    # the old pin asserting it live is stale (it failed on
    # pristine ea1bd979 for exactly this reason).
    assert InversionPlaybook.live is False
    # Range playbooks are regime-scoped (never in trend) — but only
    # the adopted ladder (range_sweep_reclaim) is still live: the
    # ROSTER S2 audit demoted range_qm, range_mean_reversion and
    # range_compression_breakout to shadow (live=False).
    from goldenswing.playbooks.range_regime import (
        RangeCompressionBreakoutPlaybook, RangeMeanReversionPlaybook,
        RangeQMPlaybook, RangeSweepReclaimPlaybook)
    assert RangeSweepReclaimPlaybook.live is True
    assert RangeSweepReclaimPlaybook.regime_scope == "range"
    for cls in (RangeQMPlaybook, RangeMeanReversionPlaybook):
        assert cls.live is False
        assert cls.regime_scope == "range"
    # The compression-breakout playbook is the boundary playbook:
    # it trades the breakout moment itself (scope "both") — demoted
    # to shadow by the ROSTER S2 audit.
    assert RangeCompressionBreakoutPlaybook.live is False
    assert RangeCompressionBreakoutPlaybook.regime_scope == "both"
