"""Owner-method composed variants — PREDECLARED 2026-12-12 (lane
gs-ownermethod-verify), definitions fixed before measuring.

Owner's stated gold method: H1+M15 above EMA200 = direction, M1
signal, entry on M1 retest, MACD engine for entry+SL; entry always
after market structure (most likely M5).  Audit found the exact
shape implemented in MacdMomentumPlaybook (bias+retest) but
surface-only (measured -0.046R solo primary, unregistered), while
macd_hier_m1 runs the engine WITHOUT bias frames inside D1+H4
EMA200 bias + M1 BOS trigger.  owner_shape is the pairs SMA shape.

Variants (real export, $0.24 spread, stop-first, non-overlap as
coded one-active; halves = entry-time midpoint of the export;
wire rule exp>0, both halves>0, n>=30):
  macd_bias_retest   exact owner gold shape as coded
  macd_engine_only   no bias gate (control)
  macd_bias_noretest bias, no retest gate
  macd_bias_retest_m5bos  + M5 BOS in direction within prior
                     12 M5 bars, no opposite BOS after latest
  macd_ha_bias       bias from HA closes vs EMA200 (H1+M15)
  macd_struct_sl     bias+retest, SL = last confirmed M1 fractal
                     swing extreme + 0.1xATR(M15), thirds ladder
                     0.5/1.0/1.5R, stop-first, timeout 240 M1 bars
  owner_shape        control (exact producer)
  owner_ema_dir      owner_shape triggers/confirmation/M5-BOS but
                     direction = EMA200 H1+M15 agree (his gold
                     direction) instead of SMA all-align
  owner_macd_filter  owner_shape + M15 MACD histogram sign agrees
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured; candidate r_net rows name the producer charge proven per population from the precharged stamp. Legacy rows: re-run, never relabel.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from owner_method_replay import load
from spread_naming import (candidate_named_row,
                           candidate_outcomes_for, named_row)

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.macd_momentum import (
    MacdMomentumPlaybook,
    _ema,
)
from goldenswing.playbooks.owner_method import (
    bos_events,
    simulate,
    swings,
)
from goldenswing.playbooks.owner_shape import (
    OwnerShapePlaybook,
    _bos_by_m15,
    _confirmation,
    _structure_shift,
    gen_shape_triggers,
)


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in tokens:
        if tok == "--":
            break
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error(f"duplicate flag --{name}")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error(f"unknown flag {tok}")
            if "h" in seen:
                parser.error("duplicate flag -h")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def _out_refusal(path):
    """Symlink/ancestor/non-regular/hardlink report destinations
    refuse: write_text truncates through every one of them."""
    path = Path(path)
    if not str(path).strip():
        return "refusing blank report path"
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(a.is_symlink() for a in absolute.parents):
        return f"refusing symlinked ancestor for report path {path}"
    if path.is_symlink():
        return f"refusing symlinked report path {path}"
    if path.exists():
        if not path.is_file():
            return f"refusing non-regular report path {path}"
        try:
            if path.stat().st_nlink > 1:
                return f"refusing hardlinked report path {path}"
        except OSError:
            return f"refusing unstatable report path {path}"
    return None



SPREAD = 0.24



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf are dropped and counted, never coerced into
    expectancy or PF; None (invalid/timeout simulate) is censored,
    counted, never silently vanished from the denominator story.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        # Exact plain numbers: a lying float subclass minted
        # via __float__ (stored -100, claimed +5), Decimal/str
        # coerced, huge ints crashed float() with OverflowError.
        if type(r).__name__ not in ("int", "float", "int64",
                                    "int32", "float64", "float32"):
            nonfinite += 1
            continue
        try:
            v = float(r)
        except (TypeError, ValueError, OverflowError):
            nonfinite += 1
            continue
        if not _isfinite(v) or abs(v) > 1e6:
            # |R|>1e6 is corrupt, not expectancy; it also
            # overflowed total/PF to inf in JSON reports.
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; bool/str never coerced."""
    if type(x).__name__ not in ("int", "float", "int64", "int32",
                                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if _isfinite(v) and abs(v) <= 1e12 else None


def _dir_ok(d):
    return type(d).__name__ in ("int", "int64", "int32") and int(d) in (1, -1)


def _idx_ok(i, n):
    return (type(i).__name__ in ("int", "int64", "int32")
            and 0 <= int(i) < n)

def stats(rows):
    """rows: list of (entry_time, r)."""
    _seen, _uniq = set(), []
    for _row in rows or []:
        if id(_row) in _seen:
            continue
        _seen.add(id(_row))
        _uniq.append(_row)
    rows = _uniq
    _clean, _nf, _cen = _finite_rs([r for _t, r in rows])
    # Book exactly the capped sample _finite_rs counted: the
    # old _fin filter re-admitted 1e308s it had counted invalid.
    rows = [(t, float(r)) for t, r in rows
            if _fin(r) is not None and abs(float(r)) <= 1e6]
    if not rows:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    rows = sorted(rows)
    mid = rows[0][0] + (rows[-1][0] - rows[0][0]) / 2
    h1 = [r for t, r in rows if t < mid]
    h2 = [r for t, r in rows if t >= mid]
    rs = np.array([r for _, r in rows])

    def _stat(v, digits):
        return round(float(v), digits) if _isfinite(float(v)) \
            else None

    wins = rs[rs > 0].sum()
    losses = -rs[rs < 0].sum()
    _pf = float(wins / losses) if losses else None
    return {
        "n": len(rs), "nonfinite": _nf, "censored": _cen,
        "exp": _stat(rs.mean(), 4),
        "total": _stat(rs.sum(), 1),
        "pf": _stat(_pf, 3) if _pf is not None else None,
        "h1": _stat(np.mean(h1), 4) if h1 else None,
        "n1": len(h1),
        "h2": _stat(np.mean(h2), 4) if h2 else None,
        "n2": len(h2),
        "long_n": None,
    }


def cand_stats(rows):
    """stats() over (time, r, cand) rows naming the
    candidate producer charge proven per population."""
    rs = [r for _t, r, _c in rows]
    return candidate_named_row(
        stats([(t, r) for t, r, _c in rows]),
        candidate_outcomes_for(
            rs, [c.outcome for _t, _r, c in rows]), overlap=("producer_one_active_v1", "population_once_subsets_inherit"))

def indexed(df):
    return df.set_index(pd.DatetimeIndex(df["time"]))


def macd_rows(pb, m1, h1, m15, bias=True):
    if bias:
        pb.set_bias_frames(indexed(h1), indexed(m15))
    ctx = EngineContext(df=indexed(m1), states=[], years=1.0,
                        instrument="XAUUSD")
    out = []
    _seen = set()
    for cand in pb.candidates(ctx):
        if id(cand) in _seen:
            continue
        _seen.add(id(cand))
        if cand.outcome.exit_reason == "open":
            continue
        if not _idx_ok(cand.entry_index, len(m1)):
            continue
        out.append((m1["time"].iloc[cand.entry_index],
                    cand.r_net, cand))
    return out


def ha_close(df):
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    ha_c = (o + h + lo + c) / 4
    ha_o = np.empty_like(ha_c)
    ha_o[0] = (o[0] + c[0]) / 2
    for i in range(1, len(c)):
        ha_o[i] = (ha_o[i - 1] + ha_c[i - 1]) / 2
    return ha_o, ha_c



def _hostile_parse(parser, argv, guard=None):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile25): non-list argv crashed, guard/argparse
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings \u2014 refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            _toks = guard(parser, argv) if guard else argv
            return parser.parse_args(_toks), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv=None):
    _ap = argparse.ArgumentParser(allow_abbrev=False)
    _args, _code = _hostile_parse(_ap, argv, _argv_guard)
    if _code is not None:
        return _code
    m1, m5, m15, h1, h4 = (load(t) for t in
                           ("M1", "M5", "M15", "H1", "H4"))
    res = {}

    rows = macd_rows(MacdMomentumPlaybook(), m1, h1, m15)
    res["macd_bias_retest"] = cand_stats(rows)
    base_cands = rows

    rows = macd_rows(MacdMomentumPlaybook(use_bias_gate=False),
                     m1, h1, m15, bias=False)
    res["macd_engine_only"] = cand_stats(rows)

    rows = macd_rows(MacdMomentumPlaybook(use_retest=False),
                     m1, h1, m15)
    res["macd_bias_noretest"] = cand_stats(rows)

    # M5 BOS gate on the exact shape's candidates
    bos5 = bos_events(m5)
    bos_t = np.array([(m5["time"].iloc[i]
                       + pd.Timedelta(minutes=5)).value
                      for i, _ in bos5], dtype="int64")
    bos_d = [d for _, d in bos5]
    kept = []
    for t, r, cand in base_cands:
        d = cand.outcome.signal.direction
        end = (t + pd.Timedelta(minutes=1)).value
        lo_t = end - 12 * 5 * 60 * 1_000_000_000
        evs = [bos_d[k] for k in range(len(bos_d))
               if lo_t < bos_t[k] <= end]
        ok = False
        for dd in reversed(evs):
            if dd == d:
                ok = True
                break
            if dd == -d:
                break
        if ok:
            kept.append((t, r, cand))
    res["macd_bias_retest_m5bos"] = cand_stats(kept)

    # HA bias: rebuild bias frames with HA closes, same playbook
    def ha_frame(df):
        out = df.copy()
        _o, ha_c = ha_close(df)
        out["close"] = ha_c
        return out
    rows = macd_rows(MacdMomentumPlaybook(), m1,
                     ha_frame(h1), ha_frame(m15))
    res["macd_ha_bias"] = cand_stats(rows)

    # Structural SL on exact-shape entries
    h = m1["high"].to_numpy(float)
    lo_ = m1["low"].to_numpy(float)
    c = m1["close"].to_numpy(float)
    sw = swings(h, lo_)
    atr15 = atr_series(m15["high"].to_numpy(float),
                       m15["low"].to_numpy(float),
                       m15["close"].to_numpy(float))
    m15_end = (m15["time"] + pd.Timedelta(minutes=15)).to_numpy()
    rows = []
    for t, _r, cand in base_cands:
        i = cand.entry_index
        d = cand.outcome.signal.direction
        entry = float(cand.context["entry"])
        k = int(np.searchsorted(
            m15_end.astype("datetime64[ns]"),
            np.datetime64(t + pd.Timedelta(minutes=1)),
            side="right")) - 1
        if k < 0 or not np.isfinite(atr15[k]):
            continue
        buf = 0.1 * atr15[k]
        levels = [p for (si, p, kind) in sw
                  if si + 2 <= i and kind == -d
                  and (entry - p) * d > 0]
        if not levels:
            continue
        stop = (max(levels) - buf) if d > 0 else (min(levels) + buf)
        if _fin(entry) is None or _fin(stop) is None or not _dir_ok(d):
            continue
        risk = (float(entry) - float(stop)) * int(d)
        if not risk > 0:
            continue
        targets = [entry + d * risk * x for x in (0.5, 1.0, 1.5)]
        reached = [False] * 3
        r = None
        for j in range(i + 1, min(len(c), i + 241)):
            if (lo_[j] <= stop) if d > 0 else (h[j] >= stop):
                r = (sum(x for x, hit in zip((0.5, 1.0, 1.5),
                                             reached) if hit)
                     + (-1.0) * (3 - sum(reached))) / 3
                break
            for x in range(3):
                if not reached[x] and ((h[j] >= targets[x])
                                       if d > 0 else
                                       (lo_[j] <= targets[x])):
                    reached[x] = True
            if all(reached):
                r = (0.5 + 1.0 + 1.5) / 3
                break
        if r is None:
            j = min(len(c) - 1, i + 240)
            r = (sum(x for x, hit in zip((0.5, 1.0, 1.5), reached)
                     if hit)
                 + (c[j] - entry) * d / risk
                 * (3 - sum(reached))) / 3
        rows.append((t, r - SPREAD / risk))
    res["macd_struct_sl"] = named_row(stats(rows), SPREAD, overlap=("producer_one_active_v1", "population"))

    # owner_shape control + direction/filter variants
    pb = OwnerShapePlaybook()
    pb.set_frames(m5, h1, h4)
    ctx = EngineContext(df=indexed(m15), states=[], years=1.0,
                        instrument="XAUUSD")
    cands = [x for x in pb.candidates(ctx)
             if x.outcome.exit_reason != "open"]
    _shape_rows = [(m15["time"].iloc[x.entry_index], x.r_net)
                   for x in cands]
    res["owner_shape"] = candidate_named_row(
        stats(_shape_rows),
        candidate_outcomes_for(
            [r for _t, r in _shape_rows],
            [x.outcome for x in cands]), overlap=("producer_one_active_v1", "population"))

    # EMA200 H1+M15 direction on owner triggers
    def ema_side(df, minutes, query_end):
        close = df["close"].to_numpy(float)
        ema = _ema(close, 200)
        side = np.where(np.isfinite(ema) & (close > ema), 1,
                        np.where(np.isfinite(ema) & (close < ema),
                                 -1, 0))
        end = (df["time"]
               + pd.Timedelta(minutes=minutes)).to_numpy()
        pos = np.searchsorted(end, query_end, side="right") - 1
        out = np.zeros(len(query_end), dtype=int)
        ok = pos >= 0
        out[ok] = side[pos[ok]]
        return out

    m15_end_q = (m15["time"]
                 + pd.Timedelta(minutes=15)).to_numpy()
    d_h1 = ema_side(h1, 60, m15_end_q)
    d_m15 = ema_side(m15, 15, m15_end_q)
    bos_by_m15 = _bos_by_m15(m5, pd.DatetimeIndex(m15["time"]))
    arrays = tuple(m15[k].to_numpy(float)
                   for k in ("open", "high", "low", "close"))
    # M15 MACD histogram
    close15 = m15["close"].to_numpy(float)
    macd_line = _ema(close15, 12) - _ema(close15, 26)
    hist = macd_line - _ema(np.nan_to_num(macd_line), 9)

    for name, gate in (
            ("owner_ema_dir", "ema"),
            ("owner_macd_filter", "macd")):
        rows = []
        active_until = -1
        for t in gen_shape_triggers(m15):
            i, d = t.index, t.direction
            if gate == "ema":
                if not (d_h1[i] == d and d_m15[i] == d):
                    continue
            else:
                # owner_shape exact gates + hist agreement; the
                # SMA all-align read is recomputed via producer
                # candidates below instead — handled separately
                continue
            if not _confirmation(*arrays, i, d):
                continue
            if _structure_shift(bos_by_m15, i, d) is None:
                continue
            if i <= active_until:
                continue
            sim = simulate(m15, t, spread=SPREAD, timeout=96)
            if sim is None:
                continue
            active_until = int(sim["exit"])
            rows.append((m15["time"].iloc[i], float(sim["r"])))
        _macd_ocs = []
        if gate == "macd":
            _macd = [x for x in cands
                     if np.isfinite(hist[x.entry_index])
                     and hist[x.entry_index]
                     * x.outcome.signal.direction > 0]
            rows = [(m15["time"].iloc[x.entry_index], x.r_net)
                    for x in _macd]
            _macd_ocs = [x.outcome for x in _macd]
        # owner_ema_dir is own-simulate at SPREAD;
        # owner_macd_filter rows are candidate r_net and
        # name the producer charge proven per population.
        res[name] = (named_row(stats(rows), SPREAD, overlap=("sequential_exit_bar_v1", "per_variant"))
                     if gate == "ema" else candidate_named_row(
                         stats(rows),
                         candidate_outcomes_for(
                             [r for _t, r in rows], _macd_ocs), overlap=("producer_one_active_v1", "population_once_subsets_inherit")))

    print(json.dumps(res, indent=1, default=str, allow_nan=False))
    return res


def _exit_code(res) -> int:
    total = sum(v.get("n", 0) for v in res.values()
                if type(v) is dict)
    return 0 if total else 3


if __name__ == "__main__":
    raise SystemExit(_exit_code(main(sys.argv[1:])))
