"""STATE 3 displacement + inducement: velocity + structure math.

DISPLACEMENT (institutional sponsorship proof):
- Direction: AWAY from the sweep (sweep low -> displacement UP,
  sweep high -> displacement DOWN).
- Distance (HTF ATR, ``ATR_H4`` — never M15 ATR): leg move
  >= 1.5 ATR, measured from the sweep extreme (wick) to the
  displacement extreme (farthest close in displacement
  direction).  1.0-1.5 ATR = WEAK (flagged, needs stronger LTF
  confirm).  < 1.0 ATR = NO displacement -> invalidate sweep.
- Bar count: the move must complete within <= 3 M15 bars (45
  min) — M15 is primary; M5 (<= 6 bars, 30 min) is an advisory
  confirm when supplied.  A move that takes > 3 M15 bars is
  drift, not displacement.  1 bar = STRONG, 2 = NORMAL,
  3 = WEAK but valid.
- Candle structure: leg candles body-dominated (avg body/wick
  >= 1.5); candles whose ranges all overlap the previous by
  > 50% = chop, not displacement.  >= 2 consecutive closes in
  the displacement direction (1-bar legs exempt — a 1-bar
  >= 2.0 ATR leg is VERY STRONG by the table); no opposite
  close > 0.5 ATR inside the leg.
- FVG: the leg MUST leave >= 1 unmitigated FVG (bullish for up,
  bearish for down), size >= 0.25 ATR_H4, recorded high/low/CE.
  No FVG = no displacement.  The FVG must still be unmitigated
  at STATE 4 entry.
- BOS: the leg must break the last opposing swing on M15 (up
  breaks the last M15 lower high, down breaks the last M15
  higher low) — falling back to the swept edge when no prior
  swing is visible.  No BOS = not displacement.
- Volume (when available): >= 1.5x average volume on >= 1 leg
  bar, or average leg volume >= 1.3x average.  Low volume =
  WEAK, needs volume confirm on CHoCH.

INDUCEMENT (IDM):
- Last swing before the sweep (inducement high for shorts,
  inducement low for longs).  Price must take the inducement
  BEFORE the true move, or the inducement must be the sweep
  target itself.
- After the sweep, price retraces into the inducement / sweep
  FVG: retracement > 50% of the displacement leg invalidates
  the displacement (back to STATE 1).
- Inducement NOT taken -> still valid, flagged "inducement not
  taken, weaker", score -5, needs stronger FVG confirm.
- Inducement FVG: sweep-created FVG; retracement into FVG 50%
  (CE) is the ideal entry.

Noise vs displacement:
- < 1.0 ATR, > 3 M15 bars, no FVG, no BOS, overlapping
  candles = NOISE, invalidate.
- 1.0-1.5 ATR, 3 M15 bars, FVG >= 0.25 ATR, BOS yes,
  body-dominated = WEAK, valid but flagged, needs stronger
  STATE 4.
- >= 1.5 ATR, <= 3 M15 bars, FVG >= 0.25 ATR, BOS yes,
  body-dominated, volume >= 1.5x = STRONG.
- >= 2.0 ATR, 1 M15 bar, FVG >= 0.5 ATR, BOS yes, volume
  spike = VERY STRONG, +10.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .multitf import find_swings
from .zones import SWING_N
from .patterns import inducement_level

DISP_MIN_ATR = 1.5
DISP_WEAK_MIN_ATR = 1.0
DISP_VERY_STRONG_ATR = 2.0
DISP_MAX_M15_BARS = 3
DISP_MAX_M5_BARS = 6
DISP_BODY_WICK_MIN = 1.5
DISP_FVG_MIN_ATR = 0.25
DISP_FVG_VERY_STRONG_ATR = 0.5
DISP_VOLUME_SPIKE = 1.5
DISP_VOLUME_AVG = 1.3
DISP_MAX_RETRACE_FRAC = 0.5
DISP_OPPOSITE_CLOSE_MAX_ATR = 0.5
CHOP_OVERLAP = 0.5
IDM_NOT_TAKEN_ADJ = -5.0
VERY_STRONG_ADJ = 10.0

#: Executor price envelope: a bar/level outside [1e-4, 1e7]
#: is a corrupt universe, not a candle (intel5c: closes at
#: 1e12 / -7 / inf measured "strong" displacement and the
#: composed verdict took the trade).
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7


def _price_ok(value) -> bool:
    return _exact_price(value) is not None


def _exact_price(value) -> float | None:
    """One captured finite envelope price, or None.  Bool/str/
    Decimal are not prices; a lying float subclass is read once."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float, np.integer, np.floating)):
        return None
    try:
        f = float(value)
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) and _PRICE_MIN <= f <= _PRICE_MAX \
        else None


