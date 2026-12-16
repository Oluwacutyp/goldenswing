"""JS-canvas chart pages for the surfaces that were matplotlib-only.

CHARTS lane r2 (2026-12-12). The audit found the role trio, the
signal view, the terminal, the reader page, the intelligence
bundle and the signal web already on TradingView Lightweight
Charts, while four outputs still rendered ONLY as Python
matplotlib PNGs:

- ``engine.render`` (classic / heikin_ashi / line / blueprint /
  signal — the AlertService alert chart),
- ``engine.render_mt5_signal`` (the classic/blueprint named
  study trio),
- ``desk.render_desk_card`` and ``recap.render_daily_recap``
  (the bento cards).

This module is their JS rung: pure model builders (plain JSON —
the exact bars, lines, bands and markers the page will draw, so
a test can prove the payload against the source frame) plus
self-contained pages built on the ONE shared chart builder
(``tv_page.CHART_BUILDER_JS`` + the vendored Lightweight Charts
bundle, inlined, no network). The PNG is a headless screenshot
of the same page (``screenshot`` ladder); when no browser rung
exists the caller falls back to the matplotlib renderer and the
PNG is stamped ``matplotlib-fallback`` — an alert never fails
because the pretty rung is missing, and a fallback is never
mistaken for the JS render. ``GS_CHART_RENDERER=matplotlib``
forces the fallback rung (owner/operator override).

Design provenance (design-first; names + links collected before
implementing, patterns adapted to vanilla JS/CSS because these
pages run no React runtime):

- TradingView Lightweight Charts — Getting started / Series
  types (https://tradingview.github.io/lightweight-charts/docs
  and .../docs/4.1/series-types): candlestick + volume histogram
  on one time scale, right price axis with last-value chips,
  price lines with axis labels, series markers. This is the
  chart grammar every page here follows.
- Candlestick Chart, @panelui, 21st.dev
  (https://21st.dev/@panelui/components/panel-candlestick-chart)
  — panel composition: grid, candles, Y/X axes, tooltip as
  separate composed parts; here: header band + chart + ledger
  strip composed the same way.
- Finance Dashboard Workspace, @wrapcoders, 21st.dev
  (https://21st.dev/@wrapcoders/components/finance-dashboard-workspace)
  — the workspace shell language already used by signal_web:
  header with route/status pills, bordered rounded frame, KPI
  cards. The bento cards and study headers speak it.
- Quantum – Web3 Crypto AI Dashboard, Phenomenon Studio,
  Dribbble (https://dribbble.com/shots/25844190-Quantum-Web3-Crypto-AI-Dashboard)
  and Zeex Trading Dashboard, U1CORE, Dribbble
  (http://dribbble.com/shots/25782096-Zeex-Trading-Dashboard-Design-Crypto-Finance)
  — dark trading surfaces: near-black ground, one accent,
  tabular numerals, dense-but-readable hierarchy. The blueprint
  style's dark theme follows it.
- Magic UI Bento Grid + Number Ticker (already absorbed by
  desk/recap): hero number largest, one accent (the P&L sign),
  supporting tiles stepping down. The bento page keeps the
  exact tile set and honesty strings of the matplotlib cards;
  only the medium changes.

Truth contracts are the matplotlib renderers', unchanged: every
level drawn comes from the caller/state, a missing frame is a
labeled unavailable panel (bars never invented), the price crop
is ``signal_model.admit_level_bounds`` against the original
candle bounds (levels outside become edge tags, never an axis
stretch), and an unread value is a dash + its reason, never 0.
"""
from __future__ import annotations

import html as _html
import math
import numbers
import os

import numpy as np

from ..heikin_ashi import heikin_ashi_frame
from ..reader import session_timeframes as sessions
from . import screenshot, tv_page
from .signal_model import admit_level_bounds, chart_targets, panel_role, score_text

_SOLID, _DOTTED, _DASHED, _LARGE_DASHED = 0, 1, 2, 3
_UP, _DOWN = "#26a69a", "#ef5350"


def forced_matplotlib() -> bool:
    """Operator override: GS_CHART_RENDERER=matplotlib pins every
    ladder in this module to its matplotlib fallback rung."""
    return os.environ.get("GS_CHART_RENDERER", "").strip().lower() \
        == "matplotlib"


def _exact(x):
    """Exact finite float or None: bool/str, 10**400 and absurd
    magnitudes are unavailable, never rendered."""
    if isinstance(x, bool) or not isinstance(x, numbers.Real):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _fmt(x) -> str:
    v = _exact(x)
    return f"{v:,.1f}" if v is not None else "—"


def _direction(value) -> int:
    return int(value) if isinstance(value, numbers.Integral) \
        and not isinstance(value, bool) and value in (1, -1) else 0


def _dim(value, default, lo, hi) -> int:
    v = _exact(value)
    if v is None:
        return default
    return max(lo, min(hi, int(v)))


def _epoch(ts) -> int:
    return tv_page._epoch(ts)


def _line(price, color, title, *, width=2, style=_SOLID):
    return {"price": _exact(price), "color": color, "width": width,
            "style": style, "title": str(title)[:200]}


def _finish_cfg(cfg: dict, candidates) -> dict:
    """Crop + edge tags, the shared truth contract: admitted
    levels set the price range; lines outside it become edge
    tags carrying their value, never an axis stretch."""
    bars = [b for b in (cfg.get("bars") or [])
            if isinstance(b, dict) and _exact(b.get("low")) is not None
            and _exact(b.get("high")) is not None] \
        if isinstance(cfg.get("bars"), (list, tuple)) else []
    if bars:
        lo = min(b["low"] for b in bars)
        hi = max(b["high"] for b in bars)
        lo, hi = admit_level_bounds(lo, hi, list(candidates),
                                    mult=cfg.pop("_crop_mult", 1.6))
        pad = 0.06 * max(hi - lo, 1e-9)
        cfg["priceRange"] = [lo - pad, hi + pad]
        inside, tags = tv_page._split_lines(cfg.get("lines") or [],
                                            cfg["priceRange"])
        cfg["lines"] = inside
        cfg["edgeTags"] = (cfg.get("edgeTags") or []) + tags
    return cfg


def _killzone_bands(view) -> list:
    """Killzone session shading as time bands, from the view's
    own bar timestamps (the matplotlib rule).

    A band is one killzone on one occasion (geo5c): runs split on
    killzone identity (London KZ never merges into NY KZ across
    the gap bars), on a time gap over 90 minutes (a Friday band
    never shades the weekend into Monday), and on invalid /
    non-increasing stamps (NaT ends, reversed clocks).  Junk
    views are absent bands, never a crash."""
    try:
        ts = view.index
        n = len(view)
    except Exception:  # noqa: BLE001 — junk view, no bands
        return []
    bands: list = []
    run_kz = None
    run_from = None
    prev_epoch = None
    prev_kz_epoch = None
    run_spacing = None

    def _close(end_epoch):
        if run_kz is not None and run_from is not None \
                and end_epoch is not None and end_epoch > run_from:
            bands.append({"from": run_from, "to": end_epoch,
                          "fill": "rgba(247,185,36,0.07)"})

    for i in range(n):
        try:
            _name, kz = sessions.session_of(ts[i])
            epoch = _epoch(ts[i])
        except (ValueError, TypeError, KeyError, AttributeError):
            kz, epoch = None, None
        if not isinstance(epoch, (int, float)) \
                or not math.isfinite(epoch):
            epoch = None
        if epoch is None or (prev_epoch is not None
                             and epoch <= prev_epoch):
            # Invalid / duplicated / reversed stamp breaks the
            # run; close it one bar spacing past its last bar.
            _close(prev_kz_epoch + (run_spacing or 3600)
                   if prev_kz_epoch is not None else None)
            run_kz = run_from = prev_kz_epoch = run_spacing = None
            prev_epoch = epoch if epoch is not None else prev_epoch
            continue
        gap = epoch - prev_epoch if prev_epoch is not None else 0
        if kz and run_kz == kz and gap <= 5400:
            run_spacing = gap or run_spacing
            prev_kz_epoch = epoch
        elif kz:
            _close(prev_kz_epoch + (run_spacing or 3600)
                   if prev_kz_epoch is not None else None)
            run_kz, run_from, prev_kz_epoch = kz, epoch, epoch
            run_spacing = None
        else:
            _close(epoch)
            run_kz = run_from = prev_kz_epoch = run_spacing = None
        prev_epoch = epoch
    # Run reaching the view end: extend one bar spacing past the
    # last killzone bar when a spacing is known, else no width.
    if run_kz is not None and prev_kz_epoch is not None:
        _close(prev_kz_epoch + (run_spacing or 3600))
    return bands


