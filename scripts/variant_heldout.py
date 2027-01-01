#!/usr/bin/env python3
"""Held-out validation of the sweep_reversal anchor variant.

Variant definition (from experiments/ANCHOR_AUTOPSY.md hunting ground):
  - LONG ONLY (signal.direction == 1)
  - HTF bias alignment == "with-bias" (daily_bias == direction)
  - vol_regime == "expanded"
Everything else is byte-identical to the validated anchor: same scanner
(SweepReversalPlaybook.candidates), same gates (session_scope,
check_context, hunting_ground exclusions), same greedy book at the
validated threshold 60.0, same exits (simulate_signal_v2).

Control: the full anchor, unchanged, on the same held-out window.

Data: XAU/USD H1 2022-01-01 -> 2024-10-01 from Dukascopy (yfinance cannot
serve H1 before ~Oct 2024: 730-day intraday wall). Silver peer XAG/USD
from Dukascopy; dollar peer unavailable (graceful degradation).
This window is SACRED held-out data: no tuning, no parameter changes.

Writes experiments/VARIANT_HELDOUT.md. Each book names its
candidate producer charge proven per population from the
precharged stamp; legacy reports unnamed: re-run.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread_naming import (candidate_outcomes_for,
                           candidate_spread_fields)
from overlap_semantics import overlap_fields

from goldenswing.backtest.harness import book_metrics
from goldenswing.confluence import ConfluenceEngine
from goldenswing.contextmap import context_levels
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks import SweepReversalPlaybook
from goldenswing.playbooks.base import EngineContext

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "experiments" / "VARIANT_HELDOUT.md"


def load_csv(path: Path) -> pd.DataFrame:
    """Held-out bars, validated.  Corrupt/empty/duplicate bars
    used to sail into a HOLDS/KILLED verdict: NaN closes booked
    as no-trades, a 3-bar file printed as '2.75y held-out'."""
    df = pd.read_csv(path, index_col=0, parse_dates=True)
    df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    if df.index.isna().any():
        raise ValueError(f"{path.name}: unparseable timestamps")
    if df.index.has_duplicates:
        raise ValueError(f"{path.name}: duplicate timestamps")
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{path.name}: timestamps "
                         "not increasing (shuffled "
                         "export is lookahead)")
    cols = ["open", "high", "low", "close", "volume"]
    # Exact columns (back9c): a respelled sibling ("Close"
    # beside "close") or a secret-shaped extra column is
    # ambiguous provenance, silently dropped before.
    if list(df.columns) != cols:
        raise ValueError(
            f"{path.name}: columns {list(df.columns)} are not "
            f"exactly {cols}")
    # Future bars are not held-out history, and the claimed
    # tape is H1: daily/dense/off-hour spacing wearing an
    # H1 filename is a different measurement (back9c).
    if len(df) and df.index.max() > pd.Timestamp.now(
            tz="UTC") + pd.Timedelta(days=1):
        raise ValueError(f"{path.name}: future bars")
    if len(df) and ((df.index.minute != 0).any()
                    or (df.index.second != 0).any()):
        raise ValueError(f"{path.name}: bars off the H1 grid")
    if len(df) > 1:
        steps = np.diff(df.index.asi8) / 3_600_000_000_000
        if np.any(steps < 1) or np.any(steps != np.round(steps)) \
                or float(np.median(steps)) != 1.0:
            raise ValueError(
                f"{path.name}: bar spacing is not H1")
    df = df[cols].apply(pd.to_numeric, errors="coerce")
    if df.empty:
        raise ValueError(f"{path.name}: no bars")
    values = df.to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError(f"{path.name}: non-finite OHLCV values")
    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError(f"{path.name}: non-positive prices")
    # scripts9b: instrument scale from the claimed filename —
    # EURUSD tape in the gold file (or gold in the silver
    # file) used to sail into a HOLDS/KILLED verdict.
    _px = df[["open", "high", "low", "close"]]
    if "XAU" in path.name and ((_px < 50).any().any()
                               or (_px > 20000).any().any()):
        raise ValueError(f"{path.name}: not gold-scale bars")
    if "XAG" in path.name and ((_px < 5).any().any()
                               or (_px > 500).any().any()):
        raise ValueError(f"{path.name}: not silver-scale bars")
    if df.columns.duplicated().any():
        raise ValueError(f"{path.name}: duplicate columns")
    if (df["high"] < df[["open", "close", "low"]].max(axis=1)).any() \
            or (df["low"] > df[["open", "close", "high"]].min(axis=1)).any() \
            or (df["volume"] < 0).any():
        raise ValueError(f"{path.name}: high<low or negative volume")
    return df


#: The sacred held-out window this script claims to measure.
HELDOUT_START = pd.Timestamp("2022-01-01", tz="UTC")
HELDOUT_END = pd.Timestamp("2024-10-01", tz="UTC")


def heldout_window_ok(df, silver) -> bool:
    """Provenance of the claimed window (back9c): gold bars
    inside 2022-01-01..2024-10-01 only — development-window
    or future bars graded as held-out are the leak this
    script exists to prevent — and a silver peer covering
    the same window, not some other tape."""
    try:
        if not len(df) or not len(silver):
            return False
        if df.index.min() < HELDOUT_START \
                or df.index.max() >= HELDOUT_END:
            return False
        slack = pd.Timedelta(days=7)
        return bool(silver.index.min() <= df.index.min() + slack
                    and silver.index.max()
                    >= df.index.max() - slack)
    except Exception:  # noqa: BLE001 - unproven provenance
        return False



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying subclasses are dropped and counted,
    never coerced into expectancy or PF; None (invalid/timeout
    simulate) is censored, counted, never silently vanished
    from the denominator story.  |R|>1e6 is corrupt.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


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
    return v if _isfinite(v) else None


def _dir_ok(d):
    return (type(d).__module__ in ("builtins", "numpy") and type(d).__name__ in ("int", "int64", "int32")) and int(d) in (1, -1)


def _idx_ok(i, n):
    return ((type(i).__module__ in ("builtins", "numpy") and type(i).__name__ in ("int", "int64", "int32"))
            and 0 <= int(i) < n)

def build_book(df: pd.DataFrame, peers: dict, variant: bool):
    states = read_and_featurize(df, peers)
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="XAUUSD")
    pb = SweepReversalPlaybook()
    cands = pb.candidates(ctx)
    scoped = []
    for c in cands:
        if pb.session_scope != "any":
            t = c.signal_index
            if (not _idx_ok(t, len(states))
                    or states[t].session != pb.session_scope):
                continue
        if not _idx_ok(c.signal_index, len(states)) \
                or not _dir_ok(c.direction):
            continue
        try:
            ok, _ = pb.check_context(c, ctx)
        except Exception:  # noqa: BLE001, S112 - gate fails closed
            continue
        if not ok:
            continue
        if pb.hunting_ground.excluded:
            try:
                lv = context_levels(states, c.signal_index,
                                    c.direction)
            except Exception:  # noqa: BLE001, S112 - fails closed
                continue
            if any(lv.get(d) == l
                   for d, l in pb.hunting_ground.excluded):
                continue
        if variant:
            try:
                lv = context_levels(states, c.signal_index,
                                    c.direction)
            except Exception:  # noqa: BLE001, S112 - fails closed
                continue
            if c.direction != 1:
                continue
            if lv.get("htf") != "with-bias":
                continue
            if lv.get("vol_regime") != "expanded":
                continue
        scoped.append(c)
    outs = [c.outcome for c in scoped]
    book = ConfluenceEngine._greedy(outs, pb.live_threshold)
    return book, states, years, len(cands), len(scoped)


def frame(book, df, states):
    rows = []
    for o in sorted(book, key=lambda x: x.signal.index):
        t = o.signal.index
        if not _idx_ok(t, len(df)) or not _dir_ok(o.signal.direction):
            continue
        if _fin(o.r_net) is None:
            continue
        lv = context_levels(states, t, o.signal.direction)
        rows.append({
            "time": df.index[t],
            "year": df.index[t].year,
            "r": o.r_net,
            "win": o.r_net > 0,
            "regime": lv.get("vol_regime"),
            "session": lv.get("session"),
            "exit": getattr(o, "exit_reason", "?"),
        })
    return pd.DataFrame(rows)


#: Below this the held-out window cannot support a verdict
#: either way (the real window is ~16k H1 bars).
MIN_HELDOUT_BARS = 1000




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
        return f"--out {out} is a symlink or under a symlinked directory"
    if out.exists():
        if not out.is_file():
            return f"--out {out} exists and is not a regular file"
        if out.stat().st_nlink > 1:
            return f"--out {out} is a hardlink"
    return None



def _write_report(out, text, *, measured) -> int:
    """Write only a measured report; a zero/thin sample must
    not overwrite the previous report (scripts7c)."""
    if not measured:
        print("INCONCLUSIVE: below the measured-sample bar — "
              "report not overwritten")
        return 3
    refusal = _out_refusal(out)
    if refusal is not None:
        print(refusal + " — refusing", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    refusal = _out_refusal(out)
    if refusal is not None:
        print(refusal + " — refusing", file=sys.stderr)
        return 2
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {out}", flush=True)
    return 0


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


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional echo and
    non-list/non-str crash in duplicate-only parse_args
    (hostile18)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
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
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--out',)):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    # argv used to be ignored: --help ran the full held-out
    # measurement and overwrote VARIANT_HELDOUT.md.
    ap = _Parser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--out", default=str(OUT),
                    help="report path (default: "
                         "experiments/VARIANT_HELDOUT.md)")
    args = ap.parse_args(_argv_guard(ap, argv))
    if not str(args.out).strip():
        print("--out must not be blank", file=sys.stderr)
        return 2
    out = Path(args.out)
    refusal = _out_refusal(out)
    if refusal is not None:
        print(refusal + " — refusing", file=sys.stderr)
        return 2
    try:
        df = load_csv(REPO / "data" / "XAU_H1_2022_2024.csv")
        silver = load_csv(REPO / "data" / "XAG_H1_2022_2024.csv")
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot load held-out data: {exc}", file=sys.stderr)
        return 2
    if len(df) < MIN_HELDOUT_BARS:
        print(f"INCONCLUSIVE: {len(df)} gold bars below the "
              f"{MIN_HELDOUT_BARS}-bar floor — no held-out "
              "verdict is possible on this sample.")
        return 3
    if not heldout_window_ok(df, silver):
        print("INCONCLUSIVE: bars are outside the claimed "
              "2022-01-01..2024-10-01 held-out window (or "
              "the silver peer does not cover it) — no "
              "held-out verdict on other tape.")
        return 3
    peers = {"silver": silver, "dollar": None}
    print(f"gold: {df.shape} {df.index[0]} -> {df.index[-1]}", flush=True)
    print(f"silver: {silver.shape}", flush=True)

    # sanity: OHLC integrity + gap check
    bad = df[(df["high"] < df["low"]) | (df["high"] < df[["open", "close"]].max(axis=1)) |
             (df["low"] > df[["open", "close"]].min(axis=1))]
    print(f"bad OHLC bars: {len(bad)}", flush=True)
    gaps = df.index.to_series().diff().dropna()
    big = gaps[gaps > pd.Timedelta(hours=72)]
    print(f"gaps > 72h (beyond weekends): {len(big)}", flush=True)
    if len(big):
        print(big.head(10).to_string())

    results = {}
    for name, variant in [("control", False), ("variant", True)]:
        book, states, years, n_cands, n_scoped = build_book(df, peers, variant)
        m = book_metrics(book, years)
        fr = frame(book, df, states)
        basis = candidate_spread_fields(candidate_outcomes_for(
            [o.r_net for o in book], list(book)))
        # Greedy book: entry at the previous exit bar is
        # allowed, which is NOT exit_bar_v1.
        basis.update(overlap_fields(
            "population",
            "sequential_entry_at_or_after_exit_v1"))
        results[name] = (m, fr, basis)
        print(f"{name}: cands={n_cands} scoped={n_scoped} "
              f"trades={m['trades']} net={m['return_pct']:+.2f}% "
              f"PF={m['pf']:.2f} win={m['win_rate']:.1f}% "
              f"avgR={m['avg_r']:+.3f}", flush=True)

    lines = []
    a = lines.append
    a("# Variant Held-Out Validation — sweep_reversal long/with-bias/expanded")
    a("")
    a(f"**Data:** XAU/USD H1, Dukascopy, {df.index[0].date()} → "
      f"{df.index[-1].date()} "
      f"({len(df)} bars, {(df.index[-1]-df.index[0]).days/365.25:.2f}y). "
      "yfinance cannot serve H1 before ~Oct 2024 (730-day intraday wall), "
      "so the task's 2022–2024 GC=F request was fulfilled with the same "
      "underlying market (spot XAU/USD vs GC=F futures — spreads/rolls "
      "differ slightly, price action tracks). Silver peer XAG/USD from "
      "Dukascopy; dollar peer unavailable (graceful degradation, "
      "documented). No overlap with the 2024-10→2026-10 development window.")
    a("")
    a("**Variant definition** (from ANCHOR_AUTOPSY.md hunting ground): "
      "LONG ONLY + HTF bias alignment == 'with-bias' + vol_regime == "
      "'expanded'. Scanner, gates, greedy book at validated threshold 60.0, "
      "and exits are byte-identical to the validated anchor. The ONLY "
      "changes are the three context restrictions.")
    a("")
    a("## Headline")
    a("")
    a("| Book | Trades | Net % | PF | Win% | Avg R | MaxDD% |")
    a("|---|---|---:|---:|---:|---:|---:|")
    for name in ("control", "variant"):
        m, _, _basis = results[name]
        a(f"| {name} | {m['trades']} | {m['return_pct']:+.2f} | "
          f"{m['pf']:.2f} | {m['win_rate']:.1f} | {m['avg_r']:+.3f} | "
          f"{m['max_dd_pct']:.1f} |")
    a("")
    a("")
    for name in ("control", "variant"):
        _m, _fr, basis = results[name]
        a(f"**{name} spread basis** (book-level clean-R outcomes, "
          f"may exceed measurable trades; "
          f"subsets below inherit this book, not a per-subset "
          f"uniform claim): spread_precharged_total={basis['spread_precharged_total']} "
          f"spread_source={basis['spread_source']} "
          f"min={basis['spread_precharged_total_min']} "
          f"max={basis['spread_precharged_total_max']} "
          f"stamped={basis['spread_stamped_n']} "
          f"unstamped={basis['spread_unstamped_n']} "
          f"junk={basis['spread_junk_n']} "
          f"incoherent={basis['spread_incoherent_n']} "
          f"unverified={basis['spread_unverified_n']} "
          f"open={basis['spread_open_mark_n']} "
          f"data_end={basis['spread_data_end_mark_n']} "
          f"excluded_nonclean={basis['spread_excluded_nonclean_n']}")
    for name in ("control", "variant"):
        m, fr, _basis = results[name]
        a(f"## {name} — by year")
        a("")
        a("| Year | Trades | Net R | Avg R | Win% |")
        a("|---|---:|---:|---:|---:|")
        for yr, g in fr.groupby("year"):
            a(f"| {yr} | {len(g)} | {g['r'].sum():+.1f} | "
              f"{g['r'].mean():+.3f} | {g['win'].mean()*100:.0f} |")
        a("")
        a(f"## {name} — by regime")
        a("")
        a("| Regime | Trades | Net R | Avg R | Win% |")
        a("|---|---:|---:|---:|---:|")
        for rg, g in fr.groupby("regime"):
            a(f"| {rg} | {len(g)} | {g['r'].sum():+.1f} | "
              f"{g['r'].mean():+.3f} | {g['win'].mean()*100:.0f} |")
        a("")
        a(f"## {name} — by session")
        a("")
        a("| Session | Trades | Net R | Avg R | Win% |")
        a("|---|---:|---:|---:|---:|")
        for ss, g in fr.groupby("session"):
            a(f"| {ss} | {len(g)} | {g['r'].sum():+.1f} | "
              f"{g['r'].mean():+.3f} | {g['win'].mean()*100:.0f} |")
        a("")
    m_v, fr_v, _bv = results["variant"]
    m_c, fr_c, _bc = results["control"]
    a("## Verdict")
    a("")
    if m_v["trades"] >= 50 and m_v["avg_r"] > 0 and m_v["pf"] > 1.2:
        a(f"**VARIANT HOLDS on held-out data.** {m_v['trades']} trades "
          f"(≥50-trade bar cleared), avg {m_v['avg_r']:+.3f}R/trade, "
          f"PF {m_v['pf']:.2f}. The hunting ground replicates outside the "
          "development window. Next: paper-loop sleeve candidacy per the "
          "promotion rules (live_signal parity, 50-trade bar already met "
          "here — paper OOS still required before demo).")
    elif m_v["trades"] >= 50:
        a(f"**VARIANT KILLED AS TESTED.** {m_v['trades']} trades clear the "
          f"count bar, but the edge did not hold: avg {m_v['avg_r']:+.3f}R, "
          f"PF {m_v['pf']:.2f}. The hunting ground does not replicate on "
          "2022–2024 data. No variant, no promotion.")
    else:
        a(f"**VARIANT INCONCLUSIVE — below the 50-trade bar.** Only "
          f"{m_v['trades']} trades on the held-out window "
          f"(avg {m_v['avg_r']:+.3f}R, PF {m_v['pf']:.2f}). Cannot promote "
          "or kill on this count; the hunting ground is too thin to "
          "validate here.")
    a("")
    a("Control (full anchor, unchanged) on the same window: "
      f"{m_c['trades']} trades, {m_c['return_pct']:+.2f}%, PF {m_c['pf']:.2f}, "
      f"avg {m_c['avg_r']:+.3f}R — for the 'does the whole thing work here' "
      "question.")
    a("")
    a("**Method notes:** no tuning was performed against this window; all "
      "parameters are the validated anchor's. Spot-vs-futures and "
      "missing-dollar-peer are the documented deviations from the "
      "development setup.")
    return _write_report(out, "\n".join(lines) + "\n",
                         measured=m_v["trades"] >= 50)


if __name__ == "__main__":
    raise SystemExit(main())
