"""Dead-verdict census re-measurement (deadcensus lane 2026-12-12).

Owner correction 2026-12-12 21:23 UTC: measurements were
single-timeframe; not everything is meant for one timeframe;
hierarchy (HTF bias/context -> setup TF -> LTF trigger,
sequenced) + Heikin Ashi + different approaches BEFORE calling
anything dead.  The hierarchy lane applied that to 11 shapes
(registry 70).  This script applies it to every other strong
(b)-class verdict from the census of lane records (55 verdicts:
20 stands / 24 unproven / 11 not-a-shape; record in
~/workspace/gs-deadcensus-verify/LANE_RECORD.md).

PREDECLARED before measuring (this docstring is the declaration;
no variant added/removed after seeing numbers):

Shapes (setup detectors imported unchanged, never redefined):
  Registry producers, gate-passing exactly as hierarchy lane
  (context check, live_threshold score, geometry floor,
  friction), threaded with set_frames/set_formation exactly as
  floor_repair_replay.collect does:
    auction_value_acceptance / auction_value_rejection /
    auction_lvn_traversal (H1 formation, M15 trigger clock)
    turtle_soup / judas_swing / sweep_reversal (H1 roster)
    mean_reversion_failed_continuation /
    mean_reversion_extension_fade (H1 formation, M15 clock)
    session_opening_breakout / session_opening_failure /
    session_drive_reversal / session_asia_sweep (H1/M15)
  ifvg_m15  inversion FVG on M15 (owner-method lane rejected it
    raw -0.113R n=745, never isolated inside a framework):
    bearish FVG zone [h[i], lo[i-2]] (h[i] < lo[i-2]) inverted
    by a close above lo[i-2] within 48 bars -> long setup at
    that close, stop = h[i] (zone bottom); mirror for bullish
    FVG inverted down.  First inversion per zone only.
  rsi_divergence_m15  never measured in any record: M15 fractal
    swing highs with RSI14 lower-high (bearish) / swing lows
    with RSI14 higher-low (bullish), swings 5-60 bars apart,
    second swing confirmed (2-bar fractal); setup at confirm
    bar close, stop beyond second swing + 0.1xATR14.
  stochrsi_cross_m15  TV-mining's only consistent oscillator
    read (cross down through 80, both halves negative forward
    return): StochRSI(14,14,3,3) cross down 80 -> short setup,
    cross up 20 -> long setup, M15 close, stop 1xATR14 beyond
    entry.  Symmetric declared form.
  chart patterns thin-positive in patterns-mtf/breadth records,
    strategy_breadth.chart_pattern_trades on H1 unchanged:
    flag, head_shoulders, inv_head_shoulders, channel_up,
    channel_dn, rectangle_up (names as the detector emits;
    absent names reported as absent, not substituted).
  fib extension targets on hierarchy entries: fib setups
    exactly as hierarchy lane (50-61.8% zone hold, M15), entry
    exactly fib_hier_m1 (D1+H4 EMA200 bias + M1 BOS trigger),
    exit target variants: 1.5R control / ext1272 / ext1618 /
    structural (nearest confirmed M15 fractal swing beyond
    impulse extreme B within prior 200 M15 bars at setup).
    Target at/behind entry -> that variant skips the trade
    (counted in funnel).

Hierarchy variants (same 9 as hierarchy lane, same sequence
rules): solo / bias_only / trig_only / hier / hier_pd /
hier_ha_bias / hier_ha_trig / hier_ha_both / hier_m1.
Plus ONE declared extra for reversal-thesis shapes (registry
reversal=True among the producers above, and rsi_divergence):
  hier_m1_counter  D1+H4 EMA200 bias OPPOSITE the trade
    direction (fade the HTF extension) + M1 BOS trigger in
    the trade direction.  Bias agreement is anti-thesis for a
    reversal shape; this is its trader form.

Exits unified on M5: target 1.5R (fib-ext arm excepted),
stop-first same bar, $0.24 spread as spread/risk, friction
refusal spread/risk > 0.10, timeout 288 M5 bars marked at
close, one trade at a time per shape+variant (non-overlap),
halves by trade order.  Real MT5 export, same frames as
hierarchy lane.  Wire rule (hierarchy lane bar): expectancy
> 0 AND both halves > 0 AND n >= 30.  Thin positive cells are
watch, never wired, never called dead.
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured. Legacy rows: re-run, never relabel.
"""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hierarchy_variants as _hier
from hierarchy_variants import Frame, simulate_m5, summ
from spread_naming import named_row