def _swing_markers(state, view, start: int) -> list:
    """HH/HL/LH/LL swing markers at their own bars."""
    out = []
    times = [_epoch(t) for t in view.index]
    for pts, kind in ((state.recent_swing_highs, "high"),
                      (state.recent_swing_lows, "low")):
        prev = None
        for p in sorted(pts, key=lambda q: q.index):
            if kind == "high":
                lab = "H" if prev is None else \
                    ("HH" if p.price > prev else "EH" if p.price == prev else "LH")
            else:
                lab = "L" if prev is None else \
                    ("HL" if p.price > prev else "EL" if p.price == prev else "LL")
            prev = p.price
            pos = p.index - start
            if 0 <= pos < len(times):
                out.append({
                    "time": times[pos],
                    "position": "aboveBar" if kind == "high"
                    else "belowBar",
                    "color": "#6e7686",
                    "shape": "arrowDown" if kind == "high"
                    else "arrowUp",
                    "text": lab})
    return out


def _heikin_ashi(view):
    return heikin_ashi_frame(view)


# ------------------------------------------------------------ render()
def build_render_model(df, state, signal=None, *, style="classic",
                       window=120, margin=12, features=None,
                       annotation_lines=(), instrument="XAUUSD",
                       timeframe="H1") -> dict:
    """The JSON model for one ``engine.render`` chart.

    Mirrors the matplotlib renderer's drawing rules exactly
    (window, zone relevance caps, premium/discount, pools,
    trendlines, fib relevance, trade levels + 2R, crop) — the
    medium changes, the read does not.
    """
    # Degenerate inputs fail closed: junk style/window/margin/
    # text are defaults/absent, a junk state index anchors at
    # the last real bar, never a crash or invented geometry.
    if style not in ("classic", "heikin_ashi", "line",
                     "blueprint", "signal"):
        style = "classic"
    window = _dim(window, 120, 1, 2000)
    margin = _dim(margin, 12, 0, 100)
    instrument = instrument[:64] if isinstance(
        instrument, str) else ""
    timeframe = timeframe[:16] if isinstance(timeframe, str) else ""
    annotation_lines = [x[:500] for x in annotation_lines[:50]
                        if isinstance(x, str)] \
        if isinstance(annotation_lines, (list, tuple)) else []
    try:
        n_df = len(df)
    except Exception:  # noqa: BLE001
        n_df = 0
    raw_i = getattr(state, "index", None)
    sig_i = int(raw_i) if isinstance(raw_i, numbers.Integral) \
        and not isinstance(raw_i, bool) and n_df else max(n_df - 1, 0)
    sig_i = max(0, min(sig_i, n_df - 1)) if n_df else 0
    if style == "signal" and window == 120:
        window = 64
    start = max(0, sig_i - window + 1)
    try:
        view = df.iloc[start:sig_i + 1]
    except Exception:  # noqa: BLE001
        import pandas as _pd
        view = _pd.DataFrame(
            columns=["open", "high", "low", "close"])
    dark = style == "blueprint"
    cfg: dict = {
        "style": style, "dark": dark,
        "width": 1200 if style == "signal" else 1600,
        "height": 1500 if style == "signal" else 1000,
        "rightOffset": margin,
        "fontSize": 17 if style == "signal" else 15,
        "volumePane": True, "topMargin": 0.09,
        "bars": tv_page._bars_json(
            _heikin_ashi(view) if style == "heikin_ashi" else view),
        "volume": None if style == "signal"
        else tv_page._volume_json(view),
        "lines": [], "bands": [], "timeBands": [],
        "markers": [], "lineSeries": [], "ledger": list(
            annotation_lines),
        "header": {"instrument": instrument, "timeframe": timeframe,
                   "style": style},
    }
    if style == "line":
        cfg["seriesType"] = "area"
    if dark:
        cfg["candleColors"] = {
            "up": "rgba(38,166,154,0.55)",
            "down": "rgba(239,83,80,0.55)"}
    if style == "signal":
        cfg["candleColors"] = {"up": "#1b7f75", "down": "#d43d3a"}
        cfg["_crop_mult"] = 1.2
    candidates: list[float] = []
    times = [_epoch(t) for t in view.index]

    if style != "signal":
        cfg["timeBands"] = _killzone_bands(view)
        rh = _exact(getattr(state, "range_high", None))
        rl = _exact(getattr(state, "range_low", None))
        if rh is not None and rl is not None and rh > rl > 0:
            eq = 0.5 * (rh + rl)
            cfg["bands"] += [
                {"top": float(rh), "bottom": float(eq),
                 "fill": "rgba(239,83,80,0.05)"},
                {"top": float(eq), "bottom": float(rl),
                 "fill": "rgba(38,166,154,0.05)"}]
            cfg["lines"].append(_line(eq, "#6e7686", "EQ",
                                      width=1, style=_DASHED))
        if features is not None:
            fwin = features[start:sig_i + 1]

            def _series(vals, color, width=1):
                pts = [{"time": t, "value": float(v)}
                       for t, v in zip(times, vals)
                       if np.isfinite(v)]
                if len(pts) > 1:
                    cfg["lineSeries"].append(
                        {"color": color, "width": width,
                         "points": pts})
            _series([f.ichimoku.cloud_top for f in fwin],
                    "rgba(38,166,154,0.55)")
            _series([f.ichimoku.cloud_bottom for f in fwin],
                    "rgba(239,83,80,0.55)")
            _series([f.bollinger.upper for f in fwin], "#5b8def")
            _series([f.bollinger.mid for f in fwin], "#5b8def")
            _series([f.bollinger.lower for f in fwin], "#5b8def")
        # Zones: nearest-first relevance caps (the drawing rule).
        for g in sorted(state.active_fvgs,
                        key=lambda z: abs(z.midpoint - state.close))[:6]:
            col = _UP if g.direction == 1 else _DOWN
            pos = max(g.created_at, start) - start
            cfg["bands"].append({
                "top": float(g.top), "bottom": float(g.bottom),
                "from": times[pos] if 0 <= pos < len(times) else None,
                "fill": ("rgba(38,166,154,0.16)" if g.direction == 1
                         else "rgba(239,83,80,0.16)"),
                "stroke": col})
            # No axis chip for the FVG mid: the band + stroke is
            # the object; a chip per zone piles onto trade labels.
            cfg["lines"].append(_line(g.midpoint, col, "",
                                      width=1, style=_DOTTED))
        for ob in sorted(state.active_obs,
                         key=lambda z: abs(
                             0.5 * (z.top + z.bottom) - state.close))[:4]:
            col = _UP if ob.direction == 1 else _DOWN
            pos = max(ob.created_at, start) - start
            cfg["bands"].append({
                "top": float(ob.top), "bottom": float(ob.bottom),
                "from": times[pos] if 0 <= pos < len(times) else None,
                "fill": ("rgba(38,166,154,0.07)" if ob.direction == 1
                         else "rgba(239,83,80,0.07)"),
                "stroke": col})
        cfg["markers"] += _swing_markers(state, view, start)
        for p in state.pools_above:
            cfg["lines"].append(_line(
                p.price, "#e08a00", f"BSL {_fmt(p.price)} x{p.strength}",
                width=1, style=_DASHED))
        for p in state.pools_below:
            cfg["lines"].append(_line(
                p.price, "#00838f", f"SSL {_fmt(p.price)} x{p.strength}",
                width=1, style=_DASHED))
        fs = getattr(state, "features", None)
        if fs is not None:
            for line in fs.trendlines.active:
                xa = max(start, line.anchor1_index)
                pts = [{"time": times[xa - start],
                        "value": float(line.price_at(xa))},
                       {"time": times[-1],
                        "value": float(line.price_at(sig_i))}]
                cfg["lineSeries"].append({
                    "color": "#7e57c2" if line.direction == 1
                    else "#5c6bc0", "width": 2, "points": pts})
            fib = fs.fib
            relevant = fib.at_fib or fib.in_ote_long \
                or fib.in_ote_short
            if fib.levels and (relevant or style == "blueprint"):
                for frac, price in fib.levels:
                    cfg["lines"].append(_line(
                        price, "#8d6e00", f"Fib {frac:.3f}",
                        width=1, style=_DOTTED))

    if signal is not None:
        d = _direction(getattr(signal, "direction", None))
        entry_ref = _exact(getattr(signal, "entry_ref", None))
        invalidation = _exact(getattr(signal, "invalidation", None))
        zone = getattr(signal, "entry_zone", None)
        zlo = _exact(zone[0]) if isinstance(
            zone, (list, tuple)) and len(zone) >= 2 else None
        zhi = _exact(zone[1]) if isinstance(
            zone, (list, tuple)) and len(zone) >= 2 else None
        if zlo is not None and zhi is not None and zhi >= zlo > 0 \
                and times:
            cfg["bands"].append({
                "top": zhi, "bottom": zlo,
                "from": times[-1], "fill": "rgba(247,185,36,0.28)",
                "stroke": "#f7b924"})
        if entry_ref is not None and entry_ref > 0:
            cfg["lines"].append(_line(
                entry_ref, "#c99700", f"ENTRY {_fmt(entry_ref)}",
                width=3))
        if invalidation is not None and invalidation > 0:
            cfg["lines"].append(_line(
                invalidation, "#d32f2f",
                f"STOP {_fmt(invalidation)}", width=3))
        risk = abs(entry_ref - invalidation) \
            if entry_ref is not None and invalidation is not None \
            else 0.0
        raw_targets = getattr(signal, "targets", None)
        targets = [t for t in (_exact(t) for t in raw_targets)
                   if t is not None and t > 0][:20] \
            if isinstance(raw_targets, (list, tuple)) else []
        for j, t in enumerate(targets):
            cfg["lines"].append(_line(t, "#2e7d32",
                                      f"T{j + 1} {_fmt(t)}",
                                      width=2, style=_DASHED))
        if risk > 0 and d:
            t2r = entry_ref + d * 2.0 * risk
            if style != "signal" or not any(
                    abs(t2r - t) < 0.25 * risk
                    for t in targets):
                cfg["lines"].append(_line(t2r, "#2e7d32", "2R",
                                          width=1, style=_DOTTED))
        if times and d:
            cfg["markers"].append({
            "time": times[-1],
            "position": "belowBar" if d == 1 else "aboveBar",
            "color": "#f7b924",
            "shape": "arrowUp" if d == 1 else "arrowDown",
            "text": ""})
        candidates += [v for v in (invalidation, entry_ref)
                       if v is not None] + targets
        kind = getattr(signal, "kind", None)
        cfg["header"].update({
            "direction": d,
            "score_value": _exact(getattr(signal, "score", None)),
            "kind": kind[:128] if isinstance(kind, str) else "",
            "is_golden": getattr(signal, "is_golden", False) is True,
            "entry": entry_ref,
            "zone": [zlo, zhi],
            "stop": invalidation,
            "targets": targets,
            "atr": _exact(getattr(signal, "atr", None))})
    ts = getattr(state, "timestamp", None)
    cfg["header"]["timestamp"] = ts.strftime("%Y-%m-%d %H:%M UTC") \
        if hasattr(ts, "strftime") else (
            ts[:64] if isinstance(ts, str) else "")
    return _finish_cfg(cfg, candidates)


