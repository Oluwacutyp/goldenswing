"""TrendlineRetestPlaybook (Phase 9; PAPER-LIVE).

Claim #31 (Element Of Trading Vol V, user-mined PDFs): break of a
respected trendline -> price spends 2 bars away -> first return touch
within 12 bars -> enter in the breakout direction, structural stop
beyond the retest extreme.  +15.40%, PF 1.43, 61 trades,
-0.01 daily-R correlation with the anchor book (experiments/
TRENDLINE_CLAIMS.md).

Iron rule: the retest scanner is kept exactly as tested.  The JeaFx
zone-retest kill was deliberately NOT inherited — zones and trendlines
are different mechanics.  Paper-live in the paper loop (live_signal
parity-proven); MT5-live only after OOS promotes it
(see CONFLUENCE.md).

ROSTER audit §3 / Group C lane — three changes, all around the
scanner, never inside it:
  (a) the trendline read is promoted to the shared verdict:
      ``trendline_verdict()`` exposes the HL trendline as a
      first-class structure read (active lines, nearest line, retest
      signals) built on the SAME private builder; this playbook
      consumes it, and the private builder stays until the shared
      read proves identical on the same 61-trade window;
  (b) exits are the shared S1 Nina ladder (opt-in via
      ``simulate_signal_v2``, ``ExitConfig(nina_ladder=True)``) in
      place of v2's partial+trail — TP1 first pool, TP2 next
      structure, TP3 runner, 1.50R floor on the actual fill (the
      hot-scalp conservative fallback, NOT a Nina number);
  (c) the soft regime is gated: no trade when the current bar matches
      the soft-H1 profile (flat daily bias — see ``SOFT_H1_PROFILE``).
      Conservative fallback, named as such: the record settles only
      that H1 was soft (+1.2% vs H2 +14.0%), not why.  OOS must
      separate regime from window before the gate is trusted.
The score stays the documented placeholder 60.0, UNCALIBRATED —
OOS promotion must calibrate it; this lane invents no calibration.

Re-validation on the recorded window (GC=F H1, 11,426 bars,
2024-10-11 → 2026-10-09): control (v2 partial+trail) 61 trades, PF
1.43, +15.40% — ladder 57 trades, PF 1.41, +13.68% (H1 PF 1.24 /
+2.38% vs control PF 1.11 / +1.21%; H2 PF 1.50 / +11.03% vs PF 1.62 /
+14.03%) — ladder+gate 56 trades, PF 1.37, +12.30%.  The gate fires
exactly once on the window (an H1 winner, +1.05R under the control),
so it cannot be validated as a regime separator on this data.  The
shared read (``trendline_verdict``) reproduces the private builder's
67 signals exactly on this window.  See the lane record
(gs-roster-verify/prove/trendline-sweep/RECORD.md).
"""
from __future__ import annotations

import math

