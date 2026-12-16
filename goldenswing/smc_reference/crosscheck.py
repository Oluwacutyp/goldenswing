"""Cross-check harness: reference SMC detectors vs GoldenSwing's own.

Measurement infrastructure only — nothing here gates a live trade.
Each ``compare_*`` runs the vendored pyvsmc reference detector and
the GS detector that owns the same concept on the SAME bars, then
reports agreement counts and classifies every disagreement with bar
timestamps, so a definitional difference (tie mode, mitigation
meaning, display cap) is never mistaken for a bug, and a real bug
cannot hide inside a definitional difference.

GS counterparts measured:
  FVG       ``v2_confluence.fvg.scan_fvgs`` (streaming tracker core)
            + ``charts.structure.detect_fvgs`` (chart display, capped)
  swings    ``charts.structure.swing_points`` (left=right=2)
  BOS/CHOCH ``charts.structure.detect_breaks`` (chart display, capped)
  liquidity ``charts.structure.detect_liquidity`` (chart sweeps, capped)
  OB        ``playbooks.order_block`` engine (retested setups only —
            unretested/expired GS blocks leave no record to compare)

Run on a real export: ``scripts/smc_crosscheck.py <csv> [...]``.
Gap sizes in ATR units use ``live.atr.atr_series`` (Wilder, one ruler).
"""
from __future__ import annotations

import csv
from collections import Counter

import numpy as np

from .fvg import detect_fvg
from .liquidity import detect_liquidity as ref_liquidity
from .order_blocks import detect_order_blocks
from .structure import detect_structure
from .swings import clean_ohlc, detect_swings

_EXAMPLES = 8


def _validate_bars(bars) -> dict:
    """One sound bar set, or a named ValueError.

    The comparison is only a measurement if both sides read the
    SAME bars: duplicate/out-of-order stamps double-counted bars,
    a corrupt print was cleaned by the reference but minted GS
    structure (disagreement classified as definitional), and a
    junk stamp silently dropped a bar from the GS frame, shifting
    every index after it.  Corrupt input refuses here, at the
    seam, instead of lying downstream."""
    if not isinstance(bars, dict):
        raise ValueError("bars must be a dict from load_bars")  # noqa: TRY004 - named refusal
    for key in ("ts", "open", "high", "low", "close"):
        if key not in bars:
            raise ValueError(f"bars is missing {key!r}")
    ts = bars["ts"]
    if not isinstance(ts, (list, tuple)) or not ts or \
            not all(isinstance(t, str) and t.strip() for t in ts):
        raise ValueError("bars ts must be non-empty timestamp strings")
    cleaned = clean_ohlc(open=bars["open"], high=bars["high"],
                         low=bars["low"], close=bars["close"])
    n = len(cleaned["close"])
    if n == 0 or len(ts) != n:
        raise ValueError(
            f"bars ts/OHLC length mismatch: {len(ts)} stamps, "
            f"{n} bars")
    for key, arr in cleaned.items():
        if not np.isfinite(arr).all():
            raise ValueError(
                f"bars {key} carries a corrupt print at bar "
                f"{int(np.argmax(~np.isfinite(arr)))}")
    import pandas as pd
    try:
        stamps = pd.to_datetime(list(ts), utc=True)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"bars ts is not a clock: {exc}") from exc
    if stamps.isna().any():
        raise ValueError("bars ts carries an unparseable stamp")
    if n > 1 and not (np.diff(stamps.asi8) > 0).all():
        raise ValueError(
            "bars ts must be strictly increasing "
            "(duplicate/out-of-order stamps double-count bars)")
    path = bars.get("path", "")
    return {"ts": list(ts), **cleaned,
            "path": path if isinstance(path, str) else ""}


def _window(window) -> int:
    """Swing window both sides actually use: the chart detector
    caps at 50 and defaults junk to 2, so a wider/junk window
    compared two different measurements and called it agreement."""
    if isinstance(window, bool) or not isinstance(
            window, (int, np.integer)) or not 1 <= int(window) <= 50:
        raise ValueError(
            f"window must be an exact int in [1, 50], got {window!r}")
    return int(window)


