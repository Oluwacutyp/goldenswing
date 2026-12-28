"""Flat-spread naming for uniform variant measurement rows.

The variant scripts charge a flat hardcoded $0.24 price
per trade in their own simulate (assumed median live
spread); it is NOT measured per bar from the export and
NOT bound to the export's symbol point/digits. Rows that
named no friction basis read like per-bar measured or
symbol-point-bound pricing, so every stamped row states
spread_price/spread_source. Legacy rows without these
fields are unnamed: re-run, never relabel.

Uniform own-simulate scripts stamp the flat basis
through named_row. Candidate-outcome rows stamp
through candidate_named_row, which proves the basis
per population from the producer precharged stamp
(uniform/mixed/partial/unstamped) and never dresses a
candidate population in the flat basis.
"""
from __future__ import annotations

import importlib.util as _ilu
from pathlib import Path as _Path

_spec = _ilu.spec_from_file_location(
    "_gs_overlap_semantics",
    _Path(__file__).with_name("overlap_semantics.py"))
_overlap = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_overlap)
stamp_overlap = _overlap.stamp_overlap


def _overlap_pair(overlap):
    if type(overlap) not in (tuple, list) \
            or len(overlap) != 2 \
            or type(overlap[0]) is not str \
            or type(overlap[1]) is not str:
        raise ValueError(
            "overlap=(rule, scope) is required: refusing "
            "to name a row whose spacing is unstated")
    return overlap[1], overlap[0]

FLAT_SPREAD_PRICE = 0.24
FLAT_SPREAD_SOURCE = \
    "hardcoded_flat_assumed_unbound_not_per_bar_measured"


def flat_spread_fields(*charged):
    """Row fields naming the flat spread actually charged.

    Every charged value the row's simulate/friction used
    must be passed and must be exactly the named flat
    value (plain int/float only: a lying subclass or a
    bool never labels a row); anything else refuses by
    name instead of printing rows dressed in a basis
    they were not charged."""
    if not charged:
        raise ValueError(
            "no charged spread given: refusing to label "
            "the row hardcoded_flat_assumed_unbound")
    for value in charged:
        if type(value) not in (int, float) \
                or float(value) != FLAT_SPREAD_PRICE:
            raise ValueError(
                "charged spread "
                f"{value!r} is not the named flat "
                f"{FLAT_SPREAD_PRICE}: refusing to label "
                "the row hardcoded_flat_assumed_unbound")
    return {
        "spread_price": FLAT_SPREAD_PRICE,
        "spread_source": FLAT_SPREAD_SOURCE,
    }


def named_row(row, *charged, overlap=None):
    """Copy of a summary row with its spread basis named.

    A row already carrying a conflicting spread basis
    refuses; an identical basis is kept. The input row
    is never mutated."""
    if type(row) is not dict:
        raise ValueError(
            "summary row is not a plain dict: refusing "
            "to label it hardcoded_flat_assumed_unbound")
    scope, rule = _overlap_pair(overlap)
    fields = flat_spread_fields(*charged)
    for key, value in fields.items():
        if key in row and row[key] != value:
            raise ValueError(
                f"row already names {key}={row[key]!r}, "
                "not the flat basis: refusing to relabel")
    return stamp_overlap({**row, **fields}, scope, rule)


# Closed spread-basis vocabulary for rows whose charge is
# NOT the flat 0.24 and NOT proven from producer stamps.
# Value = the single price charged, or None when no single
# price exists (banked-scaled, per-symbol, gross, journal
# unknown): the row states spread_price=None rather than
# dressing a varying/unknown charge as one number.
SPREAD_SOURCES = {
    FLAT_SPREAD_SOURCE: FLAT_SPREAD_PRICE,
    "harness_flat_cost_045_per_oz": 0.45,
    "harness_cost_045_per_oz_v2_banked_scaled_up_to_0675":
        None,
    "flat_cost_024_v2_banked_scaled_up_to_036": None,
    "gross_no_spread_charged": None,
    "gross_minus_flat_002R_per_trade": None,
    "measured_median_spread_per_symbol": None,
    "measured_per_bar_spread_charged_once": None,
    "candidate_reported_spread_half_adjusted_missing_"
    "defaults_zero": None,
    "journal_actuals_spread_basis_unknown": None,
    "quoted_spread_not_charged_mid_fill": None,
    "producer_candidate_charge_not_proven_in_row": None,
    "flat_002_per_share_not_gold": 0.02,
    "paper_executor_cost_basis_unproven_in_row": None,
}


