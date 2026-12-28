"""OrderBlockPlaybook — last opposing candle before displacement (ICT).

Definition (precise, causal, no repainting):

Bullish OB (bearish is the exact mirror):
  1. DISPLACEMENT — a bar that (a) has body >= max(1.0 x ATR14,
     1.5 x 20-bar average body) and (b) CLOSES beyond a confirmed
     swing level (fractal, n=3) in the displacement direction.  The
     close-through is what makes it displacement, not a wick.
  2. ORDER BLOCK — the LAST bar in the 5 bars before the displacement
     bar whose direction opposes it (for a bullish displacement: the
     last down bar).  The OB zone is that candle's [low, high] —
     the last opposing candle before the move is where the
     institutional orders sat.  No opposing candle in the window =
     no OB (the displacement has no block to return to).
  3. RETRACEMENT — the FIRST bar after the displacement bar whose
     range trades into the OB zone (low <= top and high >= bottom).
     The retracement is the entry: price came back to the block.
  4. ENTRY — limit at the OB MIDPOINT (quality lane 2026-12-12:
     near-edge entry measured -0.385R n=194 both halves negative
     on the real MT5 export; midpoint limit sequence — fill only
     if price trades to the midpoint within 24 bars of first touch
     before an invalidation close — measured +0.184R n=127, halves
     +0.311/+0.059, total +23.4R vs -74.6R.  Same mechanism as the
     ob_midpoint earners: deep geometry after displacement, not
     zone precision).  Stop = OB bottom - 0.30 ATR.  Invalidation
     = a close below the OB bottom (the block failed).
     Target = 1.5R fixed (shared exit discipline).

One trade per OB.  OBs expire 100 bars after formation (same max age
as FVG zones).  The displacement bar itself never counts as the
retracement — the touch must come strictly after it.

Why this is not fvg_midline: fvg_midline enters at the midline of a
fresh FVG after a CHoCH.  The OB entry is the last opposing candle
before a displacement close-through — a different structure (a
single candle's range, not a 3-bar gap), and it needs no CHoCH.

Exits: shared discipline (common.py) — stop = invalidation +/- 0.25
ATR, target 1.5R, invalidation exit at close, 48-bar max hold.

VALIDATION (scripts/validate_new_playbooks.py, OANDA XAUUSD H1
2024-10 -> 2026-10, 11987 bars): 495 trades, 36% win, total R -134.3,
PF 0.67, negative in BOTH halves (-56.3 / -78.0).  That is the
historical MAP, kept as measured: standalone on H1 under the shared
fixed-exit discipline, OB retracements got run through more often
than they held — the block alone was not the edge in that frame.
STATUS: LIVE (no-shadow owner order 2026-12-10).  Promoted to live
demo by owner directive 2026-10-22; the chain-gated re-scope
experiment below found no variant clearing PF 1.10 on both halves:
zone-only (OB zone at a session pool / fresh HTF zone, 0.5 ATR POI
band) 385 trades PF 0.70; zone + sweep (3 bars before displacement)
235 trades PF 0.72; full chain (zone + sweep + FVG formed at/after
displacement, not filled before the retracement — the narrative
chain equivalent, displacement + CHoCH/BOS holding by
construction) 128 trades PF 0.88, H1 +2.1R PF 1.04 / H2 -12.8R
PF 0.68.  The chain improves PF monotonically but does not clear
the bar — the chain fix is still the open work, and the narrative
playbook owns OB entries now (it already requires the complete
chain).  A failing playbook is fixed, not ruled off.  The detector
is unchanged — the setup still evaluates.
"""
from __future__ import annotations

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import FrameAtr
from .base import Candidate, EngineContext, Playbook
from .common import (TARGET_R, avg_body, confirmed_swings,
                     simulate_exit_stamped)
from .signal_sanity import (
    append_unique_setup,
    bar_index,
    context_of,
    direction_of,
    facts_match_signal,
    fin_pos,
    geometry_facts_ok,
    instrument_ok,
    signal_sane,
)
from .sweep_reversal import strict_band_ok

