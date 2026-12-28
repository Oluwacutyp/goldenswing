"""Producer-emitted gross on Outcome.

The caller scalar restore (prior lane) is exact only for
flat-precharge producers on the adapter denominator:
v2 charges banked-fraction-scaled cost on a buffered
risk, hierarchy/owner_shape spreads are configurable.
Producers now stamp r_gross/r_risk_usd/
precharged_spread_usd per trade; the adapter verifies
coherence and converts the gross move exactly.
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from goldenswing.backtest.harness import (  # noqa: E402
    Outcome,
    simulate_signal,
    simulate_signal_v2,
)
from goldenswing.golden.detector import GoldenSignal  # noqa: E402
from goldenswing.research.harness.mt5_export import (  # noqa: E402
    samples_from_candidates,
)
from goldenswing.research.harness.samples import (  # noqa: E402
    ExecutionAssumptions,
)


def _bars(spread=0.24, n=6):
    idx = pd.date_range("2026-01-05", periods=n, freq="15min",
                        tz="UTC")
    df = pd.DataFrame({
        "open": [4000.0] * n, "high": [4001.0] * n,
        "low": [3999.0] * n, "close": [4000.0] * n,
    }, index=idx)
    df["spread_usd"] = [spread] * n
    df.attrs["symbol"] = "XAUUSD"
    return df


def _cand(**outcome_kw):
    sig = SimpleNamespace(direction=1, entry_ref=4000.0,
                          invalidation=3990.0, index=0)
    outcome = SimpleNamespace(
        signal=sig, entry_index=1, exit_index=3,
        exit_reason="target", **outcome_kw)
    return SimpleNamespace(outcome=outcome, playbook="v2fam")


def test_outcome_stamp_defaults_unstamped():
    oc = Outcome(signal=None, entry_index=1, exit_index=2,
                 exit_reason="target", r_net=1.0, hold_bars=1)
    assert oc.r_gross is None
    assert oc.r_risk_usd is None
    assert oc.precharged_spread_usd is None


def test_stamped_gross_converts_denominator_exactly():
    # Producer: gross 2.0R on buffered risk 20, charged
    # banked-scaled 0.5625 -> r_net 2 - 0.5625/20.
    # Adapter risk is 10: gross move $40 -> 4.0R adapter.
    cand = _cand(r_net=2.0 - 0.5625 / 20.0, r_gross=2.0,
                 r_risk_usd=20.0, precharged_spread_usd=0.5625)
    samples, skipped = samples_from_candidates([cand], _bars())
    assert skipped == 0 and len(samples) == 1
    s = samples[0]
    assert s.r_gross == pytest.approx(4.0)
    assert s.r_net(ExecutionAssumptions.gs_export()) \
        == pytest.approx(4.0 - 0.24 / 10.0)


def test_no_caller_scalar_exists():
    # The flat-restore scalar is gone, not optional: a
    # caller cannot re-arm the guessed-charge hole.
    cand = _cand(r_net=1.976, r_gross=2.0, r_risk_usd=10.0,
                 precharged_spread_usd=0.24)
    with pytest.raises(TypeError):
        samples_from_candidates(
            [cand], _bars(), precharged_spread_usd=0.24)


def test_incoherent_stamp_skips():
    # r_gross claims 3R but r_net only coheres with 2R.
    cand = _cand(r_net=2.0 - 0.24 / 10.0, r_gross=3.0,
                 r_risk_usd=10.0, precharged_spread_usd=0.24)
    samples, skipped = samples_from_candidates(
        [cand], _bars())
    assert samples == [] and skipped == 1


def test_partial_or_junk_stamp_skips():
    for kw in (
            dict(r_gross=2.0),
            dict(r_risk_usd=10.0, precharged_spread_usd=0.24),
            dict(r_gross=2.0, r_risk_usd=0.0,
                 precharged_spread_usd=0.24),
            dict(r_gross=2.0, r_risk_usd=10.0,
                 precharged_spread_usd=-0.24),
            dict(r_gross=float("nan"), r_risk_usd=10.0,
                 precharged_spread_usd=0.24),
            dict(r_gross=True, r_risk_usd=10.0,
                 precharged_spread_usd=0.24)):
        cand = _cand(r_net=1.976, **kw)
        samples, skipped = samples_from_candidates(
            [cand], _bars())
        assert samples == [] and skipped == 1, kw


def test_zero_precharge_stamp_is_truly_gross():
    cand = _cand(r_net=2.0, r_gross=2.0, r_risk_usd=10.0,
                 precharged_spread_usd=0.0)
    samples, skipped = samples_from_candidates([cand], _bars())
    assert skipped == 0
    assert samples[0].r_gross == pytest.approx(2.0)


def _frame_sig():
    n = 100
    idx = pd.date_range("2026-01-05", periods=n, freq="15min",
                        tz="UTC")
    close = [4000.0 + 0.5 * i for i in range(n)]
    df = pd.DataFrame(
        {"open": close, "high": [c + 1 for c in close],
         "low": [c - 1 for c in close], "close": close},
        index=idx)
    sig = GoldenSignal(
        index=0, timestamp=idx[0], direction=1, score=80.0,
        kind="t", entry_ref=4000.0, invalidation=3990.0,
        targets=[4040.0], atr=4.0)
    return df, sig


def test_harness_producers_stamp_coherent_gross():
    df, sig = _frame_sig()
    for fn in (simulate_signal, simulate_signal_v2):
        oc = fn(df, sig)
        assert oc is not None, fn.__name__
        assert oc.r_gross is not None
        assert oc.r_risk_usd > 0
        assert oc.precharged_spread_usd == pytest.approx(0.45)
        assert oc.r_net == pytest.approx(
            oc.r_gross
            - oc.precharged_spread_usd / oc.r_risk_usd)
    # v2 denominator is the buffered stop, not raw risk:
    # exactly why a caller scalar could not restore it.
    oc2 = simulate_signal_v2(df, sig)
    assert oc2.r_risk_usd != pytest.approx(10.0)


def test_stamped_v2_outcome_adapts_without_scalar():
    df, sig = _frame_sig()
    oc = simulate_signal_v2(df, sig)
    cand = SimpleNamespace(outcome=oc, playbook="v2fam")
    bars = df.copy()
    bars["spread_usd"] = [0.24] * len(bars)
    bars.attrs["symbol"] = "XAUUSD"
    samples, skipped = samples_from_candidates([cand], bars)
    assert skipped == 0 and len(samples) == 1
    # Gross move preserved across denominators.
    assert samples[0].r_gross * samples[0].risk_usd \
        == pytest.approx(oc.r_gross * oc.r_risk_usd)


def test_open_and_data_end_marks_never_mint_samples():
    # Stamped but never exited: open/data_end are marks,
    # not closed trades, however coherent the stamp.
    for reason in ("open", "data_end"):
        cand = _cand(r_net=-0.24 / 10.0, r_gross=0.0,
                     r_risk_usd=10.0,
                     precharged_spread_usd=0.24)
        cand.outcome.exit_reason = reason
        samples, skipped = samples_from_candidates(
            [cand], _bars())
        assert samples == [] and skipped == 1, reason


def test_banked_leg_friction_normalized_declared():
    # Producer charged per-leg extra (0.5625 total);
    # harness charges ONE measured round trip.  Declared
    # normalization: measured=flat does NOT reproduce
    # this producer's r_net — it reproduces gross minus
    # one measured spread.
    cand = _cand(r_net=2.0 - 0.5625 / 10.0, r_gross=2.0,
                 r_risk_usd=10.0, precharged_spread_usd=0.5625)
    samples, skipped = samples_from_candidates(
        [cand], _bars(spread=0.5625))
    assert skipped == 0
    s = samples[0]
    assert s.r_net(ExecutionAssumptions.gs_export()) \
        == pytest.approx(2.0 - 0.5625 / 10.0)
    samples, _ = samples_from_candidates(
        [cand], _bars(spread=0.24))
    assert samples[0].r_net(
        ExecutionAssumptions.gs_export()) \
        == pytest.approx(2.0 - 0.24 / 10.0)