def basis_named_row(row, spread_source, overlap=None,
                    charged=()):
    """Copy of a summary row naming its audited spread
    basis and overlap spacing. Unknown/junk source or
    spacing refuses by name; a conflicting existing basis
    refuses (legacy rows re-run, never relabel). Producer
    populations must use candidate_named_row, which proves
    the charge from stamps instead of asserting it."""
    if type(row) is not dict:
        raise ValueError(
            "summary row is not a plain dict: refusing "
            "to name its spread basis")
    if type(spread_source) is not str \
            or spread_source not in SPREAD_SOURCES:
        raise ValueError(
            f"unknown spread source {spread_source!r}: "
            "refusing to name the row basis")
    scope, rule = _overlap_pair(overlap)
    if spread_source == FLAT_SPREAD_SOURCE:
        # Flat basis is proven, not asserted: charged
        # values must be exactly the named flat price.
        flat_spread_fields(*charged)
    elif charged:
        raise ValueError(
            "charged values given for non-flat basis "
            f"{spread_source!r}: refusing")
    for key in ("spread_precharged_total",
                "overlap_pool_playbooks",
                "overlap_pool_kind"):
        if key in row and row[key] is not None:
            raise ValueError(
                f"row already carries {key}={row[key]!r}: "
                "refusing to dress it in another basis")
    for _bk in ("row_basis", "row_basis_secondary",
                "row_basis_extra", "row_basis_applies"):
        if _bk in row:
            raise ValueError(
                f"row already carries {_bk}="
                f"{row[_bk]!r}: refusing to dress it "
                "in a flat basis beside a document "
                "basis claim")
    if "spacing_basis" in row and row["spacing_basis"] \
            not in (None,):
        raise ValueError(
            "row carries spacing_basis "
            f"{row['spacing_basis']!r}: refusing "
            "contradictory basis stamp")
    fields = {
        "spread_price": SPREAD_SOURCES[spread_source],
        "spread_source": spread_source,
    }
    for key, value in fields.items():
        if key in row and row[key] != value:
            raise ValueError(
                f"row already names {key}={row[key]!r}, "
                "not this basis: refusing to relabel")
    return stamp_overlap({**row, **fields}, scope, rule)


def _plain_finite(value):
    """Plain int/float finite value or None (bool, lying
    subclass, NaN/inf, huge int never prove a charge)."""
    if type(value) is int:
        if abs(value) > 10 ** 18:
            return None
        value = float(value)
    if type(value) is not float:
        return None
    return value if value == value and abs(value) != float("inf") \
        else None


_MISSING = object()


def _read(outcome, name):
    """Snapshot one attribute. Genuinely absent reads
    _MISSING; a property/descriptor that raises (incl.
    AttributeError from inside the getter) is junk, not
    absence — getattr's default would dress it unstamped."""
    try:
        return getattr(outcome, name)
    except AttributeError:
        import inspect
        try:
            inspect.getattr_static(outcome, name)
        except AttributeError:
            return _MISSING
        raise
    # other exceptions propagate to the junk counter