# ------------------------------------------------------- render_mt5_signal
def mt5_verdict_lines(*, direction, instrument, playbook, shown_score,
                      verdict, bias_d1, bias_h4, trigger, clock,
                      entry, stop, broker_stop, fill_price,
                      targets) -> list:
    """The verdict box lines — ONE builder for both rungs, so the
    JS page and the matplotlib fallback can never disagree."""
    direction = _direction(direction)
    arrow = "▲ LONG" if direction == 1 else \
        "▼ SHORT" if direction == -1 else "FLAT"
    score = str(shown_score)[:64] if shown_score is not None else ""
    if not score or any(w in score.lower()
                        for w in ("nan", "inf", "none")):
        score = "Score unavailable"
    lines = [f"{arrow} {instrument} — {playbook} · {score}"]
    if isinstance(verdict, dict):
        def _bias(v):
            return int(v) if isinstance(v, numbers.Integral) \
                and not isinstance(v, bool) else 0
        lines.append(f"D1 {_bias(bias_d1):+d} / H4 {_bias(bias_h4):+d}"
                     + (f" / {trigger}" if trigger not in (None, "?")
                        else "")
                     + f" / {clock}")
        parts = []
        amd = verdict.get("amd_phase")
        if amd not in (None, "?"):
            parts.append(f"AMD: {amd}")
        qm = verdict.get("qm")
        qm_status = qm.get("status") if isinstance(qm, dict) else None
        if qm_status not in (None, "?"):
            parts.append(f"QM: {qm_status}")
        vol_d = verdict.get("volume")
        vol = vol_d.get("volume_ratio") \
            if isinstance(vol_d, dict) else None
        if vol not in (None, "?"):
            parts.append(f"vol: {vol}")
        if parts:
            lines.append(" · ".join(str(x)[:200] for x in parts))
    stop_line = f"Entry {_fmt(entry)} · Stop {_fmt(stop)} (structural)"
    stop_line += (f" · Broker SL {_fmt(broker_stop)}"
                  if broker_stop is not None
                  else " · Broker SL pending at placement")
    if fill_price is not None:
        stop_line += f" · Fill {_fmt(fill_price)}"
    lines.append(stop_line)
    try:
        shown, total = chart_targets(targets, entry=entry,
                                     direction=direction)
    except Exception:  # noqa: BLE001 — junk targets, no ladder line
        shown, total = [], 0
    if total > len(shown):
        lines.append(f"Targets charted: first {len(shown) - 1} "
                     f"+ ladder top, of {total} planned legs")
    return lines