def load_bars(path: str) -> dict:
    """Load an MT5 export CSV (time,open,high,low,close,...).

    A corrupt export refuses by row/column name — an empty file
    used to load fine and crash the cross-check with IndexError,
    a BOM hid the time column behind a KeyError, and NaN/inf/
    impossible prints loaded as bars."""
    ts, o, h, lo, c = [], [], [], [], []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames or []
        for col in ("time", "open", "high", "low", "close"):
            if col not in fields:
                raise ValueError(
                    f"{path}: export is missing column {col!r}")
        for lineno, row in enumerate(reader, start=2):
            stamp = (row.get("time") or "").strip()
            if not stamp:
                raise ValueError(f"{path} row {lineno}: empty time")
            vals = []
            for col in ("open", "high", "low", "close"):
                try:
                    vals.append(float(row[col]))
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"{path} row {lineno}: {col} is not a "
                        f"price: {row.get(col)!r}") from exc
            ts.append(stamp)
            o.append(vals[0]); h.append(vals[1])
            lo.append(vals[2]); c.append(vals[3])
    if not ts:
        raise ValueError(f"{path}: export carries no bars")
    return _validate_bars(
        {"ts": ts, "open": np.array(o), "high": np.array(h),
         "low": np.array(lo), "close": np.array(c), "path": path})


def _frame(bars: dict):
    import pandas as pd
    return pd.DataFrame(
        {"open": bars["open"], "high": bars["high"],
         "low": bars["low"], "close": bars["close"]},
        index=pd.to_datetime(bars["ts"], utc=True))


def _examples(bars, idxs, note=""):
    return [{"bar": int(i), "ts": bars["ts"][int(i)], "note": note}
            for i in list(idxs)[:_EXAMPLES]]


# ------------------------------------------------------------------- FVG
def compare_fvg(bars: dict) -> dict:
    """Reference FVG vs GS v2 tracker (+ chart detector cap check).

    Formation semantics are identical on paper (bullish low[i] >
    high[i-2]) so formation must agree EXACTLY; any disagreement is a
    bug on one side. Mitigation meanings differ by name: GS tracker
    MITIGATED = any touch, FILLED = trade strictly through the far
    edge; reference mitigated = any touch (<=), mitigated_full =
    reach far edge (<=). Boundary-touch bars are classified, not
    silently counted as disagreement.
    """
    bars = _validate_bars(bars)
    from ..live.atr import atr_series
    from ..v2_confluence.fvg import scan_fvgs

    h, lo, c = bars["high"], bars["low"], bars["close"]
    ref = detect_fvg(h, lo, compute_mitigation=True, close=c)
    ref_set = {(int(i), 1) for i in np.where(ref.bullish)[0]} | \
              {(int(i), -1) for i in np.where(ref.bearish)[0]}
    zones = scan_fvgs(h, lo, max_age_bars=10**9)
    gs_set = {(z.formed_idx, z.direction) for z in zones}

    boundary_mismatch = 0
    mit_agree = mit_disagree = fill_agree = fill_boundary = 0
    mit_examples, fill_examples = [], []
    for z in zones:
        i = z.formed_idx
        if z.direction == 1:
            top, bot = ref.bullish_upper[i], ref.bullish_lower[i]
        else:
            top, bot = ref.bearish_upper[i], ref.bearish_lower[i]
        if not (top == z.top and bot == z.bottom):
            boundary_mismatch += 1
        ref_mit = int(ref.mitigated_index[i])
        gs_mit = z.mitigated_idx if z.mitigated_idx is not None else -1
        if ref_mit == gs_mit:
            mit_agree += 1
        else:
            mit_disagree += 1
            # GS 'touched' needs the bar range to overlap the zone; a bar
            # that gaps entirely through it (weekend/news) never overlaps,
            # so GS mitigation waits for a later overlap while the
            # reference counts the through-bar. Classify, don't hide.
            gap_through = ref_mit != -1 and (
                (z.direction == 1 and h[ref_mit] < z.bottom)
                or (z.direction == -1 and lo[ref_mit] > z.top))
            mit_examples.append((i, gs_mit, ref_mit,
                                 "gap_through_no_overlap" if gap_through
                                 else "other"))
        # GS FILLED is strict-through; reference full is reach-the-edge.
        ref_full = int(ref.mitigated_full_index[i])
        gs_filled = z.status == "FILLED"
        if gs_filled == (ref_full != -1):
            fill_agree += 1
        elif ref_full != -1 and not gs_filled and (
                (z.direction == 1 and lo[ref_full] == z.bottom)
                or (z.direction == -1 and h[ref_full] == z.top)):
            fill_boundary += 1  # touched far edge exactly, never through
        else:
            fill_examples.append((i, z.status, ref_full))

    atr = atr_series(h, lo, c)
    gap_atr = [float(ref.gap_size[i] / atr[i])
               for i, _ in sorted(ref_set) if atr[i] > 0]
    return {
        "bars": len(h),
        "reference_gaps": len(ref_set), "gs_tracker_gaps": len(gs_set),
        "formation_agree": len(ref_set & gs_set),
        "reference_only": _examples(
            bars, [i for i, _ in sorted(ref_set - gs_set)]),
        "gs_only": _examples(bars, [i for i, _ in sorted(gs_set - ref_set)]),
        "boundary_mismatches": boundary_mismatch,
        "mitigation_index_agree": mit_agree,
        "mitigation_index_disagree": mit_disagree,
        "mitigation_disagree_examples": [
            {"formed_bar": i, "formed_ts": bars["ts"][i],
             "gs_mitigated_bar": g, "ref_mitigated_bar": r, "class": cls}
            for i, g, r, cls in mit_examples[:_EXAMPLES]],
        "mitigation_disagree_classes": dict(Counter(
            cls for _, _, _, cls in mit_examples)),
        "filled_agree": fill_agree,
        "filled_boundary_touch_only": fill_boundary,
        "filled_disagree_examples": [
            {"formed_bar": i, "formed_ts": bars["ts"][i],
             "gs_status": s, "ref_full_bar": r}
            for i, s, r in fill_examples[:_EXAMPLES]],
        "reference_inverted_ifvg": int(ref.inverted.sum()),
        "gap_size_atr_median": float(np.median(gap_atr)) if gap_atr else None,
        "gap_size_atr_p90": (float(np.percentile(gap_atr, 90))
                             if gap_atr else None),
    }


