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
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured; candidate r_net rows name the producer charge proven per population from the precharged stamp. Legacy rows: re-run, never relabel.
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
from spread_naming import (candidate_named_row,
                           candidate_outcomes_for, named_row)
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



SPREAD = 0.24
VARIANTS = ("solo", "bias_h4", "bias_ema", "hier_h4_m1",
            "hier_m1", "hier_m5", "hier_ha", "counter_m1")



from math import fsum as _fsum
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
            for setup in sorted(set(setups), key=lambda r: r[0]):
                # int(True)==1 laundered a bool direction; check
                # the stored type before converting anything.
                if not _dir_ok(setup[1]) \
                        or _fin(setup[2]) is None:
                    continue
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
            out[var] = named_row(summ(rs), SPREAD, overlap=("sequential_setup_time_exit_bar_v1", "per_variant"))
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
        _seen, _uniq = set(), []
        for _c in cands:
            if id(_c) in _seen:
                continue
            _seen.add(id(_c))
            _uniq.append(_c)
        cands = _uniq
        rs = [c.outcome.r_net for c in cands]
        ocs = [c.outcome for c in cands]
        # causal daily-bias subset: bias from D1 bars completed
        # before candidate entry time
        rs_daily = []
        ocs_daily = []
        for c in cands:
            t = fr[tf].end[c.entry_index] \
                if 0 <= c.entry_index < len(fr[tf].c) else None
            if t is None:
                continue
            sub = d1df[pd.DatetimeIndex(d1df["time"])
                       + pd.Timedelta(days=1) <= pd.Timestamp(t)]
            if _dir_ok(c.outcome.signal.direction) \
                    and d1_bias_from_frame(sub) == int(
                        c.outcome.signal.direction):
                rs_daily.append(c.outcome.r_net)
                ocs_daily.append(c.outcome)
        results[name] = {
            "candidates": len(cands),
            "base": candidate_named_row(
                summ(rs), candidate_outcomes_for(rs, ocs), overlap=("candidate_pool_producer_spacing_v1", "per_playbook"), pool_playbooks={name: len(rs)}),
            "daily_bias": candidate_named_row(
                summ(rs_daily),
                candidate_outcomes_for(rs_daily, ocs_daily), overlap=("candidate_pool_producer_spacing_v1", "per_playbook"), pool_playbooks={name: len(rs_daily)})}
    print(json.dumps(results, indent=1, default=str, allow_nan=False))
    return results


def _exit_code(results) -> int:
    total = 0
    for row in results.values():
        if type(row) is not dict:
            continue
        total += row.get("setups", 0) or 0
        total += row.get("candidates", 0) or 0
    return 0 if total else 3


if __name__ == "__main__":
    raise SystemExit(_exit_code(main(sys.argv[1:])))
