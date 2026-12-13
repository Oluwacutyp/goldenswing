"""Paul-reader measurement -> journal block (record completeness).

The reader's aggregates (tf_agreement / confluence) and per-TF
chart reads already ride the judgment structure when the reader
fed a governing verdict.  What did NOT reach the journal as
structured data: the validity state, the entry-source decision,
and the inputs that decision was made from (first-touch
declaration/validation, session, regime, zone source) — and on
the wait-for-confirmation path, where the reader's decision IS
the refusal, none of the measurement was journaled structured
at all (a log note's prose only).

This module is the one plain-data shape for a reader
measurement on a journal record.  Additive only: it changes no
reader logic and no judgment input — it records what was
measured, verbatim, so a later replay/audit can reconstruct why
judgment (and the entry-source gate) voted as it did.  An absent
reader is a named status with a reason, never an empty dict that
could be mistaken for a measurement.
"""
from __future__ import annotations

import math


def _plain(value, _seen=None):
    """JSON-safe plain data, verbatim where possible.

    ChartRead / SetupValidity objects become their to_dict();
    tuples become lists; non-finite floats become None (JSON has
    no NaN/Infinity — the journal must stay parseable); anything
    else unrecognized becomes its string, named rather than
    dropped.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    _seen = _seen if _seen is not None else set()
    if id(value) in _seen:
        return None  # a cycle is absent data, never a hang
    _seen = _seen | {id(value)}
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _plain(to_dict(), _seen)
        except Exception:  # noqa: BLE001 — a broken to_dict is
            # named absence, never a journal crash
            return None
    if isinstance(value, dict):
        return {str(k): _plain(v, _seen) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v, _seen) for v in value]
    # numpy scalars and friends: a real number stays a number.
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return number if math.isfinite(number) else None


def reader_journal_block(reader_data) -> dict:
    """One reader measurement as a journal block.

    ``reader_data`` is the ``_reader_measure`` shape
    ({chart_reads, tf_agreement, confluence, validity,
    entry_source, inputs}).  A TF whose read is None stays None
    in chart_reads — absent named per TF, never dropped, so the
    record distinguishes "read flat" from "not readable".
    """
    if not isinstance(reader_data, dict) or not reader_data:
        return reader_absent_block("no reader measurement")
    chart_reads = reader_data.get("chart_reads")
    chart_reads = chart_reads if isinstance(chart_reads, dict) else {}
    return {
        "status": "measured",
        "inputs": _plain(reader_data.get("inputs") or {}),
        "chart_reads": {
            str(tf): (_plain(read) if read is not None else None)
            for tf, read in chart_reads.items()},
        "tf_agreement": _plain(reader_data.get("tf_agreement")
                               or {}),
        "confluence": _plain(reader_data.get("confluence") or {}),
        "validity": _plain(reader_data.get("validity") or {}),
        "entry_source": _plain(reader_data.get("entry_source")
                               or {}),
    }


def reader_absent_block(reason: str) -> dict:
    """The named absence: the reader did not measure this
    candidate, and the record says why — reader off, no stack,
    read failure, or a route that never runs the reader (its
    aggregates then come from the market-context snapshot, which
    the judgment structure already names as the source)."""
    return {"status": "absent", "reason": str(reason)}
