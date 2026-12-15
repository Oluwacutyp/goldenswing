"""Multi-timeframe structural engine — fractal, hierarchy-gated.

The SAME structural engine runs fractally on every preset: bias on the
slow clock, points of interest (POIs) on the middle clock, trigger on
the fast clock.  There is no voting and no score averaging.  A signal
fires only when every gate passes in order:

1. HTF bias != 0 (last closed swing structure: higher highs + higher
   lows = bull, lower highs + lower lows = bear, anything else = flat).
2. The trigger direction equals the bias (counter-trend triggers are
   vetoed, never averaged in).
3. The trigger bar closes AT the POI: inside the zone band, never
   above it for longs, never below it for shorts.  No chasing.
4. A structural event (BOS / MSCH / CHoCH) fires on the trigger TF:
   a close beyond the last opposing swing by >= 0.1x ATR, on a
   body-dominated bar closing in the break direction.  Bar size is
   quality on the event (``displacement_quality``), not a
   precondition for the break existing — a quiet grinding close
   past a level IS the event.  No indicator crossovers are ever
   triggers; ATR is context only.
5. The stop is the adverse structural invalidation plus a buffer.  It
   is never tightened to fit a risk budget.  If the stop is invalid,
   there is no signal.

The engine is PURE: no journal writes, no broker calls, no I/O.  The
coordinator wires journaling and execution around :func:`evaluate`.

$12 HONESTY (user-explicit, do not paper over)
--------------------------------------------
Paper and backtest runs use ``PAPER_START_BALANCE_12 = 12.0`` as the
starting balance, passed explicitly — the defaults of
``PaperExecutor`` and ``EngineContext`` are NOT changed (existing
tests depend on them).  At 1% risk the risk budget is $0.12 per trade.

A $12 account CANNOT execute most swing trades at the OANDA 1-unit
(1 oz) minimum: a $20 stop means 1-unit risk of $20.00, 167x the
$0.12 budget.  So results are reported in TWO ledgers, never mixed:

- fractional-unit R accounting — strategy quality (R-multiples, win
  rate, drawdown).  Fractional units are a measurement device, NOT a
  claim that OANDA would fill them.
- the ``oanda_1unit_feasible`` flag per trade — feasible iff the risk
  of ONE ounce (stop distance in dollars) fits inside the risk
  budget.  Feasible trades are reported as a separate subset.
  Margin is reported separately (``margin_50x``) and is NOT folded
  into the flag: OANDA leverage varies by jurisdiction, so a single
  margin rule would be a false universal.  At 50:1, 1 oz of gold at
  ~$4000 needs ~$80 margin — a further, separate blocker on $12.

Never present fractional-unit results as OANDA-executable.

PRESETS
-------
- SWING: D1 bias / H4 zones / H1 trigger, swing_n = 3. Hard veto: W1.
- INTRADAY: H4 bias / H1 zones / M15 trigger, swing_n = 3. Hard veto: D1.
- SCALP: H1 bias / M15 zones / M5 trigger, swing_n = 3.
  Hard veto: H4, second veto D1 (if data available).
- SCALP_M1: M5 bias / M5 zones / M1 trigger, swing_n = 5. Bias and
  zones share M5 at this scale; there is no slower clock worth
  gating on for an M1 trigger. Hard veto: H1.

HARD VETO (user-explicit, 2026-10-13)
--------------------------------------
Main bias TF = holding-period TF. The next higher TF has HARD VETO
power: if it STRONGLY disagrees with the main bias, there is no trade
— no averaging, no vote.  "Strong" is defined precisely in
:func:`check_hard_veto` (opposite 2-swing structure AND both swing
legs >= 0.25 x ATR14 on the veto TF).  Flat/ranging veto TF = no
veto.  Marginal opposite structure (tiny swing legs) = no veto.
A missing veto TF is fail-OPEN (no veto): a missing W1 must never
kill swing trades, it only means the veto could not be evaluated.
The veto definition is OUR construction, not a proven rule — it needs
out-of-sample + forward-paper validation before anyone claims it
helps.  See :func:`check_hard_veto`.

``swing_n`` values are STARTING HYPOTHESES, not proven thresholds:
N=5 on M1 (11-bar fractal) and N=3 on M5 (7-bar fractal) were chosen
so the fractal width scales with the noise of the clock.  They have
not been validated as optimal and must not be quoted as such.

CAUSALITY
---------
Every function reads CLOSED bars only.  ``find_swings`` returns only
confirmed swings (a swing at index ``i`` needs ``n`` bars after it).
``evaluate`` computes trigger-TF swings from ``bars[:-1]`` so the
trigger bar can never confirm its own reference swing.

CONTRACT — THREE SEPARATE CONCERNS, NEVER CONFUSED
--------------------------------------------------
1. ``evaluate_bias()`` = STRUCTURE direction, the ONLY bias that
   gates trades (hierarchy leg 1, ``d1_bias``): +1 iff the last two
   confirmed swings show higher high AND higher low; -1 iff lower
   high AND lower low; else 0 (flat/mixed — no trade).  A swing at
   index ``i`` needs ``swing_n`` bars AFTER it (default 3), so a D1
   bias flip is only recognised >= 3 daily closes after the extreme
   printed.  Price action alone cannot flip it.  ``d1_flat`` is a
   legitimate HOLD during choppy / transitioning regimes, NOT a feed
   error, NOT a bug — see ``live/hierarchy.py::D1BiasState`` /
   ``bias_hold_state`` for the pending-swing / bars-remaining /
   flip-requirement tracking, and ``log_hold_state`` (INFO, HOLD)
   vs ``log_feed_error`` (ERROR, FEED_ERROR).
2. ``live/macrotrend.py::compute_macrotrend()`` = SIZING ONLY:
   EMA200 bias per TF (D1/W1/MN1), Golden Swing (all equal nonzero)
   1.5x, D1_W1 1.25x, D1_Only 1.0x, D1/W1 conflict 0.5x.  It
   never gates, never blocks, never touches hierarchy legs.
3. DXY (``live/dxy.py``) = CONFLUENCE NUDGE ONLY: correlation <
   -0.8 -> +0.5, > -0.2 -> -0.5, else 0; unavailable -> 0.  It
   never gates.  A missing DXY feed degrades to 0, it is not a
   trade blocker and not a bias.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

# $12 starting balance for paper + backtest runs (user-explicit).
# Passed explicitly into new code/tests; the defaults of PaperExecutor
# and EngineContext are deliberately left untouched.
PAPER_START_BALANCE_12 = 12.0


# ------------------------------------------------------------------ config
@dataclass(frozen=True)
class TimeframeConfig:
    """One preset's clocks + gates.  Each preset OWNS its entry clock:
    the trigger TF is the only clock that can fire."""

    bias_tf: str
    zone_tf: str
    trigger_tf: str
    swing_n: int
    # displacement quality on the trigger bar (measured, never a
    # gate on a break's existence — see detect_bos_msch_choch)
    displacement_body_mult: float = 1.5  # body > 1.5x avg body (20 bars)
    atr_mult: float = 0.5                # body > 0.5x ATR14
    body_range_min: float = 0.6          # body / range >= 0.6
    breakout_atr: float = 0.1           # close beyond swing by >= 0.1x ATR
    # break-bar shape (confirmation.py: BREAK_BODY_WICK_MIN): the
    # body must dominate the wick, or the close is a wick, not a
    # break.  A shape filter, not a size filter — a small body with
    # a smaller wick passes.
    break_body_wick_min: float = 1.2    # body / wick >= 1.2
    # hard-veto clocks (next higher TF(s) than bias_tf).  None = no veto
    # on that level (e.g. custom configs, or the bias TF is the top).
    veto_tf: str | None = None
    veto_tf2: str | None = None


SWING = TimeframeConfig("D1", "H4", "H1", swing_n=3, veto_tf="W1")
INTRADAY = TimeframeConfig("H4", "H1", "M15", swing_n=3, veto_tf="D1")
SCALP = TimeframeConfig("H1", "M15", "M5", swing_n=3, veto_tf="H4",
                        veto_tf2="D1")
SCALP_M1 = TimeframeConfig("M5", "M5", "M1", swing_n=5, veto_tf="H1")

PRESETS: dict[str, TimeframeConfig] = {
    "swing": SWING,
    "intraday": INTRADAY,
    "scalp": SCALP,
    "scalp_m1": SCALP_M1,
}


def get_preset(name: str) -> TimeframeConfig:
    """Preset by name (``swing`` | ``intraday`` | ``scalp`` | ``scalp_m1``)."""
    try:
        return PRESETS[name.lower()]
    except KeyError:
        raise ValueError(
            f"unknown preset {name!r}; expected one of {sorted(PRESETS)}"
        ) from None


# ------------------------------------------------------------- indicators
def _ohlc_arrays(bars):
    """(open, high, low, close, valid) float arrays, or None.

    ``valid`` is the geometry mask: finite, positive, and
    high >= max(open, close) >= min(open, close) >= low.  A
    geometrically impossible bar (inverted, inf, close outside
    its own range) is absent data — geometry-blind reads turned
    one such bar into a giant ATR and a giant zone.  Bool/string
    columns are junk types, never coerced prices."""
    if not isinstance(bars, pd.DataFrame) or len(bars) == 0:
        return None
    cols = []
    for name in ("open", "high", "low", "close"):
        if name not in bars.columns \
                or bars.columns.duplicated().any():
            return None
        arr = np.asarray(bars[name])
        if arr.dtype.kind not in "fiu":
            return None
        cols.append(arr.astype(float))
    open_, high, low, close = cols
    valid = (np.isfinite(open_) & np.isfinite(high)
             & np.isfinite(low) & np.isfinite(close)
             & (open_ > 0) & (high > 0) & (low > 0) & (close > 0)
             & (high >= np.maximum(open_, close))
             & (low <= np.minimum(open_, close)))
    # Close-geometry only (high >= close >= low): the shape /
    # last-close reads judge the close against its range; the
    # strict mask above (open included) governs ATR.
    valid_close = (np.isfinite(high) & np.isfinite(low)
                   & np.isfinite(close) & (high > 0)
                   & (low > 0) & (close > 0)
                   & (high >= close) & (low <= close))
    return open_, high, low, close, valid, valid_close


def atr14(bars: pd.DataFrame, period: int = 14) -> float:
    """Wilder's ATR (textbook seeding) at the last bar.

    Canonical: ``goldenswing.live.atr.atr_series``.  Returns 0.0 when
    the frame is too short to measure.  ATR is CONTEXT only — it
    sizes gates and buffers, never triggers.  Corrupt bars are
    masked absent on BOTH paths: the short-frame mean-TR form
    previously read an inf/inverted bar straight into an
    inf/giant ATR (and a giant zone band downstream)."""
    if isinstance(period, bool) \
            or not isinstance(period, (int, np.integer)) \
            or period < 1:
        return 0.0
    got = _ohlc_arrays(bars)
    if got is None or len(bars) < 2:
        return 0.0
    _open, high, low, close, _strict, valid = got
    # ATR reads high/low/close only: mask on close-geometry
    # (inverted/inf/close-outside), the terms that can mint a
    # giant true range.  Open is not an ATR input.
    if not valid.all():
        high = np.where(valid, high, np.nan)
        low = np.where(valid, low, np.nan)
        close = np.where(valid, close, np.nan)
    if len(close) < period:
        prev_close = np.concatenate([[close[0]], close[:-1]])
        tr = np.maximum(high - low,
                        np.maximum(np.abs(high - prev_close),
                                   np.abs(low - prev_close)))
        # A true range needs this bar AND the previous close
        # geometrically sound; corrupt neighbours are absent.
        sound = valid & np.concatenate([[valid[0]], valid[:-1]])
        tr = tr[sound & np.isfinite(tr)]
        return float(np.mean(tr)) if len(tr) else 0.0
    from .atr import atr_series as _canonical_atr_series
    out = float(_canonical_atr_series(high, low, close, period)[-1])
    return out if np.isfinite(out) and out > 0 else 0.0


def _as_float(value, bars: pd.DataFrame | None = None) -> float:
    """Coerce an ATR argument: scalar, trailing Series/array, or None
    (None -> compute from ``bars``)."""
    if value is None:
        if bars is None:
            return 0.0
        return atr14(bars)
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (pd.Series, np.ndarray, list, tuple)):
        arr = np.asarray(value)
        if arr.size == 0 or arr.dtype.kind not in "fiu":
            return 0.0
        return float(arr.astype(float)[-1])
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


# ------------------------------------------------------------------ swings
def find_swings(high, low, n: int) -> tuple[list[tuple[int, float]],
                                            list[tuple[int, float]]]:
    """Confirmed fractal swings, as ``(position, price)`` pairs.

    Swing high at ``i``: ``high[i]`` strictly greater than every other
    bar in ``[i-n, i+n]``.  Swing low: strictly less.  Only CONFIRMED
    swings are returned — ``i`` ranges over ``[n, len-n)``, so a swing
    needs ``n`` bars after it.  The last ``n`` bars can never contain
    a swing: no lookahead, by construction.  Vectorised (rolling
    max/min on both sides); ties are never swings.
    """
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n < 1:
        raise ValueError(f"swing_n must be >= 1 (got {n})")
    h_raw, lo_raw = np.asarray(high), np.asarray(low)
    if h_raw.dtype.kind not in "fiu" \
            or lo_raw.dtype.kind not in "fiu":
        return [], []
    h = h_raw.astype(float)
    lo = lo_raw.astype(float)
    if h.ndim != 1 or lo.ndim != 1:
        return [], []
    m = len(h)
    if m != len(lo) or m < 2 * n + 1:
        return [], []

    def _levels(s: np.ndarray,
                want_high: bool) -> list[tuple[int, float]]:
        # Numpy window extremes (perf3): the same comparisons the
        # pandas rolling form made.  Centre i in [n, m-n) reads the
        # n bars either side; max/min/comparison are exact.
        win = np.lib.stride_tricks.sliding_window_view(s, n)
        extreme = win.max(axis=1) if want_high else win.min(axis=1)
        left = extreme[:m - 2 * n]        # bars i-n..i-1
        right = extreme[n + 1:]           # bars i+1..i+n
        centre = s[n:m - n]
        if want_high:
            mask = (centre > left) & (centre > right)
        else:
            mask = (centre < left) & (centre < right)
        # Degenerate bars mint nothing: the centre must be a real
        # positive price and every bar in the confirmation window
        # finite (a rolling agg skips NaN/inf neighbours, which
        # would otherwise confirm a swing on corrupt evidence).
        # Geometry: a bar whose high sits below its low is
        # corrupt on BOTH series — its "swing high" below its
        # own low minted a level nobody traded.
        finite = (np.isfinite(s) & (s > 0)
                  & np.isfinite(h) & np.isfinite(lo)
                  & (h >= lo)).astype(np.int64)
        prefix = np.concatenate(([0], np.cumsum(finite)))
        centres = np.arange(n, m - n)
        mask &= (prefix[centres + n + 1]
                 - prefix[centres - n]) == 2 * n + 1
        return [(int(i), float(s[i]))
                for i in centres[mask]]

    return _levels(h, True), _levels(lo, False)


# ------------------------------------------------------- structure events
def _last_bar_shape(bars: pd.DataFrame, atr_v: float) -> dict:
    """Body/shape measures of the last (closed) bar — measurement
    only, never a gate on its own.

    ``body_wick`` is inf when the bar is all body (no wick);
    ``body_mult`` is inf when the 20-bar average body is zero and
    this bar has a body, 0.0 when neither has one.
    """
    got = _ohlc_arrays(bars)
    if got is None or not got[5][-1]:
        return {"body": 0.0, "range": 0.0, "wick": 0.0,
                "body_wick": 0.0, "avg_body": 0.0, "body_mult": 0.0,
                "body_atr": 0.0, "body_range": 0.0}
    last = bars.iloc[-1]
    ohlc = [float(last[k]) for k in ("open", "high", "low", "close")]
    if not all(np.isfinite(v) and v > 0 for v in ohlc):
        # Corrupt bar: no shape, never body-dominated.
        return {"body": 0.0, "range": 0.0, "wick": 0.0,
                "body_wick": 0.0, "avg_body": 0.0, "body_mult": 0.0,
                "body_atr": 0.0, "body_range": 0.0}
    body = abs(float(last["close"]) - float(last["open"]))
    rng = float(last["high"]) - float(last["low"])
    wick = max(rng - body, 0.0)
    _o, _h, _l, _c, _strict, _valid = got
    bodies = np.abs(_c[:-1] - _o[:-1])
    bodies = bodies[_valid[:-1]][-20:]
    avg_body = float(np.mean(bodies)) if len(bodies) else 0.0
    if avg_body > 0:
        body_mult = body / avg_body
    elif body > 0:
        body_mult = float("inf")
    else:
        body_mult = 0.0
    return {
        "body": body,
        "range": rng,
        "wick": wick,
        "body_wick": body / wick if wick > 0 else float("inf"),
        "avg_body": avg_body,
        "body_mult": body_mult,
        "body_atr": body / atr_v if atr_v > 0 else 0.0,
        "body_range": body / rng if rng > 0 else 0.0,
    }


#: Fib retracement fractions Paul draws, 0 through the 1.2 extension.
FIB_FRACTIONS: tuple[float, ...] = (
    0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.2)
#: The OTE (optimal trade entry) band inside the retracement.
OTE_BAND: tuple[float, float] = (0.618, 0.786)


def swing_range(frame, swing_n: int = 3) -> tuple | None:
    """The last swing range: highest of the last two confirmed
    swing highs to lowest of the last two confirmed swing lows.
    None when either side has no confirmed swing."""
    try:
        highs, lows = find_swings(frame["high"], frame["low"], swing_n)
    except Exception:  # noqa: BLE001 — no confirmed swings
        # means no range, never an invented one
        return None
    if not highs or not lows:
        return None
    return (max(p for _, p in highs[-2:]),
            min(p for _, p in lows[-2:]))


def fib_levels_from_range(high: float, low: float) -> list:
    """Retracement levels for the swing range high -> low.

    0 sits at the swing high, 1.0 at the swing low, 1.2 extends
    past the low by 0.2 of the range — Paul's drawn fib, the same
    levels on every TF.  Returns [(fraction, price)] in fraction
    order.  A flat range yields [] (no levels to draw).
    """
    if high is None or low is None \
            or isinstance(high, bool) or isinstance(low, bool):
        return []
    try:
        high, low = float(high), float(low)
    except (TypeError, ValueError):
        return []
    if not (np.isfinite(high) and np.isfinite(low)) or low <= 0:
        return []
    rng = float(high) - float(low)
    if rng <= 0:
        return []
    return [(frac, round(float(high) - frac * rng, 3))
            for frac in FIB_FRACTIONS]


def displacement_quality(bars: pd.DataFrame, atr,
                         config: TimeframeConfig | None = None) -> dict:
    """Displacement measures of the last (closed) bar — QUALITY,
    not a gate.

    Returns ``{body_mult, body_atr, body_range, body_wick, strong}``.
    ``strong`` is the OLD displacement gate's verdict on the bar
    (body > ``displacement_body_mult`` x the 20-bar average body AND
    body > ``atr_mult`` x ATR14 AND body/range >= ``body_range_min``):
    it describes how violent the bar was.  A quiet grinding close
    past a level is a break with ``strong`` False; a violent bar is
    the same break with ``strong`` True.
    """
    cfg = config or TimeframeConfig("D1", "H4", "H1", swing_n=3)
    atr_v = _as_float(atr, bars)
    shape = _last_bar_shape(bars, atr_v)
    strong = (shape["body"] > cfg.displacement_body_mult * shape["avg_body"]
              and shape["body"] > cfg.atr_mult * atr_v
              and shape["body_range"] >= cfg.body_range_min)
    return {"body_mult": shape["body_mult"],
            "body_atr": shape["body_atr"],
            "body_range": shape["body_range"],
            "body_wick": shape["body_wick"],
            "strong": bool(strong)}


def preset_for_frame(frame: pd.DataFrame) -> TimeframeConfig:
    """Preset for a frame's own clock, from its bar spacing.

    M1 -> SCALP_M1, M5 -> SCALP, M15 -> INTRADAY, H1 and slower ->
    SWING.  Falls back to the legacy D1/H4/H1 default when the
    spacing is unmeasurable (no DatetimeIndex, too few bars).  The
    presets share the same break constants today, so this is about
    calling the detector on the frame's own clock, not about
    different numbers — but a caller that passes no config must not
    silently get a D1/H4/H1 preset for M5 bars.
    """
    legacy = TimeframeConfig("D1", "H4", "H1", swing_n=3)
    try:
        idx = frame.index
        if not isinstance(idx, pd.DatetimeIndex) or len(idx) < 2:
            return legacy
        diffs = idx.to_series().diff().dropna()
        if len(diffs) == 0:
            return legacy
        minutes = float(diffs.median().total_seconds()) / 60.0
    except (ValueError, TypeError, AttributeError):
        return legacy
    if minutes <= 3.0:
        return SCALP_M1
    if minutes <= 10.0:
        return SCALP
    if minutes <= 37.5:
        return INTRADAY
    return SWING


def _level(value) -> float | None:
    """A swing level: scalar -> itself; list of (idx, price) pairs or
    prices -> the LAST entry (most recent)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        last = value[-1]
        try:
            if isinstance(last, (list, tuple)):
                value = float(last[-1])
            else:
                value = float(last)
        except (TypeError, ValueError, IndexError):
            return None
    else:
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
    # A corrupt level is no level: inf/NaN/non-positive never
    # anchors a break (or an invalidation downstream).
    return value if np.isfinite(value) and value > 0 else None


