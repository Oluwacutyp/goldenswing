"""Chart artifact record + review check (audit P3).

A chart is an analytical artifact, not a picture: every plotted
object carries the observation it came from, the record rides the
chart (PNG tEXt stamps + a JSON sidecar), and the review check
REJECTS a chart whose labels overlap, whose levels are stale,
whose annotations sit off-screen, or whose trade levels do not
match the signal it claims to show.

Source observation IDs, four kinds:

- ``bar:{tf}:{iso_ts}`` — one bar of one owned frame.  Verifiable:
  the review checks the bar is still inside that TF's OWNED frame.
- ``signal:{alert_id}:{as_of_iso}`` — the signal itself (its
  entry, stop, targets, entry zone, QM geometry when the pattern
  is the signal's own).  The signal is the chart's subject; it
  does not age out.
- ``event:{kind}:{epoch_ts}`` — one journaled execution event
  (``fill`` / ``sl`` / ``partial`` / ``exit``).  Journaled history;
  it does not age out.
- ``situation:{situation_id}`` — state derived from the whole
  situation (liquidity pools, HTF levels with no recorded swing
  bar, session levels, the expected path).  Weaker: the review
  cannot re-derive the level from one bar, so the record flags
  ``source_kind`` and the stale rule does not apply to it.

Boundaries (what is NOT an object):

- Decorative elements — killzone shading, premium/discount bands,
  grid, volume — make no analytical claim and carry no source.
- Continuous / computed overlays — EMA lines, VWAP, Bollinger,
  ATR bands, volume-profile POC/VAH/VAL, the RSI sub-panel — are
  aggregates over a frame, not discrete observations; they are not
  objects.  (A QM pattern's head/neckline/level IS discrete and
  IS an object; an entry zone band IS an object, at its mid price.)
- A marker the renderer skips (a swing or structure event outside
  the panel's view window, a formation timestamp with no bar in
  the entry frame) is not an object either — the collector mirrors
  the renderer's own view filter, so the record never claims an
  object the chart did not draw.

An object the collector cannot source is REFUSED — listed in
``record["refused"]`` with the reason — and the review REJECTS the
chart, because the renderer still drew that level: the chart
contains an unattested object.

The review replays the engine's own geometry: the panel ylims
are recomputed with the same functions and candidates the three
role renderers use (``_mt5_panel_ylim`` / the context and entry
ylim blocks, ``admit_level_bounds`` mult 1.6, 7% pad), and the
label stack is replayed through the engine's own
``decollide_label_ys`` (min gap 18px, top/bottom 4px insets).
Nothing about the check is a second opinion on the renderer's
taste — it is the renderer's own rules, checked against the
record.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from itertools import pairwise

import numpy as np
import pandas as pd

from .screenshot import read_png_text, stamp_png_text
from .signal_model import (
    admit_level_bounds,
    chart_targets,
    decollide_label_ys,
    trade_label_specs,
)

#: Minimum de-collided label gap, px — the engine's own
#: ``decollide_label_ys`` min_gap (see ``_mt5_edge_labels``).
MIN_LABEL_GAP_PX = 18.0
#: Signal-match tolerance: one tick on XAUUSD.
SIGNAL_MISMATCH_TOL = 0.01
#: Golden mean-absolute pixel difference, 0-255 scale.
GOLDEN_MEAN_TOL = 1.0
#: Golden changed-pixel fraction (pixels with |diff| > 10): a
#: deliberate render change must move more than this share.
GOLDEN_CHANGED_FRAC_TOL = 0.001  # battery 2026-12-12: design drift 0.00079

_CONTEXT_VIEW_BARS = 120
_ENTRY_VIEW_BARS = 44
_TRADE_ANCHOR_BARS = 46

_GEOMETRY_CACHE: dict = {}


def _fmt(x: float) -> str:
    """Chart price format — identical to ``engine._fmt``."""
    v = _fin(x)
    return f"{v:,.1f}" if v is not None else "—"


def _fin(x):
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _text(x):
    return x if isinstance(x, str) else ""


# ------------------------------------------------------- source IDs
def bar_obs_id(tf: str, ts) -> str:
    """``bar:{tf}:{iso_ts}`` for one bar of one owned frame."""
    try:
        ts = pd.Timestamp(ts)
    except (TypeError, ValueError):
        return ""
    if pd.isna(ts) or not _text(tf):
        return ""
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return f"bar:{tf}:{ts.isoformat()}"


def signal_obs_id(alert_id: str, as_of: str) -> str:
    """``signal:{alert_id}:{as_of_iso}`` — the signal itself."""
    if not _text(alert_id) or not _text(as_of):
        return ""
    return f"signal:{alert_id}:{as_of}"


def event_obs_id(kind: str, ts_epoch: float) -> str:
    """``event:{kind}:{epoch_ts}`` for one journaled event."""
    ts = _fin(ts_epoch)
    if not _text(kind) or ts is None or ts < 0:
        return ""
    return f"event:{kind}:{ts:.3f}"


def situation_obs_id(situation_id: str) -> str:
    """``situation:{situation_id}`` — state-derived, weaker."""
    return f"situation:{situation_id}" if _text(situation_id) \
        else ""


def _parse_bar_obs(obs_id: str):
    """(tf, Timestamp) from a ``bar:`` observation id, else None."""
    if not isinstance(obs_id, str) or not obs_id.startswith("bar:"):
        return None
    rest = obs_id[4:]
    tf, _, iso = rest.partition(":")
    if not tf or not iso:
        return None
    try:
        return tf, pd.Timestamp(iso)
    except (ValueError, TypeError):
        return None


def _iso_from_epoch(ts_epoch: float) -> str:
    ts = _fin(ts_epoch)
    if ts is None or ts < 0:
        return ""
    try:
        return datetime.fromtimestamp(
            ts, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


# ------------------------------------------------------- the object
@dataclass(frozen=True)
class ChartObject:
    """One plotted object and the observation it came from."""

    kind: str            # trade-level | zone-band | pool | htf-level
                         # swing-marker | structure-event | session-level
                         # session-range | expected-path | fib-level
                         # ote-band | qm-head | qm-neckline | qm-level
                         # entry-zone | marker
    role: str            # entry | fill | stop | broker-stop |
                         # broker-stop-now | target-N | partial | exit |
                         # support | resistance | htf | swing | ...
    panel: str           # trade | context | entry
    tf: str              # the timeframe the object is read on
    ts: str              # ISO time of the source observation ("" if none)
    price: float | None  # price the object sits at (None: time-anchored)
    label: str           # the label text the chart draws for it
    source_obs_id: str
    source_kind: str     # bar | signal | event | situation
    edge_label: bool = True  # joins the right-edge decollide stack

    def as_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------- geometry
def panel_geometry(*, sub: bool = False) -> dict:
    """The role canvas geometry, measured from the engine's own
    scaffold — never guessed.  The plain scaffold's main axis and
    the sub-pane scaffold's main axis differ; the record names
    which one its panel used.  Cached: the geometry is constant
    for a scaffold variant."""
    if not isinstance(sub, bool):
        raise TypeError(f"sub must be bool, got {type(sub).__name__}")
    key = "sub" if sub else "plain"
    if key in _GEOMETRY_CACHE:
        return dict(_GEOMETRY_CACHE[key])
    from .engine import _role_scaffold, _role_scaffold_sub

    if sub:
        fig, ax, _axsub, _axv, _theme = _role_scaffold_sub(
            "geometry probe", "")
    else:
        fig, ax, _axv, _theme = _role_scaffold("geometry probe", "")
    try:
        fig.canvas.draw()
        bbox = ax.bbox
        out = {"width_px": float(bbox.width),
               "height_px": float(bbox.height),
               "fig_width_px": float(fig.bbox.width),
               "fig_height_px": float(fig.bbox.height)}
    finally:
        import matplotlib.pyplot as plt

        plt.close(fig)
    _GEOMETRY_CACHE[key] = out
    return dict(out)


def _trade_view(frame, lc) -> pd.DataFrame:
    """The trade panel's view: anchored at the fill bar (or the
    last bar when unfilled), 46 bars back — the renderer's own
    window (``_render_role_trade``), positioned by its own
    ``_ts_to_pos``."""
    from .engine import _ts_to_pos

    anchor = None
    if lc is not None:
        anchor = _ts_to_pos(frame.index, lc.fill_ts)
    if anchor is None:
        anchor = len(frame) - 1
    start = max(0, anchor - _TRADE_ANCHOR_BARS)
    return frame.iloc[start:]


def _panel_ylim_trade(frame, lc) -> tuple[float, float]:
    """Trade ylim, mirroring ``_render_role_trade`` exactly."""
    view = _trade_view(frame, lc)
    shown, _total = chart_targets(
        lc.targets, entry=lc.entry_ref, direction=lc.direction)
    l = view["low"].to_numpy(dtype=float)
    h = view["high"].to_numpy(dtype=float)
    lo_v, hi_v = float(np.nanmin(l)), float(np.nanmax(h))
    cand = [lc.entry_ref, lc.structural_stop]
    cand += [t for _r, t in shown]
    for v in (lc.fill_price, lc.initial_broker_stop,
              lc.current_broker_stop, lc.exit_price):
        if v is not None:
            cand.append(float(v))
    cand += [float(p.price) for p in lc.partials]
    if lc.entry_zone:
        cand += [float(x) for x in lc.entry_zone]
    lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


def _panel_ylim_context(frame, lc, ctx, workspace=None
                        ) -> tuple[float, float]:
    """Context ylim, mirroring ``_render_role_context`` exactly."""
    view = frame.iloc[-_CONTEXT_VIEW_BARS:]
    shown, _total = chart_targets(
        lc.targets, entry=lc.entry_ref, direction=lc.direction)
    l = view["low"].to_numpy(dtype=float)
    h = view["high"].to_numpy(dtype=float)
    lo_v, hi_v = float(np.nanmin(l)), float(np.nanmax(h))
    cand = [lc.entry_ref, lc.structural_stop]
    cand += [t for _r, t in shown]
    if ctx is not None:
        cand += [float(p) for p, _s, _n in ctx.pools]
        cand += [float(p) for p, _tf, _tier in ctx.htf_levels]
        for z in ctx.zones:
            cand += [float(z.top), float(z.bottom)]
    if workspace is not None:
        for lvl in workspace.get("session_levels") or []:
            cand += [float(lvl["high"]), float(lvl["low"])]
        band = (workspace.get("session_range") or {}).get("prior")
        if band is not None:
            cand += [float(band["top"]), float(band["bottom"])]
        path = workspace.get("expected_path")
        if path is not None:
            cand.append(float(path["target_price"]))
    lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


def _panel_ylim_entry(frame, lc, es) -> tuple[float, float]:
    """Entry ylim, mirroring ``_render_role_entry`` exactly."""
    view = frame.iloc[-_ENTRY_VIEW_BARS:]
    shown, _total = chart_targets(
        lc.targets, entry=lc.entry_ref, direction=lc.direction)
    l = view["low"].to_numpy(dtype=float)
    h = view["high"].to_numpy(dtype=float)
    lo_v, hi_v = float(np.nanmin(l)), float(np.nanmax(h))
    cand = [lc.entry_ref, lc.structural_stop]
    cand += [t for _r, t in shown]
    if lc.fill_price is not None:
        cand.append(float(lc.fill_price))
    if es is not None and getattr(es, "entry_zone", None):
        cand += [float(x) for x in es.entry_zone]
    lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


# ------------------------------------------------------- collection
def _nearby_by_level(studies) -> dict:
    """(level, tf) -> nearby zone dict, from the ``st`` dict."""
    out = {}
    for z in (studies or {}).get("nearby") or []:
        try:
            out[(float(z["level"]), str(z.get("tf", "") or ""))] = z
        except (KeyError, TypeError, ValueError):
            continue
    return out


def collect_chart_objects(*, lifecycle, context=None,
                          entry_study=None, studies=None,
                          frames, alert_id: str, as_of: str,
                          situation_id: str = "",
                          clocks=None, style: str = "roles",
                          workspace=None, zone=None,
                          qm_pattern=None):
    """Collect the chart's objects with their sources.

    ``lifecycle`` / ``context`` / ``entry_study`` are the canonical
    studies the renderer draws from; ``studies`` is the ``st`` dict
    from ``_studies_for_chart`` (nearby zones + Fib); ``frames`` is
    the owned-frame map; ``clocks`` the resolved ChartClocks (None
    falls back to the legacy derivation: A/C on the entry clock,
    B on H1).  ``style`` is ``"roles"`` (the trio) or
    ``"blueprint"`` (the legacy full-study render, which draws the
    trade levels and the nearby zones on EVERY panel, the Fib on
    whichever panel IS H1, the zone band on the context panel and
    the QM geometry on the entry panel).  ``zone`` is the verdict's
    zone dict (blueprint only); ``qm_pattern`` the confirmed QM
    geometry (blueprint only — the trio reads it from the entry
    study).

    Returns ``(objects, refused)``.  A refused entry names the
    object the chart draws but the record cannot source:
    ``{"kind", "role", "price", "reason"}``.
    """
    objects: list[ChartObject] = []
    refused: list[dict] = []
    lc = lifecycle
    sig_id = signal_obs_id(alert_id, as_of)
    sit_id = situation_obs_id(situation_id) if situation_id else ""
    if clocks is not None:
        mgmt_tf = clocks.management_tf
        ctx_tf = clocks.context_tf
        entry_tf = clocks.entry_tf
    else:
        mgmt_tf = ctx_tf = "H1"
        entry_tf = "M15"
    frames = frames or {}

    def refuse(kind, role, price, reason):
        refused.append({"kind": kind, "role": role,
                        "price": price, "reason": reason})

    # -------------------------------------------- role A: the trade
    if lc is not None:
        # The trade objects are built from the renderer's own
        # label specs, so the record can never disagree with the
        # render about what is labeled; the source is attached by
        # the label's own role.
        for spec in trade_label_specs(lc, fmt=_fmt):
            text = spec["text"]
            value = float(spec["value"])
            if text.startswith(" FILL"):
                if lc.fill_ts:
                    src, kind = event_obs_id("fill", lc.fill_ts), \
                        "event"
                    ts = _iso_from_epoch(lc.fill_ts)
                else:
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="fill", panel="trade",
                    tf=mgmt_tf, ts=ts, price=value, label=text,
                    source_obs_id=src, source_kind=kind))
            elif text.startswith(" ENTRY"):
                objects.append(ChartObject(
                    kind="trade-level", role="entry", panel="trade",
                    tf=mgmt_tf, ts=as_of, price=value, label=text,
                    source_obs_id=sig_id, source_kind="signal"))
            elif text.startswith(" BROKER SL") \
                    and "(now)" in text:
                latest = lc.stop_events[-1] if lc.stop_events \
                    else None
                if latest is not None:
                    src = event_obs_id("sl", latest.ts)
                    ts = _iso_from_epoch(latest.ts)
                    kind = "event"
                else:
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="broker-stop-now",
                    panel="trade", tf=mgmt_tf, ts=ts, price=value,
                    label=text, source_obs_id=src,
                    source_kind=kind))
            elif text.startswith(" BROKER SL"):
                objects.append(ChartObject(
                    kind="trade-level", role="broker-stop",
                    panel="trade", tf=mgmt_tf, ts=as_of,
                    price=value, label=text,
                    source_obs_id=sig_id, source_kind="signal"))
            elif text.startswith(" STOP"):
                objects.append(ChartObject(
                    kind="trade-level", role="stop", panel="trade",
                    tf=mgmt_tf, ts=as_of, price=value, label=text,
                    source_obs_id=sig_id, source_kind="signal"))
            elif text.startswith(" T"):
                rank = text.split()[0][1:]
                objects.append(ChartObject(
                    kind="trade-level", role=f"target-{rank}",
                    panel="trade", tf=mgmt_tf, ts=as_of,
                    price=value, label=text,
                    source_obs_id=sig_id, source_kind="signal"))
            elif text.startswith(" PARTIAL"):
                match = next(
                    (p for p in lc.partials
                     if abs(float(p.price) - value) < 1e-9),
                    None)
                if match is not None and match.ts:
                    src = event_obs_id("partial", match.ts)
                    ts = _iso_from_epoch(match.ts)
                    kind = "event"
                else:
                    # Only the leg book survives (adopted
                    # positions): the partial is attributed to the
                    # signal's order book, and the record says so
                    # by the source kind.
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="partial",
                    panel="trade", tf=mgmt_tf, ts=ts, price=value,
                    label=text, source_obs_id=src,
                    source_kind=kind))
            elif text.startswith(" EXIT"):
                if lc.exit_ts:
                    src = event_obs_id("exit", lc.exit_ts)
                    ts = _iso_from_epoch(lc.exit_ts)
                    kind = "event"
                else:
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="exit", panel="trade",
                    tf=mgmt_tf, ts=ts, price=value, label=text,
                    source_obs_id=src, source_kind=kind))
        if lc.entry_zone:
            zlo, zhi = (float(x) for x in lc.entry_zone)
            objects.append(ChartObject(
                kind="entry-zone", role="entry-zone", panel="trade",
                tf=mgmt_tf, ts=as_of, price=0.5 * (zlo + zhi),
                label=f" ENTRY ZONE {_fmt(zlo)}–{_fmt(zhi)}",
                source_obs_id=sig_id, source_kind="signal",
                edge_label=False))

    # ------------------------------------------ role B: the context
    ctx = context
    nearby = _nearby_by_level(studies)
    if style == "blueprint":
        # The blueprint draws the trade levels and the nearby zones
        # on EVERY panel, the Fib on whichever panel IS H1, the
        # zone band on the context panel and the QM geometry on the
        # entry panel — the same level plotted three times, once
        # per panel, each checked against its own panel's ylim.
        panel_tfs = [mgmt_tf, ctx_tf, entry_tf]
        panel_roles = ["trade", "context", "entry"]
        if lc is not None:
            risk = abs(float(lc.entry_ref)
                       - float(lc.structural_stop))
            shown, _total = chart_targets(
                lc.targets, entry=lc.entry_ref,
                direction=lc.direction)
            for panel, tf in zip(panel_roles, panel_tfs):
                objects.append(ChartObject(
                    kind="trade-level", role="entry", panel=panel,
                    tf=tf, ts=as_of, price=float(lc.entry_ref),
                    label=f" ENTRY {_fmt(lc.entry_ref)}",
                    source_obs_id=sig_id, source_kind="signal"))
                objects.append(ChartObject(
                    kind="trade-level", role="stop", panel=panel,
                    tf=tf, ts=as_of,
                    price=float(lc.structural_stop),
                    label=f" STOP {_fmt(lc.structural_stop)} "
                          f"(structural)",
                    source_obs_id=sig_id, source_kind="signal"))
                if lc.initial_broker_stop is not None:
                    objects.append(ChartObject(
                        kind="trade-level", role="broker-stop",
                        panel=panel, tf=tf, ts=as_of,
                        price=float(lc.initial_broker_stop),
                        label=f" BROKER SL "
                              f"{_fmt(lc.initial_broker_stop)}",
                        source_obs_id=sig_id,
                        source_kind="signal"))
                for rank, t in shown:
                    label = f" T{rank} {_fmt(t)}"
                    if rank == _total and _total > 3:
                        label += " (ladder top)"
                    objects.append(ChartObject(
                        kind="trade-level", role=f"target-{rank}",
                        panel=panel, tf=tf, ts=as_of,
                        price=float(t), label=label,
                        source_obs_id=sig_id,
                        source_kind="signal"))
                if risk > 0:
                    objects.append(ChartObject(
                        kind="trade-level", role="2r", panel=panel,
                        tf=tf, ts=as_of,
                        price=float(lc.entry_ref)
                        + int(lc.direction) * 2.0 * risk,
                        label=" 2R ",
                        source_obs_id=sig_id,
                        source_kind="signal"))
                if lc.fill_price is not None:
                    if lc.fill_ts:
                        src = event_obs_id("fill", lc.fill_ts)
                        ts = _iso_from_epoch(lc.fill_ts)
                        kind = "event"
                    else:
                        src, kind, ts = sig_id, "signal", as_of
                    objects.append(ChartObject(
                        kind="trade-level", role="fill", panel=panel,
                        tf=tf, ts=ts, price=float(lc.fill_price),
                        label=f" FILL {_fmt(lc.fill_price)}",
                        source_obs_id=src, source_kind=kind))
        if zone is not None:
            ztop = float(zone.get("top", 0) or 0)
            zbot = float(zone.get("bottom", 0) or 0)
            if ztop > zbot > 0:
                objects.append(ChartObject(
                    kind="zone-band", role="zone", panel="context",
                    tf=ctx_tf, ts=as_of,
                    price=0.5 * (ztop + zbot),
                    label=f" {ctx_tf} ZONE {zone.get('kind', '')} "
                          f"{_fmt(zbot)}–{_fmt(ztop)}",
                    source_obs_id=sig_id, source_kind="signal",
                    edge_label=False))
        for z in (studies or {}).get("nearby") or []:
            side = str(z.get("side", "") or "")
            role = "support" if side == "support" else "resistance"
            price = float(z["level"])
            swing_ts = str(z.get("swing_ts", "") or "")
            if not swing_ts:
                refuse("zone-level", role, price,
                       "nearby zone has no swing_ts — the source "
                       "bar cannot be named (drawn on all three "
                       "panels)")
                continue
            tf = str(z.get("tf", "") or ctx_tf)
            label = (f" {tf + ' ' if tf else ''}"
                     f"{z.get('tier', '')} {price:.1f} ")
            for panel, ptf in zip(panel_roles, panel_tfs):
                objects.append(ChartObject(
                    kind="zone-level", role=role, panel=panel,
                    tf=ptf, ts=swing_ts, price=price, label=label,
                    source_obs_id=bar_obs_id(tf, swing_ts),
                    source_kind="bar"))
        fib_levels = (studies or {}).get("fib_levels") or []
        ote = (studies or {}).get("ote_band")
        fib_range = (studies or {}).get("fib_range")
        # The Fib rides whichever panel IS H1 (the frame it was
        # computed on) — every H1 panel, and none when no panel
        # is H1.  Never drawn on a wrong frame.
        h1_panels = [(role, tf)
                     for role, tf in zip(panel_roles, panel_tfs)
                     if tf == "H1"]
        if (fib_levels or ote is not None) and h1_panels:
            anchor = _fib_anchor_bar(frames.get("H1"), fib_range)
            if anchor is None:
                for _frac, price in fib_levels:
                    refuse("fib-level", "fib", float(price),
                           "fib range has no attaining bar in the "
                           "H1 frame — the source bar cannot be "
                           "named")
                if ote is not None:
                    refuse("ote-band", "ote",
                           0.5 * (ote[0] + ote[1]),
                           "fib range has no attaining bar in the "
                           "H1 frame — the source bar cannot be "
                           "named")
            else:
                tf, ts = anchor
                for role, _tf in h1_panels:
                    for frac, price in fib_levels:
                        objects.append(ChartObject(
                            kind="fib-level", role="fib", panel=role,
                            tf=tf, ts=ts, price=float(price),
                            label=f" {float(frac):.3f} ",
                            source_obs_id=bar_obs_id(tf, ts),
                            source_kind="bar"))
                    if ote is not None:
                        objects.append(ChartObject(
                            kind="ote-band", role="ote", panel=role,
                            tf=tf, ts=ts,
                            price=float(ote[1]),
                            label=" OTE ",
                            source_obs_id=bar_obs_id(tf, ts),
                            source_kind="bar"))
        if qm_pattern:
            entry_frame = frames.get(entry_tf)
            for key, role in (("head", "qm-head"),
                              ("neckline", "qm-neckline"),
                              ("level", "qm-level")):
                price = qm_pattern.get(key)
                if price is None:
                    continue
                touch_ts = qm_pattern.get("touch_ts")
                if touch_ts is not None:
                    ts = _iso_from_epoch(float(touch_ts))
                    src = bar_obs_id(entry_tf, ts)
                    kind = "bar"
                else:
                    ts, src, kind = as_of, sig_id, "signal"
                objects.append(ChartObject(
                    kind=role, role=role, panel="entry",
                    tf=entry_tf, ts=ts, price=float(price),
                    label=f" QM {key.upper()} {_fmt(price)} ",
                    source_obs_id=src, source_kind=kind))
            touch_ts = qm_pattern.get("touch_ts")
            if touch_ts is not None and entry_frame is not None \
                    and len(entry_frame):
                view = entry_frame.iloc[-60:]
                try:
                    pos = view.index.get_loc(
                        pd.Timestamp(float(touch_ts), unit="s",
                                     tz="UTC"))
                except (KeyError, TypeError, ValueError):
                    pos = None
                if isinstance(pos, (int, np.integer)):
                    ts = _iso_from_epoch(float(touch_ts))
                    objects.append(ChartObject(
                        kind="marker", role="qm-touch",
                        panel="entry", tf=entry_tf, ts=ts,
                        price=None, label=" QM TOUCH ",
                        source_obs_id=bar_obs_id(entry_tf, ts),
                        source_kind="bar", edge_label=False))
    if ctx is not None:
        ctx_frame = frames.get(ctx_tf)
        for z in ctx.zones:
            mid = 0.5 * (float(z.top) + float(z.bottom))
            if ctx_frame is None or len(ctx_frame) == 0 \
                    or not (0 <= int(z.created_bar) < len(ctx_frame)):
                refuse("zone-band", str(z.kind).lower(), mid,
                       "zone created_bar is outside the context "
                       "frame — the source bar cannot be named")
                continue
            ts = str(ctx_frame.index[int(z.created_bar)])
            objects.append(ChartObject(
                kind="zone-band", role=str(z.kind).lower(),
                panel="context", tf=ctx_tf, ts=ts, price=mid,
                label=f" {z.kind} · {ctx_tf} · {z.age_bars}b ",
                source_obs_id=bar_obs_id(ctx_tf, ts),
                source_kind="bar"))
        for price, side, strength in ctx.pools:
            if not sit_id:
                refuse("pool",
                       "bsl" if side == "above" else "ssl",
                       float(price),
                       "no situation_id — a pool is state-derived "
                       "and cannot be sourced")
                continue
            objects.append(ChartObject(
                kind="pool",
                role="bsl" if side == "above" else "ssl",
                panel="context", tf=ctx_tf, ts=as_of,
                price=float(price),
                label=f" {'BSL' if side == 'above' else 'SSL'} "
                      f"{_fmt(price)} x{strength}",
                source_obs_id=sit_id, source_kind="situation"))
        for price, tf, tier in ctx.htf_levels:
            price = float(price)
            tf = str(tf or ctx_tf)
            match = None
            for (lvl, mtf), z in nearby.items():
                if mtf == tf and abs(lvl - price) < 1e-9:
                    match = z
                    break
            if match is not None:
                side = str(match.get("side", "") or "")
                role = ("support" if side == "support"
                        else "resistance")
                swing_ts = str(match.get("swing_ts", "") or "")
                if not swing_ts:
                    refuse("zone-level", role, price,
                           "nearby zone has no swing_ts — the "
                           "source bar cannot be named")
                    continue
                objects.append(ChartObject(
                    kind="zone-level", role=role, panel="context",
                    tf=tf, ts=swing_ts, price=price,
                    label=f" {tf} {tier} {_fmt(price)} ",
                    source_obs_id=bar_obs_id(tf, swing_ts),
                    source_kind="bar"))
            else:
                # No recorded swing bar for this level: it was
                # computed from the situation's frames, so it is
                # situation-sourced and flagged as such.
                if not sit_id:
                    refuse("htf-level", "htf", price,
                           "no situation_id and no matching nearby "
                           "zone — the level cannot be sourced")
                    continue
                objects.append(ChartObject(
                    kind="htf-level", role="htf", panel="context",
                    tf=tf, ts=as_of, price=price,
                    label=f" {tf} {tier} {_fmt(price)} ",
                    source_obs_id=sit_id,
                    source_kind="situation"))
        if ctx_frame is not None and len(ctx_frame):
            view_start = max(0, len(ctx_frame) - _CONTEXT_VIEW_BARS)
            for bar, price, lab in ctx.swings:
                if not (view_start <= int(bar) < len(ctx_frame)):
                    continue  # outside the view: not drawn
                ts = str(ctx_frame.index[int(bar)])
                objects.append(ChartObject(
                    kind="swing-marker", role="swing",
                    panel="context", tf=ctx_tf, ts=ts,
                    price=float(price), label=f" {lab} ",
                    source_obs_id=bar_obs_id(ctx_tf, ts),
                    source_kind="bar", edge_label=False))
            ev = ctx.structure_event
            if ev is not None:
                bar = int(ev["bar"])
                if view_start <= bar < len(ctx_frame):
                    ts = str(ctx_frame.index[bar])
                    objects.append(ChartObject(
                        kind="structure-event",
                        role=str(ev["kind"]), panel="context",
                        tf=ctx_tf, ts=ts,
                        price=float(ev["level"]),
                        label=f" {ev['kind']} ",
                        source_obs_id=bar_obs_id(ctx_tf, ts),
                        source_kind="bar"))
        if lc is not None:
            # Trade references on the context panel: thin, muted,
            # named as references — same prices, another panel.
            objects.append(ChartObject(
                kind="trade-level", role="entry-ref",
                panel="context", tf=ctx_tf, ts=as_of,
                price=float(lc.entry_ref),
                label=f" ENTRY {_fmt(lc.entry_ref)} (ref)",
                source_obs_id=sig_id, source_kind="signal"))
            objects.append(ChartObject(
                kind="trade-level", role="stop-ref",
                panel="context", tf=ctx_tf, ts=as_of,
                price=float(lc.structural_stop),
                label=f" STOP {_fmt(lc.structural_stop)} (ref)",
                source_obs_id=sig_id, source_kind="signal"))
            shown, _total = chart_targets(
                lc.targets, entry=lc.entry_ref,
                direction=lc.direction)
            for rank, t in shown:
                objects.append(ChartObject(
                    kind="trade-level", role=f"target-{rank}-ref",
                    panel="context", tf=ctx_tf, ts=as_of,
                    price=float(t),
                    label=f" T{rank} {_fmt(t)} (ref)",
                    source_obs_id=sig_id, source_kind="signal"))
        if workspace is not None:
            for lvl in workspace.get("session_levels") or []:
                if not sit_id:
                    refuse("session-level", "session-high",
                           float(lvl["high"]),
                           "no situation_id — a session level is "
                           "state-derived and cannot be sourced")
                    break
                for key, role in (("high", "session-high"),
                                  ("low", "session-low")):
                    objects.append(ChartObject(
                        kind="session-level", role=role,
                        panel="context", tf=ctx_tf, ts=as_of,
                        price=float(lvl[key]),
                        label=f" {lvl.get('label_' + key, role)} "
                              f"{_fmt(lvl[key])} ",
                        source_obs_id=sit_id,
                        source_kind="situation"))
            band = (workspace.get("session_range") or {}).get("prior")
            if band is not None:
                top = float(band["top"])
                bar = _attaining_bar(ctx_frame, top,
                                     int(band.get("start_bar", 0)),
                                     int(band.get("end_bar", 0)))
                if bar is not None:
                    ts = str(ctx_frame.index[bar])
                    src = bar_obs_id(ctx_tf, ts)
                    kind = "bar"
                elif sit_id:
                    ts, src, kind = as_of, sit_id, "situation"
                else:
                    refuse("session-range", "session-range",
                           top, "no attaining bar in the session "
                           "window and no situation_id")
                    bar = -1
                if bar is not None and bar >= 0:
                    objects.append(ChartObject(
                        kind="session-range", role="session-range",
                        panel="context", tf=ctx_tf, ts=ts,
                        price=top,
                        label=f" {band.get('label', '')} "
                              f"{_fmt(top)} ",
                        source_obs_id=src, source_kind=kind))
            path = workspace.get("expected_path")
            if path is not None:
                if not sit_id:
                    refuse("expected-path", "expected-path",
                           float(path["target_price"]),
                           "no situation_id — the expected path is "
                           "state-derived and cannot be sourced")
                else:
                    objects.append(ChartObject(
                        kind="expected-path", role="expected-path",
                        panel="context", tf=ctx_tf, ts=as_of,
                        price=float(path["target_price"]),
                        label=" EXPECTED ",
                        source_obs_id=sit_id,
                        source_kind="situation"))

    # -------------------------------------------- role C: the entry
    es = entry_study
    if es is not None:
        qm = getattr(es, "qm_pattern", None)
        if qm:
            for key, role in (("head", "qm-head"),
                              ("neckline", "qm-neckline"),
                              ("level", "qm-level")):
                price = qm.get(key)
                if price is None:
                    continue
                touch_ts = qm.get("touch_ts")
                if touch_ts is not None:
                    ts = _iso_from_epoch(float(touch_ts))
                    src = bar_obs_id(entry_tf, ts)
                    kind = "bar"
                else:
                    # Native QM routes: the signal IS the pattern
                    # (its own touch) — the pattern is the signal.
                    ts, src, kind = as_of, sig_id, "signal"
                objects.append(ChartObject(
                    kind=role, role=role, panel="entry",
                    tf=entry_tf, ts=ts, price=float(price),
                    label=f" QM {key.upper()} {_fmt(price)} ",
                    source_obs_id=src, source_kind=kind))
        if getattr(es, "entry_zone", None):
            zlo, zhi = (float(x) for x in es.entry_zone)
            objects.append(ChartObject(
                kind="entry-zone", role="entry-zone", panel="entry",
                tf=entry_tf, ts=as_of, price=0.5 * (zlo + zhi),
                label=f" ENTRY ZONE {_fmt(zlo)}–{_fmt(zhi)}",
                source_obs_id=sig_id, source_kind="signal",
                edge_label=False))
        entry_frame = frames.get(entry_tf)
        if entry_frame is not None and len(entry_frame):
            for ts_epoch, role, label in (
                    (getattr(es, "formation_ts", None), "formed",
                     "FORMED"),
                    (getattr(es, "first_touch_ts", None),
                     "first-touch", "FIRST TOUCH")):
                if ts_epoch is None:
                    continue
                ts = pd.Timestamp(float(ts_epoch), unit="s",
                                  tz="UTC")
                if not (entry_frame.index[0] <= ts
                        <= entry_frame.index[-1]):
                    continue  # outside the frame: not drawn
                objects.append(ChartObject(
                    kind="marker", role=role, panel="entry",
                    tf=entry_tf, ts=ts.isoformat(), price=None,
                    label=f" {label} ",
                    source_obs_id=bar_obs_id(entry_tf, ts),
                    source_kind="bar", edge_label=False))
    return objects, refused


def _attaining_bar(frame, price, start_bar, end_bar):
    """Last bar in [start_bar, end_bar] whose high attains price."""
    if frame is None or len(frame) == 0:
        return None
    lo = max(0, int(start_bar))
    hi = min(len(frame) - 1, int(end_bar))
    if hi < lo:
        return None
    window = frame.iloc[lo:hi + 1]
    hits = window.index[window["high"].to_numpy(dtype=float)
                        >= float(price) - 1e-9]
    if len(hits) == 0:
        return None
    return int(frame.index.get_loc(hits[-1]))


def _fib_anchor_bar(h1, fib_range):
    """(tf, iso ts) of the bar that made the dealing range high —
    the single bar every Fib level of that range derives from."""
    if h1 is None or len(h1) == 0 or not fib_range:
        return None
    _lo, hi = float(fib_range[0]), float(fib_range[1])
    hits = h1.index[h1["high"].to_numpy(dtype=float)
                    >= hi - 1e-9]
    if len(hits) == 0:
        return None
    ts = hits[-1]
    return "H1", str(ts)


# ------------------------------------------------------- the record
def build_artifact_record(*, chart_id: str, instrument: str,
                          playbook: str, tf: str, as_of: str,
                          objects, refused, provenance: dict,
                          renderer: str, panels: list) -> dict:
    """The artifact record: one dict, JSON-serializable, hashed.

    ``provenance`` is the P0 provenance (commit / dirty_tree /
    run_id).  ``panels`` carries each panel's role, tf, ylim,
    height_px and frame span, as the collector computed them.
    ``record_sha`` is the SHA-256 of the canonical JSON of the
    record without the hash field itself."""
    def _dicts(items):
        out = []
        for o in items if isinstance(items, (list, tuple)) else ():
            if isinstance(o, ChartObject):
                out.append(o.as_dict())
            elif isinstance(o, dict):
                out.append(dict(o))
        return out

    record = {
        "chart_id": _text(chart_id),
        "instrument": _text(instrument),
        "playbook": _text(playbook),
        "tf": _text(tf),
        "as_of": _text(as_of),
        "renderer": _text(renderer),
        "provenance": dict(provenance)
        if isinstance(provenance, dict) else {},
        "objects": _dicts(objects),
        "refused": _dicts(refused),
        "panels": _dicts(panels),
    }
    record["record_sha"] = record_sha(record)
    return record


def record_sha(record: dict) -> str:
    """SHA-256 of the record's canonical JSON (minus the hash)."""
    if not isinstance(record, dict):
        record = {}
    body = {k: v for k, v in record.items() if k != "record_sha"}
    from .safe_json import sanitize
    raw = json.dumps(sanitize(body), sort_keys=True,
                     separators=(",", ":"), allow_nan=False,
                     default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def panel_record(role: str, tf: str, ylim, height_px: float,
                 frame) -> dict:
    """One panel's record entry, from the collector's ylim."""
    try:
        lo, hi = _fin(ylim[0]), _fin(ylim[1])
    except (TypeError, IndexError, KeyError):
        lo = hi = None
    if lo is None or hi is None or hi <= lo:
        lo, hi = 0.0, 1.0
    height = _fin(height_px)
    return {
        "role": _text(role), "tf": _text(tf),
        "ylim": [lo, hi],
        "height_px": height if height is not None and height > 0
        else 0.0,
        "frame_start": (str(frame.index[0])
                        if frame is not None and len(frame)
                        else ""),
        "frame_end": (str(frame.index[-1])
                      if frame is not None and len(frame)
                      else ""),
    }


def panels_for_trio(*, frames, lifecycle, context=None,
                    entry_study=None, clocks=None, workspace=None,
                    sub_entry: bool = False) -> list:
    """The trio's three panel records, ylims recomputed with the
    renderer's own functions and the scaffold-measured heights."""
    if clocks is not None:
        mgmt_tf = clocks.management_tf
        ctx_tf = clocks.context_tf
        entry_tf = clocks.entry_tf
    else:
        mgmt_tf = ctx_tf = "H1"
        entry_tf = "M15"
    geo = panel_geometry(sub=False)
    geo_sub = panel_geometry(sub=True) if sub_entry else geo
    panels = []
    if not isinstance(frames, dict):
        frames = {}
    mgmt_frame = frames.get(mgmt_tf)
    if lifecycle is not None and mgmt_frame is not None \
            and len(mgmt_frame):
        panels.append(panel_record(
            "trade", mgmt_tf,
            _panel_ylim_trade(mgmt_frame, lifecycle),
            geo["height_px"], mgmt_frame))
    ctx_frame = frames.get(ctx_tf)
    if lifecycle is not None and ctx_frame is not None \
            and len(ctx_frame):
        panels.append(panel_record(
            "context", ctx_tf,
            _panel_ylim_context(ctx_frame, lifecycle, context,
                                workspace),
            geo["height_px"], ctx_frame))
    entry_frame = frames.get(entry_tf)
    if lifecycle is not None and entry_frame is not None \
            and len(entry_frame):
        panels.append(panel_record(
            "entry", entry_tf,
            _panel_ylim_entry(entry_frame, lifecycle, entry_study),
            geo_sub["height_px"], entry_frame))
    return panels


def panel_geometry_blueprint() -> dict:
    """The blueprint panel geometry, measured from the same figure
    construction ``render_mt5_signal`` uses: one 16x5.6in figure
    per panel, subplots_adjust(left=0.05, right=0.97, top=0.84,
    bottom=0.13).  Cached: the geometry is constant."""
    if "blueprint" in _GEOMETRY_CACHE:
        return dict(_GEOMETRY_CACHE["blueprint"])
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(16, 5.6), dpi=100)
    ax = fig.add_subplot(1, 1, 1)
    fig.subplots_adjust(left=0.05, right=0.97, top=0.84,
                        bottom=0.13)
    try:
        fig.canvas.draw()
        bbox = ax.bbox
        out = {"width_px": float(bbox.width),
               "height_px": float(bbox.height),
               "fig_width_px": float(fig.bbox.width),
               "fig_height_px": float(fig.bbox.height)}
    finally:
        plt.close(fig)
    _GEOMETRY_CACHE["blueprint"] = out
    return dict(out)


