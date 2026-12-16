"""Paul-bot setup types measurement (setups lane 2026-12-14).

PREDECLARED before measuring.  Owner shared Paul bot setup
taxonomy as input seed: M15 RBS+H4 (+3.95R his), M15 QM+DAILY
(+2.64R), Fresh levels HTF+POC (+1.68R), M15 leftshoulder+H4
(+1.66R), RETEST leftshoulder+HTF (+1.54R), Fresh levels HTF
(+1.20R), QM H4/D (-0.46R).  His R totals are his bot's; we
verify the SETUP TYPES in our data, compose don't consume.

Shapes: collectors in goldenswing/playbooks/paul_setups.py
(rbs, fresh, fresh_poc, left_shoulder, left_shoulder_retest);
QM shapes measured from the existing QM engine (qm_m15_daily
causal daily bias; qm_h4 = same engine/params on H4 + causal
daily bias; qm_d1 existing).

Variants per Paul shape (same for every shape):
  solo        entry first M5 close at/after setup close
  bias_h4     H4 EMA200 bias agrees, solo entry
  bias_ema    D1+H4 EMA200 bias agrees, solo entry
  hier_h4_m1  H4 EMA200 bias + M1 BOS trigger sequence
  hier_m1     D1+H4 EMA200 bias + M1 BOS trigger
  hier_m5     D1+H4 EMA200 bias + M5 BOS trigger
  hier_ha     H4 HA bias + M5 HA trigger
  counter_m1  D1+H4 EMA200 counter-bias + M1 BOS trigger
Sequence: bias last closed HTF bar; trigger within 4h; opposite
BOS first kills; close beyond stop before trigger kills; entry
trigger close; stop setup stop; target 1.5R; timeout 288 M5;
spread 0.24 charged; friction spread/risk>0.10 refused; one
trade at a time per shape+variant; halves by trade order.
Wire rule: exp>0 AND both halves>0 AND n>=30; among wiring
variants the highest-exp variant registers (named selection).
M1 frame starts 2026-09-01: m1 variants cover that window only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import _F, _norm
from goldenswing.playbooks.owner_method import Trigger, bos_events, simulate
from goldenswing.playbooks.paul_setups import (
    fresh_level_setups,
    left_shoulder_setups,
    rbs_setups,
)
from goldenswing.playbooks.qm_d1 import QMD1Playbook
from goldenswing.playbooks.qm_m5 import M5_PARAMS, QMParams, QMPlaybookBase
from goldenswing.playbooks.qm_m15 import QMM15Playbook
from goldenswing.playbooks.qm_m15_daily import d1_bias_from_frame

SPREAD = 0.24
VARIANTS = ("solo", "bias_h4", "bias_ema", "hier_h4_m1",
            "hier_m1", "hier_m5", "hier_ha", "counter_m1")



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
        if isinstance(r, (bool, str)) or type(r).__name__ == "bool_":
            nonfinite += 1
            continue
        try:
            v = float(r)
        except (TypeError, ValueError):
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
    if isinstance(x, (bool, str)) or type(x).__name__ == "bool_":
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if _isfinite(v) else None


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
    wins = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r < 0)
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen, "exp": round(float(np.mean(rs)), 4),
            "pf": round(wins / losses, 2) if losses else None,
            "total": round(float(np.sum(rs)), 2),
            "h1": round(float(np.mean(rs[:h])), 4) if h else None,
            "h2": round(float(np.mean(rs[h:])), 4) if h else None}


def main():
    fr = {}
    for tf in ("M1", "M5", "M15", "H1", "H4", "D1"):
        fr[tf] = _F(tf, _norm(obd.load(tf)))
    m5, m5df = fr["M5"], fr["M5"].df
    bos = {tf: bos_events(fr[tf].df) for tf in ("M1", "M5")}
    bos_t = {tf: np.array([fr[tf].end[i] for i, _ in bos[tf]])
             for tf in bos}

    def bias_ok(kind, t, d):
        if kind == "none":
            return True
        if kind == "ha":
            f = fr["H4"]
            i = f.closed_idx(t)
            if i < 200:
                return False
            ha_o, _h, _l, ha_c = f.ha
            return (ha_c[i] - ha_o[i]) * d > 0 and \
                (ha_c[i] - f.ema200[i]) * d > 0
        want = -d if kind == "counter" else d
        for tf in (("H4",) if kind == "h4" else ("D1", "H4")):
            f = fr[tf]
            i = f.closed_idx(t)
            if i < 200 or (f.c[i] - f.ema200[i]) * want <= 0:
                return False
        return True

    def trigger(kind, t, d, stop):
        deadline = t + np.timedelta64(4, "h")
        if kind == "solo":
            i = int(np.searchsorted(m5.end, t, side="left"))
            return (i, float(m5.c[i])) if i < len(m5.c) else None
        if kind == "ha_m5":
            ha_o, ha_h, ha_l, ha_c = m5.ha
            a = int(np.searchsorted(m5.end, t, side="right"))
            for k in range(a, len(m5.c)):
                if m5.end[k] > deadline:
                    return None
                if (m5.c[k] - stop) * d <= 0:
                    return None
                rng = max(ha_h[k] - ha_l[k], 1e-12)
                if (ha_c[k] - ha_o[k]) * d <= 0:
                    continue
                opp = (ha_h[k] - max(ha_o[k], ha_c[k])) if d > 0 \
                    else (min(ha_o[k], ha_c[k]) - ha_l[k])
                if opp <= 0.25 * rng:
                    return k, float(m5.c[k])
            return None
        tf = "M1" if kind == "m1_bos" else "M5"
        events, times_ev, ev_fr = bos[tf], bos_t[tf], fr[tf]
        j = int(np.searchsorted(times_ev, t, side="right"))
        trig = None
        while j < len(events) and times_ev[j] <= deadline:
            if events[j][1] != d:
                return None
            trig = events[j][0]
            break
        if trig is None:
            return None
        a = int(np.searchsorted(m5.end, t, side="right"))
        b = int(np.searchsorted(m5.end, ev_fr.end[trig],
                                side="right"))
        seg = m5.c[a:b]
        if len(seg) and ((seg - stop) * d <= 0).any():
            return None
        idx = m5.closed_idx(ev_fr.end[trig])
        return (idx, float(m5.c[idx])) if idx >= 0 else None

    spec = {
        "solo": ("none", "solo"), "bias_h4": ("h4", "solo"),
        "bias_ema": ("ema", "solo"),
        "hier_h4_m1": ("h4", "m1_bos"),
        "hier_m1": ("ema", "m1_bos"),
        "hier_m5": ("ema", "m5_bos"),
        "hier_ha": ("ha", "ha_m5"),
        "counter_m1": ("counter", "m1_bos"),
    }

    def run(setups):
        out = {}
        for var in VARIANTS:
            bk, tk = spec[var]
            rs, active_until = [], -1
            for setup in sorted(setups, key=lambda r: r[0]):
                t, d, stop = setup[0], int(setup[1]), float(setup[2])
                if not bias_ok(bk, t, d):
                    continue
                got = trigger(tk, t, d, stop)
                if got is None:
                    continue
                i, entry = got
                if i <= active_until or i >= len(m5df) - 1:
                    continue
                if _fin(entry) is None or _fin(stop) is None \
                        or not _dir_ok(d):
                    continue
                risk = (float(entry) - float(stop)) * int(d)
                if not risk > 0 or SPREAD / risk > 0.10:
                    continue
                target = entry + d * 1.5 * risk
                sim = simulate(m5df, Trigger("paul", i, d, entry,
                                             stop, target),
                               spread=SPREAD, timeout=288)
                if sim is None:
                    continue
                if sim["why"] == "timeout" \
                        and i + 1 + 288 > len(m5df):
                    continue  # truncated horizon unmeasured
                active_until = int(sim["exit"])
                rs.append(float(sim["r"]))
            out[var] = summ(rs)
        return out

    shapes = {
        "rbs_m15": rbs_setups(fr["M15"]),
        "fresh_htf": fresh_level_setups(fr),
        "fresh_htf_poc": fresh_level_setups(fr, poc_confluence=True),
        "fresh_htf_poc_magnet": fresh_level_setups(
            fr, poc_magnet=True),
        "left_shoulder_m15": left_shoulder_setups(fr["M15"]),
        "left_shoulder_retest_m15": left_shoulder_setups(
            fr["M15"], retest=True),
    }
    results = {name: {"setups": len(s), **run(s)}
               for name, s in shapes.items()}

    # QM shapes from the existing engine (own simulator/exits)
    def qm_candidates(pb, tf, daily_bias=False):
        df = fr[tf].df
        ctx = EngineContext(
            df=df.set_index(pd.DatetimeIndex(df["time"])),
            states=[], years=1.0, instrument="XAUUSD")
        if daily_bias:
            # causal: bias as of each candidate is approximated
            # by re-running per bias segment is costly; use the
            # registered hier measurement instead (recorded).
            pass
        return pb.candidates(ctx)

    class QMH4(QMPlaybookBase):
        params = QMParams(
            swing_n=M5_PARAMS.swing_n, atr_n=M5_PARAMS.atr_n,
            min_leg_atr=M5_PARAMS.min_leg_atr,
            min_fail_atr=M5_PARAMS.min_fail_atr,
            stop_buffer_atr=M5_PARAMS.stop_buffer_atr,
            min_target_r=M5_PARAMS.min_target_r,
            max_pattern_bars=40, max_retrace_bars=16,
            max_hold_bars=16,
            displacement_body_atr=M5_PARAMS.displacement_body_atr,
            min_stop_atr=M5_PARAMS.min_stop_atr,
            max_stop_atr=M5_PARAMS.max_stop_atr,
            base_score=M5_PARAMS.base_score,
            kind="qm_h4", name="qm_h4")
        name = "qm_h4"
        description = "QM H4 measurement shape"
        context_description = "measurement only"
        live = True
        live_threshold = 0.0

    d1df = fr["D1"].df
    for name, pb, tf in (("qm_m15", QMM15Playbook(), "M15"),
                         ("qm_h4", QMH4(), "H4"),
                         ("qm_d1", QMD1Playbook(), "D1")):
        cands = qm_candidates(pb, tf)
        rs = [c.outcome.r_net for c in cands]
        # causal daily-bias subset: bias from D1 bars completed
        # before candidate entry time
        rs_daily = []
        for c in cands:
            t = fr[tf].end[c.entry_index] \
                if 0 <= c.entry_index < len(fr[tf].c) else None
            if t is None:
                continue
            sub = d1df[pd.DatetimeIndex(d1df["time"])
                       + pd.Timedelta(days=1) <= pd.Timestamp(t)]
            if d1_bias_from_frame(sub) == int(
                    c.outcome.signal.direction):
                rs_daily.append(c.outcome.r_net)
        results[name] = {"candidates": len(cands),
                         "base": summ(rs),
                         "daily_bias": summ(rs_daily)}
    print(json.dumps(results, indent=1, default=str, allow_nan=False))


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: paul_setups_variants.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: paul_setups_variants.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    main()