def _exact_int(value) -> int | None:
    if isinstance(value, bool) or not isinstance(
            value, (int, np.integer)):
        return None
    return int(value)


def _exact_direction(value) -> int | None:
    d = _exact_int(value)
    return d if d in (1, -1) else None


def _bars_sound(frame, tail: int | None = None) -> bool:
    """The judged bars are possible candles in time order:
    OHLC finite envelope prices, close inside [low, high]
    (the open's containment is not judged — synthetic and
    some feed bars carry opens outside the range, and no
    reaction read uses the open), and a timestamp index strictly
    increasing (a reversed/duplicated index read row order
    as time and manufactured the leg).  ``tail`` scopes the
    OHLC check to the leg window the reaction reads: an
    older corrupt bar only inflates/skips in the ATR
    (the EWM skip doctrine), which understates displacement
    fail-closed, and the ATR-relative bound catches a
    poisoned scale — it must not absent every later read."""
    if not isinstance(frame, pd.DataFrame) \
            or frame.columns.has_duplicates:
        return False
    try:
        cols = {}
        for name in ("open", "high", "low", "close"):
            if frame[name].dtype.kind not in "fiu":
                # String/bool/object prices are corrupt reads,
                # never coerced into bars that never traded.
                return False
            cols[name] = frame[name].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 - unreadable frame
        return False
    if tail is not None:
        cols = {k: v[-tail:] for k, v in cols.items()}
    o, h, lo, c = (cols["open"], cols["high"], cols["low"],
                   cols["close"])
    if not len(c):
        return False
    for arr in (o, h, lo, c):
        if not np.all(np.isfinite(arr)) \
                or float(np.min(arr)) < _PRICE_MIN \
                or float(np.max(arr)) > _PRICE_MAX:
            return False
    if np.any(h < c) or np.any(lo > c) or np.any(h < lo):
        return False
    idx = frame.index
    return not (isinstance(idx, pd.DatetimeIndex)
                and (not idx.is_monotonic_increasing
                     or idx.has_duplicates))


@dataclass
class DisplacementVerdict:
    """One STATE 3 evaluation."""

    valid: bool = False
    strength: str = "none"  # none | weak | strong | very_strong
    direction: int = 0
    move_atr: float = 0.0
    bars: int = 0
    # ``complete``: the full 3-M15-bar leg window is closed, so a
    # rejection is final.  ``hard``: a rejection that holds even
    # on an incomplete leg (retracement > 50%).  The narrative
    # only acts on a rejection when ``complete or hard`` —
    # otherwise it waits for more bars.
    complete: bool = False
    hard: bool = False
    fvg: dict = field(default_factory=dict)
    bos: bool = False
    bos_price: float | None = None
    body_wick_avg: float = 0.0
    volume_ok: bool | None = None
    volume_ratio: float | None = None
    inducement_taken: bool | None = None
    inducement_level: float | None = None
    retracement_frac: float = 0.0
    retracement_atr: float = 0.0
    score_adj: float = 0.0
    flags: list = field(default_factory=list)
    leg_start_pos: int = -1
    leg_end_pos: int = -1
    extreme: float = 0.0
    log: str = ""


