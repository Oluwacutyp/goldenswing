#!/usr/bin/env python3
"""Held-out validation of the two surviving sleeves on 2022-2024 data.

  - fvg_midline: exact validated scanner, gates (incl. the trend-down
    hunting-ground exclusion), fixed-2R exits. Unfiltered book.
  - trendline_retest: exact validated scanner + gates, Phase-2 exits.
    Base book (unfiltered) is primary. The promoted +4 trap confluence
    bonus is a RANKING input (same convention as the salvage: it affects
    same-bar ranking, not book membership), so its held-out test is the
    trap subset map + the boost_only filter book as a labeled secondary.

Data: XAU/USD H1 2022-01-01 -> 2024-10-01 from Dukascopy (yfinance cannot
serve H1 before ~Oct 2024: 730-day intraday wall). Silver peer XAG/USD
from Dukascopy; dollar peer unavailable (graceful degradation).
This window is SACRED held-out data: no tuning, no parameter changes.
Validated baselines (development window 2024-10->2026-10):
  fvg_midline      48 trades / +34.61% / PF 2.47
  trendline_retest 61 trades / +15.40% / PF 1.43

Writes experiments/SLEEVES_HELDOUT.md.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.harness import book_metrics
from goldenswing.contextmap import context_levels
from goldenswing.features.engine import read_and_featurize
from goldenswing.features.traps import compute_trap_features
from goldenswing.playbooks import FVGMidlinePlaybook, TrendlineRetestPlaybook
from goldenswing.playbooks.base import EngineContext

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "experiments" / "SLEEVES_HELDOUT.md"



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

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


def gated_candidates(pb, ctx):
    """Validated scanner + the engine's own context gates (session scope,
    check_context tripwire, hunting-ground exclusions). Mirrors
    scripts/variant_heldout.py::build_book exactly."""
    states = ctx.states
    cands = pb.candidates(ctx)
    scoped = []
    for c in cands:
        # Forged index/direction used to wrap into the frame or
        # crash context_levels; a gate that cannot read the
        # candidate fails it (walkforward convention).
        if not _idx_ok(c.signal_index, len(states)) \
                or not _dir_ok(c.direction):
            continue
        if pb.session_scope != "any" \
                and states[c.signal_index].session != pb.session_scope:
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
        scoped.append(c)
    return cands, scoped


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
            "side": "long" if o.signal.direction == 1 else "short",
            "exit": getattr(o, "exit_reason", "?"),
        })
    return pd.DataFrame(rows)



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


def _flag(v):
    """Trap flag: only True / finite 1 counts.  NaN, 'false',
    2.0, None are all False -- never truthiness."""
    if v is True or type(v).__name__ == "bool_" and bool(v):
        return True
    return _fin(v) == 1.0

def _dir_flags(row: pd.Series, direction: int) -> dict:
    if not _dir_ok(direction):
        return {"boost": False, "oppose": False}
    long = int(direction) > 0
    return {
        "boost": _flag(row["trap_boost_long"] if long
                       else row["trap_boost_short"]),
        "oppose": _flag(row["trap_boost_short"] if long
                        else row["trap_boost_long"]),
    }


def trap_subset_map(book, trap_df) -> dict:
    """Baseline book trades grouped by trap state at the ENTRY bar
    (salvage §3a convention)."""
    groups: dict[str, list[float]] = {"boost": [], "oppose": [],
                                      "neutral": []}
    dropped = 0
    for o in book:
        if (not _idx_ok(o.entry_index, len(trap_df))
                or not _dir_ok(o.signal.direction)):
            dropped += 1
            continue
        f = _dir_flags(trap_df.iloc[o.entry_index], o.signal.direction)
        if f["boost"]:
            groups["boost"].append(o.r_net)
        elif f["oppose"]:
            groups["oppose"].append(o.r_net)
        else:
            groups["neutral"].append(o.r_net)

    def summ(rs):
        clean, _nf, _cen = _finite_rs(rs)
        arr = np.array(clean, dtype=float)
        return {"n": int(len(arr)), "nonfinite": _nf,
                "censored": _cen,
                "avg_r": float(arr.mean()) if len(arr) else 0.0,
                "win_rate": float(np.mean(arr > 0) * 100) if len(arr) else 0.0,
                "total_r": float(arr.sum()) if len(arr) else 0.0}

    out = {k: summ(v) for k, v in groups.items()}
    out["dropped_out_of_range"] = dropped
    return out


def table(fr: pd.DataFrame, col: str) -> list[str]:
    out = []
    for key, g in fr.groupby(col):
        out.append(f"| {key} | {len(g)} | {g['r'].sum():+.1f} | "
                   f"{g['r'].mean():+.3f} | {g['win'].mean()*100:.0f} |")
    return out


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
    (hostile19)."""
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
    # measurement and overwrote SLEEVES_HELDOUT.md.
    ap = _Parser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--out", default=str(OUT),
                    help="report path (default: "
                         "experiments/SLEEVES_HELDOUT.md)")
    args = ap.parse_args(_argv_guard(ap, argv))
    print(_reg_basis.basis_line("sleeves_heldout.py"))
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
    bad = df[(df["high"] < df["low"])]
    print(f"bad OHLC bars: {len(bad)}", flush=True)

    states = read_and_featurize(df, peers)
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="XAUUSD")

    results = {}
    for pb in (FVGMidlinePlaybook(), TrendlineRetestPlaybook()):
        raw, scoped = gated_candidates(pb, ctx)
        book = [c.outcome for c in scoped]  # sleeves unfiltered (thr 0)
        m = book_metrics(book, years)
        fr = frame(book, df, states)
        results[pb.name] = {"m": m, "fr": fr, "n_raw": len(raw),
                            "n_scoped": len(scoped), "book": book}
        print(f"{pb.name}: raw={len(raw)} scoped={len(scoped)} "
              f"trades={m['trades']} net={m['return_pct']:+.2f}% "
              f"PF={m['pf']:.2f} win={m['win_rate']:.1f}% "
              f"avgR={m['avg_r']:+.3f}", flush=True)

    # trap treatment for trendline_retest (held-out test of the bonus premise)
    print("computing trap features ...", flush=True)
    trap_df = compute_trap_features(df)
    assert len(trap_df) == len(df)
    tl_book = results["trendline_retest"]["book"]
    tl_map = trap_subset_map(tl_book, trap_df)
    boost_book = [o for o in tl_book
                  if _idx_ok(o.entry_index, len(trap_df)) and
                  _dir_flags(trap_df.iloc[o.entry_index],
                             o.signal.direction)["boost"]]
    m_boost = book_metrics(boost_book, years)
    print(f"trendline boost_only: trades={m_boost['trades']} "
          f"net={m_boost['return_pct']:+.2f}% PF={m_boost['pf']:.2f} "
          f"avgR={m_boost['avg_r']:+.3f}", flush=True)

    lines = []
    lines.append(_reg_basis.basis_line("sleeves_heldout.py"))
    a = lines.append
    a("# Sleeves Held-Out Validation — fvg_midline + trendline_retest")
    a("")
    a(f"**Data:** XAU/USD H1, Dukascopy, {df.index[0].date()} → "
      f"{df.index[-1].date()} "
      f"({len(df)} bars, {(df.index[-1]-df.index[0]).days/365.25:.2f}y). "
      "yfinance cannot serve H1 before ~Oct 2024 (730-day intraday wall), "
      "so the 2022–2024 window uses the same underlying market as spot "
      "(GC=F futures vs spot XAU/USD — spreads/rolls differ slightly, "
      "price action tracks). Silver peer XAG/USD from Dukascopy; dollar "
      "peer unavailable (graceful degradation, documented). Zero overlap "
      "with the 2024-10→2026-10 development window. "
      "**No tuning was performed against this window** — all parameters "
      "are the validated ones, byte-identical.")
    a("")
    a("## Headline")
    a("")
    a("| Sleeve | Trades | Net % | PF | Win% | Avg R | MaxDD% |")
    a("|---|---|---:|---:|---:|---:|---:|")
    for name in ("fvg_midline", "trendline_retest"):
        m = results[name]["m"]
        a(f"| {name} | {m['trades']} | {m['return_pct']:+.2f} | "
          f"{m['pf']:.2f} | {m['win_rate']:.1f} | {m['avg_r']:+.3f} | "
          f"{m['max_dd_pct']:.1f} |")
    a("")
    a("Development-window baselines for comparison: fvg_midline 48 / "
      "+34.61% / PF 2.47 · trendline_retest 61 / +15.40% / PF 1.43.")
    a("")
    for name in ("fvg_midline", "trendline_retest"):
        m = results[name]["m"]
        fr = results[name]["fr"]
        a(f"## {name} — by year")
        a("")
        a("| Year | Trades | Net R | Avg R | Win% |")
        a("|---|---:|---:|---:|---:|")
        a("\n".join(table(fr, "year")) if len(fr) else "| — | 0 | — | — | — |")
        a("")
        a(f"## {name} — by regime")
        a("")
        a("| Regime | Trades | Net R | Avg R | Win% |")
        a("|---|---:|---:|---:|---:|")
        a("\n".join(table(fr, "regime")) if len(fr)
          else "| — | 0 | — | — | — |")
        a("")
        a(f"## {name} — by session")
        a("")
        a("| Session | Trades | Net R | Avg R | Win% |")
        a("|---|---:|---:|---:|---:|")
        a("\n".join(table(fr, "session")) if len(fr)
          else "| — | 0 | — | — | — |")
        a("")
        a(f"## {name} — by side")
        a("")
        a("| Side | Trades | Net R | Avg R | Win% |")
        a("|---|---:|---:|---:|---:|")
        a("\n".join(table(fr, "side")) if len(fr)
          else "| — | 0 | — | — | — |")
        a("")

    a("## trendline_retest — trap treatment (held-out test of the +4 bonus premise)")
    a("")
    a("The promoted +4 bonus is a RANKING input (same-bar conflicts), not "
      "a filter — on a standalone book it cannot change membership. Its "
      "held-out test is the trap subset map (salvage §3a convention, "
      "trap state at the entry bar):")
    a("")
    a("| Trap state | n | Avg R | Win% | Total R |")
    a("|---|---:|---:|---:|---:|")
    for k in ("boost", "oppose", "neutral"):
        s = tl_map[k]
        a(f"| {k} | {s['n']} | {s['avg_r']:+.3f} | {s['win_rate']:.0f} | "
          f"{s['total_r']:+.1f} |")
    a("")
    a("Secondary (labeled, NOT the promoted convention): boost_only filter "
      f"book → {m_boost['trades']} trades, {m_boost['return_pct']:+.2f}%, "
      f"PF {m_boost['pf']:.2f}, avg {m_boost['avg_r']:+.3f}R.")
    a("")

    a("## Verdicts")
    a("")
    for name, dev_trades, dev_note in (
            ("fvg_midline", 48, "+34.61% / PF 2.47"),
            ("trendline_retest", 61, "+15.40% / PF 1.43")):
        m = results[name]["m"]
        if m["trades"] >= 50 and m["avg_r"] > 0 and m["pf"] > 1.2:
            a(f"**{name}: HOLDS on held-out data.** {m['trades']} trades, "
              f"avg {m['avg_r']:+.3f}R/trade, PF {m['pf']:.2f} "
              f"(dev baseline {dev_trades} / {dev_note}). The edge "
              "replicates outside the development window.")
        elif m["trades"] >= 50:
            a(f"**{name}: KILLED AS TESTED.** {m['trades']} trades clear "
              f"the count bar, but the edge did not replicate: avg "
              f"{m['avg_r']:+.3f}R, PF {m['pf']:.2f} (dev baseline "
              f"{dev_trades} / {dev_note}).")
        elif m["trades"] > 0:
            a(f"**{name}: INCONCLUSIVE — below the 50-trade bar.** Only "
              f"{m['trades']} trades on the held-out window "
              f"(avg {m['avg_r']:+.3f}R, PF {m['pf']:.2f}; dev baseline "
              f"{dev_trades} / {dev_note}). Cannot promote or kill on "
              "this count.")
        else:
            a(f"**{name}: NO TRADES on held-out data.** The scanner fired "
              f"zero validated setups in the window (dev baseline {dev_trades} "
              f"/ {dev_note}). The sleeve's contexts did not occur here — "
              "neither a kill nor a hold, but no evidence either.")
    a("")
    a("**Method notes:** scanner, gates, exits, and booking are the "
      "validated ones, unchanged. Spot-vs-futures and missing-dollar-peer "
      "are the documented deviations from the development setup. The "
      "paper loop is unaffected by these verdicts — it keeps earning "
      "live OOS evidence either way.")
    measured = any(results[n]["m"]["trades"] >= 50
                   for n in ("fvg_midline", "trendline_retest"))
    return _write_report(out, "\n".join(lines) + "\n",
                         measured=measured)


if __name__ == "__main__":
    raise SystemExit(main())