def detect_bos_msch_choch(bars: pd.DataFrame, swing_high, swing_low, atr,
                          *, trend: int = 0,
                          minor_high=None, minor_low=None,
                          config: TimeframeConfig | None = None
                          ) -> str | None:
    """Structure event on the LAST (closed) bar of ``bars``.

    ``swing_high`` / ``swing_low`` are the reference (most recent)
    trigger-TF swing levels; ``minor_high`` / ``minor_low`` are the
    second-most-recent swings.  The event taxonomy:

    - BOS (break of structure): the close breaks BOTH the reference
      and the minor level on one side (past the more extreme of the
      two).  Bull when the prior trend is up, CHoCH when the prior
      trend is down or FLAT — a break with no prior trend is a first
      break establishing direction, not a continuation.  Mirrored
      for bears.  With no minor level supplied, breaking the
      reference level alone is a BOS/CHoCH.
    - MSCH (minor structure change): the close breaks the reference
      (most recent) swing but NOT the older minor level — the
      pullback configuration, where the recent swing sits inside the
      older one.  Breaking an OLDER level while still inside the
      most recent swing is mid-range chop, not an event: None.
    - A break EXISTS on the confirmation criteria
      (``live/confirmation.py``): the close clears the level by >=
      ``breakout_atr`` x ATR14, on a body-dominated bar
      (body/wick >= ``break_body_wick_min``), closing in the break
      direction.  Wick-only closes are never a break.  Bar SIZE is
      quality, not existence: the old displacement gate (body >
      1.5x the 20-bar average body, body > 0.5x ATR14, body/range
      >= 0.6) no longer decides whether a break exists — it lives
      in :func:`displacement_quality` as the event's ``strong``
      flag.  A quiet grinding close above the last lower high IS
      a CHoCH.

    Returns one of ``BOS_bull`` / ``BOS_bear`` / ``MSCH_bull`` /
    ``MSCH_bear`` / ``CHoCH_bull`` / ``CHoCH_bear`` / ``None``.
    """
    if len(bars) < 2:
        return None
    cfg = config or TimeframeConfig("D1", "H4", "H1", swing_n=3)
    last = bars.iloc[-1]
    rng = float(last["high"]) - float(last["low"])
    if rng <= 0:
        return None
    atr_v = _as_float(atr, bars)
    if not np.isfinite(atr_v) or atr_v <= 0:
        return None
    shape = _last_bar_shape(bars, atr_v)
    # Break-bar shape (confirmation.py): body-dominated, closing in
    # the break direction.  A doji (no body) or a wick-dominated
    # bar is not a break, however far its wick reached.
    if shape["body_wick"] < cfg.break_body_wick_min:
        return None
    close = float(last["close"])
    open_ = float(last["open"])
    body_dir = 1 if close > open_ else -1 if close < open_ else 0
    if body_dir == 0:
        return None

    ref_high = _level(swing_high)
    ref_low = _level(swing_low)
    min_high = _level(minor_high)
    min_low = _level(minor_low)
    if ref_high is None or ref_low is None or ref_high <= ref_low:
        return None
    buf = cfg.breakout_atr * atr_v

    # BOS / CHoCH: past the MORE EXTREME of reference + minor.
    # The label is the break against the prior trend: with the
    # trend it is a continuation (BOS); against it — or with no
    # trend at all (flat) — it is a first break (CHoCH).
    top = ref_high if min_high is None else max(ref_high, min_high)
    bottom = ref_low if min_low is None else min(ref_low, min_low)
    if close > top + buf and body_dir > 0:
        return "BOS_bull" if trend > 0 else "CHoCH_bull"
    if close < bottom - buf and body_dir < 0:
        return "BOS_bear" if trend < 0 else "CHoCH_bear"
    # MSCH: past the reference (most recent) swing only, while the
    # older minor level still holds — the pullback configuration.
    if min_high is not None and ref_high < close <= min_high + buf:
        # close cleared ref_high (strictly) but not the older level;
        # the +buf tolerance keeps a close that merely grazes the
        # older level from counting as a break of it.
        if close > ref_high + buf and body_dir > 0:
            return "MSCH_bull"
    if min_low is not None and min_low - buf <= close < ref_low:
        if close < ref_low - buf and body_dir < 0:
            return "MSCH_bear"
    return None


