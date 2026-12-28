"""Audited basis registry for row-emitting scripts whose
rows are built in delegated modules / journals.

Every entry names the true spread basis and overlap
spacing (closed vocabularies in spread_naming /
overlap_semantics) plus why the basis lives here rather
than at the row builder. Registry scripts stamp their
emitted rows at their emission boundary through the
helpers below (stamp_registry_row(s) /
stamp_result_basis / basis_line, secondary=True for
second-basis rows). Legacy rows from before stamping are
unnamed: re-run, never relabel. A script that gains
in-script basis stamps of its own must leave this
registry (test_delegate_journal_stamp enforces both
directions structurally, by AST call site).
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
_DELEGATE = "rows built in delegated module; stamped at emission"
_JOURNAL_WHY = "journal/engine actuals; stamped at emission"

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
    "experiment_choch_fvg.py": (_HARNESS_FLAT,
                                _SEQ_AT_EXIT, "population",
                                _DELEGATE),
    "experiment_ote_entry.py": (_HARNESS_FLAT,
                                _SEQ_AT_EXIT, "population",
                                _DELEGATE),
    "experiment_retest_entry.py": (_HARNESS_FLAT,
                                   _SEQ_AT_EXIT, "population",
                                   _DELEGATE),
    "experiment_trendline_claims.py": (
        _HARNESS_BANKED, _SEQ_AT_EXIT, "population",
        _DELEGATE),
    "experiment_divergence.py": (_HARNESS_BANKED,
                                 _SEQ_AT_EXIT, "population",
                                 _DELEGATE),
    "sensitivity_marco_touches.py": (
        _HARNESS_FLAT, _SEQ_AT_EXIT, "population",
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
                                "per_playbook",
                                _DELEGATE),
    "anchor_autopsy.py": (_PRODUCER, _SEQ_AT_EXIT,
                          "population_once_subsets_inherit",
                          _DELEGATE),
    "experiment_salvage.py": (_PRODUCER, _SEQ_AT_EXIT,
                              "per_playbook", _DELEGATE),
    "experiment_costgate.py": (_PRODUCER, _SEQ_AT_EXIT,
                               "per_playbook", _DELEGATE),
    "experiment_trapsalvage.py": (_PRODUCER,
                                  _SEQ_AT_EXIT, "population",
                                  _DELEGATE),
    "experiment_trapwalkforward.py": (
        _PRODUCER, _SEQ_AT_EXIT, "per_subset_bucket",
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
        "gross_no_spread_charged", _UNSPACED,
        "population_once_subsets_inherit",
        "simulate_setup fills at entry, r_net is gross "
        "R-multiple, no spread charged; every evaluated "
        "setup simulated independently, unspaced"),
    "fx_pairs_replay.py": (
        "measured_median_spread_per_symbol", _UNSPACED,
        "population_once_subsets_inherit",
        "delegate measure_export rows: raw/framework "
        "unspaced plus nonoverlap sequential entry-after-"
        "exit; measured median spread per symbol"),
    "backtest.py": (_HARNESS_FLAT, _SEQ_AT_EXIT,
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
    "refusal_split_replay.py": (
        _JOURNAL, _ENGINE, "population",
        "seam-verdict counts/alerts/exemplars only, no "
        "trade rows; count maps unstamped per-row "
        "(uniform counts policy), document + alert + "
        "exemplar rows stamped"),
    "replay_hot_scalp.py": (
        _JOURNAL, _ENGINE, "population",
        "live-path journal records stamped at JSONL "
        "emission; shadow events under shadow_events"),
    "gate_evaluation.py": (
        "measured_per_bar_spread_charged_once", _UNSPACED,
        "population",
        "forecast gate verdict is exact-schema and "
        "never stamped inside (stamp would block a "
        "genuine PASS); sha256 sidecar binds per-"
        "measured-subdict basis, friction cell carries "
        "its own spread_source"),
    "fit_bundle_readiness.py": (
        _JOURNAL, _ENGINE, "population",
        "fit-bundle readiness checklist only, no trade "
        "rows; pieces named present/missing/blocked, "
        "promotes nothing"),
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
        "experiment_trendline_claims.py",
        "experiment_divergence.py",
        "experiment_bollinger_trends.py",
        "backtest.py", "backtest2.py", "backtest3.py",
        "backtest35.py", "backtest4.py", "backtest5.py",
        "backtest_aoc.py", "experiment_min_rr.py")
}
for _flat_shadow in ("experiment_retest_entry.py",
                     "experiment_choch_fvg.py",
                     "experiment_ote_entry.py",
                     "sensitivity_marco_touches.py",
                     "backtest.py"):
    SECONDARY[_flat_shadow] = (
        _HARNESS_FLAT, _UNSPACED,
        "population_once_subsets_inherit")
SECONDARY["fx_pairs_replay.py"] = (
    "measured_median_spread_per_symbol",
    "sequential_exit_bar_v1", "per_subset_bucket")


# Additional named populations in the same report whose
# basis differs from primary/secondary (anchor books beside
# flat sleeves, zero-cost books, cut profiles, respaced
# halves, context buckets). Stamping only primary/secondary
# would mislabel these rows, so each is named and stamped
# with basis="<key>".
_HALVES = "per_subset_bucket"
EXTRA = {
    "experiment_marco_sweep.py": {
        "modes_bc_book": (_HARNESS_FLAT, _SEQ_AT_EXIT,
                          "population"),
        "modes_bc_shadow": (_HARNESS_FLAT, _UNSPACED,
                            "population_once_subsets_"
                            "inherit"),
        "halves": (_HARNESS_BANKED, _SEQ_AT_EXIT, _HALVES),
        "halves_bc": (_HARNESS_FLAT, _SEQ_AT_EXIT, _HALVES),
    },
    "experiment_choch_fvg.py": {
        "anchor_book": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                        "population"),
        "anchor_shadow": (_HARNESS_BANKED, _UNSPACED,
                          "population_once_subsets_"
                          "inherit"),
        "halves": (_HARNESS_FLAT, _SEQ_AT_EXIT, _HALVES),
        "choch_slice": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                        _HALVES),
    },
    "experiment_ote_entry.py": {
        "anchor_book": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                        "population"),
        "anchor_shadow": (_HARNESS_BANKED, _UNSPACED,
                          "population_once_subsets_"
                          "inherit"),
        "halves": (_HARNESS_FLAT, _SEQ_AT_EXIT, _HALVES),
        "anchor_halves": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                          _HALVES),
    },
    "backtest5.py": {
        "zero_cost_book": ("gross_no_spread_charged",
                           _SEQ_AT_EXIT, "population"),
    },
    "experiment_opening_range.py": {
        "variant_shadow": ("flat_002_per_share_not_gold",
                           _UNSPACED, _HALVES),
    },
    "experiment_salvage.py": {
        "cut_profile": (_PRODUCER, _UNSPACED, _HALVES),
    },
    "experiment_costgate.py": {
        "cut_profile": (_PRODUCER, _UNSPACED, _HALVES),
    },
    "walkforward.py": {
        "in_sample": (_PRODUCER, _UNSPACED, _HALVES),
        "aggregate_oos": (_PRODUCER, _SEQ_AT_EXIT,
                          "population"),
    },
    "experiment_divergence.py": {
        "context_buckets": (_HARNESS_BANKED, _UNSPACED,
                            "population_once_subsets_"
                            "inherit"),
    },
    "experiment_retest_entry.py": {
        "halves": (_HARNESS_FLAT, _SEQ_AT_EXIT, _HALVES),
        "legacy_reference": (_HARNESS_BANKED, _SEQ_AT_EXIT,
                             "population"),
    },
    "run_confluence_book.py": {
        "shadow_books": (_PRODUCER, _SEQ_AT_EXIT,
                         "per_playbook"),
        "shadow_candidates": (_PRODUCER, _UNSPACED,
                              "per_subset_bucket"),
    },
    "measure_evidence.py": {
        "subsets": ("gross_no_spread_charged", _UNSPACED,
                    "population_once_subsets_inherit"),
    },
    "score_hot_scalp_replay.py": {
        "per_strategy": (
            "candidate_reported_spread_half_adjusted_"
            "missing_defaults_zero", _UNSPACED,
            "per_subset_bucket"),
    },
    "store_trigger_replay.py": {
    },
    "measure_context_maps.py": {
        # Cells are subsets of a per-playbook greedy book,
        # not a population-once book: scope inherits the
        # per-playbook comparable group (breaker NOT CLEAR).
        "map_cells": (_PRODUCER, _SEQ_AT_EXIT,
                      "per_playbook"),
    },
    "backtest_full_engine.py": {
        "per_playbook": (
            "quoted_spread_not_charged_mid_fill", _ENGINE,
            "per_playbook"),
        "subsets": (
            "quoted_spread_not_charged_mid_fill", _ENGINE,
            "population_once_subsets_inherit"),
    },
    "backtest_mt5_full.py": {
        "per_playbook": (_JOURNAL, _ENGINE, "per_playbook"),
        "subsets": (_JOURNAL, _ENGINE,
                    "population_once_subsets_inherit"),
    },
    "replay_hot_scalp.py": {
        "shadow_events": (_PRODUCER, _UNSPACED,
                          "all_candidates"),
    },
    "experiment_trendline_claims.py": {
        "context_rows": (_HARNESS_BANKED, _UNSPACED,
                         "population_once_subsets_"
                         "inherit"),
        "halves": (_HARNESS_BANKED, _SEQ_AT_EXIT, _HALVES),
    },
}
# Respacing halves beside the book (build_book per half):
# same spread as the book, per-subset scope.
for _halves_script, _halves_source in (
        ("experiment_body_stop.py", _HARNESS_BANKED),
        ("experiment_bodybreak_confirm.py", _HARNESS_BANKED),
        ("experiment_engulf_trigger.py", _HARNESS_BANKED),
        ("experiment_bollinger_trends.py", _HARNESS_FLAT),
        ("experiment_min_rr.py", _HARNESS_BANKED),
        ("backtest2.py", _HARNESS_BANKED)):
    EXTRA.setdefault(_halves_script, {})["halves"] = (
        _halves_source, _SEQ_AT_EXIT, _HALVES)



# Nested rows inside stamped JSON results: an extracted
# nested row must name its own basis, not borrow the
# top-level row_basis of the document it was cut from.
# script -> ((path, selector, mode, optional), ...)
# path segments are dict keys, "*" expands dict values;
# mode "rows" stamps each row in a list/dict-of-rows (or
# each "*"-expanded dict), "self" stamps the dict itself,
# "result" stamps row_basis[/secondary/extra] keys on a
# container carrying more than one basis inside it.
# selector is "primary"/"secondary"/an EXTRA name, or
# "result" for result-mode containers. Optional paths are
# populations a refused/thin run legitimately lacks;
# a required path missing is structure drift: refuse.
_NESTED_BACKTEST = (
    (("trades",), "primary", "self", False),
    (("per_playbook",), "per_playbook", "rows", False),
    (("regime_breakdown",), "subsets", "rows", False),
    (("tp_hit_rates",), "subsets", "rows", False),
)
NESTED = {
    "fx_pairs_replay.py": (
        (("symbols", "*"), "result", "result_rows", False),
        (("symbols", "*", "by_kind_raw"),
         "primary", "rows", True),
        (("symbols", "*", "framework"),
         "primary", "rows", True),
        (("symbols", "*", "framework_confirm_struct"),
         "primary", "rows", True),
        (("symbols", "*", "nonoverlap"),
         "secondary", "rows", True),
        (("symbols", "*", "validation"),
         "primary", "rows_nonrow", True),
    ),
    # store_trigger_replay rows are count-only
    # (armed/fires/orders, no trade rows): count maps are
    # not stamped per-row anywhere (uniform count policy);
    # the document basis names their source.
    "measure_evidence.py": (
        (("rows",), "primary", "rows_measured_status",
         False),
        (("per_direction",), "subsets",
         "rows_measured_count", False),
        (("per_category", "*", "*"),
         "subsets", "self_resolved", False),
    ),
    "score_hot_scalp_replay.py": (
        (("totals",), "primary", "self_resolved", False),
        (("per_strategy",), "per_strategy",
         "rows_resolved", False),
    ),
    "funnel_seam_replay.py": (
        (("close_r_by_playbook",), "primary", "rows", False),
    ),
    "backtest_full_engine.py": _NESTED_BACKTEST,
    "backtest_mt5_full.py": _NESTED_BACKTEST,
}

# Top-level keys that are counts/metadata, not row
# populations: stamp_nested_basis refuses any other
# row-shaped top-level container (list-of-dicts or
# dict-of-dicts) as an unknown population instead of
# passing it through unstamped. Count maps are never
# stamped per-row (uniform counts policy); the document
# row_basis names their source.
NONROW_KEYS = {
    "fx_pairs_replay.py": {"manifest_kind"},
    "measure_evidence.py": {"samples", "assumptions"},
    "score_hot_scalp_replay.py": {"duplicates", "method"},
    "funnel_seam_replay.py": {
        "window", "fires_total", "fires_while_holding",
        "fires_at_max_positions", "fires_with_pending",
        "terminal_counts", "terminal_by_playbook",
        "signal_decisions",
        "signal_decisions_by_playbook",
        "evaluation_outcomes", "judgment_decisions",
        "judgment_gate_codes", "abstain_reasons",
        "abstain_by_playbook",
        "judgment_take_by_playbook",
        "orders_by_playbook", "opens_by_playbook",
        "opens_total", "closes_by_playbook",
        "armed_setups_by_playbook", "holding_hist_steps",
        "pending_hist_steps", "note_buckets", "stats",
        "lifecycle_stats", "broker_fills",
        "broker_closes", "alerts_sent",
        "journal_records", "warmup"},
    "backtest_full_engine.py": {
        "window", "run_stats", "blocked_stats",
        "signals", "management", "pendings",
        "golden_swing", "journal_counts", "broker_end",
        "config"},
    "backtest_mt5_full.py": {
        "window", "run_stats", "blocked_stats",
        "signals", "management", "pendings",
        "golden_swing", "journal_counts", "broker_end",
        "config"},
    "gate_evaluation.py": {
        "system", "gate_set_version", "live_allowed",
        "status", "blockers", "look_ahead_guard",
        "rows", "split", "as_of"},
}
COUNTS_ONLY = {
    "family_binding_probe.py", "store_trigger_replay.py",
    "experiment_failure_modes.py",
    "refusal_split_replay.py",
    "fit_bundle_readiness.py",
}

# --- Row stamping -------------------------------------------------
# Registry scripts stamp their emitted rows at their own
# emission boundary through these helpers: dict rows via
# stamp_registry_row(s), whole-result dicts via
# stamp_result_basis (row_basis / row_basis_secondary),
# formatted-text summaries via basis_line printed with the
# summary. Secondary rows (shadow/unspaced beside the book)
# stamp with secondary=True so they never inherit the
# book's basis. Junk script/row, unknown secondary, and
# conflicting existing basis refuse by name (legacy rows
# re-run, never relabel). Charge/populations unchanged:
# stamping only adds basis fields.
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg

_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_spread_naming_registry",
    _Path_reg(__file__).with_name("spread_naming.py"))
_sn_reg = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_sn_reg)


def _entry(script, secondary, basis=None):
    if type(script) is not str or script not in REGISTRY:
        raise ValueError(
            f"unknown registry script {script!r}: refusing "
            "to stamp rows with an unaudited basis")
    if type(secondary) is not bool:
        raise ValueError(
            f"secondary must be a plain bool, got "
            f"{secondary!r}: refusing to guess which "
            "basis the row carries")
    if basis is not None:
        if type(basis) is not str or secondary:
            raise ValueError(
                f"basis must be a plain str naming one "
                f"population, got {basis!r} with "
                f"secondary={secondary!r}: refusing to "
                "guess which basis the row carries")
        if basis == "primary":
            source, rule, scope, _why = REGISTRY[script]
            return source, rule, scope
        if basis == "secondary":
            secondary = True
        elif basis in EXTRA.get(script, {}):
            return EXTRA[script][basis]
        else:
            raise ValueError(
                f"{script} has no audited basis {basis!r}: "
                "refusing to stamp rows under it")
    if secondary:
        if script not in SECONDARY:
            raise ValueError(
                f"{script} has no audited secondary basis: "
                "refusing to stamp secondary rows")
        return SECONDARY[script]
    source, rule, scope, _why = REGISTRY[script]
    return source, rule, scope


def registry_fields(script, secondary=False, charged=(),
                    basis=None):
    """Basis fields for a registry script's rows."""
    source, rule, scope = _entry(script, secondary, basis)
    return _sn_reg.basis_named_row(
        {}, source, overlap=(rule, scope), charged=charged)


