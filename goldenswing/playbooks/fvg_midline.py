"""FVGMidlinePlaybook — the LuxAlgo sleeve (Phase 9; PAPER-LIVE).

User-mined entry, validated as a candidate sleeve (experiments/
CHoCH_FVG_MID_OB.md): fresh CHoCH -> resting limit at the midline of a
fresh, untraded FVG -> fixed-2R exit (+25.88%, PF 1.41, 97 trades,
positive in both halves).

Iron rule: the entry AND the fixed-2R exit are kept exactly as tested.
The opposing-OB exit variant diluted and is NOT ported.  Paper-live in
the paper loop (live_signal parity-proven); MT5-live only after OOS
promotes it (see CONFLUENCE.md).

ROSTER Wave-1 (audit §2, prove/fvg/AB_RECORD.md): the fixed-2R exit
above stays the live control until the NEW ladder A/B adopts the Nina
ladder (``simulate_ladder_trade`` / ``LADDER_ADOPTED``) — TP1 first
pool >= the 1.50R floor (conservative fallback from hot scalp, NOT a
Nina number), TP2 next structure, TP3 open runner.  Fill-R is
re-measured on the actual fill (``assess_fill_r``) and the trade is
refused below the floor.  The base score is UNCALIBRATED
(``SCORE_CALIBRATED = False``) and must not rank against the anchor's
measured 60 until an OOS calibration exists.
"""
from __future__ import annotations

import numpy as np

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..experiments.choch_fvg import (
    CHOCH_FRESH_BARS,
    COST_PER_OZ,
    FIXED_TP_R,
    FVG_PAIR_BACK_BARS,
    MAX_RISK_ATR,
    MIN_RISK_ATR,
    ORDER_EXPIRY_BARS,
    STOP_BUFFER_ATR,
    TRADE_HORIZON,
    SleeveFill,
    SleeveSetup,
    _fill_price,
    _fvg_alive,
    _to_signal,
    find_fill,
    scan_setups,
    simulate_trade,
)
from ..features.common import ohlcv_arrays
from ..live.shared_mechanisms import R_FLOOR, assess_r_floor, ladder_progress
from .base import Candidate, EngineContext, Playbook
from .common import confirmed_swings
from .fvg_limit import declare_floor_ladder
from .signal_sanity import (
    bar_index,
    context_of,
    direction_of,
    fin,
    fin_pos,
    instrument_ok,
    signal_sane,
)
from .sweep_reversal import strict_band_ok

#: Base score is a documented placeholder, NOT a measured score — the
#: sleeve was validated without scoring.  OOS promotion must calibrate
#: it (see CONFLUENCE.md); until then it only ranks sleeve-vs-sleeve.
SLEEVE_BASE_SCORE = 60.0

#: Score calibration state (roster §2d): False — the 60.0 above is an
#: UNCALIBRATED placeholder.  It must NOT rank against the anchor's
#: measured 60 until an OOS calibration exists; the record
#: (prove/fvg/AB_RECORD.md) says so explicitly.  Flip only with a
#: calibration study behind it.
SCORE_CALIBRATED = False

#: Nina-ladder adoption flag (roster §2b).  False until the NEW A/B
#: (prove/fvg/AB_RECORD.md) shows the ladder beating the fixed-2R
#: control out-of-sample; the validated entry machine is never
#: edited in place.  While False, candidates() and the live path
#: keep the fixed-2R exit exactly as validated.
LADDER_ADOPTED = False


# ------------------------------------------- roster §2b: Nina ladder (NEW
# experiment — the validated fixed-2R exit is the control and never
# moves; the ladder is adopted only if the A/B in prove/fvg shows it
# beating the control out-of-sample)
def midline_pools(df, states, fill) -> list:
    """Opposing pools ahead of the fill, causal at the fill bar: the
    near edges of opposing OBs live in the reader snapshot at the
    fill bar, plus confirmed swing extremes ahead.  The reader
    snapshot (capped at the 8 newest OBs) is the causal live set —
    the full union reconstruction (``_obs_active_at``) is O(states)
    per fill and is not needed here.

    The opposing-OB variant was already tested and diluted — the
    pools here are NOT restored blindly as the target: TP1 is the
    first pool at/above the 1.50R floor (see
    :func:`declare_midline_ladder`), and the A/B decides.
    """
    d = fill.setup.direction
    entry = fill.entry
    pools: list[float] = []
    if states is not None and 0 <= fill.fill_index < len(states):
        for ob in states[fill.fill_index].active_obs or []:
            if ob.direction == d:
                continue  # opposing ("red") only
            edge = ob.bottom if d == 1 else ob.top
            if (edge - entry) * d > 0:
                pools.append(float(edge))
    arrays = ohlcv_arrays(df)
    highs, lows = confirmed_swings(
        arrays["high"], arrays["low"], fill.fill_index, n=3)
    if d == 1:
        pools += [float(p) for _, p in highs if p > entry]
    else:
        pools += [float(p) for _, p in lows if p < entry]
    return sorted(set(pools), key=lambda p: (p - entry) * d)