def compare_fvg_chart(bars: dict) -> dict:
    """Chart ``detect_fvgs``: capped display subset, full-fill meaning."""
    bars = _validate_bars(bars)
    from ..charts.structure import detect_fvgs
    gaps = detect_fvgs(_frame(bars))
    ref = detect_fvg(bars["high"], bars["low"],
                     compute_mitigation=True, close=bars["close"])
    agree = 0
    for g in gaps:
        i = g["created_bar"]
        if (g["direction"] == 1 and ref.bullish[i]) or \
           (g["direction"] == -1 and ref.bearish[i]):
            agree += 1
    return {"chart_gaps_returned": len(gaps),
            "chart_gaps_in_reference": agree,
            "note": "chart detector caps at the most recent 12 gaps and "
                    "calls full-fill 'mitigated'; formation subset must "
                    "still be inside the reference set"}


# ---------------------------------------------------------------- swings
def compare_swings(bars: dict, window: int = 2) -> dict:
    """Reference fractal swings (all tie modes) vs chart swing_points.

    GS chart semantics: strict-vs-left-neighbour (plateau-first-ish),
    a bar is high XOR low (elif), consecutive same-kind swings
    collapse to the more extreme. Reference ``tie='first'`` is the
    closest mode; residual differences are classified below.
    """
    bars = _validate_bars(bars)
    window = _window(window)
    from ..charts.structure import swing_points
    h, lo = bars["high"], bars["low"]
    gs = swing_points(_frame(bars), left=window, right=window)
    gs_set = {(p.index, p.kind) for p in gs}
    out = {"gs_swings": len(gs_set)}
    for tie in ("all", "first", "strict"):
        ref = detect_swings(h, lo, window_size=window, tie=tie)
        ref_set = {(int(i), "high") for i in np.where(ref.swing_high)[0]} | \
                  {(int(i), "low") for i in np.where(ref.swing_low)[0]}
        ref_only = sorted(ref_set - gs_set)
        classes = Counter()
        examples = {}
        both_kinds = {i for i, k in ref_set if (i, "high") in ref_set
                      and (i, "low") in ref_set}
        for i, kind in ref_only:
            if i in both_kinds and (i, "high" if kind == "low" else "low") \
                    in gs_set:
                cls = "gs_elif_bar_is_both_kinds"
            elif any(abs(i - j) <= window and k == kind
                     for j, k in gs_set):
                cls = "gs_collapsed_consecutive_same_kind"
            else:
                cls = "other"
            classes[cls] += 1
            examples.setdefault(cls, []).append(i)
        # Simulate GS post-processing on the reference set: elif
        # (high wins a both-kinds bar), then collapse consecutive
        # same-kind swings to the more extreme. Residual after this
        # is the true unexplained disagreement.
        seq = []
        for i in sorted({i for i, _ in ref_set}):
            kind = "high" if (i, "high") in ref_set else "low"
            price = h[i] if kind == "high" else lo[i]
            if seq and seq[-1][1] == kind:
                _prev_i, _, prev_p = seq[-1]
                if (kind == "high" and price > prev_p) or \
                        (kind == "low" and price < prev_p):
                    seq[-1] = (i, kind, price)
            else:
                seq.append((i, kind, price))
        collapsed = {(i, k) for i, k, _ in seq}
        out[tie] = {
            "after_gs_collapse": len(collapsed),
            "after_gs_collapse_agree": len(collapsed & gs_set),
            "after_gs_collapse_residual": len(collapsed ^ gs_set),
            "reference_swings": len(ref_set),
            "agree": len(ref_set & gs_set),
            "reference_only": len(ref_only),
            "reference_only_classes": dict(classes),
            "reference_only_examples": {
                k: _examples(bars, v) for k, v in examples.items()},
            "gs_only": len(gs_set - ref_set),
            "gs_only_examples": _examples(
                bars, [i for i, _ in sorted(gs_set - ref_set)]),
        }
    return out