def _fvg_in_leg(frame, start_pos: int, end_pos: int,
                direction: int, atr: float) -> dict | None:
    """First unmitigated same-direction FVG formed inside the leg.

    Bullish FVG at bar i: low[i] > high[i-2].  Bearish:
    high[i] < low[i-2].  Unmitigated = no close inside the gap
    between formation and the LEG END (later fills are STATE 4's
    problem — mitigated vs inversion — not STATE 3's).  Size
    >= 0.25 ATR.
    """
    if frame is None or len(frame) < 3 or atr <= 0:
        return None
    h = frame["high"].to_numpy(dtype=float)
    l = frame["low"].to_numpy(dtype=float)
    c = frame["close"].to_numpy(dtype=float)
    for i in range(max(2, start_pos), min(end_pos, len(frame) - 1) + 1):
        if direction > 0 and l[i] > h[i - 2]:
            top, bottom = float(l[i]), float(h[i - 2])
        elif direction < 0 and h[i] < l[i - 2]:
            top, bottom = float(l[i - 2]), float(h[i])
        else:
            continue
        if top - bottom < DISP_FVG_MIN_ATR * atr:
            continue
        filled = bool(np.any((c[i + 1:end_pos + 1] >= bottom)
                             & (c[i + 1:end_pos + 1] <= top))) \
            if i + 1 <= end_pos else False
        if filled:
            continue
        return {"top": top, "bottom": bottom,
                "ce": (top + bottom) / 2.0,
                "size_atr": (top - bottom) / atr,
                "bar_pos": i, "bar_ts": str(frame.index[i]),
                "direction": direction}
    return None


def _bos_level(frame, sweep_pos: int, direction: int,
               swept_edge: float | None) -> float | None:
    """Last opposing swing before the sweep (BOS level).

    Up displacement: last swing high (the lower high).  Down:
    last swing low (the higher low).  Falls back to the swept
    edge when no prior swing is visible — the sweep itself took
    a level, so displacement beyond it is a structure break.
    """
    if sweep_pos > 2 * SWING_N + 5:
        sub = frame.iloc[:sweep_pos]
        try:
            highs, lows = find_swings(
                sub["high"].to_numpy(dtype=float),
                sub["low"].to_numpy(dtype=float), SWING_N)
        except Exception:
            highs, lows = [], []
        if direction > 0 and highs:
            return float(highs[-1][1])
        if direction < 0 and lows:
            return float(lows[-1][1])
    return swept_edge


def _body_wick_avg(frame, start: int, end: int) -> float:
    ratios = []
    for i in range(start, end + 1):
        row = frame.iloc[i]
        o, h, l, c = (float(row["open"]), float(row["high"]),
                      float(row["low"]), float(row["close"]))
        body = abs(c - o)
        wick = (h - max(o, c)) + (min(o, c) - l)
        ratios.append(body / wick if wick > 0 else float("inf"))
    finite = [r for r in ratios if r != float("inf")]
    if not finite:
        return float("inf")
    return float(np.mean(finite))


def _is_chop(frame, start: int, end: int) -> bool:
    """All adjacent leg candles overlap the previous by > 50% of
    the smaller range = chop, not displacement."""
    if end - start < 1:
        return False
    for i in range(start + 1, end + 1):
        prev = frame.iloc[i - 1]
        cur = frame.iloc[i]
        lo = max(float(prev["low"]), float(cur["low"]))
        hi = min(float(prev["high"]), float(cur["high"]))
        inter = max(0.0, hi - lo)
        smaller = min(float(prev["high"]) - float(prev["low"]),
                      float(cur["high"]) - float(cur["low"]))
        if smaller <= 0 or inter / smaller <= CHOP_OVERLAP:
            return False
    return True