def build_mt5_study_models(h1, *, zone, entry, stop, targets=None,
                           direction=0, verdict=None, playbook="",
                           score=None, decision_score=None,
                           broker_stop=None, instrument="XAUUSD",
                           fill_price=None, window=120, h4=None,
                           entry_frame=None, entry_clock=None,
                           style="classic", h4_window=60,
                           entry_window=60, nearby_zones=None,
                           fib_levels=None, fib_range=None,
                           ote_band=None, qm_pattern=None,
                           clocks=None, frames=None) -> list:
    """The three study-panel models, mirroring
    ``engine.render_mt5_signal``'s panel resolution and studies."""
    targets = [t for t in (_exact(t) for t in targets)
               if t is not None][:20] \
        if isinstance(targets, (list, tuple)) else []
    entry, stop = _exact(entry), _exact(stop)
    broker_stop, fill_price = _exact(broker_stop), _exact(fill_price)
    direction = _direction(direction)
    if not isinstance(verdict, dict):
        verdict = None
    window = _dim(window, 120, 1, 2000)
    h4_window = _dim(h4_window, 60, 1, 2000)
    entry_window = _dim(entry_window, 60, 1, 2000)
    risk = (abs(entry - broker_stop)
            if entry is not None and broker_stop is not None
            else abs(entry - stop)
            if entry is not None and stop is not None else 0.0)
    shown_score = score_text(decision_score, fallback=score)
    clock = entry_clock or (verdict or {}).get("entry_clock") or "M15"
    if clocks is not None:
        clock = clocks.entry_tf
    def _bias(v):
        return int(v) if isinstance(v, numbers.Integral) \
            and not isinstance(v, bool) else 0
    bias_d1 = _bias((verdict or {}).get("bias_d1", 0))
    bias_h4 = _bias((verdict or {}).get("bias_h4", 0))
    trigger = (verdict or {}).get("trigger") or "?"
    if clocks is not None:
        all_frames = dict(frames or {})
        if all_frames.get("H1") is None and h1 is not None:
            all_frames["H1"] = h1
        panels = [
            [all_frames.get(clocks.management_tf), window,
             f"{clocks.management_tf} — trade", False, None,
             clocks.management_tf == "H1"],
            [all_frames.get(clocks.context_tf), h4_window,
             (f"{clocks.context_tf} — context · D1 bias {bias_d1:+d}"
              f" · H4 bias {bias_h4:+d}"), True, None,
             clocks.context_tf == "H1"],
            [all_frames.get(clocks.entry_tf), entry_window,
             f"{clocks.entry_tf} — entry", False, "ENTRY",
             clocks.entry_tf == "H1"]]
        if trigger != "?":
            for p, tf in zip(panels, (clocks.management_tf,
                                      clocks.context_tf,
                                      clocks.entry_tf)):
                if tf == "H1":
                    p[4] = f"TRIGGER {trigger}"
                    break
        panel_tfs = [clocks.management_tf, clocks.context_tf,
                     clocks.entry_tf]
    else:
        h1_role = panel_role("H1", playbook=playbook, entry_clock=clock)
        h1_title = f"H1 — {h1_role}"
        if trigger != "?":
            h1_title += f": {trigger}"
        panels = [
            [h4, h4_window,
             (f"H4 — structure · D1 bias {bias_d1:+d} · "
              f"H4 bias {bias_h4:+d}"), True, None, False],
            [h1, window, h1_title, False,
             f"TRIGGER {trigger}" if trigger != "?" else None, True],
            [entry_frame, entry_window, f"{clock} — entry", False,
             "ENTRY", False]]
        panel_tfs = ["H4", "H1", clock]
    verdict_lines = mt5_verdict_lines(
        direction=direction, instrument=instrument,
        playbook=playbook, shown_score=shown_score, verdict=verdict,
        bias_d1=bias_d1, bias_h4=bias_h4, trigger=trigger,
        clock=clock, entry=entry, stop=stop, broker_stop=broker_stop,
        fill_price=fill_price, targets=targets)
    dark = style == "blueprint"
    out = []
    verdict_done = False
    for pi, (frame, win, title, show_zone, marker, is_h1) \
            in enumerate(panels):
        cfg: dict = {
            "style": style, "dark": dark, "width": 1600,
            "height": 560, "rightOffset": 12, "fontSize": 15, "volumePane": True,
            "topMargin": 0.09,
            "bars": [], "volume": None, "lines": [], "bands": [],
            "timeBands": [], "markers": [], "lineSeries": [],
            "ledger": [], "header": {
                "instrument": instrument, "title": title,
                "playbook": playbook, "score": shown_score,
                "tf": panel_tfs[pi]}}
        if dark:
            cfg["candleColors"] = {
                "up": "rgba(38,166,154,0.55)",
                "down": "rgba(239,83,80,0.55)"}
        try:
            frame_empty = frame is None or len(frame) == 0 \
                or not hasattr(frame, "iloc")
        except Exception:  # noqa: BLE001
            frame_empty = True
        if frame_empty:
            cfg["unavailable"] = (
                f"{title.split(' —')[0]} frame unavailable — "
                "panel not charted (no bars invented)")
            out.append(cfg)
            continue
        view = frame.iloc[-win:]
        times = [_epoch(t) for t in view.index]
        cfg["bars"] = tv_page._bars_json(view)
        cfg["volume"] = tv_page._volume_json(view)
        cfg["timeBands"] = _killzone_bands(view)
        candidates = [v for v in (stop, entry) if v is not None] \
            + list(targets)
        if broker_stop is not None:
            candidates.append(broker_stop)
        if fill_price is not None:
            candidates.append(fill_price)
        if show_zone and isinstance(zone, dict):
            ztop = _exact(zone.get("top")) or 0
            zbot = _exact(zone.get("bottom")) or 0
            if ztop > zbot > 0:
                cfg["bands"].append({
                    "top": ztop, "bottom": zbot,
                    "fill": "rgba(247,185,36,0.25)",
                    "stroke": "#b8860b"})
                cfg["lines"].append(_line(
                    ztop, "#b8860b",
                    f"{panel_tfs[pi]} ZONE {zone.get('kind', '')} "
                    f"{_fmt(zbot)}–{_fmt(ztop)}",
                    width=1, style=_DASHED))
                candidates += [ztop, zbot]
        for z in (nearby_zones[:50]
                  if isinstance(nearby_zones, (list, tuple)) else []):
            if not isinstance(z, dict):
                continue
            lvl = _exact(z.get("level"))
            if lvl is None:
                continue
            side, tier = z.get("side", ""), z.get("tier", "")
            col = (_UP if side == "support"
                   else _DOWN if side == "resistance" else "#6e7686")
            tf = str(z.get("tf", "") or "")
            cfg["lines"].append(_line(
                lvl, col,
                f"{tf + ' ' if tf else ''}{tier} {lvl:.1f}",
                width=2 if tier == "MAJOR" else 1,
                style=_SOLID if tier == "MAJOR" else _DASHED))
        if is_h1:
            if isinstance(fib_range, (list, tuple)) \
                    and len(fib_range) >= 2 \
                    and _exact(fib_range[0]) is not None \
                    and _exact(fib_range[1]) is not None:
                lo_r, hi_r = _exact(fib_range[0]), _exact(fib_range[1])
                if hi_r > lo_r:
                    eq = 0.5 * (lo_r + hi_r)
                    cfg["bands"] += [
                        {"top": hi_r, "bottom": eq,
                         "fill": "rgba(239,83,80,0.045)"},
                        {"top": eq, "bottom": lo_r,
                         "fill": "rgba(38,166,154,0.045)"}]
                    cfg["lines"].append(_line(
                        eq, "#6e7686", "EQ", width=1, style=_DASHED))
            for item in (fib_levels[:20]
                         if isinstance(fib_levels, (list, tuple))
                         else []):
                if not isinstance(item, (list, tuple)) \
                        or len(item) < 2:
                    continue
                frac, price = _exact(item[0]), _exact(item[1])
                if frac is None or price is None:
                    continue
                cfg["lines"].append(_line(
                    price, "#8d6e00", f"Fib {frac:.3f}",
                    width=1, style=_DASHED))
            if isinstance(ote_band, (list, tuple)) \
                    and len(ote_band) >= 2 \
                    and _exact(ote_band[0]) is not None \
                    and _exact(ote_band[1]) is not None \
                    and _exact(ote_band[1]) > _exact(ote_band[0]):
                cfg["bands"].append({
                    "top": _exact(ote_band[1]),
                    "bottom": _exact(ote_band[0]),
                    "fill": "rgba(141,110,0,0.10)"})
                cfg["lines"].append(_line(
                    ote_band[1], "#8d6e00", "OTE",
                    width=1, style=_DASHED))
        if pi == 2 and isinstance(qm_pattern, dict):
            for key, label, style_ in (
                    ("head", "QM HEAD", _DOTTED),
                    ("neckline", "QM NECKLINE", _DASHED),
                    ("level", "QM LEVEL", _LARGE_DASHED)):
                if _exact(qm_pattern.get(key)) is not None:
                    v = _exact(qm_pattern[key])
                    cfg["lines"].append(_line(
                        v, "#8e24aa", f"{label} {_fmt(v)}",
                        width=2, style=style_))
                    candidates.append(v)
            touch = qm_pattern.get("touch_ts")
            if touch is not None:
                import pandas as pd
                try:
                    pos = view.index.get_loc(pd.Timestamp(touch))
                except (KeyError, TypeError, ValueError):
                    pos = None
                if isinstance(pos, (int, np.integer)) \
                        and 0 <= pos < len(times):
                    cfg["markers"].append({
                        "time": times[pos], "position": "aboveBar",
                        "color": "#8e24aa", "shape": "circle",
                        "text": "QM TOUCH"})
        # Shared trade levels, identical on every panel.
        cfg["lines"].append(_line(entry, "#c99700",
                                  f"ENTRY {_fmt(entry)}", width=3))
        cfg["lines"].append(_line(
            stop, "#d32f2f", f"STOP {_fmt(stop)} (structural)",
            width=3))
        if broker_stop is not None:
            cfg["lines"].append(_line(
                broker_stop, "#ff7043",
                f"BROKER SL {_fmt(broker_stop)}", width=3))
        shown, total = chart_targets(targets, entry=entry,
                                     direction=direction)
        for rank, t in shown:
            cfg["lines"].append(_line(
                t, "#2e7d32",
                f"T{rank} {_fmt(t)}"
                + (" (ladder top)" if rank == total and total > 3
                   else ""), width=2, style=_DASHED))
        if risk > 0 and direction and entry is not None:
            cfg["lines"].append(_line(
                entry + direction * 2.0 * risk, "#2e7d32", "2R",
                width=1, style=_DOTTED))
        if fill_price is not None:
            cfg["lines"].append(_line(
                fill_price, "#7e57c2", f"FILL {_fmt(fill_price)}",
                width=3, style=_DASHED))
        if marker is not None:
            cfg["markers"].append({
                "time": times[-1], "position": "aboveBar",
                "color": "#7e57c2", "shape": "arrowDown",
                "text": marker})
        if not verdict_done:
            cfg["ledger"] = verdict_lines
            verdict_done = True
        out.append(_finish_cfg(cfg, candidates))
    return out