from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live.atr import atr_series
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.owner_method import bos_events, swings
from goldenswing.playbooks.strategy_breadth import chart_pattern_trades
from goldenswing.reader.reader import MarketReader

SPREAD = 0.24
VARIANTS = ("solo", "bias_only", "trig_only", "hier", "hier_pd",
            "hier_ha_bias", "hier_ha_trig", "hier_ha_both",
            "hier_m1", "hier_m1_counter")
PRODUCERS = (
    "auction_value_acceptance", "auction_value_rejection",
    "auction_lvn_traversal", "turtle_soup", "judas_swing",
    "sweep_reversal", "mean_reversion_failed_continuation",
    "mean_reversion_extension_fade", "session_opening_breakout",
    "session_opening_failure", "session_drive_reversal",
    "session_asia_sweep")
PATTERNS = ("flag", "head_shoulders", "inv_head_shoulders",
            "channel_up", "channel_dn", "rectangle_up")


def producer_setups(fr):
    """Gate-passing registry candidates -> setup rows.

    Threading exactly as floor_repair_replay.collect; gate
    exactly as hierarchy lane's registry arm.  Returns
    {name: (rows, reversal_flag, funnel_counts)}.
    """
    frames = {tf: fr[tf].df.set_index(
        pd.DatetimeIndex(fr[tf].df["time"])) for tf in fr}
    states_cache = {}
    out = {}
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in PRODUCERS:
            continue
        pb = spec.playbook_class()
        if hasattr(pb, "set_frames"):
            params = inspect.signature(pb.set_frames).parameters
            kw = {}
            for tf in ("M5", "M15", "H1", "H4", "D1"):
                for key in (f"{tf.lower()}_df", tf.lower()):
                    if key in params:
                        kw[key] = frames[tf]
            pb.set_frames(**kw)
        clock = spec.native_tf
        if hasattr(pb, "set_formation") and spec.trigger_tf:
            clock = spec.trigger_tf
            if hasattr(pb, "set_formation_tf"):
                pb.set_formation_tf(clock)
            pb.set_formation(frames[spec.native_tf],
                             spec.native_tf)
        if hasattr(pb, "set_h4_frame"):
            pb.set_h4_frame(frames["H4"])
        if clock not in states_cache:
            states_cache[clock] = MarketReader().read(
                frames[clock])
        ctx = EngineContext(df=frames[clock],
                            states=states_cache[clock],
                            years=12.3 / 12,
                            instrument="XAUUSD")
        cands = pb.candidates(ctx)
        f = fr[clock]
        rows, gated = [], 0
        for cand in cands:
            sig = cand.outcome.signal
            try:
                ok, _ = pb.check_context(cand, ctx)
            except Exception:  # noqa: BLE001
                ok = False
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2 if sig.entry_zone else 0)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            fric = assess_entry_friction(
                entry=entry,
                stop=sig.broker_stop or sig.invalidation,
                spread_price=SPREAD)
            if ok and cand.base_score >= pb.live_threshold \
                    and not geo.refused \
                    and not getattr(fric, "refused", False):
                gated += 1
                i = cand.entry_index
                rows.append((f.end[i], int(sig.direction),
                             float(sig.broker_stop
                                   or sig.invalidation),
                             float(f.c[i])))
        rows.sort(key=lambda r: r[0])
        out[spec.name] = (rows, bool(spec.reversal),
                          {"cands": len(cands), "gated": gated})
        print(spec.name, clock, "cands", len(cands),
              "gated", gated, flush=True)
    return out


