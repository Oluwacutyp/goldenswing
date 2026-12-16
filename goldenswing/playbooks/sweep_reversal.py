"""SweepReversalPlaybook — the anchor core (Phase 9).

The Phase-2 detector, unchanged: sweep -> displacement + CHoCH/BOS
confirmation, daily-bias veto, scored with Combo A + AOC families.
This playbook IS the live book; its machinery is byte-identical to
the validated anchor (+28.92%, 199 trades, PF 1.25) — score 60,
detector gates and hunting ground are FROZEN (see below).

Exits are the shared S1 Nina ladder, opted into via
``simulate_signal_v2`` (``ExitConfig(nina_ladder=True)``): TP1 at the
first pool/structure, TP2 at the next structure, TP3 an open runner,
with the 1.50R floor re-measured on the actual fill (the hot-scalp
conservative fallback, NOT a Nina number).  The ladder is opt-in per
playbook — v2's default (partial+trail) is unchanged for every other
caller.  ROSTER audit §1 / Group C lane.

Re-validation on the recorded window (GC=F H1, 11,426 bars,
2024-10-11 → 2026-10-09; same signal set, same config, same code):
control (v2 partial+trail) 260 trades, PF 1.20, +31.40% — ladder 255
trades, PF 1.10, +13.21% (H1 PF 0.99 / −2.07% vs control PF 1.10 /
+6.87%; H2 PF 1.23 / +15.60% vs PF 1.30 / +22.94%).  The ladder
UNDERPERFORMS the control here: the floor refuses the setup's best
bucket (first pool tight / no pool ahead: +12.1R at PF 1.41 under the
control) — for a trail-based exit the first pool is not the trade.
Adoption is NOT decided by this lane; see the lane record
(gs-roster-verify/prove/trendline-sweep/RECORD.md).
"""
from __future__ import annotations

from ..backtest.harness import ExitConfig, simulate_signal_v2
from ..backtest.validation import COMBO_A
from ..contextmap import HuntingGround
from ..golden.detector import DetectorConfig, GoldenSwingDetector
from .base import Candidate, EngineContext, Playbook
from .live_band import live_band_ok
from .signal_sanity import instrument_ok, signal_sane

#: The validated anchor configuration.  Do not touch without a new
#: experiment — the confluence book's canary depends on it.
ANCHOR_FAMILIES = COMBO_A | {"aoc"}
ANCHOR_FLAGS = dict(require_sweep_confirmation=True, daily_veto=True)


#: Instruments the anchor was validated on.  The detector's gates are
#: the detector's tested machinery — the playbook contract covers what
#: is EXTERNAL to it: the validated universe and the book-membership
#: score rule.
VALIDATED_INSTRUMENTS = ("GC=F", "XAUUSD")


class SweepReversalPlaybook(Playbook):
    name = "sweep_reversal"
    description = (
        "Phase-2 detector: confirmed sweep reversals and trend-aligned "
        "continuations, scored with {relstr, volume, phases, aoc}"
    )
    live = True
    live_threshold = 60.0
    #: The scan path must featurize: live_signal evaluates the
    #: featurized MarketState at bar t (states[t]) — with the scan's
    #: [] it returns [] on every bar and the playbook can never arm.
    #: The runner threads real states for playbooks that declare this.
    needs_states = True
    context_description = (
        "Validated on XAUUSD H1 (GC=F, Oct 2024–Oct 2026): sweep → "
        "displacement + CHoCH/BOS confirmation, daily-bias veto, score ≥ 60 "
        "(Combo A + AOC). No session/regime restriction was measured — the "
        "setup's own gates (confirmation, veto, score) ARE the required "
        "context. (BACKTEST2.md)"
    )
    #: Session-agnostic core: the context map (scripts/
    #: measure_context_maps.py) shows no decisively bad session — the
    #: anchor fires in every session.
    session_scope = "any"
    #: Hunting ground from the measured context map (199 trades):
    #: no exclusions; proven cells earn confluence bonuses.
    #: newyork +0.397R, expanded vol +0.329R, Friday +0.323R.
    hunting_ground = HuntingGround(
        excluded=set(),
        bonuses={("session", "newyork"): 2.0,
                 ("vol_regime", "expanded"): 2.0,
                 ("dow", "Fri"): 2.0},
    )

    def __init__(self) -> None:
        self.detector = GoldenSwingDetector(DetectorConfig(
            emit_floor=35.0, golden_threshold=self.live_threshold,
            feature_families=ANCHOR_FAMILIES, **ANCHOR_FLAGS))

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        # The detector owns its gates (confirmation, daily veto, score);
        # the contract covers what is external to it: the validated
        # universe.  A book-eligible candidate outside it means the
        # playbook is running somewhere it was never validated.
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD H1")
        if not ok:
            return False, reason
        ok, reason = signal_sane(signal, ctx)
        return live_band_ok(signal, ctx) if ok else (ok, reason)

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        out: list[Candidate] = []
        for sig in self.detector.scan(ctx.states):
            # Nina ladder, opted in: the detector, score 60 and hunting
            # ground are untouched — only the exit shape changes, and
            # the floor can refuse a signal whose fill collapses R.
            oc = simulate_signal_v2(ctx.df, sig,
                                    ExitConfig(nina_ladder=True))
            if oc is None:
                continue
            thesis = (
                f"{sig.kind} {'long' if sig.direction == 1 else 'short'} "
                f"@ score {sig.score:.0f} (bar {sig.index}): "
                + "; ".join(sig.factors)
            )
            out.append(Candidate(
                playbook=self.name, outcome=oc, base_score=sig.score,
                thesis=thesis,
                context={"kind": sig.kind, "factors": list(sig.factors),
                         "atr": sig.atr}))
        return out

    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental detector evaluation at bar ``t`` — no
        pre-simulation.  The live executor manages the position with
        the playbook's exit policy (the Nina ladder — see the module
        docstring; the executor-side wiring of ``ExitConfig`` is a
        coordinator follow-up, the batch path already runs it)."""
        if t < 0 or t >= len(states):
            return []
        sig = self.detector.evaluate(states[t])
        return [sig] if sig is not None else []