# ---------------------------------------------------------------- pages
_PAGE_CSS = """
*{box-sizing:border-box}html,body{margin:0;padding:0}
body{font-family:-apple-system,'Segoe UI',Roboto,'Helvetica Neue',
Arial,sans-serif;background:%(bg)s;color:%(fg)s;overflow:hidden}
.hdr{padding:14px 20px 8px;border-bottom:1px solid %(edge)s}
.hdr .row1{display:flex;align-items:baseline;gap:14px}
.sym{font-size:30px;font-weight:800;letter-spacing:.02em}
.dim{color:%(muted)s;font-size:17px}
.role{margin-left:auto;font-size:17px;font-weight:700;
color:%(muted)s;text-align:right}
.ohlc{font-size:16px;color:%(muted)s;margin-top:4px;
font-variant-numeric:tabular-nums}
.ohlc b{color:%(fg)s}
.ledger{padding:8px 20px;font-family:ui-monospace,'DejaVu Sans Mono',
monospace;font-size:14.5px;line-height:1.45;color:%(fg)s;
border-top:1px solid %(edge)s;columns:2;column-gap:36px}
.foot{padding:4px 20px 8px;font-size:12.5px;color:%(muted)s}
.msg{display:flex;align-items:center;justify-content:center;
font-size:22px;color:%(muted)s}
.signal-hdr{padding:26px 30px 18px}
.signal-hdr .dir{font-size:52px;font-weight:800}
.signal-hdr .score{float:right;font-size:40px;font-weight:800}
.signal-hdr .lv{font-size:30px;font-weight:700;margin-top:14px;
font-variant-numeric:tabular-nums}
.signal-hdr .sub{font-size:21px;color:%(muted)s;margin-top:10px}
"""

_THEMES = {
    False: {"bg": "#ffffff", "fg": "#131722", "muted": "#6e7686",
            "edge": "#e6e8ee"},
    True: {"bg": "#131722", "fg": "#d1d4dc", "muted": "#8b93a7",
           "edge": "#232a38"},
}


def _esc(text) -> str:
    if not isinstance(text, str):
        return ""
    clean = "".join(c if c.isprintable() else " " for c in text)
    return _html.escape(clean[:1024], quote=True)