def evaluate_inducement(frame, sweep: dict, disp: dict,
                        direction: int, atr: float,
                        *, idm_level: float | None = None) -> dict:
    """IDM check for a displacement: taken? retraced > 50%? CE?"""
    direction = _exact_direction(direction)
    atr = _exact_price(atr)
    idm_level = _exact_price(idm_level) \
        if idm_level is not None else None
    out = {"taken": None, "level": idm_level, "retracement_frac": 0.0,
           "retracement_atr": 0.0, "ce": None, "flags": [],
           "log": ""}
    if direction is None or atr is None \
            or not isinstance(sweep, dict) \
            or not isinstance(disp, dict):
        return out
    if idm_level is None:
        try:
            sweep_pos = _exact_int(sweep.get("bar_pos", -1))
            if sweep_pos is None:
                sweep_pos = -1
            sub = frame.iloc[:sweep_pos + 1] \
                if isinstance(frame, pd.DataFrame) \
                and sweep_pos >= 0 else frame
            idm = inducement_level(sub, direction=direction)
            if idm.get("present"):
                idm_level = _exact_price(idm["level"])
                out["level"] = idm_level
        except Exception:  # noqa: BLE001
            idm_level = None
    if idm_level is not None:
        wick = _exact_price(sweep.get("wick"))
        if wick is not None:
            taken = (wick <= idm_level) if direction > 0 \
                else (wick >= idm_level)
            # Inducement is the sweep target itself: within
            # 0.5 ATR of the swept edge.
            edge = _exact_price(sweep.get("edge"))
            if edge is not None and abs(edge - idm_level) \
                    <= 0.5 * atr:
                taken = True
            out["taken"] = bool(taken)
            out["log"] = ("inducement taken, valid" if taken else
                          "inducement not taken, weaker")
            if not taken:
                out["flags"].append("inducement_not_taken")
        # Unknown wick: no taken claim either way.
    # Retracement after the displacement extreme.
    move = _exact_price(disp.get("move", 0.0))
    extreme = _exact_price(disp.get("extreme"))
    end_pos = _exact_int(disp.get("leg_end_pos", -1))
    if extreme is not None and end_pos is not None \
            and end_pos >= 0 and move is not None and move > 0 \
            and isinstance(frame, pd.DataFrame) \
            and end_pos + 1 < len(frame) \
            and "close" in frame.columns \
            and not frame.columns.has_duplicates \
            and frame["close"].dtype.kind in "fiu":
        last_close = _exact_price(frame["close"].iloc[-1])
        if last_close is not None:
            retr = (extreme - last_close) * direction / atr
            out["retracement_atr"] = max(0.0, retr)
            out["retracement_frac"] = max(0.0, retr) / (move / atr)
    fvg = disp.get("fvg") or {}
    if isinstance(fvg, dict) and fvg:
        out["ce"] = _exact_price(fvg.get("ce"))
    return out


