"""Hierarchy extension measurement (hierarchy2 lane 2026-12-12).

Owner: every shape measured multi-timeframe hierarchy + Heikin
Ashi, different approaches before any dead verdict.  Lane 1
(scripts/hierarchy_variants.py) measured 11 named shapes and
wired 5 earners.  This lane extends to the remaining registered
playbooks never measured hierarchically, plus more approaches
for the thin-cell shapes.

PREDECLARED before measuring (this docstring is the declaration;
no variant added/removed after seeing numbers):

Shapes:
  A. Every registry-70 playbook with no declared trigger clock
     (single-clock generation), excluding the 5 hierarchy
     earners and the 3 lane-1 registry shapes (retracement_trap,
     v_reversal, fvg_limit — section B).  Setups = the playbook's
     own candidates() on its native frame (real export),
     base_score >= live_threshold, geometry floor + friction
     gate pass; H1-roster shapes also pass check_context
     (weakest-lane precedent).  Stop = broker_stop or
     invalidation; setup price = native close at entry_index.
     Note: limit-entry shapes (midpoint family) solo baseline at
     close is an approximation, named as such; the hierarchy
     entry (trigger close, same stop) is the measured shape.
  B. Thin-cell shapes retracement_trap / v_reversal /
     two_touch / ob_retest with lane-1 setup collectors
     unchanged, under the extended approach set below (new bias
     clocks + session context lane 1 did not try).

Variants (same for every shape, sequenced, 4h trigger window,
opposite BOS first kills, close beyond stop kills):
  solo            entry at setup close (unified-exit baseline)
  hier_m1         D1+H4 EMA200 bias + M1 BOS trigger (lane-1
                  rescuing stage)
  hier_m5bos      D1+H4 EMA200 bias + M5 BOS trigger
  ha_both         H4 Heikin Ashi bias + M5 HA trigger
  hier_ha_trig    D1+H4 EMA200 bias + M5 HA trigger
  h4_only_m1      H4 EMA200 bias only + M1 BOS
  d1_only_m1      D1 EMA200 bias only + M1 BOS
  h1_ema_m1       H1 EMA200 bias + M1 BOS
  ha_h1_m1        H1 Heikin Ashi bias + M1 BOS
  session_hier_m1 hier_m1 + trigger inside 07:00-21:00 UTC
                  (London/NY session context)

Exits unified on M5 exactly as lane 1: target 1.5R, stop-first,
$0.24 spread, friction refusal spread/risk > 0.10, timeout 288
M5 bars marked, non-overlap per shape+variant, halves by order.
Wire rule: expectancy > 0 AND both halves > 0 AND n >= 30 AND
expectancy > solo expectancy (hierarchy must beat the shape as
already run; a duplicate that earns less is not wired).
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
import hierarchy_variants as _hier
from hierarchy_variants import SPREAD, Frame, collect_setups, simulate_m5, summ
from spread_naming import named_row

from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.owner_method import bos_events
from goldenswing.reader.reader import MarketReader

VARIANTS = ("solo", "hier_m1", "hier_m5bos", "ha_both",
            "hier_ha_trig", "h4_only_m1", "d1_only_m1",
            "h1_ema_m1", "ha_h1_m1", "session_hier_m1")
HIER5 = {"macd_hier_m1", "cisd_ha_hier", "cloud_hier_m1",
         "cloud_ha_hier", "fib_hier_m1"}
THIN = ("retracement_trap", "v_reversal", "two_touch", "ob_retest")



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


def collect_registry(fr):
    """shape -> [(close_time, dir, stop, price)] section A."""
    raw = {tf: obd.load(tf) for tf in
           ("M1", "M5", "M15", "H1", "H4", "D1")}
    indexed, states = {}, {}
    for tf, df in raw.items():
        indexed[tf] = df.set_index(pd.DatetimeIndex(df["time"]))
        states[tf] = MarketReader().read(indexed[tf]) \
            if tf in ("H1", "H4", "D1") else []
    out = {}
    for spec in PLAYBOOK_REGISTRY:
        if type(spec.name) is not str or spec.name in out:
            continue  # duplicate registry name overwrote a shape
        if spec.name in HIER5 or spec.name in THIN[:2] \
                or spec.name == "fvg_limit" \
                or getattr(spec, "trigger_tf", None):
            continue
        tf = spec.native_tf
        f = fr[tf]
        pb = spec.playbook_class()
        if hasattr(pb, "set_frames"):
            import inspect
            kw = {t.lower() + "_df": raw[t] for t in raw}
            params = inspect.signature(pb.set_frames).parameters
            pb.set_frames(**{k: v for k, v in kw.items()
                             if k in params})
        ctx = EngineContext(df=indexed[tf], states=states[tf],
                            years=12.3 / 12, instrument="XAUUSD")
        rows = []
        try:
            cands = pb.candidates(ctx)
        except Exception as exc:  # noqa: BLE001
            # Exception text can carry credentials; name only.
            print("collect ERR", spec.name, type(exc).__name__,
                  flush=True)
            out[spec.name] = rows
            continue
        _seen_cands = set()
        for cand in cands:
            if id(cand) in _seen_cands:
                continue
            _seen_cands.add(id(cand))
            sig = cand.outcome.signal
            if type(cand.base_score).__name__ not in (
                    "int", "float", "int64", "int32", "float64",
                    "float32") or type(pb.live_threshold).__name__ \
                    not in ("int", "float", "int64", "int32",
                            "float64", "float32"):
                continue
            if cand.base_score < pb.live_threshold:
                continue
            if spec.route == "h1_roster":
                try:
                    ok, _ = pb.check_context(cand, ctx)
                except Exception:  # noqa: BLE001
                    ok = False
                if not ok:
                    continue
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2 if sig.entry_zone
                and len(sig.entry_zone) == 2 else 0)
            _stop = sig.broker_stop or sig.invalidation
            if type(_stop).__name__ not in (
                    "int", "float", "int64", "int32", "float64",
                    "float32") or not np.isfinite(float(_stop)) \
                    or abs(float(_stop)) > 1e12:
                continue
            stop = float(_stop)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            fric = assess_entry_friction(
                entry=entry, stop=stop, spread_price=SPREAD)
            if geo.refused or getattr(fric, "refused", False):
                continue
            i = cand.entry_index
            if type(i).__name__ not in ("int", "int64", "int32") \
                    or i < 0 or i >= len(f.c) \
                    or type(sig.direction).__name__ not in (
                        "int", "int64", "int32") \
                    or int(sig.direction) not in (1, -1):
                continue
            rows.append((f.end[i], int(sig.direction), stop,
                         float(f.c[i])))
        rows = sorted(set(rows), key=lambda r: r[0])
        out[spec.name] = rows
        print("setups", spec.name, tf, len(rows), flush=True)
    return out


def _earners(shape_out, variants):
    """Wireable variants beating a MEASURED solo baseline
    (n>=30, finite).  A one-trade solo at -5R used to make
    every positive variant an earner."""
    import math as _math

    def _fin(x):
        if type(x).__name__ not in ("int", "float", "int64",
                                    "int32", "float64", "float32"):
            return None
        try:
            v = float(x)
        except (TypeError, ValueError, OverflowError):
            return None
        return v if _math.isfinite(v) and abs(v) <= 1e6 else None

    def _n(x):
        if type(x).__name__ not in ("int", "int64", "int32"):
            return None
        v = int(x)
        return v if 0 <= v <= 10_000_000 else None

    if type(shape_out) is not dict:
        return []
    solo = shape_out.get("solo") or {}
    if type(solo) is not dict:
        return []
    solo_exp, solo_n = _fin(solo.get("exp")), _n(solo.get("n"))
    if solo_exp is None or solo_n is None or solo_n < 30:
        return []
    out = []
    for v in variants[1:]:
        s = shape_out.get(v) or {}
        if type(s) is not dict:
            continue
        exp, h1, h2, n = (_fin(s.get("exp")), _fin(s.get("h1")),
                          _fin(s.get("h2")), _n(s.get("n")))
        if (n is not None and n >= 30 and exp is not None
                and h1 is not None and h2 is not None
                and exp > 0 and h1 > 0 and h2 > 0
                and exp > solo_exp):
            out.append(v)
    return out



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
    dest = Path("/home/hatch/workspace/gs-hierarchy2-verify")
    _refusal = _out_refusal(dest / "hierarchy2.json")
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    fr = {tf: Frame(tf) for tf in
          ("M1", "M5", "M15", "H1", "H4", "D1")}
    setups = collect_registry(fr)
    lane1 = collect_setups(fr)
    for name in THIN:
        setups[name] = lane1.get(name, [])
        print("setups thin", name, len(setups[name]), flush=True)

    bos = {tf: bos_events(fr[tf].df) for tf in ("M1", "M5")}
    bos_t = {tf: np.array([fr[tf].end[i] for i, _ in bos[tf]])
             for tf in bos}
    ha5_o, ha5_h, ha5_l, ha5_c = fr["M5"].ha

    def ema_bias(t, d, tfs):
        for tf in tfs:
            f = fr[tf]
            i = f.closed_idx(t)
            if i < 200 or (f.c[i] - f.ema200[i]) * d <= 0:
                return False
        return True

    def ha_bias(t, d, tf):
        f = fr[tf]
        i = f.closed_idx(t)
        if i < 200:
            return False
        ha_o, _h, _l, ha_c = f.ha
        return (ha_c[i] - ha_o[i]) * d > 0 and \
            (ha_c[i] - f.ema200[i]) * d > 0

    def trigger_bos(t, d, stop, tf):
        if type(tf) is not str or tf not in bos:
            raise ValueError(f"trigger tf unknown: {tf!r}")
        f = fr[tf]
        events, times = bos[tf], bos_t[tf]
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
        if idx < 0:
            return None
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
        funnel = {v: 0 for v in VARIANTS}
        for (t, d, stop, price) in rows:
            m5 = fr["M5"]
            s_idx = m5.closed_idx(t)
            if s_idx < 0:
                continue
            plans = {"solo": (s_idx, price)}
            t_m1 = t_m5 = t_ha = None
            need_m1 = (ema_bias(t, d, ("D1", "H4"))
                       or ema_bias(t, d, ("H4",))
                       or ema_bias(t, d, ("D1",))
                       or ema_bias(t, d, ("H1",))
                       or ha_bias(t, d, "H1"))
            if need_m1:
                t_m1 = trigger_bos(t, d, stop, "M1")
            if t_m1:
                if ema_bias(t, d, ("D1", "H4")):
                    plans["hier_m1"] = t_m1
                    hour = pd.Timestamp(fr["M5"].end[t_m1[0]]).hour
                    if 7 <= hour < 21:
                        plans["session_hier_m1"] = t_m1
                if ema_bias(t, d, ("H4",)):
                    plans["h4_only_m1"] = t_m1
                if ema_bias(t, d, ("D1",)):
                    plans["d1_only_m1"] = t_m1
                if ema_bias(t, d, ("H1",)):
                    plans["h1_ema_m1"] = t_m1
                if ha_bias(t, d, "H1"):
                    plans["ha_h1_m1"] = t_m1
            if ema_bias(t, d, ("D1", "H4")):
                t_m5 = trigger_bos(t, d, stop, "M5")
                if t_m5:
                    plans["hier_m5bos"] = t_m5
                t_ha = trigger_ha(t, d, stop)
                if t_ha:
                    plans["hier_ha_trig"] = t_ha
            if ha_bias(t, d, "H4"):
                if t_ha is None:
                    t_ha = trigger_ha(t, d, stop)
                if t_ha:
                    plans["ha_both"] = t_ha
            for v, (idx, entry) in plans.items():
                funnel[v] += 1
                if busy[v] is not None and m5.end[idx] <= busy[v]:
                    continue
                r, exit_t = simulate_m5(fr, idx, d, entry, stop)
                if r is None:
                    continue
                res[v].append(r)
                busy[v] = exit_t
        out[shape] = {v: named_row(summ(res[v]), SPREAD, _hier.SPREAD, overlap=("exit_time_per_variant_v1", "per_shape_variant"))
                  for v in VARIANTS}
        out[shape]["_setups"] = len(rows)
        out[shape]["_funnel"] = funnel
        earners = _earners(out[shape], VARIANTS)
        out[shape]["_earners"] = earners
        print(shape, "setups", len(rows), "solo",
              out[shape]["solo"], "EARNERS", earners,
              {v: out[shape][v] for v in earners}, flush=True)
    if not sum(v.get("_setups", 0) for v in out.values()
               if isinstance(v, dict)):
        print("INCONCLUSIVE: zero setups — report not "
              "overwritten")
        return 3
    _refusal = _out_refusal(dest / "hierarchy2.json")
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "hierarchy2.json").write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    print("WROTE", dest / "hierarchy2.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