def stamp_registry_row(script, row, secondary=False,
                       charged=(), basis=None):
    """Copy of one emitted row with its registered basis."""
    source, rule, scope = _entry(script, secondary, basis)
    return _sn_reg.basis_named_row(
        row, source, overlap=(rule, scope), charged=charged)


def stamp_registry_rows(script, rows, secondary=False,
                        charged=(), basis=None):
    """Stamp every row in a plain list/tuple of dicts."""
    if type(rows) not in (list, tuple):
        raise ValueError(
            "rows is not a plain list/tuple: refusing to "
            "stamp an unproven row population")
    return [stamp_registry_row(script, row,
                               secondary=secondary,
                               charged=charged, basis=basis)
            for row in rows]


def stamp_result_basis(script, result, charged=()):
    """Copy of a whole-result dict naming the basis of the
    rows it carries: row_basis, plus row_basis_secondary
    when the report also carries second-basis rows. A
    conflicting existing basis refuses (never relabel)."""
    if type(result) is not dict:
        raise ValueError(
            "result is not a plain dict: refusing to name "
            "its row basis")
    out = dict(result)
    if script not in SECONDARY and \
            "row_basis_secondary" in result:
        raise ValueError(
            f"{script} has no audited secondary basis but "
            "the result already names row_basis_secondary: "
            "refusing to carry a stale basis")
    if not EXTRA.get(script) and \
            "row_basis_extra" in result:
        raise ValueError(
            f"{script} has no audited extra bases but "
            "the result already names row_basis_extra: "
            "refusing to carry a stale basis")
    pairs = [("row_basis", False)]
    if script in SECONDARY:
        pairs.append(("row_basis_secondary", True))
    for key, secondary in pairs:
        fields = registry_fields(
            script, secondary=secondary, charged=charged)
        if key in out and out[key] != fields:
            raise ValueError(
                f"result already names {key}={out[key]!r}, "
                "not the registered basis: refusing to "
                "relabel")
        out[key] = fields
    if EXTRA.get(script):
        extra = {name: registry_fields(
                     script, charged=charged, basis=name)
                 for name in sorted(EXTRA[script])}
        if "row_basis_extra" in out and \
                out["row_basis_extra"] != extra:
            raise ValueError(
                "result already names row_basis_extra="
                f"{out['row_basis_extra']!r}, not the "
                "registered bases: refusing to relabel")
        out["row_basis_extra"] = extra
    return out


