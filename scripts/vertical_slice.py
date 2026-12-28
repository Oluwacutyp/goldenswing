"""Vertical slice driver — one complete slice end to end.

Receives real historical XAUUSD data, maintains independent
D1/H4/H2/H1/M30/M15/M5/M3/M1 intelligence, generates nine
synchronized charts, explains the relationships, evaluates every
registered playbook through the intelligence interfaces (31/31 —
the states-gated playbooks on real featurized MarketStates, Vol
across its full H4/H1/M15 contract), produces an explainable signal
+ chart bundle with one page per evaluated setup, tracks each setup
through simulated execution, and records the whole run.

Simulated execution ONLY — never the live executor.

Usage:
    PYTHONPATH=<tree>:<tree>/scripts python3 scripts/vertical_slice.py
        [--as-of 2026-09-16T08:15:00Z] [--out-dir <dir>]
        [--m1-dir <dir>]

M1 data is real Dukascopy bid M1 (xauusd_bid_m1_YYYY_MM.csv, one file
per month).  Point --m1-dir (or env GS_M1_DATA_DIR) at a directory
holding those files, or place them in data/m1/ under the repo.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.intelligence.bundle import build_bundle
from goldenswing.intelligence.data import load_frames
from goldenswing.intelligence.playbooks import evaluate_all, migration_status

DEFAULT_AS_OF = "2026-09-16T08:15:00Z"
SYMBOL = "XAUUSD"




# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None


def main(argv: list[str] | None = None) -> int:
    if _duplicate_flag(argv, ('--as-of', '--out-dir', '--m1-dir')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--as-of", default=DEFAULT_AS_OF,
                    help="decision instant (UTC, ISO 8601)")
    ap.add_argument("--out-dir", default=None,
                    help="bundle output directory")
    ap.add_argument("--m1-dir", default=None,
                    help="directory holding real Dukascopy bid M1 CSVs")
    args = ap.parse_args(argv)
    print(_reg_basis.basis_line("vertical_slice.py", label="single_outcome_no_summary_rows"))
    for flag, value in (("--out-dir", args.out_dir),
                        ("--m1-dir", args.m1_dir)):
        if value is not None and value.strip() in ("", "-"):
            print(f"{flag} must not be blank", file=sys.stderr)
            return 2
    if args.m1_dir is not None and (
            Path(args.m1_dir).is_symlink()
            or any(p.is_symlink() for p in
                   (Path(args.m1_dir) if Path(args.m1_dir).is_absolute()
                    else Path.cwd() / args.m1_dir).parents)
            or not Path(args.m1_dir).is_dir()):
        print(f"--m1-dir is not a directory: {args.m1_dir}",
              file=sys.stderr)
        return 2
    if args.out_dir is not None:
        out_path = Path(args.out_dir)
        _abs_out = out_path if out_path.is_absolute() \
            else Path.cwd() / out_path
        if out_path.is_symlink() or any(
                p.is_symlink() for p in _abs_out.parents) or (
                out_path.exists() and not out_path.is_dir()):
            print(f"--out-dir refused (symlink or not a "
                  f"directory): {args.out_dir}", file=sys.stderr)
            return 2
    # Exact decision instant only: date-only / space / no-Z /
    # padded spellings named a different instant than typed.
    if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}"
            r":[0-9]{2}Z",
            args.as_of):
        # "now"/"2026" parse into instants the operator never
        # named; the decision instant must be spelled out.
        print(f"--as-of must be an ISO date/datetime: "
              f"{args.as_of!r}", file=sys.stderr)
        return 2
    try:
        as_of = pd.Timestamp(args.as_of, tz="UTC")
    except (ValueError, TypeError) as exc:
        print(f"--as-of unparseable: {exc}", file=sys.stderr)
        return 2
    if pd.isna(as_of):
        print("--as-of must be a real instant", file=sys.stderr)
        return 2
    if as_of > pd.Timestamp.now(tz="UTC"):
        # A future decision instant has no closed bars to decide
        # on; it used to run and chart whatever data existed.
        print(f"--as-of {as_of} is in the future — refusing",
              file=sys.stderr)
        return 2
    out_dir = Path(args.out_dir) if args.out_dir else (
        Path.cwd() / "vertical_slice_bundle")
    print(f"GoldenSwing vertical slice — {SYMBOL} as of {as_of}")
    try:
        frames = load_frames(as_of, m1_dir=args.m1_dir)
    except Exception as exc:  # noqa: BLE001 - named, not a crash
        print(f"frames not loaded: {exc}", file=sys.stderr)
        return 1
    if not isinstance(frames, dict) or not frames:
        print("no frames loaded — slice cannot proceed",
              file=sys.stderr)
        return 1
    for tf, df in frames.items():
        if df is None or len(df) == 0 or "close" not in df.columns \
                or df.index.has_duplicates \
                or df.index.hasnans \
                or not df.index.is_monotonic_increasing:
            print(f"frame {tf} is empty/corrupt", file=sys.stderr)
            return 1
        last_close = df["close"].iloc[-1]
        if isinstance(last_close, bool) \
                or not isinstance(last_close, (int, float)) \
                or not math.isfinite(float(last_close)) \
                or float(last_close) <= 0:
            print(f"frame {tf} last close is not a real price: "
                  f"{last_close!r}", file=sys.stderr)
            return 1
        try:
            lookahead = df.index[-1] >= as_of
        except TypeError:
            print(f"frame {tf} index is not comparable to the "
                  "UTC as-of (tz-naive?)", file=sys.stderr)
            return 1
        if lookahead:
            # A bar starting at/after the decision instant is
            # lookahead, however it arrived in the frame.
            print(f"frame {tf} last bar {df.index[-1]} is not "
                  f"before as-of {as_of} — lookahead refused",
                  file=sys.stderr)
            return 1
        print(f"  {tf}: {len(df)} closed bars, last "
              f"{df.index[-1]} close {float(last_close):.2f}")
    print("\nPlaybook evaluation (31/31 through the intelligence "
          "interfaces):")
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    states = {tf: get_timeframe_snapshot(SYMBOL, tf, as_of, frames)
              for tf in frames}
    results = evaluate_all(frames, states, as_of)
    status = migration_status(results)
    print(f"  evaluated: {len(status['evaluated'])}, no_signal: "
          f"{len(status['no_signal'])}, remaining: "
          f"{status['n_remaining']}")
    for name in sorted(results):
        r = results[name]
        extra = ""
        if r.status == "evaluated":
            extra = (f" entry {r.setup.entry:.2f} stop "
                     f"{r.setup.stop:.2f}")
        if name in ("vol_expansion_escape", "vol_failed_expansion"):
            extra = "; ".join(
                f"{c}: {rec['status']} ({rec['n_candidates']})"
                for c, rec in r.clocks.items())
        print(f"  {name}: {r.status}{extra}")
    evaluated_n = len(status["evaluated"])
    no_signal_n = len(status["no_signal"])
    remaining_n = status["n_remaining"]
    if not results or not isinstance(remaining_n, int) \
            or isinstance(remaining_n, bool) or remaining_n != 0 \
            or evaluated_n + no_signal_n != len(results):
        print(f"playbook evaluation incomplete: evaluated="
              f"{evaluated_n} no_signal={no_signal_n} "
              f"remaining={remaining_n!r} of {len(results)} — "
              "the slice does not claim 31/31", file=sys.stderr)
        return 1
    try:
        bundle = build_bundle(SYMBOL, as_of, frames, out_dir=out_dir,
                              m1_dir=args.m1_dir, results=results)
    except Exception as exc:  # noqa: BLE001 - named, not a crash
        print(f"bundle not built: {exc}", file=sys.stderr)
        return 1
    setup = bundle.setup
    if type(setup.direction) is not int \
            or setup.direction not in (1, -1) \
            or any(isinstance(v, bool)
                   or not isinstance(v, (int, float))
                   or not math.isfinite(float(v))
                   for v in (setup.entry, setup.stop,
                             *(setup.targets or ()))):
        print("bundle setup geometry is not finite/directional",
              file=sys.stderr)
        return 1
    print("\nPer-timeframe intelligence (independent reads):")
    for tf, st in bundle.states.items():
        print(f"  {st.summary()}")
    print("\nRelationships:")
    print(bundle.relationships.plain_language)
    print(f"\nSetup: {bundle.setup.setup_id} "
          f"({bundle.setup.playbook}, direction "
          f"{bundle.setup.direction:+d})")
    print(f"  entry {bundle.setup.entry:.2f} stop {bundle.setup.stop:.2f} "
          f"targets {bundle.setup.targets}")
    print(f"  role map: {bundle.setup.role_map.as_dict()}")
    print(f"  lifecycle: {' -> '.join(h['state'] for h in bundle.setup.history)}")
    print(f"\nSimulated outcome: {bundle.outcome.as_dict()}")
    print(f"\nBundle: {out_dir}")
    for tf, spec in bundle.charts.items():
        print(f"  {Path(spec.image_path).name}  ({len(spec.candles)} candles, "
              f"{len(spec.overlays)} overlays)")
    print("  bundle.html  run_record.json  bundle.json")
    print(f"\nSetups charted + simulated ({len(bundle.setups)}):")
    for rec in bundle.setups:
        out = rec["outcome"]
        r_net = out["r_net"]
        r_txt = (f"{float(r_net):+.2f}R"
                 if isinstance(r_net, (int, float))
                 and not isinstance(r_net, bool)
                 and math.isfinite(float(r_net)) else "—")
        print(f"  {rec['playbook']}: {out['exit']} {r_txt}  "
              f"({rec['page']})")
    print("  index.html")
    print(f"\nFeed snapshot: {bundle.feed_snapshot_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
