"""Owner-shape candidate producer (REGISTERED 2026-12-12).

Hardens the adoptable shape from the owner-method lane
(2026-12-12, ``gs-owner-method-verify/LANE_RECORD.md``) into a
desk-ready playbook candidate producer, registered into the
live desk 2026-12-12 on the owner order (nothing for
decorations); desk-native M15 route in the runner.

The shape, exactly as measured (definitions pre-declared in
``owner_method.py``; nothing here redefines them):

- Direction: SMA200 + SMA50 all-align on H4, H1 and M15
  (close vs SMA200 and SMA50 vs SMA200 agree, same side on all
  three clocks; HTF reads are last-CLOSED bars only).
- Triggers (M15): break-and-retest and breaker block only.
  FVG / iFVG / fib continuation were measured and rejected in
  the lane; they are not produced here.
- Confirmation candle on M15 (engulfing / pin / inside-bar
  break, trigger bar or prior 2) — the measured gate.  The
  owner's rule names 5/15min; the M5 confirmation read is
  computed and carried as evidence on every candidate, and
  ``confirmation_tf="M5_or_M15"`` is available as a named
  variant, but it is NOT the default gate: measured on the
  export it dilutes the shape (non-overlap +0.029R vs +0.091R
  for the M15 gate — see ``scripts/owner_shape_replay.py``).
- Entry only after M5 market structure: an M5 BOS (close
  through the last confirmed M5 fractal swing) in the trade
  direction within the trigger M15 bar or the prior 3 M15 bars
  (12 M5 bars), no opposite BOS after it.  Entry at the M15
  trigger-bar close (confirmed-close only, non-repaint: every
  input is known at that close).
- Exit machinery as measured: stop beyond the zone/retest
  extreme + 0.10 ATR, single 1.5R target, 96-M15-bar timeout,
  same-bar stop-first, spread charged in R (a parameter —
  $0.24 is the gold replay value, not a constant of the
  method).  One active trade at a time (the non-overlap shape
  the lane measured as the honest live form).

Symbol-agnostic: no XAUUSD/pip/price-scale hardcoding; distances
are ATR multiples or R.  Measured on gold (the only export that
exists); the pairs version needs FX bars per symbol — named in
the lane record, never faked from gold.

Honesty note on the headline number: the lane's +0.102R / PF
1.19 non-overlap cell is all-align over ALL trigger kinds with
no confirmation/structure filter (n=520).  This producer's exact
shape measures +0.091R / PF 1.16 non-overlap (n=134) on the same
export.  The replay script reproduces both cells so the two are
never conflated.

Geometry floor: candidates carry the floor legs (invalidation
and target distance in ATR units) computed at production; the
desk's geometry floor (``execution/geometry_floor.py``: inv
>= 0.30x ATR admission, target >= 1.00x ATR; producer legs
stay at the stricter 0.50x selection) remains the refusing
authority at decision time, as for ``fvg_edge_m15`` /
``macd_momentum``.  The constants below mirror that module and
are pinned equal to it by test, so the legs a candidate carries
can never silently drift from the floor that judges it.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import atr_series
from .base import Candidate, EngineContext, Playbook, sound_ohlc_frame, sound_spread
from .macd_momentum import _ema
from .owner_method import (
    Trigger,
    direction_series,
    simulate,
    sma,
)

#: Sleeve base score — documented placeholder ranking the sleeve,
#: NOT a measured quality score (the fvg_edge_m15 convention).
#: The evidence block carries the facts; the desk's asymmetry
#: score is the decision score.  No composite is invented here:
#: the MACD lane's composite ranked quality inverted.
SLEEVE_BASE_SCORE = 60.0

#: Geometry-floor mirrors (execution/geometry_floor.py), pinned
#: by test.  Legs are computed here; refusal stays with the desk.
FLOOR_MIN_INVALIDATION_ATR = 0.50
FLOOR_MIN_TARGET_ATR = 1.00

TRIGGER_KINDS = ("break_retest", "breaker")
DIRECTION_MODES = ("sma_all_align", "ema200_h1_m15")
CONFIRMATION_MODES = ("M15", "M5_or_M15")
_DUR_MIN = {"M5": 5, "M15": 15, "H1": 60, "H4": 240}
_TIMEOUT_BARS = 96


def _times(df: pd.DataFrame) -> pd.DatetimeIndex:
    """Bar-open timestamps from a DatetimeIndex or a time column."""
    if isinstance(df.index, pd.DatetimeIndex):
        return df.index
    return pd.DatetimeIndex(pd.to_datetime(df["time"], utc=True))


def _asof_direction(htf: pd.DataFrame, tf: str,
                    m15_times: pd.DatetimeIndex) -> np.ndarray:
    """Direction of the last HTF bar CLOSED by each M15 bar end.

    Confirmed-close only: an H4/H1 bar still forming at the M15
    trigger close never votes."""
    dirs = direction_series(htf)
    end = (_times(htf)
           + pd.Timedelta(minutes=_DUR_MIN[tf])).to_numpy()
    q = (m15_times + pd.Timedelta(minutes=15)).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.zeros(len(m15_times), dtype=int)
    ok = idx >= 0
    out[ok] = dirs[idx[ok]]
    return out


def _ema200_side_asof(df: pd.DataFrame, tf: str,
                      m15_times: pd.DatetimeIndex) -> np.ndarray:
    """Side of EMA200 (+1/-1/0) of the last bar of ``df`` CLOSED
    by each M15 bar end — the owner's gold direction read
    (H1+M15 above EMA200), confirmed-close only.  EMA is the
    Pine-seeded ruler from macd_momentum, the measured pipeline
    of scripts/owner_method_variants.py."""
    close = df["close"].to_numpy(float)
    ema = _ema(close, 200)
    side = np.where(np.isfinite(ema) & (close > ema), 1,
                    np.where(np.isfinite(ema) & (close < ema),
                             -1, 0))
    end = (_times(df)
           + pd.Timedelta(minutes=_DUR_MIN[tf])).to_numpy()
    q = (m15_times + pd.Timedelta(minutes=15)).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.zeros(len(m15_times), dtype=int)
    ok = idx >= 0
    out[ok] = side[idx[ok]]
    return out


def _prep_tf(df: pd.DataFrame) -> dict:
    """Per-clock arrays computed once per scan (direction votes,
    SMA values, bar-open times) — evidence reads never recompute
    whole-frame series per candidate."""
    close = df["close"].to_numpy(float)
    return {"times": _times(df), "close": close,
            "sma50": sma(close, 50), "sma200": sma(close, 200),
            "dirs": direction_series(df)}


def _direction_facts(prep: dict, tf: str,
                     m15_times: pd.DatetimeIndex,
                     i: int) -> dict:
    """The as-of direction read for one clock at M15 bar ``i``:
    the vote plus the SMA values behind it (evidence, not prose).
    HTF reads are the last bar CLOSED by the M15 bar end."""
    if tf == "M15":
        k = i
    else:
        end = prep["times"] + pd.Timedelta(minutes=_DUR_MIN[tf])
        q = m15_times[i] + pd.Timedelta(minutes=15)
        k = int(end.searchsorted(q, side="right") - 1)
    if k < 0 or k >= len(prep["close"]):
        return {"tf": tf, "direction": 0, "bar_index": None,
                "close": None, "sma50": None, "sma200": None}
    s50, s200 = prep["sma50"][k], prep["sma200"][k]
    return {
        "tf": tf, "direction": int(prep["dirs"][k]),
        "bar_index": int(k),
        "close": round(float(prep["close"][k]), 6),
        "sma50": round(float(s50), 6) if np.isfinite(s50) else None,
        "sma200": (round(float(s200), 6)
                   if np.isfinite(s200) else None),
    }


def _swings_fast(high: np.ndarray, low: np.ndarray, w: int = 2):
    """Vectorized ``owner_method.swings`` — identical fractal
    definition and ordering (high before low at the same bar),
    pinned equal by test.  The loop version over 100k M5 bars is
    the scan's hot spot on every M15 close."""
    n = len(high)
    if n < 2 * w + 1:
        return []
    hw = np.lib.stride_tricks.sliding_window_view(high, 2 * w + 1)
    lw = np.lib.stride_tricks.sliding_window_view(low, 2 * w + 1)
    idx = np.arange(w, n - w)
    hc, lc = high[idx], low[idx]
    is_hi = (hc == hw.max(axis=1)) & (hc[:, None] > hw[:, :w]).all(axis=1) \
        & (hc[:, None] >= hw[:, w + 1:]).all(axis=1)
    is_lo = (lc == lw.min(axis=1)) & (lc[:, None] < lw[:, :w]).all(axis=1) \
        & (lc[:, None] <= lw[:, w + 1:]).all(axis=1)
    out = []
    for pos in np.where(is_hi | is_lo)[0]:
        i = int(idx[pos])
        if is_hi[pos]:
            out.append((i, float(high[i]), 1))
        if is_lo[pos]:
            out.append((i, float(low[i]), -1))
    return out


