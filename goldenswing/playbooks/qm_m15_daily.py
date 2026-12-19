"""M15 Quasimodo with a daily bias — the reference bot's
"M15 QM Daily" (one of the six strategies of GOLDHUNTER API |
BLACK LABEL), built by the consolidated-desk lane (owner order
2026-12-11).

The strategy is M15 Quasimodo (the shared QM engine, M15 params
from :mod:`goldenswing.playbooks.qm_m15`) with ONE addition: the
DAILY bias must agree with the M15 direction.  The bias is the D1
EMA(100) slope over the last 3 completed days — grounded in Gold
Trend Breakout Lite (REAL_TRADER_EVIDENCE.md A4: "D1 EMA(100)
rising over the last 3 completed days → longs only; falling →
shorts only").  A flat or unknown daily bias means NO trade — the
daily bias is definitional to this strategy, and without it the
setup is just plain QM M15, which already exists as its own
playbook.

The bias is computed by the runner route (:meth:`_run_qm_m15_daily`)
from the real D1 frame and set on the playbook before evaluation
(:meth:`QMM15DailyPlaybook.set_d1_bias`); the playbook itself never
reads the D1 frame.  The playbook is LIVE on the demo (owner
directive 2026-10-22, and the no-shadow order 2026-12-10):
unmeasured — forward live-demo performance is the measurement.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from .qm_m5 import duplicates_exact
from .qm_m15 import M15_PARAMS, QMM15Playbook

#: The daily playbook's own parameter row: the M15 numbers
#: verbatim, its OWN identity.  Sharing M15_PARAMS whole made
#: params.name/kind read "qm_m15" under the qm_m15_daily name —
#: the identity gate (rightly) refused every frame and the
#: playbook was dead on real data (battery45).
DAILY_PARAMS = replace(M15_PARAMS, kind="qm_m15_daily",
                       name="qm_m15_daily")

#: EMA length for the daily bias (Gold Trend Breakout Lite, A4).
D1_EMA_LEN = 100
#: Days of EMA slope that must agree (A4: "rising over the last
#: 3 completed days").
D1_BIAS_DAYS = 3


def d1_bias_from_frame(d1_df) -> int:
    """Daily bias from a D1 frame: +1 long, -1 short, 0 no bias.

    EMA(100) of the D1 closes, rising over the last 3 completed
    days -> +1 (longs only); falling over the last 3 completed
    days -> -1 (shorts only); anything else (flat, too few bars,
    no data) -> 0 (no trade).  Pure: no I/O, no state.
    """
    try:
        if d1_df is None or len(d1_df) < D1_EMA_LEN + D1_BIAS_DAYS + 1:
            return 0
    except Exception:  # noqa: BLE001 - junk frame is no bias
        return 0
    try:
        # Wrong-TF frame in the D1 slot is not a daily bias
        # (play7b): spacing must actually be daily.
        if isinstance(d1_df.index, pd.DatetimeIndex):
            times = d1_df.index
        elif "time" in d1_df.columns:
            times = pd.DatetimeIndex(
                pd.to_datetime(d1_df["time"], utc=True))
        else:
            return 0
        if times.hasnans \
                or not times.is_monotonic_increasing:
            return 0
        # Exact month-stitch duplicates (the real D1 export
        # carries 11) are the same bar replayed — tolerated
        # as in the QM frame gate; a conflicting duplicate
        # is corrupt and the bias is honestly unknown.
        if not duplicates_exact(d1_df, times):
            return 0
        diffs = np.diff(times.asi8) / 60e9
        steps = diffs[diffs > 0]
        if not len(steps) or not (
                0.98 * 1440 <= np.median(diffs) <= 1.02 * 1440
                and steps.min() >= 720):
            return 0
        if pd.api.types.is_bool_dtype(d1_df["close"].dtype) \
                or not pd.api.types.is_numeric_dtype(
                    d1_df["close"].dtype):
            return 0
        closes = np.asarray(d1_df["close"], dtype=float)
    except Exception:  # noqa: BLE001 - any bad frame means no bias
        return 0
    if len(closes) < D1_EMA_LEN + D1_BIAS_DAYS + 1:
        return 0
    if not np.all(np.isfinite(closes)) \
            or not np.all(closes > 0):
        return 0  # corrupt closes: no bias, never guessed
    # Gold-scale closes only (round10): an EURUSD-scale or
    # negative D1 frame rising is not a gold daily bias.
    if not 100.0 <= float(np.median(closes[-D1_EMA_LEN:])) \
            <= 10 ** 6:
        return 0
    ema = _ema(closes, D1_EMA_LEN)
    # Last 3 COMPLETED days: the final bar may still be forming,
    # so the slope is read over the 3 bars before it.
    tail = ema[-(D1_BIAS_DAYS + 1):-1]
    if len(tail) < D1_BIAS_DAYS:
        return 0
    if all(tail[i + 1] > tail[i] for i in range(len(tail) - 1)):
        return 1
    if all(tail[i + 1] < tail[i] for i in range(len(tail) - 1)):
        return -1
    return 0


def _ema(values: np.ndarray, length: int) -> np.ndarray:
    """Exponential moving average (Wilder-style seed: SMA of the
    first ``length`` values, then the standard recursion)."""
    out = np.empty(len(values), dtype=float)
    alpha = 2.0 / (length + 1.0)
    out[0] = values[0]
    for i in range(1, len(values)):
        if i < length:
            out[i] = float(np.mean(values[:i + 1]))
        else:
            out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return out


class QMM15DailyPlaybook(QMM15Playbook):
    params = DAILY_PARAMS
    name = "qm_m15_daily"
    description = (
        "M15 Quasimodo with a daily bias: the D1 EMA(100) slope over "
        "the last 3 completed days must agree with the M15 direction "
        "(longs only when rising, shorts only when falling); flat or "
        "unknown daily bias means no trade"
    )
    live = True  # LIVE on the demo (owner directive 2026-10-22):
    # unmeasured — forward live-demo performance is the measurement.
    live_threshold = 0.0  # every qualifying touch is graded
    context_description = (
        "MEASURED qmlevels lane 2026-12-12, causal daily bias, "
        "spread charged: base +0.072R n=88 halves -0.043/+0.186; "
        "+ D1+H4 EMA200 hierarchy +0.254R n=66 both halves "
        "positive (qm_m15_daily_hier). "
        "M15 Quasimodo + D1 EMA(100) bias (Gold Trend Breakout Lite, "
        "REAL_TRADER_EVIDENCE.md A4).  The M15 pattern is the shared "
        "QM engine (M15 params); the daily bias is a route-level "
        "filter set by the runner from the real D1 frame.  "
        "EXECUTION (consolidated desk, 2026-12-11): the MT5 runner "
        "evaluates this playbook on its native M15-daily route "
        "(_run_qm_m15_daily) over the real M15 frame with the D1 "
        "bias applied — it is NOT fed H1 bars by the roster."
    )

    def __init__(self) -> None:
        super().__init__()
        #: Daily bias set by the runner route before evaluation:
        #: +1 longs only, -1 shorts only, 0 no bias (no trade).
        self.d1_bias: int = 0

    def set_d1_bias(self, bias: int) -> None:
        """Set the daily bias for the next evaluation (+1 / -1 / 0).

        Non-finite / non-numeric bias is no bias (0), never an
        exception and never a guessed direction."""
        # Exact only: int(1.9)/int("1")/int(True) fabricate a
        # bias the runner never declared.
        self.d1_bias = bias if type(bias) is int \
            and bias in (-1, 0, 1) else 0

    def candidates(self, ctx):
        # Snapshot once (round10): a direction property callback
        # rewriting d1_bias mid-filter flipped the gate for the
        # next candidate.
        bias = self.d1_bias
        if type(bias) is not int or bias not in (-1, 1):
            # No daily bias, no trade: the bias is definitional.
            # (Without it this would be plain QM M15, which is its
            # own playbook.)
            return []
        out = super().candidates(ctx)
        kept = []
        for c in out:
            direction = c.direction
            if type(direction) is int and direction == bias:
                kept.append(c)
        return kept

    def live_signal(self, states: list, t: int, df=None) -> list:
        # The bias filter is definitional on EVERY path: the
        # inherited streaming machine emitted unfiltered QM
        # under the daily name (battery45 — revived by the
        # identity fix, so it must arrive filtered).
        bias = self.d1_bias
        if type(bias) is not int or bias not in (-1, 1):
            return []
        kept = []
        for sig in super().live_signal(states, t, df=df):
            direction = sig.direction
            if type(direction) is int and direction == bias:
                kept.append(sig)
        return kept
