"""Audited basis registry for row-emitting scripts whose
rows are built in delegated modules / journals and cannot
be stamped in-script without rewriting the delegate.

Every entry names the true spread basis and overlap
spacing (closed vocabularies in spread_naming /
overlap_semantics) plus why the row itself is not yet
stamped. Legacy rows from these scripts are unnamed:
re-run after the delegate stamps, never relabel. A script
that gains in-script stamps must leave this registry
(test_unstamped_replay_basis enforces both directions).
"""
from __future__ import annotations

_HARNESS_BANKED = \
    "harness_cost_045_per_oz_v2_banked_scaled_up_to_0675"
_HARNESS_FLAT = "harness_flat_cost_045_per_oz"
_PRODUCER = "producer_candidate_charge_not_proven_in_row"
_JOURNAL = "journal_actuals_spread_basis_unknown"
_SEQ_AT_EXIT = "sequential_entry_at_or_after_exit_v1"
_UNSPACED = "unspaced_all_candidates_v1"
_INHERITED = "producer_spacing_inherited_v1"
_ENGINE = "engine_managed_spacing_unknown_v1"
_DELEGATE = "rows built in delegated module; stamp owed there"
_JOURNAL_WHY = "journal/engine actuals; writing loop owns basis"

# script -> (spread_source, overlap_rule, scope, why)
REGISTRY = {
    # Harness books (sequential entry-at-exit) + unspaced
    # shadow in the same report: two bases, delegate rows.
    "experiment_body_stop.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                                "population", _DELEGATE),
    "experiment_bodybreak_confirm.py": (
        _HARNESS_BANKED, _SEQ_AT_EXIT, "population",
        _DELEGATE),
    "experiment_engulf_trigger.py": (
        _HARNESS_BANKED, _SEQ_AT_EXIT, "population",
        _DELEGATE),
    "experiment_marco_sweep.py": (_HARNESS_BANKED,
                                  _SEQ_AT_EXIT, "population",
                                  _DELEGATE),
    "experiment_choch_fvg.py": (_HARNESS_BANKED,
                                _SEQ_AT_EXIT, "population",
                                _DELEGATE),
    "experiment_ote_entry.py": (_HARNESS_BANKED,
                                _SEQ_AT_EXIT, "population",
                                _DELEGATE),
    "experiment_retest_entry.py": (_HARNESS_BANKED,
                                   _SEQ_AT_EXIT, "population",
                                   _DELEGATE),
    "experiment_trendline_claims.py": (
        _HARNESS_BANKED, _SEQ_AT_EXIT, "population",
        _DELEGATE),
    "experiment_divergence.py": (_HARNESS_BANKED,
                                 _SEQ_AT_EXIT, "population",
                                 _DELEGATE),
    "sensitivity_marco_touches.py": (
        _HARNESS_BANKED, _SEQ_AT_EXIT, "population",
        _DELEGATE),
    "experiment_bollinger_trends.py": (
        _HARNESS_FLAT, _SEQ_AT_EXIT, "population", _DELEGATE),
    "experiment_opening_range.py": (
        "flat_002_per_share_not_gold", _SEQ_AT_EXIT,
        "population", _DELEGATE),
    # Harness unspaced only ("book" misnomers included).
    "experiment_candles.py": (_HARNESS_FLAT, _UNSPACED,
                              "population_once_subsets_inherit",
                              _DELEGATE),
    "experiment_imbalance.py": (_HARNESS_FLAT, _UNSPACED,
                                "population", _DELEGATE),
    "experiment_placement.py": (
        _HARNESS_FLAT, "one_per_cluster_dedupe_v1",
        "population", _DELEGATE),
    "experiment_hierarchical_entry.py": (
        _HARNESS_BANKED, _UNSPACED, "population", _DELEGATE),
    "experiment_validation_window.py": (
        _HARNESS_BANKED, _UNSPACED, "population", _DELEGATE),
    "sleeves_heldout.py": (_PRODUCER, _UNSPACED,
                           "population_once_subsets_inherit",
                           _DELEGATE),
    # Producer candidate populations, no respacing.
    "validate_new_playbooks.py": (_PRODUCER, _INHERITED,
                                  "per_playbook", _DELEGATE),
    "validate_qm_d1.py": (_PRODUCER, _UNSPACED,
                          "all_candidates", _DELEGATE),
    "test_fvg_limit_parity.py": (_PRODUCER, _INHERITED,
                                 "per_playbook", _DELEGATE),
    "measure_context_maps.py": (_PRODUCER, _SEQ_AT_EXIT,
                                "population_once_subsets_inherit",
                                _DELEGATE),
    "anchor_autopsy.py": (_PRODUCER, _SEQ_AT_EXIT,
                          "population_once_subsets_inherit",
                          _DELEGATE),
    "experiment_salvage.py": (_PRODUCER, _SEQ_AT_EXIT,
                              "population", _DELEGATE),
    "experiment_costgate.py": (_PRODUCER, _SEQ_AT_EXIT,
                               "population", _DELEGATE),
    "experiment_trapsalvage.py": (_PRODUCER,
                                  _SEQ_AT_EXIT, "population",
                                  _DELEGATE),
    "experiment_trapwalkforward.py": (
        _PRODUCER, _SEQ_AT_EXIT, "population",
        _DELEGATE),
    "run_confluence_book.py": (_PRODUCER, _SEQ_AT_EXIT,
                               "population", _DELEGATE),
    "risk_calibration.py": (_PRODUCER, _SEQ_AT_EXIT,
                            "population", _DELEGATE),
    "walkforward.py": (_PRODUCER, _SEQ_AT_EXIT,
                       "per_playbook", _DELEGATE),
    # Other cost / gross / measured.
    "experiment_mtf_turtle_soup.py": (
        "gross_minus_flat_002R_per_trade", _UNSPACED,
        "population", _DELEGATE),
    "experiment_v_reversal.py": (
        "gross_minus_flat_002R_per_trade", _UNSPACED,
        "population", _DELEGATE),
    "score_hot_scalp_replay.py": (
        "candidate_reported_spread_half_adjusted_missing_"
        "defaults_zero", _UNSPACED, "all_candidates",
        _DELEGATE),
    "risk_sizing_sim.py": (
        "hardcoded_flat_assumed_unbound_not_per_bar_"
        "measured", _UNSPACED, "population",
        "population line only; sizing rows are bootstrap "
        "equity sims, not trade rows"),
    "measure_evidence.py": (
        "gross_no_spread_charged", _UNSPACED, "population",
        "forward-touch diagnostic, not trade R; assumed "
        "spread only constructs bid/ask"),
    # Journal / paper / engine actuals.
    "backtest_full_engine.py": (
        "quoted_spread_not_charged_mid_fill", _ENGINE,
        "population", _JOURNAL_WHY),
    "backtest_mt5_full.py": (_JOURNAL, _ENGINE,
                             "population", _JOURNAL_WHY),
    "funnel_seam_replay.py": (_JOURNAL, _ENGINE,
                              "per_playbook", _JOURNAL_WHY),
    "paper_rehearsal.py": (
        "paper_executor_cost_basis_unproven_in_row",
        _ENGINE, "population", _JOURNAL_WHY),
    "paper_report.py": (_JOURNAL, _ENGINE, "per_playbook",
                        _JOURNAL_WHY),
    "paper_mtf12_shadow.py": (_HARNESS_FLAT, _SEQ_AT_EXIT,
                              "population", _DELEGATE),
    "validate_candle_confirm.py": (
        _HARNESS_FLAT, _SEQ_AT_EXIT,
        "population_once_subsets_inherit", _DELEGATE),
    # Not trade-performance summaries (named, not stamped).
    "family_binding_probe.py": (
        _JOURNAL, _ENGINE, "population",
        "binding/funnel counts only, no trade rows"),
    "store_trigger_replay.py": (
        _JOURNAL, _ENGINE, "population",
        "armed/fires/orders only, no trade rows"),
    "vertical_slice.py": (
        _JOURNAL, _ENGINE, "population",
        "single simulated outcome, not summary rows"),
    "fx_pairs_replay.py": (
        "measured_median_spread_per_symbol", _UNSPACED,
        "population_once_subsets_inherit",
        "delegate measure_export rows: raw/framework "
        "unspaced plus nonoverlap sequential entry-after-"
        "exit; measured median spread per symbol"),
    "backtest.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                    "population", _DELEGATE),
    "backtest2.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                     "population", _DELEGATE),
    "backtest3.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                     "population", _DELEGATE),
    "backtest35.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                      "population", _DELEGATE),
    "backtest4.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                     "population", _DELEGATE),
    "backtest5.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                     "population", _DELEGATE),
    "backtest_aoc.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                        "population", _DELEGATE),
    "experiment_min_rr.py": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                             "population", _DELEGATE),
    "experiment_failure_modes.py": (
        _JOURNAL, _ENGINE, "population",
        "loser classification counts only, no trade rows"),
}

# Second bases in the same report (shadow/unspaced rows
# beside the sequential book, anchor rows beside the
# breakout book): naming only the book would mislabel
# these rows, so they are named here too.
SECONDARY = {
    name: (_HARNESS_BANKED, _UNSPACED,
           "population_once_subsets_inherit")
    for name in (
        "experiment_body_stop.py",
        "experiment_bodybreak_confirm.py",
        "experiment_engulf_trigger.py",
        "experiment_marco_sweep.py",
        "experiment_choch_fvg.py",
        "experiment_ote_entry.py",
        "experiment_retest_entry.py",
        "experiment_trendline_claims.py",
        "experiment_divergence.py",
        "sensitivity_marco_touches.py",
        "experiment_bollinger_trends.py",
        "backtest.py", "backtest2.py", "backtest3.py",
        "backtest35.py", "backtest4.py", "backtest5.py",
        "backtest_aoc.py", "experiment_min_rr.py")
}
SECONDARY["fx_pairs_replay.py"] = (
    "measured_median_spread_per_symbol",
    "sequential_exit_bar_v1", "per_subset_bucket")