def _bos_events_fast(df: pd.DataFrame):
    """``owner_method.bos_events`` on the fast swing scan —
    identical events, pinned equal by test."""
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    sw = _swings_fast(h, lo)
    events, last_hi, last_lo = [], None, None
    si = 0
    for i in range(len(df)):
        while si < len(sw) and sw[si][0] + 2 <= i:
            _idx, price, kind = sw[si]
            if kind > 0:
                last_hi = price
            else:
                last_lo = price
            si += 1
        if last_hi is not None and c[i] > last_hi:
            events.append((i, 1))
            last_hi = None
        if last_lo is not None and c[i] < last_lo:
            events.append((i, -1))
            last_lo = None
    return events


def _confirmation(o, h, lo, c, i: int, direction: int):
    """Array form of ``owner_method.confirmation_candle`` —
    identical engulfing/pin/inside-break definitions over bars
    [i-2, i], pinned equal by test (the df form reconverts whole
    columns per call, untenable inside a scan)."""
    for j in range(max(1, i - 2), i + 1):
        body = abs(c[j] - o[j])
        rng = max(h[j] - lo[j], 1e-12)
        if direction > 0:
            if c[j] > o[j] and c[j - 1] < o[j - 1] and \
                    c[j] >= o[j - 1] and o[j] <= c[j - 1]:
                return "engulfing"
            if (min(o[j], c[j]) - lo[j]) >= 2 * max(body, 1e-12) \
                    and (c[j] - lo[j]) / rng >= 0.5 and c[j] > o[j]:
                return "pin"
            if j >= 2 and h[j - 1] <= h[j - 2] and \
                    lo[j - 1] >= lo[j - 2] and c[j] > h[j - 1]:
                return "inside_break"
        else:
            if c[j] < o[j] and c[j - 1] > o[j - 1] and \
                    c[j] <= o[j - 1] and o[j] >= c[j - 1]:
                return "engulfing"
            if (h[j] - max(o[j], c[j])) >= 2 * max(body, 1e-12) \
                    and (h[j] - c[j]) / rng >= 0.5 and c[j] < o[j]:
                return "pin"
            if j >= 2 and h[j - 1] <= h[j - 2] and \
                    lo[j - 1] >= lo[j - 2] and c[j] < lo[j - 1]:
                return "inside_break"
    return None


