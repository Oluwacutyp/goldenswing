"""Parity test for FVGLimitPlaybook.

Proves three things:
  1. The live path (incremental live_signal) emits EXACTLY the same
     signals as the batch path (candidates()).
  2. The batch path's R totals reproduce the validated A/B script
     (scripts/test_fvg_entry_ab.py, pen>=0.10 ATR): +32.0R.
  3. Export/import_state round-trips the streaming machine without
     changing the emitted signal set.

Run:  ~/workspace/goldenswing/.venv/bin/python scripts/test_fvg_limit_parity.py
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.fvg_limit import FVGLimitPlaybook
import test_fvg_entry_ab as ab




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



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile16)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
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
            if name in seen:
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
    ap = _Parser(description=__doc__, allow_abbrev=False)
    ap.add_argument('--csv', type=Path, default=ab.DEFAULT_CSV)
    _tokens = _argv_guard(ap, argv)
    if _duplicate_flag(_tokens, ('--csv',)):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    args = ap.parse_args(_tokens)
    print(_reg_basis.basis_line("test_fvg_limit_parity.py"))
    try:
        ts, o_l, h_l, l_l, c_l = ab.load_ohlc(args.csv)
    except (OSError, ValueError) as exc:
        print(f"cannot load {args.csv}: {exc}", file=sys.stderr)
        return 2
    if len(c_l) < ab.MIN_BARS:
        print(f"INCONCLUSIVE: {len(c_l)} bars below the "
              f"{ab.MIN_BARS}-bar floor — parity on an empty "
              f"sample proves nothing.")
        return 3
    df = pd.DataFrame(
        {"open": o_l, "high": h_l, "low": l_l, "close": c_l},
        index=pd.to_datetime(ts),
    )
    n = len(df)
    print(f"bars: {n}")

    # --- reference: the validated A/B script's own machinery ---
    tracker = __import__(
        "goldenswing.v2_confluence.fvg",
        fromlist=["FVGTracker"]).FVGTracker(max_age_bars=100)
    # copy=True: under pandas Copy-on-Write a bare to_numpy()
    # array is read-only (owner live failure 2026-12-17,
    # "assignment destination is read-only"); the parity read
    # must own writable arrays identical CoW on/off.
    h, l, c = (df["high"].to_numpy(copy=True),
               df["low"].to_numpy(copy=True),
               df["close"].to_numpy(copy=True))
    touch_events = []
    for i in range(n):
        tracker.on_bar(h[i], l[i], i)
        for z in tracker.active():
            if i <= z.formed_idx:
                continue
            touched = (l[i] <= z.top and h[i] >= z.bottom) if z.direction == 1 \
                else (h[i] >= z.bottom and l[i] <= z.top)
            if touched and not any(ev[0] is z for ev in touch_events):
                touch_events.append((z, i))
    ref_rs = ab.simulate(touch_events, o_l, h_l, l_l, c_l, 'limit',
                         min_pen_atr=0.10)
    print(f"A/B reference (pen>=0.10): {len(ref_rs)} trades, "
          f"{sum(ref_rs):+.1f}R")

    # --- batch path ---
    pb = FVGLimitPlaybook()
    ctx = EngineContext(df=df, states=[], years=2.0, instrument="XAUUSD")
    cands = pb.candidates(ctx)
    batch_keys = sorted((cd.signal_index, cd.direction) for cd in cands)
    batch_r = sum(cd.r_net for cd in cands)
    print(f"batch candidates: {len(cands)} trades, {batch_r:+.1f}R")

    # --- live path: incremental replay, emit only latest close ---
    pb2 = FVGLimitPlaybook()
    live_sigs = []
    for t in range(n):
        for s in pb2.live_signal([], t, df):
            live_sigs.append(s)
    live_keys = sorted((s.index, s.direction) for s in live_sigs)
    print(f"live signals:     {len(live_sigs)}")

    # --- export/import round-trip at the midpoint ---
    pb3 = FVGLimitPlaybook()
    mid = n // 2
    for t in range(mid):
        pb3.live_signal([], t, df)
    pb4 = FVGLimitPlaybook()
    pb4.import_state(pb3.export_state())
    resumed = []
    for t in range(mid, n):
        for s in pb4.live_signal([], t, df):
            resumed.append(s)
    resumed_keys = sorted((s.index, s.direction) for s in resumed)
    live_tail_keys = sorted((s.index, s.direction)
                            for s in live_sigs if s.index >= mid)

    # --- verdicts ---
    fails = []
    if batch_keys != live_keys:
        fails.append(f"batch/live signal sets differ "
                     f"({len(batch_keys)} vs {len(live_keys)})")
    if abs(batch_r - sum(ref_rs)) > 1e-6:
        fails.append(f"batch R {batch_r:+.4f} != A/B reference "
                     f"{sum(ref_rs):+.4f}")
    if live_tail_keys != resumed_keys:
        fails.append("state round-trip changed the signal set")

    # check batch context gates pass their own checker
    for cd in cands:
        ok, reason = pb.check_live_signal(cd.outcome.signal, ctx,
                                          cd.context)
        if not ok:
            fails.append(f"batch candidate failed own gate: {reason}")
            break

    print()
    if fails:
        print("PARITY FAILED:")
        for f in fails:
            print(f"  - {f}")
        return 1
    if not cands or not ref_rs:
        # 0 signals agreeing with 0 signals is not parity.
        print(f"INCONCLUSIVE: {len(cands)} batch signals / "
              f"{len(ref_rs)} reference trades — zero-sample "
              f"agreement proves nothing.")
        return 3
    print(f"PARITY OK: {len(cands)} signals identical batch/live, "
          f"{batch_r:+.1f}R reproduces the validated A/B total, "
          f"state round-trip clean.")

    # breakdown for the report
    longs = [cd for cd in cands if cd.direction == 1]
    shorts = [cd for cd in cands if cd.direction == -1]
    print(f"  longs : {len(longs)} trades, "
          f"{sum(cd.r_net for cd in longs):+.1f}R")
    print(f"  shorts: {len(shorts)} trades, "
          f"{sum(cd.r_net for cd in shorts):+.1f}R")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