# ------------------------------------------------------------------- bias
# First breaks against the bias: a CHoCH / MSB event on the faster
# clock.  A CHoCH is the first break against the prior trend
# (confirmation.py: close beyond the last opposing swing by >= 0.1 x
# ATR, body-dominated, never wick-only); an MSB is a CHoCH that also
# cleared the older minor level (the structure_event upgrade).
# An MSCH — the close breaks the reference swing only, while the
# older minor level still holds — is the pullback configuration,
# NOT a reversal: it never flips this slow bias, or every pullback
# leg would turn the bias it is pulling back against and the
# pullback playbook (D1 -1 + H4 +1 into the D1-side POI) could never
# arm.  The fast M15 bias (patterns._FIRST_BREAK_KINDS) keeps MSCH;
# this slow read does not.  BOS is a continuation break and never
# qualifies.
_FIRST_BREAK_KINDS = ("CHoCH", "MSB")

#: Faster-clock bars scanned for a first break, and the minimum
#: faster bars the scan needs.  18 is the proven window from the
#: M15 fix (b53df43): 18 M5 bars under an M15 bias; here 18 H4 bars
#: under a D1 bias (3 days) and 18 H1 bars under an H4 bias (18
#: hours) — the same window in faster-clock bars.  35 is the minimum
#: frame the scan can evaluate as-of each bar.
_FIRST_BREAK_LOOKBACK = 18
_FIRST_BREAK_MIN_BARS = 35