def gen_shape_triggers(m15: pd.DataFrame) -> list[Trigger]:
    """Break-and-retest + breaker triggers on M15, byte-for-byte
    the lane replay's generation for these two kinds (same swing
    windows, touch tolerances, stop construction, 1.5R target,
    dedupe).  One deliberate difference: the lane's breaker scan
    stopped 45 bars before the export end (a batch artifact);
    the producer scans to the frame end with bounded inner
    windows so a fresh live breaker is never invisible for its
    first 45 bars.  Every trigger is causal at its bar close."""
    h = m15["high"].to_numpy(float)
    lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float)
    o = m15["open"].to_numpy(float)
    atr = atr_series(h, lo, c)
    trig: list[Trigger] = []

    def add(kind, i, d, stop, target, zone=(0.0, 0.0)):
        if i < 210 or not np.isfinite(atr[i]) or atr[i] <= 0:
            return
        if abs(c[i] - stop) < 0.2 * atr[i]:
            return
        trig.append(Trigger(kind, i, d, float(c[i]), float(stop),
                            float(target), zone))

    # --- break and retest (20-bar swing level) ---
    for (si, lvl, kind) in _swings_fast(h, lo):
        d = kind  # break of swing high = long
        for j in range(si + 3, min(len(c), si + 40)):
            broke = c[j] > lvl if d > 0 else c[j] < lvl
            if not broke:
                continue
            for k in range(j + 1, min(len(c), j + 11)):
                touched = lo[k] <= lvl + 0.05 * atr[k] if d > 0 \
                    else h[k] >= lvl - 0.05 * atr[k]
                back = c[k] > lvl if d > 0 else c[k] < lvl
                if touched and back:
                    stop = (min(lo[j:k + 1]) - 0.1 * atr[k]) \
                        if d > 0 else \
                        (max(h[j:k + 1]) + 0.1 * atr[k])
                    risk = abs(c[k] - stop)
                    add("break_retest", k, d, stop,
                        c[k] + d * 1.5 * risk, (lvl, lvl))
                    break
            break

    # --- breaker block: OB failed, retest flipped ---
    for i in range(210, len(c)):
        if not np.isfinite(atr[i]):
            continue
        if abs(c[i] - o[i]) < 1.5 * atr[i]:
            continue
        d = 1 if c[i] > o[i] else -1
        # OB = last opposite candle within prior 3 bars
        ob = None
        for j in range(i - 1, i - 4, -1):
            if (c[j] < o[j]) == (d > 0):
                ob = j
                break
        if ob is None:
            continue
        zlo, zhi = float(lo[ob]), float(h[ob])
        failed = None
        for k in range(i + 1, min(len(c), i + 41)):
            if (c[k] < zlo) if d > 0 else (c[k] > zhi):
                failed = k
                break
        if failed is None:
            continue
        nd = -d
        for k in range(failed + 1, min(len(c), failed + 21)):
            inside = lo[k] <= zhi and h[k] >= zlo
            back = c[k] < zhi if nd < 0 else c[k] > zlo
            if inside and back:
                stop = (zhi + 0.1 * atr[k]) if nd < 0 else \
                    (zlo - 0.1 * atr[k])
                risk = abs(c[k] - stop)
                add("breaker", k, nd, stop,
                    c[k] + nd * 1.5 * risk, (zlo, zhi))
                break

    # dedupe same kind/bar/dir, generation order preserved
    # (break_retest before breaker at the same bar, as measured)
    seen, out = set(), []
    for t in sorted(trig, key=lambda x: x.index):
        key = (t.kind, t.index, t.direction)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def _bos_by_m15(m5: pd.DataFrame,
                m15_times: pd.DatetimeIndex) -> dict[int, list[dict]]:
    """M5 BOS events bucketed to the M15 bar whose close first
    knows them (M5 bar end <= M15 bar end)."""
    m5_end = (_times(m5) + pd.Timedelta(minutes=5)).to_numpy()
    m15_end = (m15_times + pd.Timedelta(minutes=15)).to_numpy()
    out: dict[int, list[dict]] = {}
    for (bi, bd) in _bos_events_fast(m5):
        k = int(np.searchsorted(m15_end, m5_end[bi], side="left"))
        if k < len(m15_times):
            out.setdefault(k, []).append(
                {"m5_index": int(bi), "direction": int(bd),
                 "m15_index": k})
    return out


