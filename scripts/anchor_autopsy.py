#!/usr/bin/env python3
"""Anchor autopsy: where did sweep_reversal's edge live and die?

Diagnosis only — no tuning, no parameter changes.  Rebuilds the anchor's
full-sample traded book at the validated threshold (60.0) and breaks it
down by time, session, regime, HTF, AMD phase, side, weekday, with
direction-vs-timing (MFE) and trap-intelligence overlap.

Writes experiments/ANCHOR_AUTOPSY.md.
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import sys
import tempfile
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import load_gold_h1, load_peers
from goldenswing.backtest.harness import book_metrics
from goldenswing.confluence import ConfluenceEngine
from goldenswing.contextmap import DIMENSIONS, context_levels
from goldenswing.features.engine import read_and_featurize
from goldenswing.features.traps import compute_trap_features
from goldenswing.playbooks import SweepReversalPlaybook
from goldenswing.playbooks.base import EngineContext

OUT = Path(__file__).resolve().parents[1] / "experiments" / "ANCHOR_AUTOPSY.md"



from math import isfinite as _isfinite



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _exact_number(x) -> bool:
    if type(x) in (int, float):
        return True
    return (type(x).__module__ == "numpy"
            and type(x).__name__ in (
                "float64", "float32", "int64", "int32"))


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying-subclass are dropped and counted,
    never coerced into expectancy or PF; None is censored,
    counted, never silently vanished.  |R| > 1e6 is corrupt.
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
    """Finite float or None; exact stored types only
    (scripts7a: float() read a lying subclass/__float__/
    Decimal claim as the measurement, and float(10**400)
    crashed with OverflowError)."""
    if type(x) is float:
        v = x
    elif type(x) is int:
        if abs(x) > 10 ** 18:
            return None
        v = float(x)
    elif (type(x).__module__ == "numpy"
            and type(x).__name__ in (
                "float64", "float32", "int64", "int32")):
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    # Exact types: a class NAMED int64 with a lying __int__
    # passed the old type-name check (scripts7a).
    if type(d) is int:
        return d in (1, -1)
    return (type(d).__module__ == "numpy"
            and type(d).__name__ in ("int64", "int32")
            and int(d.item()) in (1, -1))


def _idx_ok(i, n):
    if type(i) is int:
        v = i
    elif (type(i).__module__ == "numpy"
            and type(i).__name__ in ("int64", "int32")):
        v = int(i.item())
    else:
        return False
    return type(n) is int and 0 <= v < n

def _avg(values) -> str:
    """Mean R of a possibly-empty group: n/a, never nan."""
    clean, _nf, _cen = _finite_rs(list(values))
    if not clean:
        return "n/a"
    mean = sum(clean) / len(clean)
    return f"{mean:+.3f}" if _isfinite(mean) else "n/a"


def _pct(values) -> str:
    vals = list(values)
    if not vals:
        return "n/a"
    # Only a real flag counts: the strings "false"/"0" are
    # truthy and read as wins before.
    hits = sum(1 for v in vals
               if v is True or (type(v) in (int, float)
                                and v == 1)
               or (type(v).__module__ == "numpy"
                   and type(v).__name__ == "bool_" and bool(v)))
    return f"{hits / len(vals) * 100:.0f}"


def _cell(value) -> str:
    """One markdown table cell: data-born labels (exit reasons,
    context levels) must not inject rows or forge sections."""
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", str(value))
    text = re.sub(r"\x1b.", "", text)
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    text = " ".join(text.split()).strip()[:120]
    text = text.replace("|", "\\|").replace("`", "'")
    # A cell opening =/+/-/@ is a spreadsheet formula when the
    # table is pasted into a sheet, never a label.
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def _write_out(path, text: str) -> None:
    """Atomic write, never through a symlink (target/ancestor)."""
    path = Path(path)
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"refusing to write through symlink: {path}")
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not stat.S_ISREG(mode):
        raise ValueError(f"refusing to replace non-regular {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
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
    _ap = _Parser(allow_abbrev=False,
        description="Anchor autopsy (diagnosis only).")
    _ap.parse_args(_argv_guard(
        _ap, argv if argv is not None else []))
    print(_reg_basis.basis_line("anchor_autopsy.py"))
    df = load_gold_h1()
    try:
        ohlc = (df[["open", "high", "low", "close"]]
                .to_numpy(dtype=float)
                if df is not None and all(
                    c in df.columns
                    for c in ("open", "high", "low", "close"))
                and not df.columns.duplicated().any()
                else None)
    except (ValueError, TypeError, AttributeError):
        ohlc = None
    if df is None or len(df) < 2 or ohlc is None \
            or not df.index.is_monotonic_increasing \
            or not np.all(np.isfinite(ohlc)) \
            or not np.all(ohlc > 0):
        print("INCONCLUSIVE: H1 data missing/short/non-monotonic — "
              "no autopsy is stated and the previous report is "
              "left untouched.")
        return 3
    peers = load_peers()
    states = read_and_featurize(df, peers)
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    if not _isfinite(years) or years <= 0:
        print("INCONCLUSIVE: data span is not a positive duration.")
        return 3
    ctx = EngineContext(df=df, states=states, years=years, instrument="GC=F")
    pb = SweepReversalPlaybook()

    # ---- candidates + the same three gates walkforward applies
    cands = pb.candidates(ctx)
    hg = pb.hunting_ground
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
        ok, _ = pb.check_context(c, ctx)
        if not ok:
            continue
        if hg.excluded:
            lv = context_levels(states, c.signal_index, c.direction)
            if any(lv.get(d) == l for d, l in hg.excluded):
                continue
        scoped.append(c)
    print(f"candidates: {len(cands)}, after gates: {len(scoped)}")

    # ---- traded book at the validated threshold (full sample)
    if _fin(pb.live_threshold) is None:
        print("INCONCLUSIVE: live_threshold is not finite.")
        return 3
    outs = [c.outcome for c in scoped]
    book = ConfluenceEngine._greedy(outs, pb.live_threshold)
    if not book:
        print("INCONCLUSIVE: zero traded outcomes at the validated "
              "threshold — no autopsy is stated and the previous "
              "report is left untouched.")
        return 3
    m = book_metrics(book, years)
    if _fin(m.get("return_pct")) is None \
            or type(m.get("trades")) is not int \
            or m["trades"] <= 0:
        print("INCONCLUSIVE: book metrics are not finite/positive.")
        return 3
    pf_txt = (f"{m['pf']:.2f}" if _fin(m.get("pf")) is not None
              else "n/a")
    print(f"traded: {m['trades']} trades, return {m['return_pct']:+.2f}%, "
          f"PF {pf_txt}")

    # ---- per-trade frame
    O = df["open"].to_numpy(float); H = df["high"].to_numpy(float)
    L = df["low"].to_numpy(float)
    t0 = df.index[0]
    months = (df.index - t0).days / 30.44
    trap = compute_trap_features(df)
    bait_cols = [c for c in trap.columns if c.startswith("bait_")]
    sfp_cols = [c for c in trap.columns if "sfp" in c.lower()]

    rows = []
    excluded = 0
    for o in sorted(book, key=lambda x: x.signal.index):
        t = o.signal.index
        d = o.signal.direction
        if (not _idx_ok(t, len(df)) or not _dir_ok(d)
                or not _idx_ok(o.entry_index, len(df))
                or not _idx_ok(o.exit_index, len(df))
                or o.exit_index < o.entry_index
                or _fin(o.signal.invalidation) is None
                or _fin(o.r_net) is None):
            excluded += 1
            continue
        entry_px = O[o.entry_index]
        if _fin(entry_px) is None or not float(entry_px) > 0:
            excluded += 1
            continue
        risk = abs(entry_px - o.signal.invalidation)
        if not _isfinite(risk) or risk <= 0:
            # Zero risk fabricated MFE 0.0 ("never went
            # anywhere") for a trade whose R is undefined.
            excluded += 1
            continue
        window = (H[o.entry_index:o.exit_index + 1] if d == 1
                  else L[o.entry_index:o.exit_index + 1])
        if len(window) == 0 or not np.all(np.isfinite(window)):
            excluded += 1
            continue
        # MFE in R over the holding period
        if d == 1:
            mfe = float(np.max(d * (H[o.entry_index:o.exit_index + 1] - entry_px) / risk)) if risk > 0 else 0.0
        else:
            mfe = float(np.max(d * (entry_px - L[o.entry_index:o.exit_index + 1]) / risk)) if risk > 0 else 0.0
        ctx_lv = context_levels(states, t, d)
        ts = df.index[t]
        def _flag(v):
            return v is True or _fin(v) == 1.0
        bait = any(_flag(trap[c].iloc[t]) for c in bait_cols)
        sfp = any(_flag(trap[c].iloc[t]) for c in sfp_cols)
        rows.append({
            "month": float(months[t]),
            "month_idx": int(months[t]),
            "ts": ts,
            "side": "long" if d == 1 else "short",
            "r": float(o.r_net),
            "win": float(o.r_net) > 0,
            "exit": o.exit_reason,
            "hold": o.hold_bars,
            "mfe": mfe,
            "partial": o.partial_taken,
            "wicked": o.wicked_inv is True,
            "bait": bait,
            "sfp": sfp,
            **{f"ctx_{k}": v for k, v in ctx_lv.items()},
        })
    if not rows:
        print(f"INCONCLUSIVE: every traded outcome was excluded "
              f"as degenerate ({excluded} excluded) — no autopsy "
              "is stated.")
        return 3
    if excluded:
        print(f"excluded {excluded} degenerate outcome(s) "
              "(non-finite R / zero risk / bad bars)")
    T = pd.DataFrame(rows)
    T["half"] = np.where(T["month"] < 12, "H1 (mo 0-12)", "H2 (mo 12-24)")

    L = []
    L.append(_reg_basis.basis_line("anchor_autopsy.py"))
    A = L.append
    A("# Anchor Autopsy — sweep_reversal\n")
    pf_txt = (f"{m['pf']:.2f}" if _fin(m.get("pf")) is not None
              else "n/a")
    A(f"_Data: {len(df)} H1 bars, {df.index[0].date()} → {df.index[-1].date()} "
      f"({years:.2f}y). Traded book at validated threshold "
      f"{pb.live_threshold:.0f}: **{m['trades']} trades, "
      f"{m['return_pct']:+.2f}%, PF {pf_txt}**._\n")
    if excluded:
        A(f"_{excluded} degenerate outcome(s) excluded "
          "(non-finite R / zero risk / bad bars)._\n")

    # ---- 1. monthly equity
    A("## 1. Where it broke — monthly\n")
    A("| Month | n | R | Win% |")
    A("|---|---:|---:|---:|")
    mg = T.groupby("month_idx").agg(n=("r", "size"), R=("r", "sum"),
                                    w=("win", "mean"))
    for i, r in mg.iterrows():
        A(f"| {i} ({(t0 + pd.offsets.MonthBegin(i)).date() if False else ''}"
          f"{(df.index[0] + pd.DateOffset(months=i)).strftime('%Y-%m')}) "
          f"| {int(r['n'])} | {r['R']:+.1f} | {r['w'] * 100:.0f} |")
    h1 = T[T["half"].str.startswith("H1")]["r"]
    h2 = T[T["half"].str.startswith("H2")]["r"]
    A(f"\n**H1 (mo 0–12): {len(h1)} trades, {h1.sum():+.1f}R, "
      f"avg {_avg(h1)}R/trade, win {_pct(h1.gt(0))}%**")
    A(f"**H2 (mo 12–24): {len(h2)} trades, {h2.sum():+.1f}R, "
      f"avg {_avg(h2)}R/trade, win {_pct(h2.gt(0))}%**\n")

    # cliff vs decay: cumulative R by month + first negative quarter
    A("Monthly cumulative R: " + ", ".join(
        f"{int(i)}:{v:+.0f}" for i, v in mg["R"].cumsum().items()) + "\n")

    # ---- 2..7 dimension tables with half splits
    def cell_table(col: str, title: str):
        A(f"## {title}\n")
        A("| Level | n | avgR | Win% | H1 n/avgR | H2 n/avgR |")
        A("|---|---:|---:|---:|---|---|")
        for lvl, g in T.groupby(col):
            g1 = g[g["half"].str.startswith("H1")]
            g2 = g[g["half"].str.startswith("H2")]
            A(f"| {_cell(lvl)} | {len(g)} | {_avg(g['r'])} | "
              f"{_pct(g['win'])} | "
              f"{len(g1)}/{_avg(g1['r'])} | "
              f"{len(g2)}/{_avg(g2['r'])} |")
        A("")

    cell_table("ctx_session", "2. Session")
    cell_table("ctx_vol_regime", "3. Volatility regime")
    cell_table("ctx_trend", "4. Trend state")
    cell_table("ctx_htf", "5. HTF bias alignment")
    cell_table("ctx_phase", "6. AMD phase")
    cell_table("side", "7. Side")
    cell_table("ctx_dow", "8. Weekday")
    cell_table("ctx_killzone", "9. Killzone")

    # ---- cross-cuts
    A("## 10. Cross-cuts\n")
    A("### Side × half")
    A("| Side | Half | n | avgR | Win% |")
    A("|---|---|---:|---:|---:|")
    for (s, h), g in T.groupby(["side", "half"]):
        A(f"| {_cell(s)} | {_cell(h)} | {len(g)} | {_avg(g['r'])} | "
          f"{_pct(g['win'])} |")
    A("\n### Session × half (top sessions)")
    A("| Session | Half | n | avgR | Win% |")
    A("|---|---|---:|---:|---:|")
    for (s, h), g in T.groupby(["ctx_session", "half"]):
        A(f"| {_cell(s)} | {_cell(h)} | {len(g)} | {_avg(g['r'])} | "
          f"{_pct(g['win'])} |")
    A("\n### Exit reason × half")
    A("| Exit | Half | n | avgR |")
    A("|---|---|---:|---:|")
    for (e, h), g in T.groupby(["exit", "half"]):
        A(f"| {_cell(e)} | {_cell(h)} | {len(g)} | {_avg(g['r'])} |")

    # ---- direction vs timing
    A("\n## 11. Direction vs timing (MFE analysis)\n")
    A("| Bucket | H1 n | H1 avgR | H2 n | H2 avgR |")
    A("|---|---:|---:|---:|---:|")
    for label, cond in [
        ("MFE < 0.25R (never went anywhere — direction wrong)",
         T["mfe"] < 0.25),
        ("0.25R ≤ MFE < 1R (moved, failed to extend — timing/exit)",
         (T["mfe"] >= 0.25) & (T["mfe"] < 1.0)),
        ("MFE ≥ 1R (had a real move)", T["mfe"] >= 1.0),
    ]:
        g = T[cond]
        g1 = g[g["half"].str.startswith("H1")]
        g2 = g[g["half"].str.startswith("H2")]
        A(f"| {label} | {len(g1)} | "
          f"{_avg(g1['r'])} | {len(g2)} | {_avg(g2['r'])} |")
    los = T[~T["win"]]
    A(f"\nOf {len(los)} losers: MFE<0.25R: {(los['mfe'] < 0.25).sum()} "
      f"({_pct(los['mfe'] < 0.25)}% never moved); "
      f"MFE≥1R: {(los['mfe'] >= 1).sum()} (had ≥1R then gave it back).")
    A(f"Wicked invalidation (crossed raw stop, survived): "
      f"{int(T['wicked'].sum())} trades, avg {_avg(T[T['wicked']]['r'])}R; "
      f"non-wicked: avg {_avg(T[~T['wicked']]['r'])}R.\n")

    # ---- trap overlap
    A("## 12. Trap-intelligence overlap\n")
    for flag in ["bait", "sfp"]:
        A(f"### {flag}")
        A("| Flag | Half | n | avgR | Win% |")
        A("|---|---|---:|---:|---:|")
        for (f, h), g in T.groupby([flag, "half"]):
            A(f"| {_cell(f)} | {_cell(h)} | {len(g)} | {_avg(g['r'])} | "
              f"{_pct(g['win'])} |")
        A("")

    try:
        _write_out(OUT, "\n".join(L))
    except (ValueError, OSError) as exc:
        print(f"autopsy not written: {exc}")
        return 1
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