def _latest_first_break(faster: pd.DataFrame, trend: int, *,
                        swing_n: int = 3,
                        lookback: int = _FIRST_BREAK_LOOKBACK
                        ) -> dict | None:
    """Latest first-break event on a faster clock, or None.

    Mirrors patterns._latest_first_break (the M15 fix, b53df43) but
    built on this module's own primitives — patterns imports this
    module, so the scan cannot call patterns.structure_event without
    a circular import.  Evaluates the structure event on each recent
    closed bar as-of that bar (no future candles leak), with
    ``trend`` as the prior trend the break is measured against.
    MSCH labelling does not read ``trend`` at all; the CHoCH-vs-BOS
    label does, and a break against the trend is a CHoCH precisely
    because the trend runs the other way — the label is the
    definition working, not a circle.  A CHoCH that also cleared the
    older minor level is reported as MSB (the structure_event
    upgrade).  Callers pass the RAW swing bias here and correct
    once; the corrected bias is never fed back into this scan.
    """
    if faster is None or len(faster) < _FIRST_BREAK_MIN_BARS:
        return None
    start = max(2 * swing_n + 5, len(faster) - lookback)
    latest = None
    for pos in range(start, len(faster)):
        prefix = faster.iloc[:pos + 1]
        try:
            highs, lows = find_swings(prefix["high"], prefix["low"],
                                      swing_n)
            if len(highs) < 2 or len(lows) < 2:
                continue
            ref_high, ref_low = highs[-1][1], lows[-1][1]
            min_high, min_low = highs[-2][1], lows[-2][1]
            atr = atr14(prefix)
            ev = detect_bos_msch_choch(
                prefix, ref_high, ref_low, atr, trend=trend,
                minor_high=min_high, minor_low=min_low,
                config=preset_for_frame(prefix))
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        if ev is None:
            continue
        kind = ev.split("_")[0]
        direction = 1 if ev.endswith("bull") else -1
        close = float(prefix["close"].iloc[-1])
        if kind == "CHoCH":
            # MSB: the CHoCH also cleared the older minor level
            # (the structure_event upgrade, same shape).  The
            # upgrade runs BEFORE the kind filter, so the filter
            # sees the final kind — an MSB is in the accepted set
            # explicitly, never smuggled in as a CHoCH.
            if direction == 1 and min_high is not None \
                    and close > min_high:
                kind = "MSB"
            if direction == -1 and min_low is not None \
                    and close < min_low:
                kind = "MSB"
        if kind not in _FIRST_BREAK_KINDS:
            continue  # MSCH is the pullback configuration: it never
            # flips the slow bias.  BOS is a continuation break:
            # never qualifies.
        latest = {"present": True, "kind": kind,
                  "direction": direction, "event_ts": faster.index[pos]}
    return latest