def _structure_shift(bos_by_m15: dict[int, list[dict]], i: int,
                     direction: int) -> dict | None:
    """Latest M5 BOS in ``direction`` within M15 bars [i-3, i]
    with no opposite BOS after it — the lane's structure rule.
    Returns the shift facts or None."""
    for k in range(i, max(-1, i - 4), -1):
        evs = bos_by_m15.get(k, [])
        dirs = [e["direction"] for e in evs]
        if direction in dirs:
            ev = [e for e in evs
                  if e["direction"] == direction][-1]
            return {**ev, "bars_ago_m15": i - k}
        if -direction in dirs:
            return None
    return None


def _m5_confirmation(m5_arrays, bucket: np.ndarray, i: int,
                     direction: int) -> dict | None:
    """Confirmation-candle read on M5 bars closing inside M15
    bars [i-2, i] (evidence / variant gate; see module doc)."""
    o, h, lo, c = m5_arrays
    lo_j = int(np.searchsorted(bucket, i - 2, side="left"))
    hi_j = int(np.searchsorted(bucket, i, side="right"))
    for j in range(lo_j, hi_j):
        pat = _confirmation(o, h, lo, c, j, direction)
        if pat:
            return {"tf": "M5", "pattern": pat, "bar_index": int(j)}
    return None