def build_chart_page(cfg: dict) -> str:
    """One self-contained LWC page from a model cfg (screenshot
    geometry = cfg width/height). Junk dims/model degrade to
    defaults/dashes: a missing width crashed, a huge height
    made a 10**9px page, direction 0 drew SHORT, NaN score
    printed "score nan"."""
    if not isinstance(cfg, dict):
        cfg = {}
    width = _dim(cfg.get("width"), 1200, 320, 4000)
    height = _dim(cfg.get("height"), 1000, 240, 4000)
    dark = cfg.get("dark") is True
    theme = _THEMES[dark]
    header = cfg.get("header") if isinstance(
        cfg.get("header"), dict) else {}
    ledger = [str(x)[:500] for x in cfg["ledger"][:50]
              if isinstance(x, str)] \
        if isinstance(cfg.get("ledger"), (list, tuple)) else []
    style = cfg.get("style") if isinstance(cfg.get("style"), str) \
        else ""
    if style == "signal" and header.get("direction") is not None:
        d = _direction(header.get("direction"))
        tint = "#e9f6f3" if d == 1 else "#fdecea" if d == -1 \
            else theme["bg"]
        dir_col = "#1b7f75" if d == 1 else "#d43d3a" if d == -1 \
            else theme["muted"]
        arrow = "▲ LONG" if d == 1 else "▼ SHORT" if d == -1 \
            else "FLAT"
        golden = "  ★ GOLDEN" if header.get("is_golden") is True else ""
        entry, stop = _exact(header.get("entry")), \
            _exact(header.get("stop"))
        risk = abs(entry - stop) if entry is not None \
            and stop is not None else 0.0
        risk_txt = f"STOP&nbsp;&nbsp;{_fmt(stop)}"
        atr = _exact(header.get("atr"))
        if atr is not None and atr > 0 and risk > 0:
            risk_txt += (f"&nbsp;&nbsp;&nbsp;risk {risk:.1f} "
                         f"({risk / atr:.2f}× ATR)")
        raw_targets = header.get("targets")
        targets = "&nbsp;&nbsp;&nbsp;&nbsp;".join(
            f"T{j + 1} {_fmt(t)}"
            for j, t in enumerate(raw_targets[:10])
            if _exact(t) is not None) \
            if isinstance(raw_targets, (list, tuple)) else ""
        zone = header.get("zone")
        zone_txt = ""
        if isinstance(zone, (list, tuple)) and len(zone) >= 2 \
                and _exact(zone[0]) is not None \
                and _exact(zone[1]) is not None:
            zone_txt = (f'<span style="color:{theme["fg"]};'
                        f'font-size:22px">&nbsp;&nbsp;zone '
                        f'{_fmt(zone[0])}–{_fmt(zone[1])}</span>')
        score = _exact(header.get("score_value"))
        score_txt = f"score {score:.0f}" if score is not None \
            else "score —"
        header_html = (
            f'<div class="signal-hdr" style="background:{tint}">'
            f'<span class="score">{score_txt}</span>'
            f'<div class="dir" style="color:{dir_col}">{arrow} '
            f'{_esc(header.get("instrument", ""))}{golden}</div>'
            f'<div class="lv" style="color:#8a6d00">ENTRY&nbsp;&nbsp;'
            f'{_fmt(entry)}{zone_txt}</div>'
            f'<div class="lv" style="color:#d43d3a">{risk_txt}</div>'
            + (f'<div class="lv" style="color:#1b7f75">{targets}</div>'
               if targets else "")
            + f'<div class="sub">{_esc(header.get("kind", ""))} · '
              f'{_esc(header.get("timestamp", ""))}</div></div>')
        header_h = 264 if targets else 216
    elif style == "signal":
        header_html = (
            f'<div class="signal-hdr"><div class="dir">'
            f'{_esc(header.get("instrument", ""))} · '
            f'{_esc(header.get("timeframe", ""))}</div>'
            f'<div class="sub">market read · '
            f'{_esc(header.get("timestamp", ""))}</div></div>')
        header_h = 170
    else:
        title = header.get("title") or " · ".join(
            x for x in (header.get("timeframe"),
                        str(header.get("style", "")).replace("_", "-"),
                        header.get("timestamp"))
            if isinstance(x, str) and x)
        bits = " · ".join(x for x in (header.get("playbook"),
                                      header.get("score"))
                          if isinstance(x, str) and x)
        from .safe_json import clean_bar_dicts
        bars = clean_bar_dicts(cfg.get("bars"))
        ohlc = ""
        if bars:
            last = bars[-1]
            chg = last["close"] - last["open"]
            col = _UP if chg >= 0 else _DOWN
            ohlc = (f"O <b>{_fmt(last['open'])}</b> · "
                    f"H <b>{_fmt(last['high'])}</b> · "
                    f"L <b>{_fmt(last['low'])}</b> · "
                    f"C <b style='color:{col}'>"
                    f"{_fmt(last['close'])}</b>")
        header_html = (
            f'<div class="hdr"><div class="row1">'
            f'<span class="sym">{_esc(header.get("instrument", ""))}'
            f'</span><span class="dim">{_esc(bits)}</span>'
            f'<span class="role">{_esc(title)}</span></div>'
            f'<div class="ohlc">{ohlc}</div></div>')
        header_h = 96
    ledger_html = ""
    ledger_h = 0
    if ledger and style != "signal":
        rows = -(-len(ledger) // 2)
        ledger_h = 16 + 22 * rows
        ledger_html = '<div class="ledger">' + "".join(
            f"<div>{_esc(line)}</div>" for line in ledger) + "</div>"
    foot_h = 30
    chart_h = max(120, height - header_h - ledger_h - foot_h)
    chart_cfg = dict(cfg)
    from .safe_json import clean_bar_dicts as _clean_bars
    chart_cfg["bars"] = _clean_bars(cfg.get("bars"))
    chart_cfg["width"] = width - 8
    chart_cfg["height"] = chart_h
    chart_cfg["ledger"] = ledger
    if isinstance(cfg.get("unavailable"), str) \
            and cfg["unavailable"]:
        body_chart = (f'<div class="msg" style="height:{chart_h}px">'
                      f'{_esc(cfg["unavailable"])}</div>')
        scripts = ""
    else:
        body_chart = (f'<div id="chart" style="width:{width - 8}px;'
                      f'height:{chart_h}px;margin:0 4px"></div>')
        scripts = (
            f"<script>{tv_page.lwc_js()}</script>"
            f'<script id="chart-cfg" type="application/json">'
            f"{tv_page._json_for_html(chart_cfg)}</script>"
            f"<script>{tv_page.CHART_BUILDER_JS}</script>"
            "<script>(function(){const cfg=JSON.parse(document."
            "getElementById('chart-cfg').textContent);"
            "window.GsChart.build(document.getElementById('chart'),"
            "cfg,{interactive:false,dark:!!cfg.dark,"
            "fontSize:cfg.fontSize||15});})();</script>")
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>{_esc(header.get('instrument', 'GoldenSwing'))} "
        f"{_esc(style)}</title>"
        f"<style>{_PAGE_CSS % theme}</style></head><body>"
        f"{header_html}{body_chart}{ledger_html}"
        '<div class="foot">TradingView Lightweight Charts™ · '
        "the journal record, rendered</div>"
        f"{scripts}</body></html>")


def screenshot_page(page: str, *, width: int, height: int):
    """(png, rung) or None — the shared screenshot ladder."""
    if forced_matplotlib() or not isinstance(page, str):
        return None
    return screenshot.screenshot_html(
        page, width=_dim(width, 1200, 320, 4000),
        height=_dim(height, 1000, 240, 4000))


def stamp(png: bytes, rung: str | None) -> bytes:
    return screenshot.stamp_png_text(png, {
        "Software": "GoldenSwing charts",
        "Renderer": (f"lightweight-charts-{tv_page.LWC_VERSION}"
                     f"+{rung}" if rung else "matplotlib-fallback")})


# ---------------------------------------------------------------- bento
def _bento_fin(x):
    # Exact finite measurement: str/bytes/bool/NaN/inf, 10**400
    # (float() OverflowError) and absurd magnitudes (1e308 ->
    # 309-digit card numbers) are unavailable, never rendered.
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        v = float(x)
    except OverflowError:
        return None
    return v if math.isfinite(v) and abs(v) <= 1e15 else None


def _bento_count(x):
    v = _bento_fin(x)
    if v is None or v < 0 or v > 1_000_000_000 or v != int(v):
        return None
    return int(v)


