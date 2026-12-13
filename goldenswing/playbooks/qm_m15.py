"""Quasimodo reversal on M15 — the reference bot's "QM M15/D1" (one
of the six strategies of GOLDHUNTER API | BLACK LABEL), built by the
consolidated-desk lane (owner order 2026-12-11).

M15 is the missing QM clock: qm_m5 (M5) and qm_d1 (D1) already
existed; the reference bot trades QM on M15 as well, so GoldenSwing
does now.  The shared QM engine, simulator, gate and streaming
cursor are reused from :mod:`goldenswing.playbooks.qm_m5` — never
copied.  Only the parameter row differs.

Parameter derivation (the QMParams contract — see
:mod:`goldenswing.playbooks.qm_m5`): the ATR-relative thresholds
(legs, failure margin, stop buffer, target floor, stop band,
displacement body) are scale-free — identical on every timeframe.
Validity is conviction re-judgment (execution/validity.py,
age weight 0.0) on every timeframe — no bar-count expiry.
The 40/16/16 counts below are the legacy clock shape kept
only for replay A/B (calendar equivalents of the M5 counts).

The playbook is LIVE on the demo (owner directive 2026-10-22, and
the no-shadow order 2026-12-10): QM is unmeasured on M15 (the map
is empty, not negative) — forward live-demo performance is the
measurement.  It is evaluated on its native M15 route
(:meth:`_run_qm_m15` in the MT5 runner) over the real M15 frame —
never fed H1 bars.
"""
from __future__ import annotations

from ..contextmap import HuntingGround
from .qm_m5 import M5_PARAMS, QMParams, QMPlaybookBase

#: M15 parameter row: ATR-relative thresholds identical to M5
#: (scale-free); legacy clock counts 40/16/16 for replay A/B only.
M15_PARAMS = QMParams(
    swing_n=M5_PARAMS.swing_n,
    atr_n=M5_PARAMS.atr_n,
    min_leg_atr=M5_PARAMS.min_leg_atr,
    min_fail_atr=M5_PARAMS.min_fail_atr,
    stop_buffer_atr=M5_PARAMS.stop_buffer_atr,
    min_target_r=M5_PARAMS.min_target_r,
    max_pattern_bars=40,   # legacy clock A/B only
    max_retrace_bars=16,   # legacy clock A/B only
    max_hold_bars=16,      # legacy clock A/B only
    displacement_body_atr=M5_PARAMS.displacement_body_atr,
    min_stop_atr=M5_PARAMS.min_stop_atr,
    max_stop_atr=M5_PARAMS.max_stop_atr,
    base_score=M5_PARAMS.base_score,
    kind="qm_m15",
    name="qm_m15",
)


class QMM15Playbook(QMPlaybookBase):
    params = M15_PARAMS
    name = "qm_m15"
    description = (
        "Quasimodo reversal on M15: head -> neckline pullback -> failed "
        "rally (QM level) -> close through the neckline -> limit at the "
        "QM level, stop beyond the head, target the broken neckline"
    )
    live = True  # LIVE on the demo (owner directive 2026-10-22):
    # unmeasured — forward live-demo performance is the measurement.
    live_threshold = 0.0  # every qualifying touch is graded
    context_description = (
        "MEASURED qmlevels lane 2026-12-12 on the real MT5 export "
        "(spread charged): base +0.277R n=252 halves "
        "+0.467/+0.087; D1+H4 EMA200 hierarchy +0.524R n=104 "
        "(qm_m15_hier); counter-bias +0.048R h2 negative. "
        "M15 Quasimodo reversal: confirmed fractal pivots (swing_n=3), "
        "both legs >= 0.5 ATR, failed rally short of the head by "
        ">= 0.25 ATR, close through the neckline, first "
        "retracement touch of the QM level while conviction "
        "validity holds (no bar-count expiry), neckline target "
        ">= 1.50R. Session-agnostic UNTIL "
        "measured — timezone/session mapping is a separate task and "
        "must not be assumed here. "
        "EXECUTION (consolidated desk, 2026-12-11): the MT5 runner "
        "evaluates this playbook on its native M15 route (_run_qm_m15) "
        "over the real M15 frame — it is NOT fed H1 bars by the roster "
        "— and a qualifying touch reaches the shared order path "
        "through a judgment-shaped decision step (evidence weighed, "
        "hard stops only for trade-existence facts)."
    )
    #: Session-agnostic until measured (timezone mapping is Task 2).
    session_scope = "any"
    #: No measured context map yet — fires everywhere, no map bonuses.
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