# ------------------------------------------------------------- BOS/CHOCH
def compare_structure(bars: dict, window: int = 2) -> dict:
    """Reference BOS/CHOCH vs chart detect_breaks.

    Definitional gaps, stated up front: chart breaks are per-swing
    (every swing's first close-through is an event, capped at the
    most recent 20, searched from swing_bar+1 — i.e. before the
    swing's own confirmation bar), reference breaks are first-cross
    of the LAST confirmed swing only, classified BOS vs CHOCH by
    trend state. Agreement is therefore measured on the chart's
    returned events: is each also a reference break bar+direction,
    and if not, why not.
    """
    bars = _validate_bars(bars)
    window = _window(window)
    from ..charts.structure import detect_breaks, swing_points
    frame = _frame(bars)
    swings = swing_points(frame, left=window, right=window)
    events = [e for e in detect_breaks(frame, swings)
              if e["kind"] == "break"]
    ref = detect_structure(bars["high"], bars["low"], bars["close"],
                           window_size=window, tie="first")
    ref_breaks = {(int(i), 1) for i in np.where(
        ref.bos_bullish | ref.choch_bullish)[0]} | \
        {(int(i), -1) for i in np.where(
            ref.bos_bearish | ref.choch_bearish)[0]}
    classes = Counter()
    examples = {}
    for e in events:
        if (e["bar"], e["direction"]) in ref_breaks:
            cls = "agree"
        elif e["bar"] <= e["swing_bar"] + window:
            cls = "chart_break_before_swing_confirmation"
        else:
            cls = "chart_per_swing_not_last_swing_first_cross"
        classes[cls] += 1
        examples.setdefault(cls, []).append(e["bar"])
    return {
        "reference_bos": int(ref.bos_bullish.sum() + ref.bos_bearish.sum()),
        "reference_choch": int(ref.choch_bullish.sum()
                               + ref.choch_bearish.sum()),
        "chart_breaks_returned": len(events),
        "chart_break_classes": dict(classes),
        "chart_break_examples": {k: _examples(bars, v)
                                 for k, v in examples.items()},
        "note": "chart detect_breaks caps at most recent 20 events and "
                "searches from swing_bar+1; reference uses only swings "
                "confirmed by window bars and first-cross of last swing",
    }


# -------------------------------------------------------------- liquidity
def compare_liquidity(bars: dict, window: int = 2) -> dict:
    """Reference sweeps (rolling-extreme) vs chart per-swing sweeps."""
    bars = _validate_bars(bars)
    window = _window(window)
    from ..charts.structure import detect_liquidity as chart_liquidity
    from ..charts.structure import swing_points
    frame = _frame(bars)
    swings = swing_points(frame, left=window, right=window)
    events = chart_liquidity(frame, swings)
    ref = ref_liquidity(bars["high"], bars["low"], bars["close"],
                        window_size=window, tie="first")
    ref_sweeps = {(int(i), "above") for i in np.where(ref.sweep_high)[0]} | \
                 {(int(i), "below") for i in np.where(ref.sweep_low)[0]}
    chart_set = {(e["bar"], e["side"]) for e in events}
    pre_confirm = [e for e in events
                   if e["bar"] <= e["swing_bar"] + window]
    # Why a chart sweep is not a reference sweep: reference pool is the
    # rolling 20-bar extreme; a chart pool is any prior swing, however
    # old/small. Classify each returned chart event.
    liq_classes = Counter()
    for e in events:
        if (e["bar"], e["side"]) in ref_sweeps:
            liq_classes["agree"] += 1
        elif e["bar"] - e["swing_bar"] > 20:
            liq_classes["pool_swing_older_than_20_bars"] += 1
        else:
            liq_classes["pool_not_rolling20_extreme"] += 1
    return {
        "reference_sweeps_rolling20": len(ref_sweeps),
        "reference_equal_swing_high": int(ref.equal_swing_high.sum()),
        "reference_equal_swing_low": int(ref.equal_swing_low.sum()),
        "chart_sweeps_returned": len(events),
        "agree_bar_side": len(ref_sweeps & chart_set),
        "chart_sweeps_before_swing_confirmation": len(pre_confirm),
        "chart_sweep_classes": dict(liq_classes),
        "chart_sweep_unique_bars": len({e["bar"] for e in events}),
        "chart_only_examples": _examples(
            bars, [i for i, _ in sorted(chart_set - ref_sweeps)]),
        "note": "chart sweeps are per-swing (capped 20, from "
                "swing_bar+1); reference sweep is vs the rolling "
                "20-bar extreme — different pools, overlap is the "
                "measured quantity, not identity",
    }