from ..backtest.harness import ExitConfig, simulate_signal_v2
from ..contextmap import HuntingGround
from ..experiments.trendline_claims import (
    RETEST_REARM_BARS,
    RETEST_WINDOW,
    TL_TOL_ATR,
    _make_signal,
    _passes_gates,
    build_lines,
    scan_retests,
)
from ..features.config import FeatureConfig
from ..features.trendlines import _Builder
from ..golden.detector import DetectorConfig, GoldenSwingDetector
from .base import Candidate, EngineContext, Playbook
from .signal_sanity import (
    bar_index,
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

#: The non-score gates the experiment applied (via the gates-only
#: detector): hard daily-bias veto, room to the first opposing pool,
#: stop-distance band.  Re-verified here as the tripwire — same
#: predicate the scanner used, so no legitimate candidate can fail.
MIN_STOP_ATR, MAX_STOP_ATR = 0.25, 3.5

#: The soft-H1 profile (ROSTER audit §3c) — CONSERVATIVE FALLBACK,
#: named as such.  The record settles only that the first half of the
#: recorded window was soft (+1.21%, PF 1.11, 22 trades) against a
#: strong second half (+14.03%, PF 1.62, 39 trades), not WHY it was
#: soft.  The one trade-time regime field that differs between the
#: halves on that window is the daily bias: 3% of H1 bars sit on a
#: flat daily bias (``daily_bias == 0`` — no daily trend behind the
#: retest) against 0% of H2 bars; trend mix, vol regime and daily-bias
#: direction are otherwise indistinguishable between the halves.
#: So the gate blocks exactly that: a retest with no daily trend
#: behind it.  It is a fallback, not a measured regime — OOS must
#: separate regime from window before this gate is trusted as a
#: regime read.  (Measured on the recorded GC=F window, 11,426 bars.)
SOFT_H1_PROFILE = "flat daily bias (daily_bias == 0)"


def _default_gates() -> GoldenSwingDetector:
    """The gates-only detector: identical non-score gates to the
    experiment (daily veto hard, room-to-pool, stop-distance band)."""
    return GoldenSwingDetector(DetectorConfig(
        require_sweep_confirmation=True, daily_veto=True))


def soft_regime_gate(state) -> tuple[bool, str]:
    """Does the bar at ``state`` match the soft-H1 profile?

    Returns ``(True, reason)`` when the trade must NOT be taken,
    ``(False, "")`` otherwise.  Conservative fallback — see
    ``SOFT_H1_PROFILE``: a flat daily bias is the only trade-time
    regime field that separates the soft first half from the strong
    second half on the recorded window.
    """
    bias = getattr(state, "daily_bias", 0)
    if isinstance(bias, bool) or bias not in (1, -1):
        return True, (
            f"soft regime ({SOFT_H1_PROFILE}) — no daily trend "
            f"behind the retest")
    return False, ""


def trendline_verdict(df, states, cfg: FeatureConfig | None = None,
                      det: GoldenSwingDetector | None = None) -> dict:
    """The HL trendline read as a shared, first-class verdict object.

    Built on the SAME private machinery the playbook always used —
    the shadow-anchored streaming builder (``features/trendlines``)
    plus the batch retest scanner (``experiments/trendline_claims``)
    — exposed in verdict shape so the verdict and other playbooks can
    consume the trendline read instead of each owning a private copy.
    The private builder stays the engine until this read proves
    identical to it on the same 61-trade window (the equivalence is
    pinned by ``tests/test_gs_roster_trendline_sweep.py``).

    Returns ``{"asof", "active_lines", "nearest_line",
    "retest_signals", "n_signals", "n_lines", "source"}`` where each
    active line carries direction, slope, anchors, touches, its price
    at ``asof`` and its signed distance in ATR (positive = price above
    the line).  ``nearest_line`` is the active line closest to price.
    Wiring this into ``live/hierarchy.py``'s verdict assembly is a
    coordinator follow-up (that file is outside this lane's ownership);
    this function is the importable shared read it wires in.
    """
    cfg = cfg or FeatureConfig()
    det = det or _default_gates()
    try:
        n = len(df)
        states = list(states) if states is not None else []
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return {"asof": -1, "active_lines": [],
                "nearest_line": None, "retest_signals": [],
                "n_signals": 0, "n_lines": 0,
                "source": "shadow"}
    if len(states) < n:
        # States must cover the frame; a short state list is an
        # absent read, never an IndexError in the verdict.
        return {"asof": n - 1, "active_lines": [],
                "nearest_line": None, "retest_signals": [],
                "n_signals": 0, "n_lines": 0,
                "source": "shadow"}
    # Future states are not this frame's read (round12):
    # only the frame's own bars may vote.
    states = states[:n]
    try:
        line_states = build_lines(df, states, cfg, "shadow")
        signals = scan_retests(df, states, line_states, det)
    except Exception:  # noqa: BLE001 - degenerate absent
        # A huge-int state crashed the experiment guard
        # (round12); the verdict abstains, never crashes.
        return {"asof": n - 1, "active_lines": [],
                "nearest_line": None, "retest_signals": [],
                "n_signals": 0, "n_lines": 0,
                "source": "shadow"}
    asof = n - 1
    atr = getattr(states[asof], "atr", None) if asof >= 0 else None
    close = getattr(states[asof], "close", None) \
        if asof >= 0 else None
    # Exact bounded numbers (round12): a huge-int atr/close
    # crashed float() out of the verdict.
    def _bounded(v):
        if type(v) not in (int, float):
            return None
        try:
            out = float(v)
        except (OverflowError, ValueError):
            return None
        return out if math.isfinite(out) and 0 < out <= 1e7 \
            else None
    atr = _bounded(atr)
    close = _bounded(close)
    lines = []
    for tl in (line_states[asof].active if asof >= 0 else ()):
        try:
            price_at = float(tl.anchor1_price + tl.slope
                             * (asof - tl.anchor1_index))
        except Exception:  # noqa: BLE001, S112 — degenerate input is absent, never a crash
            continue
        if not math.isfinite(price_at) or price_at <= 0 \
                or isinstance(tl.direction, bool) or tl.direction not in (1, -1):
            continue
        # Geometry coherence (round12): anchors in causal
        # order inside the frame, slope IS the anchors' slope
        # and agrees with direction, touches a real count.
        _a1i, _a2i = tl.anchor1_index, tl.anchor2_index
        _a1p = _bounded(tl.anchor1_price)
        _a2p = _bounded(tl.anchor2_price)
        _slope = tl.slope
        if type(_a1i) is not int or type(_a2i) is not int \
                or not 0 <= _a1i < _a2i <= asof \
                or _a1p is None or _a2p is None \
                or type(_slope) not in (int, float) \
                or type(tl.touches) is not int \
                or not 0 <= tl.touches <= 10000:
            continue
        try:
            _slope_f = float(_slope)
        except (OverflowError, ValueError):
            continue
        _want_slope = (_a2p - _a1p) / (_a2i - _a1i)
        if not math.isfinite(_slope_f) \
                or abs(_slope_f - _want_slope) \
                > 1e-6 * max(1.0, abs(_want_slope)) \
                or (_slope_f > 0) != (tl.direction > 0) \
                and _slope_f != 0:
            continue
        dist_atr = None
        if atr and close is not None:
            dist_atr = (close - price_at) / atr
            if not math.isfinite(dist_atr):
                dist_atr = None
        lines.append({
            "direction": tl.direction, "slope": tl.slope,
            "anchor1_index": tl.anchor1_index,
            "anchor1_price": tl.anchor1_price,
            "anchor2_index": tl.anchor2_index,
            "anchor2_price": tl.anchor2_price,
            "touches": tl.touches, "price_at_asof": price_at,
            "distance_atr": dist_atr})
    nearest = None
    if lines:
        with_dist = [ln for ln in lines if ln["distance_atr"] is not None]
        if with_dist:
            nearest = min(with_dist,
                          key=lambda ln: abs(ln["distance_atr"]))
    return {"asof": asof, "active_lines": lines,
            "nearest_line": nearest, "retest_signals": signals,
            "n_signals": len(signals), "n_lines": len(lines),
            "source": "shadow"}

VALIDATED_INSTRUMENTS = ("GC=F", "XAUUSD")


class TrendlineRetestPlaybook(Playbook):
    name = "trendline_retest"
    description = (
        "Trendline breakout-retest: break -> 2 bars away -> return touch "
        "within 12 bars, structural stop, Phase-2 exits"
    )
    live = True   # paper-live: real live_signal, parity-proven
    live_threshold = 0.0  # every retest is graded
    #: The scan path must featurize: live_signal reads the featurized
    #: MarketState at bar t (states[t]) — with the scan's [] it returns
    #: [] on every bar and the playbook can never arm.  The runner
    #: threads real states for playbooks that declare this.
    needs_states = True
    context_description = (
        "Break of a respected trendline (≥1 touch) → price spends 2 bars "
        "away → first return touch within 12 bars (wick reaches the line, "
        "close holds the breakout side) → structural stop, Nina ladder "
        "(TP1 first pool, TP2 next structure, TP3 runner; 1.50R floor on "
        "the fill) (experiments/TRENDLINE_CLAIMS.md). Detector non-score "
        "gates apply (hard daily veto, room-to-pool, stop band) plus the "
        "soft-regime gate (no trade on a flat daily bias — conservative "
        "fallback, see SOFT_H1_PROFILE). Validated on XAUUSD H1; H1 soft "
        "(+1.2%) vs H2 strong (+14.0%)."
    )
    #: Session-agnostic: 61 trades are too thin for session verdicts and no
    #: cell was decisively bad.
    session_scope = "any"
    #: Hunting ground from the measured context map (61 trades): no
    #: exclusions, no proven cells — fires everywhere, no map bonuses.
    #: The map is descriptive until OOS thickens it.
    hunting_ground = HuntingGround(excluded=set(), bonuses={})

    def __init__(self) -> None:
        # The gates-only detector: identical non-score gates to the
        # experiment (daily veto hard, room-to-pool, stop-distance band).
        self._gates = _default_gates()
        self._cfg = FeatureConfig()
        # Live incremental state: the streaming line builder plus the
        # break->retest pending machine from scan_retests.
        self._builder: _Builder | None = None
        self._built_bars = 0     # bars the builder's arrays cover
        self._processed = -1     # last bar run through the machine
        self._pending: list[dict] = []

    # ------------------------------------------------------- live signal
    def _sync_builder(self, df) -> None:
        n = len(df)
        if self._builder is None:
            self._builder = _Builder(df, self._cfg)
            self._built_bars = n
        elif n > self._built_bars:
            self._builder.extend(df)
            self._built_bars = n

    def _process_bar(self, states, t: int, collect: bool) -> list:
        """One bar of the scan_retests state machine.

        Mirrors the batch loop body exactly (same ageing, same break
        ingestion, same arm/retest logic, same gates).  One deliberate
        divergence: the batch ``t + 1 < n`` guard is dropped — it only
        exists because the outcome simulator needs a forward bar, while
        a live loop trades the latest closed bar.  On interior bars the
        behaviour is identical (the parity test proves it).
        """
        out = []
        s = states[t]
        atr = s.atr
        # age out stale setups — same predicate as scan_retests
        self._pending = [b for b in self._pending
                         if t - b["break_bar"] <= RETEST_WINDOW
                         and not b["traded"]]
        ls = self._builder.update(t, s)
        for ev in ls.events:
            if ev.kind != "break" or ev.touches < 1:
                continue
            tl = None
            for cand in ls.active:
                if cand.direction == ev.direction and abs(
                        cand.anchor1_price
                        + cand.slope * (t - cand.anchor1_index)
                        - ev.line_price) < 1e-6:
                    tl = cand
                    break
            if tl is None:
                continue
            self._pending.append({
                "slope": tl.slope, "a1i": tl.anchor1_index,
                "a1p": tl.anchor1_price,
                "d_trade": -tl.direction,   # breakout direction
                "break_bar": t, "traded": False, "away": 0,
                "armed": False,
            })
        if not (isinstance(atr, (int, float))
                and math.isfinite(float(atr))
                and float(atr) > 0):
            return out
        atr = float(atr)
        tol = TL_TOL_ATR * atr
        for b in self._pending:
            if b["traded"]:
                continue
            lp = b["a1p"] + b["slope"] * (t - b["a1i"])
            d = b["d_trade"]
            if isinstance(d, bool) or d not in (1, -1) or not math.isfinite(lp) \
                    or lp <= 0:
                continue
            if d == -1:  # broken support -> resistance; short the retest
                near = self._builder.high[t] >= lp - tol
                away = self._builder.high[t] < lp - tol
                retest = near and s.close < lp - tol
                extreme = self._builder.high[t]
            else:        # broken resistance -> support; long the retest
                near = self._builder.low[t] <= lp + tol
                away = self._builder.low[t] > lp + tol
                retest = near and s.close > lp + tol
                extreme = self._builder.low[t]
            if not b["armed"]:
                if away:
                    b["away"] += 1
                    if b["away"] >= RETEST_REARM_BARS:
                        b["armed"] = True
                elif near:
                    b["away"] = 0  # hovering: re-arm clock resets
                continue
            if retest:
                blocked, _why = soft_regime_gate(s)
                if collect and not blocked and _passes_gates(
                        self._gates, s, d, extreme):
                    out.append(_make_signal(s, d, extreme,
                                            "trendline_retest"))
                # One trade per break, gated or not — a retest in a
                # soft regime is a spent setup, not a deferred one
                # (same rule the batch scanner applies to its gates).
                b["traded"] = True  # one trade per break, gated or not
        return out

    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental breakout-retest check at closed bar ``t``.

        The streaming line builder and the pending-break machine are
        advanced through any missed bars (signals for past bars are
        discarded — the loop only trades the latest close); the parity
        test drives every bar and reproduces the batch signals.
        """
        try:
            if df is None or states is None \
                    or isinstance(t, bool) \
                    or not isinstance(t, int) or t < 0 \
                    or t >= len(states):
                return []
        except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
            return []
        self._sync_builder(df)
        if t >= self._built_bars:
            return []
        # Never rewind the cursor (see fvg_limit: rebase fresh loop
        # re-calls the tail; rewinding re-emits duplicates).
        if t <= self._processed:
            return []
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            out.extend(self._process_bar(states, t2, collect=(t2 == t)))
        self._processed = t
        return out

    def export_state(self) -> dict:
        # Copy, never the live list by reference (round6):
        # mutating the exported state rewrote the machine.
        return {"processed": self._processed,
                "pending": [dict(b) for b in self._pending]}

    def import_state(self, state: dict) -> None:
        # The line builder itself is rebuilt by replaying history (the
        # paper loop fast-forwards on start); only the pending-break
        # machine is restored here.
        if not isinstance(state, dict):
            state = {}
        processed = state.get("processed", -1)
        self._processed = processed if type(processed) is int \
            and -1 <= processed <= 10 ** 7 else -1
        pending = state.get("pending", [])
        clean, seen = [], set()
        if isinstance(pending, (list, tuple)):
            for b in pending:
                # Exact or absent (round6): float("0.1")/int(95.9)
                # coercion and d_trade=True (== 1) fabricated a
                # pending break; traded/armed/away likewise.
                if not isinstance(b, dict):
                    continue
                slope, a1p = fin(b.get("slope")), fin_pos(b.get("a1p"))
                a1i = bar_index(b.get("a1i"))
                break_bar = bar_index(b.get("break_bar"))
                d_trade = direction_of(b.get("d_trade"))
                away = bar_index(b.get("away", 0))
                if slope is None or a1p is None or a1i is None \
                        or break_bar is None or d_trade == 0 \
                        or away is None \
                        or not isinstance(b.get("traded", False),
                                          bool) \
                        or not isinstance(b.get("armed", False),
                                          bool) \
                        or break_bar > self._processed \
                        or self._processed - break_bar \
                        > RETEST_WINDOW \
                        or a1i > break_bar \
                        or abs(slope) > a1p * 0.05 \
                        or (not b.get("armed", False)
                            and away >= RETEST_REARM_BARS):
                    # Round8 slice C: future/ancient breaks and
                    # away=999 (arm after one away bar) restored
                    # verbatim; restored = reachable by cursor.
                    continue
                record = {
                    "slope": slope, "a1i": a1i, "a1p": a1p,
                    "d_trade": d_trade, "break_bar": break_bar,
                    "traded": b.get("traded", False),
                    "away": away,
                    "armed": b.get("armed", False)}
                key = (break_bar, d_trade, a1i, a1p, slope)
                if key not in seen:
                    seen.add(key)
                    clean.append(record)
        self._pending = clean[-1000:]

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        # The shared verdict read (HL trendline as a first-class
        # structure read) — same private builder underneath, consumed
        # here instead of called directly.
        verdict = trendline_verdict(ctx.df, ctx.states, self._cfg,
                                    self._gates)
        out: list[Candidate] = []
        for sig in verdict["retest_signals"]:
            # Soft-regime gate (conservative fallback): a retest with
            # no daily trend behind it does not trade.
            if isinstance(sig.index, bool) \
                    or not isinstance(sig.index, int) \
                    or not 0 <= sig.index < len(ctx.states):
                continue
            blocked, _why = soft_regime_gate(ctx.states[sig.index])
            if blocked:
                continue
            oc = simulate_signal_v2(ctx.df, sig,
                                    ExitConfig(nina_ladder=True))
            if oc is None:
                continue
            side = "long" if sig.direction == 1 else "short"
            thesis = (
                f"trendline_retest {side} (bar {sig.index}): breakout-retest "
                f"of a respected trendline, structural stop "
                f"{sig.invalidation:.1f} "
                f"({abs(sig.entry_ref - sig.invalidation) / sig.atr:.2f} "
                f"ATR), Nina ladder (TP1 first pool, TP2 next structure, "
                f"TP3 runner; 1.50R floor on the fill)"
            )
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                context={"kind": sig.kind, "atr": sig.atr}))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        # Re-verification of the validated context: the scanner's
        # non-score gates (hard daily veto, stop-distance band) plus
        # the soft-regime gate.  The predicates are identical to
        # _passes_gates / soft_regime_gate, so no legitimate candidate
        # can fail — a failure is a scanner regression.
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
        t = getattr(signal, "index", None)
        if isinstance(t, bool) or not isinstance(t, int) \
                or t < 0 or t >= len(ctx.states):
            return False, "signal bar beyond available chart state"
        if isinstance(signal.direction, bool) or signal.direction not in (1, -1):
            return False, "signal direction degenerate"
        s = ctx.states[t]
        bias = getattr(s, "daily_bias", 0)
        if bias in (1, -1) and signal.direction == -bias:
            return False, (
                f"against completed daily bias ({bias:+d}) — the "
                f"hard veto was bypassed")
        blocked, why = soft_regime_gate(s)
        if blocked:
            return False, f"soft regime gate: {why}"
        atr = fin_pos(signal.atr)
        if atr is None:
            return False, "signal ATR unmeasured"
        if True:
            stop_atr = abs(signal.entry_ref - signal.invalidation) / atr
            if not (MIN_STOP_ATR <= stop_atr <= MAX_STOP_ATR):
                return False, (
                    f"stop {stop_atr:.2f} ATR outside the validated "
                    f"{MIN_STOP_ATR}–{MAX_STOP_ATR} band")
        return True, ""
