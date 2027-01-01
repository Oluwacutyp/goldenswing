#!/usr/bin/env python3
"""Risk calibration: derive guard parameters from the anchor book's
actual loss-cluster statistics (Phase 10).

The old defaults (3 consecutive losses, 10% max drawdown, 2% daily)
were calibrated for a different system: on the anchor book
(199 trades, 45.7% win, GC=F H1 Oct 2024–Oct 2026) the 3-loss halt
would have latched 14 times, the 10% drawdown halt would have
tripped (in-sample MaxDD 10.38%), and the 2% daily halt would have
tripped (worst day -2.2%).  Guards must protect the TAIL, not the
normal — a halt that fires in normal operation is a bug, not safety.

Prints the measured statistics and the recommended RiskConfig values.
"""
from __future__ import annotations

import argparse
import collections
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import load_gold_h1, load_peers
from goldenswing.backtest.harness import book_metrics
from goldenswing.confluence import ConfluenceEngine
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks import SweepReversalPlaybook
from goldenswing.playbooks.base import EngineContext



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _fin(x):
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c)."""
    if type(x).__module__ not in ("builtins", "numpy") \
            or type(x).__name__ not in (
                "int", "float", "int64", "int32",
                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) else None


#: Tail calibration on fewer trades than this is numerology:
#: the recommendation below was derived from a ~200-trade book.
MIN_CALIBRATION_TRADES = 30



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


def main(argv: list[str] | None = None) -> int:
    _ap = _Parser(
        description="Risk calibration from the anchor book.",
        allow_abbrev=False)
    _ap.parse_args(_argv_guard(_ap, argv))
    print(_reg_basis.basis_line("risk_calibration.py"))
    df = load_gold_h1()
    if df is None or len(df) < 2 \
            or not df.index.is_monotonic_increasing \
            or df.index.has_duplicates or df.index.isna().any():
        print("INCONCLUSIVE: H1 data missing/short/non-monotonic; "
              "no calibration is stated.")
        return 3
    from datetime import datetime, timedelta, timezone
    _last = df.index[-1].to_pydatetime()
    if _last.tzinfo is None:
        _last = _last.replace(tzinfo=timezone.utc)
    if _last > datetime.now(timezone.utc) + timedelta(days=1):
        print("INCONCLUSIVE: H1 data is future-stamped; "
              "no calibration is stated.")
        return 3
    states = read_and_featurize(df, load_peers())
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    if not math.isfinite(years) or years <= 0:
        print("INCONCLUSIVE: data span is not a positive duration.")
        return 3
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="GC=F")
    pb = SweepReversalPlaybook()
    if _fin(pb.live_threshold) is None:
        print("INCONCLUSIVE: live_threshold is not finite.")
        return 3
    cands = [c for c in pb.candidates(ctx)
             if _fin(c.base_score) is not None
             and c.base_score >= pb.live_threshold]
    raw_book = ConfluenceEngine._greedy([c.outcome for c in cands],
                                        pb.live_threshold)
    book = [o for o in raw_book
            if _fin(o.r_net) is not None
            and abs(float(o.r_net)) <= 1e6
            and type(o.exit_index).__name__
            in ("int", "int64", "int32")
            and 0 <= o.exit_index < len(df)]
    excluded = len(raw_book) - len(book)
    print(f"anchor book: {len(book)} trades"
          + (f" ({excluded} degenerate excluded)" if excluded else ""))
    if len(book) < MIN_CALIBRATION_TRADES:
        # Zero/thin books used to crash on min() of an empty
        # day map — or worse, print the historical
        # recommendation as if this run had measured it.
        print(f"INCONCLUSIVE: {len(book)} finite trades is below "
              f"the {MIN_CALIBRATION_TRADES}-trade calibration "
              "floor; no recommendation is stated.")
        return 3

    runs, cur = [], 0
    for o in book:
        if o.r_net < 0:
            cur += 1
        elif cur:
            runs.append(cur)
            cur = 0
    if cur:
        runs.append(cur)
    hist = collections.Counter(runs)
    print("consecutive-loss-run histogram:", dict(sorted(hist.items())))
    for k in (3, 4, 5, 6, 7):
        n = sum(1 for r in runs if r >= k)
        print(f"  runs >= {k}: {n} in 2y")

    cum, peak, max_dd_r = 0.0, 0.0, 0.0
    for o in book:
        cum += o.r_net
        peak = max(peak, cum)
        max_dd_r = max(max_dd_r, peak - cum)
    print(f"max R-drawdown: {max_dd_r:.1f}R (total {cum:+.1f}R)")

    day_pnl, week_pnl = collections.defaultdict(float), \
        collections.defaultdict(float)
    from goldenswing.live.market_hours import trading_day
    for o in book:
        ts = df.index[o.exit_index]
        pnl = o.r_net * 100.0  # 1% risk on $10k = $100/trade
        # Trading day/week, not UTC calendar: the guards this
        # calibrates roll at the 18:00 ET open (dayroll lane).
        day = trading_day(ts.to_pydatetime()) or ts.date()
        day_pnl[day.isoformat()] += pnl
        monday = day.fromordinal(
            day.toordinal() - day.weekday())
        week_pnl[monday.isoformat()] += pnl
    print(f"worst day: ${min(day_pnl.values()):.0f} "
          f"({min(day_pnl.values())/100:.1%} of $10k)")
    print(f"worst week: ${min(week_pnl.values()):.0f} "
          f"({min(week_pnl.values())/100:.1%} of $10k)")
    m = book_metrics(book, years)
    if _fin(m.get("max_dd_pct")) is None:
        print("INCONCLUSIVE: book MaxDD is not finite; no "
              "recommendation is stated.")
        return 3
    print(f"in-sample MaxDD: {m['max_dd_pct']:.2f}%")
    # The recommendation below is the historical envelope's, not
    # a derivation from THIS book: printing it over a book whose
    # measured tail already breaches it states a guard the data
    # just disproved (scripts8a).
    if (m["max_dd_pct"] > 15.0
            or min(day_pnl.values()) < -300.0
            or min(week_pnl.values()) < -500.0):
        print("INCONCLUSIVE: measured tail (MaxDD "
              f"{m['max_dd_pct']:.2f}%, worst day "
              f"${min(day_pnl.values()):.0f}, worst week "
              f"${min(week_pnl.values()):.0f}) already breaches "
              "the historical guard envelope — no recommendation "
              "is stated from this book.")
        return 3

    print("\nRecommended RiskConfig (tail guards, not normal-operation "
          "trips):")
    print("  max_consecutive_losses = 6   "
          "(3-runs hit 14x/2y; 6+ hit once — genuine tail)")
    print("  max_drawdown_pct       = 0.15  "
          "(1.5x in-sample max 10.38%; live regime breaking the "
          "historical envelope)")
    print("  daily_loss_pct         = 0.03  "
          "(worst in-sample day -2.2% at 1% risk)")
    print("  weekly_loss_pct        = 0.05  (unchanged; worst -3.1%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
