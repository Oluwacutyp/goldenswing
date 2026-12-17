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

_READER_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
               "M3", "M1")
_MAX_DEPTH = 32
_MAX_ITEMS = 10_000


def _stored_str(value):
    if not isinstance(value, str):
        return None
    try:
        return str.__str__(value)
    except Exception:  # noqa: BLE001
        return None


def _plain(value, _seen=None, _depth=0):
    """JSON-safe plain data, verbatim where possible.

    ChartRead / SetupValidity objects become their to_dict();
    tuples become lists; non-finite floats become None (JSON has
    no NaN/Infinity — the journal must stay parseable); anything
    else unrecognized becomes its string, named rather than
    dropped.  Stored values only (lying subclasses), duplicate
    canonical keys first-wins, depth/breadth capped — a deeply
    nested journal payload crashed the recorder outright.
    """
    if value is None or type(value) is bool:
        return value
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int):
        try:
            number = int.__int__(value)
        except Exception:  # noqa: BLE001
            return None
        return number if abs(number) <= 10 ** 18 else None
    if isinstance(value, str):
        stored = _stored_str(value)
        return stored[:10_000] if stored is not None else None
    if isinstance(value, float):
        try:
            number = float.__float__(value)
        except Exception:  # noqa: BLE001
            return None
        return number if math.isfinite(number) else None
    if _depth > _MAX_DEPTH:
        return None
    _seen = _seen if _seen is not None else set()
    if id(value) in _seen:
        return None  # a cycle is absent data, never a hang
    _seen = _seen | {id(value)}
    if isinstance(value, dict):
        out = {}
        try:
            items = list(dict.items(value))[:_MAX_ITEMS]
        except Exception:  # noqa: BLE001
            return {}
        for key, val in items:
            stored_key = _stored_str(key)
            name = stored_key if stored_key is not None \
                else _clean_key(key)
            if name is not None and name not in out:
                out[name] = _plain(val, _seen, _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        try:
            seq = list.__iter__(value) if isinstance(value, list) \
                else tuple.__iter__(value)
            items = list(seq)[:_MAX_ITEMS]
        except Exception:  # noqa: BLE001
            return []
        return [_plain(v, _seen, _depth + 1) for v in items]
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _plain(to_dict(), _seen, _depth + 1)
        except Exception:  # noqa: BLE001 — a broken to_dict is
            # named absence, never a journal crash
            return None
    # numpy / Decimal scalars: a real number stays a number.
    if (type(value).__module__ or "") in ("numpy", "decimal"):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None
    try:
        text = str(value)
    except Exception:  # noqa: BLE001
        return None
    return "".join(c if 32 <= ord(c) < 127 else " "
                   for c in text)[:500]


def _clean_key(key):
    if type(key) is int and abs(key) <= 10 ** 18:
        return str(key)
    return None


def _snapshot(value) -> dict:
    if not isinstance(value, dict):
        return {}
    out = {}
    try:
        items = list(dict.items(value))
    except Exception:  # noqa: BLE001
        return {}
    for key, val in items:
        if type(key) is str and key not in out:
            out[key] = val
    return out


def reader_journal_block(reader_data) -> dict:
    """One reader measurement as a journal block.

    ``reader_data`` is the ``_reader_measure`` shape
    ({chart_reads, tf_agreement, confluence, validity,
    entry_source, inputs}).  A TF whose read is None stays None
    in chart_reads — absent named per TF, never dropped, so the
    record distinguishes "read flat" from "not readable".
    """
    reader_data = _snapshot(reader_data)
    if not reader_data:
        return reader_absent_block("no reader measurement")
    chart_reads = _snapshot(reader_data.get("chart_reads"))
    return {
        "status": "measured",
        "inputs": _plain(reader_data.get("inputs") or {}),
        # Canonical TF keys only, first wins: a duplicate lying
        # or homoglyph TF key cannot overwrite the honest read.
        "chart_reads": {
            tf: (_plain(read) if read is not None else None)
            for tf, read in chart_reads.items()
            if tf in _READER_TFS},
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
    stored = _stored_str(reason)
    text = stored if stored is not None else ""
    text = "".join(c if 32 <= ord(c) < 127 else " "
                   for c in text)[:500].strip()
    return {"status": "absent", "reason": text or "absent"}
