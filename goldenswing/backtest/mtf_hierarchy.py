"""Real multi-timeframe backtest — ALL timeframes, ONE hierarchy.

Runs the SAME :func:`goldenswing.live.hierarchy.evaluate_hierarchy`
the live loop uses (shared code — no lookalike second implementation)
over historical bars, one position at a time.  The hierarchy is the
D1 -> H4 -> H1 -> session-entry-clock chain; a bar that fails any leg
never trades.  Reports per-leg stats (how often each gate blocks)
and per-timeframe contribution (by entry clock / session / QM leg).

METHOD (causal, closed bars only)
---------------------------------
- Frames: H1 (base), H4 + D1 resampled from H1 (honest aggregation
  of closed bars), M15 + M5 from their CSVs, M30 resampled from M15.
  All frames are sliced to their intersection window.
- Per H1 bar ``i``: every TF is sliced to bars that had CLOSED by the
  H1 bar's close (see ``hierarchy._causal_window``); the verdict at
  ``i`` uses exactly the bars the live loop would have held.
- AMD phase comes from the real ``features/phases.py`` machine run
  over H1 (tag only, never a veto).  If the phase machine fails,
  ``amd_phase`` is ``"unknown"`` — never faked.
- QM touches come from the real ``QMM5Playbook`` batch scan over M5
  (annotation only — QM never gates, never fires standalone).
- Entry: next H1 bar's open, only if still inside the H4 POI band
  (a gap out of the POI skips the trade instead of chasing it).
  Risk is recomputed from the actual fill; target is the hierarchy's
  pool target with the 2R floor re-measured from the fill.
- Exit: stop wins same-bar ties, then target, then a 72-H1-bar time
  stop.  Cost in R exactly as the harness does it.
- Hard veto is OFF (``evaluate_hierarchy`` never enables it).

$12 HONESTY: same two ledgers as ``mtf12.py`` — fractional-unit R
accounting (strategy quality, NOT a claim OANDA would fill it) and
the ``oanda_1unit_feasible`` flag per trade.  Dollar P&L is
``total_R * risk_money`` — tiny by design, reported as-is.

CLI:
    python -m goldenswing.backtest.mtf_hierarchy [--h1 CSV] [--m15 CSV]
        [--m5 CSV] [--balance 12] [--risk-pct 0.01] [--max-bars N]
        [--swing-n 3]
"""
from __future__ import annotations

import argparse
from collections import Counter

import pandas as pd

from ..entry.validator import confirm_at_poi
from ..live.hierarchy import STACK_TFS, TF_MINUTES, TimeframeStack, evaluate_hierarchy
from ..live.volume import volume_features
from .harness import _fin, _int_ok, _plain_dict, _vocab_key
from .mtf12 import (
    MAX_BAND_REL,
    MIN_RISK_ABS,
    MIN_RISK_REL,
    _check_partition,
    _check_subset,
    _check_summary,
    _check_tz,
    _geometry_ok,
    _secret_shaped,
    _spacing_ok,
    _summarize,
    load_ohlc_csv,
    resample_bars,
)


def _check_ohlc(name: str, frame) -> None:
    """Named refusal for a frame the hierarchy cannot honestly
    read: not a DataFrame, no DatetimeIndex, NaT/duplicated stamps,
    missing OHLC columns, or non-finite/non-positive/non-numeric
    OHLC (an inf high used to mint target fills, a NaN close booked
    NaN R).  Empty is allowed only where the caller says so (M5
    absent); geometry (body inside range) is NOT required —
    synthetic stacks legitimately jump."""
    if not isinstance(frame, pd.DataFrame) \
            or not isinstance(frame.index, pd.DatetimeIndex) \
            or frame.index.isna().any() \
            or frame.index.has_duplicates:
        raise ValueError(f"{name} frame needs bars on a deduplicated, "
                         f"NaT-free DatetimeIndex")
    if not len(frame):
        return
    cols = ("open", "high", "low", "close")
    if any(c not in frame.columns for c in cols) \
            or frame.columns.duplicated().any():
        raise ValueError(f"{name} frame is missing OHLC columns")
    for c in cols:
        if frame[c].dtype.kind not in "fiu":
            raise ValueError(f"{name} {c} is not numeric")
        vals = frame[c].to_numpy(dtype=float)
        if not (pd.notna(vals).all()
                and (vals > 0).all()
                and (vals != float("inf")).all()):
            raise ValueError(f"{name} {c} has corrupt bars")
    if not _geometry_ok(frame):
        # Body outside [low, high] (low above the open) minted
        # target fills from bars that cannot exist.
        raise ValueError(f"{name} frame has impossible-geometry bars")


