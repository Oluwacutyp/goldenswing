"""Multi-timeframe hierarchy measurement (hierarchy lane 2026-12-12).

Owner correction: measurements were single-timeframe; not every
shape is meant for one timeframe.  A shape is dead only after it
has been measured the way a trader runs it:

  HTF bias/context -> mid-TF setup -> LTF trigger, SEQUENCED over
  bars (never simultaneous AND), Heikin Ashi approaches included.

PREDECLARED before measuring (this docstring is the declaration;
no variant added/removed after seeing numbers):

Shapes (setup detectors imported unchanged, never redefined):
  retracement_trap / v_reversal / fvg_limit  registry candidates
    on H1, gate-passing exactly as weakest lane (context, score,
    geometry floor, friction).  fvg_limit_h4 already registered;
    this measures the non-H4 shape in hierarchy.
  macd_momentum  engine-only candidates on M1 (bias gate OFF in
    the engine; hierarchy supplies bias — that is the point).
  cisd / two_touch / reaction / ob_retest  market_maker
    gen_triggers on M15, unchanged definitions.
  wedge  strategy_breadth chart_pattern_trades wedge_break_up/dn
    on H1.  cloud_break  ichimoku_trades cloud_break_nobias M15.
  fib_continuation  owner_method predeclared definition: M15
    fractal impulse A->B >= 3xATR14 within 24 bars; setup arms
    when retracement first enters the 50-61.8% zone with no close
    beyond 61.8%; stop beyond 61.8% + 0.1ATR.

Hierarchy variants (same for every shape):
  solo          entry at setup-bar close (unified-exit baseline)
  bias_only     D1+H4 EMA200 bias agrees; entry at setup close
  trig_only     M5 BOS trigger sequence; no bias (ablation)
  hier          D1+H4 EMA200 bias + M5 BOS trigger (headline)
  hier_pd       hier + premium/discount (long below H4 100-bar
                range mid, short above)
  hier_ha_bias  H4 Heikin Ashi bias (HA candle direction + HA
                close vs EMA200) + M5 BOS trigger
  hier_ha_trig  EMA bias + M5 Heikin Ashi trigger (first HA
                candle in direction, opposite wick <= 25% range)
  hier_ha_both  HA bias + HA trigger
  hier_m1       EMA bias + M1 BOS trigger

Sequence rules: bias from last CLOSED HTF bar at/before setup
close; trigger searched in the 4h after setup close; opposite
BOS first kills; close beyond stop before trigger kills; entry
at trigger-bar close; stop = setup stop (the level that
invalidates the idea does not move).  Exits unified on M5:
target 1.5R, stop-first same bar, $0.24 spread charged as
spread/risk, friction refusal spread/risk > 0.10, timeout 288
M5 bars (24h) marked at close.  One trade at a time per
shape+variant (non-overlap).  Halves by trade order.
Wire rule: expectancy > 0 AND both halves > 0 AND n >= 30.
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured. Legacy rows: re-run, never relabel.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread_naming import named_row
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live.atr import atr_series
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.macd_momentum import MacdMomentumPlaybook
from goldenswing.playbooks.market_maker import gen_triggers
from goldenswing.playbooks.owner_method import bos_events, swings
from goldenswing.playbooks.strategy_breadth import chart_pattern_trades, ichimoku_trades
from goldenswing.reader.reader import MarketReader

SPREAD = 0.24
TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240,
          "D1": 1440}
VARIANTS = ("solo", "bias_only", "trig_only", "hier", "hier_pd",
            "hier_ha_bias", "hier_ha_trig", "hier_ha_both",
            "hier_m1")



from math import fsum as _fsum
from math import isfinite as _isfinite


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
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
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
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

def summ(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    h = len(rs) // 2

    def _mean(vals):
        if not vals:
            return None
        try:
            v = _fsum(vals) / len(vals)
        except OverflowError:
            return None
        return round(v, 4) if _isfinite(v) else None

    def _total(vals):
        try:
            v = _fsum(vals)
        except OverflowError:
            return None
        return round(v, 2) if _isfinite(v) else None

    wins = _total([r for r in rs if r > 0]) or 0.0
    losses = -(_total([r for r in rs if r < 0]) or 0.0)
    pf = wins / losses if losses else None
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen,
            "exp": _mean(rs),
            "pf": round(pf, 2) if pf is not None
            and _isfinite(pf) else None,
            "total": _total(rs),
            "h1": _mean(rs[:h]), "h2": _mean(rs[h:])}


def heikin_ashi(df):
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    ha_c = (o + h + lo + c) / 4.0
    ha_o = np.empty_like(ha_c)
    ha_o[0] = (o[0] + c[0]) / 2.0
    for i in range(1, len(c)):
        ha_o[i] = (ha_o[i - 1] + ha_c[i - 1]) / 2.0
    ha_h = np.maximum(np.maximum(h, ha_o), ha_c)
    ha_l = np.minimum(np.minimum(lo, ha_o), ha_c)
    return ha_o, ha_h, ha_l, ha_c


class Frame:
    def __init__(self, tf):
        if type(tf) is not str or tf not in TF_MIN:
            raise ValueError(f"unknown timeframe {tf!r}")
        self.tf = tf
        self.df = obd.load(tf)
        _times = pd.DatetimeIndex(self.df["time"])
        if not len(self.df) or _times.has_duplicates \
                or not _times.is_monotonic_increasing:
            raise ValueError(
                f"{tf}: export time not strictly increasing")
        for _col in ("open", "high", "low", "close"):
            _vals = self.df[_col].to_numpy(float)
            if not np.isfinite(_vals).all() or (_vals <= 0).any():
                raise ValueError(f"{tf}: corrupt {_col} values")
        if (self.df["high"] < self.df["low"]).any() \
                or (self.df["close"] > self.df["high"]).any() \
                or (self.df["close"] < self.df["low"]).any() \
                or (self.df["open"] > self.df["high"]).any() \
                or (self.df["open"] < self.df["low"]).any():
            raise ValueError(f"{tf}: impossible OHLC")
        self.end = (self.df["time"]
                    + pd.Timedelta(minutes=TF_MIN[tf])).to_numpy()
        self.o, self.h, self.lo, self.c = [
            self.df[x].to_numpy(float)
            for x in ("open", "high", "low", "close")]
        self.ema200 = pd.Series(self.c).ewm(
            span=200, adjust=False).mean().to_numpy()
        self.ha = heikin_ashi(self.df)

    def closed_idx(self, t):
        """Last bar closed at/before time t (numpy datetime64)."""
        return int(np.searchsorted(self.end, t, side="right")) - 1


def fib_setups(m15: Frame):
    """Owner-method fib continuation setups (predeclared above)."""
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    out = []
    used = set()
    for a in range(len(sw)):
        for b in range(a + 1, min(a + 4, len(sw))):
            (ia, pa, ka), (ib, pb, kb) = sw[a], sw[b]
            if ka == kb or ib - ia > 24 or ib + 2 >= len(c):
                continue
            d = 1 if pb > pa else -1
            if abs(pb - pa) < 3 * atr[ib] or (ib, d) in used:
                continue
            lvl618 = pb - d * 0.618 * abs(pb - pa)
            lvl50 = pb - d * 0.50 * abs(pb - pa)
            for k in range(ib + 3, min(len(c), ib + 60)):
                if (c[k] - lvl618) * d < 0:
                    break  # 61.8 broken: continuation dead
                in_zone = (lo[k] <= lvl50 if d > 0
                           else h[k] >= lvl50)
                if in_zone:
                    stop = lvl618 - d * 0.1 * atr[k]
                    out.append((m15.end[k], d, float(stop),
                                float(c[k])))
                    used.add((ib, d))
                    break
    return out


def collect_setups(fr):
    """shape -> list of (setup_close_time, dir, stop, setup_close)"""
    setups = {}
    # registry H1 shapes, gate-passing as weakest lane
    h1 = fr["H1"]
    df = h1.df.set_index(pd.DatetimeIndex(h1.df["time"]))
    states = MarketReader().read(df)
    months = 12.3
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in ("retracement_trap", "v_reversal",
                             "fvg_limit"):
            continue
        pb = spec.playbook_class()
        ctx = EngineContext(df=df, states=states, years=months / 12,
                            instrument="XAUUSD")
        rows = []
        _seen_cands = set()
        for cand in pb.candidates(ctx):
            if id(cand) in _seen_cands:
                continue  # same candidate object double-counts
            _seen_cands.add(id(cand))
            sig = cand.outcome.signal
            try:
                ok, _ = pb.check_context(cand, ctx)
            except Exception:  # noqa: BLE001
                ok = False
            if not _idx_ok(cand.entry_index, len(h1.c)) \
                    or not _dir_ok(sig.direction) \
                    or _fin(cand.base_score) is None \
                    or _fin(pb.live_threshold) is None:
                continue
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2 if sig.entry_zone
                and len(sig.entry_zone) == 2 else 0)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            fric = assess_entry_friction(
                entry=entry, stop=sig.broker_stop or sig.invalidation,
                spread_price=SPREAD)
            if ok and cand.base_score >= pb.live_threshold \
                    and not geo.refused \
                    and not getattr(fric, "refused", False):
                i = cand.entry_index
                rows.append((h1.end[i], int(sig.direction),
                             float(sig.broker_stop
                                   or sig.invalidation),
                             float(h1.c[i])))
        setups[spec.name] = rows
    # MACD engine-only on M1
    m1 = fr["M1"]
    df1 = m1.df.set_index(pd.DatetimeIndex(m1.df["time"]))
    pb = MacdMomentumPlaybook()
    ctx = EngineContext(df=df1, states=[], years=months / 12,
                        instrument="XAUUSD")
    rows = []
    _seen_cands = set()
    for cand in pb.candidates(ctx):
        if id(cand) in _seen_cands:
            continue
        _seen_cands.add(id(cand))
        sig = cand.outcome.signal
        i = cand.entry_index
        if not _idx_ok(i, len(m1.c)) or not _dir_ok(sig.direction) \
                or _fin(sig.invalidation) is None:
            continue
        rows.append((m1.end[i], int(sig.direction),
                     float(sig.invalidation), float(m1.c[i])))
    setups["macd_momentum"] = rows
    # M15 gen_triggers kinds
    m15 = fr["M15"]
    for tr in gen_triggers(m15.df):
        if tr.kind in ("cisd", "two_touch", "reaction",
                       "ob_retest") \
                and _idx_ok(tr.index, len(m15.c)) \
                and _dir_ok(tr.direction) \
                and _fin(tr.stop) is not None:
            setups.setdefault(tr.kind, []).append(
                (m15.end[tr.index], int(tr.direction),
                 float(tr.stop), float(m15.c[tr.index])))
    # wedges H1 / cloud M15
    pats = chart_pattern_trades(fr["H1"].df, fr["H4"].df)
    rows = []
    for name in ("wedge_break_up", "wedge_break_dn"):
        for (i, d, stop, _n) in pats.get(name, []):
            if _idx_ok(i, len(h1.c)) and _dir_ok(d) \
                    and _fin(stop) is not None:
                rows.append((h1.end[i], int(d), float(stop),
                             float(h1.c[i])))
    setups["wedge"] = rows
    ich = ichimoku_trades(m15.df, fr["H1"].df, fr["H4"].df)
    setups["cloud_break"] = [
        (m15.end[i], int(d), float(stop), float(m15.c[i]))
        for (i, d, stop, _n) in ich.get("cloud_break_nobias", [])
        if _idx_ok(i, len(m15.c)) and _dir_ok(d)
        and _fin(stop) is not None]
    setups["fib_continuation"] = fib_setups(m15)
    for k in setups:
        setups[k] = sorted(set(setups[k]), key=lambda r: r[0])
    return setups


def simulate_m5(fr, entry_idx, d, entry, stop):
    m5 = fr["M5"]
    if (not _dir_ok(d) or not _idx_ok(entry_idx, len(m5.c))
            or _fin(entry) is None or _fin(stop) is None):
        return None, None
    entry, stop, d = float(entry), float(stop), int(d)
    risk = (entry - stop) * d
    if not risk > 0 or not _isfinite(risk) or SPREAD / risk > 0.10:
        return None, None
    if entry_idx >= len(m5.c) - 1:
        # Entry on the last (forming) bar minted a timeout R
        # marked at the same bar's close from zero forward bars.
        return None, None
    try:
        _bars = np.asarray(m5.c, dtype=float)
        _hi = np.asarray(m5.h, dtype=float)
        _lo = np.asarray(m5.lo, dtype=float)
    except (TypeError, ValueError):
        return None, None
    if not (np.isfinite(_bars).all() and np.isfinite(_hi).all()
            and np.isfinite(_lo).all()):
        # NaN bars: every comparison False read as a timeout.
        return None, None
    if entry <= 0 or stop <= 0 or (_bars <= 0).any() \
            or (_hi < _bars).any() or (_lo > _bars).any() \
            or (_hi < _lo).any():
        # Negative/impossible prices minted R (scripts8b).
        return None, None
    _a = max(0, entry_idx - 1)
    if not (_lo[_a:entry_idx + 1].min() - SPREAD <= entry
            <= _hi[_a:entry_idx + 1].max() + SPREAD):
        # Stale fill: entry price never traded in/near the entry
        # bar, yet the next bar "hit" its target (scripts8b).
        return None, None
    target = entry + d * 1.5 * risk
    end = min(entry_idx + 288, len(m5.c) - 1)
    for k in range(entry_idx + 1, end + 1):
        # scripts9b: gap-through stop — the whole bar beyond
        # the stop never traded at the stop price; booking
        # -1R pretends it filled there.  Exit at the bar
        # extreme nearest the stop (best possible fill).
        if d > 0:
            if m5.lo[k] <= stop:
                _exit = min(stop, m5.h[k])
                return (_exit - entry) / risk - SPREAD / risk, \
                    m5.end[k]
            if m5.h[k] >= target:
                return 1.5 - SPREAD / risk, m5.end[k]
        else:
            if m5.h[k] >= stop:
                _exit = max(stop, m5.lo[k])
                return (entry - _exit) / risk - SPREAD / risk, \
                    m5.end[k]
            if m5.lo[k] <= target:
                return 1.5 - SPREAD / risk, m5.end[k]
    return (m5.c[end] - entry) * d / risk - SPREAD / risk, m5.end[end]



def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile22): non-list argv crashed, --help swallowed
    junk exit 0, argparse echoed unknown/secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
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
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv=None):
    _ap = argparse.ArgumentParser(allow_abbrev=False)
    _args, _code = _hostile_parse(_ap, _argv_guard(_ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if _args is None:
        return _code
    dest = Path("/home/hatch/workspace/gs-hierarchy-verify")
    _refusal = _out_refusal(dest / "hierarchy.json")
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    fr = {tf: Frame(tf) for tf in
          ("M1", "M5", "M15", "H1", "H4", "D1")}
    setups = collect_setups(fr)
    for k, v in setups.items():
        print("setups", k, len(v), flush=True)
    bos5 = bos_events(fr["M5"].df)
    bos1 = bos_events(fr["M1"].df)
    bos5_t = np.array([fr["M5"].end[i] for i, _ in bos5])
    bos1_t = np.array([fr["M1"].end[i] for i, _ in bos1])
    ha5_o, ha5_h, ha5_l, ha5_c = fr["M5"].ha

    def ema_bias(t, d):
        for tf in ("D1", "H4"):
            f = fr[tf]
            i = f.closed_idx(t)
            if i < 200 or (f.c[i] - f.ema200[i]) * d <= 0:
                return False
        return True

    def ha_bias(t, d):
        f = fr["H4"]
        i = f.closed_idx(t)
        if i < 200:
            return False
        ha_o, _h, _l, ha_c = f.ha
        return (ha_c[i] - ha_o[i]) * d > 0 and \
            (ha_c[i] - f.ema200[i]) * d > 0

    def pd_ok(t, d, price):
        f = fr["H4"]
        i = f.closed_idx(t)
        if i < 100:
            return False
        mid = (f.h[i - 99:i + 1].max() + f.lo[i - 99:i + 1].min()) / 2
        return (price - mid) * d < 0

    def trigger_bos(t, d, stop, tf):
        """First BOS in 4h after t; opposite first or stop-close
        kills.  Returns (m5_entry_idx, entry_price) or None."""
        if type(tf) is not str or tf not in ("M5", "M1"):
            raise ValueError(f"trigger tf must be M5/M1: {tf!r}")
        f = fr[tf]
        events = bos5 if tf == "M5" else bos1
        times = bos5_t if tf == "M5" else bos1_t
        deadline = t + np.timedelta64(4, "h")
        j = int(np.searchsorted(times, t, side="right"))
        trig = None
        while j < len(events) and times[j] <= deadline:
            if events[j][1] != d:
                return None
            trig = events[j][0]
            break
        if trig is None:
            return None
        # invalidation close before trigger kills (M5 closes)
        m5 = fr["M5"]
        a = int(np.searchsorted(m5.end, t, side="right"))
        b = int(np.searchsorted(m5.end, f.end[trig], side="right"))
        seg = m5.c[a:b]
        if len(seg) and ((seg - stop) * d <= 0).any():
            return None
        idx = m5.closed_idx(f.end[trig])
        return idx, float(m5.c[idx])

    def trigger_ha(t, d, stop):
        m5 = fr["M5"]
        deadline = t + np.timedelta64(4, "h")
        a = int(np.searchsorted(m5.end, t, side="right"))
        for k in range(a, len(m5.c)):
            if m5.end[k] > deadline:
                return None
            if (m5.c[k] - stop) * d <= 0:
                return None
            rng = max(ha5_h[k] - ha5_l[k], 1e-12)
            if (ha5_c[k] - ha5_o[k]) * d <= 0:
                continue
            opp_wick = (ha5_h[k] - max(ha5_o[k], ha5_c[k])) if d > 0 \
                else (min(ha5_o[k], ha5_c[k]) - ha5_l[k])
            if opp_wick <= 0.25 * rng:
                return k, float(m5.c[k])
        return None

    out = {}
    for shape, rows in setups.items():
        res = {v: [] for v in VARIANTS}
        busy = {v: None for v in VARIANTS}
        funnel = {v: 0 for v in VARIANTS}
        for (t, d, stop, price) in rows:
            m5 = fr["M5"]
            s_idx = m5.closed_idx(t)
            if s_idx < 0:
                continue
            plans = {}
            plans["solo"] = (s_idx, price)
            if ema_bias(t, d):
                plans["bias_only"] = (s_idx, price)
                tb = trigger_bos(t, d, stop, "M5")
                if tb:
                    plans["hier"] = tb
                    if pd_ok(t, d, price):
                        plans["hier_pd"] = tb
                th = trigger_ha(t, d, stop)
                if th:
                    plans["hier_ha_trig"] = th
                t1 = trigger_bos(t, d, stop, "M1")
                if t1:
                    plans["hier_m1"] = t1
            tb = trigger_bos(t, d, stop, "M5")
            if tb:
                plans["trig_only"] = tb
                if ha_bias(t, d):
                    plans["hier_ha_bias"] = tb
            if ha_bias(t, d):
                th = trigger_ha(t, d, stop)
                if th:
                    plans["hier_ha_both"] = th
            for v, (idx, entry) in plans.items():
                funnel[v] += 1
                if busy[v] is not None and m5.end[idx] <= busy[v]:
                    continue
                r, exit_t = simulate_m5(fr, idx, d, entry, stop)
                if r is None:
                    continue
                res[v].append(r)
                busy[v] = exit_t
        out[shape] = {v: named_row(summ(res[v]), SPREAD, overlap=("exit_time_per_variant_v1", "per_shape_variant"))
                  for v in VARIANTS}
        out[shape]["_setups"] = len(rows)
        out[shape]["_funnel"] = funnel
        print(shape, json.dumps(
            {v: out[shape][v] for v in VARIANTS}, allow_nan=False), flush=True)
    if not sum(v.get("_setups", 0) for v in out.values()
               if isinstance(v, dict)):
        print("INCONCLUSIVE: zero setups — report not "
              "overwritten")
        return 3
    _refusal = _out_refusal(dest / "hierarchy.json")
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "hierarchy.json").write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