#: Validated instruments (XAUUSD H1, like the other sleeves).
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")
#: Base score is a documented placeholder, NOT a measured score — the
#: sleeve is validated by R totals, not by scoring (fvg_limit rule).
SLEEVE_BASE_SCORE = 60.0
#: ROSTER S2 Wave-2, audit §11: the chain-gated OB did not clear
#: PF 1.10 on both halves — the chain fix is the open work.  The
#: detector is unchanged; the narrative playbook owns OB entries
#: now (complete chain required).  The playbook is LIVE
#: (no-shadow owner order 2026-12-10).
#: OB broker-stop volatility buffer (ATR multiples).  Calibrated
#: from the measured reclaim-sweep distribution on real H1 data
#: (prove/ob_measurement.json, 173 setups, 2025-12-01/2026-12-10):
#: sweeps past invalidation that RECLAIM run to 0.21 ATR (p90
#: 0.204); the Dec 2-3, 2026 case sweep ran 0.228 ATR.  0.30 covers
#: the distribution's upper end with margin.  It is NOT tuned to
#: the Dec 3 trade — the trade is one point in the distribution,
#: and the buffer is set from the distribution, not from it.
#: The shared STOP_BUFFER_ATR (0.25) is left alone: other
#: playbooks keep their own measured buffer.
OB_STOP_BUFFER_ATR = 0.30
#: Fractal swing confirmation radius (bars each side).
SWING_N = 3
#: Displacement bar: body >= this x ATR14.
DISP_BODY_ATR = 1.0
#: Displacement bar: body >= this x 20-bar average body.
DISP_BODY_AVG = 1.5
#: Look back this many bars for the last opposing candle.
OB_LOOKBACK = 5
#: OB lifetime after formation (bars).
OB_MAX_AGE = 100


def _restored_ob(p) -> dict | None:
    """A restored pending OB, coherent or absent (round6): exact
    direction/indices, finite positive zone with top > bottom,
    block bar before formation.  A junk record restored verbatim
    raised KeyError on every live bar and bricked the playbook."""
    if not isinstance(p, dict):
        return None
    from .signal_sanity import facts_keys_ok
    if not facts_keys_ok(p, ("direction", "top", "bottom", "ob_idx", "formed_idx")):
        return None  # contradictory twin fact (round12)
    d = direction_of(p.get("direction"))
    top, bottom = fin_pos(p.get("top")), fin_pos(p.get("bottom"))
    ob_idx = bar_index(p.get("ob_idx"))
    formed = bar_index(p.get("formed_idx"))
    if d == 0 or top is None or bottom is None or top <= bottom \
            or top - bottom > bottom * 0.05 or bottom < 100.0 \
            or ob_idx is None or formed is None or ob_idx > formed \
            or formed - ob_idx > OB_LOOKBACK:
        return None
    return {"direction": d, "top": top, "bottom": bottom,
            "ob_idx": ob_idx, "formed_idx": formed}