def basis_line(script, secondary=False, charged=(),
               basis=None, label=None):
    """One-line basis stamp for formatted-text summaries,
    printed with the summary it names. label names the
    population the line covers (book/shadow/anchor/...)."""
    fields = registry_fields(
        script, secondary=secondary, charged=charged,
        basis=basis)
    if label is not None:
        import re as _re
        if type(label) is not str or not _re.fullmatch(
                r"[a-z][a-z0-9_]*", label):
            raise ValueError(
                f"basis label must be a plain snake_case "
                f"name, got {label!r}: refusing")
        want = basis or ("secondary" if secondary
                         else "primary")
        if label in ("primary", "secondary") and \
                label != want:
            raise ValueError(
                f"basis label {label!r} would spoof the "
                f"{want} basis: refusing")
    label = label or basis or (
        "secondary" if secondary else "primary")
    label = f"row_basis[{label}]"
    return (
        f"{label} spread_source={fields['spread_source']} "
        f"spread_price={fields['spread_price']} "
        f"overlap_rule={fields['overlap_rule']} "
        f"overlap_scope={fields['overlap_scope']} "
        "overlap_comparable_group="
        f"{fields['overlap_comparable_group']}")


def stamp_nested_basis(script, result, charged=()):
    """Copy of a whole-result dict with every declared
    nested row stamped per-row (NESTED spec) plus the
    top-level row_basis stamp. Input never mutated.
    Junk structure, a missing required population, an
    unaudited selector, or a conflicting existing basis
    on any nested row refuses by name: extracted rows
    are never relabelled and never borrow a basis."""
    if type(script) is not str or script not in NESTED:
        raise ValueError(
            f"{script!r} has no audited nested-row spec: "
            "refusing to guess which nested rows carry "
            "which basis")
    if type(result) is not dict:
        raise ValueError(
            "result is not a plain dict: refusing to "
            "stamp its nested rows")

    stamped_any = []

    def stamp_one(node, selector, mode, path):
        if mode in ("result", "result_rows"):
            if selector != "result":
                raise ValueError(
                    f"nested spec {path} result mode with "
                    f"selector {selector!r}: refusing")
            if mode == "result_rows" and not (
                    type(node) is dict and any(
                        type(node.get(k)) in (dict, list)
                        and len(node[k]) > 0 for k in (
                            "by_kind_raw", "framework",
                            "framework_confirm_struct",
                            "nonoverlap"))):
                # Refused/thin container carries no rows:
                # stamping row_basis would overclaim.
                return dict(node)
            stamped_any.append(1)
            return stamp_result_basis(
                script, node, charged=charged)
        if selector == "result":
            raise ValueError(
                f"nested spec {path} selector 'result' "
                f"with mode {mode!r}: refusing")
        if mode == "self":
            stamped_any.append(1)
            return stamp_registry_row(
                script, node, charged=charged,
                basis=selector)
        if mode in ("self_resolved", "rows_resolved",
                    "rows_measured_status", "rows_nonrow",
                    "self_nonrow", "rows_measured_count"):
            # Dilution guard: a row the basis does not
            # describe (non-measured evidence, invalid-
            # only score bucket, frame-validation cell)
            # is named basis-inapplicable, never dressed
            # in the population basis.
            def one(row):
                if type(row) is not dict:
                    raise ValueError(
                        f"nested row {path} is not a "
                        "plain dict: refusing")
                if mode in ("rows_nonrow", "self_nonrow"):
                    applies = False
                elif mode == "rows_measured_status":
                    applies = row.get("status") == "measured"
                    if type(row.get("status")) is not str:
                        raise ValueError(
                            f"nested row {path} status "
                            "junk: refusing to guess "
                            "whether the basis applies")
                elif mode == "rows_measured_count":
                    measured = row.get("measured")
                    if type(measured) is not int or \
                            measured < 0:
                        raise ValueError(
                            f"nested row {path} measured "
                            "junk: refusing")
                    applies = measured > 0
                else:
                    resolved = row.get("resolved")
                    if type(resolved) is not int or \
                            resolved < 0:
                        raise ValueError(
                            f"nested row {path} resolved "
                            "junk: refusing to guess "
                            "whether the basis applies")
                    applies = resolved > 0
                if applies:
                    stamped_any.append(1)
                    return stamp_registry_row(
                        script, row, charged=charged,
                        basis=selector)
                if "row_basis" in row or (
                        "spread_source" in row and mode
                        not in ("rows_nonrow",
                                "self_nonrow")):
                    raise ValueError(
                        f"nested row {path} already "
                        "names a basis but the basis "
                        "does not apply: refusing to "
                        "relabel")
                out = dict(row)
                out["row_basis_applies"] = False
                return out
            if mode in ("self_resolved", "self_nonrow"):
                return one(node)
            if type(node) is list:
                return [one(r) for r in node]
            if type(node) is dict:
                return {k: one(v)
                        for k, v in node.items()}
            raise ValueError(
                f"nested population {path} is "
                f"{type(node).__name__}, not rows: "
                "refusing")
        if mode != "rows":
            raise ValueError(
                f"nested spec {path} mode {mode!r}: "
                "refusing")
        if type(node) is list:
            if node:
                stamped_any.append(1)
            return stamp_registry_rows(
                script, node, charged=charged,
                basis=selector)
        if type(node) is dict:
            if node:
                stamped_any.append(1)
            return {k: stamp_registry_row(
                        script, v, charged=charged,
                        basis=selector)
                    for k, v in node.items()}
        raise ValueError(
            f"nested population {path} is "
            f"{type(node).__name__}, not rows: refusing "
            "to stamp an unproven population")

    def walk(node, path, selector, mode, optional, trail):
        if not path:
            return stamp_one(node, selector, mode, trail)
        seg, rest = path[0], path[1:]
        if seg == "*":
            if type(node) is not dict:
                raise ValueError(
                    f"nested path {trail} expands a "
                    f"{type(node).__name__}, not a dict: "
                    "refusing")
            if not rest:
                # Each expanded dict is itself a row.
                return {k: stamp_one(
                            v, selector,
                            "self" if mode == "rows"
                            else mode, trail + ("*",))
                        for k, v in node.items()}
            return {k: walk(v, rest, selector, mode,
                            optional, trail + ("*",))
                    for k, v in node.items()}
        if type(node) is not dict:
            raise ValueError(
                f"nested path {trail} walks into a "
                f"{type(node).__name__}, not a dict: "
                "refusing")
        if seg not in node:
            if optional:
                return dict(node)
            raise ValueError(
                f"nested population {trail + (seg,)} "
                "missing: structure drifted from the "
                "audited spec, refusing to stamp")
        out = dict(node)
        out[seg] = walk(node[seg], rest, selector, mode,
                        optional, trail + (seg,))
        return out

    declared = {path[0] for path, _s, _m, _o
                in NESTED[script]}
    allowed = declared | NONROW_KEYS.get(script, set()) | {
        "row_basis", "row_basis_secondary",
        "row_basis_extra"}
    for key, value in result.items():
        if key in allowed:
            continue
        raise ValueError(
            f"unknown nested population {key!r} in "
            f"{script} result: refusing to pass it "
            "through unstamped (declare it in the "
            "nested spec or NONROW_KEYS)")
    # Recursive: fx symbol containers carry only declared
    # populations + named metadata; a new R population
    # nested under a symbol refuses, never passes
    # through under the stamped document.
    if script == "fx_pairs_replay.py":
        _sym_keys = {
            "symbol", "refused", "spread_price",
            "validation", "triggers", "span",
            "by_kind_raw", "framework",
            "framework_confirm_struct", "nonoverlap",
            "row_basis", "row_basis_secondary",
            "row_basis_extra"}
        _symbols = result.get("symbols")
        if type(_symbols) is dict:
            for _sym, _cell in _symbols.items():
                if type(_cell) is dict:
                    _unknown = set(_cell) - _sym_keys
                    if _unknown:
                        raise ValueError(
                            "unknown nested population "
                            f"{sorted(_unknown)!r} under "
                            f"fx symbol {_sym!r}: refusing "
                            "to pass it through unstamped")
    out = result
    for path, selector, mode, optional in NESTED[script]:
        # Validate the selector before touching rows.
        if selector != "result":
            _entry(script, False, selector)
        out = walk(out, path, selector, mode, optional, ())
    if not stamped_any:
        # No rows anywhere (all refused / empty
        # populations): a document row_basis would
        # overclaim rows that do not exist.
        return dict(out)
    return stamp_result_basis(script, out, charged=charged)