def _resample_bars(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Aggregate a finer frame into coarser ``tf`` bars — the shared
    mtf12 seam (close-stamped output, corrupt bars absent, finer-TF
    resampling refused).  This module used to carry a duplicate
    implementation that minted inf HTF highs from corrupt bars."""
    return resample_bars(df, tf)


TIME_STOP_BARS = 72          # H1 bars, harness parity
WINDOW = 300                 # rolling window per TF passed to evaluate
COST_PER_OZ = 0.45
RISK_PCT = 0.01

#: Stamp conventions for the production frames: resampled frames
#: (H4/D1 from H1, M30 from M15) are CLOSE-stamped; CSV-native frames
#: (H1/M15/M5) are OPEN-stamped.  See hierarchy.evaluate_hierarchy.
PRODUCTION_STAMPS: dict[str, str] = {
    "H4": "close", "D1": "close", "M30": "close",
}


# ------------------------------------------------------------------ frames
def build_hierarchy_frames(h1: pd.DataFrame, m15: pd.DataFrame,
                           m5: pd.DataFrame | None = None
                           ) -> dict[str, pd.DataFrame]:
    """Full stack from the OANDA CSVs: H4/D1 resampled from H1, M30
    resampled from M15, M5 from its file when supplied.  Everything
    is sliced to the intersection window (M5 starts 2026-04-01, so a
    full-stack run covers 2026-04 -> 2026-10).

    Stamp conventions: CSV-native frames (H1/M15/M5) are OPEN-stamped;
    resampled frames (H4/D1/M30) are CLOSE-stamped — see
    ``PRODUCTION_STAMPS`` and ``hierarchy.evaluate_hierarchy``.
    """
    supplied = [f for f in (h1, m15, m5) if f is not None]
    if len({id(f) for f in supplied}) != len(supplied):
        raise ValueError(
            "same frame object aliased under two timeframes")
    for name, frame in (("H1", h1), ("M15", m15), ("M5", m5)):
        if frame is not None:
            if not isinstance(frame, pd.DataFrame) or not len(frame):
                raise ValueError(
                    f"{name} frame needs bars on a DatetimeIndex")
            _check_ohlc(name, frame)
    tz = {str(f.index.tz) for f in (h1, m15, m5) if f is not None}
    if len(tz) > 1:
        raise ValueError(f"hierarchy frames mix timezones: {sorted(tz)}")
    for name, frame in (("H1", h1), ("M15", m15), ("M5", m5)):
        if frame is not None and not _spacing_ok(frame, name):
            raise ValueError(
                f"{name} frame spacing does not match its label")
    h1 = h1[~h1.index.duplicated(keep="last")].sort_index()
    m15 = m15[~m15.index.duplicated(keep="last")].sort_index()
    # Provenance reset BEFORE resampling: supplied frames are
    # CSV-native/open-stamped whatever attrs claim — a forged
    # "close" stamp must neither enter the stack nor block the
    # honest aggregation of the native bars (bt8b).
    h1.attrs["stamp"] = "open"
    m15.attrs["stamp"] = "open"
    frames: dict[str, pd.DataFrame] = {"H1": h1}
    frames["H4"] = _resample_bars(h1, "H4")
    frames["D1"] = _resample_bars(h1, "D1")
    frames["M15"] = m15
    frames["M30"] = _resample_bars(m15, "M30")
    if m5 is not None:
        frames["M5"] = m5[~m5.index.duplicated(keep="last")].sort_index()
    for tf in ("H1", "M15", "M5"):
        if tf in frames:
            # Provenance: CSV-native frames are OPEN-stamped.  A
            # caller-set attrs["stamp"]="close" on native bars
            # put the future HTF bar into the stack (lookahead);
            # only the resampled H4/D1/M30 carry close stamps.
            frames[tf].attrs["stamp"] = "open"
    # Intersection window across all supplied frames.  A disjoint
    # or degenerate intersection used to return all-empty frames
    # that crashed (or silently evaluated nothing) downstream.
    nonempty = {tf: f for tf, f in frames.items() if len(f)}
    if not nonempty:
        raise ValueError("no usable bars in any hierarchy frame")
    start = max(f.index[0] for f in nonempty.values())
    end = min(f.index[-1] for f in nonempty.values())
    if start > end:
        raise ValueError("hierarchy frames do not overlap in time")
    out = {}
    for tf, f in frames.items():
        sliced = f.loc[(f.index >= start) & (f.index <= end)]
        sliced.attrs.update(f.attrs)
        out[tf] = sliced
    empty = [tf for tf, f in out.items() if not len(f)]
    if empty:
        raise ValueError(f"hierarchy intersection leaves {empty} empty")
    return out


def _closed_slice(frame: pd.DataFrame, tf: str,
                  h1_close: pd.Timestamp, stamp: str = "open"
                  ) -> pd.DataFrame:
    """Bars of ``frame`` closed by ``h1_close``.

    ``stamp="open"`` (CSV-native): open + TF <= close.
    ``stamp="close"`` (resampled): stamp <= close.
    ``searchsorted`` keeps this O(log n) per bar — a boolean mask
    over the full frame per H1 bar would be quadratic.
    """
    if stamp not in ("open", "close"):
        raise ValueError(f"unknown stamp convention {stamp!r}")
    if not isinstance(frame, pd.DataFrame) or not len(frame) \
            or not isinstance(frame.index, pd.DatetimeIndex):
        return frame.iloc[0:0] if isinstance(frame, pd.DataFrame) \
            else pd.DataFrame()
    try:
        close = pd.Timestamp(h1_close)
    except (ValueError, TypeError, OverflowError):
        return frame.iloc[0:0]
    if pd.isna(close):
        return frame.iloc[0:0]
    if stamp == "close":
        cutoff = close
    else:
        if tf not in TF_MINUTES:
            raise ValueError(f"unknown TF {tf!r}")
        cutoff = close - pd.Timedelta(minutes=TF_MINUTES[tf])
    try:
        pos = int(frame.index.searchsorted(cutoff, side="right"))
    except TypeError:
        return frame.iloc[0:0]  # tz mismatch: absent, never guessed
    return frame.iloc[:pos]


def _amd_phases(h1: pd.DataFrame) -> list[str]:
    """AMD phase per H1 bar from the real phases machine (tag only).

    Returns ``["unknown", ...]`` on any failure — a missing tag is
    more honest than a faked phase.
    """
    try:
        from ..features.config import FeatureConfig
        from ..features.phases import compute as phases_compute
        from ..reader.reader import MarketReader
        states = MarketReader().read(h1)
        out = phases_compute(h1, states, FeatureConfig())
        phases = [str(p.phase) for p in out]
        if len(phases) != len(h1):
            return ["unknown"] * len(h1)
        return phases
    except Exception:
        return ["unknown"] * len(h1)


def _qm_touches(m5: pd.DataFrame | None) -> list[dict]:
    """QM touches on M5 from the real playbook batch scan (annotation).

    Returns ``[{touch_ts, direction, qm_level, head, neckline}]``
    sorted by time.  Empty on any failure — QM is annotation, so a
    failed scan degrades to ``qm_absent``, never to a crash.
    """
    if m5 is None or len(m5) < 30:
        return []
    try:
        from ..playbooks.base import EngineContext
        from ..playbooks.qm_m5 import QMM5Playbook
        ctx = EngineContext(df=m5, states=[], years=0.0,
                            instrument="XAUUSD")
        touches = []
        for cand in QMM5Playbook().candidates(ctx):
            lc = dict(getattr(cand.outcome.signal, "live_context",
                              None) or {})
            touches.append({
                "touch_ts": m5.index[cand.signal_index],
                "direction": int(cand.direction),
                "qm_level": lc.get("qm_level"),
                "head": lc.get("head"),
                "neckline": lc.get("neckline"),
            })
        return sorted(touches, key=lambda t: t["touch_ts"])
    except Exception:
        return []


def _latest_qm_touch(touches: list[dict], asof: pd.Timestamp
                     ) -> dict | None:
    """Latest QM touch at/before ``asof`` (causal: future touches are
    invisible), or None."""
    try:
        asof_ts = pd.Timestamp(asof)
    except (ValueError, TypeError, OverflowError):
        return None
    if pd.isna(asof_ts):
        return None
    best = None
    best_ts = None
    for touch in touches or []:
        if not isinstance(touch, dict):
            continue
        try:
            ts = pd.Timestamp(touch.get("touch_ts"))
        except (ValueError, TypeError, OverflowError):
            continue
        if pd.isna(ts) or ts > asof_ts:
            continue  # future touches are invisible, wherever they sit
        if best_ts is None or ts >= best_ts:
            best, best_ts = touch, ts
    return best


# -------------------------------------------------------------------- core
def run_hierarchy_backtest(frames: dict[str, pd.DataFrame], *,
                           swing_n: int = 3,
                           start_balance: float = 12.0,
                           cost_per_oz: float = COST_PER_OZ,
                           risk_pct: float = RISK_PCT,
                           time_stop_bars: int = TIME_STOP_BARS,
                           window: int = WINDOW,
                           max_bars: int | None = None,
                           stamps: dict | None = None) -> dict:
    """Run the shared hierarchy over the H1 frame.

    ``frames`` needs H1 + every other stack TF (use
    :func:`build_hierarchy_frames`).  ``stamps`` maps TF ->
    "open" | "close" and overrides the per-frame ``attrs["stamp"]``
    convention (resampled frames are close-stamped, native frames
    open-stamped; production runs may pass ``PRODUCTION_STAMPS``).  Returns the trade book plus per-leg gate
    stats, per-timeframe contribution, and the per-bar verdict log
    (``verdicts``) the live/backtest parity test reads.
    """
    if not isinstance(frames, dict):
        raise ValueError("frames must be a dict of TF frames")  # noqa: TRY004
    frames = dict(frames)       # plain snapshot of the mapping
    if len({id(f) for f in frames.values()}) != len(frames):
        raise ValueError(
            "same frame object aliased under two timeframes")
    unknown = [tf for tf in frames if tf not in STACK_TFS]
    if unknown:
        raise ValueError(f"unknown timeframe frame {unknown[0]!r}")
    missing = [tf for tf in STACK_TFS if tf not in frames]
    if missing:
        raise ValueError(f"missing frames for TFs {missing}; call "
                         f"build_hierarchy_frames first")
    # Degenerate economics used to book trades anyway: NaN/negative
    # cost minted or poisoned R, negative balance sign-flipped the
    # dollar ledger, time_stop<=0 exited before entry, window<=0
    # evaluated on empty stacks, max_bars<0 silently truncated.
    bal, risk_f, cost_f = (_fin(start_balance), _fin(risk_pct),
                           _fin(cost_per_oz))
    if bal is None or bal <= 0:
        raise ValueError("start_balance must be a positive number")
    if risk_f is None or not 0.0 < risk_f <= 1.0:
        raise ValueError("risk_pct must be in (0, 1]")
    if cost_f is None or cost_f < 0:
        raise ValueError("cost_per_oz must be a non-negative number")
    for label, v in (("swing_n", swing_n),
                     ("time_stop_bars", time_stop_bars),
                     ("window", window)):
        if _int_ok(v) is None or _int_ok(v) < 1:
            raise ValueError(f"{label} must be a positive integer")
    if max_bars is not None and (_int_ok(max_bars) is None
                                 or _int_ok(max_bars) < 1):
        raise ValueError("max_bars must be a positive integer or None")
    if stamps is not None:
        if not isinstance(stamps, dict):
            raise ValueError("stamps must map stack TFs to open/close")
        stamps = dict(stamps)   # plain snapshot, no flipping items
        if any(k not in STACK_TFS or v not in ("open", "close")
               for k, v in stamps.items()):
            raise ValueError("stamps must map stack TFs to open/close")
    for tf in STACK_TFS:
        _check_ohlc(tf, frames[tf])
        if tf != "M5" and not len(frames[tf]):
            raise ValueError(f"{tf} frame is empty")
        if len(frames[tf]) and not _spacing_ok(frames[tf], tf):
            raise ValueError(
                f"{tf} frame spacing does not match its label")
    _check_tz({tf: frames[tf] for tf in STACK_TFS})
    # Stamp conventions default from each frame's attrs (resampled
    # frames carry "close", native CSV frames "open"); an explicit
    # ``stamps`` mapping overrides per TF.  Ignoring attrs sliced
    # close-stamped HTF bars a full period stale.
    merged_stamps: dict[str, str] = {}
    for tf in STACK_TFS:
        attr_stamp = frames[tf].attrs.get("stamp")
        if attr_stamp is not None:
            if attr_stamp not in ("open", "close"):
                raise ValueError(f"{tf} frame stamp attr forged")
            merged_stamps[tf] = attr_stamp
    merged_stamps.update(stamps or {})
    stamps = merged_stamps
    h1 = frames["H1"].sort_index()
    if max_bars is not None:
        h1 = h1.iloc[:max_bars]
    n = len(h1)
    if n < 62:
        # Warmup is 60 bars and entry needs bar i+1: shorter
        # evaluates nothing and must not report a book.
        raise ValueError("H1 frame too short to evaluate")
    # Sort once: the per-bar loop must never re-sort full frames.
    sframes = {tf: frames[tf].sort_index() for tf in STACK_TFS}

    risk_money = float(start_balance) * float(risk_pct)
    opens = h1["open"].to_numpy(dtype=float)
    highs = h1["high"].to_numpy(dtype=float)
    lows = h1["low"].to_numpy(dtype=float)
    closes = h1["close"].to_numpy(dtype=float)
    times = h1.index

    amd = _amd_phases(h1)
    qm_touches = _qm_touches(frames.get("M5"))

    trades: list[dict] = []
    verdicts: list[dict] = []
    gate_counts: Counter = Counter()
    skipped_gap = 0
    skipped_bad_stop = 0
    evaluated = 0
    i = 60  # warmup: ATR / swings / phase machine need history
    while i <= n - 2:  # need bar i+1 for the next-open entry
        asof = times[i]
        h1_close = asof + pd.Timedelta(minutes=60)
        stack_frames = {
            tf: _closed_slice(sframes[tf], tf, h1_close,
                              stamps.get(tf, "open")).tail(window)
            for tf in STACK_TFS
        }
        stack = TimeframeStack.from_frames(stack_frames)
        verdict = evaluate_hierarchy(
            stack, asof=asof, amd_phase=amd[i],
            qm_touch=_latest_qm_touch(qm_touches, asof),
            swing_n=swing_n, window=window, stamps=stamps)
        evaluated += 1
        if not isinstance(verdict, dict):
            verdict = {"allowed": False, "blocked_leg": "degenerate",
                       "direction": 0}
        # Forged verdict shapes (session as a string, qm None,
        # blocked_leg a list) read degenerate, never crash.
        session_d = verdict.get("session") \
            if isinstance(verdict.get("session"), dict) else {}
        qm_d = verdict.get("qm") \
            if isinstance(verdict.get("qm"), dict) else {}
        blocked = verdict.get("blocked_leg")
        if not isinstance(blocked, str) or not blocked:
            # A blocked bar with no leg named is degenerate, and
            # a None gate key forged the report's gate table.
            blocked = "degenerate" \
                if verdict.get("allowed") is not True else None
        # MT5 volume on the trigger frame (same helper as live).
        vol = volume_features(stack_frames["H1"])
        if not isinstance(vol, dict):
            vol = {}
        verdicts.append({
            "i": int(i), "ts": asof.isoformat(),
            "allowed": verdict.get("allowed") is True,
            "blocked_leg": blocked,
            "direction": _int_ok(verdict.get("direction")) or 0,
            "entry_clock": verdict.get("entry_clock")
            if isinstance(verdict.get("entry_clock"), str) else None,
            "session": session_d.get("session"),
            "killzone": session_d.get("killzone"),
            "amd_phase": verdict.get("amd_phase")
            if isinstance(verdict.get("amd_phase"), str) else None,
            "qm_status": qm_d.get("status"),
            "trigger": verdict.get("trigger")
            if isinstance(verdict.get("trigger"), str) else None,
            "volume_ratio": vol.get("volume_ratio"),
            "volume_confirms": vol.get("volume_confirms"),
        })
        if verdict.get("allowed") is not True:
            gate_counts[blocked] += 1
            i += 1
            continue
        gate_counts["passed"] += 1
        # Enter at the NEXT bar's open, only if still inside the POI.
        # A degenerate verdict (NaN stop/band/target, direction not
        # +/-1) books nothing: NaN risk used to pass ``risk <= 0``
        # by comparison-false and book NaN R.
        fill = float(opens[i + 1])
        band = verdict.get("zone") \
            if isinstance(verdict.get("zone"), dict) else {}
        d = _int_ok(verdict.get("direction"))
        stop = _fin(verdict.get("stop"))
        pool = _fin(verdict.get("target"))
        bottom, top, level = (_fin(band.get("bottom")),
                              _fin(band.get("top")),
                              _fin(band.get("level")))
        if d not in (1, -1) or stop is None or stop <= 0 \
                or pool is None or pool <= 0 or bottom is None \
                or top is None or level is None or bottom <= 0 \
                or bottom > top or not bottom <= level <= top \
                or top - bottom > MAX_BAND_REL * fill:
            skipped_bad_stop += 1
            i += 1
            continue
        if not (bottom <= fill <= top):
            skipped_gap += 1
            i += 1
            continue
        risk = (fill - stop) * d
        if risk < max(MIN_RISK_ABS, fill * MIN_RISK_REL, cost_f) \
                or risk > fill:
            # Epsilon stop / friction eats the risk: unmeasured.
            skipped_bad_stop += 1
            i += 1
            continue
        if (pool - fill) * d <= 0 or (pool - fill) * d > fill:
            # Pool behind the fill: setup spent, never re-armed
            # with a fresh 2R target from the gapped entry.
            skipped_bad_stop += 1
            i += 1
            continue
        target = pool if (pool - fill) * d >= 2.0 * risk \
            else fill + d * 2.0 * risk

        # Shadow-only candle-shape confirmation at the POI, on the
        # entry-TF bars composing the signal H1 bar (the bars live
        # would have seen before the next-open entry).  Annotation
        # only: the trade book is unchanged — WITHOUT = all trades,
        # WITH = the candle_confirmed subset, compared by the caller.
        candle_confirmed, candle_shape, candle_shapes = False, "none", []
        clock = verdict.get("entry_clock")
        if clock in stack_frames:
            eframe = stack_frames[clock]
            if stamps.get(clock, "open") == "close":
                composing = eframe[(eframe.index > asof)
                                   & (eframe.index <= h1_close)]
            else:
                composing = eframe[(eframe.index >= asof)
                                   & (eframe.index < h1_close)]
            # Causal context: entry-TF bars CLOSED by the signal
            # H1 close only — structure shapes must not see the
            # future.  Open-stamped, the bar opening AT h1_close
            # is the next H1 bar's first entry bar (forming at
            # decision time); close-stamped, stamp == close.
            if stamps.get(clock, "open") == "close":
                ctx = eframe[eframe.index <= h1_close]
            else:
                ctx = eframe[eframe.index < h1_close]
            ann = confirm_at_poi(composing, d, bottom, top,
                                 context=ctx)
            candle_confirmed = bool(ann.confirmed)
            candle_shape = ann.shape
            candle_shapes = list(ann.shapes)

        last = min(i + time_stop_bars, n - 1)
        exit_price, exit_idx, reason = float(closes[last]), last, "timeout"
        for k in range(i + 1, last + 1):
            if d == 1:
                if lows[k] <= stop:
                    exit_price = stop if opens[k] > stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if highs[k] >= target:
                    exit_price = target if opens[k] < target else opens[k]
                    exit_idx, reason = k, "target"
                    break
            else:
                if highs[k] >= stop:
                    exit_price = stop if opens[k] < stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if lows[k] <= target:
                    exit_price = target if opens[k] > target else opens[k]
                    exit_idx, reason = k, "target"
                    break
        if reason == "timeout" and last < i + time_stop_bars:
            # Truncated horizon at data end: unmeasured, never
            # booked as a timeout exit at the last bar.
            skipped_bad_stop += 1
            i += 1
            continue
        r_gross = d * (exit_price - fill) / risk
        r_net = r_gross - cost_per_oz / risk
        session = session_d
        trades.append({
            "signal_index": int(i), "entry_index": int(i + 1),
            "exit_index": int(exit_idx), "exit_reason": reason,
            "direction": d, "entry": fill, "stop": stop,
            "target": float(target), "exit_price": float(exit_price),
            "r_gross": float(r_gross), "r_net": float(r_net),
            "fractional_units": float(risk_money / risk),
            "oanda_1unit_feasible": bool(
                risk <= risk_money) if risk > 0 else False,
            "margin_50x": float(fill / 50.0),
            "session": session.get("session"),
            "killzone": session.get("killzone"),
            "entry_clock": verdict.get("entry_clock")
            if isinstance(verdict.get("entry_clock"), str) else None,
            "amd_phase": verdict.get("amd_phase")
            if isinstance(verdict.get("amd_phase"), str) else None,
            "qm_status": qm_d.get("status"),
            "hold_bars": int(exit_idx - i),
            "zone_level": float(level),
            "trigger": verdict.get("trigger")
            if isinstance(verdict.get("trigger"), str) else None,
            "candle_confirmed": candle_confirmed,
            "candle_shape": candle_shape,
            "candle_shapes": candle_shapes,
        })
        # Resume at the exit bar: one position at a time, never overlap.
        i = exit_idx

    if evaluated == 0:
        raise ValueError("no H1 bars evaluated")
    feasible = [t for t in trades if t["oanda_1unit_feasible"]]
    by_entry_clock = {clock: _summarize(
        [t for t in trades if t["entry_clock"] == clock], risk_money)
        for clock in ("M15", "M30")}
    by_direction = {
        "long": _summarize([t for t in trades if t["direction"] == 1],
                           risk_money),
        "short": _summarize([t for t in trades if t["direction"] == -1],
                            risk_money),
    }
    qm_confirmed = [t for t in trades if t["qm_status"] == "qm_confirmed"]
    candle_confirmed = [t for t in trades if t["candle_confirmed"]]
    return {
        "hierarchy": "D1 bias -> H4 zones -> H1 trigger -> entry clock",
        "swing_n": swing_n, "start_balance": float(start_balance),
        "risk_pct": float(risk_pct), "risk_money": risk_money,
        "cost_per_oz": float(cost_per_oz),
        "n_h1_bars": n, "evaluated_bars": evaluated,
        "skipped_gap_out_of_poi": skipped_gap,
        "skipped_bad_stop": skipped_bad_stop,
        "veto_enabled": False,
        "trades": trades,
        "verdicts": verdicts,
        "gate_counts": dict(gate_counts),
        "gate_block_rate": {
            leg: round(100.0 * c / evaluated, 1) if evaluated else 0.0
            for leg, c in gate_counts.items()},
        "summary": _summarize(trades, risk_money),
        "feasible_1unit": _summarize(feasible, risk_money),
        "by_entry_clock": by_entry_clock,
        "by_direction": by_direction,
        "qm_confirmed": _summarize(qm_confirmed, risk_money),
        "qm_confirmed_trades": len(qm_confirmed),
        "candle_confirmed": _summarize(candle_confirmed, risk_money),
        "candle_confirmed_trades": len(candle_confirmed),
    }


# ------------------------------------------------------------------ report
def _fmt(v, spec: str) -> str:
    f = _fin(v)
    if f is not None:
        return format(f, spec)
    return "inf" if v == float("inf") else "—"


def _row(label: str, s: dict) -> str:
    if type(label) is not str or "|" in label or "\n" in label:
        raise ValueError("hierarchy report row would forge rows")
    s = _check_summary(s)  # plain, typed, internally consistent
    return (f"| {label} | {s['total_trades']} | "
            f"{_fmt(s['win_rate'], '.1f')} | "
            f"{_fmt(s['total_R'], '+.2f')} | {_fmt(s['avg_R'], '+.3f')} | "
            f"{_fmt(s['max_drawdown_R'], '.2f')} | "
            f"{_fmt(s['profit_factor'], '.2f')} | "
            f"${_fmt(s['dollar_pnl'], '+.2f')} |")


def format_report(result: dict) -> str:
    if not isinstance(result, dict) or any(
            k not in result for k in
            ("hierarchy", "swing_n", "veto_enabled", "n_h1_bars",
             "evaluated_bars", "skipped_gap_out_of_poi",
             "skipped_bad_stop", "start_balance", "risk_pct",
             "risk_money", "cost_per_oz", "summary",
             "feasible_1unit", "qm_confirmed", "gate_counts",
             "gate_block_rate", "by_entry_clock", "by_direction")):
        raise ValueError("hierarchy report needs a measured result")
    result = dict(result)
    if type(result["hierarchy"]) is not str or any(
            c in result["hierarchy"] for c in "|\n\r#*`[]") or any(
            ord(c) < 32 for c in result["hierarchy"]) \
            or len(result["hierarchy"]) > 120 \
            or _secret_shaped(result["hierarchy"]):
        # A secret-shaped label is not a hierarchy name (bt9b).
        raise ValueError("hierarchy label would forge report rows")
    counts = result["gate_counts"]
    rates = result["gate_block_rate"]
    if not isinstance(counts, dict) or not isinstance(rates, dict) \
            or not isinstance(result["by_entry_clock"], dict) \
            or not isinstance(result["by_direction"], dict) \
            or set(result["by_entry_clock"]) != {"M15", "M30"} \
            or set(result["by_direction"]) != {"long", "short"} \
            or result["veto_enabled"] is not False \
            or _int_ok(result["swing_n"]) is None \
            or result["swing_n"] < 1 \
            or any(_int_ok(result[k]) is None or result[k] < 0
                   for k in ("n_h1_bars", "evaluated_bars",
                             "skipped_gap_out_of_poi",
                             "skipped_bad_stop")) \
            or result["evaluated_bars"] == 0 \
            or result["evaluated_bars"] > result["n_h1_bars"] \
            or any(_fin(result[k]) is None for k in
                   ("start_balance", "risk_pct", "risk_money",
                    "cost_per_oz")) \
            or result["start_balance"] <= 0 \
            or not 0 < result["risk_pct"] <= 1 \
            or result["cost_per_oz"] < 0 \
            or abs(result["risk_money"] - result["start_balance"]
                   * result["risk_pct"]) > 1e-9 * max(
                       1.0, result["risk_money"]):
        # evaluated==0 as a result, veto claimed ON (hierarchy
        # never enables it), NaN economics: forged, not measured.
        raise ValueError("hierarchy report needs a measured result")
    evaluated = result["evaluated_bars"]
    if len({_vocab_key(k) for k in counts
            if type(k) is str}) != len(counts) \
            or any(type(k) is not str or not k or any(
               c in k for c in "|\n\r#*`[]")
           or any(ord(c) < 32 for c in k)
           or len(k) > 64 or _secret_shaped(k)
           or _int_ok(v) is None or v < 0
           for k, v in counts.items()) \
            or sum(counts.values()) != evaluated \
            or set(rates) != set(counts) \
            or any(_fin(rates[k]) is None or abs(
                rates[k] - round(100.0 * counts[k] / evaluated, 1))
                > 1e-9 for k in counts):
        raise ValueError("hierarchy gate counts do not sum to "
                         "the evaluated bars")
    for key in ("summary", "feasible_1unit", "qm_confirmed"):
        result[key] = _check_summary(result[key],
                                     result["risk_money"])
    if "candle_confirmed" in result:
        result["candle_confirmed"] = _check_summary(
            result["candle_confirmed"], result["risk_money"])
    for group in ("by_entry_clock", "by_direction"):
        plain_group = _plain_dict(result[group])
        if plain_group is None:
            raise ValueError("hierarchy report needs a measured result")
        result[group] = {k: _check_summary(v, result["risk_money"])
                         for k, v in plain_group.items()}
    for count_key, summary_key in (
            ("qm_confirmed_trades", "qm_confirmed"),
            ("candle_confirmed_trades", "candle_confirmed")):
        if count_key in result and (
                _int_ok(result[count_key]) is None
                or summary_key not in result
                or result[count_key]
                != result[summary_key]["total_trades"]):
            raise ValueError(
                "hierarchy subset count disagrees with its summary")
    summary = result["summary"]
    if summary["total_trades"] > evaluated:
        raise ValueError("hierarchy report slices do not sum "
                         "to the book")
    # Counts alone let long+short total -10R beside a +5R book:
    # direction partitions ALL in wins/total_R/dollars too, and
    # every subset stays inside the book (bt9b).
    _check_partition(summary, result["by_direction"].values(),
                     "by_direction")
    clock = list(result["by_entry_clock"].values())
    if sum(s_["total_trades"] for s_ in clock) \
            == summary["total_trades"]:
        _check_partition(summary, clock, "by_entry_clock")
    else:
        _check_subset(summary, {
            "total_trades": sum(s_["total_trades"] for s_ in clock),
            "wins": sum(s_["wins"] for s_ in clock),
            "total_R": sum(s_["total_R"] for s_ in clock)},
            "by_entry_clock")
    for key in ("feasible_1unit", "qm_confirmed",
                "candle_confirmed"):
        if key in result:
            _check_subset(summary, result[key], key)
    lines = [
        "# GoldenSwing — All-Timeframe Hierarchy Backtest",
        "",
        f"**Hierarchy:** {result['hierarchy']} (swing_n="
        f"{result['swing_n']}). Hard veto: OFF (veto_enabled="
        f"{result['veto_enabled']}).",
        "",
        f"**Bars:** {result['n_h1_bars']:,} H1, evaluated: "
        f"{result['evaluated_bars']:,}, skipped (gap out of POI): "
        f"{result['skipped_gap_out_of_poi']}, skipped (bad stop): "
        f"{result['skipped_bad_stop']}.",
        "",
        f"**Balance:** ${_fmt(result['start_balance'], '.2f')} | "
        f"**Risk:** {_fmt(result['risk_pct'], '.1%')} = "
        f"${_fmt(result['risk_money'], '.2f')}/trade "
        f"(fixed, no compounding) | "
        f"**Cost:** ${_fmt(result['cost_per_oz'], '.2f')}/oz.",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("ALL (fractional-unit R)", result["summary"]),
        _row("OANDA 1-unit feasible", result["feasible_1unit"]),
        _row("QM-confirmed subset", result["qm_confirmed"]),
        "",
        "## Per-leg gate stats — how often each gate blocks",
        "",
        "| Leg | Blocked bars | % of evaluated |",
        "|---|---|---|",
    ]
    for leg, count in sorted(result["gate_counts"].items(),
                             key=lambda kv: -kv[1]):
        pct = result["gate_block_rate"].get(leg, 0.0)
        lines.append(f"| {leg} | {count} | {_fmt(pct, '.1f')}% |")
    lines += [
        "",
        "``passed`` counts bars where every leg passed (a trade then "
        "needs a next-open fill inside the POI + a valid stop).",
        "",
        "## Per-timeframe contribution (entry clock)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("M15 entry (killzone)", result["by_entry_clock"]["M15"]),
        _row("M30 entry (off-killzone)", result["by_entry_clock"]["M30"]),
        "",
        "## By direction",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Long", result["by_direction"]["long"]),
        _row("Short", result["by_direction"]["short"]),
        "",
        "## Honesty notes",
        "",
        "- Fractional-unit R measures STRATEGY quality.  It is not a "
        "claim that OANDA would fill those sizes.",
        "- The hierarchy's win rate is UNPROVEN until this backtest + "
        "forward paper evidence exists: the numbers above are the "
        "first measurement, on one bullish window, not a validated edge.",
        "- ``amd_phase`` is a tag (never a veto); QM is annotation "
        "(never a gate).  Neither changes any trade in this book.",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="GoldenSwing all-timeframe hierarchy backtest",
        allow_abbrev=False)
    ap.add_argument("--h1", default="data/OANDA_XAU_USD_H1_20241001_20261012.csv",
                    help="H1 CSV (ts,open,high,low,close,volume)")
    ap.add_argument("--m15", default="data/OANDA_XAU_USD_M15_20241001_20261012.csv",
                    help="M15 CSV")
    ap.add_argument("--m5", default="data/OANDA_XAU_USD_M5_20260401_20261012.csv",
                    help="M5 CSV (QM leg; omit with --no-m5)")
    ap.add_argument("--no-m5", action="store_true",
                    help="run without the M5 frame (QM leg = absent)")
    ap.add_argument("--balance", type=float, default=12.0)
    ap.add_argument("--risk-pct", type=float, default=RISK_PCT)
    ap.add_argument("--cost-per-oz", type=float, default=COST_PER_OZ)
    ap.add_argument("--swing-n", type=int, default=3)
    ap.add_argument("--max-bars", type=int, default=None,
                    help="limit H1 bars (quick runs)")
    args = ap.parse_args(argv)

    h1 = load_ohlc_csv(args.h1)
    m15 = load_ohlc_csv(args.m15)
    m5 = None if args.no_m5 else load_ohlc_csv(args.m5)
    frames = build_hierarchy_frames(h1, m15, m5)
    if args.no_m5:
        # QM leg absent: the backtest still needs an M5 frame key for
        # the stack check — an empty frame means "no M5 data".
        frames["M5"] = m15.iloc[0:0].copy()
    result = run_hierarchy_backtest(
        frames, swing_n=args.swing_n, start_balance=args.balance,
        cost_per_oz=args.cost_per_oz, risk_pct=args.risk_pct,
        max_bars=args.max_bars, stamps=PRODUCTION_STAMPS)
    print(format_report(result))
    print(f"Frames used: "
          + ", ".join(f"{tf}={len(frames[tf]):,}" for tf in STACK_TFS))


if __name__ == "__main__":
    main()