def build_bento_model(stats: dict, *, kind: str,
                      ticker_text: str | None = None) -> dict:
    """The bento card model: every formatted string the desk /
    recap cards draw, computed ONCE here so the JS page and the
    matplotlib fallback render the same numbers and the same
    honesty language. ``kind`` is "desk" or "recap".

    Corrupt values are unavailable, never printed: a NaN P&L
    rendered "+nan", ``halted="false"`` read as a risk halt, a
    150% win rate and negative counts drew as fact. Absent P&L
    with no closes stays the real zero the contract names; a
    present-but-corrupt P&L is a dash."""
    if kind not in ("desk", "recap"):
        raise ValueError(f"unknown bento kind {kind!r}")
    if not isinstance(stats, dict):
        stats = {}
    def _line(v, cap=200):
        if not isinstance(v, str):
            return ""
        text = "".join(
            ch if ch.isprintable() and ch not in "\u2028\u2029"
            else " " for ch in v)
        return " ".join(text.split())[:cap]
    day = _line(stats.get("day"), 64)
    pnl_raw = stats.get("pnl")
    pnl = _bento_fin(pnl_raw)
    # Absent P&L is the real zero ONLY with no closes; with
    # closes it is unknown money, never +0.00.
    _trades_raw = _bento_count(stats.get("trades"))
    pnl_known = pnl is not None or (
        pnl_raw is None and not _trades_raw)
    if pnl is None:
        pnl = 0.0
    r_net = _bento_fin(stats.get("r_net"))
    trades_raw = _bento_count(stats.get("trades"))
    trades = trades_raw or 0
    wins = _bento_count(stats.get("wins")) or 0
    losses = _bento_count(stats.get("losses")) or 0
    book_unknown = False
    if wins + losses > trades:
        # Inconsistent book: counts are unknown, never
        # fabricated zeros dressed as an empty day.
        book_unknown = True
        trades = wins = losses = 0
    if trades_raw is None and stats.get("trades") is not None:
        book_unknown = True
    win_rate = _bento_fin(stats.get("win_rate"))
    if win_rate is not None and not 0.0 <= win_rate <= 100.0:
        win_rate = None
    if not trades:
        win_rate = None
    # The rate must be reachable from W/L counts: fully decided
    # it must match; partially decided it must lie between the
    # decided-win floor and ceiling.
    if win_rate is not None and trades:
        lo = 100.0 * wins / trades
        hi = 100.0 * (wins + trades - wins - losses) / trades
        if not lo - 1.0 <= win_rate <= hi + 1.0:
            win_rate = None
    if book_unknown:
        win_rate = None
    open_positions = _bento_count(stats.get("open_positions"))
    equity = _bento_fin(stats.get("equity"))
    balance = _bento_fin(stats.get("balance"))
    currency = _line(stats.get("currency"), 16)
    drawdown = _bento_fin(stats.get("drawdown_pct"))
    if drawdown is not None and not 0.0 <= drawdown <= 1.0:
        drawdown = None
    limit = _bento_fin(stats.get("drawdown_limit"))
    if limit is None or not 0.0 < limit <= 1.0:
        limit = 0.15
    halted = stats.get("halted") is True
    halt_reason = _line(stats.get("halt_reason"), 200)
    target = _bento_fin(stats.get("monthly_target"))
    if target is not None and target <= 0:
        target = None
    month_pnl = _bento_fin(stats.get("month_pnl"))
    month_pct = _bento_fin(stats.get("month_pct"))
    month_label = _line(stats.get("month_label"), 32)
    if not pnl_known:
        pnl_sub = "P&L unavailable — journal read corrupt"
    elif book_unknown:
        pnl_sub = "trade counts unavailable — journal read corrupt"
    elif trades:
        r_txt = f"{r_net:+.2f}R · " if r_net is not None else ""
        pnl_sub = f"{r_txt}{trades} closed · {wins}W / {losses}L"
        _pnl_unk = _bento_count(stats.get("pnl_unknown")) or 0
        if _pnl_unk:
            pnl_sub += f" · {_pnl_unk} PnL unknown excluded"
    else:
        pnl_sub = "no closed trades — nothing realized"
    if currency:
        pnl_sub = currency + " · " + pnl_sub
    model: dict = {
        "kind": kind, "day": day,
        "width": 1200, "height": 627 if kind == "desk" else 700,
        "halted": halted,
        "halt_badge": ("RISK HALT ACTIVE"
                       + (f" — {halt_reason[:80]}" if halt_reason
                          else "")) if halted else None,
        "pnl": pnl if pnl_known else None,
        "pnl_text": f"{pnl:+,.2f}" if pnl_known else "—",
        "pnl_sub": pnl_sub,
        "win_rate_text": (None if win_rate is None
                          else f"{win_rate:.0f}%"),
        "win_rate_sub": f"{wins}W / {losses}L of {trades} closed",
        "win_rate_unavailable": "no closed trades this day",
        "trades": trades, "wins": wins, "losses": losses,
        "open_positions": open_positions,
        "equity": equity, "balance": balance,
        "equity_text": (None if equity is None
                        else f"{equity:,.2f}"),
        "equity_sub": None,
        "equity_unavailable": "account read n/a",
        "drawdown": drawdown, "drawdown_limit": limit,
        "drawdown_label": f"DAY DRAWDOWN vs {limit:.0%} DAILY HALT",
        "ticker_text": ticker_text if isinstance(ticker_text, str)
        else None,
    }
    if equity is not None and balance is not None:
        bal = f"bal {balance:,.2f}"
        if currency:
            bal += " " + currency
        model["equity_sub"] = bal
    if kind == "desk":
        sub = "closed" if trades else "nothing closed"
        if trades and open_positions is not None:
            sub += f" · {open_positions} open"
        model["trades_sub"] = sub
    else:
        model["open_text"] = (None if open_positions is None
                              else str(open_positions))
        model["open_unavailable"] = "read n/a"
    if target is not None:
        lab = "MONTH TARGET"
        if month_label:
            lab += " — " + month_label.upper()
        # % must agree with month P&L / target; a contradicting
        # percent is unavailable, never drawn as progress.
        pct_ok = month_pnl is not None and month_pct is not None \
            and abs(month_pct - 100.0 * month_pnl / target) <= 1.0
        strip = {"label": lab,
                 "pct": month_pct if pct_ok else None,
                 "unavailable": not pct_ok}
        if not strip["unavailable"]:
            strip["pct_text"] = f"{month_pct:+.0f}%"
            amt = f"{month_pnl:+,.2f} of {target:,.2f}"
            if currency:
                amt += " " + currency
            strip["amount_text"] = amt
        model["target"] = strip
    else:
        model["target"] = None
    if drawdown is None:
        model["drawdown_unavailable"] = (
            "drawdown unavailable — no day-start balance recorded")
    else:
        dd = drawdown
        model["drawdown_text"] = f"{dd:.1%}"
        model["drawdown_frac"] = max(0.0, min(1.0, dd / limit))
        if halted:
            model["drawdown_state"] = "HALTED"
            model["drawdown_state_down"] = True
        elif dd >= limit:
            model["drawdown_state"] = "at / over the halt"
            model["drawdown_state_down"] = True
        else:
            model["drawdown_state"] = f"{limit - dd:.1%} of room"
            model["drawdown_state_down"] = False
    return model


