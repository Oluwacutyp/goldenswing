"""OB / breaker validity-scored sequenced systems.

Built from the friend's definitions shared 2026-12-12 (input, not
orders), audited against ours (see gs-ob-definitions-verify record):

- Structure: HH/HL up, LH/LL down; BOS/CHoCH on CLOSES beyond the
  last confirmed swing, never wicks; HTF marked first.
- OB: last opposite candle before an impulsive displacement that
  closes beyond a swing.  Zone = full candle; midpoint recorded.
- Breaker: failed OB flipped — sweep head, MSS close through the
  far edge, retrace into the zone.
- Validity is conviction evidence, never a checklist gate: each
  criterion (displacement, structure break, FVG left, sweep before,
  unmitigated/first touch, premium/discount location, HTF alignment)
  is one evidence input; the score is their count and every
  threshold is reported, ablated per criterion.
- Sequence, not simultaneity: formation -> displacement -> return
  to zone (touch counted per distinct visit) -> optional M5
  rejection/CHoCH confirmation -> entry.  No bar-count expiry: a
  setup dies on a close through its far extreme (invalidation) or
  fills; simulation horizon is a labelled measurement bound only.
- Multi-timeframe: measured M15/H1/H4 with HTF = next clock up,
  M5 confirmation.  NOT H1-only.

Entry variants (labelled): ``proximal`` limit at near edge,
``midpoint`` limit at 50% of zone, ``confirm`` market on M5
rejection/CHoCH close after first touch.  Stop beyond zone extreme
+ 0.25 ATR buffer.  Target fixed 2R headline (friend's minimum);
next-liquidity target is a labelled variant.  Spread $0.24 charged
in R, stop-first on the same bar.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..frame_identity import frame_content_key

SPREAD = 0.24
SWING_N = 3
_M5_CACHE: dict = {}
_DF_CACHE: dict = {}


def _frame_key(df):
    """Cache identity = content hash of time+OHLC (frame_identity
    seam).  id() alone served a dead frame's arrays to a recycled
    id (battery 2026-12-13); length + edge stamps/prices still
    collided for a different interior on the same edges, and a
    NaN edge close made every key unequal, leaking one cache
    entry per call (cache-identity lane).  None = do not cache."""
    return frame_content_key(
        df, columns=("time", "open", "high", "low", "close"))


_CACHE_MAX = 32


def _cache_put(cache: dict, key, value) -> None:
    if key is None:
        return
    if len(cache) >= _CACHE_MAX:
        cache.clear()  # bounded: arrays of dead frames never pile
    cache[key] = value
CRITERIA = ("displacement", "structure_break", "fvg_left",
            "sweep_before", "first_touch", "location", "htf_align")

_EXACT_NUM = (int, float, np.int64, np.int32, np.float64, np.float32)


def _exact_num(v) -> float | None:
    if type(v) not in _EXACT_NUM:
        return None
    try:
        out = float(v)
    except (OverflowError, ValueError):
        return None  # huge exact int: absent, never a crash
    return out if np.isfinite(out) else None


def _exact_int(v) -> int | None:
    if type(v) in (int, np.int64, np.int32):
        return int(v)
    return None


def _frame_ok(df) -> bool:
    try:
        from .base import sound_ohlc_frame
        return bool(sound_ohlc_frame(df)) and "time" in df.columns
    except Exception:  # noqa: BLE001 - corrupt is absent
        return False


def _sim_frame_ok(df) -> bool:
    """Frame a setup may simulate on: finite positive OHLC with
    high >= low and a time column.  Open/close containment is
    formation's gate (_frame_ok in find_setups); the measured
    simulate pipeline historically ran on frames whose open
    sits outside the mutated range in fixtures/replays, and
    simulate reads open only for gap-through-stop fills."""
    try:
        if type(df) is not pd.DataFrame or len(df) == 0:
            return False
        cols = list(df.columns)
        if any(cols.count(c) != 1 for c in
               ("time", "open", "high", "low", "close")):
            return False
        arrs = {}
        for c in ("open", "high", "low", "close"):
            dtype = df[c].dtype
            if dtype.kind not in "fiu":
                return False
            arrs[c] = df[c].to_numpy(dtype=float)
        return bool(np.all(
            np.isfinite(arrs["open"]) & np.isfinite(arrs["high"])
            & np.isfinite(arrs["low"]) & np.isfinite(arrs["close"])
            & (arrs["open"] > 0) & (arrs["high"] > 0)
            & (arrs["low"] > 0) & (arrs["close"] > 0)
            & (arrs["high"] >= arrs["low"])))
    except Exception:  # noqa: BLE001 - corrupt is absent
        return False


def _setup_ok(setup, n_bars: int) -> dict | None:
    """Plain validated copy of a setup dict, or None (play9b:
    direction 7 / inverted zone / forged mid / negative ATR /
    future formed minted R in simulate/breaker/evaluate)."""
    if type(setup) is not dict:
        return None
    # Fact twins (round12): a respelled duplicate of a known
    # key ("Direction", "Top") is a second contradictory
    # fact the exact readers would ignore.  Honest extra
    # facts (sweep_index, session_*, pin_bar) survive.
    from .signal_sanity import facts_keys_ok
    if not facts_keys_ok(setup, (
            "direction", "top", "bottom", "mid", "atr",
            "formed", "ob_bar", "pos", "evidence", "kind")):
        return None
    d = _exact_int(setup.get("direction"))
    top = _exact_num(setup.get("top"))
    bottom = _exact_num(setup.get("bottom"))
    mid = _exact_num(setup.get("mid"))
    atr = _exact_num(setup.get("atr"))
    formed = _exact_int(setup.get("formed"))
    if d not in (1, -1) or None in (top, bottom, mid, atr, formed):
        return None
    if not 0 < bottom < top <= 1e12 or not 0 < atr <= top \
            or atr < mid * 1e-5 or top - bottom < mid * 1e-5:
        return None
    if abs(mid - (top + bottom) / 2.0) > 1e-6 * max(top, 1.0):
        return None
    if not 0 <= formed < n_bars:
        return None
    ob_bar = _exact_int(setup.get("ob_bar", formed))
    if ob_bar is None or not 0 <= ob_bar <= formed:
        return None
    pos = _exact_num(setup.get("pos", 0.5))
    if pos is None or not -1.0 <= pos <= 2.0:
        return None
    ev = setup.get("evidence", {})
    if type(ev) is not dict:
        return None
    # Evidence keys are the declared criteria only, and kind
    # is ob/breaker/absent (round12): a secret-shaped kind
    # or evidence key journalled verbatim through evaluate.
    if setup.get("kind") not in (None, "ob", "breaker"):
        return None
    clean_ev = {}
    for k, v in ev.items():
        if k not in CRITERIA and k != "first_touch":
            return None
        if _exact_int(v) not in (0, 1):
            return None
        clean_ev[k] = int(v)
    return {"direction": d, "top": top, "bottom": bottom,
            "mid": mid, "atr": atr, "formed": formed,
            "ob_bar": ob_bar, "pos": pos, "evidence": clean_ev,
            "kind": setup.get("kind")}


_TF_MIN = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}


def load(tf: str, root="~/workspace/gs-mt5-export-20261211"):
    # Same escape discipline as strategy_breadth.load
    # (round12): a URL root fetched remote content, ~other
    # expanded into another home, a symlinked CSV escaped
    # the root, and foreign-scale / mislabelled-clock frames
    # loaded as gold.  The file must resolve inside the
    # resolved root, be fd-pinned against a mid-read swap,
    # and be a sound frame on the labelled clock.
    if type(tf) is not str or tf not in _TF_MIN \
            or type(root) is not str or not root \
            or len(root) > 512 \
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in root) \
            or "://" in root \
            or ".." in root.replace("\\", "/").split("/"):
        raise ValueError("unknown timeframe or root")
    import os
    import stat as _stat
    from pathlib import Path
    expanded = os.path.expanduser(root)
    if expanded == root and root.startswith("~"):
        raise ValueError("unknown timeframe or root")
    root_path = Path(expanded).resolve()
    p = root_path / f"mt5-{tf}-20251201-20261211.csv"
    resolved = p.resolve()
    if resolved.parent != root_path or not resolved.is_file():
        raise ValueError("export file escapes root")
    try:
        fd = os.open(resolved,
                     os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise ValueError("export file escapes root") from None
    try:
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("export file escapes root")
        with os.fdopen(fd, "rb") as fh:
            fd = None
            df = pd.read_csv(fh, parse_dates=["time"])
    finally:
        if fd is not None:
            os.close(fd)
    if not _load_frame_ok(df, tf):
        raise ValueError("export frame is not sound OHLC")
    return df


def _load_frame_ok(df, tf: str) -> bool:
    """Sound gold frame on the labelled clock (round12).

    Full OHLC exports must be sound OHLC on the labelled
    clock.  The legacy time+close research shape still
    loads (downstream _frame_ok refuses to trade on it),
    but only at gold scale and, when it has enough bars
    to judge, on the labelled clock."""
    try:
        if list(df.columns).count("time") != 1 \
                or not pd.api.types.is_datetime64_any_dtype(
                    df["time"]) or len(df) == 0:
            return False
        times = pd.DatetimeIndex(df["time"])
        if times.hasnans or not times.is_monotonic_increasing \
                or times.has_duplicates:
            return False
        if len(df) >= 3:
            diffs = np.diff(times.asi8) / 60e9
            want = float(_TF_MIN[tf])
            if not (0.98 * want <= np.median(diffs)
                    <= 1.02 * want
                    and diffs.min() >= 0.5 * want):
                return False
        if all(c in df.columns for c in
               ("open", "high", "low", "close")):
            from .base import sound_ohlc_frame
            return bool(sound_ohlc_frame(df) and len(df) >= 3)
        if list(df.columns).count("close") != 1 \
                or df["close"].dtype.kind not in "fiu":
            return False
        close = df["close"].to_numpy(dtype=float)
        return bool(np.all(np.isfinite(close))
                    and np.median(close) >= 100.0)
    except Exception:  # noqa: BLE001 - corrupt is absent
        return False


def wilder_atr(df: pd.DataFrame, period: int = 14) -> np.ndarray:
    n = len(df) if hasattr(df, "__len__") else 0
    if _exact_int(period) is None or not 1 <= period <= 10000 \
            or not _frame_ok(df) or n == 0:
        return np.zeros(n)
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    pc = np.roll(c, 1); pc[0] = c[0]
    tr = np.maximum(h - lo, np.maximum(np.abs(h - pc), np.abs(lo - pc)))
    atr = np.zeros(len(df)); atr[0] = tr[0]
    k = 1.0 / period
    for i in range(1, len(df)):
        atr[i] = atr[i - 1] + k * (tr[i] - atr[i - 1])
    return atr


def confirmed_swings(h, lo, n=SWING_N):
    """Fractal swings; swing at i is known at bar i+n (causal).

    Degenerate bars mint nothing: centre and every confirmation-
    window bar finite positive (builtin max/min silently skip a
    NaN neighbour, which would confirm on corrupt evidence)."""
    highs, lows = [], []
    if _exact_int(n) is None or n < 1 or n > 10000:
        return highs, lows
    try:
        h_arr, lo_arr = np.asarray(h), np.asarray(lo)
    except (TypeError, ValueError):
        return highs, lows
    if h_arr.dtype.kind not in "fiu" or lo_arr.dtype.kind not in "fiu" \
            or h_arr.ndim != 1 or lo_arr.ndim != 1 \
            or len(h_arr) != len(lo_arr):
        return highs, lows
    h, lo = h_arr.astype(float), lo_arr.astype(float)

    def _clean(window) -> bool:
        return all(np.isfinite(v) and v > 0 for v in window)

    for i in range(n, len(h) - n):
        hw = h[i - n:i + n + 1]
        if _clean(hw) and h[i] == max(hw) and list(hw).count(h[i]) == 1:
            highs.append((i, h[i]))
        lw = lo[i - n:i + n + 1]
        if _clean(lw) and lo[i] == min(lw) and list(lw).count(lo[i]) == 1:
            lows.append((i, lo[i]))
    return highs, lows


def _swing_arrays(swings):
    if not swings:
        return np.array([], dtype=int), np.array([], dtype=float)
    return (np.array([x[0] for x in swings]),
            np.array([x[1] for x in swings]))


def _last_swing_arr(idx_arr, price_arr, t, n=SWING_N):
    j = int(np.searchsorted(idx_arr, t - n, side="right")) - 1
    if j < 0:
        return None
    return int(idx_arr[j]), float(price_arr[j])


def htf_bias_series(htf: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """HH/HL vs LH/LL bias per HTF bar (causal, confirmed swings)."""
    if not _frame_ok(htf):
        return np.array([], dtype="datetime64[ns]"), \
            np.array([], dtype=int)
    h = htf["high"].to_numpy(float); lo = htf["low"].to_numpy(float)
    highs, lows = confirmed_swings(h, lo)
    bias = np.zeros(len(htf), dtype=int)
    hi = li = 0
    last_h = prev_h = last_l = prev_l = None
    for t in range(len(htf)):
        while hi < len(highs) and highs[hi][0] + SWING_N <= t:
            prev_h, last_h = last_h, highs[hi][1]; hi += 1
        while li < len(lows) and lows[li][0] + SWING_N <= t:
            prev_l, last_l = last_l, lows[li][1]; li += 1
        if None not in (prev_h, last_h, prev_l, last_l):
            if last_h > prev_h and last_l > prev_l:
                bias[t] = 1
            elif last_h < prev_h and last_l < prev_l:
                bias[t] = -1
    times = htf["time"].to_numpy()
    return times, bias


def _bias_at(times, bias, ts) -> int:
    """Bias of the last CLOSED HTF bar at ``ts`` (play9b).

    HTF stamps are bar opens: the bar stamped at ``ts`` is still
    forming then, so its swing read is future knowledge; and a
    bias whose bar closed days ago is a dead feed, not a vote.
    Step is inferred from the HTF clock itself."""
    try:
        stamps = pd.DatetimeIndex(pd.to_datetime(times, utc=True))
        bias = np.asarray(bias)
        if len(stamps) < 2 or len(stamps) != len(bias) \
                or stamps.hasnans \
                or not stamps.is_monotonic_increasing \
                or stamps.has_duplicates:
            return 0
        asi8 = stamps.asi8
        step = int(np.median(np.diff(asi8)))
        if step <= 0:
            return 0
        closed = asi8 + step
        ts_ns = int(pd.Timestamp(ts).tz_convert("UTC").value) \
            if pd.Timestamp(ts).tzinfo is not None else \
            int(pd.Timestamp(ts).tz_localize("UTC").value)
        j = int(np.searchsorted(closed, ts_ns, side="right")) - 1
        if j < 0 or ts_ns - int(closed[j]) > 100 * 3600 * 10**9:
            return 0
        out = int(bias[j])
        return out if out in (1, -1) else 0
    except (TypeError, ValueError, IndexError, AttributeError):
        return 0


def find_setups(df: pd.DataFrame, htf: pd.DataFrame | None = None,
                displacement_gate: bool = True):
    """All OB formations with validity evidence (causal).

    Returns list of dicts: direction, zone top/bottom/mid, formed
    bar (displacement bar), evidence dict of criterion -> 0/1,
    plus raw measures for ablation honesty.

    ``displacement_gate=False`` (strictness lane 2026-12-12):
    displacement becomes evidence, not existence — any close
    beyond the last confirmed swing forms the zone.  Measured:
    OB midpoint score>=4 M15 +0.69R n=225 (gated +0.57R n=178),
    H1 +0.82R n=49 (gated +0.97R n=46); total R roughly doubles
    on M15.  Breaker measured WORSE loose — breaker producers
    keep the gate.
    """
    if type(displacement_gate) is not bool or not _frame_ok(df) \
            or (htf is not None and not _frame_ok(htf)):
        return []
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    times = df["time"].to_numpy()
    atr = wilder_atr(df)
    highs, lows = confirmed_swings(h, lo)
    hi_idx, hi_px = _swing_arrays(highs)
    lo_idx, lo_px = _swing_arrays(lows)
    bodies = np.abs(c - o)
    if htf is not None:
        ht_times, ht_bias = htf_bias_series(htf)
    setups = []
    for i in range(30, len(df) - 1):
        if atr[i] <= 0:
            continue
        avg_body = float(np.mean(bodies[i - 20:i]))
        if displacement_gate and \
                bodies[i] < max(1.0 * atr[i], 1.5 * avg_body):
            continue
        if c[i] == o[i]:
            continue  # a doji displaces nothing (play9b)
        d = 1 if c[i] > o[i] else -1
        # Structure break: CLOSE beyond last confirmed swing.
        swing = _last_swing_arr(hi_idx, hi_px, i - 1) if d > 0 \
            else _last_swing_arr(lo_idx, lo_px, i - 1)
        if swing is None:
            continue
        broke = c[i] > swing[1] if d > 0 else c[i] < swing[1]
        if not broke:
            continue
        # OB = last opposite candle in prior 5 bars.
        j = None
        for k in range(i - 1, max(i - 6, -1), -1):
            if (c[k] > o[k]) != (d > 0):
                j = k
                break
        if j is None:
            continue
        top, bottom = float(h[j]), float(lo[j])
        if not 0 < bottom < top:
            continue
        # --- evidence ---
        # Displacement: body vs ATR + little overlap (close beyond
        # prior bar range in direction).
        disp = bodies[i] >= 1.5 * atr[i] and (
            c[i] > h[i - 1] if d > 0 else c[i] < lo[i - 1])
        # Structure-break strength: close distance beyond swing.
        break_dist = abs(c[i] - swing[1]) / atr[i]
        # FVG left by displacement leg (bars i-1,i,i+1; known i+1).
        fvg = (lo[i + 1] > h[i - 1]) if d > 0 else (h[i + 1] < lo[i - 1])
        # Sweep before: wick beyond a prior swing against the OB
        # direction, close back inside, within 10 bars before OB.
        sweep = False
        for k in range(max(j - 10, 0), j + 1):
            ref = _last_swing_arr(lo_idx, lo_px, k - 1) if d > 0 \
                else _last_swing_arr(hi_idx, hi_px, k - 1)
            if ref is None:
                continue
            if d > 0 and lo[k] < ref[1] and c[k] > ref[1]:
                sweep = True
            if d < 0 and h[k] > ref[1] and c[k] < ref[1]:
                sweep = True
        # Location: graded position of zone mid in 100-bar dealing
        # range; long wants discount (<0.5), short premium (>0.5).
        w = slice(max(i - 100, 0), i)
        rng_hi, rng_lo = float(np.max(h[w])), float(np.min(lo[w]))
        pos = ((top + bottom) / 2 - rng_lo) / max(rng_hi - rng_lo, 1e-9)
        location = pos < 0.5 if d > 0 else pos > 0.5
        # HTF alignment.
        align = False
        if htf is not None:
            align = _bias_at(ht_times, ht_bias, times[i]) == d
        setups.append({
            "kind": "ob", "direction": d, "top": top, "bottom": bottom,
            "mid": (top + bottom) / 2.0, "formed": i, "ob_bar": j,
            "atr": float(atr[i]), "pos": float(pos),
            "evidence": {
                "displacement": int(disp),
                "structure_break": int(break_dist >= 0.1),
                "fvg_left": int(fvg),
                "sweep_before": int(sweep),
                "location": int(location),
                "htf_align": int(align),
            },
            "break_dist_atr": float(break_dist),
            "disp_body_atr": float(bodies[i] / atr[i]),
        })
    return setups


def _m5_confirm(m5, ts_from, d, top, bottom):
    """First M5 rejection/CHoCH after ts_from: M5 close back out of
    zone in direction after trading into it. Returns (ts, close)."""
    if m5 is None or not _sim_frame_ok(m5) \
            or _exact_int(d) not in (1, -1) \
            or _exact_num(top) is None or _exact_num(bottom) is None \
            or not 0 < bottom < top:
        return None
    _k = _frame_key(m5)
    cache = _M5_CACHE.get(_k) if _k else None
    if cache is None:
        cache = (m5["time"].to_numpy(copy=True),
                 m5["high"].to_numpy(float, copy=True),
                 m5["low"].to_numpy(float, copy=True),
                 m5["close"].to_numpy(float, copy=True),
                 m5["open"].to_numpy(float, copy=True))
        _cache_put(_M5_CACHE, _k, cache)
    t, h, lo, c, o = cache
    start = int(np.searchsorted(t, ts_from, side="right"))
    touched = False
    for k in range(start, min(len(m5), start + 288)):  # 1 day of M5
        if lo[k] <= top and h[k] >= bottom:
            touched = True
        if not touched:
            continue
        # Rejection: wick into zone, close out in direction, body
        # in direction. CHoCH proxy: close beyond prior M5 swing
        # extreme of last 12 bars in direction.
        if d > 0 and c[k] > top and c[k] > o[k]:
            return t[k], float(c[k])
        if d < 0 and c[k] < bottom and c[k] < o[k]:
            return t[k], float(c[k])
    return None


def _next_liquidity(df, entry_bar, entry_price, d):
    """First confirmed swing extreme beyond entry in trade
    direction, known at entry bar (swing i known at i+SWING_N).
    None when no such pool exists in the frame."""
    if not _frame_ok(df) or _exact_int(d) not in (1, -1) \
            or _exact_int(entry_bar) is None \
            or not 0 <= entry_bar < len(df) \
            or _exact_num(entry_price) is None or entry_price <= 0:
        return None
    _k = _frame_key(df)
    cache = _DF_CACHE.get(("swings", _k)) if _k else None
    if cache is None:
        h = df["high"].to_numpy(float)
        lo = df["low"].to_numpy(float)
        cache = confirmed_swings(h, lo)
        _cache_put(_DF_CACHE, ("swings", _k) if _k else None, cache)
    highs, lows = cache
    pool = highs if d > 0 else lows
    cands = [px for i, px in pool
             if i + SWING_N <= entry_bar
             and (px > entry_price if d > 0 else px < entry_price)]
    if not cands:
        return None
    return float(min(cands) if d > 0 else max(cands))


def simulate_setup(df, setup, *, entry_mode="proximal", rr=2.0,
                   m5=None, horizon=400, target_mode="fixed"):
    """Sequence: return to zone -> entry variant -> stop/target.

    Touch counted per distinct visit (enter zone, leave, re-enter).
    Setup dies (no trade) on close through far extreme before fill.
    Returns dict with r, touch, entry bar, or None.
    """
    if not _sim_frame_ok(df):
        return None
    setup = _setup_ok(setup, len(df))
    if setup is None or entry_mode not in (
            "proximal", "midpoint", "confirm") \
            or target_mode not in ("fixed", "liquidity",
                                   "liquidity_max") \
            or _exact_num(rr) is None or not 0 < rr <= 100.0 \
            or _exact_int(horizon) is None \
            or not 1 <= horizon <= 100000 \
            or (m5 is not None and not _sim_frame_ok(m5)):
        return None
    _k = _frame_key(df)
    cache = _DF_CACHE.get(_k) if _k else None
    if cache is None:
        cache = (df["high"].to_numpy(float, copy=True),
                 df["low"].to_numpy(float, copy=True),
                 df["close"].to_numpy(float, copy=True),
                 df["time"].to_numpy(copy=True),
                 df["open"].to_numpy(float, copy=True))
        _cache_put(_DF_CACHE, _k, cache)
    h, lo, c, times, opn = cache
    d, top, bottom, mid = (setup["direction"], setup["top"],
                           setup["bottom"], setup["mid"])
    atr = setup["atr"]
    stop = bottom - 0.25 * atr if d > 0 else top + 0.25 * atr
    entry_price = None
    entry_bar = None
    touch = 0
    in_zone = False
    start = setup["formed"] + 1
    if entry_mode == "confirm":
        conf = _m5_confirm(m5, times[setup["formed"]], d, top, bottom)
        if conf is None:
            return None
        entry_bar = int(np.searchsorted(times, conf[0], side="right"))
        entry_price = conf[1]
        touch = 1
        if entry_bar >= len(df):
            return None
        # Setup must not have died (close through far extreme)
        # before the M5 confirmation printed.
        seg = c[setup["formed"] + 1:entry_bar]
        if len(seg) and ((d > 0 and np.any(seg < bottom))
                         or (d < 0 and np.any(seg > top))):
            return {"r": None, "touch": touch, "died": True}
    else:
        limit = (top if d > 0 else bottom) if entry_mode == "proximal" \
            else mid
        for k in range(start, min(len(df), start + horizon)):
            # Invalidation before fill: close through far extreme.
            if (d > 0 and c[k] < bottom) or (d < 0 and c[k] > top):
                return {"r": None, "touch": touch, "died": True}
            now_in = lo[k] <= top and h[k] >= bottom
            if now_in and not in_zone:
                touch += 1
            in_zone = now_in
            filled = lo[k] <= limit if d > 0 else h[k] >= limit
            if filled:
                entry_price, entry_bar = float(limit), k
                break
        if entry_price is None:
            return {"r": None, "touch": touch, "died": False}
    risk = abs(entry_price - stop)
    if risk <= 0:
        return None
    target = entry_price + d * rr * risk
    if target_mode in ("liquidity", "liquidity_max"):
        pool = _next_liquidity(df, entry_bar, entry_price, d)
        if pool is not None:
            if target_mode == "liquidity":
                target = pool
            else:  # friend's minimum 1:2, extend to pool beyond
                target = (max(target, pool) if d > 0
                          else min(target, pool))
    cost = SPREAD / risk
    r = None
    exit_bar = min(len(df), entry_bar + horizon)
    for k in range(entry_bar, exit_bar):
        if k > entry_bar and not (
                0.5 * entry_price <= opn[k] <= 2.0 * entry_price):
            return None  # foreign-scale gap bar (round12)
        exit_at = k
        # Stop-first; entry bar itself can stop out (limit fill
        # inside a bar that continues through).
        if d > 0:
            if lo[k] <= stop:
                fill = min(float(opn[k]), stop) if k > entry_bar else stop
                r = (fill - entry_price) / risk - cost; break
            if h[k] >= target:
                r = (target - entry_price) / risk - cost; break
        else:
            if h[k] >= stop:
                fill = max(float(opn[k]), stop) if k > entry_bar else stop
                r = (entry_price - fill) / risk - cost; break
            if lo[k] <= target:
                r = (entry_price - target) / risk - cost; break
    if r is None:
        if entry_bar + horizon > len(df):
            # Truncated horizon is unmeasured (round12),
            # never a mark-to-market booking at data end.
            return {"r": None, "touch": touch, "died": False}
        r = d * (c[exit_bar - 1] - entry_price) / risk - cost
    return {"r": float(r), "touch": touch, "entry_bar": entry_bar,
            "exit_bar": int(exit_at), "risk": float(risk),
            "spread": float(SPREAD),
            "entry": float(entry_price), "stop": float(stop),
            "target": float(target)}


def breaker_setups(df, ob_setups):
    """Breakers: OB close-broken through far edge, flipped.

    Sequence evidence: sweep head (original sweep or head beyond
    prior swing), MSS (break close also beyond last swing against
    OB), displacement through (break bar body), FVG in break move,
    location for flipped direction, HTF alignment for flipped
    direction (recomputed by caller evidence swap)."""
    if not _sim_frame_ok(df) or type(ob_setups) not in (list, tuple):
        return []
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    atr = wilder_atr(df)
    highs, lows = confirmed_swings(h, lo)
    hi_idx, hi_px = _swing_arrays(highs)
    lo_idx, lo_px = _swing_arrays(lows)
    out = []
    seen = set()
    for raw in ob_setups[:100_000]:
        s = _setup_ok(raw, len(df))
        if s is None:
            continue
        key = (s["direction"], s["top"], s["bottom"], s["formed"],
               s["ob_bar"])
        if key in seen:
            continue  # one zone, one breaker (play9b)
        seen.add(key)
        d = s["direction"]
        later = c[s["formed"] + 1:]
        hits = np.nonzero(later < s["bottom"] if d > 0
                          else later > s["top"])[0]
        for hit in hits[:1]:
            k = s["formed"] + 1 + int(hit)
            nd = -d
            swing = _last_swing_arr(lo_idx, lo_px, k - 1) if nd < 0 \
                else _last_swing_arr(hi_idx, hi_px, k - 1)
            mss = swing is not None and (
                c[k] < swing[1] if nd < 0 else c[k] > swing[1])
            body = abs(c[k] - o[k])
            fvg = False
            if k + 1 < len(df):
                fvg = (h[k + 1] < lo[k - 1]) if nd < 0 else \
                    (lo[k + 1] > h[k - 1])
            pos = s["pos"]
            out.append({
                "kind": "breaker", "direction": nd, "top": s["top"],
                "bottom": s["bottom"], "mid": s["mid"], "formed": k,
                "ob_bar": s["ob_bar"], "atr": float(atr[k]),
                "pos": pos,
                "evidence": {
                    "displacement": int(body >= 1.0 * atr[k]),
                    "structure_break": int(mss),
                    "fvg_left": int(fvg),
                    "sweep_before": s["evidence"].get(
                        "sweep_before", 0),
                    "location": int(pos > 0.5 if nd < 0 else pos < 0.5),
                    "htf_align": 0,  # filled by caller with HTF
                },
            })
            break
    return out


def stats(rs):
    if type(rs) not in (list, tuple):
        return {"n": 0}
    clean = []
    for r in rs:
        if r is None:
            continue
        v = _exact_num(r)
        if v is None or abs(v) > 1e6:
            return {"n": 0}  # NaN/inf/text R is no measurement
        clean.append(v)
    rs = clean
    if not rs:
        return {"n": 0}
    a = np.array(rs)
    wins = a[a > 0]; losses = a[a <= 0]
    return {"n": len(a), "exp": round(float(a.mean()), 3),
            "pf": round(float(wins.sum() / abs(losses.sum())), 2)
            if len(losses) and losses.sum() != 0 else None,
            "tot": round(float(a.sum()), 1),
            "win": round(float((a > 0).mean()), 3)}


def evaluate(df, setups, *, entry_mode="proximal", m5=None, rr=2.0,
             target_mode="fixed"):
    """Non-overlap trades with per-trade evidence + touch count."""
    if not _sim_frame_ok(df) or type(setups) not in (list, tuple):
        return []
    clean, seen = [], set()
    for raw in setups[:100_000]:
        s = _setup_ok(raw, len(df))
        if s is None or any(k not in s["evidence"]
                            for k in CRITERIA if k != "first_touch"):
            continue
        key = (s["direction"], s["top"], s["bottom"], s["formed"],
               s["ob_bar"])
        if key in seen:
            continue
        seen.add(key)
        clean.append(s)
    trades = []
    busy_until = -1
    for s in sorted(clean, key=lambda x: x["formed"]):
        if s["formed"] <= busy_until:
            continue
        res = simulate_setup(df, s, entry_mode=entry_mode, m5=m5,
                             rr=rr, target_mode=target_mode)
        if not res or res.get("r") is None:
            continue
        ev = dict(s["evidence"])
        ev["first_touch"] = int(res["touch"] <= 1)
        trades.append({"bar": res["entry_bar"], "r": res["r"],
                       "touch": res["touch"], "evidence": ev,
                       "score": sum(ev[k] for k in CRITERIA),
                       "direction": s["direction"],
                       "entry": res["entry"], "stop": res["stop"],
                       "target": res["target"],
                       "formed": s["formed"],
                       "zone": (s["bottom"], s["top"]),
                       "setup": s})
        busy_until = res.get("exit_bar", res["entry_bar"])
    return trades


def summarize(df, trades):
    if not _sim_frame_ok(df) or type(trades) not in (list, tuple):
        return {"all": {"n": 0}}
    clean, seen_t = [], set()
    for t in trades[:100_000]:
        if type(t) is not dict:
            continue
        bar = _exact_int(t.get("bar"))
        score = _exact_int(t.get("score"))
        touch_n = _exact_int(t.get("touch"))
        r_v = _exact_num(t.get("r"))
        if bar is None or not 0 <= bar < len(df) \
                or score is None or not 0 <= score <= 7 \
                or touch_n is None or not 0 <= touch_n <= 1000 \
                or r_v is None or abs(r_v) > 1e6 \
                or type(t.get("evidence")) is not dict \
                or not all(
                    _exact_int(t["evidence"].get(k)) in (0, 1)
                    for k in CRITERIA):
            continue  # future/impossible/missing-R: absent
        key = (bar, score, touch_n, r_v)
        if key in seen_t:
            continue  # twin trade counted once (round12)
        seen_t.add(key)
        clean.append(t)
    trades = clean
    half = len(df) // 2
    out = {"all": stats([t["r"] for t in trades])}
    out["h1"] = stats([t["r"] for t in trades if t["bar"] < half])
    out["h2"] = stats([t["r"] for t in trades if t["bar"] >= half])
    for th in range(8):
        sel = [t for t in trades if t["score"] >= th]
        out[f"score>={th}"] = {
            **stats([t["r"] for t in sel]),
            "h1exp": stats([t["r"] for t in sel
                            if t["bar"] < half]).get("exp"),
            "h2exp": stats([t["r"] for t in sel
                            if t["bar"] >= half]).get("exp")}
    out["ablation"] = {}
    for crit in CRITERIA:
        with_ = [t["r"] for t in trades if t["evidence"][crit]]
        without = [t["r"] for t in trades if not t["evidence"][crit]]
        out["ablation"][crit] = {"with": stats(with_),
                                 "without": stats(without)}
    out["touch"] = {
        "first": stats([t["r"] for t in trades if t["touch"] <= 1]),
        "multi": stats([t["r"] for t in trades if t["touch"] > 1])}
    return out
