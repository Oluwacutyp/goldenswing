"""Clean acceptance run (audit P0) — one command, one verdict.

Runs the engine on the real 2026-09-09 cycle (the P4 proven TAKE
setup) and reports PASS/FAIL on: feed connected, bars fresh,
warmup complete, tick loop healthy, judgment recording market
context, desks + anchor present, lifecycle ledger counting,
provenance on every record.  A run that cannot prove all of it
is not a baseline — it is a claim.

Usage:
  python scripts/acceptance.py [--m1-dir DIR] [--work-dir DIR]
                               [--out FILE]
Writes the verdict JSON to --out (default: the work dir's
acceptance_verdict.json).  Exits 0 on PASS, 1 on FAIL.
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

from goldenswing.execution.acceptance import run_acceptance_cycle

DEFAULT_M1_DIR = Path(
    "/home/hatch/workspace/gs-vertical-slice-verify/data")


def _one_line(value) -> str:
    return " ".join(str(value).splitlines()).strip()[:500]


#: The checks a PASS must prove (module docstring).  A verdict
#: carrying one trivial ok check and missing the rest is not a
#: baseline — it is a claim with the evidence left out.
REQUIRED_CHECKS = (
    "feed_connected", "bars_fresh", "warmup_complete",
    "tick_loop_healthy", "market_context_recorded",
    "desks_anchor_present", "lifecycle_ledger_counting",
    "provenance_complete")

_SECRET_KEY_PARTS = ("token", "secret", "password", "passwd",
                     "api_key", "apikey", "authorization",
                     "credential", "private_key")


def _redact(value, depth=0):
    """Secret-named fields never reach the verdict record,
    however they arrived in the cycle's verdict dict."""
    if depth > 20:
        return "[truncated]"
    if isinstance(value, dict):
        return {str(k): ("[redacted]" if any(
                    part in str(k).lower()
                    for part in _SECRET_KEY_PARTS)
                else _redact(v, depth + 1))
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(v, depth + 1) for v in value]
    return value


def _strict_jsonable(value, depth=0):
    """Non-finite floats become named strings — the record is
    strict JSON (allow_nan=False), never an Infinity literal."""
    if isinstance(value, float) and not math.isfinite(value):
        return "inf" if value > 0 else "-inf" if value < 0 else "nan"
    if depth > 20:
        return "[truncated]"
    if isinstance(value, dict):
        return {str(k): _strict_jsonable(v, depth + 1)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_strict_jsonable(v, depth + 1) for v in value]
    return value


def _derive_verdict(verdict) -> tuple[str, dict]:
    """PASS is derived, never trusted: the claimed verdict must
    say PASS *and* checks must be a non-empty dict whose every
    ``ok`` is exactly True (the string "false" is not ok)."""
    if not isinstance(verdict, dict):
        return "FAIL", {}
    checks = verdict.get("checks")
    if not isinstance(checks, dict) or not checks:
        return "FAIL", checks if isinstance(checks, dict) else {}
    all_ok = all(isinstance(c, dict) and c.get("ok") is True
                 for c in checks.values()) \
        and all(name in checks for name in REQUIRED_CHECKS)
    claimed = verdict.get("verdict")
    return ("PASS" if claimed == "PASS" and all_ok else "FAIL"), checks


def _write_record_atomic(out: Path, record: dict) -> None:
    """Atomic strict-JSON write, never through a symlink
    (target or any ancestor)."""
    absolute = out if out.is_absolute() else Path.cwd() / out
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if out.is_symlink() or out.is_dir():
        raise ValueError(f"refusing to write through symlink: {out}")
    text = json.dumps(_strict_jsonable(record), indent=2,
                      allow_nan=False, default=str)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_symlink():
        raise ValueError(f"refusing to write through symlink: {out}")
    fd, tmp = tempfile.mkstemp(dir=out.parent,
                               prefix=out.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if out.is_symlink():
            raise ValueError(
                f"refusing to write through symlink: {out}")
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _path_arg(value: str) -> Path:
    if not value.strip():
        raise argparse.ArgumentTypeError(
            "path must not be blank (blank once meant the cwd)")
    return Path(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GoldenSwing clean acceptance run (audit P0).")
    parser.add_argument("--m1-dir", type=_path_arg,
                        default=DEFAULT_M1_DIR,
                        help="real Dukascopy M1 data dir")
    parser.add_argument("--work-dir", type=_path_arg, default=None,
                        help="work dir for the acceptance journal "
                             "(default: a fresh temp dir)")
    parser.add_argument("--out", type=_path_arg, default=None,
                        help="verdict JSON path (default: "
                             "<work-dir>/acceptance_verdict.json)")
    args = parser.parse_args(argv)
    tree = Path(__file__).resolve().parent.parent
    if args.work_dir is not None and (
            args.work_dir.is_symlink()
            or (args.work_dir.exists()
                and not args.work_dir.is_dir())):
        # The cycle writes its journal into the work dir; a
        # symlinked/file work dir writes through the link or
        # crashes — refuse before anything runs.
        print(f"work dir refused (symlink or not a directory): "
              f"{_one_line(args.work_dir)}")
        return 2
    if args.m1_dir.exists() and not args.m1_dir.is_dir():
        print(f"m1 dir is not a directory: {_one_line(args.m1_dir)}")
        return 2
    work_dir = args.work_dir or Path(
        tempfile.mkdtemp(prefix="gs-acceptance-"))
    out = args.out or (work_dir / "acceptance_verdict.json")
    try:
        verdict = run_acceptance_cycle(
            data_dir=tree / "data", m1_dir=args.m1_dir,
            work_dir=work_dir)
    except Exception as exc:  # noqa: BLE001 - FAIL record, not a crash
        verdict = {"verdict": "FAIL", "checks": {},
                   "error": _one_line(exc)}
    derived, checks = _derive_verdict(verdict)
    if isinstance(verdict, dict):
        record = _redact({k: v for k, v in verdict.items()
                          if k != "runner"})
    else:
        record = {"claimed_verdict": _one_line(verdict)}
    record["verdict"] = derived
    try:
        _write_record_atomic(out, record)
    except (ValueError, OSError) as exc:
        print(f"acceptance record not written: {_one_line(exc)}")
        print(f"ACCEPTANCE: FAIL — record: {_one_line(out)}")
        return 1
    shown = verdict if isinstance(verdict, dict) else {}
    dirty = shown.get("dirty_tree")
    print(f"acceptance run {_one_line(shown.get('as_of'))} "
          f"run {_one_line(shown.get('run_id'))} "
          f"commit {_one_line(shown.get('commit'))} "
          f"dirty_tree={dirty if isinstance(dirty, bool) else '?'}")
    if not checks:
        print("  [FAIL] no checks reported — nothing was proven")
    for name in REQUIRED_CHECKS:
        if name not in checks:
            print(f"  [FAIL] {_one_line(name)}: check missing — "
                  "a PASS must prove it")
    for name, check in checks.items():
        ok = isinstance(check, dict) and check.get("ok") is True
        detail = check.get("detail") if isinstance(check, dict) \
            else check
        mark = "ok " if ok else "FAIL"
        print(f"  [{mark}] {_one_line(name)}: {_one_line(detail)}")
    print(f"ACCEPTANCE: {derived} — record: {_one_line(out)}")
    return 0 if derived == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
