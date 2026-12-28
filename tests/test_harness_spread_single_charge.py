"""Research harness charges spread exactly once.

Playbook outcome.r_net is already net of the producer's
flat spread precharge (QM parity $0.24/risk inside
qm_m5._simulate).  samples_from_candidates stored it as
TradeSample.r_gross, so TradeSample.r_net subtracted
friction again — measured per-bar spread stacked on the
flat charge, understating every harness sample fed by
research_harness_proof.  Gross is now restored in the
producer stamp; the harness charge (measured spread
replacing the flat assumption) is the only one.
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from goldenswing.research.harness.metrics import compute_backtest
from goldenswing.research.harness.mt5_export import (
    samples_from_candidates,
)
from goldenswing.research.harness.samples import (
    ExecutionAssumptions,
)

RISK = 10.0          # entry 4000, invalidation 3990
R_NET_IN = 1.976     # gross 2.0R minus 0.24/10 precharge


def _bars(spread=0.24, n=6):
    idx = pd.date_range("2026-01-05", periods=n, freq="15min",
                        tz="UTC")
    df = pd.DataFrame({
        "open": [4000.0] * n, "high": [4001.0] * n,
        "low": [3999.0] * n, "close": [4000.0] * n,
    }, index=idx)
    if spread is not None:
        df["spread_usd"] = [spread] * n
    df.attrs["symbol"] = "XAUUSD"
    return df


def _cand(r_net=R_NET_IN, **stamp):
    sig = SimpleNamespace(direction=1, entry_ref=4000.0,
                          invalidation=3990.0, index=0)
    outcome = SimpleNamespace(
        signal=sig, entry_index=1, exit_index=3,
        exit_reason="target", r_net=r_net,
        r_gross=stamp.get("r_gross", 2.0),
        r_risk_usd=stamp.get("r_risk_usd", RISK),
        precharged_spread_usd=stamp.get(
            "precharged_spread_usd", 0.24))
    return SimpleNamespace(outcome=outcome, playbook="qm_m15")


def _one(spread=0.24, cand=None):
    samples, skipped = samples_from_candidates(
        [cand or _cand()], _bars(spread))
    assert skipped == 0 and len(samples) == 1
    return samples[0]


def test_gross_restored_not_net_relabelled():
    s = _one()
    assert s.r_gross == pytest.approx(2.0)
    assert s.risk_usd == RISK


def test_measured_equal_flat_reproduces_outcome_exactly():
    # Measured 0.24 replaces the flat 0.24: net is the
    # producer's r_net, charged once — not 1.976-0.024.
    s = _one(spread=0.24)
    assert s.r_net(ExecutionAssumptions.gs_export()) \
        == pytest.approx(R_NET_IN)


def test_measured_spread_replaces_not_stacks():
    # Measured 0.48: one 0.48 charge off gross, i.e. the
    # extra 0.24/risk beyond the producer's assumption.
    s = _one(spread=0.48)
    assert s.r_net(ExecutionAssumptions.gs_export()) \
        == pytest.approx(R_NET_IN - 0.24 / RISK)


def test_no_spread_column_bundle_charges_once():
    s = _one(spread=None)
    assert s.spread_usd is None
    assert s.r_net(ExecutionAssumptions.gs_export()) \
        == pytest.approx(R_NET_IN)
    # Slippage is genuinely additional, charged once.
    slip = ExecutionAssumptions.gs_export(slippage_usd=0.10)
    assert s.r_net(slip) == pytest.approx(R_NET_IN - 0.10 / RISK)


def test_truly_gross_producer_names_zero_precharge():
    s = _one(spread=0.24, cand=_cand(
        r_gross=R_NET_IN, precharged_spread_usd=0.0))
    assert s.r_gross == pytest.approx(R_NET_IN)
    assert s.r_net(ExecutionAssumptions.gs_export()) \
        == pytest.approx(R_NET_IN - 0.24 / RISK)


def test_bad_stamp_precharge_skips():
    for bad in (-0.24, float("nan"), float("inf"), "0.24",
                True, 101.0):
        samples, skipped = samples_from_candidates(
            [_cand(precharged_spread_usd=bad)], _bars())
        assert samples == [] and skipped == 1, bad


def test_no_stamp_skips_never_guesses():
    # $0.24 is QM's parity charge, not universal ($0.45 v2
    # family, configurable spreads): an unstamped outcome
    # is skipped+counted; there is no caller scalar to
    # restore a guessed universal charge with.
    cand = _cand()
    del cand.outcome.r_gross
    del cand.outcome.r_risk_usd
    del cand.outcome.precharged_spread_usd
    samples, skipped = samples_from_candidates(
        [cand], _bars())
    assert samples == [] and skipped == 1


def test_zero_friction_guard_still_fires_on_restored():
    # Restored gross carries no charge; the producer's flat
    # precharge must not satisfy the zero-friction guard.
    from goldenswing.research.harness.samples import (
        ZeroFrictionError, ensure_not_zero_friction)
    _one(spread=None)
    with pytest.raises(ZeroFrictionError):
        ensure_not_zero_friction(ExecutionAssumptions())


def test_metrics_friction_is_single_charge():
    m = compute_backtest([_one(spread=0.48)],
                         ExecutionAssumptions.gs_export())
    assert m.gross_total_r == pytest.approx(2.0)
    assert m.friction_r == pytest.approx(0.48 / RISK)
    assert m.total_r == pytest.approx(2.0 - 0.48 / RISK)