def candidate_spread_fields(outcomes, excluded_nonclean_n=0):
    """Row fields naming a candidate population's producer
    charge, proven per population from the producer stamp.

    Each outcome's precharged_spread_usd is the TOTAL
    friction (USD/oz) its producer already subtracted
    inside r_net (producer-gross lane); it is not a
    per-leg quote and not assumed uniform: QM stamps
    0.24, v2 banked-scaled stamps more, configurable
    producers stamp their configured value, and unstamped
    producers stamp None. This row therefore states what
    the population actually carries:

    - spread_precharged_total: the single stamped total
      only when every outcome is stamped with that exact
      value, coherence is verified for all, and no junk,
      incoherent, open/data_end mark, or excluded
      non-clean outcome is present; otherwise None (a
      mixed, partial, unverified, or dirty population
      never reads uniform — a stamp without a checkable
      gross is a producer claim, not proof).
    - spread_precharged_total_min/max: stamped range.
    - spread_source: uniform / mixed / partial-unstamped
      / unstamped / junk / no-outcomes, with
      _junk_present, _incoherent_present,
      _claim_unverified_present, _open_marks_present,
      _data_end_marks_present,
      _excluded_nonclean_present appended as applicable.
    - counts: stamped / unstamped / junk / incoherent /
      unverified / open / data_end / excluded_nonclean.
      Stamped+unstamped+junk sum to the population;
      incoherent/unverified/open/data_end are subsets.

    Coherence: when r_gross/r_risk_usd are stamped, the
    identity r_net == r_gross - stamp/r_risk_usd must
    hold with stamp error <= 1e-6 USD (tolerance scales
    by risk; stamped producers are exact-float). A
    stamped outcome without a checkable gross/risk pair
    counts unverified. Open/data_end marks are counted
    from exit_reason: their exit spread was never paid,
    so they withhold the uniform total. Attribute reads
    are snapshotted once per outcome over a list copy;
    raising/flipping properties count junk. Legacy rows
    without these fields are unnamed: re-run, never
    relabel.
    """
    if not isinstance(outcomes, (list, tuple)):
        raise ValueError(
            "candidate outcomes must be a list/tuple "
            "snapshot: refusing to name a population that "
            "can change under the row")
    if type(excluded_nonclean_n) is not int \
            or excluded_nonclean_n < 0:
        raise ValueError(
            "excluded_nonclean_n must be a plain "
            "non-negative int: refusing to name the row")
    outcomes = list(outcomes)  # side effects cannot resize
    stamped = []
    unstamped = junk = incoherent = unverified = 0
    open_marks = data_end_marks = 0
    for outcome in outcomes:
        try:
            stamp = _read(outcome, "precharged_spread_usd")
            gross = _read(outcome, "r_gross")
            risk = _read(outcome, "r_risk_usd")
            r_net = _read(outcome, "r_net")
            reason = _read(outcome, "exit_reason")
        except Exception:  # noqa: BLE001 - junk, counted
            junk += 1
            continue
        if type(reason) is str:
            if reason == "open":
                open_marks += 1
            elif reason == "data_end":
                data_end_marks += 1
        if stamp is _MISSING or stamp is None:
            unstamped += 1
            continue
        value = _plain_finite(stamp)
        if value is None or value < 0 or value > 100.0:
            junk += 1
            continue
        stamped.append(value)
        g, rk, rn = (_plain_finite(gross),
                     _plain_finite(risk),
                     _plain_finite(r_net))
        if g is None or rk is None or rn is None or rk <= 0:
            unverified += 1
        elif abs(rn - (g - value / rk)) > 1e-6 / rk + 1e-12:
            incoherent += 1
    total = len(outcomes)
    if total == 0 and not excluded_nonclean_n:
        source = "producer_charge_no_outcomes"
    elif total == 0:
        source = "producer_charge_all_excluded_nonclean"
    elif not stamped and not junk:
        source = "producer_charge_unstamped"
    elif not stamped:
        source = "producer_charge_junk_stamp"
    elif unstamped:
        source = ("producer_precharged_total_stamp_partial"
                  "_unstamped_present")
    elif len(set(stamped)) == 1 and not unverified \
            and not junk and not incoherent \
            and not open_marks and not data_end_marks \
            and not excluded_nonclean_n:
        source = "producer_precharged_total_stamp_uniform"
    elif len(set(stamped)) == 1:
        source = "producer_precharged_total_stamp_single_value"
    else:
        source = "producer_precharged_total_stamp_mixed"
    if junk and stamped:
        source += "_junk_present"
    if incoherent:
        source += "_incoherent_present"
    if unverified:
        source += "_claim_unverified_present"
    if open_marks:
        source += "_open_marks_present"
    if data_end_marks:
        source += "_data_end_marks_present"
    if excluded_nonclean_n:
        source += "_excluded_nonclean_present"
    uniform = (total > 0 and len(stamped) == total
               and len(set(stamped)) == 1
               and not junk and not incoherent
               and not unverified and not open_marks
               and not data_end_marks
               and not excluded_nonclean_n)
    return {
        "spread_precharged_total":
            stamped[0] if uniform else None,
        "spread_source": source,
        "spread_precharged_total_min":
            min(stamped) if stamped else None,
        "spread_precharged_total_max":
            max(stamped) if stamped else None,
        "spread_stamped_n": len(stamped),
        "spread_unstamped_n": unstamped,
        "spread_junk_n": junk,
        "spread_incoherent_n": incoherent,
        "spread_unverified_n": unverified,
        "spread_open_mark_n": open_marks,
        "spread_data_end_mark_n": data_end_marks,
        "spread_excluded_nonclean_n": excluded_nonclean_n,
    }


