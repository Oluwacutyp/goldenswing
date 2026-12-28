"""Candle/pattern hierarchy measurement (candle-hier lane).

PREDECLARED before measuring (this docstring is the declaration;
no variant added/removed after seeing numbers):

Shapes:
  Candles: 24 directional taxonomy patterns (engulfing x2,
  tweezer x2, hammer, hanging_man, shooting_star,
  inverted_hammer, pin x2, morning/evening star, harami x2,
  marubozu x2, three soldiers/crows, piercing, dark cloud,
  kicker x2) on M15 and H1, raw candles AND Heikin Ashi
  candles (same taxonomy on HA OHLC).  Setup/stop definition =
  playbooks.hierarchy.candle_setups (stop beyond 3-bar extreme
  -/+ 0.1 ATR), imported unchanged.
  Chart patterns: the 14 registered pattern playbooks
  (double_top, rectangle_dn_bias, diamond_dn, abcd_loose_bias,
  pennant_m5, triple_top_m5, bump_run_dn_m5/m15,
  triangle_break_dn_m5/m15/h1, double_top_m15,
  abcd_strict_m15, diamond_dn_m15, rectangle_dn_h4),
  gate-passing candidates on native TF exactly as hierarchy2
  (score, geometry floor, friction; H1-roster context).

Variants (same for every shape, hierarchy_variants.py rules):
  solo, bias_only, trig_only, hier (EMA bias + M5 BOS),
  hier_pd, hier_ha_bias, hier_ha_trig, hier_ha_both,
  hier_m1 (EMA bias + M1 BOS).
Sequence: bias last closed HTF bar; trigger in 4h after setup
close; opposite BOS first kills; close beyond stop kills;
entry trigger close; stop = setup stop.  Exits unified M5:
target 1.5R, stop-first, $0.24 spread as spread/risk,
friction refusal spread/risk > 0.10, timeout 288 M5 bars.
One trade at a time per shape+variant.  Halves by trade order.
Wire rule: exp > 0 AND both halves > 0 AND n >= 30 AND
exp >= solo exp (hierarchy must not hurt the shape it wraps).
Only hier / hier_m1 / hier_ha_both / hier_ha_bias /
hier_ha_trig are wireable shapes (live pipeline kinds);
solo/bias_only/trig_only/hier_pd are controls.
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured; candidate r_net rows, where present, stay unnamed. Legacy rows: re-run, never relabel.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import hierarchy_variants as _hier
from hierarchy_variants import VARIANTS, Frame, simulate_m5, summ
from spread_naming import named_row

from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import _F, candle_setups
from goldenswing.playbooks.owner_method import bos_events
from goldenswing.reader.reader import MarketReader

SPREAD = 0.24
PATTERNS = (
    "bullish_engulfing", "bearish_engulfing", "tweezer_bottom",
    "tweezer_top", "hammer", "hanging_man", "shooting_star",
    "inverted_hammer", "pin_bar_bullish", "pin_bar_bearish",
    "morning_star", "evening_star", "bullish_harami",
    "bearish_harami", "marubozu_bullish", "marubozu_bearish",
    "three_white_soldiers", "three_black_crows", "piercing_line",
    "dark_cloud_cover", "bullish_kicker", "bearish_kicker",
)
CHART = (
    "double_top", "rectangle_dn_bias", "diamond_dn",
    "abcd_loose_bias", "pennant_m5", "triple_top_m5",
    "bump_run_dn_m5", "triangle_break_dn_m5", "double_top_m15",
    "abcd_strict_m15", "triangle_break_dn_m15", "bump_run_dn_m15",
    "diamond_dn_m15", "triangle_break_dn_h1", "rectangle_dn_h4",
)


def _earns(solo: dict, s: dict) -> bool:
    """Wire rule.  A missing solo baseline is NOT -9: hierarchy
    cannot 'beat solo' when solo was never measured."""
    import math as _math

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
        return v if _math.isfinite(v) else None

    def _n(x):
        if type(x) is int:
            return x
        if (type(x).__module__ == "numpy"
                and type(x).__name__ in ("int64", "int32")):
            return int(x.item())
        return None
    # scripts9b: dropped corrupt R censors either leg.
    for _leg in (solo, s):
        _nf = _leg.get("nonfinite", 0)
        if type(_nf) is not int or _nf != 0:
            return False
    solo_exp = _fin(solo.get("exp"))
    solo_n = _n(solo.get("n"))
    exp, h1, h2 = _fin(s.get("exp")), _fin(s.get("h1")), _fin(s.get("h2"))
    n = _n(s.get("n"))
    return bool(solo_exp is not None and exp is not None
                and h1 is not None and h2 is not None
                and solo_n is not None and solo_n >= 30
                and n is not None and n >= 30
                and exp > 0 and h1 > 0 and h2 > 0
                and exp >= solo_exp)


def collect(fr):
    setups = {}
    for tf in ("M15", "H1"):
        f = _F(tf, fr[tf].df)
        for pat in PATTERNS:
            setups[f"candle_{tf.lower()}_{pat}"] = candle_setups(f, pat)
            setups[f"candleha_{tf.lower()}_{pat}"] = candle_setups(
                f, pat, ha_candles=True)
    specs = {s.name: s for s in PLAYBOOK_REGISTRY}
    for name in CHART:
        spec = specs[name]
        f = fr[spec.native_tf]
        df = f.df.set_index(pd.DatetimeIndex(f.df["time"]))
        states = MarketReader().read(df) \
            if spec.native_tf in ("H1", "H4", "D1") else []
        pb = spec.playbook_class()
        if hasattr(pb, "set_frames"):
            import inspect
            kw = {tf.lower() + "_df": fr[tf].df for tf in fr}
            params = inspect.signature(pb.set_frames).parameters
            try:
                pb.set_frames(**{k: v for k, v in kw.items()
                                 if k in params})
            except TypeError:
                pb.set_frames(fr["M5"].df, fr["H1"].df, fr["H4"].df)
        ctx = EngineContext(df=df, states=states, years=1.0,
                            instrument="XAUUSD")
        rows = []
        for cand in pb.candidates(ctx):
            sig = cand.outcome.signal
            if cand.base_score < pb.live_threshold:
                continue
            if spec.native_tf == "H1":
                try:
                    ok, _ = pb.check_context(cand, ctx)
                except Exception:  # noqa: BLE001
                    ok = False
                if not ok:
                    continue
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2 if sig.entry_zone else 0)
            stop = float(sig.broker_stop or sig.invalidation)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            fric = assess_entry_friction(
                entry=entry, stop=stop, spread_price=SPREAD)
            if geo.refused or getattr(fric, "refused", False):
                continue
            i = cand.entry_index
            if 0 <= i < len(f.c):
                rows.append((f.end[i], int(sig.direction), stop,
                             float(f.c[i])))
        setups[f"chart_{name}"] = rows
    for rows in setups.values():
        rows.sort(key=lambda r: r[0])
    return setups


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)


def main():
    fr = {tf: Frame(tf) for tf in
          ("M1", "M5", "M15", "H1", "H4", "D1")}
    setups = collect(fr)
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
        mid = (f.h[i - 99:i + 1].max()
               + f.lo[i - 99:i + 1].min()) / 2
        return (price - mid) * d < 0

    def trigger_bos(t, d, stop, tf):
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
            opp = (ha5_h[k] - max(ha5_o[k], ha5_c[k])) if d > 0 \
                else (min(ha5_o[k], ha5_c[k]) - ha5_l[k])
            if opp <= 0.25 * rng:
                return k, float(m5.c[k])
        return None

    out = {}
    for shape, rows in setups.items():
        res = {v: [] for v in VARIANTS}
        busy = {v: None for v in VARIANTS}
        for (t, d, stop, price) in rows:
            m5 = fr["M5"]
            s_idx = m5.closed_idx(t)
            if s_idx < 0:
                continue
            plans = {"solo": (s_idx, price)}
            tb = trigger_bos(t, d, stop, "M5")
            if ema_bias(t, d):
                plans["bias_only"] = (s_idx, price)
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
            if tb:
                plans["trig_only"] = tb
                if ha_bias(t, d):
                    plans["hier_ha_bias"] = tb
            if ha_bias(t, d):
                th = trigger_ha(t, d, stop)
                if th:
                    plans["hier_ha_both"] = th
            for v, (idx, entry) in plans.items():
                if busy[v] is not None and m5.end[idx] <= busy[v]:
                    continue
                r, exit_t = simulate_m5(fr, idx, d, entry, stop)
                if r is None:
                    continue
                res[v].append(r)
                busy[v] = exit_t
        out[shape] = {v: named_row(summ(res[v]), SPREAD,
                               _hier.SPREAD)
                  for v in VARIANTS}
        out[shape]["_setups"] = len(rows)
    if not sum(v.get("_setups", 0) for v in out.values()
               if isinstance(v, dict)):
        print("INCONCLUSIVE: zero setups — report not "
              "overwritten")
        return 3
    dest = Path("/home/hatch/workspace/gs-candle-hier-verify")
    if dest.is_symlink() or (dest / "candle_hier.json").is_symlink() or ((dest / "candle_hier.json").exists() and not (dest / "candle_hier.json").is_file()):
        raise SystemExit(f"refusing symlinked dest dir: {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    if not _write_report(dest / "candle_hier.json",
                         json.dumps(out, indent=2,
                                    allow_nan=False)):
        raise SystemExit(f"refusing aliased report: {dest}")
    wireable = ("hier", "hier_m1", "hier_ha_both",
                "hier_ha_bias", "hier_ha_trig")
    for shape, r in sorted(out.items()):
        for v in wireable:
            s = r[v]
            if _earns(r["solo"], s):
                print("EARN", shape, v, s, "solo", r["solo"],
                      flush=True)
    print("shapes", len(out))
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: candle_hier_variants.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: candle_hier_variants.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
