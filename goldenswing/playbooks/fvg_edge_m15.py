"""FVGEdgeM15Playbook — FvgGold entry shape on M15 (adopted 2026-12-11).

The FvgGold-EA v2.01 entry mechanics, ported as a GS playbook — the
shape the FVG A/B measured, nothing else:

  - FVG detection: 3-candle gap, bullish iff low(new) > high(old),
    bearish iff high(new) < low(old); gap >= 25 points ($0.025).
  - Limit at the gap edge: buy bottom+1.5 / sell top-1.5.
  - Stop beyond the SAME edge: buy bottom-3.0 / sell top+3.0
    ($4.50 risk).  CODE wins over the EA's README here — the README
    claims the opposite edge; PlaceFVGOrder puts the stop beyond
    the same edge (FvgGold.mq5:737/761).
  - Target 1.5R ($6.75).  BE at +0.5 ATR (SL -> entry +/- 2 points).
  - Pending expiry tied to zone lifetime: a zone is placeable while
    age is in [2, 20] bars and wall time since its middle candle is
    <= 5h; a live pending is cancelled when its zone passes 5h.
    (The EA as coded never expires a pending — one stale GTC
    pending blocked 9 months of trades.  The expiry is the fix.)
  - Max 1 concurrent position+pending in the replay machine.

Deliberately NOT ported (the A/B proved them worthless or worse):

  - The author's 0-100 score and its weights: the score is INVERTED
    (higher scores win less — 50-60: +0.302, 80+: -0.125).  No score
    gate, no score ranking.  The playbook's base score is the
    documented 60.0 placeholder, like the other FVG sleeves —
    uncalibrated, ranking only.
  - The EA gates (HTF-bias hard gate, killzone, $5/day loss limit):
    pure friction — the no-gates variant beats the gated one on
    every cell with 3x the trades.  No gates.

Evidence (prove/gs-fvg-ab-verify, MT5 XAUUSDm M15 2025-12-01 ->
2026-12-11, $0.24/trade, halves split 2026-06-16):

  - A1-nogates (this shape): n=896, +167.74R, exp +0.187, PF 1.45,
    t=+5.00; H1 +0.106 (n=456), H2 +0.272 (n=440).
  - A1 (gates on): +0.151 overall, H2 +0.260.  GS's existing FVG
    baseline OOS (H2): +0.026 combined (fvg_limit -0.011,
    fvg_midline +0.075).  The midline stays best on H1 (+0.708)
    and is NOT displaced — this adoption is M15-specific.

Live-path notes (honest divergences — read before citing the
replay numbers as live expectations):

  - Geometry floor admits ~19% of the shape's trades live.  The
    shape's geometry is FIXED dollars ($4.50 risk / $6.75 target),
    so it passes the floor (inv >= 0.50x ATR, tgt >= 1.00x ATR)
    only when ATR <= $6.75 at placement; median ATR at fill is
    8.75.  Measured on the A1-nogates placements (placement-bar
    Wilder ATR): 172/896 pass; the passed subset keeps exp +0.130
    (H1 +0.074, H2 +0.153), total +22.33R.  The replay's +0.187 is
    NOT the live expectation — the floor is doing its job.  The
    playbook does NOT bypass the floor: it rides the normal
    candidate path (desk, floor, judgment) and the floor refuses
    as it must.
  - Runner pending expiry is 16 M15 bars from placement (4h wall,
    the shared ``pending_expiry_bars`` config); the zone lifetime
    is 20 bars from the zone's middle candle (5h wall).  20/896
    A1-nogates fills (2.2%, +5.43R) happen >16 bars after
    placement and would be cancelled by the runner first.  Small,
    recorded, not a blocker.
  - Live position management is the SHARED doctrine, not the
    FvgGold BE rule.  The batch machine grades the FvgGold exit
    (single 1.5R target, BE at +0.5 ATR touch).  Live, the
    runner's shared management applies (BE "earned" at TP1 /
    funding, ladder banking from the signal's own targets) — the
    same divergence as fvg_limit / fvg_midline, whose batch
    machines have their own exits while live uses shared
    management.  The batch numbers are the playbook's own
    machine; the live path is the shared doctrine.
  - The batch machine is max-1 concurrent (position+pending).
    Live, the desk's position cap (max 3) governs concurrency.

Iron rule (as for every playbook): this module keeps the EXACT
entry/exit machinery it was validated with.  Changing the risk,
the target, the BE trigger or the zone lifetime is a new
experiment, not a refactor — it needs its own A/B.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import atr_series
from .base import Candidate, EngineContext, Playbook
from .signal_sanity import (
    bar_index,
    context_of,
    direction_of,
    facts_match_signal,
    fin,
    fin_pos,
    instrument_ok,
    signal_sane,
)
from .sweep_reversal import strict_band_ok

#: Validated instruments (XAUUSD M15, MT5 XAUUSDm feed).
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")

#: FvgGold-EA v2.01 constants, verbatim from the port
#: (~/workspace/gs-fvgold-verify/prove/fvgold_port.py).
POINT = 0.001
MIN_GAP_POINTS = 25
MAX_AGE_BARS = 20
MIN_AGE_BARS = 2
FVG_BUFFER = 3.0
RR = 1.5
SPREAD = 0.24
BE_ATR_MULT = 0.5
BE_OFFSET_POINTS = 2
#: Entry -> SL distance ($4.50) and entry -> TP distance ($6.75).
RISK_DIST = FVG_BUFFER * 1.5
TP_DIST = RISK_DIST * RR
#: Zone lifetime in wall seconds (20 M15 bars = 5h).
ZONE_LIFETIME_S = MAX_AGE_BARS * 900
#: Spread cost in R per filled trade (0.24 / 4.50).
SPREAD_R = SPREAD / RISK_DIST

#: Base score is a documented placeholder, NOT a measured score —
#: the sleeve was validated by R totals, not by scoring.  OOS
#: promotion must calibrate it; until then it only ranks
#: sleeve-vs-sleeve.  (Same convention as fvg_limit/fvg_midline.)
SLEEVE_BASE_SCORE = 60.0


#: ATR is the canonical Wilder series (``goldenswing.live.atr``):
#: 0.0 where unmeasured (bars < 13), never NaN.  The BE rule
#: therefore requires ``a > 0`` wherever it reads the series —
#: the old local ``_wilder_atr`` returned NaN there, which the
#: ``math.isfinite`` guard caught; 0.0 is finite, so the guard
#: alone would arm BE on the first bars.  ``a > 0`` keeps the
#: exact old semantics (BE never arms on an unmeasured bar).


def _detect_triples(o: np.ndarray, h: np.ndarray,
                    l: np.ndarray) -> dict:
    """FvgGold FVG detection, verbatim from the port: triple with
    middle m — candles m-1 (old), m (mid), m+1 (new).  Bullish iff
    low(m+1) > high(m-1); bearish iff high(m+1) < low(m-1).  Gap
    >= 25 points.  Returns {mid_idx: (direction, top, bottom)}."""
    n = len(h)
    triples: dict[int, tuple[int, float, float]] = {}
    for m in range(1, n - 1):
        if l[m + 1] > h[m - 1]:            # bullish: new low > old high
            top, bot = float(l[m + 1]), float(h[m - 1])
            if (top - bot) / POINT >= MIN_GAP_POINTS:
                triples[m] = (1, top, bot)
        elif h[m + 1] < l[m - 1]:          # bearish: new high < old low
            top, bot = float(l[m - 1]), float(h[m + 1])
            if (top - bot) / POINT >= MIN_GAP_POINTS:
                triples[m] = (-1, top, bot)
    return triples


def _levels(direction: int, top: float,
            bottom: float) -> tuple[float, float, float]:
    """Entry / stop / target for one zone.  Code wins over the
    README: the stop is beyond the SAME edge."""
    if direction == 1:
        entry = bottom + FVG_BUFFER * 0.5
        stop = bottom - FVG_BUFFER
        target = entry + TP_DIST
    else:
        entry = top - FVG_BUFFER * 0.5
        stop = top + FVG_BUFFER
        target = entry - TP_DIST
    return entry, stop, target


class _Zone:
    """One FvgGold FVG zone.  ``time_s`` is the middle candle's
    epoch seconds (wall-time lifetime counts from it)."""

    __slots__ = ("bottom", "direction", "mid_idx", "midpoint",
                 "mitigated", "order_placed", "time_s", "top")

    def __init__(self, mid_idx: int, direction: int, top: float,
                 bottom: float, time_s: float) -> None:
        self.mid_idx = mid_idx
        self.direction = direction
        self.top = top
        self.bottom = bottom
        self.midpoint = (top + bottom) / 2.0
        self.time_s = time_s
        self.order_placed = False
        self.mitigated = False


class _EdgeMachine:
    """The FvgGold trade machine, one bar at a time.

    The batch stream (``_run_stream``) and the incremental live
    path (``live_signal``) share this step function, so the two
    can never drift apart: zones are admitted, mitigated and
    placed by the same code, and the position / pending lifecycle
    is the same state machine.  The only live-vs-batch difference
    is who executes: the machine tracks fills and exits from
    closed bars; the runner places the broker orders.

    Per-bar order (verbatim from the port):
      1. manage the open position (SL first, then TP; BE arms at
         +0.5 ATR favourable excursion, checked from the next bar);
      2. fill the live pending (ask-based: buy fills when the bar's
         low <= entry - spread; same-bar SL before same-bar TP);
      3. admit new zones (triples with age in [2, 20] bars);
      4. mitigate zones (midpoint crossed, or wall time > 5h);
         zones with an order placed are NEVER mitigated (port
         quirk, preserved: the pending then expires on wall time
         only — the A/B record's "or mitigated" wording is
         inaccurate, the code cancels on wall time only);
      5. expire the live pending (zone wall time > 5h);
      6. place on the first eligible zone (insertion order), with
         the min-dist guard (ask-entry >= spread).
    """

    def __init__(self, start: int = 0) -> None:
        self.start = start
        self.o = self.h = self.l = self.c = None
        self.times: np.ndarray | None = None
        self.atr: np.ndarray | None = None
        self.triples: dict = {}
        self.zones: list[_Zone] = []
        self.zone_by_mid: set[int] = set()
        self.active: list[_Zone] = []   # unmitigated, unplaced, in window
        self.pending: dict | None = None
        self.pos: dict | None = None
        self.trades: list[dict] = []
        self.placements: list[dict] = []
        self.cancelled: list[dict] = []
        self.blocked_mindist = 0
        self.split_idx: int | None = None

    def bind(self, o: np.ndarray, h: np.ndarray, l: np.ndarray,
             c: np.ndarray, times_s: np.ndarray) -> None:
        """(Re)bind the price arrays.  State (zones / pending /
        position) survives rebinding — the frame is the same
        series, extended.  A rebased frame needs a fresh machine
        (import_state({})), never a rebind."""
        self.o, self.h, self.l, self.c = o, h, l, c
        self.times = times_s
        self.atr = atr_series(h, l, c)
        self.triples = _detect_triples(o, h, l)

    # ------------------------------------------------------- one bar
    def step(self, j: int) -> dict | None:
        """Process closed bar ``j``.  Returns the placement event
        (dict) when a pending is placed on this bar, else None."""
        # --- 1. manage the open position ---
        if self.pos is not None:
            self._manage_position(j)
        # --- 2. fill the live pending (before mitigation) ---
        if self.pending is not None and self.pos is None:
            self._fill_pending(j)
        # --- 3. admit new zones (age in [2, 20]) ---
        for m in range(max(self.start, j - MAX_AGE_BARS),
                       j - MIN_AGE_BARS + 1):
            if m in self.zone_by_mid:
                continue
            tr = self.triples.get(m)
            if tr is None:
                continue
            d, top, bot = tr
            z = _Zone(m, d, top, bot, float(self.times[m]))
            self.zones.append(z)
            self.zone_by_mid.add(m)
            self.active.append(z)
        # --- 4. mitigate zones (midpoint crossed / 5h wall) ---
        still: list[_Zone] = []
        for z in self.active:
            if (float(self.times[j]) - z.time_s > ZONE_LIFETIME_S
                    or (z.direction == 1 and self.l[j] < z.midpoint)
                    or (z.direction == -1 and self.h[j] > z.midpoint)):
                z.mitigated = True
            else:
                still.append(z)
        self.active = still
        # --- 5. expire the live pending (zone wall time > 5h) ---
        if self.pending is not None:
            pz = self.pending["zone"]
            if float(self.times[j]) - pz.time_s > ZONE_LIFETIME_S:
                self.cancelled.append({
                    "cancel_idx": j,
                    "cancel_time_s": float(self.times[j]),
                    "direction": self.pending["direction"],
                    "entry": self.pending["entry"],
                    "placed_idx": self.pending["placed_idx"],
                    "reason": "wall_time"})
                self.pending = None
        # --- 6. place on the first eligible zone ---
        if self.pos is None and self.pending is None:
            return self._place(j)
        return None

    # ------------------------------------------------------- helpers
    def _manage_position(self, j: int) -> None:
        pos = self.pos
        d = pos["direction"]
        entry, sl, tp = pos["entry"], pos["sl"], pos["tp"]
        a = self.atr[j]
        closed = None  # ("sl" | "tp", )
        if d == 1:
            sl_now = pos["be_sl"] if pos["be_sl"] is not None else sl
            if self.l[j] <= sl_now:
                closed = "sl"
            elif self.h[j] >= tp:
                closed = "tp"
            elif (pos["be_sl"] is None and math.isfinite(a) and a > 0
                    and (self.h[j] - entry) >= BE_ATR_MULT * a):
                pos["be_sl"] = entry + BE_OFFSET_POINTS * POINT
        else:
            sl_now = pos["be_sl"] if pos["be_sl"] is not None else sl
            if self.h[j] >= sl_now:
                closed = "sl"
            elif self.l[j] <= tp:
                closed = "tp"
            elif (pos["be_sl"] is None and math.isfinite(a) and a > 0
                    and (entry - self.l[j]) >= BE_ATR_MULT * a):
                pos["be_sl"] = entry - BE_OFFSET_POINTS * POINT
        if closed is None:
            return
        if closed == "tp":
            r_gross = RR
            reason = "target"
        elif (pos["be_sl"] is not None
                and abs(sl_now - entry) <= 0.01):
            r_gross = 0.0
            reason = "breakeven"
        else:
            r_gross = -1.0
            reason = "stop"
        self._book_trade(pos, j, reason, r_gross)
        self.pos = None

    def _fill_pending(self, j: int) -> None:
        p = self.pending
        d = p["direction"]
        entry, sl, tp = p["entry"], p["sl"], p["tp"]
        a = self.atr[j]
        if not ((d == 1 and self.l[j] <= entry - SPREAD)
                or (d == -1 and self.h[j] >= entry + SPREAD)):
            return
        # Same-bar SL before same-bar TP (conservative, as the port).
        if ((d == 1 and self.l[j] <= sl)
                or (d == -1 and self.h[j] >= sl)):
            self._book_trade(p, j, "stop", -1.0, fill_idx=j)
            self.pending = None
            return
        if ((d == 1 and self.h[j] >= tp)
                or (d == -1 and self.l[j] <= tp)):
            self._book_trade(p, j, "target", RR, fill_idx=j)
            self.pending = None
            return
        be = None
        if d == 1 and math.isfinite(a) and a > 0 \
                and (self.h[j] - entry) >= BE_ATR_MULT * a:
            be = entry + BE_OFFSET_POINTS * POINT
        elif d == -1 and math.isfinite(a) and a > 0 \
                and (entry - self.l[j]) >= BE_ATR_MULT * a:
            be = entry - BE_OFFSET_POINTS * POINT
        self.pos = dict(p, be_sl=be, fill_idx=j)
        self.pending = None

    def _place(self, j: int) -> dict | None:
        for z in list(self.active):
            if z.order_placed or z.mitigated:
                continue
            entry, sl, tp = _levels(z.direction, z.top, z.bottom)
            # Min-dist guard (ask-entry >= spread), verbatim.
            if z.direction == 1:
                if (self.c[j] + SPREAD / 2) - entry < SPREAD:
                    self.blocked_mindist += 1
                    continue
            else:
                if entry - (self.c[j] - SPREAD / 2) < SPREAD:
                    self.blocked_mindist += 1
                    continue
            z.order_placed = True
            self.active.remove(z)
            ev = {"zone": z, "direction": z.direction,
                  "entry": entry, "sl": sl, "tp": tp,
                  "placed_idx": j, "atr": float(self.atr[j])}
            self.pending = dict(ev)
            self.placements.append(ev)
            return ev
        return None

    def _book_trade(self, p: dict, exit_idx: int, reason: str,
                    r_gross: float, fill_idx: int | None = None) -> None:
        fi = p.get("fill_idx", fill_idx)
        r_net = r_gross - SPREAD_R
        half = None
        if self.split_idx is not None and fi is not None:
            half = 1 if fi < self.split_idx else 2
        self.trades.append({
            "direction": p["direction"], "entry": p["entry"],
            "sl": p["sl"], "tp": p["tp"],
            "be_sl": p.get("be_sl"),
            "zone_top": p["zone"].top, "zone_bottom": p["zone"].bottom,
            "placed_idx": p.get("placed_idx"),
            "fill_idx": fi, "exit_idx": exit_idx,
            "exit": reason, "r_gross": round(r_gross, 4),
            "r_net": round(r_net, 4), "half": half,
            "spread_r": float(SPREAD_R)})


def _run_stream(o: np.ndarray, h: np.ndarray, l: np.ndarray,
                c: np.ndarray, times_s: np.ndarray, *,
                start: int = 0, split_idx: int | None = None) -> dict:
    """Run the machine over bars ``start..n-1``.  Returns the
    placements, trades, halves and overall cells — the same
    numbers the A/B measured for the no-gates variant."""
    m = _EdgeMachine(start=start)
    m.bind(o, h, l, c, times_s)
    m.split_idx = split_idx
    for j in range(start, len(c)):
        m.step(j)
    return _summarize(m)


def _summarize(m: _EdgeMachine) -> dict:
    def cells(ts: list[dict]) -> dict:
        n_ = len(ts)
        wins = [t for t in ts if t["r_net"] > 0]
        tot = sum(t["r_net"] for t in ts)
        gw = sum(t["r_net"] for t in wins)
        gl = sum(t["r_net"] for t in ts if t["r_net"] <= 0)
        return {
            "n": n_, "wins": len(wins), "losses": n_ - len(wins),
            "win_rate": round(len(wins) / n_, 3) if n_ else 0.0,
            "total_r_net": round(tot, 2),
            "expectancy": round(tot / n_, 3) if n_ else 0.0,
            "pf": round(gw / abs(gl), 2) if gl else None,
            "be_exits": sum(1 for t in ts if t["exit"] == "breakeven"),
        }

    out = {
        "placements": [
            {"placed_idx": p["placed_idx"],
             "direction": p["direction"], "entry": p["entry"],
             "sl": p["sl"], "tp": p["tp"],
             "zone_mid_idx": p["zone"].mid_idx}
            for p in m.placements],
        "cancelled": list(m.cancelled),
        "trades": list(m.trades),
        "overall": cells(m.trades),
        "stats": {
            "zones_admitted": len(m.zones),
            "orders_placed": len(m.placements),
            "pendings_cancelled": len(m.cancelled),
            "orders_blocked_mindist": m.blocked_mindist,
        },
    }
    if m.split_idx is not None:
        out["halves"] = {
            1: cells([t for t in m.trades if t["half"] == 1]),
            2: cells([t for t in m.trades if t["half"] == 2]),
        }
    return out


def _arrays(df):
    return (
        df["open"].to_numpy(dtype=float),
        df["high"].to_numpy(dtype=float),
        df["low"].to_numpy(dtype=float),
        df["close"].to_numpy(dtype=float),
    )


def _times_s(df) -> np.ndarray:
    """Epoch seconds for the frame's index.  Non-datetime indexes
    fall back to bar-count time (900s/bar) — the wall-time checks
    then reduce to the bar-count window, same as regular bars."""
    try:
        idx = pd.to_datetime(df.index)
        return idx.asi8.astype(float) / 1e9
    except Exception:  # noqa: BLE001 — synthetic / RangeIndex frames
        return np.arange(len(df), dtype=float) * 900.0


class FVGEdgeM15Playbook(Playbook):
    name = "fvg_edge_m15"
    description = (
        "FvgGold entry shape on M15 (adopted 2026-12-11): FVG "
        "limit at the gap edge, stop beyond the same edge ($4.50), "
        "1.5R target, BE at +0.5 ATR, pending expiry with zone "
        "lifetime — no author score, no EA gates"
    )
    live = True   # native M15 desk route; wiring into the loop's
                  # M15 close is the runner's _run_fvg_edge_m15
    live_threshold = 0.0  # every fill is graded
    context_description = (
        "XAUUSD M15, any session.  The A/B measured no regime, "
        "HTF, killzone or session restriction — the playbook "
        "declares no hunting ground of its own: it trades every "
        "FVG gap that meets the shape, exactly as measured "
        "(A1-nogates +0.187R/trade, H2 +0.272)."
    )
    session_scope = "any"
    hunting_ground = HuntingGround()

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        """Scan the frame with the machine and return one candidate
        per filled trade, pre-simulated with the validated exit
        machine.  The desk-native route
        (``_run_desk_native``) re-runs this every M15 close and
        executes fresh placements through the desk — the
        candidate's pre-simulated outcome is the journal record,
        the live execution is the desk's."""
        o, h, l, c = _arrays(ctx.df)
        times = _times_s(ctx.df)
        atr = atr_series(h, l, c)
        res = _run_stream(o, h, l, c, times, start=0)
        out: list[Candidate] = []
        for tr in res["trades"]:
            p_idx = tr["placed_idx"]
            f_idx = tr["fill_idx"]
            d = tr["direction"]
            sig = GoldenSignal(
                index=p_idx,
                timestamp=ctx.df.index[p_idx],
                direction=d,
                score=SLEEVE_BASE_SCORE,
                kind="fvg_edge_m15",
                factors=["fvg_gap_edge"],
                entry_zone=(tr["entry"], tr["entry"]),
                entry_ref=tr["entry"],
                invalidation=tr["sl"],
                targets=[tr["tp"]],
                atr=float(atr[p_idx]),
            )
            # Trade dict rounds r_net to 4dp; the candidate
            # carries the exact gross - SPREAD_R so the
            # producer stamp coheres (diff < 5e-5R).
            _r_gross = float(tr["r_gross"])
            _spread_r = float(tr.get("spread_r", SPREAD_R))
            _risk = abs(float(tr["entry"]) - float(tr["sl"]))
            outcome = Outcome(
                signal=sig, entry_index=f_idx,
                exit_index=tr["exit_idx"],
                exit_reason=tr["exit"],
                r_net=_r_gross - _spread_r,
                hold_bars=tr["exit_idx"] - f_idx,
                r_gross=_r_gross, r_risk_usd=_risk,
                precharged_spread_usd=_spread_r * _risk,
            )
            side = "long" if d == 1 else "short"
            atr_p = float(sig.atr)
            inv_x = RISK_DIST / atr_p if atr_p > 0 else 0.0
            tgt_x = TP_DIST / atr_p if atr_p > 0 else 0.0
            thesis = (
                f"fvg_edge_m15 {side} (placed bar {p_idx}, fill bar "
                f"{f_idx}): FVG {tr['zone_bottom']:.1f}-"
                f"{tr['zone_top']:.1f} gap edge, limit {tr['entry']:.1f}, "
                f"stop {tr['sl']:.1f} (same edge, $4.50), target "
                f"{tr['tp']:.1f} (1.5R), BE at +0.5 ATR, exit "
                f"{tr['exit']} {tr['r_net']:+.3f}R net; floor legs inv "
                f"{inv_x:.2f}x / tgt {tgt_x:.2f}x ATR"
            )
            context = {
                "placed_idx": p_idx, "fill_idx": f_idx,
                "entry": tr["entry"], "stop": tr["sl"],
                "target": tr["tp"], "direction": d,
                "zone_top": tr["zone_top"],
                "zone_bottom": tr["zone_bottom"],
                "be_exit": tr["exit"] == "breakeven",
                "floor_inv_x": round(inv_x, 3),
                "floor_tgt_x": round(tgt_x, 3),
            }
            out.append(Candidate(
                playbook=self.name, outcome=outcome,
                base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        # Independent re-verification of the validated geometry:
        # fixed $4.50 risk, 1.5R target, entry at the gap edge.
        # The scanner guarantees all of these; if one fails here,
        # the scanner regressed — a system bug, never a trade.
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD M15")
        if not ok:
            return False, reason
        ok, reason = signal_sane(signal, ctx)
        if not ok:
            return False, reason
        ok, reason = strict_band_ok(signal, ctx, entry_near_bar=False)
        if not ok:
            return False, reason
        c = context_of(signal, context)
        need = ("entry", "stop", "target", "direction",
                "zone_top", "zone_bottom")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        ok, reason = facts_match_signal(signal, c)
        if not ok:
            return False, reason
        d = direction_of(c["direction"])
        entry, stop, target = (fin_pos(c["entry"]),
                               fin_pos(c["stop"]),
                               fin_pos(c["target"]))
        zone_top, zone_bottom = (fin_pos(c["zone_top"]),
                                 fin_pos(c["zone_bottom"]))
        if None in (entry, stop, target, zone_top, zone_bottom) \
                or zone_top < zone_bottom:
            return False, "degenerate setup facts"
        risk = (entry - stop) * d
        if abs(risk - RISK_DIST) > 0.01:
            return False, (
                f"risk {risk:.2f} != fixed ${RISK_DIST:.2f} — the "
                f"validated shape has a fixed $4.50 risk")
        if abs((target - entry) * d - TP_DIST) > 0.01:
            return False, (
                f"target distance {(target - entry) * d:.2f} != "
                f"${TP_DIST:.2f} (1.5R)")
        edge = (zone_bottom + FVG_BUFFER * 0.5
                if d == 1 else
                zone_top - FVG_BUFFER * 0.5)
        if abs(entry - edge) > 0.01:
            return False, (
                f"entry {entry:.1f} != gap edge {edge:.1f} — the "
                f"limit must rest at the gap edge")
        return True, ""

    # ------------------------------------------------------- live path
    def __init__(self) -> None:
        # Incremental machine state: the machine is bound to the
        # frame's arrays on first use and re-bound (same series,
        # extended) on later calls; its zone / pending / position
        # state survives rebinding.  A rebase (fresh replay from
        # bar 0) requires import_state({}) — the runner does this,
        # as for the other resting-limit sleeves.
        self._machine: _EdgeMachine | None = None
        self._processed = -1
        self._frame_len = 0

    def _bind(self, df) -> None:
        o, h, l, c = _arrays(df)
        times = _times_s(df)
        if self._machine is None:
            self._machine = _EdgeMachine(start=0)
        self._machine.bind(o, h, l, c, times)
        self._frame_len = len(df)

    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental placement check at closed M15 bar ``t``.

        Returns the signal(s) placed on bar ``t`` — the same
        placement the batch path books the trade from.  The
        machine tracks zones, the live pending and the open
        position from closed bars, so batch and live placements
        agree by construction (the parity test proves it).  The
        runner places the broker pending and owns the fill; the
        machine's tracked fill is the bar whose range crossed
        the entry, exactly as the batch machine books it.
        """
        if df is None or t < 0:
            return []
        if t >= len(df):
            return []
        # Never rewind the cursor (see fvg_limit): already-processed
        # bars return [].  A rebased frame needs import_state({}).
        if t <= self._processed:
            return []
        if self._processed >= len(df):
            return []
        self._bind(df)
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            ev = self._machine.step(t2)
            if ev is None or t2 != t:
                continue
            z = ev["zone"]
            d = ev["direction"]
            sig = GoldenSignal(
                index=t2, timestamp=df.index[t2], direction=d,
                score=SLEEVE_BASE_SCORE, kind="fvg_edge_m15",
                factors=["fvg_gap_edge"],
                entry_zone=(ev["entry"], ev["entry"]),
                entry_ref=ev["entry"], invalidation=ev["sl"],
                targets=[ev["tp"]], atr=float(ev["atr"]),
            )
            sig.live_context = {
                "placed_idx": t2, "entry": ev["entry"],
                "stop": ev["sl"], "target": ev["tp"],
                "direction": d, "zone_top": z.top,
                "zone_bottom": z.bottom, "zone_mid_idx": z.mid_idx,
            }
            out.append(sig)
        self._processed = t
        return out

    def export_state(self) -> dict:
        m = self._machine
        if m is None:
            return {"processed": self._processed}
        return {
            "processed": self._processed,
            "zones": [{"mid_idx": z.mid_idx, "direction": z.direction,
                       "top": z.top, "bottom": z.bottom,
                       "time_s": z.time_s,
                       "order_placed": z.order_placed,
                       "mitigated": z.mitigated} for z in m.zones],
            "pending": ({"zone_mid_idx": m.pending["zone"].mid_idx,
                         "direction": m.pending["direction"],
                         "entry": m.pending["entry"],
                         "sl": m.pending["sl"],
                         "tp": m.pending["tp"],
                         "placed_idx": m.pending["placed_idx"]}
                        if m.pending is not None else None),
            "pos": ({"zone_mid_idx": m.pos["zone"].mid_idx,
                     "direction": m.pos["direction"],
                     "entry": m.pos["entry"], "sl": m.pos["sl"],
                     "tp": m.pos["tp"], "be_sl": m.pos["be_sl"],
                     "fill_idx": m.pos["fill_idx"],
                     "placed_idx": m.pos.get("placed_idx")}
                    if m.pos is not None else None),
        }

    def import_state(self, state: dict) -> None:
        state = state if isinstance(state, dict) else {}
        # {} means RESET (fresh load, or rebase fast-forward):
        # drop the machine entirely; the next live_signal call
        # re-binds it from the fresh frame.
        proc = bar_index(state.get("processed"))
        self._processed = proc if proc is not None else -1
        zones_data = state.get("zones")
        if not isinstance(zones_data, (list, tuple)):
            zones_data = []
        if not zones_data and state.get("pending") is None \
                and state.get("pos") is None:
            self._machine = None
            return
        # Restore the machine shell (arrays bind on the next
        # live_signal call); zones / pending / position are
        # restored by mid_idx so a restart never re-places a
        # zone or loses a live pending.  Per-record validation
        # (round7 slice C): coercion restored direction 7,
        # inverted/NaN/duplicate/future zones verbatim, and
        # one junk zone raised KeyError so the base wrapper
        # reset the whole machine, nuking the sane zones
        # beside it.  A corrupt record is absent; its sane
        # neighbours survive.
        m = _EdgeMachine(start=0)
        by_mid: dict[int, _Zone] = {}
        for zd in zones_data[-1000:]:
            if not isinstance(zd, dict):
                continue
            mid = bar_index(zd.get("mid_idx"))
            d = direction_of(zd.get("direction"))
            top, bottom = fin_pos(zd.get("top")), \
                fin_pos(zd.get("bottom"))
            time_s = fin(zd.get("time_s"))
            if mid is None or mid > self._processed or d == 0 \
                    or top is None or bottom is None \
                    or not top - bottom > top * 1e-9 \
                    or top - bottom > top * 0.05 \
                    or bottom < top * 0.5 \
                    or time_s is None or time_s < 0 \
                    or type(zd.get("order_placed")) is not bool \
                    or type(zd.get("mitigated")) is not bool \
                    or mid in by_mid:
                continue
            z = _Zone(mid, d, top, bottom, time_s)
            z.order_placed = zd["order_placed"]
            z.mitigated = zd["mitigated"]
            m.zones.append(z)
            m.zone_by_mid.add(z.mid_idx)
            by_mid[z.mid_idx] = z
            if not z.order_placed and not z.mitigated:
                m.active.append(z)

        def _restored_order(raw, *, is_pos):
            """A pending/pos coherent with its zone's own
            levels, or absent: direction is the zone's, and
            entry/sl/tp are exactly _levels(zone) — a forged
            far/wrong-side order never rests or fills."""
            if not isinstance(raw, dict):
                return None
            z = by_mid.get(bar_index(raw.get("zone_mid_idx"))
                           if bar_index(raw.get(
                               "zone_mid_idx")) is not None
                           else -1)
            if z is None or direction_of(
                    raw.get("direction")) != z.direction:
                return None
            entry, sl, tp = (fin_pos(raw.get("entry")),
                             fin_pos(raw.get("sl")),
                             fin_pos(raw.get("tp")))
            want = _levels(z.direction, z.top, z.bottom)
            if None in (entry, sl, tp) or any(
                    abs(got - exp) > 0.01
                    for got, exp in zip((entry, sl, tp), want)):
                return None
            placed = bar_index(raw.get("placed_idx")) \
                if raw.get("placed_idx") is not None else None
            if raw.get("placed_idx") is not None and (
                    placed is None or placed <= z.mid_idx
                    or placed > self._processed):
                return None
            out = {"zone": z, "direction": z.direction,
                   "entry": entry, "sl": sl, "tp": tp,
                   "placed_idx": placed, "atr": 0.0}
            if is_pos:
                fill = bar_index(raw.get("fill_idx"))
                be_sl = raw.get("be_sl")
                if fill is None or fill > self._processed \
                        or (placed is not None and fill < placed):
                    return None
                if be_sl is not None:
                    be_sl = fin_pos(be_sl)
                    # BE stop sits at/just beyond entry on the
                    # profit side by construction, never far.
                    if be_sl is None or not (
                            0 <= (be_sl - entry) * z.direction
                            <= 0.01):
                        return None
                out.update(be_sl=be_sl, fill_idx=fill)
            elif placed is None:
                return None
            return out

        m.pending = _restored_order(state.get("pending"),
                                    is_pos=False)
        m.pos = _restored_order(state.get("pos"), is_pos=True)
        if m.pos is not None:
            m.pending = None
        self._machine = m