def evaluate_bias_detail(bias_bars: pd.DataFrame, *, swing_n: int = 3,
                         faster: pd.DataFrame | None = None,
                         faster_lookback: int = _FIRST_BREAK_LOOKBACK
                         ) -> dict:
    """HTF bias read with the overturn named (cf. patterns.trend_bias).

    The swing read alone lags by construction (it needs two confirmed
    swing pairs), so after a turn it keeps pointing the old way while
    the entry clock has already confirmed the new one.  When
    ``faster`` (closed bars from a faster clock, e.g. H4 under a D1
    bias) is given, the bias never reports a direction a confirmed
    faster break has already overturned: the latest CHoCH / MSB event
    in the recent faster window whose direction contradicts the swing
    bias flips the bias to that direction.  The flip happens on the
    FIRST break — a CHoCH is the first break against the prior trend
    (confirmation.py) and an MSB is a CHoCH that also cleared the
    older minor level; waiting for the MSB would arm into the move.
    An MSCH — the close breaks only the most recent swing while the
    older level holds — is the pullback configuration, not a
    reversal, and never flips this slow bias: the D1 bias is the
    slow structural anchor, and the fast M15 bias keeps MSCH in its
    own read (patterns._FIRST_BREAK_KINDS).  BOS never qualifies:
    it is a continuation break.  A flat (0) swing bias has no
    direction to overturn and stays 0.

    The scan is single-pass: events are evaluated with the RAW swing
    bias as the prior trend, then the bias is corrected once.  The
    corrected bias is never fed back into the scan, so the correction
    cannot oscillate.  ``base_bias`` is the swing read; ``overturn`` /
    ``overturn_kind`` name the flipping break (0 / None when the
    swing read stands).  ``base_detail`` is the swing read's detail,
    so a caller can name the overturn against the slow clock it read
    from.  Without ``faster`` the behaviour is exactly the old swing
    read.
    """
    if bias_bars is None:
        return {"bias": 0, "detail": "no bars",
                "base_bias": 0, "overturn": 0, "overturn_kind": None,
                "base_detail": "no bars"}
    try:
        highs, lows = find_swings(bias_bars["high"],
                                  bias_bars["low"], swing_n)
    except Exception:  # noqa: BLE001 — unreadable frame, no bias
        highs, lows = [], []
    if len(highs) < 2 or len(lows) < 2:
        return {"bias": 0, "detail": "fewer than 2 swings per side",
                "base_bias": 0, "overturn": 0, "overturn_kind": None,
                "base_detail": "fewer than 2 swings per side"}
    hh = highs[-1][1] > highs[-2][1]
    hl = lows[-1][1] > lows[-2][1]
    lh = highs[-1][1] < highs[-2][1]
    ll = lows[-1][1] < lows[-2][1]
    if hh and hl:
        base, detail = 1, "HH + HL"
    elif lh and ll:
        base, detail = -1, "LH + LL"
    else:
        return {"bias": 0, "detail": "mixed swings (range)",
                "base_bias": 0, "overturn": 0, "overturn_kind": None,
                "base_detail": "mixed swings (range)"}
    if faster is None:
        return {"bias": base, "detail": detail, "base_bias": base,
                "overturn": 0, "overturn_kind": None,
                "base_detail": detail}
    event = _latest_first_break(faster, base, swing_n=swing_n,
                                lookback=faster_lookback)
    if event is None or int(event["direction"]) != -base:
        return {"bias": base, "detail": detail, "base_bias": base,
                "overturn": 0, "overturn_kind": None,
                "base_detail": detail}
    direction = int(event["direction"])
    kind = str(event["kind"])
    return {"bias": direction,
            "detail": f"{kind} reversal overrides {detail}",
            "base_bias": base, "overturn": direction,
            "overturn_kind": kind, "base_detail": detail}