def panels_for_blueprint(*, frames, entry: float, stop: float,
                         broker_stop=None, targets,
                         fill_price=None, zone=None,
                         qm_pattern=None, clocks=None,
                         window: int = 120, h4_window: int = 60,
                         entry_window: int = 60) -> list:
    """The blueprint's three panel records (management / context /
    entry), ylims recomputed with the renderer's own
    ``_mt5_panel_ylim`` and the blueprint's own windows (120 / 60
    / 60) and zone/QM placement — mirroring
    ``render_mt5_signal`` exactly."""
    from .engine import _mt5_panel_ylim

    if clocks is not None:
        panel_tfs = [clocks.management_tf, clocks.context_tf,
                     clocks.entry_tf]
    else:
        panel_tfs = ["H4", "H1", "M15"]
    roles = ["trade", "context", "entry"]

    def _win(w, default):
        if isinstance(w, bool):
            return default
        try:
            v = int(w)
        except (TypeError, ValueError, OverflowError):
            return default
        return v if v == w and v > 0 else default

    wins = [_win(window, 120), _win(h4_window, 60),
            _win(entry_window, 60)]
    if not isinstance(frames, dict):
        frames = {}
    show_zone = [False, True, False]
    geo = panel_geometry_blueprint()
    panels = []
    for i, (role, tf, win, sz) in enumerate(
            zip(roles, panel_tfs, wins, show_zone)):
        frame = frames.get(tf)
        if frame is None or len(frame) == 0:
            continue
        view = frame.iloc[-win:]
        qm_extra = []
        if i == 2 and isinstance(qm_pattern, dict):
            qm_extra = [v for v in (_fin(qm_pattern.get(k))
                                    for k in ("head", "neckline",
                                              "level"))
                        if v is not None and v > 0]
        ylim = _mt5_panel_ylim(
            view, entry=_fin(entry) or 0.0, stop=_fin(stop) or 0.0,
            broker_stop=_fin(broker_stop),
            targets=[v for v in (_fin(t) for t in
                                 (targets if isinstance(
                                     targets, (list, tuple))
                                  else ()))
                     if v is not None and v > 0],
            fill_price=_fin(fill_price),
            zone=zone if sz else None,
            extra=qm_extra)
        panels.append(panel_record(role, tf, ylim,
                                   geo["height_px"], frame))
    return panels