def evaluate_displacement(frame, *, sweep: dict | None,
                          direction: int, atr: float,
                          m5_frame=None,
                          idm_level: float | None = None,
                          disp_min_atr: float = DISP_MIN_ATR,
                          volume_spike_min: float
                          = DISP_VOLUME_SPIKE
                          ) -> DisplacementVerdict:
    """STATE 3: displacement + inducement after a confirmed sweep.

    ``disp_min_atr`` / ``volume_spike_min`` come from the
    Dynamic ATR Regime (``live/atr_regime.py``): in HIGH
    volatility the displacement bar rises 1.5 -> 1.75x and
    the volume spike 1.5x -> 2.0x.  Defaults are NORMAL.
    """
    direction = _exact_direction(direction)
    base = DisplacementVerdict(direction=direction or 0)
    atr = _exact_price(atr)
    disp_min = _exact_price(disp_min_atr)
    vol_min = _exact_price(volume_spike_min)
    if not isinstance(frame, pd.DataFrame) or len(frame) < 2 \
            or direction is None or atr is None \
            or disp_min is None or disp_min < DISP_WEAK_MIN_ATR \
            or vol_min is None:
        # A junk threshold (negative/NaN/string) must not
        # shorten the leg, hard-invalidate a weak displacement,
        # or universalise the volume spike.
        base.log = "no bars for displacement check"
        return base
    disp_min_atr, volume_spike_min = disp_min, vol_min
    idm_level = _exact_price(idm_level) \
        if idm_level is not None else None
    if not isinstance(sweep, dict) or not sweep:
        base.log = "no confirmed sweep — STATE 3 needs a sweep"
        return base
    sweep = dict(sweep)         # capture: caller mutation mid-read
    sweep_pos = _exact_int(sweep.get("bar_pos", -1))
    if sweep_pos is None or sweep_pos < 0:
        base.log = "no confirmed sweep — STATE 3 needs a sweep"
        return base
    if sweep_pos >= len(frame) or not _bars_sound(
            frame, tail=len(frame) - max(0, sweep_pos - 1)):
        # A corrupt leg bar (close outside its own range,
        # inf/negative/huge) is no displacement evidence.  The
        # bar before the sweep is judged too: the leg FVG is
        # measured against its extreme.
        base.log = "corrupt bars — no displacement check"
        base.hard = True
        return base
    sweep_wick = sweep.get("wick")
    if sweep_wick is None:
        row = frame.iloc[sweep_pos]
        sweep_wick = float(row["low"]) if direction > 0 \
            else float(row["high"])
    sweep_wick = _exact_price(sweep_wick)
    if sweep_wick is None:
        base.log = "corrupt sweep wick — no displacement check"
        base.hard = True
        return base
    # The wick must have PRINTED: the sweep extreme of some
    # sound bar up to the sweep bar (the attempt extreme may
    # precede the sweep bar).  A wick priced where price never
    # traded inflates the move and mints displacement.
    extreme_col = "low" if direction > 0 else "high"
    printed = frame[extreme_col].to_numpy(dtype=float)[:sweep_pos + 1]
    if not bool((np.abs(printed - sweep_wick)
                 <= max(1e-9, abs(sweep_wick) * 1e-12)).any()):
        base.log = "sweep wick never printed — no displacement"
        base.hard = True
        return base
    sweep["wick"] = sweep_wick
    if sweep.get("edge") is not None:
        edge = _exact_price(sweep["edge"])
        if edge is None or (edge - sweep_wick) * direction < 0:
            # The swept edge sits on the far side of the wick;
            # an edge beyond it makes the BOS fallback trivial.
            base.log = "corrupt sweep edge — no displacement check"
            base.hard = True
            return base
        sweep["edge"] = edge
    n = len(frame)
    c = frame["close"].to_numpy(dtype=float)
    # Leg = bars after the sweep, up to 3 M15 bars.
    leg_end = min(sweep_pos + DISP_MAX_M15_BARS, n - 1)
    if leg_end <= sweep_pos:
        base.log = "awaiting bars after sweep for displacement"
        return base
    base.complete = (n - 1 - sweep_pos) >= DISP_MAX_M15_BARS
    # Farthest close in the displacement direction, per bar count.
    reached_k = None
    move_atr = 0.0
    extreme = None
    for k in range(1, leg_end - sweep_pos + 1):
        window = c[sweep_pos + 1:sweep_pos + 1 + k]
        far = float(np.max(window)) if direction > 0 \
            else float(np.min(window))
        mv = (far - sweep_wick) * direction / atr
        if mv > move_atr:
            move_atr, extreme = mv, far
        if mv >= disp_min_atr:
            reached_k = k
            break
    base.move_atr = move_atr
    base.extreme = extreme if extreme is not None else sweep_wick
    base.leg_start_pos = sweep_pos + 1
    base.leg_end_pos = sweep_pos + (reached_k or
                                    (leg_end - sweep_pos))
    if move_atr < DISP_WEAK_MIN_ATR:
        if not base.complete:
            base.log = (f"displacement building: move "
                        f"{move_atr:.2f} ATR, awaiting more bars")
            return base
        base.hard = True
        base.log = (f"sweep without displacement: move "
                    f"{move_atr:.2f} ATR < 1.0 ATR — invalidate "
                    "sweep, back to STATE 1")
        return base
    if reached_k is None:
        # 1.0-disp_min ATR inside 3 bars, never reached the
        # bar: WEAK.
        base.strength = "weak"
        base.bars = leg_end - sweep_pos
        base.flags.append("weak_displacement")
        base.valid = True
    else:
        base.bars = reached_k
        if reached_k == 1 and move_atr >= DISP_VERY_STRONG_ATR:
            base.strength = "very_strong"
        elif reached_k <= 2:
            base.strength = "strong"
        else:
            base.strength = "weak"
            base.flags.append("weak_speed_3_bars")
        base.valid = True
    # Candle structure over the leg.
    leg_s, leg_e = base.leg_start_pos, base.leg_end_pos
    bw = _body_wick_avg(frame, leg_s, leg_e)
    base.body_wick_avg = bw
    if bw < DISP_BODY_WICK_MIN:
        base.valid = False
        base.strength = "none"
        base.hard = base.complete
        base.log = (f"displacement rejected: leg body/wick "
                    f"{bw:.2f} < 1.5 — momentum without structure")
        return base
    if _is_chop(frame, leg_s, leg_e):
        base.valid = False
        base.strength = "none"
        base.hard = base.complete
        base.log = ("displacement rejected: leg candles overlap "
                    "> 50% — chop, not displacement")
        return base
    # Consecutive closes in direction (multi-bar legs only).
    if leg_e - leg_s >= 1:
        run, best_run = 0, 0
        prev = float(c[sweep_pos])
        for i in range(leg_s, leg_e + 1):
            if (float(c[i]) - prev) * direction > 0:
                run += 1
                best_run = max(best_run, run)
            else:
                run = 0
            prev = float(c[i])
        if best_run < 2:
            base.valid = False
            base.strength = "none"
            base.hard = base.complete
            base.log = ("displacement rejected: fewer than 2 "
                        "consecutive closes in displacement "
                        "direction")
            return base
    # No opposite close > 0.5 ATR inside the leg.
    prev = float(c[sweep_pos])
    for i in range(leg_s, leg_e + 1):
        if (prev - float(c[i])) * direction / atr \
                > DISP_OPPOSITE_CLOSE_MAX_ATR:
            base.valid = False
            base.strength = "none"
            base.hard = base.complete
            base.log = (f"displacement rejected: opposite close "
                        f"> 0.5 ATR inside the leg at bar {i}")
            return base
        prev = float(c[i])
    # FVG from the leg (must exist, unmitigated, >= 0.25 ATR).
    fvg = _fvg_in_leg(frame, leg_s, leg_e, direction, atr)
    if fvg is None:
        base.valid = False
        base.strength = "none"
        base.hard = base.complete
        base.log = ("displacement rejected: no unmitigated FVG "
                    ">= 0.25 ATR left by the leg — drift, not "
                    "sponsorship")
        return base
    base.fvg = fvg
    # BOS: break of the last opposing swing (or the swept edge).
    bos_lvl = _bos_level(frame, sweep_pos, direction,
                         sweep.get("edge"))
    base.bos_price = bos_lvl
    if bos_lvl is not None:
        leg_closes = c[leg_s:leg_e + 1]
        base.bos = bool(np.any(leg_closes > bos_lvl)) \
            if direction > 0 else bool(np.any(leg_closes < bos_lvl))
    if not base.bos:
        base.valid = False
        base.strength = "none"
        base.hard = base.complete
        base.log = ("displacement rejected: no BOS — leg never "
                    "broke the last opposing swing")
        return base
    # Volume (when available).
    if "volume" in frame.columns:
        try:
            if frame["volume"].dtype.kind not in "fiu":
                raise ValueError("volume is not a measurement")
            vols = frame["volume"].to_numpy(dtype=float)
            judged = vols[max(0, sweep_pos - 20):leg_e + 1]
            if not np.all(np.isfinite(judged)) \
                    or bool((judged < 0).any()):
                # An inf leg volume is a fabricated spike; a
                # corrupt prior volume poisons the mean.
                raise ValueError("corrupt volume")
            mean_v = float(np.mean(
                vols[max(0, sweep_pos - 20):sweep_pos])) \
                if sweep_pos > 0 else 0.0
            leg_vols = vols[leg_s:leg_e + 1]
            if mean_v > 0:
                base.volume_ratio = float(np.max(leg_vols)) / mean_v
                avg_ratio = float(np.mean(leg_vols)) / mean_v
                base.volume_ok = base.volume_ratio >= \
                    volume_spike_min or avg_ratio >= DISP_VOLUME_AVG
            else:
                base.volume_ok = None
        except Exception:  # noqa: BLE001
            base.volume_ok = None
            base.volume_ratio = None
    if base.volume_ok is False:
        base.flags.append("low_volume_weak")
        if base.strength == "strong":
            base.strength = "weak"
    # VERY STRONG needs FVG >= 0.5 ATR + volume spike.
    if base.strength == "very_strong":
        if fvg["size_atr"] >= DISP_FVG_VERY_STRONG_ATR and \
                base.volume_ok:
            base.score_adj += VERY_STRONG_ADJ
        else:
            base.strength = "strong"
    if base.strength == "weak":
        base.flags.append("needs_stronger_state4")
    # Inducement: taken? retraced > 50%?
    idm = evaluate_inducement(
        frame, sweep,
        {"move": move_atr * atr, "extreme": base.extreme,
         "leg_end_pos": leg_e, "fvg": fvg},
        direction, atr, idm_level=idm_level)
    base.inducement_taken = idm["taken"]
    base.inducement_level = idm["level"]
    base.retracement_frac = idm["retracement_frac"]
    base.retracement_atr = idm["retracement_atr"]
    if idm["taken"] is False:
        base.flags.append("inducement_not_taken")
        base.score_adj += IDM_NOT_TAKEN_ADJ
    if idm["retracement_frac"] > DISP_MAX_RETRACE_FRAC:
        base.valid = False
        base.strength = "none"
        base.hard = True
        base.log = (f"displacement retraced "
                    f"{idm['retracement_frac'] * 100:.0f}% > 50%, "
                    "invalidated — back to STATE 1")
        return base
    # M5 advisory confirm (M15 is primary).
    if isinstance(m5_frame, pd.DataFrame) and len(m5_frame) >= 2:
        try:
            sweep_ts = pd.Timestamp(frame.index[sweep_pos])
            # M5 bars after the M15 frame's last bar are future
            # knowledge; corrupt M5 bars confirm nothing.
            m5 = m5_frame[(m5_frame.index > sweep_ts)
                          & (m5_frame.index <= frame.index[-1])]
            m5 = m5.iloc[:DISP_MAX_M5_BARS]
            if len(m5) and _bars_sound(m5):
                mc = m5["close"].to_numpy(dtype=float)
                far = float(np.max(mc)) if direction > 0 \
                    else float(np.min(mc))
                if (far - sweep_wick) * direction / atr \
                        >= disp_min_atr:
                    base.flags.append("m5_confirmed")
                else:
                    base.flags.append("m5_not_confirmed")
        except Exception:
            pass
    base.log = (f"displacement {base.strength}: "
                f"{move_atr:.2f} ATR in {base.bars} M15 bars, "
                f"FVG {fvg['bottom']:.1f}-{fvg['top']:.1f}, BOS "
                f"{bos_lvl}, inducement "
                f"{'taken' if idm['taken'] else 'not taken'}")
    return base