def evaluate_bias(bias_bars: pd.DataFrame, *, swing_n: int = 3,
                  faster: pd.DataFrame | None = None,
                  faster_lookback: int = _FIRST_BREAK_LOOKBACK) -> int:
    """HTF bias from the last closed swing structure: +1 bull (higher
    highs AND higher lows on the last two confirmed swings each side),
    -1 bear (lower highs AND lower lows), else 0 (flat/mixed — no
    trade).  Fewer than two swings on either side -> 0.

    With ``faster`` given, the bias turns on a confirmed first break
    on the faster clock instead of waiting for two confirmed swing
    pairs (survey finding 2.4 — the D1 bias was the same stale
    mechanism as the M15 bias; see :func:`evaluate_bias_detail`).
    Without ``faster`` the behaviour is exactly the old swing read.
    """
    return evaluate_bias_detail(
        bias_bars, swing_n=swing_n, faster=faster,
        faster_lookback=faster_lookback)["bias"]


# ------------------------------------------------------------- hard veto
# Fraction of veto-TF ATR14 that BOTH swing legs must exceed for an
# opposite veto-TF bias to count as STRONG disagreement.  0.25 is a
# construction, not a measured optimum: it filters marginal wiggles
# (swing levels differing by dust) while not demanding a full ATR per
# leg (fractal swing legs on a trending TF routinely move < 1 ATR).
VETO_STRONG_LEG_ATR = 0.25


def check_hard_veto(veto_bars: pd.DataFrame, main_bias: int, *,
                    swing_n: int = 3) -> dict:
    """Hard-veto verdict for ONE veto TF against the main bias.

    STRONG disagreement (the ONLY kind that vetoes) requires ALL of:

    1. Veto-TF bias (``evaluate_bias``: last two confirmed swings on
       each side) is the OPPOSITE sign of ``main_bias``.  Flat (0) is
       NOT disagreement — a ranging veto TF never vetoes.  Agreement
       obviously never vetoes.
    2. BOTH veto-TF swing legs clear ``VETO_STRONG_LEG_ATR`` x
       ATR14(veto TF): ``|last_high - prev_high|`` AND
       ``|last_low - prev_low|``.  A one-candle flicker or a
       dust-sized opposite wiggle fails this: the veto TF must show
       real trend structure opposite to the main bias, i.e.
       displacement + structure, not just one candle.

    Fewer than two confirmed swings on either side, ATR <= 0, or
    ``main_bias == 0`` -> not strong, no veto (``vetoed: False``).

    Returns ``{vetoed, veto_bias, strong, leg_high, leg_low, atr,
    threshold}``.  ``vetoed`` is True iff the veto TF strongly
    disagrees.  Pure function, closed bars only.
    """
    out = {"vetoed": False, "veto_bias": 0, "strong": False,
           "leg_high": 0.0, "leg_low": 0.0, "atr": 0.0,
           "threshold": 0.0}
    if main_bias == 0:
        return out
    if veto_bars is None or len(veto_bars) < 2 * swing_n + 5:
        return out
    veto_bias = evaluate_bias(veto_bars, swing_n=swing_n)
    out["veto_bias"] = int(veto_bias)
    if veto_bias == 0 or veto_bias == main_bias:
        return out
    # opposite bias: measure the swing legs.
    highs, lows = find_swings(veto_bars["high"], veto_bars["low"], swing_n)
    if len(highs) < 2 or len(lows) < 2:
        return out
    atr_v = atr14(veto_bars)
    out["atr"] = float(atr_v)
    if atr_v <= 0:
        return out
    leg_high = abs(highs[-1][1] - highs[-2][1])
    leg_low = abs(lows[-1][1] - lows[-2][1])
    out["leg_high"] = float(leg_high)
    out["leg_low"] = float(leg_low)
    threshold = VETO_STRONG_LEG_ATR * atr_v
    out["threshold"] = float(threshold)
    strong = leg_high >= threshold and leg_low >= threshold
    out["strong"] = bool(strong)
    out["vetoed"] = bool(strong)
    return out


def check_vetoes(multitf_bars: dict[str, pd.DataFrame],
                 preset: TimeframeConfig, main_bias: int) -> dict:
    """Check every configured veto TF (``veto_tf``, then ``veto_tf2``).

    A veto TF absent from ``multitf_bars`` (or too short) is
    fail-OPEN: recorded as ``available: False`` and skipped, never a
    veto.  Either veto TF strongly disagreeing vetoes the trade.

    Returns ``{vetoed, veto_tf, veto_bias, vetoes: {tf: verdict}}``.
    """
    verdicts: dict[str, dict] = {}
    vetoed = False
    veto_tf_hit: str | None = None
    veto_bias_hit = 0
    for tf in (preset.veto_tf, preset.veto_tf2):
        if not tf:
            continue
        bars = multitf_bars.get(tf)
        if bars is None or len(bars) < 2 * preset.swing_n + 5:
            verdicts[tf] = {"vetoed": False, "veto_bias": 0,
                            "strong": False, "available": False}
            continue
        v = check_hard_veto(bars, main_bias, swing_n=preset.swing_n)
        v["available"] = True
        v["veto_tf"] = tf
        verdicts[tf] = v
        if v["vetoed"] and not vetoed:
            vetoed = True
            veto_tf_hit = tf
            veto_bias_hit = int(v["veto_bias"])
    return {"vetoed": vetoed, "veto_tf": veto_tf_hit,
            "veto_bias": veto_bias_hit, "vetoes": verdicts}