def declare_midline_ladder(*, fill: SleeveFill, pools=()):
    """The S1 Nina ladder for one midline fill, floor-aware: TP1 is
    the first pool at/above the 1.50R floor (conservative fallback
    from hot scalp, NOT a Nina number), TP2 the next structure,
    TP3 the open runner.  One ladder, not a second — this is the
    shared ``fvg_limit.declare_floor_ladder`` on this fill's
    geometry."""
    return declare_floor_ladder(
        entry=fill.entry, stop=fill.setup.stop,
        direction=fill.setup.direction, pools=pools)


def simulate_ladder_trade(df, fill: SleeveFill, pools=(),
                          cost: float = COST_PER_OZ) -> tuple:
    """The ladder exit machine on the VALIDATED entry machine.

    Mirrors :func:`goldenswing.experiments.choch_fvg.simulate_trade`
    exactly — same-bar stop books -1R, stop wins ties, 72-bar
    timeout books the close, flat cost in R — with the fixed 2R
    target replaced by the ladder (50/25/25 via the S1
    ``ladder_progress`` execution): TP1/TP2 bank at their levels,
    the runner rides to the stop or the timeout close.  Returns
    ``(Outcome, metrics)``; ``metrics`` carries MFE/MAE in R,
    target reach rates and the banked legs.
    """
    s = fill.setup
    d = s.direction
    entry, stop, risk = fill.entry, s.stop, s.risk
    # Exact coherent geometry (round12): forged fill/setup
    # prices booked R from a trade that never existed.
    from .signal_sanity import direction_of, fin_pos
    if direction_of(d) == 0 or fin_pos(entry) is None \
            or fin_pos(stop) is None or fin_pos(risk) is None \
            or fin(cost) is None or cost < 0 \
            or abs(risk - abs(entry - stop)) > 1e-6 * entry \
            or (entry - stop) * d <= 0:
        return None
    cost = float(cost)
    n = len(df)
    low = df["low"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    open_ = df["open"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    ladder = declare_midline_ladder(fill=fill, pools=pools)
    sig = _to_signal(fill, ladder.tp1)
    sig.targets = [ladder.tp1, ladder.tp2, ladder.runner]
    if fill.same_bar_stop:
        r_net = -1.0 - cost / risk
        oc = Outcome(signal=sig, entry_index=fill.fill_index,
                     exit_index=fill.fill_index, exit_reason="stop",
                     r_net=float(r_net), hold_bars=0,
                     r_gross=-1.0, r_risk_usd=float(risk),
                     precharged_spread_usd=float(cost))
        f = fill.fill_index
        metrics = {"mfe_r": (high[f] - entry) * d / risk,
                   "mae_r": (low[f] - entry) * d / risk,
                   "tp1_reached": False, "tp2_reached": False,
                   "legs_banked": [], "tp1_price": ladder.tp1,
                   "tp2_price": ladder.tp2,
                   "runner_price": ladder.runner,
                   "tp1_r": ladder.legs[0]["r_multiple"],
                   "tp2_r": ladder.legs[1]["r_multiple"]}
        return oc, metrics

    f = fill.fill_index
    last = min(f + TRADE_HORIZON, n - 1)
    banked: dict[str, float] = {}
    banked_roles: list[str] = []
    mfe, mae = 0.0, 0.0
    exit_price, exit_idx, reason = close[last], last, "timeout"
    for k in range(f + 1, last + 1):
        if not all(np.isfinite(v) and v > 0 for v in (
                open_[k], high[k], low[k], close[k])) \
                or high[k] < max(open_[k], close[k]) \
                or low[k] > min(open_[k], close[k]) \
                or not 0.5 * entry <= open_[k] <= 2.0 * entry:
            return None  # corrupt/foreign bar: unmeasured
        mfe = max(mfe, (high[k] - entry) * d / risk)
        mae = min(mae, (low[k] - entry) * d / risk)
        if d == 1:
            if low[k] <= stop:
                # Adverse open on a gap through the stop — verbatim
                # the simulate_trade rule (noqa: FURB136 keeps the
                # mirror exact; min() would be the same rule).
                exit_price = stop if open_[k] > stop else open_[k]  # noqa: FURB136
                exit_idx, reason = k, "stop"
                break
        else:
            if high[k] >= stop:
                exit_price = stop if open_[k] < stop else open_[k]  # noqa: FURB136
                exit_idx, reason = k, "stop"
                break
        price = high[k] if d == 1 else low[k]
        prog = ladder_progress(ladder=ladder, direction=d, price=price,
                               banked=banked_roles, thesis_holds=True)
        for role, _leg_price, frac in prog["bank"]:
            leg = next(leg for leg in ladder.legs
                       if leg["role"] == role)
            banked[role] = frac * leg["r_multiple"]
            banked_roles.append(role)
    if reason == "timeout" and last < f + TRADE_HORIZON:
        return None  # truncated horizon: unmeasured
    if reason == "stop":
        # Remaining fraction exits at the stop price (adverse open
        # on a gap through it — the control's rule, per leg).
        remaining = 1.0 - sum(
            leg["fraction"] for leg in ladder.legs
            if leg["role"] in banked)
        stop_r = d * (exit_price - entry) / risk
        r_gross = sum(banked.values()) + remaining * stop_r
    else:
        # Timeout: every unbanked leg (incl. the runner) books the
        # timeout close — the control's timeout rule, applied per leg.
        remaining = 1.0 - sum(
            leg["fraction"] for leg in ladder.legs
            if leg["role"] in banked)
        timeout_r = d * (exit_price - entry) / risk
        r_gross = sum(banked.values()) + remaining * timeout_r
    r_net = r_gross - cost / risk
    oc = Outcome(signal=sig, entry_index=f, exit_index=exit_idx,
                 exit_reason=reason, r_net=float(r_net),
                 hold_bars=exit_idx - f,
                 r_gross=float(r_gross), r_risk_usd=float(risk),
                 precharged_spread_usd=float(cost))
    metrics = {"mfe_r": mfe, "mae_r": mae,
               "tp1_reached": "tp1" in banked,
               "tp2_reached": "tp2" in banked,
               "legs_banked": list(banked_roles),
               "tp1_price": ladder.tp1, "tp2_price": ladder.tp2,
               "runner_price": ladder.runner,
               "tp1_r": ladder.legs[0]["r_multiple"],
               "tp2_r": ladder.legs[1]["r_multiple"]}
    return oc, metrics


# ------------------------------------------- roster §2c: fill-R
# re-measurement (refuse when the actual fill's R collapses)
def assess_fill_r(*, fill_entry: float, stop: float, direction: int,
                  targets, spread: float = 0.0) -> dict:
    """R on the ACTUAL fill, not the midline (roster §2c): the shared
    S1 R-floor gate (``live.shared_mechanisms.assess_r_floor``) on
    the fill price, the structural stop and the planned first
    target(s).  ``"refuse"`` means the fill collapsed R below the
    1.50R floor — the trade does not go out at that fill.  The
    1.50R floor is the conservative fallback from hot scalp, NOT a
    Nina number.

    Float-boundary note: when TP1 IS the 1.5R fallback rung (no pool
    clears the floor), the first target's R computes to exactly
    1.50R — and floating-point cancellation can land it a hair
    below (1.5 - 1e-16), which the shared gate's strict ``>=``
    would refuse.  A fill at exactly the floor MEETS the floor, so
    this wrapper upgrades a refusal within 1e-9 of the floor to a
    trade, with the reason saying so.  Only a genuinely sub-floor
    first target refuses.  (Batch evidence: the 10 fills the raw
    gate refused all had first_net_r == 1.500000 to 6dp — all
    fallback-rung boundary cases, zero genuine collapses.)

    Honest limit, recorded here and in prove/fvg/AB_RECORD.md: the
    playbook's own fill price (midline, or the adverse open on a
    gap) can never sit worse than the midline for a limit order, so
    this gate is vacuous on the playbook fill itself — it bites on
    the EXECUTOR's fill (next bar's open), which the playbook does
    not own.  The A/B record measures that executor gap per trade
    (live-fill R vs edge R, count below the floor) so the
    order-time gate can be wired where the fill is known.
    """
    result = assess_r_floor(entry_fill=fill_entry, stop=stop,
                            direction=direction, targets=targets,
                            spread=spread)
    if result["decision"] == "refuse" \
            and result["first_net_r"] >= R_FLOOR - 1e-9:
        result = dict(result, decision="trade",
                      planned_target=result["first_target"],
                      planned_net_r=result["first_net_r"],
                      reason=(f"r_floor: first target pays "
                              f"{result['first_net_r']:.2f}R net — "
                              f"at the {R_FLOOR:.2f}R floor within "
                              f"float tolerance (fallback rung); "
                              f"meets the floor"))
    return result


#: Validated context envelope, from the experiment report: the CHoCH
#: was required fresh (≤24 bars) AT THE SETUP bar and the resting
#: limit lives ≤24 bars — so at the fill bar the CHoCH is at most
#: 48 bars old.  A fill beyond that envelope was never validated.
MAX_CHOCH_AGE_AT_FILL = 48
#: The stop-distance band the experiment enforced (scan_setups skips
#: outside it).  Re-verified here as the tripwire — imported from the
#: experiment so the band can never drift from the validated one.

VALIDATED_INSTRUMENTS = ("GC=F", "XAUUSD")


def _restored_setup(s, processed: int = -1) -> SleeveSetup | None:
    """A restored resting setup, coherent or absent (round6):
    exact direction/indices in causal order, finite positive
    prices, mid inside its FVG, stop on the loss side with
    risk == |mid - stop|.  One junk record used to raise in
    SleeveSetup(**s) and the wrapper reset the WHOLE machine,
    sane pending and cursor included."""
    if not isinstance(s, dict):
        return None
    d = direction_of(s.get("direction"))
    index = bar_index(s.get("index"))
    created = bar_index(s.get("fvg_created_at"))
    choch = bar_index(s.get("choch_index"))
    mid, stop = fin_pos(s.get("mid")), fin_pos(s.get("stop"))
    risk, atr = fin_pos(s.get("risk")), fin_pos(s.get("atr"))
    top = fin_pos(s.get("fvg_top"))
    bottom = fin_pos(s.get("fvg_bottom"))
    level = fin_pos(s.get("choch_level"))
    if d == 0 or None in (index, created, choch, mid, stop,
                          risk, atr, top, bottom, level) \
            or top <= bottom or not bottom <= mid <= top \
            or (mid - stop) * d <= 0 \
            or abs(risk - abs(mid - stop)) > 1e-9 * max(1.0, risk) \
            or not created <= index or not choch <= index \
            or index > processed \
            or processed - index > ORDER_EXPIRY_BARS \
            or index - choch > CHOCH_FRESH_BARS \
            or created < choch - FVG_PAIR_BACK_BARS \
            or atr > mid * 0.05 or atr < mid * 1e-5 \
            or risk < mid * 1e-5 or top - bottom < mid * 1e-5 \
            or top - bottom > mid * 0.05 \
            or abs(mid - (top + bottom) / 2.0) \
            > max(1e-6 * mid, (top - bottom) * 0.01) \
            or not 0.5 * mid <= level <= 2.0 * mid \
            or not MIN_RISK_ATR <= risk / atr <= MAX_RISK_ATR:
        # Round8 slice C: a future setup filled on the next bar,
        # an ancient one lingered past expiry, atr 1e6 / epsilon
        # atr restored verbatim.  Restored = reachable by the
        # cursor under the producer's own bands, or absent.
        return None
    return SleeveSetup(index=index, direction=d, mid=mid,
                       stop=stop, risk=risk, atr=atr, fvg_top=top,
                       fvg_bottom=bottom, fvg_created_at=created,
                       choch_index=choch, choch_level=level)


class FVGMidlinePlaybook(Playbook):
    name = "fvg_midline"
    description = (
        "Fresh CHoCH -> resting limit at an untraded FVG midline, "
        "fixed-2R exit (LuxAlgo sleeve, variant B)"
    )
    live = True   # paper-live: real live_signal, parity-proven
    live_threshold = 0.0  # every fill is graded
    #: The scan path must featurize: live_signal reads the featurized
    #: MarketState at bar t (states[t]) — with the scan's [] it returns
    #: [] on every bar and the playbook can never arm.  The runner
    #: threads real states for playbooks that declare this.
    needs_states = True
    context_description = (
        "Fresh CHoCH (≤24 bars at setup) + untraded FVG midline on the "
        "pullback side + stop 0.25–4.0 ATR (experiments/CHoCH_FVG_MID_OB.md). "
        "The report's honest finding: the CONTEXT (fresh CHoCH + untraded "
        "gap) was the edge, not the midline — the midline alone loses "
        "(-0.379R). Validated on XAUUSD H1; no session/regime restriction "
        "measured. Long/short asymmetry (+0.78R vs +0.16R shadow) matches "
        "the bullish window — a market artifact, not a context rule."
    )
    #: Session-agnostic: no session cell was decisively bad in the map.
    session_scope = "any"
    #: Hunting ground from the measured context map (97 trades).
    #: trend=down at the fill bar: -0.119R (n=52, negative in both halves)
    #: — excluded, and the sequential book IMPROVES without it (+25.88% →
    #: +34.61%, PF 1.41 → 2.47), so this is not the Phase-5 routing trap.
    #: Proven: trend=up +0.676R (+4), with-bias +0.482R (+2), trend_down
    #: phase +0.426R (+2).
    hunting_ground = HuntingGround(
        excluded={("trend", "down")},
        bonuses={("trend", "up"): 4.0,
                 ("htf", "with-bias"): 2.0,
                 ("phase", "trend_down"): 2.0},
    )

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        out: list[Candidate] = []
        setups = scan_setups(ctx.df, ctx.states)
        for setup in setups:
            fill = find_fill(ctx.df, setup)
            if fill is None:
                continue  # expired or FVG died: cancelled, not a trade
            d = setup.direction
            if LADDER_ADOPTED:
                pools = midline_pools(ctx.df, ctx.states, fill)
                _sim = simulate_ladder_trade(ctx.df, fill, pools)
                if _sim is None:
                    continue  # unmeasured: corrupt/foreign walk
                oc, metrics = _sim
                first_target = metrics["tp1_price"]
                exit_note = (
                    f"ladder TP1 {metrics['tp1_price']:.1f} / TP2 "
                    f"{metrics['tp2_price']:.1f} / runner "
                    f"{metrics['runner_price']:.1f}")
            else:
                target = fill.entry + d * FIXED_TP_R * setup.risk
                oc = simulate_trade(ctx.df, fill, target)
                if oc is None:
                    continue
                metrics = None
                first_target = target
                exit_note = f"fixed 2R target {target:.1f}"
            # Fill-R re-measurement (roster §2c): refuse when the
            # actual fill's R to the first target falls below the
            # 1.50R floor.  Vacuous on the playbook fill by
            # construction (a limit fill never sits worse than the
            # midline) — the bite is on the executor's next-open
            # fill, measured per trade in prove/fvg.
            floor = assess_fill_r(fill_entry=fill.entry,
                                  stop=setup.stop, direction=d,
                                  targets=[first_target])
            if floor["decision"] == "refuse":
                continue
            side = "long" if d == 1 else "short"
            thesis = (
                f"fvg_midline {side} (setup bar {setup.index}, fill bar "
                f"{fill.fill_index}): fresh CHoCH @ {setup.choch_level:.1f} "
                f"(bar {setup.choch_index}), resting limit at untraded FVG "
                f"midline {setup.mid:.1f} (gap {setup.fvg_bottom:.1f}-"
                f"{setup.fvg_top:.1f}, created bar {setup.fvg_created_at}), "
                f"stop {setup.stop:.1f} ({setup.risk / setup.atr:.2f} ATR), "
                f"{exit_note}"
            )
            context = {"setup_index": setup.index,
                       "fill_index": fill.fill_index,
                       "mid": setup.mid, "stop": setup.stop,
                       "risk_atr": setup.risk / setup.atr,
                       "choch_index": setup.choch_index,
                       "same_bar_stop": fill.same_bar_stop,
                       "score_calibrated": SCORE_CALIBRATED,
                       "fill_r": floor}
            if metrics is not None:
                context["ladder_metrics"] = dict(metrics)
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        # Independent re-verification of the validated context envelope.
        # The scanner guarantees all of these; if one fails here, the
        # scanner regressed — a system bug, never a trade.  The live
        # loop passes no Candidate context, so live_signal attaches the
        # setup facts to the signal itself (signal.live_context).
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
        if "choch_index" in c:
            choch = bar_index(c["choch_index"])
            if choch is None:
                return False, "CHoCH bar degenerate"
            choch_age = signal.index - choch
            if choch_age < 0 or choch_age > MAX_CHOCH_AGE_AT_FILL:
                return False, (
                    f"CHoCH {choch_age} bars old at fill — outside the "
                    f"validated freshness envelope (≤{MAX_CHOCH_AGE_AT_FILL})")
        if "risk_atr" in c:
            risk_atr = fin(c["risk_atr"])
            if risk_atr is None or not (
                    MIN_RISK_ATR <= risk_atr <= MAX_RISK_ATR):
                return False, (
                    f"stop {c['risk_atr']!r} ATR outside the validated "
                    f"{MIN_RISK_ATR}–{MAX_RISK_ATR} band")
        for key in ("setup_index", "fill_index"):
            if key in c and bar_index(c[key]) is None:
                return False, f"{key} degenerate"
        if "mid" in c and fin_pos(c["mid"]) is None:
            return False, "midline price degenerate"
        if "stop" in c:
            stop = fin_pos(c["stop"])
            if stop is None or (signal.entry_ref - stop) \
                    * signal.direction <= 0:
                return False, "stop on the wrong side of entry"
        return True, ""

    # ------------------------------------------------------- live signal
    def __init__(self) -> None:
        # Resting-limit working state: setups scanned on their setup bar,
        # worked bar-by-bar until fill, expiry, or FVG death.
        self._pending: list[SleeveSetup] = []
        self._processed = -1     # last bar run through the machine

    def _scan_bar(self, df, states, t: int,
                  arrays: dict) -> SleeveSetup | None:
        """The scan_setups loop body for a single bar ``t`` — verbatim
        logic, so the live scanner can never drift from the validated
        one.  Every field of the setup is knowable at the close of bar
        ``t``."""
        low, high, close = arrays["low"], arrays["high"], arrays["close"]
        st = states[t]
        ev = st.last_structure_event
        if ev is None or ev.kind != "CHOCH":
            return None
        if st.structure_event_age is None \
                or st.structure_event_age > CHOCH_FRESH_BARS:
            return None
        d = ev.direction
        atr = st.atr
        if not (atr and atr > 0 and np.isfinite(atr)):
            return None
        best = None
        for g in st.active_fvgs:
            if g.direction != d:
                continue
            if g.created_at > t \
                    or g.created_at < ev.index - FVG_PAIR_BACK_BARS:
                continue
            mid = g.midpoint
            # The limit must be a pullback: price on the favourable side.
            if d == 1 and not close[t] > mid:
                continue
            if d == -1 and not close[t] < mid:
                continue
            # Midline untraded since the FVG was created.
            seg = low[g.created_at: t + 1] if d == 1 \
                else high[g.created_at: t + 1]
            if d == 1 and bool((seg <= mid).any()):
                continue
            if d == -1 and bool((seg >= mid).any()):
                continue
            if best is None or g.created_at > best.created_at:
                best = g
        if best is None:
            return None
        mid = best.midpoint
        stop = ev.level - d * STOP_BUFFER_ATR * atr
        risk = (mid - stop) * d
        if risk < MIN_RISK_ATR * atr or risk > MAX_RISK_ATR * atr:
            return None
        return SleeveSetup(
            index=t, direction=d, mid=mid, stop=stop, risk=risk, atr=atr,
            fvg_top=best.top, fvg_bottom=best.bottom,
            fvg_created_at=best.created_at,
            choch_index=ev.index, choch_level=ev.level)

    def _process_bar(self, df, states, t: int, arrays: dict,
                     collect: bool) -> list:
        """One bar of the resting-limit machine.

        Pending setups are checked for FVG death then for a fill on bar
        ``t`` (the find_fill loop body, verbatim); afterwards the bar is
        scanned for a fresh setup.  Fills on past bars are applied to
        working state but not emitted (``collect=False``) — the loop
        only trades the latest close.
        """
        out = []
        low, high, open_ = arrays["low"], arrays["high"], arrays["open"]
        kept: list[SleeveSetup] = []
        for setup in self._pending:
            if t > setup.index + ORDER_EXPIRY_BARS:
                continue                      # expired: cancelled, not a trade
            if not _fvg_alive(low, high, setup.fvg_top, setup.fvg_bottom,
                              setup.direction, setup.fvg_created_at, t):
                continue                      # FVG died: cancelled
            d, mid = setup.direction, setup.mid
            entry = _fill_price(d, mid, open_[t])
            same_bar_stop = False
            filled = False
            if d == 1:
                if low[t] <= setup.stop:
                    filled, same_bar_stop = True, True
                elif low[t] <= mid:
                    filled = True
            else:
                if high[t] >= setup.stop:
                    filled, same_bar_stop = True, True
                elif high[t] >= mid:
                    filled = True
            if filled:
                if collect:
                    fill = SleeveFill(setup=setup, fill_index=t,
                                      entry=entry,
                                      same_bar_stop=same_bar_stop)
                    if LADDER_ADOPTED:
                        pools = midline_pools(df, states, fill)
                        ladder = declare_midline_ladder(fill=fill,
                                                        pools=pools)
                        targets = [ladder.tp1, ladder.tp2,
                                   ladder.runner]
                        first_target = ladder.tp1
                    else:
                        first_target = (
                            entry + d * FIXED_TP_R * setup.risk)
                        targets = [first_target]
                    # Fill-R re-measurement (roster §2c) on the
                    # actual fill: refuse when R to the first target
                    # falls below the 1.50R floor.  Vacuous on the
                    # playbook fill by construction (see
                    # assess_fill_r) — the executor's next-open fill
                    # is where it bites, measured in prove/fvg.
                    floor = assess_fill_r(
                        fill_entry=entry, stop=setup.stop, direction=d,
                        targets=[first_target])
                    if floor["decision"] == "refuse":
                        continue  # filled but refused: leaves pending
                    sig = _to_signal(fill, first_target)
                    sig.targets = targets
                    sig.timestamp = df.index[t]
                    sig.live_context = {
                        "setup_index": setup.index,
                        "fill_index": t,
                        "mid": setup.mid, "stop": setup.stop,
                        "risk_atr": setup.risk / setup.atr,
                        "choch_index": setup.choch_index,
                        "same_bar_stop": same_bar_stop,
                        "score_calibrated": SCORE_CALIBRATED,
                        "fill_r": floor,
                    }
                    out.append(sig)
                continue                      # filled: leave pending
            kept.append(setup)
        self._pending = kept
        setup = self._scan_bar(df, states, t, arrays)
        if setup is not None:
            self._pending.append(setup)
        return out

    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental resting-limit check at closed bar ``t``.

        Returns the batch ``_to_signal`` signal(s) for setups whose
        limit filled on bar ``t`` — the same signal the backtest books
        the trade from.  The paper executor fills at the next bar's
        open ± half spread; the parity test proves the fill bars match.
        """
        if df is None or t < 0 or t >= len(states):
            return []
        # Never rewind the cursor (see fvg_limit: rebase fresh loop
        # re-calls the tail; rewinding re-emits duplicates).
        if t <= self._processed:
            return []
        arrays = ohlcv_arrays(df)
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            out.extend(self._process_bar(df, states, t2, arrays,
                                         collect=(t2 == t)))
        self._processed = t
        return out

    def export_state(self) -> dict:
        # Copy, never s.__dict__ by reference: mutating the
        # exported state rewrote the live resting setups.
        return {"processed": self._processed,
                "pending": [dict(s.__dict__)
                            for s in self._pending]}

    def import_state(self, state: dict) -> None:
        state = state if isinstance(state, dict) else {}
        proc = state.get("processed", -1)
        self._processed = proc if type(proc) is int \
            and -1 <= proc <= 10 ** 7 else -1
        raw = state.get("pending", [])
        restored = [r for r in
                    (_restored_setup(x, self._processed)
                     for x in raw[-1000:]) if r is not None] \
            if isinstance(raw, (list, tuple)) else []
        seen, self._pending = set(), []
        for setup in restored:
            key = (setup.index, setup.direction, setup.mid)
            if key not in seen:
                seen.add(key)
                self._pending.append(setup)
