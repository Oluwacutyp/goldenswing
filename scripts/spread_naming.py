"""Flat-spread naming for uniform variant measurement rows.

The variant scripts charge a flat hardcoded $0.24 price
per trade in their own simulate (assumed median live
spread); it is NOT measured per bar from the export and
NOT bound to the export's symbol point/digits. Rows that
named no friction basis read like per-bar measured or
symbol-point-bound pricing, so every stamped row states
spread_price/spread_source. Legacy rows without these
fields are unnamed: re-run, never relabel.

Only uniform own-simulate scripts stamp through here.
Candidate-outcome rows (registry/roster/families/
qmlevels/geometry/invfloor/heldout, and the candidate
rows inside owner_method/paul_setups) carry producer
charges that are not proven uniform here and must not
be dressed in this basis.
"""
from __future__ import annotations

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


def named_row(row, *charged):
    """Copy of a summary row with its spread basis named.

    A row already carrying a conflicting spread basis
    refuses; an identical basis is kept. The input row
    is never mutated."""
    if type(row) is not dict:
        raise ValueError(
            "summary row is not a plain dict: refusing "
            "to label it hardcoded_flat_assumed_unbound")
    fields = flat_spread_fields(*charged)
    for key, value in fields.items():
        if key in row and row[key] != value:
            raise ValueError(
                f"row already names {key}={row[key]!r}, "
                "not the flat basis: refusing to relabel")
    return {**row, **fields}