def floor_legs(entry: float, stop: float, target: float,
               direction: int, atr: float) -> dict:
    """Geometry-floor legs for one candidate: invalidation and
    target distance in ATR units against the desk floors."""
    if not np.isfinite(atr) or atr <= 0:
        return {"floor_inv_x": None, "floor_tgt_x": None,
                "floor_passed": False,
                "floors": {"invalidation_atr":
                           FLOOR_MIN_INVALIDATION_ATR,
                           "target_atr": FLOOR_MIN_TARGET_ATR}}
    inv_x = (entry - stop) * direction / atr
    tgt_x = (target - entry) * direction / atr
    return {
        "floor_inv_x": round(float(inv_x), 3),
        "floor_tgt_x": round(float(tgt_x), 3),
        "floor_passed": bool(
            inv_x >= FLOOR_MIN_INVALIDATION_ATR
            and tgt_x >= FLOOR_MIN_TARGET_ATR),
        "floors": {"invalidation_atr": FLOOR_MIN_INVALIDATION_ATR,
                   "target_atr": FLOOR_MIN_TARGET_ATR},
    }


def render_assessment(context: dict) -> str:
    """Verdict-first plain-words assessment for one candidate,
    following the assessment_render conventions: verdict in the
    owner's vocabulary first (signal / rejected), then the
    evidence the candidate actually carries — alignment per
    clock, trigger, confirmation, structure shift, geometry —
    never invented prose for a missing read."""
    ev = context.get("owner_shape") or {}
    d = int(context.get("direction", 0))
    side = "LONG" if d > 0 else "SHORT" if d < 0 else "FLAT"
    passed = bool(context.get("floor_passed"))
    verdict = "signal" if passed else "rejected"
    head = (f"{'🟢' if passed else '⛔'} {verdict.upper()} — "
            f"owner_shape {side} {ev.get('trigger', '?')} "
            f"entry {context.get('entry', float('nan')):.2f}, "
            f"stop {context.get('stop', float('nan')):.2f}, "
            f"target {context.get('target', float('nan')):.2f} "
            f"(1.5R)")
    if not passed:
        head += (" — geometry floor: stop/target fits inside "
                 "normal bar noise, no order (risk.geometry)")
    lines = [head]
    align = ev.get("direction_alignment") or {}
    if align:
        bits = []
        for tf in ("H4", "H1", "M15"):
            if tf not in align:
                continue
            f = align.get(tf) or {}
            word = {1: "up", -1: "down", 0: "flat"}.get(
                int(f.get("direction", 0)), "flat")
            bits.append(f"{tf} {word}")
        mode = ev.get("direction_mode", "sma_all_align")
        label = ("EMA200 H1+M15" if mode == "ema200_h1_m15"
                 else "SMA200+50 all-align")
        lines.append(f"Direction ({label}): "
                     + ", ".join(bits))
    conf = ev.get("confirmation") or {}
    if conf:
        lines.append(
            f"Confirmation: {conf.get('pattern')} on "
            f"{conf.get('tf')} (bar {conf.get('bar_index')})")
    m5c = ev.get("m5_confirmation")
    lines.append(
        "M5 confirmation read: "
        + (f"{m5c['pattern']} (M5 bar {m5c['bar_index']})"
           if m5c else "none in window"))
    shift = ev.get("structure_shift") or {}
    if shift:
        lines.append(
            f"Structure: M5 BOS {'up' if d > 0 else 'down'} "
            f"{shift.get('bars_ago_m15')} M15 bar(s) ago "
            f"(M5 bar {shift.get('m5_index')}) — entry after "
            f"market structure")
    lines.append(
        f"Geometry floor legs: invalidation "
        f"{context.get('floor_inv_x')}x ATR "
        f"(floor {FLOOR_MIN_INVALIDATION_ATR:.2f}x), target "
        f"{context.get('floor_tgt_x')}x ATR "
        f"(floor {FLOOR_MIN_TARGET_ATR:.2f}x) — "
        f"{'passed' if passed else 'REFUSED'}")
    return "\n".join(lines)