def candidate_named_row(row, outcomes, overlap=None,
                        pool_playbooks=None):
    """Copy of a candidate summary row with its producer
    charge basis named from the exact outcomes the row
    summarizes. The row's n (when present) must equal
    the outcome population — naming a row from a
    different population than it summarizes refuses.
    A row already carrying a conflicting basis refuses;
    the input row is never mutated. The caller must
    pass the row's own filtered subset (see
    candidate_outcomes_for), never the unfiltered pool.
    """
    if type(row) is not dict:
        raise ValueError(
            "summary row is not a plain dict: refusing "
            "to name its candidate spread basis")
    if not isinstance(outcomes, (list, tuple)):
        raise ValueError(
            "candidate outcomes must be a list/tuple "
            "snapshot: refusing to name the row")
    n = row.get("n", _MISSING)
    if n is not _MISSING and (type(n) is not int
                              or n != len(outcomes)):
        raise ValueError(
            f"row n={n!r} != candidate population "
            f"{len(outcomes)}: refusing to name a row "
            "from a different population")
    fields = candidate_spread_fields(
        outcomes,
        excluded_nonclean_n=getattr(
            outcomes, "excluded_nonclean_n", 0))
    for key, value in fields.items():
        if key in row and row[key] != value:
            raise ValueError(
                f"row already names {key}={row[key]!r}, "
                "not the proven candidate basis: "
                "refusing to relabel")
    scope, rule = _overlap_pair(overlap)
    stamped = stamp_overlap({**row, **fields}, scope, rule)
    if rule == "candidate_pool_producer_spacing_v1":
        # Pool composition is part of the basis: a
        # single-playbook pool and a pooled multi-playbook
        # row never share a comparable group, and pooled
        # rows name every playbook count they summarize.
        if type(pool_playbooks) is not dict:
            raise ValueError(
                "candidate-pool row requires "
                "pool_playbooks={name: count}: refusing "
                "an unsplit pool label")
        counts = {}
        for name, count in pool_playbooks.items():
            if type(name) is not str or not name \
                    or type(count) is not int or count < 0:
                raise ValueError(
                    f"junk pool playbook count "
                    f"{name!r}={count!r}: refusing")
            if count:
                counts[name] = count
        total = sum(counts.values())
        expected = len(outcomes) + fields[
            "spread_excluded_nonclean_n"]
        if total != expected:
            raise ValueError(
                f"pool playbook counts sum {total} != "
                f"summarized population {expected}: "
                "refusing to name a different pool")
        counts = dict(sorted(counts.items()))
        for key, value in (
                ("overlap_pool_playbooks", counts),):
            if key in row and row[key] != value:
                raise ValueError(
                    f"row already names {key}={row[key]!r}, "
                    "not this pool: refusing to relabel")
        single = len(counts) == 1
        stamped["overlap_pool_playbooks"] = counts
        stamped["overlap_pool_playbook_count"] = len(counts)
        stamped["overlap_pool_kind"] = (
            "single_playbook" if single
            else "empty_pool" if not counts
            else "pooled_multi_playbook")
        if not counts:
            stamped["overlap_comparable_group"] = (
                f"{rule}:{scope}:empty_pool")
        if single:
            name = next(iter(counts))
            stamped["overlap_comparable_group"] = (
                f"{rule}:{scope}:single_playbook:{name}")
        elif counts:
            stamped["overlap_comparable_group"] = (
                f"{rule}:{scope}:pooled:"
                + "+".join(counts))
    elif pool_playbooks is not None:
        raise ValueError(
            "pool_playbooks given for non-pool rule "
            f"{rule!r}: refusing contradictory basis")
    return stamped


def _clean_r(value):
    """Mirror the variant scripts' _finite_rs clean set:
    plain/numpy finite numeric R, |R| <= 1e6; bool, str,
    lying subclass, NaN/inf, and None are not clean."""
    if type(value) is int:
        if abs(value) > 10 ** 18:
            return None
        value = float(value)
    elif type(value) is float:
        pass
    elif (type(value).__module__ == "numpy"
            and type(value).__name__ in (
                "float64", "float32", "int64", "int32")):
        value = float(value.item())
    else:
        return None
    if value != value or abs(value) == float("inf") \
            or abs(value) > 1e6:
        return None
    return value


class _CandidateOutcomes(list):
    """Clean-R outcome snapshot carrying how many
    selected outcomes were excluded as non-clean, so
    the row discloses them instead of vanishing them."""
    excluded_nonclean_n = 0


def candidate_outcomes_for(rs, outcomes):
    """Outcomes whose R actually entered the summary row.

    rs and outcomes are parallel snapshots of the row's
    selected population; only clean-R pairs (the summ
    clean set) are returned, so spread counts sum to the
    row's n, and the excluded non-clean count rides
    along for disclosure. Each clean r must equal its
    outcome's current plain r_net — a mutated outcome or
    a same-length wrong rs list refuses instead of
    naming a basis for numbers never proved. A length
    mismatch refuses likewise."""
    if type(rs) not in (list, tuple) \
            or type(outcomes) not in (list, tuple) \
            or len(rs) != len(outcomes):
        raise ValueError(
            "candidate rs/outcomes are not parallel "
            "snapshots: refusing to name the row from a "
            "different population")
    kept = _CandidateOutcomes()
    excluded = 0
    for r, oc in zip(rs, outcomes):
        clean = _clean_r(r)
        if clean is None:
            excluded += 1
            continue
        try:
            current = _plain_finite(_read(oc, "r_net"))
        except Exception:  # noqa: BLE001
            current = None
        if current is None or current != clean:
            raise ValueError(
                "candidate r does not match its outcome "
                "r_net: refusing to name a basis for "
                "numbers never proved")
        kept.append(oc)
    kept.excluded_nonclean_n = excluded
    return kept