# ------------------------------------------------------------------ zones
def _zone(kind: str, level: float, index: int, atr: float) -> dict | None:
    if isinstance(level, bool) or isinstance(atr, bool):
        return None
    try:
        level, atr = float(level), float(atr)
    except (TypeError, ValueError):
        return None
    half = 0.5 * atr
    top, bottom = level + half, level - half
    if not (np.isfinite(level) and level > 0
            and np.isfinite(atr) and atr > 0
            and np.isfinite(top) and np.isfinite(bottom)
            and bottom > 0):
        return None
    return {"kind": kind, "level": level,
            "top": top, "bottom": bottom,
            "index": int(index)}


def zones_by_side(zone_bars: pd.DataFrame, *,
                  swing_n: int = 3) -> dict:
    """POI zones from the most recent confirmed zone-TF swings.

    Support = most recent swing low, resistance = most recent swing
    high.  Each zone is a band of half-width 0.5 x ATR14(zone TF)
    around its swing level.  ``nearest`` is whichever zone sits
    closest to the last close.  Returns None entries when a side has
    no confirmed swing (or ATR is unmeasurable).
    """
    atr = atr14(zone_bars)
    try:
        highs, lows = find_swings(zone_bars["high"],
                                  zone_bars["low"], swing_n)
    except Exception:  # noqa: BLE001 — unreadable frame, no zones
        return {"support": None, "resistance": None, "nearest": None}
    support = _zone("support", lows[-1][1], lows[-1][0], atr) \
        if lows and atr > 0 else None
    resistance = _zone("resistance", highs[-1][1], highs[-1][0], atr) \
        if highs and atr > 0 else None
    nearest = None
    got = _ohlc_arrays(zone_bars)
    last_close = float(got[3][-1]) if got is not None \
        and got[5][-1] else float("nan")
    if support is not None and resistance is not None \
            and np.isfinite(last_close):
        nearest = support if abs(support["level"] - last_close) <= \
            abs(resistance["level"] - last_close) else resistance
    elif support is not None and resistance is None:
        nearest = support
    elif resistance is not None and support is None:
        nearest = resistance
    return {"support": support, "resistance": resistance, "nearest": nearest}


def poi_for_direction(zone_bars: pd.DataFrame, direction: int, *,
                      swing_n: int = 3) -> dict | None:
    """Freshest TRADEABLE-side POI band for a direction, or None.

    ``zones_by_side`` returns the most recent swing per side with no
    check of where it sits relative to price: a stale or
    broken-through swing stays "the resistance" forever (live
    2026-10-20: the most recent confirmed H4 swing high sat at
    4073.2 with price at 4140, so the short arm paired the H1 ref
    against a band UNDER the market and containment could never
    pass).  This selector walks the confirmed swings on the
    direction's side from most recent backwards and picks the
    first band on the tradeable side of the last close: for shorts
    (``direction < 0``) the freshest resistance whose level is
    at/above the last close (overhead supply); for longs the
    freshest support whose level is at/below it.  When the most
    recent swing is already on the tradeable side this is exactly
    the ``zones_by_side`` pick — the side check only skips swings
    price has already left behind.  Bands are built exactly as
    :func:`zones_by_side` builds them (+/- 0.5 x ATR14 around the
    swing level).

    Returns None when no correct-side POI exists (price beyond
    every confirmed swing on that side) — callers must NOT fall
    back to a wrong-side band; a wrong-side anchor is how the live
    gate died.
    """
    if direction == 0:
        return None
    atr = atr14(zone_bars)
    got = _ohlc_arrays(zone_bars)
    if atr <= 0 or got is None or not got[5][-1]:
        return None
    highs, lows = find_swings(zone_bars["high"], zone_bars["low"],
                              swing_n)
    last_close = float(got[3][-1])
    if direction < 0:
        for idx, level in reversed(highs):
            if float(level) >= last_close:
                return _zone("resistance", float(level), int(idx),
                             atr)
        return None
    for idx, level in reversed(lows):
        if float(level) <= last_close:
            return _zone("support", float(level), int(idx), atr)
    return None


def evaluate_zones(zone_bars: pd.DataFrame, *,
                   swing_n: int = 3) -> dict | None:
    """Nearest POI zone (swing high/low band) on the zone TF, or None."""
    return zones_by_side(zone_bars, swing_n=swing_n)["nearest"]


# --------------------------------------------------------------- evaluate
def _no_signal(reason: str, **extra) -> dict:
    out = {"signal": False, "direction": 0, "bias": 0, "zone": None,
           "trigger": None, "entry": None, "stop": None, "target": None,
           "risk": None, "reason": reason, "atr_trigger": None,
           "zone_atr": None}
    out.update(extra)
    return out