_BENTO_CSS = """
*{box-sizing:border-box}html,body{margin:0;padding:0}
body{font-family:-apple-system,'Segoe UI',Roboto,'Helvetica Neue',
Arial,sans-serif;background:#ffffff;color:#131722;overflow:hidden;
padding:20px 24px 14px;height:100vh;display:flex;flex-direction:column}
.hdr{display:flex;align-items:baseline;gap:18px;
border-bottom:2px solid #e6e8ee;padding-bottom:12px}
.wordmark{font-size:30px;font-weight:800;letter-spacing:.03em}
.sub{font-size:17px;font-weight:700;color:#6e7686;letter-spacing:.08em}
.day{margin-left:auto;font-family:ui-monospace,monospace;
font-size:19px;color:#6e7686}
.halt{text-align:center;color:#ef5350;font-weight:800;
font-size:17px;margin-top:10px}
.grid{display:grid;grid-template-columns:1.45fr 1fr;gap:14px;
margin-top:14px;flex:1;min-height:0}
.tile{background:#f7f8fa;border:1px solid #e6e8ee;border-radius:14px;
padding:14px 20px;overflow:hidden}
.label{font-size:14px;font-weight:800;letter-spacing:.09em;
color:#6e7686}
.hero{font-family:ui-monospace,'DejaVu Sans Mono',monospace;
font-size:60px;font-weight:800;text-align:center;margin:12px 0 4px;
font-variant-numeric:tabular-nums}
.hero-sub{text-align:center;font-size:17px}
.big{font-family:ui-monospace,'DejaVu Sans Mono',monospace;
font-size:44px;font-weight:800;text-align:center;margin:8px 0 2px;
font-variant-numeric:tabular-nums}
.mid{font-family:ui-monospace,'DejaVu Sans Mono',monospace;
font-size:36px;font-weight:800;text-align:center;margin:6px 0 2px;
font-variant-numeric:tabular-nums}
.tile-sub{text-align:center;color:#6e7686;font-size:15px}
.dash{font-family:ui-monospace,monospace;font-size:38px;
font-weight:800;text-align:center;color:#6e7686;margin:6px 0 0}
.right{display:grid;grid-template-rows:1fr 1fr;gap:14px}
.pair{display:grid;grid-template-columns:1fr 1.5fr;gap:14px}
.strip{margin-top:12px;padding:12px 20px;display:flex;align-items:center;gap:18px}
.strip .label{white-space:nowrap}
.bar{position:relative;flex:1;height:16px;background:#e6e8ee;
border-radius:4px}
.bar .fill{position:absolute;left:0;top:0;bottom:0;background:#9aa3b2;
border-radius:4px}
.bar .fill.down{background:#ef5350}
.bar .tick{position:absolute;right:0;top:-6px;bottom:-6px;width:3px;
background:#ef5350}
.bar .tick.neutral{background:#6e7686}
.bar .tick-lab{position:absolute;right:0;top:-24px;font-size:11px;
font-weight:800;color:#ef5350}
.mono{font-family:ui-monospace,monospace;font-variant-numeric:
tabular-nums}
.ticker{text-align:center;font-family:ui-monospace,monospace;
font-size:18px}
.foot{margin-top:12px;color:#6e7686;font-size:15px}
.dd-num{font-size:20px;font-weight:800}
.dd-state{color:#6e7686;font-size:14px;text-align:right}
.dd-state.down{color:#ef5350}
"""


def build_bento_page(model: dict) -> str:
    """The desk/recap bento card as a self-contained HTML page
    (Magic UI Bento Grid composition, one accent: P&L sign)."""
    kind = model["kind"]
    _pnl = model.get("pnl")
    accent = "#26a69a" if _pnl is not None and _pnl > 0 else \
        "#ef5350" if _pnl is not None and _pnl < 0 else "#6e7686"
    if kind == "desk":
        header = ('<span class="wordmark">GOLDENSWING</span>'
                  '<span class="sub">DAILY DESK</span>')
    else:
        header = ('<span class="wordmark" style="font-size:24px">'
                  "GOLDENSWING — DAILY RECAP</span>")
    halt = (f'<div class="halt">{_esc(model["halt_badge"])}</div>'
            if model.get("halt_badge") else "")
    if model["win_rate_text"] is None:
        wr = (f'<div class="dash">—</div><div class="tile-sub">'
              f'{_esc(model["win_rate_unavailable"])}</div>')
    else:
        wr = (f'<div class="big">{_esc(model["win_rate_text"])}</div>'
              f'<div class="tile-sub">'
              f'{_esc(model["win_rate_sub"])}</div>')
    if kind == "desk":
        left_small = (
            f'<div class="tile"><div class="label">TRADES</div>'
            f'<div class="mid">{model["trades"]}</div>'
            f'<div class="tile-sub">{_esc(model["trades_sub"])}'
            "</div></div>")
    elif model["open_text"] is None:
        left_small = (
            '<div class="tile"><div class="label">OPEN</div>'
            f'<div class="dash">—</div><div class="tile-sub">'
            f'{_esc(model["open_unavailable"])}</div></div>')
    else:
        left_small = (
            '<div class="tile"><div class="label">OPEN</div>'
            f'<div class="mid">{_esc(model["open_text"])}</div>'
            '<div class="tile-sub">positions</div></div>')
    if model["equity_text"] is None:
        equity = (
            '<div class="tile"><div class="label">EQUITY</div>'
            f'<div class="dash">—</div><div class="tile-sub">'
            f'{_esc(model["equity_unavailable"])}</div></div>')
    else:
        sub = (f'<div class="tile-sub">{_esc(model["equity_sub"])}'
               "</div>" if model.get("equity_sub") else "")
        equity = (
            '<div class="tile"><div class="label">EQUITY</div>'
            f'<div class="mid" style="font-size:27px">'
            f'{_esc(model["equity_text"])}</div>{sub}</div>')
    strips = ""
    target = model.get("target")
    if target is not None:
        if target["unavailable"]:
            body = ('<span style="color:#6e7686">— month-to-date '
                    "P&L unavailable</span>")
        else:
            frac = max(0.0, min(1.0, float(target["pct"]) / 100.0))
            body = (
                f'<div class="bar"><div class="fill" '
                f'style="width:{frac * 100:.1f}%"></div>'
                '<div class="tick neutral"></div></div>'
                f'<span class="mono" style="font-size:20px;'
                f'font-weight:800">{_esc(target["pct_text"])}</span>'
                f'<span class="mono" style="color:#6e7686">'
                f'{_esc(target["amount_text"])}</span>')
        strips += (f'<div class="tile strip"><span class="label">'
                   f'{_esc(target["label"])}</span>{body}</div>')
    if model.get("ticker_text"):
        strips += (f'<div class="tile strip ticker" '
                   f'style="justify-content:center">'
                   f'{_esc(model["ticker_text"])}</div>')
    if model.get("drawdown_unavailable"):
        dd_body = (f'<div style="text-align:center;color:#6e7686;'
                   f'font-size:17px;margin-top:14px">'
                   f'{_esc(model["drawdown_unavailable"])}</div>')
    else:
        down = model["drawdown_state_down"]
        dd_body = (
            '<div style="display:flex;align-items:center;gap:22px;'
            'margin-top:18px">'
            f'<div class="bar"><div class="fill'
            f'{" down" if down else ""}" '
            f'style="width:{model["drawdown_frac"] * 100:.1f}%">'
            '</div><div class="tick"></div>'
            '<div class="tick-lab">HALT</div></div>'
            f'<div><div class="mono dd-num">'
            f'{_esc(model["drawdown_text"])}</div>'
            f'<div class="dd-state{" down" if down else ""}">'
            f'{_esc(model["drawdown_state"])}</div></div></div>')
    foot = ('<div class="foot">Powered by Peacethefirst</div>'
            if kind == "desk" else "")
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>GoldenSwing {kind}</title>"
        f"<style>{_BENTO_CSS}</style></head><body>"
        f'<div class="hdr">{header}<span class="day">'
        f'{_esc(model["day"])}</span></div>{halt}'
        '<div class="grid">'
        '<div class="tile"><div class="label">NET P&amp;L — '
        "CLOSED TRADES</div>"
        f'<div class="hero" style="color:{accent}">'
        f'{_esc(model["pnl_text"])}</div>'
        f'<div class="hero-sub">{_esc(model["pnl_sub"])}</div></div>'
        '<div class="right">'
        f'<div class="tile"><div class="label">WIN RATE</div>{wr}'
        "</div>"
        f'<div class="pair">{left_small}{equity}</div>'
        "</div></div>"
        f"{strips}"
        f'<div class="tile" style="margin-top:12px;padding:12px 20px">'
        f'<div class="label">{_esc(model["drawdown_label"])}</div>'
        f"{dd_body}</div>{foot}"
        '<script id="bento-model" type="application/json">'
        f"{tv_page._json_for_html(model)}</script>"
        "</body></html>")


def render_bento_png(model: dict):
    """(png, rung) for a bento model, or None for the fallback."""
    return screenshot_page(build_bento_page(model),
                           width=model["width"],
                           height=model["height"])
