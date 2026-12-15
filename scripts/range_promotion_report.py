"""Build the §G range-family promotion evaluation from an
exported journal — the rerunnable companion to the live cycle
(the gs-promotion-pack pattern: the owner-facing numbers can
be regenerated per journal pull, from the journal itself).

Usage:
    python3 scripts/range_promotion_report.py <journal.jsonl>
        [--json out.json]

Method (identical to the live evaluation —
goldenswing/execution/evaluation.py, which this script
drives over the full record list):

- Only §G route-stamped judgment_shadow records count
  (judgment.authority_route naming one of the four range
  routes).  Unstamped history predates the shadow wiring (or
  belongs to the governing h1_trigger route, a different
  question) and is not evaluated: the window starts at the
  wiring's deployment.
- Outcomes pair via the S4 machinery
  (judgment_validation.build_pairs) at +4h, in each
  candidate's own geometry.  Degenerate-R pairs are excluded
  from every statistic and counted beside them.
- Per route and arm: paired n, hit rate, MEDIAN realized R —
  never a mean alone.  A route whose would-abstains outperform
  its would-takes (median or hit rate) reads INVERTED and can
  never read ready; below 20 paired outcomes per
  arm the verdict is insufficient_data with the n named.

A ready verdict is a MEASUREMENT only.  The promotion gate is
deleted; this script promotes nothing.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The §G evaluator lives in execution/evaluation.py (extracted
# from the deleted range_promotion.py); importing the dead module
# made this report unrunnable.
from goldenswing.execution.evaluation import (
    HORIZON_H, MIN_PAIRED_PER_ARM, RANGE_PLAYBOOKS,
    evaluate_records)


def _one_line(value) -> str:
    """One markdown line fragment: journal paths and journal-born
    stamps must not inject headings or forged verdict lines."""
    return " ".join(str(value).splitlines()).strip()


def _read_journal_stream(path) -> tuple[list[dict], int]:
    """Stream the journal line by line (never whole-file): torn
    or oversized lines are counted malformed, never fatal."""
    records: list[dict] = []
    malformed = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if len(line) > 1_000_000:
                malformed += 1
                continue
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                malformed += 1
                continue
            if isinstance(row, dict):
                records.append(row)
            else:
                malformed += 1
    return records, malformed


def _write_json_atomic(path, payload) -> None:
    """Strict JSON, atomically, never through a symlink (target
    or any ancestor): allow_nan=False refuses Infinity/NaN."""
    path = Path(path)
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"refusing to write through symlink: {path}")
    text = json.dumps(payload, indent=1, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(dir=path.parent,
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.is_symlink():
            raise ValueError(
                f"refusing to write through symlink: {path}")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        v = float(value)
    except OverflowError:
        return None
    return v if math.isfinite(v) and abs(v) <= 1e15 else None


def _count(value):
    v = _finite(value)
    if v is None or v < 0 or v != int(v):
        return None
    return int(v)


def _r(value) -> str:
    v = _finite(value)
    return "—" if v is None else f"{v:+.2f}R"


def _pct(value) -> str:
    v = _finite(value)
    if v is None or not 0.0 <= v <= 1.0:
        return "—"
    return f"{v:.0%}"


def render(snapshot: dict, *, journal: str, records: int,
           malformed: int) -> str:
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    routes = snapshot.get("routes")
    routes = routes if isinstance(routes, dict) else {}
    rec_n, mal_n = _count(records), _count(malformed)
    lines = [
        "# §G Range Family — Promotion Evaluation",
        "",
        f"Journal: {_one_line(journal)} "
        f"({rec_n if rec_n is not None else 'unknown'} records, "
        f"{mal_n if mal_n is not None else 'unknown'} "
        f"torn lines skipped). Graded at +{HORIZON_H}h; floor "
        f"{MIN_PAIRED_PER_ARM} paired outcomes per arm; "
        "degenerate-R pairs excluded and counted.",
        f"Evaluation window opened: "
        f"{_one_line(snapshot.get('window_start') or '—')} "
        "(route-stamped shadow history only — earlier history "
        "carries no stamp and is not evaluated).",
        "",
    ]
    for playbook in RANGE_PLAYBOOKS:
        row = routes.get(playbook)
        if not isinstance(row, dict):
            lines += [f"## {_one_line(playbook)} — unknown", "",
                      ("- route row unknown (absent or corrupt); "
                       "no verdict is stated for it"), ""]
            continue
        take = row.get("take") if isinstance(
            row.get("take"), dict) else {}
        abstain = row.get("abstain") if isinstance(
            row.get("abstain"), dict) else {}
        lines += [
            f"## {_one_line(playbook)} — {_one_line(row.get('verdict') or 'unknown')}",
            "",
            f"- evaluated: {_count(row.get('evaluated')) if _count(row.get('evaluated')) is not None else 'unknown'} §G candidates "
            f"({_count(row.get('pending_outcomes')) if _count(row.get('pending_outcomes')) is not None else 'unknown'} awaiting outcomes, "
            f"{_count(row.get('excluded_degenerate_r')) if _count(row.get('excluded_degenerate_r')) is not None else 'unknown'} degenerate-R "
            f"excluded, {_count(row.get('duplicate_key_records')) if _count(row.get('duplicate_key_records')) is not None else 'unknown'} "
            "duplicate-key records not double-graded)",
            f"- would-take: {_count(take.get('paired')) if _count(take.get('paired')) is not None else 'unknown'} paired · hit "
            f"{_pct(take.get('hit_rate'))} · median "
            f"{_r(take.get('median_r'))}",
            f"- would-abstain: {_count(abstain.get('paired')) if _count(abstain.get('paired')) is not None else 'unknown'} paired · "
            f"hit {_pct(abstain.get('hit_rate'))} · median "
            f"{_r(abstain.get('median_r'))}",
            f"- {_one_line(row.get('verdict_reason') or 'unknown')}",
            "",
        ]
    lines.append(
        "*A ready verdict is a measurement only — the promotion "
        "gate is deleted and this report promotes nothing.*")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="§G range-family promotion evaluation "
                    "over an exported journal")
    parser.add_argument("journal", help="path to mt5_journal.jsonl")
    parser.add_argument("--json", default=None,
                        help="also write the snapshot JSON here")
    args = parser.parse_args(argv)
    try:
        records, malformed = _read_journal_stream(args.journal)
    except OSError as exc:
        print(f"cannot read journal {_one_line(args.journal)}: "
              f"{_one_line(exc)}")
        return 1
    snapshot = evaluate_records(records)
    print(render(snapshot, journal=args.journal,
                 records=len(records), malformed=malformed))
    if args.json:
        try:
            _write_json_atomic(args.json, snapshot)
        except (ValueError, OSError) as exc:
            print(f"\nJSON not written: {_one_line(exc)}")
            return 1
        print(f"\nwrote {_one_line(args.json)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