def ifvg_setups(m15):
    h, lo, c = m15.h, m15.lo, m15.c
    out = []
    for i in range(2, len(c)):
        if h[i] < lo[i - 2]:  # bearish FVG, zone [h[i], lo[i-2]]
            top, bot = lo[i - 2], h[i]
            for k in range(i + 1, min(len(c), i + 49)):
                if c[k] > top:
                    out.append((m15.end[k], 1, float(bot),
                                float(c[k])))
                    break
                if c[k] < bot:
                    break
        elif lo[i] > h[i - 2]:  # bullish FVG [h[i-2], lo[i]]
            top, bot = lo[i], h[i - 2]
            for k in range(i + 1, min(len(c), i + 49)):
                if c[k] < bot:
                    out.append((m15.end[k], -1, float(top),
                                float(c[k])))
                    break
                if c[k] > top:
                    break
    out.sort(key=lambda r: r[0])
    return out


def rsi14(c):
    d = np.diff(c, prepend=c[0])
    up = np.where(d > 0, d, 0.0)
    dn = np.where(d < 0, -d, 0.0)
    au = pd.Series(up).ewm(alpha=1 / 14, adjust=False).mean()
    ad = pd.Series(dn).ewm(alpha=1 / 14, adjust=False).mean()
    return (100 - 100 / (1 + au / ad.replace(0, np.nan))
            ).to_numpy()


def divergence_setups(m15):
    h, lo, c = m15.h, m15.lo, m15.c
    r = rsi14(c)
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    out = []
    for a in range(len(sw)):
        for b in range(a + 1, len(sw)):
            (ia, pa, ka), (ib, pb, kb) = sw[a], sw[b]
            if ib - ia > 60:
                break
            if ka != kb or ib - ia < 5 or ib + 2 >= len(c):
                continue
            k = ib + 2  # fractal confirm bar
            if ka == 1 and pb > pa and r[ib] < r[ia]:
                out.append((m15.end[k], -1,
                            float(pb + 0.1 * atr[k]),
                            float(c[k])))
            elif ka == -1 and pb < pa and r[ib] > r[ia]:
                out.append((m15.end[k], 1,
                            float(pb - 0.1 * atr[k]),
                            float(c[k])))
    out.sort(key=lambda r: r[0])
    return out


def stochrsi_setups(m15):
    h, lo, c = m15.h, m15.lo, m15.c
    r = pd.Series(rsi14(c))
    mn = r.rolling(14).min()
    mx = r.rolling(14).max()
    stoch = ((r - mn) / (mx - mn).replace(0, np.nan) * 100)
    k = stoch.rolling(3).mean().to_numpy()
    atr = atr_series(h, lo, c)
    out = []
    for i in range(1, len(c)):
        if np.isnan(k[i]) or np.isnan(k[i - 1]):
            continue
        if k[i - 1] >= 80 > k[i]:
            out.append((m15.end[i], -1,
                        float(c[i] + atr[i]), float(c[i])))
        elif k[i - 1] <= 20 < k[i]:
            out.append((m15.end[i], 1,
                        float(c[i] - atr[i]), float(c[i])))
    return out


def fib_setups_ab(m15):
    """Hierarchy lane fib setups, carrying impulse A/B prices."""
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    out, used = [], set()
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
                    break
                in_zone = (lo[k] <= lvl50 if d > 0
                           else h[k] >= lvl50)
                if in_zone:
                    stop = lvl618 - d * 0.1 * atr[k]
                    out.append((m15.end[k], d, float(stop),
                                float(c[k]), float(pa),
                                float(pb), k))
                    used.add((ib, d))
                    break
    out.sort(key=lambda r: r[0])
    return out



from math import isfinite as _isfinite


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
    elif type(x) in (np.float64, np.float32,
                     np.int64, np.int32):
        # Exact numpy types only: a class NAMED float64 in
        # a spoofed numpy module carried a lying item()
        # callback into the check (census10c).
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    # Exact types: a class NAMED int64 with a lying __int__
    # passed the old type-name check (scripts7a).
    if type(d) is int:
        return d in (1, -1)
    return (type(d) in (np.int64, np.int32)
            and int(d.item()) in (1, -1))


def _idx_ok(i, n):
    if type(i) is int:
        v = i
    elif type(i) in (np.int64, np.int32):
        v = int(i.item())
    else:
        return False
    return type(n) is int and 0 <= v < n


