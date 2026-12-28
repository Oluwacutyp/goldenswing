"""Research harness — purged walk-forward / OOS / leakage / labeling.

Ported (scoped) from NexusTradingForexBot (Opselon, MIT; hunt record
PORT #2): the ``research/`` harness shapes (purged/embargoed
walk-forward, hard OOS gate, leakage guards, zero-friction refusal),
``labeling/triple_barrier.py``, and the ``mslie/`` causal SMC feature
shapes — rewritten in GS idiom (dataclasses + pandas, Wilder ATR,
friction in USD/oz charged per trade in units of its own risk) and
wired to GS replay/export data via ``mt5_export``.

NOT ported: the whole system (1,819 files), ScalpNet training.
Reference architecture note only: Nexus's ScalpNet is a causal TCN
(left-padded convolutions — no future leakage by construction) with
an attention head over the mslie/feature vector; if GS ever builds a
scalp model, that is the shape to beat, trained on triple-barrier
labels from this package and validated through this harness.

Isolation contract (goldenswing/research/): measurement only.
Nothing here gates live trades, demotes a playbook, or creates a
shadow tier; verdicts are evidence for a separate owner decision.
No holdout tuning: an OOS result fed back into selection is a new
version requiring revalidation (leakage.validate_no_oos_contamination).
"""
from .leakage import (
                      ForwardStats,
                      assert_causal,
                      assert_no_future_decisions,
                      assert_no_outcome_leakage,
                      fit_forward_stats,
                      validate_no_oos_contamination,
)
from .metrics import BacktestMetrics, compute_backtest, compute_relative_degradation
from .mt5_export import (
                      CANDIDATE_SKIP_REASONS,
                      load_mt5_export,
                      samples_from_candidates,
                      samples_from_candidates_detailed,
)
from .samples import (
                      GS_EXPORT_MEDIAN_SPREAD_USD,
                      XAUUSD_POINT_USD,
                      ExecutionAssumptions,
                      TradeSample,
                      ZeroFrictionError,
                      ensure_not_zero_friction,
)
from .smc_features import FEATURE_COLUMNS, smc_features
from .splitting import (
                      TemporalSplit,
                      WalkForwardFoldSplit,
                      horizon_seconds,
                      split_temporal,
                      walk_forward_folds,
)
from .triple_barrier import (
                      TripleBarrierConfig,
                      TripleBarrierLabeler,
                      TripleBarrierMetrics,
)
from .walkforward import (
                      FoldResult,
                      OOSGate,
                      OOSResult,
                      WalkForwardEngine,
                      WalkForwardResult,
)

__all__ = [
    "CANDIDATE_SKIP_REASONS", "FEATURE_COLUMNS",
    "GS_EXPORT_MEDIAN_SPREAD_USD", "XAUUSD_POINT_USD",
    "BacktestMetrics",
    "ExecutionAssumptions", "FoldResult", "ForwardStats", "OOSGate",
    "OOSResult", "TemporalSplit", "TradeSample", "TripleBarrierConfig",
    "TripleBarrierLabeler", "TripleBarrierMetrics", "WalkForwardEngine",
    "WalkForwardFoldSplit", "WalkForwardResult", "ZeroFrictionError",
    "assert_causal", "assert_no_future_decisions",
    "assert_no_outcome_leakage", "compute_backtest",
    "compute_relative_degradation", "ensure_not_zero_friction",
    "fit_forward_stats", "horizon_seconds", "load_mt5_export",
    "samples_from_candidates", "samples_from_candidates_detailed",
    "smc_features", "split_temporal",
    "validate_no_oos_contamination", "walk_forward_folds",
]
