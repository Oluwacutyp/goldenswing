#!/usr/bin/env python3
"""Walk-forward / out-of-sample harness (Phase 10).

Expanding-window walk-forward over the 2y data, for any playbook:

    train [0, 12mo] -> test [12mo, 15mo] -> roll forward by 3mo ...

On each in-sample window the score threshold is fit (grid over
{40,50,60,70,80}, maximizing IS Sharpe with >= 15 trades); the fitted
threshold is applied to the next out-of-sample window.  The playbook's
VALIDATED threshold is also run as a reference column, so the fit
can't take credit for what the fixed config already does.

Session-scoped playbooks are judged on their session only (test
candidates filtered to the scope).  The playbook's hunting ground
applies — the walk-forward answers "does the validated system hold
up out of sample", not "would we have discovered it".

Caveat (stated, not hidden): 2y of H1 gives four 3-month OOS
windows — thin for the sleeves (61-97 trades total).  This is a
smoke test for OOS stability, not a promotion certificate.  Real
promotion needs the 2022–2024 window or a second instrument
(CONFLUENCE.md checklist).

Usage:
    python scripts/walkforward.py --playbook sweep_reversal
    python scripts/walkforward.py --playbook fvg_midline
    python scripts/walkforward.py --playbook trendline_retest
    python scripts/walkforward.py --playbook all
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import REPO_ROOT, load_gold_h1, load_peers
from goldenswing.backtest.harness import _fin, _int_ok, book_metrics
from goldenswing.confluence import ConfluenceEngine
from goldenswing.contextmap import context_levels
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.risk import RiskGuards
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks import (
    FVGMidlinePlaybook,
    SweepReversalPlaybook,
    TrendlineRetestPlaybook,
)
from goldenswing.playbooks.base import EngineContext, Playbook

PLAYBOOKS: dict[str, type[Playbook]] = {
    "sweep_reversal": SweepReversalPlaybook,
    "fvg_midline": FVGMidlinePlaybook,
    "trendline_retest": TrendlineRetestPlaybook,
}

THRESHOLD_GRID = (40.0, 50.0, 60.0, 70.0, 80.0)
MIN_IS_TRADES = 15



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _window_book(cands: list, threshold: float, years: float) -> dict:
    # _greedy filters by signal.score >= threshold itself; no pre-filter.
    if not isinstance(cands, (list, tuple)):
        raise ValueError("window candidates must be a list")  # noqa: TRY004
    th = _fin(threshold)
    if th is None or th < 0:
        raise ValueError(
            "window threshold must be a non-negative number")
    yrs = _fin(years)
    if yrs is None or yrs <= 0:
        raise ValueError("window years must be a positive number")
    outs = [c.outcome for c in cands]
    book = ConfluenceEngine._greedy(outs, threshold)
    m = book_metrics(book, years)
    m["trades_list"] = book
    return m


def _sound_candidate(c, n_bars: int) -> bool:
    """A candidate whose indices form a causal trade inside the
    frame: exact int signal/entry/exit, signal == outcome signal,
    signal <= entry <= exit < n_bars.  Forged indices used to wrap
    (negative signal_index read the LAST bar's month — a future
    candidate booked into an OOS window), crash (bool/string/float),
    or attribute an IS outcome to an OOS window by index mismatch."""
    si = _int_ok(getattr(c, "signal_index", None))
    oc = getattr(c, "outcome", None)
    sig = getattr(oc, "signal", None)
    if si is None or oc is None or sig is None:
        return False
    if _int_ok(getattr(sig, "index", None)) != si:
        return False
    entry = _int_ok(getattr(oc, "entry_index", None))
    exit_ = _int_ok(getattr(oc, "exit_index", None))
    if entry is None or exit_ is None:
        return False
    return 0 <= si <= entry <= exit_ < n_bars


def walkforward(pb: Playbook, ctx: EngineContext,
                train_months: int = 12, step_months: int = 3,
                ) -> list[dict]:
    """Expanding-window walk-forward.  Returns per-window dicts."""
    if _int_ok(train_months) is None or _int_ok(step_months) is None \
            or train_months <= 0 or step_months <= 0:
        # step_months=0 never advances the window loop (infinite);
        # a non-positive train window fits on nothing; bool/float/
        # string/NaN months are forged parameters, not windows.
        raise ValueError(
            f"train_months/step_months must be positive integers, "
            f"got {train_months!r}/{step_months!r}")
    if ctx is None or pb is None:
        raise ValueError("walkforward needs a playbook + context")
    from datetime import datetime, timedelta, timezone
    _df = getattr(ctx, "df", None)
    if isinstance(_df, pd.DataFrame) and len(_df) \
            and isinstance(_df.index, pd.DatetimeIndex) \
            and _df.index[-1].to_pydatetime() > \
            datetime.now(timezone.utc) + timedelta(days=1):
        raise ValueError("walkforward frame is future-stamped")
    states, df = ctx.states, ctx.df
    if not isinstance(df, pd.DataFrame) or len(df) < 2 \
            or not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.isna().any() \
            or not df.index.is_monotonic_increasing \
            or df.index.has_duplicates:
        raise ValueError(
            "walkforward frame needs >=2 bars on a sorted, "
            "deduplicated DatetimeIndex")
    try:
        n_states = len(states)
    except TypeError:
        raise ValueError("states must align 1:1 with df bars") from None
    if states is None or n_states != len(df):
        raise ValueError("states must align 1:1 with df bars")
    live_th = _fin(getattr(pb, "live_threshold", None))
    if live_th is None or live_th < 0:
        raise ValueError("live_threshold must be a non-negative number")
    if not isinstance(getattr(pb, "session_scope", None), str):
        raise ValueError("session_scope must be a string")  # noqa: TRY004
    cands = pb.candidates(ctx)
    if not isinstance(cands, (list, tuple)):
        raise ValueError("playbook candidates must be a list")  # noqa: TRY004
    # Apply the SAME three gates the engine applies (in the same order):
    # session scope -> required-context tripwire -> hunting ground.
    # These are firing rules, not fit knobs.
    hg = pb.hunting_ground
    scoped = []
    seen_cands = set()
    for c in cands:
        if id(c) in seen_cands:
            continue  # duplicate candidate double-books OOS
        seen_cands.add(id(c))
        if not _sound_candidate(c, len(df)):
            continue  # forged index/outcome: never booked, never crash
        if pb.session_scope != "any":
            t = c.signal_index
            if states[t].session != pb.session_scope:
                continue
        try:
            ok, _ = pb.check_context(c, ctx)
        except Exception:  # noqa: BLE001, S112 - gate fails closed
            continue  # a gate that cannot read the candidate fails it
        if not ok:
            continue
        if hg.excluded:
            try:
                lv = context_levels(states, c.signal_index, c.direction)
            except Exception:  # noqa: BLE001, S112 - gate fails closed
                continue
            if any(lv.get(d) == l for d, l in hg.excluded):
                continue
        scoped.append(c)
    # time grid in months from the first bar (exact elapsed time;
    # .days truncated partial days at window boundaries)
    t0 = df.index[0]
    months = (df.index - t0).total_seconds() / 86400.0 / 30.44
    total_months = float(months[-1])
    windows = []
    start = train_months
    rows = []
    while start < total_months - 1e-9:
        end = min(start + step_months, total_months)
        # IS fit sees only outcomes that had EXITED before the OOS
        # window opens: a boundary-crossing trade's r_net is future
        # information at fit time (lookahead in the threshold fit).
        is_c = [c for c in scoped
                if months[c.outcome.exit_index] < start]
        oos_c = [c for c in scoped
                 if start <= months[c.signal_index] < end]
        years_oos = (end - start) / 12.0
        # IS fit: threshold maximizing IS Sharpe (>= MIN_IS_TRADES)
        best_t, best_sharpe = pb.live_threshold, None
        if pb.live_threshold > 0:  # threshold playbooks only
            for th in THRESHOLD_GRID:
                m = _window_book(is_c, th, start / 12.0)
                # A fit must earn in-sample (bt6b): the least-
                # losing threshold on an all-losing IS book is
                # not a fit — labelling it FIT dressed a losing
                # threshold up as walk-forward evidence.  No
                # earning threshold => live-threshold fallback.
                if m["trades"] >= MIN_IS_TRADES \
                        and np.isfinite(m["return_pct"]) \
                        and m["return_pct"] > 0:
                    sh = m["sharpe"] if np.isfinite(m["sharpe"]) else -9e9
                    if best_sharpe is None or sh > best_sharpe:
                        best_sharpe, best_t = sh, th
        fit_m = _window_book(oos_c, best_t, years_oos)
        fix_m = _window_book(oos_c, pb.live_threshold, years_oos)
        rows.append({
            "is_end_mo": start, "oos": f"{start:.0f}-{end:.0f}mo",
            "is_trades": len(is_c), "fit_th": best_t,
            # No IS window cleared MIN_IS_TRADES: best_t is the
            # live threshold, NOT a fit.  Labelling it FIT
            # dressed the fixed config up as walk-forward
            # evidence.
            "fit_fallback": best_sharpe is None,
            "oos_years": years_oos,
            "oos_trades_fit": fit_m["trades"],
            "oos_ret_fit": fit_m["return_pct"],
            "oos_pf_fit": fit_m["pf"],
            "oos_trades_fix": fix_m["trades"],
            "oos_ret_fix": fix_m["return_pct"],
            "oos_pf_fix": fix_m["pf"],
            "oos_book_fit": fit_m["trades_list"],
        })
        start += step_months
    return rows




def _ascii_int(text):
    """CLI int, ASCII spelling only: int() also accepts unicode
    digits and underscores (scripts7c)."""
    body = text[1:] if text[:1] in ("+", "-") else text
    if not body or len(body) > 18 or not all(
            "0" <= c <= "9" for c in body):
        raise argparse.ArgumentTypeError(
            f"not an ASCII integer: {text!r}")
    return int(text)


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


def main(argv: list[str] | None = None) -> int:
    if _duplicate_flag(argv, ('--playbook', '--train-months', '--step-months')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(description="walk-forward OOS harness", allow_abbrev=False)
    ap.add_argument("--playbook", type=str, default="all",
                    choices=list(PLAYBOOKS) + ["all"])
    ap.add_argument("--train-months", type=_ascii_int, default=12)
    ap.add_argument("--step-months", type=_ascii_int, default=3)
    args = ap.parse_args(_argv_guard(ap, argv))
    print(_reg_basis.basis_line("walkforward.py"))
    print(_reg_basis.basis_line("walkforward.py", basis="aggregate_oos"))
    print(_reg_basis.basis_line("walkforward.py", basis="in_sample"))
    if not 0 < args.train_months <= 600 \
            or not 0 < args.step_months <= 600:
        print("--train-months/--step-months must be in (0, 600]",
              file=sys.stderr)
        return 2

    df = load_gold_h1()
    if not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.isna().any() or df.index.has_duplicates \
            or not df.index.is_monotonic_increasing:
        print("INCONCLUSIVE: gold frame index is not a sorted, "
              "deduplicated DatetimeIndex — no walk-forward "
              "window exists.")
        return 3
    if len(df) < 2:
        print(f"INCONCLUSIVE: {len(df)} bars — no walk-forward "
              f"window exists.")
        return 3
    total_months = (df.index[-1] - df.index[0]).total_seconds() \
        / 86400.0 / 30.44
    if args.train_months >= total_months:
        # --train-months 999 produced zero OOS windows and rc0:
        # an empty table reading as a pass.
        print(f"INCONCLUSIVE: train window {args.train_months}mo "
              f"covers the whole {total_months:.1f}mo sample — "
              f"zero out-of-sample windows.")
        return 3
    peers = load_peers()
    states = read_and_featurize(df, peers)
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="GC=F")

    names = list(PLAYBOOKS) if args.playbook == "all" else [args.playbook]
    total_oos_trades = 0
    for name in names:
        pb = PLAYBOOKS[name]()
        rows = walkforward(pb, ctx, args.train_months, args.step_months)
        print(f"\n{'=' * 78}\n{name} "
              f"(scope={pb.session_scope}, hunting-ground applied)")
        print(f"{'OOS window':>12} {'IS n':>6} {'fit_th':>7} | "
              f"{'FIT: n':>7} {'ret%':>8} {'PF':>6} | "
              f"{'FIX: n':>7} {'ret%':>8} {'PF':>6}")
        agg = []
        for r in rows:
            agg.extend(r["oos_book_fit"])
            fit_label = (f"{r['fit_th']:.0f}*" if r["fit_fallback"]
                         else f"{r['fit_th']:.0f}")
            print(f"{r['oos']:>12} {r['is_trades']:>6} {fit_label:>7} | "
                  f"{r['oos_trades_fit']:>7} {r['oos_ret_fit']:>+8.2f} "
                  f"{r['oos_pf_fit']:>6.2f} | "
                  f"{r['oos_trades_fix']:>7} {r['oos_ret_fix']:>+8.2f} "
                  f"{r['oos_pf_fix']:>6.2f}")
        # One position at a time across window boundaries too: a
        # trade exiting in the next window cannot overlap that
        # window's first trade in the aggregate book.
        agg.sort(key=lambda o: o.signal.index)
        deduped, free_from = [], -1
        for o in agg:
            if o.signal.index < free_from:
                continue
            deduped.append(o)
            free_from = o.exit_index
        agg = deduped
        total_oos_trades += len(agg)
        if agg:
            m = book_metrics(agg, sum(r["oos_years"] for r in rows))
            agg_label = ("live threshold (no IS fit cleared "
                         f"{MIN_IS_TRADES} trades)"
                         if all(r["fit_fallback"] for r in rows)
                         else "IS-fit thresholds (* = live fallback)")
            print(f"aggregate OOS ({agg_label}): {m['trades']} trades | "
                  f"win {m['win_rate']:.1f}% | PF {m['pf']:.2f} | "
                  f"return {m['return_pct']:+.2f}% | Sharpe {m['sharpe']:.2f}")
        else:
            print("no OOS trades")
    if total_oos_trades == 0:
        print("INCONCLUSIVE: zero out-of-sample trades across "
              "the requested playbook(s) — nothing was measured.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