def _declared_shapes():
    """Every shape this census declared before measuring:
    producers + isolated shapes + patterns + fib arm.  A
    declared shape absent from the report is an incomplete
    census, never a silent omission (census7c)."""
    return (list(PRODUCERS)
            + ["ifvg_m15", "rsi_divergence_m15",
               "stochrsi_cross_m15"]
            + [f"pattern_{name}" for name in PATTERNS]
            + ["fib_ext_on_hier_m1"])


def _row_time_key(t):
    # The same instant respelled (space/T separator, Z vs
    # +00:00, fractional zeros, a shifted UTC offset) is
    # the same setup (census9c/10c).
    # Epoch / slash / minute-precision dress (census11c)
    # names the same instant as the ISO spelling.
    if type(t) in (int, float) and _fin(t) is not None \
            and 0 < t < 4102444800:
        from datetime import datetime, timezone

        return datetime.fromtimestamp(
            t, timezone.utc).isoformat()
    text = str(t).strip().replace("/", "-")
    text = text.replace(" ", "T", 1)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        from datetime import datetime, timezone

        stamp = datetime.fromisoformat(text)
    except ValueError:
        return text
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).isoformat()


def _row_dir_key(d):
    if type(d) is bool:
        return None
    if type(d) is int and d in (1, -1):
        return d
    if type(d) is str and d.strip().casefold() in (
            "1", "-1", "+1", "long", "short", "buy", "sell"):
        word = d.strip().casefold()
        return 1 if word in ("1", "+1", "long", "buy") else -1
    if type(d) is float and d in (1.0, -1.0):
        return int(d)
    if _dir_ok(d):
        return int(d.item())
    return None


def _dedupe_rows(rows):
    """Duplicate setup rows counted once (census7c): the same
    (time, direction, stop, price) twice inflated the funnel
    and read as two independent setups.  Census8c: stop/price
    jitter within a tick is the same setup respelled.
    Census9c: a jitter chain (90.00/90.05/90.10) anchors on
    every seen row, dropped ones included, so the chain
    cannot walk a duplicate past the tick window; time and
    direction respellings fold; a NaN stop/price row is junk
    and never counted at all."""
    seen, out = [], []
    if isinstance(rows, (set, frozenset)):
        # Set dress (census12c): order is not evidence;
        # sort so which duplicate spelling survives is
        # deterministic, never hash-order judged.
        rows = sorted(rows, key=repr)
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 4:
            continue
        t, d, stop, price = row[:4]
        direction = _row_dir_key(d)
        if direction is None or _fin(stop) is None \
                or _fin(price) is None:
            continue
        key = (_row_time_key(t), direction,
               _fin(stop), _fin(price))
        duplicate = any(
            st == key[0] and sd == key[1]
            and abs(ss - key[2]) <= 0.05
            and abs(sp - key[3]) <= 0.05
            for st, sd, ss, sp in seen)
        seen.append(key)
        if duplicate:
            continue
        out.append(row)
    return out