# ------------------------------------------------------- the review
def review_chart(record: dict, *, frames, signal) -> dict:
    """Review one artifact record.  Never raises: a record that
    cannot be checked is REJECTED with the reason named.

    REJECTS on: a refused (unsourceable) object; an object with
    no source observation id at all; an object on an unknown
    panel; a bar-sourced level whose source bar has aged
    out of its own timeframe's owned frame (judged against the
    SOURCE timeframe's frame, never the panel's — an H4 zone on an
    M5 panel is legitimate); a price-anchored object outside its
    panel's ylim (drawn, clipped, never admitted — off-screen);
    an edge-label stack the engine's own de-collision cannot
    separate inside the axis; a trade level that does not match
    the signal (entry / stop / each shown target, one tick).
    Situation-sourced objects are exempt from the stale rule, by
    design: they derive from the whole situation, not one bar.
    """
    defects: list[dict] = []

    def defect(kind, detail, obj=None):
        d = {"kind": kind, "detail": detail}
        if obj is not None:
            d["object"] = obj
        defects.append(d)

    try:
        if not isinstance(record, dict) or not record:
            raise ValueError("empty artifact record")
        objects = record.get("objects")
        refused = record.get("refused")
        panel_list = record.get("panels")
        if not isinstance(objects, list) or not objects:
            raise ValueError("record carries no objects")
        if not isinstance(panel_list, list) or not panel_list:
            raise ValueError("record carries no panels")
        if refused is None:
            refused = []
        if not isinstance(refused, list):
            raise ValueError(  # noqa: TRY004 — review REJECT channel
                "record refused list is corrupt")
        panels = {}
        for panel in panel_list:
            if not isinstance(panel, dict) \
                    or not _text(panel.get("role")):
                raise ValueError("record panel is corrupt")
            ylim = panel.get("ylim")
            try:
                lo, hi = _fin(ylim[0]), _fin(ylim[1])
            except (TypeError, IndexError, KeyError):
                lo = hi = None
            height = _fin(panel.get("height_px"))
            if lo is None or hi is None or hi <= lo \
                    or height is None or height <= 0:
                raise ValueError(
                    f"panel {panel.get('role')} geometry is corrupt")
            panels[panel["role"]] = panel
        for o in objects:
            if not isinstance(o, dict):
                raise ValueError(  # noqa: TRY004 — review REJECT channel
                    "record object is corrupt")
            if o.get("price") is not None \
                    and _fin(o.get("price")) is None:
                raise ValueError(
                    f"object {o.get('role', '?')} price is corrupt")
        for r in refused:
            if not isinstance(r, dict):
                raise ValueError(  # noqa: TRY004 — review REJECT channel
                    "record refused entry is corrupt")
        for r in refused:
            defect("refused-object",
                   f"{r.get('kind', '?')} "
                   f"{r.get('role', '?')} at "
                   f"{r.get('price', '?')}: {r.get('reason', '')}")
        # ---- stale levels + off-screen + unknown panel
        off_screen: set = set()
        for i, o in enumerate(objects):
            panel = panels.get(o.get("panel"))
            if panel is None:
                defect("unknown-panel",
                       f"object {o.get('role', '?')} on panel "
                       f"{o.get('panel', '?')}, which the record "
                       f"does not describe",
                       o.get("source_obs_id", ""))
                continue
            if not o.get("source_obs_id"):
                defect("missing-source",
                       f"{o.get('kind', '?')} "
                       f"{o.get('role', '?')} at "
                       f"{o.get('price', '?')} carries no source "
                       f"observation id — the chart plots it but "
                       f"nothing attests it",
                       o.get("role", ""))
            if o.get("source_kind") == "bar":
                parsed = _parse_bar_obs(o.get("source_obs_id", ""))
                if parsed is None:
                    defect("unverifiable-source",
                           f"bar-sourced object "
                           f"{o.get('role', '?')} carries an "
                           f"unparsable source id "
                           f"{o.get('source_obs_id', '')}",
                           o.get("source_obs_id", ""))
                else:
                    tf, ts = parsed
                    frame = frames.get(tf)
                    if frame is None or len(frame) == 0:
                        defect("unverifiable-source",
                               f"bar-sourced object "
                               f"{o.get('role', '?')} names TF {tf} "
                               f"but no {tf} frame was supplied",
                               o.get("source_obs_id", ""))
                    elif not (frame.index[0] <= ts
                              <= frame.index[-1]):
                        defect("stale-level",
                               f"{o.get('kind', '?')} "
                               f"{o.get('role', '?')} at "
                               f"{o.get('price', '?')}: source bar "
                               f"{ts.isoformat()} is outside the "
                               f"{tf} owned frame "
                               f"{frame.index[0].isoformat()} .. "
                               f"{frame.index[-1].isoformat()}",
                               o.get("source_obs_id", ""))
            price = o.get("price")
            if price is not None:
                lo, hi = panel["ylim"]
                if price < lo - 1e-9 or price > hi + 1e-9:
                    off_screen.add(i)
                    defect("off-screen",
                           f"{o.get('kind', '?')} "
                           f"{o.get('role', '?')} at {price} sits "
                           f"outside the {o.get('panel', '?')} "
                           f"panel ylim [{lo:.1f}, {hi:.1f}] — "
                           f"drawn, clipped, never admitted",
                           o.get("source_obs_id", ""))
        # ---- overlapping labels, per panel, replayed through the
        # engine's own de-collision on the recorded geometry.
        for role, panel in panels.items():
            lo, hi = panel["ylim"]
            height = float(panel["height_px"])
            span = hi - lo
            if span <= 0 or height <= 0:
                continue
            members = [(i, o) for i, o in enumerate(objects)
                       if o.get("panel") == role
                       and o.get("edge_label")
                       and o.get("price") is not None
                       and i not in off_screen]
            if len(members) < 2:
                continue
            orig = [((float(o["price"]) - lo) / span) * height
                    for _i, o in members]
            adj = decollide_label_ys(
                orig, min_gap=MIN_LABEL_GAP_PX,
                top=height - 4.0, bottom=4.0)
            bottom, top = 4.0, height - 4.0
            bad = []
            for (i, o), a_px in zip(members, adj):
                if a_px < bottom - 1e-9 or a_px > top + 1e-9:
                    bad.append((o, a_px))
            if bad:
                names = ", ".join(
                    f"'{o.get('label', o.get('role', '?')).strip()}'"
                    f" at {a:.1f}px" for o, a in bad)
                defect("overlapping-labels",
                       f"{role} panel: the label stack cannot fit "
                       f"in {height:.0f}px — {names} fall outside "
                       f"the axis [{bottom:.0f}, {top:.0f}]px after "
                       f"de-collision")
                continue
            order = sorted(range(len(members)),
                           key=lambda k: adj[k])
            for a, b in pairwise(order):
                if adj[b] - adj[a] < MIN_LABEL_GAP_PX - 1e-9:
                    oa, ob = members[a][1], members[b][1]
                    defect("overlapping-labels",
                           f"{role} panel: labels "
                           f"'{oa.get('label', oa.get('role', '?')).strip()}'"
                           f" and "
                           f"'{ob.get('label', ob.get('role', '?')).strip()}'"
                           f" sit {adj[b] - adj[a]:.1f}px apart "
                           f"after de-collision — under the "
                           f"{MIN_LABEL_GAP_PX:.0f}px minimum")
                    break
        # ---- signal mismatch (one tick)
        if isinstance(signal, dict) and signal:
            tol = SIGNAL_MISMATCH_TOL + 1e-9
            by_role = {}
            for o in objects:
                if o.get("panel") == "trade":
                    by_role.setdefault(o.get("role"), o)
            entry = _fin(signal.get("entry"))
            if entry is not None:
                e = by_role.get("entry")
                f = by_role.get("fill")
                if e is not None:
                    if abs(float(e["price"]) - float(entry)) > tol:
                        defect("signal-mismatch",
                               f"entry: chart shows "
                               f"{float(e['price']):.2f}, signal "
                               f"says {float(entry):.2f}")
                elif f is None:
                    defect("signal-mismatch",
                           "entry: chart shows no entry and no "
                           "fill, signal says "
                           f"{float(entry):.2f}")
            stop = _fin(signal.get("stop"))
            if stop is not None:
                s = by_role.get("stop")
                if s is None:
                    defect("signal-mismatch",
                           "stop: chart shows no structural stop, "
                           f"signal says {float(stop):.2f}")
                elif abs(float(s["price"]) - float(stop)) > tol:
                    defect("signal-mismatch",
                           f"stop: chart shows "
                           f"{float(s['price']):.2f}, signal says "
                           f"{float(stop):.2f}")
            _targets = signal.get("targets")
            if not isinstance(_targets, (list, tuple)):
                _targets = ()
            for rank, t in enumerate(
                    [v for v in (_fin(x) for x in _targets)
                     if v is not None], start=1):
                o = by_role.get(f"target-{rank}")
                if o is None:
                    defect("signal-mismatch",
                           f"target-{rank}: chart shows no such "
                           f"target, signal says {float(t):.2f}")
                elif abs(float(o["price"]) - float(t)) > tol:
                    defect("signal-mismatch",
                           f"target-{rank}: chart shows "
                           f"{float(o['price']):.2f}, signal says "
                           f"{float(t):.2f}")
    except Exception as exc:  # noqa: BLE001 - a record that
        # cannot be checked is REJECTED, never an exception into
        # the chart path
        defects.append({"kind": "unverifiable-record",
                        "detail": f"review failed: {exc}"})
    if defects:
        return {"verdict": "REJECT", "defects": defects}
    return {"verdict": "PASS", "defects": []}