class _Engine:
    """Streaming OB detector: displacement -> OB -> first retracement."""

    def __init__(self) -> None:
        self._frame_atr = FrameAtr()  # one Wilder ATR series per frame
        # Pending OBs: zone, direction, formed bar, consumed on touch.
        self.pending: list[dict] = []

    def process(self, o, h, l, c, t: int, collect: bool) -> list[dict]:
        out: list[dict] = []
        a = self._frame_atr.at(h, l, c, t)
        if a <= 0 or t < 2 * SWING_N + 5:
            return out
        # 1) Retracement touch on bar t against pending OBs.
        for ob in list(self.pending):
            if t - ob["formed_idx"] > OB_MAX_AGE:
                self.pending.remove(ob)
                continue
            if t <= ob["formed_idx"]:
                continue  # touch must come strictly after displacement
            if float(l[t]) <= ob["top"] and float(h[t]) >= ob["bottom"]:
                self.pending.remove(ob)
                if collect:
                    append_unique_setup(out, self._setup(ob, a, t))
        # 2) New displacement on bar t -> register its OB.
        ob = self._detect_displacement(o, h, l, c, t, a)
        if ob is not None:
            self.pending.append(ob)
        return out

    def _detect_displacement(self, o, h, l, c, t: int, a: float
                             ) -> dict | None:
        body = abs(float(c[t] - o[t]))
        if body < DISP_BODY_ATR * a:
            return None
        if body < DISP_BODY_AVG * avg_body(c, o, t):
            return None
        highs, lows = confirmed_swings(h, l, t - SWING_N, n=SWING_N)
        direction = 0
        if float(c[t]) > float(o[t]):  # bullish displacement
            # Close beyond a confirmed swing high.
            if highs and float(c[t]) > highs[-1][1] + 0.10 * a:
                direction = 1
        else:  # bearish displacement
            if lows and float(c[t]) < lows[-1][1] - 0.10 * a:
                direction = -1
        if direction == 0:
            return None
        # Last opposing candle in the lookback window.
        for j in range(t - 1, max(-1, t - 1 - OB_LOOKBACK), -1):
            opposing = (float(c[j]) < float(o[j])) if direction == 1 \
                else (float(c[j]) > float(o[j]))
            if opposing:
                return {
                    "direction": direction,
                    "top": float(h[j]), "bottom": float(l[j]),
                    "ob_idx": j, "formed_idx": t}
        return None  # no opposing candle: displacement has no block

    @staticmethod
    def _setup(ob: dict, a: float, t: int) -> dict:
        d = ob["direction"]
        # Midpoint limit entry (measured, see module docstring).
        entry = (ob["top"] + ob["bottom"]) / 2.0
        if d == 1:
            # Broker stop: structural invalidation (the OB far edge)
            # PLUS the calibrated volatility buffer — never the raw
            # far edge, never a thinner buffer.  (Owner case
            # 2026-12-11: a ~0.10 ATR buffer put the stop inside
            # the sweep zone; the 0.30 ATR buffer keeps it outside
            # the measured reclaim-sweep distribution.)
            stop = ob["bottom"] - OB_STOP_BUFFER_ATR * a
            invalidation = ob["bottom"]
        else:
            stop = ob["top"] + OB_STOP_BUFFER_ATR * a
            invalidation = ob["top"]
        risk = (entry - stop) * d
        return {
            "direction": d, "entry": float(entry), "stop": float(stop),
            "invalidation": float(invalidation),
            "target": float(entry + TARGET_R * risk * d),
            "ob_top": ob["top"], "ob_bottom": ob["bottom"],
            "ob_idx": ob["ob_idx"], "formed_idx": ob["formed_idx"],
            "retest_idx": t, "atr": a,
        }

    def to_dict(self) -> dict:
        return {"pending": [dict(p) for p in self.pending]}

    @classmethod
    def from_dict(cls, state: dict | None,
                  processed: int = -1) -> _Engine:
        eng = cls()
        raw = (state or {}).get("pending", []) \
            if isinstance(state, dict) else []
        # Cursor-bound, deduped, capped (round10): future/
        # ancient/aliased-duplicate pending restored verbatim
        # and lingered or voted twice.
        seen, pending = set(), []
        if isinstance(raw, (list, tuple)):
            for r in map(_restored_ob, raw[:1000]):
                if r is None or r["formed_idx"] > processed \
                        or processed - r["formed_idx"] \
                        > OB_MAX_AGE:
                    continue
                key = (r["direction"], r["top"], r["bottom"],
                       r["ob_idx"], r["formed_idx"])
                if key in seen:
                    continue
                seen.add(key)
                pending.append(r)
        eng.pending = pending
        return eng


def _to_signal(setup: dict, timestamp) -> GoldenSignal:
    d = setup["direction"]
    sig = GoldenSignal(
        index=setup["retest_idx"], timestamp=timestamp, direction=d,
        score=SLEEVE_BASE_SCORE, kind="order_block",
        factors=["order_block"],
        # The zone is the FULL OB rectangle (bottom, top) — never
        # a point at the entry.  (Owner case 2026-12-11: the alert
        # showed "Zone 3,658.5-3,658.5" because entry_zone was
        # (entry, entry).)
        entry_zone=(setup["ob_bottom"], setup["ob_top"]),
        entry_ref=setup["entry"], invalidation=setup["invalidation"],
        # The buffered broker stop is a SEPARATE object from the
        # structural invalidation — the alert shows both.
        broker_stop=setup["stop"],
        targets=[setup["target"]], atr=setup["atr"])
    sig.live_context = dict(setup)
    return sig


def _arrays(df):
    return (
        df["open"].to_numpy(dtype=float),
        df["high"].to_numpy(dtype=float),
        df["low"].to_numpy(dtype=float),
        df["close"].to_numpy(dtype=float),
    )