def _report_errors(out):
    """Completeness/soundness verdict for the census report
    (census7c): missing declared shape, a shape with setups
    but zero measured trades in every variant, n past the
    setup count, or a non-finite expectancy is INCONCLUSIVE
    — the report is not overwritten and rc is not 0."""
    if type(out) is not dict:
        return ["report is not a dict"]
    errors = []
    declared = _declared_shapes()
    for shape in out:
        if shape not in declared:
            # Never echo the undeclared name: it is untrusted
            # text headed for the INCONCLUSIVE print (9c).
            errors.append("undeclared shape in report")
    known_variants = set(VARIANTS) | {
        "r15_control", "ext1272", "ext1618", "structural"}
    for shape in declared:
        entry = out.get(shape)
        if type(entry) is not dict:
            errors.append(f"declared shape missing: {shape}")
            continue
        setups = entry.get("_setups")
        if type(setups) is not int or not 0 <= setups <= 10 ** 7:
            errors.append(f"{shape}: setups not counted")
            continue
        # Extra entry keys ride into the written report
        # unexamined (census9c) — a "_note" carrying a secret
        # was accepted verbatim.  Funnel/producer are counts.
        for key in entry:
            if key not in known_variants and key not in (
                    "_setups", "_funnel", "_producer"):
                errors.append(f"{shape}: undeclared entry key")
        funnel = entry.get("_funnel")
        if funnel is not None and (
                type(funnel) is not dict or any(
                    k not in known_variants
                    or type(v) is not int
                    or not 0 <= v <= setups
                    for k, v in funnel.items())):
            errors.append(f"{shape}: funnel not counts")
        producer = entry.get("_producer")
        # Producer allowlist (census12c): the producer
        # writes cands/gated/present only; currency-affix
        # twins (usd_votes, votes_xau, gated_usd, count2)
        # minted counters / bypassed the gated check.
        if producer is not None and (
                type(producer) is not dict or any(
                    k not in ("cands", "gated", "present")
                    or not (type(v) is bool
                            or (type(v) is int
                                and 0 <= v <= 10 ** 7))
                    for k, v in producer.items())):
            errors.append(f"{shape}: producer not counts")
        variants = [v for v in entry
                    if type(v) is str
                    and not v.startswith("_")]
        if not variants:
            # Even a zero-setup shape carries its variant rows
            # in an honest report (census8c).
            errors.append(f"{shape}: no variant rows")
        measured = 0
        for variant in variants:
            row = entry[variant]
            if variant not in known_variants:
                errors.append(
                    f"{shape}: undeclared variant")
                continue
            if type(row) is not dict:
                errors.append(f"{shape}/{variant}: junk row")
                continue
            if not set(row) <= {"n", "exp", "total", "pf",
                                "h1", "h2", "nonfinite",
                                "censored"}:
                errors.append(
                    f"{shape}/{variant}: undeclared row key")
                continue
            n = row.get("n")
            if type(n) is not int or not 0 <= n <= setups:
                errors.append(
                    f"{shape}/{variant}: n={n!r} past "
                    f"setups={setups}")
                continue
            measured += n
            # The whole row must agree with itself (census8c):
            # forged pf/total/halves rode past an exp-only
            # check into the accepted report.
            exp, total, pf = (row.get("exp"), row.get("total"),
                              row.get("pf"))
            if n == 0:
                if any(row.get(k) is not None for k in (
                        "exp", "total", "pf", "h1", "h2")):
                    errors.append(
                        f"{shape}/{variant}: n=0 row carries "
                        "a forged measurement")
                dropped = sum(
                    row.get(k) for k in ("nonfinite", "censored")
                    if type(row.get(k)) is int
                    and row.get(k) >= 0)
                if any(type(row.get(k)) is not int
                       or row.get(k) < 0
                       for k in ("nonfinite", "censored")) \
                        or dropped > setups:
                    errors.append(
                        f"{shape}/{variant}: dropped counts "
                        "past setups")
                continue
            def _ok(v, cap=1e6):
                # Huge-int dress (census12c):
                # isfinite(10**400) raised, not refused.
                return type(v) in (int, float) \
                    and abs(v) <= cap and _isfinite(v)
            if not (_ok(exp) and _ok(total, 1e9)):
                errors.append(
                    f"{shape}/{variant}: expectancy/total not "
                    f"finite ({exp!r}/{total!r})")
                continue
            # summ() rounds exp 4dp / total 2dp: honest
            # slack is 0.00005*n + 0.005, not 0.01*n+0.05
            # (census10c inflated-total dressing).
            if abs(total - exp * n) > 0.00005 * n + 0.006:
                errors.append(
                    f"{shape}/{variant}: total {total!r} != "
                    f"exp*n ({exp!r}*{n})")
            # Producer precision (census11c): summ()
            # rounds exp/halves 4dp, total/pf 2dp.
            def _precise(v, places):
                return v is None or (
                    type(v) in (int, float)
                    and abs(v) <= 1e12
                    and abs(v - round(v, places)) <= 1e-9)
            if not (_precise(exp, 4) and _precise(total, 2)
                    and _precise(row.get("h1"), 4)
                    and _precise(row.get("h2"), 4)
                    and _precise(pf, 2)):
                errors.append(
                    f"{shape}/{variant}: non-producer "
                    "precision")
            if n == 1 and pf not in (None, 0, 0.0):
                errors.append(
                    f"{shape}/{variant}: single-trade pf "
                    f"{pf!r}")
            if pf is not None and not (_ok(pf) and pf >= 0):
                errors.append(
                    f"{shape}/{variant}: pf not sound ({pf!r})")
            elif total > 0.05 and pf is not None and pf <= 1:
                errors.append(
                    f"{shape}/{variant}: pf {pf!r} under a "
                    "positive total")
            elif total < -0.05 and (pf is None or pf >= 1):
                errors.append(
                    f"{shape}/{variant}: pf {pf!r} over a "
                    "negative total")
            elif pf == 0 and total >= -0.05:
                errors.append(
                    f"{shape}/{variant}: pf 0 over a "
                    "non-negative total")
            elif exp > 0.00005 and pf is not None and pf < 1:
                # pf<1 is a negative total whatever the
                # rounded total says (census10c boundary).
                errors.append(
                    f"{shape}/{variant}: pf {pf!r} under a "
                    "positive expectancy")
            elif exp < -0.00005 and (pf is None or pf > 1):
                errors.append(
                    f"{shape}/{variant}: pf {pf!r} over a "
                    "negative expectancy")
            # Halves must exist and recompose exp (census9c):
            # summ() splits by trade order, h1 empty only at
            # n == 1; forged finite halves (999/999) and
            # missing halves both rode past a finite check.
            h1, h2 = row.get("h1"), row.get("h2")
            n1 = n // 2
            if (n1 and not _ok(h1)) or not _ok(h2) \
                    or (not n1 and h1 is not None):
                errors.append(
                    f"{shape}/{variant}: halves missing or "
                    f"not finite ({h1!r}/{h2!r})")
            else:
                recomposed = ((h1 * n1 if n1 else 0)
                              + h2 * (n - n1)) / n
                # Halves/exp round to 4dp: honest slack
                # ~0.0001; 0.002 let an earner exp ride
                # on two negative halves (census10c).
                if abs(recomposed - exp) > 0.0002:
                    errors.append(
                        f"{shape}/{variant}: halves "
                        f"{h1!r}/{h2!r} do not recompose "
                        f"exp {exp!r}")
            # Dropped/censored rows are part of the setup
            # count (census9c): n + nonfinite + censored past
            # setups mints trades that never existed.
            dropped = 0
            for key in ("nonfinite", "censored"):
                v = row.get(key)
                if type(v) is not int or v < 0:
                    errors.append(
                        f"{shape}/{variant}: {key} not a "
                        f"count ({v!r})")
                else:
                    dropped += v
            if n + dropped > setups:
                errors.append(
                    f"{shape}/{variant}: n+nonfinite+censored "
                    f"past setups={setups}")
        # Funnel/producer counts must feed the rows
        # (census10c): a funnel below the measured n, or
        # gated/cands below the setups they produced, is a
        # forged provenance for the measurement.
        if type(funnel) is dict:
            for variant, row in entry.items():
                if (variant in known_variants
                        and type(row) is dict
                        and type(row.get("n")) is int
                        and type(funnel.get(variant, 0)) is int
                        and funnel.get(variant, 0) < row["n"]):
                    errors.append(
                        f"{shape}/{variant}: funnel "
                        f"{funnel.get(variant, 0)} below "
                        f"measured n={row['n']}")
        if type(producer) is dict:
            cands, gated = (producer.get("cands"),
                            producer.get("gated"))
            if type(gated) is int and gated < setups:
                errors.append(
                    f"{shape}: producer gated={gated} below "
                    f"setups={setups}")
            if type(cands) is int and type(gated) is int \
                    and cands < gated:
                errors.append(
                    f"{shape}: producer cands={cands} below "
                    f"gated={gated}")
        if setups and not measured:
            errors.append(
                f"{shape}: {setups} setups, zero measured "
                "trades in every variant")
    if not sum(e.get("_setups", 0) for e in out.values()
               if type(e) is dict
               and type(e.get("_setups")) is int):
        errors.append("zero setups across the census")
    return errors


