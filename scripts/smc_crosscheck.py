"""Run the SMC reference cross-check on MT5 export CSVs.

Usage: python -u scripts/smc_crosscheck.py <csv> [<csv> ...] [--json out]
Measurement only: compares vendored pyvsmc reference detectors
(goldenswing.smc_reference) against GS's own detectors on real bars.
Nothing here gates a live trade.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.smc_reference.crosscheck import crosscheck, load_bars


def _out_refusal(out) -> str | None:
    """Why this report path must not be written, or None.

    Symlink (final or any ancestor), FIFO/device, and hardlink
    destinations all write through to a victim the operator
    never named (scripts7c).  Checked before compute AND again
    immediately before the write (TOCTOU flip)."""
    out = Path(out)
    absolute = out if out.is_absolute() else Path.cwd() / out
    if out.is_symlink() or any(p.is_symlink()
                               for p in absolute.parents):
        return f"--json {out} is a symlink or under a symlinked directory"
    if out.exists():
        if not out.is_file():
            return f"--json {out} exists and is not a regular file"
        if out.stat().st_nlink > 1:
            return f"--json {out} is a hardlink"
    return None


def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    if argv is not None and type(argv) not in (list, tuple):
        return "non-text"  # hostile26: argv=123 crashed list()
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



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in duplicate-only parse_args (hostile17)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile26): dict/generator
        # dispatched, generator consumed pre-guard.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen and name not in repeat:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv=None) -> int:
    if _duplicate_flag(argv, ('--json',)):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(description=__doc__, allow_abbrev=False)
    ap.add_argument("csv", nargs="+")
    ap.add_argument("--json", default=None)
    args = ap.parse_args(_argv_guard(ap, argv))
    if args.json is not None and not args.json.strip():
        print("--json must not be blank", file=sys.stderr)
        return 2
    if args.json:
        refusal = _out_refusal(args.json)
        if refusal is not None:
            print(refusal + " — refusing", file=sys.stderr)
            return 2
    seen_csv = set()
    for csv_path in args.csv:
        if not csv_path.strip():
            print("csv path must not be blank", file=sys.stderr)
            return 2
        key = str(Path(csv_path).resolve())
        try:
            st = Path(csv_path).stat()
            key = (st.st_dev, st.st_ino)
        except OSError:
            pass
        if key in seen_csv:
            print(f"duplicate csv {csv_path} — refusing",
                  file=sys.stderr)
            return 2
        seen_csv.add(key)
        if Path(csv_path).is_symlink() or (
                Path(csv_path).exists()
                and not Path(csv_path).is_file()):
            print(f"csv {csv_path} is not a regular file",
                  file=sys.stderr)
            return 2
    results = []
    for path in args.csv:
        r = crosscheck(load_bars(path))
        results.append(r)
        f, s, st = r["fvg"], r["swings"]["first"], r["structure"]
        li, ob = r["liquidity"], r["order_blocks"]
        print(f"\n{path}: {r['bars']} bars {r['first_ts']}..{r['last_ts']}")
        print(f"  FVG ref={f['reference_gaps']} gs={f['gs_tracker_gaps']} "
              f"agree={f['formation_agree']} "
              f"ref_only={len(f['reference_only'])} "
              f"gs_only={len(f['gs_only'])} "
              f"mit_disagree={f['mitigation_index_disagree']} "
              f"filled_boundary={f['filled_boundary_touch_only']} "
              f"IFVG={f['reference_inverted_ifvg']}")
        print(f"  swings(tie=first) ref={s['reference_swings']} "
              f"gs={r['swings']['gs_swings']} agree={s['agree']} "
              f"ref_only={s['reference_only']} {s['reference_only_classes']} "
              f"gs_only={s['gs_only']}")
        print(f"  structure BOS={st['reference_bos']} "
              f"CHOCH={st['reference_choch']} "
              f"chart_breaks={st['chart_break_classes']}")
        print(f"  liquidity ref_sweeps={li['reference_sweeps_rolling20']} "
              f"chart={li['chart_sweeps_returned']} "
              f"agree={li['agree_bar_side']} "
              f"pre_confirm={li['chart_sweeps_before_swing_confirmation']}")
        print(f"  OB ref_bull={ob['reference_bullish_ob']} "
              f"ref_bear={ob['reference_bearish_ob']} "
              f"gs_setups={ob['gs_retested_setups']} "
              f"gs_in_ref={ob['gs_ob_in_reference_same_direction']}")
    if not results or not any(r.get("bars") for r in results):
        print("INCONCLUSIVE: zero bars cross-checked")
        return 3
    if args.json:
        refusal = _out_refusal(args.json)
        if refusal is not None:
            print(refusal + " — refusing", file=sys.stderr)
            return 2
        Path(args.json).write_text(
            json.dumps(results, indent=1, allow_nan=False), encoding="utf-8", newline="\n")
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