# -------------------------------------------------------------------- OB
def compare_order_blocks(bars: dict) -> dict:
    """Reference OB anchors vs GS OB playbook retested setups.

    GS OB requires displacement (body >= 1.0 Wilder ATR and >= 1.5x
    average body, close through a confirmed n=3 swing + 0.10 ATR,
    opposing candle within 5 bars) and only retested blocks are
    recorded. Reference OB anchors on ANY FVG/BOS impulse (lookback
    10). Reference-only is therefore expected to be large; the
    measured question is whether every GS block is also a reference
    block of the same direction.
    """
    bars = _validate_bars(bars)
    from ..playbooks.order_block import _Engine
    o, h, lo, c = bars["open"], bars["high"], bars["low"], bars["close"]
    ref = detect_order_blocks(o, h, lo, c, compute_mitigation=True)
    ref_bull = {int(i) for i in np.where(ref.bullish_ob)[0]}
    ref_bear = {int(i) for i in np.where(ref.bearish_ob)[0]}
    eng = _Engine()
    setups = []
    for t in range(len(o)):
        setups.extend(eng.process(o, h, lo, c, t, collect=True))
    ref_fvg = detect_fvg(h, lo)
    ref_struct = detect_structure(h, lo, c, window_size=2, tie="first")
    impulse_bull = {int(i) for i in np.where(
        ref_fvg.bullish | ref_struct.bos_bullish
        | ref_struct.choch_bullish)[0]}
    impulse_bear = {int(i) for i in np.where(
        ref_fvg.bearish | ref_struct.bos_bearish
        | ref_struct.choch_bearish)[0]}
    agree, disagree = 0, []
    for s in setups:
        anchors = ref_bull if s["direction"] == 1 else ref_bear
        if s["ob_idx"] in anchors:
            agree += 1
        else:
            impulses = impulse_bull if s["direction"] == 1 else impulse_bear
            s = dict(s, **{"class": (
                "formed_bar_is_ref_impulse_anchor_differs"
                if s["formed_idx"] in impulses
                else "formed_bar_not_ref_impulse")})
            disagree.append(s)
    return {
        "reference_bullish_ob": len(ref_bull),
        "reference_bearish_ob": len(ref_bear),
        "reference_ob_mitigated": int(ref.mitigated.sum()),
        "reference_ob_breaker": int(ref.is_breaker.sum()),
        "gs_retested_setups": len(setups),
        "gs_ob_in_reference_same_direction": agree,
        "gs_ob_not_in_reference_examples": [
            {"ob_bar": s["ob_idx"], "ob_ts": bars["ts"][s["ob_idx"]],
             "direction": s["direction"],
             "formed_bar": s["formed_idx"],
             "formed_ts": bars["ts"][s["formed_idx"]],
             "class": s["class"]}
            for s in disagree[:_EXAMPLES]],
        "gs_ob_not_in_reference_classes": dict(Counter(
            s["class"] for s in disagree)),
        "note": "GS records only retested OBs; reference anchors on "
                "any FVG/BOS impulse with no displacement-size filter",
    }


def crosscheck(bars: dict) -> dict:
    bars = _validate_bars(bars)
    return {
        "path": bars["path"], "bars": len(bars["close"]),
        "first_ts": bars["ts"][0], "last_ts": bars["ts"][-1],
        "fvg": compare_fvg(bars),
        "fvg_chart": compare_fvg_chart(bars),
        "swings": compare_swings(bars),
        "structure": compare_structure(bars),
        "liquidity": compare_liquidity(bars),
        "order_blocks": compare_order_blocks(bars),
    }