# ------------------------------------------------- the verdict's reaction read
def _reaction_atr_last(frame) -> float | None:
    """The 14-period ATR at the frame's last bar (volatility is
    only the buffer — the scale the displacement is measured
    in, never the read itself)."""
    try:
        from ..reader.indicators import atr as _atr_series

        series = _atr_series(frame)
        value = float(series.iloc[-1])
        return value if math.isfinite(value) and value > 0 \
            else None
    except Exception:  # noqa: BLE001 — an unreadable ATR
        # degrades the reaction read to absent, never invented
        return None


def measure_reaction(frame, *, entry: float, stop: float,
                     direction: int) -> dict:
    """Displacement / acceptance / follow-through from the
    entry-clock bars, at the candidate's level.

    Displacement: the farthest the closes moved from the
    entry level in EITHER direction over the last
    DISP_MAX_M15_BARS entry bars, in ATR — the organ's own
    thresholds (DISP_MIN_ATR strong, DISP_WEAK_MIN_ATR
    weak).  The direction is the move's direction, never
    assumed to be the candidate's.  Acceptance: the last two
    closed bars' closes beyond the entry level in the
    displacement direction — two closes is confirmed
    acceptance, ONE close is acceptance FORMING (a
    confirming read, never a vote against the break), zero
    closes with a displacement behind them is a genuine
    rejection (the leg pushed out and both recent closes
    came back inside: the level held).  Follow-through:
    after the displacement leg's extreme, the retracement
    fraction — held at <= 50% retraced, failed beyond it
    (the organ's rule), returned when retraced exactly to
    the entry (1.0).

    The ONE reaction measure in the repo: the verdict
    (``execution/judgment.py``) and the per-TF chart read
    (``live/chart_read.py``) both call this, so a level is
    answered the same way on every clock.  Moved verbatim
    from ``judgment._measure_reaction`` (Paul reader, slice 2).
    """
    out = {"displacement": "none", "displacement_direction": 0,
           "displacement_atr": None, "acceptance": "rejected",
           "acceptance_direction": 0, "acceptance_closes": 0,
           "follow_through": "failed",
           "follow_through_direction": 0,
           "retracement_frac": None}
    direction = _exact_direction(direction)
    entry, stop = _exact_price(entry), _exact_price(stop)
    if not isinstance(frame, pd.DataFrame) or len(frame) < 2 \
            or direction is None or entry is None or stop is None \
            or (stop - entry) * direction >= 0 \
            or not _bars_sound(frame, tail=DISP_MAX_M15_BARS):
        out.update({"displacement": "absent",
                    "acceptance": "absent",
                    "follow_through": "absent"})
        return out
    atr = _reaction_atr_last(frame)
    if atr is None or not math.isfinite(atr) or atr > entry:
        out.update({"displacement": "absent",
                    "acceptance": "absent",
                    "follow_through": "absent"})
        return out
    closes = frame["close"].to_numpy(dtype=float)
    window = closes[-DISP_MAX_M15_BARS:]
    # The leg is measured from the entry level, not from a
    # sweep — the level is the question, the closes are the
    # answer.
    up_move = (float(max(window)) - entry) / atr
    down_move = (entry - float(min(window))) / atr
    if up_move >= down_move:
        move_atr, move_dir = up_move, 1
        extreme = float(max(window))
    else:
        move_atr, move_dir = down_move, -1
        extreme = float(min(window))
    out["displacement_atr"] = round(move_atr, 3)
    out["displacement_direction"] = move_dir
    if move_atr >= DISP_MIN_ATR:
        out["displacement"] = "strong"
    elif move_atr >= DISP_WEAK_MIN_ATR:
        out["displacement"] = "weak"
    else:
        out["displacement"] = "none"
        out["displacement_direction"] = 0
    # Acceptance: the last two closed bars — only meaningful
    # when there IS a displacement to accept or reject.  With
    # no displacement the closes sitting at the level are the
    # level itself, not an acceptance of either side: the read
    # is absent and casts no vote.  (A sub-threshold move must
    # never vote through the back door of its raw direction.)
    if out["displacement"] == "none":
        out["acceptance"] = "absent"
        out["acceptance_direction"] = 0
        out["acceptance_closes"] = 0
    else:
        last_two = closes[-2:]
        beyond = [c for c in last_two
                  if (c - entry) * move_dir > 0] if move_dir else []
        out["acceptance_closes"] = len(beyond)
        out["acceptance_direction"] = move_dir
        # Two closes beyond is confirmed acceptance; ONE
        # close is acceptance forming — a confirming read,
        # never a vote against the break (survey finding
        # 1.2: the old rule scored a single confirming
        # close as a rejection).  Zero closes with a
        # displacement behind them is the genuine
        # rejection: the leg pushed out and both recent
        # closes came back inside.
        out["acceptance"] = ("accepted" if len(beyond) == 2
                             else "forming" if len(beyond) == 1
                             else "rejected")
    # Follow-through: retracement of the leg from its extreme
    # to the last close, as a fraction of the leg.
    leg = abs(extreme - entry)
    if leg > 0:
        retraced = abs(extreme - float(closes[-1])) / leg
        out["retracement_frac"] = round(retraced, 3)
        if out["retracement_frac"] == 1.0:
            # Returned: the leg retraced EXACTLY to the entry
            # level — a pullback TO the level, not a failure
            # of it (the last close sits AT the entry).  It
            # casts no vote either way: direction 0, and the
            # reads builder appends no follow-through read.
            out["follow_through"] = "returned"
            out["follow_through_direction"] = 0
        elif retraced <= 0.5:
            out["follow_through"] = "held"
            out["follow_through_direction"] = move_dir
        else:
            out["follow_through"] = "failed"
            out["follow_through_direction"] = move_dir
    return out