def _evaluate(multitf_bars: dict[str, pd.DataFrame],
              preset: TimeframeConfig, *,
              enable_veto: bool = True) -> dict:
    """Hierarchy-gated signal at the last closed trigger bar.

    ``multitf_bars`` maps TF name -> DataFrame of CLOSED bars
    (``open``/``high``/``low``/``close``).  Veto TFs (``preset.veto_tf``
    / ``preset.veto_tf2``) are OPTIONAL in the dict: absent = veto
    unavailable = fail-open, never a block.  Pass
    ``enable_veto=False`` for before/after comparisons (the veto is
    skipped entirely).  Returns a dict with ``signal`` (bool),
    ``direction`` (+1/-1/0), ``bias``, ``zone`` (the POI band),
    ``trigger`` (event name), ``entry`` (trigger-bar close), ``stop``
    (adverse structural invalidation + buffer), ``target`` (nearest
    opposing zone-TF pool, 2R floor), ``risk``, ``reason`` ("" on
    success, the failed gate otherwise), and ``veto`` (the
    :func:`check_vetoes` verdict).
    """
    for tf in (preset.bias_tf, preset.zone_tf, preset.trigger_tf):
        if tf not in multitf_bars:
            return _no_signal(f"missing_tf:{tf}")
    bias_bars = multitf_bars[preset.bias_tf]
    zone_bars = multitf_bars[preset.zone_tf]
    trig = multitf_bars[preset.trigger_tf]
    if len(trig) < max(30, 2 * preset.swing_n + 5):
        return _no_signal("insufficient_trigger_bars")
    if len(bias_bars) < 2 * preset.swing_n + 5:
        return _no_signal("insufficient_bias_bars")
    if len(zone_bars) < 2 * preset.swing_n + 5:
        return _no_signal("insufficient_zone_bars")

    # The bias read itself turns on a confirmed first break on the
    # middle clock (survey finding 2.4): the zone TF is the faster
    # clock directly under the bias TF in every preset, so the
    # engine's bias is the corrected read, not the stale swing read
    # — otherwise a corrected verdict bias would be vetoed here as
    # trigger_against_bias.  SCALP_M1 has no middle clock (zone_tf
    # == bias_tf == M5): no faster frame exists and the plain swing
    # read stands.  The veto read (check_hard_veto) keeps the plain
    # two-swing read by design: a veto requires confirmed structure
    # on the veto TF, and a first break there must not veto by itself.
    faster = zone_bars if preset.zone_tf != preset.bias_tf else None
    bias = evaluate_bias(bias_bars, swing_n=preset.swing_n,
                         faster=faster)
    if bias == 0:
        return _no_signal("bias_flat", bias=0)

    # HARD VETO: next-higher TF strongly disagreeing with the main
    # bias kills the trade outright.  Flat / agreeing / weak-opposite
    # veto TFs pass through.  Missing veto TF = fail-open.
    veto = {"vetoed": False, "veto_tf": None, "veto_bias": 0,
            "vetoes": {}}
    if enable_veto and (preset.veto_tf or preset.veto_tf2):
        veto = check_vetoes(multitf_bars, preset, bias)
        if veto["vetoed"]:
            return _no_signal("hard_veto", bias=bias, veto=veto,
                              veto_tf=veto["veto_tf"],
                              veto_bias=veto["veto_bias"])

    zone_highs, zone_lows = find_swings(
        zone_bars["high"], zone_bars["low"], preset.swing_n)
    zone_atr = atr14(zone_bars)
    # Tradeable-side POI (poi_for_direction): the most recent
    # swing can sit on the wrong side of price after a trend
    # leg, and pairing against that stale band makes the
    # entry-in-band gate unpassable — the live gate death the
    # selector was built for.  Never fall back to wrong-side.
    poi = poi_for_direction(zone_bars, bias,
                            swing_n=preset.swing_n)
    if poi is None:
        return _no_signal("no_poi", bias=bias, zone_atr=zone_atr)

    # entry AT the POI: inside the band, never beyond it.
    entry = float(trig["close"].iloc[-1])
    if bias == 1:
        if entry > poi["top"]:
            return _no_signal("entry_above_poi", bias=bias, zone=poi,
                              zone_atr=zone_atr)
        if entry < poi["bottom"]:
            return _no_signal("entry_below_poi", bias=bias, zone=poi,
                              zone_atr=zone_atr)
    else:
        if entry < poi["bottom"]:
            return _no_signal("entry_below_poi", bias=bias, zone=poi,
                              zone_atr=zone_atr)
        if entry > poi["top"]:
            return _no_signal("entry_above_poi", bias=bias, zone=poi,
                              zone_atr=zone_atr)

    # trigger event on the trigger TF; swings from bars[:-1] so the
    # trigger bar can never confirm its own reference swing.
    atr_t = atr14(trig)
    trig_highs, trig_lows = find_swings(
        trig["high"].to_numpy()[:-1], trig["low"].to_numpy()[:-1],
        preset.swing_n)
    if not trig_highs or not trig_lows:
        return _no_signal("no_trigger_swings", bias=bias, zone=poi,
                          entry=entry, zone_atr=zone_atr,
                          atr_trigger=atr_t)
    ref_high = trig_highs[-1][1]
    minor_high = trig_highs[-2][1] if len(trig_highs) >= 2 else None
    ref_low = trig_lows[-1][1]
    minor_low = trig_lows[-2][1] if len(trig_lows) >= 2 else None
    event = detect_bos_msch_choch(
        trig, ref_high, ref_low, atr_t, trend=bias,
        minor_high=minor_high, minor_low=minor_low, config=preset)
    if event is None:
        return _no_signal("no_trigger", bias=bias, zone=poi, entry=entry,
                          zone_atr=zone_atr, atr_trigger=atr_t)
    direction = 1 if event.endswith("bull") else -1
    if direction != bias:
        return _no_signal("trigger_against_bias", bias=bias, zone=poi,
                          trigger=event, entry=entry,
                          zone_atr=zone_atr, atr_trigger=atr_t)

    # stop = adverse structural invalidation + buffer.  Never tightened.
    buf = preset.breakout_atr * atr_t
    if direction == 1:
        stop = ref_low - buf
        if not stop < entry:
            return _no_signal("stop_invalid", bias=bias, zone=poi,
                              trigger=event, entry=entry,
                              zone_atr=zone_atr, atr_trigger=atr_t)
    else:
        stop = ref_high + buf
        if not stop > entry:
            return _no_signal("stop_invalid", bias=bias, zone=poi,
                              trigger=event, entry=entry,
                              zone_atr=zone_atr, atr_trigger=atr_t)
    risk = abs(entry - stop)

    # target: nearest opposing zone-TF pool beyond entry, 2R floor
    # (same rule as the backtest harness).
    if direction == 1:
        cands = [p for _, p in zone_highs if p > entry]
    else:
        cands = [p for _, p in zone_lows if p < entry]
    target = entry + direction * 2.0 * risk
    if cands:
        nearest = min(cands, key=lambda p: abs(p - entry))
        if abs(nearest - entry) >= 2.0 * risk:
            target = nearest

    return {"signal": True, "direction": direction, "bias": bias,
            "zone": poi, "trigger": event, "entry": entry,
            "stop": float(stop), "target": float(target), "risk": risk,
            "reason": "", "atr_trigger": atr_t, "zone_atr": zone_atr,
            "veto": veto}


def evaluate(multitf_bars: dict[str, pd.DataFrame],
             preset: TimeframeConfig, *,
             enable_veto: bool = True, asof=None) -> dict:
    """Hierarchy-gated signal at the last closed trigger bar.

    Same gates as :func:`_evaluate` — the session mapping never
    changes a gate, a bias, or a direction.  When ``asof`` (a
    timestamp for the trigger bar) is given, the DST-aware session ->
    timeframe mapping (``reader/session_timeframes.py``) is attached
    as ``result["session"]``: which TF set is live, which entry clock
    the session selects, which killzone (if any) is live.  Annotation
    only — a signal that fires without ``asof`` is identical to one
    with it, apart from the added ``"session"`` key.
    """
    result = _evaluate(multitf_bars, preset, enable_veto=enable_veto)
    if asof is not None:
        from ..reader.session_timeframes import compose
        result["session"] = compose(asof)
    return result
