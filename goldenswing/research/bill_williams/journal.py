"""Bill Williams — the family's OWN journal stream
(Pass 8, SPEC §6.6).  An append-only JSONL file the
research line owns outright: it is not the live
journal, feeds no census, and nothing on the live
path reads it.  Record types:

- ``bw_read`` — a sparse annotation (alligator state
  change or a fractal confirmation bar), the full
  research read from ``indicators.annotate``;
- ``bw_signal`` — one strategy signal (any ablation
  variant, or the full rule's abstain arm) with its
  paired outcome;
- ``bw_evaluation`` — one snapshot of the family's
  own promotion evaluation over the stream.

Damaged lines are counted on read, never guessed at
(the live journal's discipline, kept here too).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

__all__ = ["append_records", "read_records"]


def _json_default(value):
    # Numpy scalars from the organs serialize as their exact
    # Python values; anything else is corrupt, never str()-ed
    # into a fabricated record field.
    kind = type(value).__name__
    if kind in ("int64", "int32", "int16", "int8",
                "uint64", "uint32"):
        return int(value)
    if kind in ("float64", "float32", "float16"):
        out = float(value)
        if not math.isfinite(out):
            raise ValueError("non-finite value in journal record")
        return out
    if kind == "bool_":
        return bool(value)
    raise ValueError(
        f"unserializable journal value {type(value).__name__}")


def append_records(path, records: list[dict]) -> int:
    """Append records as JSON lines; returns the count
    written.  Creates parent directories as needed.
    Records must be a list of dicts with finite values:
    a bare string used to write one line per character,
    and NaN/Infinity literals poisoned the stream for
    every strict JSON reader downstream.  All lines are
    validated before any is written."""
    if not isinstance(records, (list, tuple)) \
            or not all(isinstance(r, dict) for r in records):
        raise ValueError("records must be a list of dicts")
    lines = []
    for rec in records:
        try:
            lines.append(json.dumps(
                rec, default=_json_default, allow_nan=False))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"journal record not strict-JSON: {exc}") from None
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        for line in lines:
            fh.write(line + "\n")
    return len(lines)


def _reject_constant(value):
    raise ValueError(f"non-finite JSON literal {value}")


def read_records(path) -> tuple[list[dict], int]:
    """Read the stream back: (records, damaged_lines).
    A missing file is an empty stream, not an error.
    Invalid UTF-8 and NaN/Infinity literals are damaged
    lines, counted — never a crash, never a record."""
    p = Path(path)
    if not p.exists():
        return [], 0
    out: list[dict] = []
    damaged = 0
    for raw in p.read_bytes().splitlines():
        if not raw.strip():
            continue
        try:
            line = raw.decode("utf-8")
            rec = json.loads(line, parse_constant=_reject_constant)
        except Exception:  # noqa: BLE001 - damaged line
            damaged += 1
            continue
        if isinstance(rec, dict):
            out.append(rec)
        else:
            damaged += 1
    return out, damaged