class OwnerShapePlaybook(Playbook):
    name = "owner_shape"
    description = (
        "Owner method adoptable shape (registered 2026-12-12): "
        "SMA200+50 all-align direction H4/H1/M15, break-and-"
        "retest / breaker-block triggers on M15, M15 confirmation "
        "candle, entry only after M5 market-structure shift, "
        "1.5R target, one active trade"
    )
    live = True
    live_threshold = 0.0  # sleeve score is a placeholder; the
    # desk's asymmetry score + geometry floor decide
    context_description = (
        "Symbol-agnostic (pairs method; measured on gold M15 "
        "entries, any session).  Fires only where H4+H1+M15 "
        "SMA200/50 direction all align with the trigger, a "
        "break-retest or breaker trigger completes, an M15 "
        "confirmation candle prints, and M5 structure has "
        "shifted in the trade direction.  Without threaded "
        "M5/H1/H4 frames it produces nothing — direction and "
        "structure cannot be measured, never guessed."
    )
    session_scope = "any"
    hunting_ground = HuntingGround()
    regime_scope = "both"  # its own SMA alignment is the regime gate

    direction_mode = "sma_all_align"

    def __init__(self, *, spread: float = 0.24,
                 confirmation_tf: str = "M15",
                 one_active: bool = True,
                 direction_mode: str | None = None) -> None:
        if direction_mode is not None:
            if direction_mode not in DIRECTION_MODES:
                raise ValueError(
                    f"direction_mode must be one of "
                    f"{DIRECTION_MODES}, got {direction_mode!r}")
            self.direction_mode = direction_mode
        if confirmation_tf not in CONFIRMATION_MODES:
            raise ValueError(
                f"confirmation_tf must be one of "
                f"{CONFIRMATION_MODES}, got {confirmation_tf!r}")
        self.spread = sound_spread(spread)
        self.confirmation_tf = confirmation_tf
        self.one_active = bool(one_active)
        self._m5_df: pd.DataFrame | None = None
        self._h1_df: pd.DataFrame | None = None
        self._h4_df: pd.DataFrame | None = None

    def set_frames(self, m5_df, h1_df, h4_df) -> None:
        """Thread the REAL M5/H1/H4 frames (the macd_momentum
        ``set_bias_frames`` / levels_qm ``set_h4_frame`` pattern).
        The scan frame (``ctx.df``) is M15.  Without all three,
        candidates() returns [] — fail closed, labelled in the
        context description, never a guessed direction."""
        # Degenerate threaded frames are absent (fail closed
        # via frames_threaded), never a crash in the scan.
        self._m5_df = m5_df if sound_ohlc_frame(m5_df) else None
        self._h1_df = h1_df if sound_ohlc_frame(h1_df) else None
        self._h4_df = h4_df if sound_ohlc_frame(h4_df) else None

    @property
    def frames_threaded(self) -> bool:
        return all(f is not None and len(f) for f in
                   (self._m5_df, self._h1_df, self._h4_df))

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        """One candidate per adoptable-shape trigger, pre-simulated
        with the measured exit machinery, one active trade at a
        time.  A still-open final candidate is emitted marked
        ``open`` so a desk-native route executes a fresh signal
        promptly instead of after its simulated exit (the
        macd_momentum convention)."""
        if not self.frames_threaded:
            return []
        m15 = ctx.df
        if len(m15) < 211:
            return []
        if not isinstance(m15.index, pd.DatetimeIndex) \
                and "time" not in m15.columns:
            return []
        m15_times = _times(m15)
        atr = atr_series(m15["high"].to_numpy(float),
                         m15["low"].to_numpy(float),
                         m15["close"].to_numpy(float))
        if self.direction_mode == "ema200_h1_m15":
            d_h4 = None
            d_h1 = _ema200_side_asof(self._h1_df, "H1", m15_times)
            d_m15 = _ema200_side_asof(m15, "M15", m15_times)
        else:
            d_h4 = _asof_direction(self._h4_df, "H4", m15_times)
            d_h1 = _asof_direction(self._h1_df, "H1", m15_times)
            d_m15 = direction_series(m15)
        bos_by_m15 = _bos_by_m15(self._m5_df, m15_times)
        m15_arrays = tuple(m15[k].to_numpy(float) for k in
                           ("open", "high", "low", "close"))
        m5_arrays = tuple(self._m5_df[k].to_numpy(float) for k in
                          ("open", "high", "low", "close"))
        m5_end = (_times(self._m5_df)
                  + pd.Timedelta(minutes=5)).to_numpy()
        m15_end = (m15_times
                   + pd.Timedelta(minutes=15)).to_numpy()
        m5_bucket = np.searchsorted(m15_end, m5_end, side="left")
        prep = {"H4": _prep_tf(self._h4_df),
                "H1": _prep_tf(self._h1_df),
                "M15": _prep_tf(m15)}

        out: list[Candidate] = []
        active_until = -1
        for t in gen_shape_triggers(m15):
            i, d = t.index, t.direction
            if d_h4 is None:
                if not (d_h1[i] == d and d_m15[i] == d):
                    continue
            elif not (d_h4[i] == d and d_h1[i] == d
                      and d_m15[i] == d):
                continue
            conf_pat = _confirmation(*m15_arrays, i, d)
            m5_conf = _m5_confirmation(m5_arrays, m5_bucket, i, d)
            if self.confirmation_tf == "M15":
                if not conf_pat:
                    continue
                confirmation = {"tf": "M15", "pattern": conf_pat,
                                "bar_index": i}
            else:  # M5_or_M15 variant gate (measured, not default)
                if conf_pat:
                    confirmation = {"tf": "M15",
                                    "pattern": conf_pat,
                                    "bar_index": i}
                elif m5_conf:
                    confirmation = m5_conf
                else:
                    continue
            shift = _structure_shift(bos_by_m15, i, d)
            if shift is None:
                continue
            if self.one_active and i <= active_until:
                continue
            sim = simulate(m15, t, spread=self.spread,
                           timeout=_TIMEOUT_BARS)
            if sim is None:
                # Trigger on the final bar: no exit bar exists yet.
                # Emit it open (fresh-signal path); r carries only
                # the spread cost, labelled, never a fake outcome.
                if i != len(m15) - 1:
                    continue
                risk = abs(t.entry - t.stop)
                sim = {"r": -self.spread / risk if risk > 0 else 0.0,
                       "exit": i, "why": "open"}
            exit_idx = int(sim["exit"])
            exit_reason = str(sim["why"])
            if (exit_reason == "timeout"
                    and exit_idx == len(m15) - 1
                    and i + 1 + _TIMEOUT_BARS > len(m15)):
                exit_reason = "open"  # marked at frame end, not
                # a real timeout exit yet
            if self.one_active:
                active_until = exit_idx
            atr_i = float(atr[i])
            legs = floor_legs(t.entry, t.stop, t.target, d, atr_i)
            if self.direction_mode == "ema200_h1_m15":
                alignment = {
                    "H1": {"tf": "H1", "direction": int(d_h1[i])},
                    "M15": {"tf": "M15",
                            "direction": int(d_m15[i])},
                }
            else:
                alignment = {
                    tf: _direction_facts(prep[tf], tf, m15_times, i)
                    for tf in ("H4", "H1", "M15")
                }
            evidence = {
                "trigger": t.kind,
                "zone": [float(t.zone[0]), float(t.zone[1])],
                "direction_alignment": alignment,
                "confirmation": confirmation,
                "m5_confirmation": m5_conf,
                "structure_shift": shift,
                "confirmation_mode": self.confirmation_tf,
                "direction_mode": self.direction_mode,
                "atr": round(atr_i, 6),
                "risk": round(abs(t.entry - t.stop), 6),
                "target_r": 1.5,
                "spread_charged": self.spread,
            }
            context = {
                "entry": t.entry, "stop": t.stop,
                "target": t.target, "targets": [t.target],
                "direction": d,
                "zone_top": float(max(t.zone)),
                "zone_bottom": float(min(t.zone)),
                **legs,
                "owner_shape": evidence,
                "score": SLEEVE_BASE_SCORE,
                "score_kind": "sleeve_placeholder",
            }
            context["assessment"] = {
                "verdict": ("signal" if legs["floor_passed"]
                            else "rejected"),
                "render": render_assessment(context),
            }
            sig = GoldenSignal(
                index=i, timestamp=m15_times[i], direction=d,
                score=SLEEVE_BASE_SCORE, kind=self.name,
                factors=[f"owner_{t.kind}",
                         f"confirm_{confirmation['pattern']}",
                         self.direction_mode, "m5_bos"],
                entry_zone=(t.entry, t.entry),
                entry_ref=t.entry, invalidation=t.stop,
                targets=[t.target], atr=atr_i)
            sig.live_context = dict(context)
            thesis = context["assessment"]["render"].replace(
                "\n", "; ") + (
                f"; exit {exit_reason} {sim['r']:+.3f}R net")
            out.append(Candidate(
                playbook=self.name,
                outcome=Outcome(
                    signal=sig, entry_index=i,
                    exit_index=exit_idx, exit_reason=exit_reason,
                    r_net=float(sim["r"]),
                    hold_bars=exit_idx - i),
                base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        """Independent re-verification of the shape's facts.  No
        instrument restriction: the method is symbol-agnostic
        (pairs); the desk's own symbol/spread/sizing gates apply
        downstream.  A fact that disagrees with the shape is a
        scanner regression — a system bug, never a trade."""
        c = context or getattr(signal, "live_context", None) or {}
        need = ("entry", "stop", "target", "direction",
                "owner_shape")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        d = int(c["direction"])
        if d not in (1, -1):
            return False, f"direction must be +/-1, got {d}"
        entry, stop, target = (float(c["entry"]), float(c["stop"]),
                               float(c["target"]))
        risk = (entry - stop) * d
        if risk <= 0:
            return False, f"stop on the wrong side (risk {risk:.4f})"
        if abs((target - entry) * d - 1.5 * risk) > 1e-6 * risk:
            return False, (
                f"target distance {(target - entry) * d:.4f} != "
                f"1.5R ({1.5 * risk:.4f}) — the measured shape "
                f"has a single 1.5R target")
        ev = c["owner_shape"] or {}
        if ev.get("trigger") not in TRIGGER_KINDS:
            return False, (
                f"trigger {ev.get('trigger')!r} not in "
                f"{TRIGGER_KINDS} — rejected kinds never produce")
        align = ev.get("direction_alignment") or {}
        clocks = (("H1", "M15")
                  if ev.get("direction_mode") == "ema200_h1_m15"
                  else ("H4", "H1", "M15"))
        for tf in clocks:
            if tf not in align:
                continue
            got = (align.get(tf) or {}).get("direction")
            if got != d:
                return False, (
                    f"{tf} direction {got} != trade direction "
                    f"{d} — direction alignment is the gate, "
                    f"scanner regression")
        conf = ev.get("confirmation") or {}
        if not conf.get("pattern"):
            return False, "no confirmation candle on the candidate"
        if (ev.get("confirmation_mode", "M15") == "M15"
                and conf.get("tf") != "M15"):
            return False, (
                "confirmation_mode M15 but confirmation tf is "
                f"{conf.get('tf')!r}")
        shift = ev.get("structure_shift") or {}
        if shift.get("direction") != d:
            return False, (
                "no M5 structure shift in the trade direction — "
                "entry is always after market structure")
        return True, ""

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        """Signal fired at closed M15 bar ``t`` (stateless recompute
        on the truncated frame — parity with the batch producer by
        construction, confirmed-close only, non-repaint)."""
        if df is None or t < 0 or t >= len(df):
            return []
        if not self.frames_threaded:
            return []
        sub = df.iloc[:t + 1]
        ctx = EngineContext(df=sub, states=[], years=0.0)
        return [cand.outcome.signal
                for cand in self.candidates(ctx)
                if cand.signal_index == t]


class OwnerEmaDirPlaybook(OwnerShapePlaybook):
    """Owner's gold direction on the owner-shape triggers
    (measured 2026-12-12, scripts/owner_method_variants.py,
    predeclared): EMA200 H1+M15 agree replaces SMA all-align;
    break-retest/breaker + M15 confirmation + M5 BOS unchanged.
    +0.049R PF 1.085 n=392, halves +0.052/+0.046 — total R and
    half stability beat owner_shape (+0.091R n=134, h1 ~0)."""

    name = "owner_ema_dir"
    direction_mode = "ema200_h1_m15"
    description = (
        "Owner gold direction (EMA200 H1+M15 agree) on "
        "break-and-retest / breaker-block M15 triggers, M15 "
        "confirmation candle, entry only after M5 market-"
        "structure shift, 1.5R target, one active trade"
    )