class OrderBlockPlaybook(Playbook):
    name = "order_block"
    description = (
        "Displacement close-through a swing level; enter on the first "
        "retracement into the last opposing candle (the order block)"
    )
    #: LIVE (no-shadow owner order 2026-12-10): the chain-gated OB
    #: did not clear PF 1.10 on both halves — the chain fix is the
    #: open work.  The narrative playbook owns OB entries now.
    live = True
    #: First-touch execution, DECLARED: the playbook enters on the
    #: first retracement into the OB, without waiting for a lower-TF
    #: confirmation.  Declaration alone does NOT earn the
    #: immediate-entry fallback — the reader also requires
    #: VALIDATION (measured expectancy > 0 for the cell, see
    #: goldenswing/execution/conviction.py).  The Dec 2025-2026
    #: measurement does NOT validate it (overall expectancy
    #: -0.338R; only asian/d1_up is positive), so an OB setup with
    #: no lower-TF confirmation currently WAITS FOR CONFIRMATION.
    first_touch_execution = True
    live_threshold = 0.0  # every OB retracement is graded
    context_description = (
        "XAUUSD H1, any session. Limit entry at the OB midpoint; stop beyond "
        "the OB far edge +/- 0.25 ATR; target 1.5R; invalidation is a "
        "close through the OB far edge; 48-bar max hold."
    )
    session_scope = "any"
    hunting_ground = HuntingGround()

    def __init__(self) -> None:
        self._engine = _Engine()
        self._processed = -1

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        o, h, l, c = _arrays(ctx.df)
        eng = _Engine()
        out: list[Candidate] = []
        for t in range(len(o)):
            for setup in eng.process(o, h, l, c, t, collect=True):
                sig = _to_signal(setup, ctx.df.index[t])
                # Midpoint limit fill sequence: price must trade
                # to the midpoint within 24 bars of first touch,
                # before an invalidation close kills the block.
                fill_idx = None
                # The retest bar itself can trade to the midpoint
                # (its wick is the first touch) — start at t, not
                # t+1, or batch drops fills live already took.
                for k in range(t, min(t + 25, len(c))):
                    if setup["direction"] == 1 and \
                            c[k] < setup["invalidation"]:
                        break
                    if setup["direction"] == -1 and \
                            c[k] > setup["invalidation"]:
                        break
                    if (setup["direction"] == 1
                            and l[k] <= setup["entry"]) or \
                            (setup["direction"] == -1
                             and h[k] >= setup["entry"]):
                        fill_idx = k
                        break
                if fill_idx is None:
                    continue
                sim = simulate_exit_stamped(
                    setup["direction"], setup["entry"], setup["stop"],
                    setup["invalidation"], setup["target"],
                    o, h, l, c, fill_idx)
                if sim is None:
                    continue
                r, exit_idx, reason, r_gross, risk, spread = sim
                outcome = Outcome(
                    signal=sig, entry_index=fill_idx,
                    exit_index=exit_idx,
                    exit_reason=reason, r_net=r,
                    hold_bars=exit_idx - fill_idx,
                    r_gross=r_gross, r_risk_usd=risk,
                    precharged_spread_usd=spread)
                side = "long" if setup["direction"] == 1 else "short"
                thesis = (
                    f"order_block {side} (retest bar {t}): OB "
                    f"{setup['ob_bottom']:.1f}-{setup['ob_top']:.1f} "
                    f"(candle {setup['ob_idx']}, displacement bar "
                    f"{setup['formed_idx']}), entry "
                    f"{setup['entry']:.1f}, stop {setup['stop']:.1f}, "
                    f"target {setup['target']:.1f} ({TARGET_R}R)")
                out.append(Candidate(
                    playbook=self.name, outcome=outcome,
                    base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                    context=dict(setup)))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD H1")
        if not ok:
            return False, reason
        ok, reason = signal_sane(signal, ctx)
        if not ok:
            return False, reason
        ok, reason = strict_band_ok(signal, ctx)
        if not ok:
            return False, reason
        c = context_of(signal, context)
        need = ("ob_idx", "formed_idx", "retest_idx", "direction")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        ok, reason = facts_match_signal(signal, c)
        if not ok:
            return False, reason
        ob = bar_index(c["ob_idx"])
        formed = bar_index(c["formed_idx"])
        retest = bar_index(c["retest_idx"])
        if None in (ob, formed, retest):
            return False, "degenerate setup facts"
        if retest <= formed:
            return False, "retest must come strictly after displacement"
        if formed - ob < 0 or formed - ob > OB_LOOKBACK:
            return False, "OB candle outside the lookback window"
        if retest != signal.index:
            return False, "retest bar != signal bar"
        return geometry_facts_ok(c, signal.direction)

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or t < 0:
            return []
        o, h, l, c = _arrays(df)
        if t >= len(o):
            return []
        if t <= self._processed:
            return []
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            for setup in self._engine.process(
                    o, h, l, c, t2, collect=(t2 == t)):
                out.append(_to_signal(setup, df.index[t2]))
        self._processed = t
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "engine": self._engine.to_dict()}

    def import_state(self, state: dict) -> None:
        state = state if isinstance(state, dict) else {}
        # Exact cursor or reset (round8 slice C): int("99")/
        # int(True) fabricated a skip, junk raised and the base
        # wrapper reset the sane engine beside it.
        _proc = state.get("processed", -1)
        self._processed = _proc if type(_proc) is int \
            and -1 <= _proc <= 10 ** 7 else -1
        self._engine = _Engine.from_dict(
            state.get("engine"), self._processed)