def simulate_target(fr, entry_idx, d, entry, stop, target):
    m5 = fr["M5"]
    if (not _dir_ok(d) or not _idx_ok(entry_idx, len(m5.c))
            or _fin(entry) is None or _fin(stop) is None
            or _fin(target) is None):
        return None, None
    entry, stop, target, d = float(entry), float(stop), float(target), int(d)
    risk = (entry - stop) * d
    if not risk > 0 or SPREAD / risk > 0.10:
        return None, None
    if (target - entry) * d <= 0:
        return None, None
    if entry <= 0 or stop <= 0 or target <= 0 \
            or entry_idx >= len(m5.c) - 1:
        # Negative prices / last-bar entry minted R (scripts8b).
        return None, None
    try:
        _c = np.asarray(m5.c, dtype=float)
        _hi = np.asarray(m5.h, dtype=float)
        _lo = np.asarray(m5.lo, dtype=float)
    except (TypeError, ValueError):
        return None, None
    if not (np.isfinite(_c).all() and np.isfinite(_hi).all()
            and np.isfinite(_lo).all()) or (_c <= 0).any() \
            or (_hi < _c).any() or (_lo > _c).any() \
            or (_hi < _lo).any():
        # NaN/impossible bars read as a timeout (scripts8b).
        return None, None
    _a = max(0, entry_idx - 1)
    if not (_lo[_a:entry_idx + 1].min() - SPREAD <= entry
            <= _hi[_a:entry_idx + 1].max() + SPREAD):
        return None, None  # stale fill never traded (scripts8b)
    end = min(entry_idx + 288, len(m5.c) - 1)
    for k in range(entry_idx + 1, end + 1):
        # scripts9b: gap-through stop exits at the bar extreme
        # nearest the stop, never a fabricated -1R fill.
        if d > 0:
            if m5.lo[k] <= stop:
                _exit = min(stop, m5.h[k])
                return (_exit - entry) / risk - SPREAD / risk, \
                    m5.end[k]
            if m5.h[k] >= target:
                return (target - entry) / risk - SPREAD / risk, \
                    m5.end[k]
        else:
            if m5.h[k] >= stop:
                _exit = max(stop, m5.lo[k])
                return (entry - _exit) / risk - SPREAD / risk, \
                    m5.end[k]
            if m5.lo[k] <= target:
                return (entry - target) / risk - SPREAD / risk, \
                    m5.end[k]
    return (m5.c[end] - entry) * d / risk - SPREAD / risk, \
        m5.end[end]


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
    try:
        fr = {tf: Frame(tf) for tf in
              ("M1", "M5", "M15", "H1", "H4", "D1")}
    except (OSError, ValueError, KeyError) as exc:
        print(f"INCONCLUSIVE: input load failed: "
              f"{type(exc).__name__} — report not overwritten")
        return 3
    shapes = {}
    reversal = {}
    funnel0 = {}
    for name, (rows, rev, fn) in producer_setups(fr).items():
        shapes[name] = rows
        reversal[name] = rev
        funnel0[name] = fn
    shapes["ifvg_m15"] = ifvg_setups(fr["M15"])
    shapes["rsi_divergence_m15"] = divergence_setups(fr["M15"])
    reversal["rsi_divergence_m15"] = True
    shapes["stochrsi_cross_m15"] = stochrsi_setups(fr["M15"])
    pats = chart_pattern_trades(fr["H1"].df, fr["H4"].df)
    print("pattern names", sorted(pats), flush=True)
    for name in PATTERNS:
        rows = [(fr["H1"].end[i], int(d), float(stop),
                 float(fr["H1"].c[i]))
                for (i, d, stop, _n) in pats.get(name, [])]
        shapes[f"pattern_{name}"] = sorted(rows)
        funnel0[f"pattern_{name}"] = {
            "present": name in pats}
    shapes = {k: _dedupe_rows(v) for k, v in shapes.items()}
    for k, v in shapes.items():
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
        b = int(np.searchsorted(m5.end, f.end[trig],
                                side="right"))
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
            opp_wick = (ha5_h[k] - max(ha5_o[k], ha5_c[k])) \
                if d > 0 else \
                (min(ha5_o[k], ha5_c[k]) - ha5_l[k])
            if opp_wick <= 0.25 * rng:
                return k, float(m5.c[k])
        return None

    out = {}
    for shape, rows in shapes.items():
        variants = VARIANTS if reversal.get(shape) else \
            VARIANTS[:-1]
        res = {v: [] for v in variants}
        busy = {v: None for v in variants}
        funnel = {v: 0 for v in variants}
        for (t, d, stop, price) in rows:
            m5 = fr["M5"]
            s_idx = m5.closed_idx(t)
            if s_idx < 0:
                continue
            plans = {"solo": (s_idx, price)}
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
            if reversal.get(shape) and ema_bias(t, -d):
                t1 = trigger_bos(t, d, stop, "M1")
                if t1:
                    plans["hier_m1_counter"] = t1
            for v, (idx, entry) in plans.items():
                if v not in res:
                    continue
                funnel[v] += 1
                if busy[v] is not None and m5.end[idx] <= busy[v]:
                    continue
                r, exit_t = simulate_m5(fr, idx, d, entry, stop)
                if r is None:
                    continue
                res[v].append(r)
                busy[v] = exit_t
        out[shape] = {v: named_row(summ(res[v]), SPREAD, _hier.SPREAD, overlap=("exit_time_per_variant_v1", "per_shape_variant"))
                  for v in variants}
        out[shape]["_setups"] = len(rows)
        out[shape]["_funnel"] = funnel
        out[shape]["_producer"] = funnel0.get(shape)
        print(shape, json.dumps(
            {v: out[shape][v] for v in variants}, allow_nan=False), flush=True)

    # fib extension targets on fib_hier_m1 entries
    m15 = fr["M15"]
    sw = swings(m15.h, m15.lo)
    fib_rows = fib_setups_ab(m15)
    print("setups fib_ext_arm", len(fib_rows), flush=True)
    arms = ("r15_control", "ext1272", "ext1618", "structural")
    res = {v: [] for v in arms}
    busy = {v: None for v in arms}
    funnel = {v: 0 for v in arms}
    for (t, d, stop, price, pa, pb, ksetup) in fib_rows:
        if not ema_bias(t, d):
            continue
        t1 = trigger_bos(t, d, stop, "M1")
        if not t1:
            continue
        idx, entry = t1
        risk = (entry - stop) * d
        if risk <= 0:
            continue
        struct = None
        for (si, sp, sk) in sw:
            if si > ksetup - 200 and si + 2 <= ksetup and \
                    ((d > 0 and sk == 1 and sp > pb) or
                     (d < 0 and sk == -1 and sp < pb)) and \
                    (struct is None or (sp - struct) * d < 0):
                struct = sp
        targets = {
            "r15_control": entry + d * 1.5 * risk,
            "ext1272": pa + 1.272 * (pb - pa),
            "ext1618": pa + 1.618 * (pb - pa),
            "structural": struct,
        }
        for v in arms:
            tgt = targets[v]
            if tgt is None:
                continue
            funnel[v] += 1
            if busy[v] is not None and \
                    fr["M5"].end[idx] <= busy[v]:
                continue
            r, exit_t = simulate_target(fr, idx, d, entry,
                                        stop, float(tgt))
            if r is None:
                continue
            res[v].append(r)
            busy[v] = exit_t
    out["fib_ext_on_hier_m1"] = {
        v: named_row(summ(res[v]), SPREAD, overlap=("exit_time_per_variant_v1", "per_variant")) for v in arms}
    out["fib_ext_on_hier_m1"]["_setups"] = len(fib_rows)
    out["fib_ext_on_hier_m1"]["_funnel"] = funnel
    print("fib_ext_on_hier_m1", json.dumps(
        {v: out["fib_ext_on_hier_m1"][v] for v in arms}, allow_nan=False),
        flush=True)

    errors = _report_errors(out)
    if errors:
        print("INCONCLUSIVE: " + "; ".join(errors)
              + " — report not overwritten")
        return 3
    dest = Path("/home/hatch/workspace/gs-deadcensus-verify")
    if dest.is_symlink() or any(
            a.is_symlink() for a in dest.parents) or (dest / "deadcensus.json").is_symlink() or ((dest / "deadcensus.json").exists() and not (dest / "deadcensus.json").is_file()):
        raise SystemExit(f"refusing symlinked dest dir: {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    if not _write_report(dest / "deadcensus.json", json.dumps(
            out, indent=2, default=str, allow_nan=False)):
        raise SystemExit(f"refusing aliased report: {dest}")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: deadcensus_variants.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: deadcensus_variants.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