# ------------------------------------------------------- PNG helpers
def stamp_chart_png(png: bytes, record: dict) -> bytes:
    """Stamp the artifact record into a PNG's tEXt metadata:
    Chart-Record (the record hash), Chart-Commit and Chart-Run
    (P0 provenance).  The stamp is the chart's own claim about
    itself; the sidecar JSON carries the full record."""
    if not isinstance(record, dict):
        record = {}
    prov = record.get("provenance")
    if not isinstance(prov, dict):
        prov = {}
    stamps = {
        "Chart-Record": record.get("record_sha", ""),
        "Chart-Commit": str(prov.get("commit", "")),
        "Chart-Run": str(prov.get("run_id", "")),
    }
    return stamp_png_text(png, stamps)


def png_pixel_diff(a: bytes, b: bytes) -> dict:
    """Pixel difference between two PNGs, decoded to RGB arrays.

    ``mean_abs`` is the mean absolute per-channel difference
    (0-255); ``max_abs`` the largest single-channel difference;
    ``changed_frac`` the fraction of pixels with any channel
    differing by more than 10.  Raises ValueError on a size or
    mode mismatch — a shape change is a render change, not a
    small diff."""
    import matplotlib.image as mpimg

    try:
        arr_a = mpimg.imread(io.BytesIO(a))
        arr_b = mpimg.imread(io.BytesIO(b))
    except Exception as exc:
        raise ValueError(f"not a readable PNG: {exc}") from exc
    if arr_a.shape != arr_b.shape:
        raise ValueError(
            f"PNG shape mismatch: {arr_a.shape} vs {arr_b.shape}")
    if arr_a.ndim == 3 and arr_a.shape[2] == 4:
        arr_a = arr_a[:, :, :3]
        arr_b = arr_b[:, :, :3]
    diff = np.abs(arr_a.astype(np.float64)
                  - arr_b.astype(np.float64)) * 255.0
    per_pixel = diff.max(axis=2) if diff.ndim == 3 else diff
    return {
        "mean_abs": float(diff.mean()),
        "max_abs": float(diff.max()),
        "changed_frac": float((per_pixel > 10).mean()),
        "shape": list(arr_a.shape),
    }


def read_chart_stamps(png: bytes) -> dict:
    """The Chart-* tEXt stamps carried by a stamped PNG."""
    text = read_png_text(png)
    return {k: v for k, v in text.items()
            if k.startswith("Chart-")}
