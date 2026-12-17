"""MacroTrend: multi-timeframe alignment (the owner's Golden Swing).

The owner's bot (myxauusdbot v17) defines Golden Swing as D1 + W1 +
MN1 EMA200 biases all agreeing: alignment 1.5x, 1.5x size, and a
Telegram confirmation flow. This module ports that definition and
goes beyond it in two ways:

1. Structure agreement is computed too (the existing swing-based
   ``evaluate_bias`` per TF) and reported alongside the EMA bias, so
   a Golden Swing whose structure disagrees is visible instead of
   silently "max confidence".
2. Alignment here is a SIZING + CONFIRMATION layer, never a
   hierarchy gate leg. It cannot block a trade — the hierarchy
   decides that. It only scales the size of a trade the hierarchy
   already allowed, and asks for a tap on Golden Swing setups.

CONTRACT (see ``live/multitf.py`` module docstring for the full
three-concern contract): ``evaluate_bias()`` = structure direction
(the ONLY bias that gates, leg 1); THIS module = sizing only;
DXY = confluence nudge only.  A flat D1 structure bias (``d1_flat``)
is a HOLD (swing_n confirmation lag), never a feed error.

EMA bias: last close vs EMA200 (EWMA, span=200, adjust=False —
the owner's formula). Fewer than 200 bars -> NEUTRAL (0): a
200-period average on 50 bars is not a bias, it is noise.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from ..finite import finite_or
from .multitf import evaluate_bias

EMA_PERIOD = 200

#: Alignment ladder, exactly the owner's: D1-only 1.0x, D1+W1 1.25x,
#: Alignment levels: D1 only 1.0x, D1+W1 1.25x,
#: D1+W1+MN1 (Golden Swing) 1.5x.  These are LADDER levels for
#: the alignment READ (describe / ceremony / gate legs) — they
#: never size an order (the size multiplier is gone, survey
#: finding 1.7).
ALIGN_D1_ONLY = 1.0
ALIGN_D1_W1 = 1.25
ALIGN_GOLDEN_SWING = 1.5

MACRO_TFS = ("D1", "W1", "MN1")


@dataclass(frozen=True)
class MacroTrendResult:
    """Alignment snapshot.  Biases are +1 / 0 / -1 (bull / flat / bear)."""

    d1_ema: int = 0
    w1_ema: int = 0
    mn1_ema: int = 0
    d1_structure: int = 0
    w1_structure: int = 0
    mn1_structure: int = 0
    alignment_level: float = ALIGN_D1_ONLY
    alignment_label: str = "D1_Only"
    golden_swing: bool = False
    conflict: bool = False
    structure_confirms: bool = False

    def __post_init__(self) -> None:
        # Claimed state is derived, never trusted (intel9a): a
        # hand-forged result (golden_swing=True, level 99, ANSI
        # label) described a Golden Swing no frame voted for.
        # Biases sanitize to -1/0/+1; level/label/flags derive
        # from them exactly as compute_macrotrend derives them.
        def _bias(v) -> int:
            if isinstance(v, bool):
                return 0
            num = finite_or(v, 0.0)
            return int(num) if num in (1.0, 0.0, -1.0) else 0

        for name in ("d1_ema", "w1_ema", "mn1_ema",
                     "d1_structure", "w1_structure",
                     "mn1_structure"):
            object.__setattr__(self, name,
                               _bias(getattr(self, name)))
        d1, w1, mn1 = self.d1_ema, self.w1_ema, self.mn1_ema
        if d1 != 0 and d1 == w1 == mn1:
            level, label, golden = (
                ALIGN_GOLDEN_SWING, "Golden_Swing", True)
        elif d1 != 0 and d1 == w1:
            level, label, golden = (ALIGN_D1_W1, "D1_W1", False)
        else:
            level, label, golden = (
                ALIGN_D1_ONLY, "D1_Only", False)
        object.__setattr__(self, "alignment_level", level)
        object.__setattr__(self, "alignment_label", label)
        object.__setattr__(self, "golden_swing", golden)
        object.__setattr__(
            self, "conflict",
            d1 != 0 and w1 != 0 and d1 != w1)
        object.__setattr__(
            self, "structure_confirms",
            d1 != 0 and w1 != 0 and mn1 != 0
            and self.d1_structure == d1
            and self.w1_structure == w1
            and self.mn1_structure == mn1)

    def describe(self) -> str:
        """One line for /status + journal, e.g. ``D1 +1 / W1 +1 / MN1 +1
        -> Golden Swing 1.5x (structure agrees)``."""
        sign = lambda b: f"{b:+d}"
        bits = (f"D1 {sign(self.d1_ema)} / W1 {sign(self.w1_ema)} "
                f"/ MN1 {sign(self.mn1_ema)} -> {self.alignment_label} "
                f"{self.alignment_level:g}x")
        if self.conflict:
            bits += " (D1/W1 conflict)"
        bits += (" (structure agrees)" if self.structure_confirms
                 else " (structure disagrees)")
        return bits


def _safe_close(value) -> float:
    """Honest numeric close or -1: bool/string/bytes closes are
    type-dress, never a measurement (finite_or's numeric-string
    config doctrine does not extend to bars)."""
    if isinstance(value, (bool, str, bytes, bytearray)):
        return -1.0
    return finite_or(value, -1.0)


def _close_series(frame):
    """Canonical close column as a plain list, or None.

    intel9a: respelled columns ("Close") are the same frame;
    duplicate exact close columns that disagree are incoherent
    (absent, never first-wins); bool/string/lying-__float__
    closes are absent evidence, Decimal/Fraction/numpy honest.
    Duplicate timestamps dedupe keep-last (one bar aliased as
    250 minted a vote on base) and shuffled rows sort by index
    so the newest bar is the read, not the last row."""
    try:
        columns = list(frame.columns)
    except Exception:  # noqa: BLE001 — not a frame, absent
        return None
    def _canon(name) -> str:
        if isinstance(name, (str, bytes)):
            text = name.decode("utf-8", "replace") \
                if isinstance(name, bytes) else str.__str__(name)
            return "".join(ch for ch in text.lower()
                           if ch.isalnum())
        return ""

    matches = [i for i, name in enumerate(columns)
               if _canon(name) in ("close", "closeprice")]
    if not matches:
        return None
    try:
        work = frame.iloc[:, matches]
        if len(matches) > 1:
            first = [_safe_close(v)
                     for v in work.iloc[:, 0]]
            for j in range(1, len(matches)):
                other = [_safe_close(v)
                         for v in work.iloc[:, j]]
                if other != first:
                    return None
        series = work.iloc[:, 0]
        if series.index.has_duplicates:
            series = series[~series.index.duplicated(keep="last")]
        if not series.index.is_monotonic_increasing:
            try:
                series = series.sort_index()
            except Exception:  # noqa: BLE001 — unsortable index
                return None
        return [_safe_close(v) for v in series]
    except Exception:  # noqa: BLE001 — degenerate, absent
        return None


def _last_bar_time(frame):
    """Last index stamp as an aware datetime, or None."""
    try:
        index = frame.index
        if len(index) == 0:
            return None
        stamp = index.max()
        if isinstance(stamp, pd.Timestamp):
            if stamp.tzinfo is None:
                stamp = stamp.tz_localize("UTC")
            return stamp.to_pydatetime()
    except Exception:  # noqa: BLE001 — no clock evidence
        return None
    return None


def ema_bias(frame: pd.DataFrame | None, period: int = EMA_PERIOD) -> int:
    """EMA bias of one frame: +1 close above EMA, -1 below, 0 flat /
    missing / too short.  Uses the frame's last CLOSED bar only —
    callers pass closed bars (the feed's ``_closed_only`` contract)."""
    period_num = finite_or(period, -1.0)
    if isinstance(period, (bool, str, bytes)) or period_num < 1 \
            or period_num != int(period_num) or frame is None:
        return 0
    period = int(period_num)
    closes = _close_series(frame)
    if closes is None:
        return 0
    # A corrupt bar is absent, never a poison pill: one NaN/inf/
    # non-positive close must not kill (or fabricate) the bias for
    # every later bar.  The last bar itself must be sound — a
    # corrupt last close is an absent read, not a direction.
    if not closes or closes[-1] <= 0:
        return 0
    valid = [v for v in closes if v > 0]
    if len(valid) < period:
        return 0
    ema = pd.Series(valid).ewm(
        span=period, adjust=False).mean().iloc[-1]
    last = closes[-1]
    if not math.isfinite(float(ema)):
        return 0
    if last > ema:
        return 1
    if last < ema:
        return -1
    return 0


def structure_bias(frame: pd.DataFrame | None) -> int:
    """Swing-structure bias of one frame via the existing
    ``evaluate_bias`` (last two confirmed swings).  Missing / short
    frame -> 0."""
    try:
        if frame is None or len(frame) == 0:
            return 0
        work = frame
        if work.index.has_duplicates:
            work = work[~work.index.duplicated(keep="last")]
        if not work.index.is_monotonic_increasing:
            work = work.sort_index()
        raw = evaluate_bias(work)
        if isinstance(raw, bool):
            return 0
        bias = finite_or(raw, 0.0)
        return int(bias) if bias in (1.0, 0.0, -1.0) else 0
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return 0


def compute_macrotrend(frames: dict | None) -> MacroTrendResult:
    """Alignment from a ``{tf: frame}`` mapping (closed bars only).

    Golden Swing = D1, W1, MN1 EMA biases all equal and nonzero
    (the owner's definition — structure does NOT change the flag,
    it is reported separately in ``structure_confirms``).
    """
    # Respelled keys ("d1", " w1 ") are the same mapping; dict
    # storage read directly, bypassing a lying subclass get().
    by_tf: dict = {}
    if isinstance(frames, dict):
        for key, value in list(dict.items(frames))[:16]:
            if isinstance(key, (str, bytes)):
                text = key.decode("utf-8", "replace") \
                    if isinstance(key, bytes) \
                    else str.__str__(key)
                canon = "".join(ch for ch in text.upper()
                                if ch.isalnum())
                if canon in MACRO_TFS and canon not in by_tf:
                    by_tf[canon] = value
    # TF coherence (intel9a): a stale MN1 (last bar years behind
    # D1) minted a Golden Swing on base.  A TF whose last bar
    # sits >62d behind the newest TF's is absent — MN1's honest
    # month-end lag is inside that bound.  Frames without
    # datetime indexes carry no clock evidence either way.
    stamps = {tf: _last_bar_time(by_tf.get(tf))
              for tf in MACRO_TFS}
    known = [t for t in stamps.values() if t is not None]
    if known:
        newest = max(known)
        for tf, stamp in stamps.items():
            if stamp is not None and \
                    (newest - stamp).days > 62:
                by_tf[tf] = None
    d1 = ema_bias(by_tf.get("D1"))
    w1 = ema_bias(by_tf.get("W1"))
    mn1 = ema_bias(by_tf.get("MN1"))
    d1_s = structure_bias(by_tf.get("D1"))
    w1_s = structure_bias(by_tf.get("W1"))
    mn1_s = structure_bias(by_tf.get("MN1"))

    conflict = d1 != 0 and w1 != 0 and d1 != w1
    if d1 != 0 and d1 == w1 == mn1:
        level, label, golden = (ALIGN_GOLDEN_SWING, "Golden_Swing", True)
    elif d1 != 0 and d1 == w1:
        level, label, golden = (ALIGN_D1_W1, "D1_W1", False)
    else:
        level, label, golden = (ALIGN_D1_ONLY, "D1_Only", False)
    confirms = (d1 != 0 and w1 != 0 and mn1 != 0
                and d1_s == d1 and w1_s == w1 and mn1_s == mn1)
    return MacroTrendResult(
        d1_ema=d1, w1_ema=w1, mn1_ema=mn1,
        d1_structure=d1_s, w1_structure=w1_s, mn1_structure=mn1_s,
        alignment_level=level, alignment_label=label,
        golden_swing=golden, conflict=conflict,
        structure_confirms=confirms)
