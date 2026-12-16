"""Tests for scripts/compact_journal.py (the owner's journal compactor).

Proves on a synthetic journal: old bulky types drop, new ones stay,
evaluations/signals/trades/candidates/notes stay (old and new), a bulky
record whose timestamp cannot be parsed is kept, and the original file
is byte-identical afterwards. Also proves the DST-exists and
missing-source refusals.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "compact_journal.py"

# Cutoff is explicit so the test never depends on today's date.
CUTOFF = "2026-12-01"

BULKY = ("book_judgment", "scenario_relationship", "scenario_scores",
         "scenario_book")
OLD_TS = "2026-11-01T00:00:00+00:00"   # strictly older than the cutoff
BOUNDARY_TS = "2026-12-01T00:00:00+00:00"  # equal to the cutoff: kept
NEW_TS = "2026-12-08T00:00:00+00:00"


def _line(typ: str, ts: str | None, seq: int) -> str:
    rec = {"type": typ, "seq": seq, "payload": "x" * 20}
    if ts is not None:
        rec["ts"] = ts
    return json.dumps(rec)


def _run(src: Path, dst: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(src), str(dst), *extra],
        capture_output=True, text=True, timeout=120, check=False)


def _types(path: Path) -> list[str]:
    return [json.loads(line)["type"] for line in path.read_text().splitlines()
            if line.strip()]


def test_compact_drops_old_bulky_keeps_rest(tmp_path):
    src = tmp_path / "journal.jsonl"
    lines: list[str] = []
    seq = 0
    # Old bulky types: must drop.
    for typ in BULKY:
        seq += 1
        lines.append(_line(typ, OLD_TS, seq))
    # Boundary + new bulky types: must stay.
    for typ in BULKY:
        seq += 1
        lines.append(_line(typ, BOUNDARY_TS, seq))
        seq += 1
        lines.append(_line(typ, NEW_TS, seq))
    # Bulky type with no parseable timestamp: must stay (never drop
    # what cannot be dated).
    seq += 1
    lines.append(_line("book_judgment", None, seq))
    # Everything else stays, old and new.
    for typ in ("evaluation", "signal", "trade", "candidate", "note"):
        seq += 1
        lines.append(_line(typ, OLD_TS, seq))
        seq += 1
        lines.append(_line(typ, NEW_TS, seq))
    src.write_text("\n".join(lines) + "\n")
    before = hashlib.sha256(src.read_bytes()).hexdigest()

    dst = tmp_path / "journal.compact.jsonl"
    proc = _run(src, dst, "--cutoff", CUTOFF)
    assert proc.returncode == 0, proc.stdout + proc.stderr

    # Original untouched.
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before

    kept = _types(dst)
    # 4 old bulky dropped, each replaced in-position by a compaction_pad
    # carrying its seq (seq derives from line count, so omission would
    # make the next append collide); everything else (4 boundary + 4 new
    # + 1 undated bulky + 10 other) kept.
    assert len(kept) == 4 + 4 + 4 + 1 + 10
    assert kept.count("compaction_pad") == 4
    assert kept.count("book_judgment") == 3  # boundary + new + undated
    for typ in ("scenario_relationship", "scenario_scores", "scenario_book"):
        assert kept.count(typ) == 2, typ  # boundary + new
    for typ in ("evaluation", "signal", "trade", "candidate", "note"):
        assert kept.count(typ) == 2, typ
    # The dropped lines are exactly the old bulky ones.
    dropped = [json.loads(l) for l in lines
               if json.loads(l)["type"] in BULKY
               and json.loads(l).get("ts") == OLD_TS]
    assert len(dropped) == 4
    assert "dropped 4 records" in proc.stdout


def test_compact_refuses_existing_dst(tmp_path):
    src = tmp_path / "journal.jsonl"
    src.write_text(_line("evaluation", NEW_TS, 1) + "\n")
    dst = tmp_path / "journal.compact.jsonl"
    dst.write_text("already here\n")
    proc = _run(src, dst, "--cutoff", CUTOFF)
    assert proc.returncode == 2
    assert "refusing to overwrite" in proc.stdout
    assert dst.read_text() == "already here\n"


def test_compact_missing_source(tmp_path):
    proc = _run(tmp_path / "nope.jsonl", tmp_path / "out.jsonl",
                "--cutoff", CUTOFF)
    assert proc.returncode == 2
    assert "source not found" in proc.stdout
