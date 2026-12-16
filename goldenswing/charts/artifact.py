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
import re
import math
import threading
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
#: One cold build at a time (conc4c): building geometry drives
#: matplotlib pyplot's global figure state, which is not
#: thread-safe — a stampede corrupts figures, not just wastes CPU.
_GEOMETRY_LOCK = threading.Lock()


def _fmt(x: float) -> str:
    """Chart price format — identical to ``engine._fmt``."""
    v = _fin(x)
    return f"{v:,.1f}" if v is not None else "—"


def _fin(x):
    """Finite non-bool, non-string float, else None."""
    if isinstance(x, bool) or type(x).__name__ == "bool_" \
            or x is None or isinstance(x, (str, bytes)):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _price(x):
    v = _fin(x)
    return v if v is not None and v > 0 else None


def _direction(x):
    if isinstance(x, (bool, str, bytes)) \
            or type(x).__name__ == "bool_":
        return 0
    try:
        v = int(x)
    except (TypeError, ValueError, OverflowError):
        return 0
    return v if v == x and v in (1, -1) else 0


def _text(x, cap=512):
    """Bounded single-line text: controls/lone surrogates
    stripped, so ids/labels can never inject lines, break a
    <script> embed, or crash a strict UTF-8 encode."""
    if not isinstance(x, str):
        return ""
    clean = "".join(c if 32 <= ord(c) != 127 else " " for c in x)
    clean = clean.encode("utf-8", "replace").decode("utf-8")
    return clean[:cap]


def _numeric_dtype(series) -> bool:
    """Genuinely numeric column (bool/boolean/string/category/
    complex dtypes are not prices for to_numeric to coerce)."""
    try:
        return bool(pd.api.types.is_numeric_dtype(series.dtype)
                    and not pd.api.types.is_bool_dtype(series.dtype)
                    and not pd.api.types.is_complex_dtype(
                        series.dtype))
    except (TypeError, ValueError, AttributeError):
        return False


def _attained(frame, price) -> bool:
    """Price actually printed as a high or low in the frame."""
    if not isinstance(frame, pd.DataFrame) or len(frame) == 0 \
            or _price(price) is None:
        return False
    for col in ("high", "low"):
        if list(frame.columns).count(col) != 1 \
                or not _numeric_dtype(frame[col]):
            continue
        vals = pd.to_numeric(frame[col], errors="coerce") \
            .to_numpy(dtype=float)
        if np.any(np.isfinite(vals)
                  & (np.abs(vals - price)
                     <= max(1e-9, abs(price) * 1e-12))):
            return True
    return False


def _epoch(x):
    v = _fin(x)
    return v if v is not None and 0 <= v <= 4102444800 else None


# ------------------------------------------------------- source IDs
def bar_obs_id(tf: str, ts) -> str:
    """``bar:{tf}:{iso_ts}`` for one bar of one owned frame."""
    if not _text(tf, 32) or isinstance(ts, (bool, list, dict)):
        return ""
    try:
        ts = pd.Timestamp(ts)
    except (TypeError, ValueError, OverflowError):
        return ""
    if pd.isna(ts):
        return ""
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return f"bar:{_text(tf, 32)}:{ts.isoformat()}"


def signal_obs_id(alert_id: str, as_of: str) -> str:
    """``signal:{alert_id}:{as_of_iso}`` — the signal itself."""
    if not _text(alert_id, 256) or not _text(as_of, 64):
        return ""
    # Live alert ids embed a timestamp (colons) — sanitize the
    # separator instead of voiding the source id, which made
    # review reject every live chart (battery19).
    safe = _text(alert_id, 256).replace(":", "_")
    return f"signal:{safe}:{_text(as_of, 64)}"


def event_obs_id(kind: str, ts_epoch: float) -> str:
    """``event:{kind}:{epoch_ts}`` for one journaled event."""
    ts = _epoch(ts_epoch)
    if kind not in ("fill", "sl", "partial", "exit") or ts is None:
        return ""
    return f"event:{kind}:{ts:.3f}"


def situation_obs_id(situation_id: str) -> str:
    """``situation:{situation_id}`` — state-derived, weaker."""
    return f"situation:{_text(situation_id, 256)}" \
        if _text(situation_id, 256) else ""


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


def _ts_within_ms(ts_iso, epoch) -> bool:
    """Event ids carry epoch to ms; object ts carries full
    microseconds — same event iff within the rounding window."""
    try:
        ts = pd.Timestamp(ts_iso)
    except (TypeError, ValueError, OverflowError):
        return False
    if pd.isna(ts):
        return False
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return abs(ts.timestamp() - epoch) <= 0.001


def _iso_from_epoch(ts_epoch: float) -> str:
    ts = _epoch(ts_epoch)
    if ts is None:
        return ""
    try:
        return datetime.fromtimestamp(
            ts, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def _containing_bar_ts(frame, epoch):
    """ISO ts of the bar containing ``epoch``, else None: a
    marker between bars is sourced to the bar the renderer
    positions it on, never to a bar that does not exist."""
    if not isinstance(frame, pd.DataFrame) or len(frame) == 0 \
            or _epoch(epoch) is None:
        return None
    from .engine import _ts_to_pos

    pos = _ts_to_pos(frame.index, epoch)
    if pos is None:
        return None
    ts = frame.index[pos]
    return ts.isoformat() if isinstance(ts, pd.Timestamp) \
        else _text(str(ts), 64) or None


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

    def __post_init__(self):
        # A directly-constructed object is sanitized exactly
        # like a collected one: no inf price, no multi-line or
        # unbounded label, no truthy-string edge flag can ride
        # into the record (and its JSON sidecar).
        for name, cap in (("kind", 64), ("role", 64),
                          ("panel", 32), ("tf", 32), ("ts", 64),
                          ("label", 512),
                          ("source_obs_id", 512),
                          ("source_kind", 32)):
            object.__setattr__(self, name,
                               _text(getattr(self, name), cap))
        object.__setattr__(self, "price", _price(self.price))
        object.__setattr__(self, "edge_label",
                           self.edge_label is True)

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
    with _GEOMETRY_LOCK:
        if key in _GEOMETRY_CACHE:
            return dict(_GEOMETRY_CACHE[key])
        from .engine import _role_scaffold, _role_scaffold_sub

        if sub:
            fig, ax, _axsub, _axv, _theme = _role_scaffold_sub(
                "geometry probe", "")
        else:
            fig, ax, _axv, _theme = _role_scaffold(
                "geometry probe", "")
        try:
            fig.canvas.draw()
            bbox = ax.bbox
            out = {"width_px": float(bbox.width),
                   "height_px": float(bbox.height),
                   "fig_width_px": float(fig.bbox.width),
                   "fig_height_px": float(fig.bbox.height)}
        finally:
            from ._mpl import plt as _mpl_plt

            _mpl_plt().close(fig)
        _GEOMETRY_CACHE[key] = out
        return dict(out)


def _sound_bounds(view):
    """(lo, hi) from bars that could have traded, else None:
    duplicate columns, string prices, all-NaN/inf frames and
    impossible bars have no axis to fabricate."""
    cols = list(getattr(view, "columns", []))
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return None
    arrs = []
    for col in ("open", "high", "low", "close"):
        series = view[col]
        if not _numeric_dtype(series):
            return None
        v = pd.to_numeric(series, errors="coerce") \
            .to_numpy(dtype=float)
        arrs.append(np.where(
            np.isfinite(v) & (v > 0) & (v < 1e15), v, np.nan))
    o, h, l, c = arrs
    sound = (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
             & np.isfinite(c) & (h >= np.maximum(o, c))
             & (l <= np.minimum(o, c)))
    if not sound.any():
        return None
    return float(l[sound].min()), float(h[sound].max())


def _lc_cand(lc, shown):
    cand = [v for v in (_price(getattr(lc, "entry_ref", None)),
                        _price(getattr(lc, "structural_stop", None)))
            if v is not None]
    cand += [t for _r, t in shown]
    return cand


def _shown(lc):
    return chart_targets(getattr(lc, "targets", None),
                         entry=_price(getattr(lc, "entry_ref", None)),
                         direction=_direction(
                             getattr(lc, "direction", None)))


def _trade_view(frame, lc) -> pd.DataFrame:
    """The trade panel's view: anchored at the fill bar (or the
    last bar when unfilled), 46 bars back — the renderer's own
    window (``_render_role_trade``), positioned by its own
    ``_ts_to_pos``."""
    from .engine import _ts_to_pos

    anchor = None
    if lc is not None:
        anchor = _ts_to_pos(frame.index,
                            getattr(lc, "fill_ts", None))
    if anchor is None:
        anchor = len(frame) - 1
    start = max(0, anchor - _TRADE_ANCHOR_BARS)
    return frame.iloc[start:]


def _panel_ylim_trade(frame, lc) -> tuple[float, float]:
    """Trade ylim, mirroring ``_render_role_trade`` exactly."""
    view = _trade_view(frame, lc)
    bounds = _sound_bounds(view)
    if bounds is None:
        return (0.0, 1.0)
    shown, _total = _shown(lc)
    cand = _lc_cand(lc, shown)
    for v in (getattr(lc, "fill_price", None),
              getattr(lc, "initial_broker_stop", None),
              getattr(lc, "current_broker_stop", None),
              getattr(lc, "exit_price", None)):
        pv = _price(v)
        if pv is not None:
            cand.append(pv)
    partials = getattr(lc, "partials", None)
    if isinstance(partials, (list, tuple)):
        cand += [v for v in (_price(getattr(x, "price", None))
                             for x in partials[:1000])
                 if v is not None]
    zone = getattr(lc, "entry_zone", None)
    if isinstance(zone, (list, tuple)):
        cand += [v for v in (_price(x) for x in zone[:2])
                 if v is not None]
    lo_v, hi_v = admit_level_bounds(bounds[0], bounds[1], cand,
                                    mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


def _panel_ylim_context(frame, lc, ctx, workspace=None
                        ) -> tuple[float, float]:
    """Context ylim, mirroring ``_render_role_context`` exactly."""
    view = frame.iloc[-_CONTEXT_VIEW_BARS:]
    bounds = _sound_bounds(view)
    if bounds is None:
        return (0.0, 1.0)
    shown, _total = _shown(lc)
    cand = _lc_cand(lc, shown)
    if ctx is not None:
        for attr in ("pools", "htf_levels"):
            items = getattr(ctx, attr, None)
            if isinstance(items, (list, tuple)):
                for item in items[:200]:
                    try:
                        pv = _price(item[0])
                    except (TypeError, IndexError, KeyError):
                        pv = None
                    if pv is not None:
                        cand.append(pv)
        zones = getattr(ctx, "zones", None)
        if isinstance(zones, (list, tuple)):
            for z in zones[:200]:
                cand += [v for v in
                         (_price(getattr(z, "top", None)),
                          _price(getattr(z, "bottom", None)))
                         if v is not None]
    if isinstance(workspace, dict):
        raw = workspace.get("session_levels")
        for lvl in raw[:64] if isinstance(raw, (list, tuple)) else ():
            if isinstance(lvl, dict):
                cand += [v for v in (_price(lvl.get("high")),
                                     _price(lvl.get("low")))
                         if v is not None]
        sr = workspace.get("session_range")
        band = sr.get("prior") if isinstance(sr, dict) else None
        if isinstance(band, dict):
            cand += [v for v in (_price(band.get("top")),
                                 _price(band.get("bottom")))
                     if v is not None]
        path = workspace.get("expected_path")
        if isinstance(path, dict):
            pv = _price(path.get("target_price"))
            if pv is not None:
                cand.append(pv)
    lo_v, hi_v = admit_level_bounds(bounds[0], bounds[1], cand,
                                    mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


def _panel_ylim_entry(frame, lc, es) -> tuple[float, float]:
    """Entry ylim, mirroring ``_render_role_entry`` exactly."""
    view = frame.iloc[-_ENTRY_VIEW_BARS:]
    bounds = _sound_bounds(view)
    if bounds is None:
        return (0.0, 1.0)
    shown, _total = _shown(lc)
    cand = _lc_cand(lc, shown)
    fill = _price(getattr(lc, "fill_price", None))
    if fill is not None:
        cand.append(fill)
    zone = getattr(es, "entry_zone", None) if es is not None else None
    if isinstance(zone, (list, tuple)):
        cand += [v for v in (_price(x) for x in zone[:2])
                 if v is not None]
    lo_v, hi_v = admit_level_bounds(bounds[0], bounds[1], cand,
                                    mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


# ------------------------------------------------------- collection
def _nearby_by_level(studies) -> dict:
    """(level, tf) -> nearby zone dict, from the ``st`` dict."""
    out = {}
    raw = studies.get("nearby") if isinstance(studies, dict) else None
    for z in raw[:500] if isinstance(raw, (list, tuple)) else ():
        if not isinstance(z, dict):
            continue
        lvl = _price(z.get("level"))
        if lvl is not None:
            out[(lvl, _text(z.get("tf", ""), 32))] = z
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
    as_of = _text(as_of, 64)
    style = style if style in ("roles", "blueprint") else "roles"
    sig_id = signal_obs_id(alert_id, as_of)
    sit_id = situation_obs_id(situation_id)
    if clocks is not None:
        mgmt_tf = _text(getattr(clocks, "management_tf", ""), 32) \
            or "H1"
        ctx_tf = _text(getattr(clocks, "context_tf", ""), 32) or "H1"
        entry_tf = _text(getattr(clocks, "entry_tf", ""), 32) or "M15"
    else:
        mgmt_tf = ctx_tf = "H1"
        entry_tf = "M15"
    frames = {k: v for k, v in frames.items()
              if isinstance(v, pd.DataFrame)} \
        if isinstance(frames, dict) else {}
    studies = studies if isinstance(studies, dict) else {}

    def refuse(kind, role, price, reason):
        if len(refused) >= 1000:
            return
        refused.append({"kind": _text(kind, 64),
                        "role": _text(role, 64),
                        "price": _price(price),
                        "reason": _text(reason, 512)})

    # -------------------------------------------- role A: the trade
    # Blueprint collects the trade levels itself below, on EVERY
    # panel including "trade" — running role A too duplicates
    # entry/stop/targets on the trade panel and review rejects
    # the chart as singleton-duplicated (battery19).
    if lc is not None and style != "blueprint":
        # The trade objects are built from the renderer's own
        # label specs, so the record can never disagree with the
        # render about what is labeled; the source is attached by
        # the label's own role.
        for spec in trade_label_specs(lc, fmt=_fmt):
            text = _text(spec.get("text"), 256)
            value = _price(spec.get("value"))
            if value is None:
                continue
            if text.startswith(" FILL"):
                if _epoch(getattr(lc, "fill_ts", None)) is not None:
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
                evs = getattr(lc, "stop_events", None)
                latest = evs[-1] if isinstance(evs, (list, tuple)) \
                    and evs else None
                if latest is not None:
                    src = event_obs_id(
                        "sl", getattr(latest, "ts", None))
                    ts = _iso_from_epoch(getattr(latest, "ts", None))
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
                raw_p = getattr(lc, "partials", None)
                match = next(
                    (p for p in raw_p[:1000]
                     if _price(getattr(p, "price", None)) is not None
                     and abs(_price(p.price) - value) < 1e-9),
                    None) if isinstance(raw_p, (list, tuple)) else None
                if match is not None and _epoch(
                        getattr(match, "ts", None)) is not None:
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
                if _epoch(getattr(lc, "exit_ts", None)) is not None:
                    src = event_obs_id("exit", lc.exit_ts)
                    ts = _iso_from_epoch(lc.exit_ts)
                    kind = "event"
                else:
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="exit", panel="trade",
                    tf=mgmt_tf, ts=ts, price=value, label=text,
                    source_obs_id=src, source_kind=kind))
        _ez = getattr(lc, "entry_zone", None)
        if isinstance(_ez, (list, tuple)) and len(_ez) >= 2:
            _a, _b = _price(_ez[0]), _price(_ez[1])
            zlo, zhi = (min(_a, _b), max(_a, _b)) \
                if _a is not None and _b is not None and _a != _b \
                else (None, None)
            if zlo is not None:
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
            _entry = _price(getattr(lc, "entry_ref", None))
            _stop = _price(getattr(lc, "structural_stop", None))
            _dir = _direction(getattr(lc, "direction", None))
            risk = abs(_entry - _stop) \
                if _entry is not None and _stop is not None else 0.0
            shown, _total = chart_targets(
                getattr(lc, "targets", None), entry=_entry,
                direction=_dir)
            _broker = _price(getattr(lc, "initial_broker_stop", None))
            _fill = _price(getattr(lc, "fill_price", None))
            for panel, tf in zip(panel_roles, panel_tfs):
                if _entry is not None:
                    objects.append(ChartObject(
                        kind="trade-level", role="entry", panel=panel,
                        tf=tf, ts=as_of, price=_entry,
                        label=f" ENTRY {_fmt(_entry)}",
                        source_obs_id=sig_id, source_kind="signal"))
                if _stop is not None:
                    objects.append(ChartObject(
                        kind="trade-level", role="stop", panel=panel,
                        tf=tf, ts=as_of, price=_stop,
                        label=f" STOP {_fmt(_stop)} (structural)",
                        source_obs_id=sig_id, source_kind="signal"))
                if _broker is not None:
                    objects.append(ChartObject(
                        kind="trade-level", role="broker-stop",
                        panel=panel, tf=tf, ts=as_of, price=_broker,
                        label=f" BROKER SL {_fmt(_broker)}",
                        source_obs_id=sig_id,
                        source_kind="signal"))
                for rank, t in shown:
                    label = f" T{rank} {_fmt(t)}"
                    if rank == _total and _total > 3:
                        label += " (ladder top)"
                    objects.append(ChartObject(
                        kind="trade-level", role=f"target-{rank}",
                        panel=panel, tf=tf, ts=as_of,
                        price=t, label=label,
                        source_obs_id=sig_id,
                        source_kind="signal"))
                if risk > 0 and _dir in (1, -1) \
                        and _price(_entry + _dir * 2.0 * risk):
                    objects.append(ChartObject(
                        kind="trade-level", role="2r", panel=panel,
                        tf=tf, ts=as_of,
                        price=_entry + _dir * 2.0 * risk,
                        label=" 2R ",
                        source_obs_id=sig_id,
                        source_kind="signal"))
                if _fill is not None:
                    if _epoch(getattr(lc, "fill_ts", None)) is not None:
                        src = event_obs_id("fill", lc.fill_ts)
                        ts = _iso_from_epoch(lc.fill_ts)
                        kind = "event"
                    else:
                        src, kind, ts = sig_id, "signal", as_of
                    objects.append(ChartObject(
                        kind="trade-level", role="fill", panel=panel,
                        tf=tf, ts=ts, price=_fill,
                        label=f" FILL {_fmt(_fill)}",
                        source_obs_id=src, source_kind=kind))
        if isinstance(zone, dict):
            _zt, _zb = _price(zone.get("top")), _price(zone.get("bottom"))
            if _zt is not None and _zb is not None and _zt != _zb:
                ztop, zbot = max(_zt, _zb), min(_zt, _zb)
                objects.append(ChartObject(
                    kind="zone-band", role="zone", panel="context",
                    tf=ctx_tf, ts=as_of,
                    price=0.5 * (ztop + zbot),
                    label=f" {ctx_tf} ZONE "
                          f"{_text(zone.get('kind', ''), 64)} "
                          f"{_fmt(zbot)}–{_fmt(ztop)}",
                    source_obs_id=sig_id, source_kind="signal",
                    edge_label=False))
        _raw_nearby = studies.get("nearby")
        for z in _raw_nearby[:500] if isinstance(
                _raw_nearby, (list, tuple)) else ():
            if not isinstance(z, dict):
                continue
            side = _text(z.get("side", ""), 32)
            price = _price(z.get("level"))
            if side not in ("support", "resistance"):
                # An unknown side was relabeled "resistance" —
                # a fabricated read of which side the level is.
                refuse("zone-level", side or "unknown", price,
                       "nearby zone side is not support/resistance")
                continue
            role = side
            if price is None:
                refuse("zone-level", role, None,
                       "nearby zone level is not a usable price")
                continue
            swing_ts = _text(z.get("swing_ts", ""), 64)
            tf = _text(z.get("tf", ""), 32) or ctx_tf
            if not swing_ts or not bar_obs_id(tf, swing_ts):
                refuse("zone-level", role, price,
                       "nearby zone swing_ts names no real bar — "
                       "the source bar cannot be named (drawn on "
                       "all three panels)")
                continue
            label = (f" {tf + ' ' if tf else ''}"
                     f"{_text(z.get('tier', ''), 32)} {price:.1f} ")
            for panel, ptf in zip(panel_roles, panel_tfs):
                objects.append(ChartObject(
                    kind="zone-level", role=role, panel=panel,
                    tf=ptf, ts=swing_ts, price=price, label=label,
                    source_obs_id=bar_obs_id(tf, swing_ts),
                    source_kind="bar"))
        _raw_fib = studies.get("fib_levels")
        fib_levels = []
        for _item in _raw_fib[:200] if isinstance(
                _raw_fib, (list, tuple)) else ():
            if not isinstance(_item, (list, tuple)) \
                    or len(_item) < 2:
                continue
            _frac, _fp = _fin(_item[0]), _price(_item[1])
            if _frac is not None and 0 <= _frac <= 2 \
                    and _fp is not None:
                fib_levels.append((_frac, _fp))
        _raw_ote = studies.get("ote_band")
        ote = None
        if isinstance(_raw_ote, (list, tuple)) and len(_raw_ote) >= 2:
            _oa, _ob = _price(_raw_ote[0]), _price(_raw_ote[1])
            if _oa is not None and _ob is not None and _oa != _ob:
                ote = (min(_oa, _ob), max(_oa, _ob))
        fib_range = studies.get("fib_range")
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
                    refuse("fib-level", "fib", price,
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
                            tf=tf, ts=ts, price=price,
                            label=f" {frac:.3f} ",
                            source_obs_id=bar_obs_id(tf, ts),
                            source_kind="bar"))
                    if ote is not None:
                        objects.append(ChartObject(
                            kind="ote-band", role="ote", panel=role,
                            tf=tf, ts=ts,
                            price=ote[1],
                            label=" OTE ",
                            source_obs_id=bar_obs_id(tf, ts),
                            source_kind="bar"))
        if isinstance(qm_pattern, dict):
            entry_frame = frames.get(entry_tf)
            for key, role in (("head", "qm-head"),
                              ("neckline", "qm-neckline"),
                              ("level", "qm-level")):
                price = _price(qm_pattern.get(key))
                if price is None:
                    continue
                touch_ts = _epoch(qm_pattern.get("touch_ts"))
                _bar_ts = _containing_bar_ts(
                    frames.get(entry_tf), touch_ts)
                if _bar_ts is not None:
                    ts = _bar_ts
                    src = bar_obs_id(entry_tf, ts)
                    kind = "bar"
                else:
                    ts, src, kind = as_of, sig_id, "signal"
                objects.append(ChartObject(
                    kind=role, role=role, panel="entry",
                    tf=entry_tf, ts=ts, price=price,
                    label=f" QM {key.upper()} {_fmt(price)} ",
                    source_obs_id=src, source_kind=kind))
            touch_ts = _epoch(qm_pattern.get("touch_ts"))
            if touch_ts is not None and entry_frame is not None \
                    and hasattr(entry_frame, "iloc") \
                    and len(entry_frame):
                view = entry_frame.iloc[-60:]
                try:
                    pos = view.index.get_loc(
                        pd.Timestamp(touch_ts, unit="s", tz="UTC"))
                except Exception:
                    pos = None
                if isinstance(pos, (int, np.integer)):
                    ts = _iso_from_epoch(touch_ts)
                    objects.append(ChartObject(
                        kind="marker", role="qm-touch",
                        panel="entry", tf=entry_tf, ts=ts,
                        price=None, label=" QM TOUCH ",
                        source_obs_id=bar_obs_id(entry_tf, ts),
                        source_kind="bar", edge_label=False))
    if ctx is not None:
        ctx_frame = frames.get(ctx_tf)
        _zones = getattr(ctx, "zones", None)
        for z in _zones[:200] if isinstance(_zones, (list, tuple)) else ():
            _zt, _zb = _price(getattr(z, "top", None)), _price(getattr(z, "bottom", None))
            if _zt is None or _zb is None or _zt <= _zb:
                continue
            mid = 0.5 * (_zt + _zb)
            _cb = getattr(z, "created_bar", None)
            if ctx_frame is None or not hasattr(ctx_frame, "__len__") \
                    or len(ctx_frame) == 0 \
                    or isinstance(_cb, bool) \
                    or not isinstance(_cb, int) \
                    or not (0 <= _cb < len(ctx_frame)):
                refuse("zone-band", _text(getattr(z, "kind", ""), 32).lower(), mid,
                       "zone created_bar is outside the context "
                       "frame — the source bar cannot be named")
                continue
            ts = _text(str(ctx_frame.index[_cb]), 64)
            objects.append(ChartObject(
                kind="zone-band",
                role=_text(getattr(z, "kind", ""), 32).lower(),
                panel="context", tf=ctx_tf, ts=ts, price=mid,
                label=f" {_text(getattr(z, 'kind', ''), 32)} · {ctx_tf} · "
                      f"{getattr(z, 'age_bars', 0) if isinstance(getattr(z, 'age_bars', 0), int) and not isinstance(getattr(z, 'age_bars', 0), bool) and 0 <= getattr(z, 'age_bars', 0) < 10 ** 6 else 0}b ",
                source_obs_id=bar_obs_id(ctx_tf, ts),
                source_kind="bar"))
        _pools = getattr(ctx, "pools", None)
        for _pool in _pools[:200] if isinstance(_pools, (list, tuple)) else ():
            try:
                price, side, strength = _pool
            except (TypeError, ValueError):
                continue
            price = _price(price)
            if side not in ("above", "below") \
                    or isinstance(strength, bool) \
                    or not isinstance(strength, int) \
                    or not 0 <= strength < 10 ** 6:
                if price is not None:
                    refuse("pool", _text(side, 32) or "unknown",
                           price,
                           "pool side/strength is not a measured "
                           "pool read")
                continue
            if price is None:
                continue
            if not sit_id:
                refuse("pool",
                       "bsl" if side == "above" else "ssl",
                       price,
                       "no situation_id — a pool is state-derived "
                       "and cannot be sourced")
                continue
            objects.append(ChartObject(
                kind="pool",
                role="bsl" if side == "above" else "ssl",
                panel="context", tf=ctx_tf, ts=as_of,
                price=price,
                label=f" {'BSL' if side == 'above' else 'SSL'} "
                      f"{_fmt(price)} x{strength}",
                source_obs_id=sit_id, source_kind="situation"))
        _htf = getattr(ctx, "htf_levels", None)
        for _item in _htf[:200] if isinstance(_htf, (list, tuple)) else ():
            try:
                price, tf, tier = _item
            except (TypeError, ValueError):
                continue
            price = _price(price)
            if price is None:
                continue
            tf = _text(tf, 32) or ctx_tf
            tier = _text(tier, 32)
            match = None
            for (lvl, mtf), z in nearby.items():
                if mtf == tf and abs(lvl - price) < 1e-9:
                    match = z
                    break
            if match is not None:
                side = _text(match.get("side", ""), 32)
                if side not in ("support", "resistance"):
                    refuse("zone-level", side or "unknown", price,
                           "nearby zone side is not "
                           "support/resistance")
                    continue
                role = side
                swing_ts = _text(match.get("swing_ts", ""), 64)
                if not swing_ts or not bar_obs_id(tf, swing_ts):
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
        if ctx_frame is not None and hasattr(ctx_frame, "__len__") \
                and len(ctx_frame):
            view_start = max(0, len(ctx_frame) - _CONTEXT_VIEW_BARS)
            _swings = getattr(ctx, "swings", None)
            for _item in _swings[:2000] if isinstance(_swings, (list, tuple)) else ():
                try:
                    bar, price, lab = _item
                except (TypeError, ValueError):
                    continue
                price = _price(price)
                if price is None or isinstance(bar, bool) \
                        or not isinstance(bar, int) \
                        or not (view_start <= bar < len(ctx_frame)):
                    continue  # outside the view / corrupt: not drawn
                _col = "high" if lab in ("H", "HH", "LH", "EH") \
                    else "low"
                _printed = None
                if list(ctx_frame.columns).count(_col) == 1 \
                        and _numeric_dtype(ctx_frame[_col]):
                    _printed = _price(pd.to_numeric(
                        ctx_frame[_col], errors="coerce")
                        .to_numpy(dtype=float)[bar])
                if lab not in ("H", "L", "HH", "LH", "HL", "LL",
                               "EH", "EL") \
                        or _printed is None \
                        or abs(price - _printed) > max(
                            1e-9, abs(_printed) * 1e-12):
                    refuse("swing-marker", "swing", price,
                           "swing label/price is not a swing this "
                           "frame printed")
                    continue
                ts = _text(str(ctx_frame.index[bar]), 64)
                objects.append(ChartObject(
                    kind="swing-marker", role="swing",
                    panel="context", tf=ctx_tf, ts=ts,
                    price=price, label=f" {_text(lab, 16)} ",
                    source_obs_id=bar_obs_id(ctx_tf, ts),
                    source_kind="bar", edge_label=False))
            ev = getattr(ctx, "structure_event", None)
            if isinstance(ev, dict):
                bar = ev.get("bar")
                _lvl = _price(ev.get("level"))
                _ev_kind = _text(ev.get("kind"), 32).lower()
                if _lvl is not None and (
                        _ev_kind not in ("break", "failed_break",
                                         "sweep", "bos", "choch")
                        or not isinstance(bar, int)
                        or isinstance(bar, bool)
                        or not _attained(
                            ctx_frame.iloc[:bar + 1]
                            if isinstance(bar, int)
                            and not isinstance(bar, bool)
                            and bar >= 0 else None, _lvl)):
                    refuse("structure-event", _ev_kind or "unknown",
                           _lvl,
                           "structure event kind/level is not "
                           "attested by this frame")
                elif _lvl is not None and isinstance(bar, int) \
                        and not isinstance(bar, bool) \
                        and view_start <= bar < len(ctx_frame):
                    ts = _text(str(ctx_frame.index[bar]), 64)
                    objects.append(ChartObject(
                        kind="structure-event",
                        role=_ev_kind, panel="context",
                        tf=ctx_tf, ts=ts,
                        price=_lvl,
                        label=f" {_ev_kind} ",
                        source_obs_id=bar_obs_id(ctx_tf, ts),
                        source_kind="bar"))
        if lc is not None:
            # Trade references on the context panel: thin, muted,
            # named as references — same prices, another panel.
            _entry = _price(getattr(lc, "entry_ref", None))
            _stop = _price(getattr(lc, "structural_stop", None))
            if _entry is not None:
                objects.append(ChartObject(
                    kind="trade-level", role="entry-ref",
                    panel="context", tf=ctx_tf, ts=as_of,
                    price=_entry,
                    label=f" ENTRY {_fmt(_entry)} (ref)",
                    source_obs_id=sig_id, source_kind="signal"))
            if _stop is not None:
                objects.append(ChartObject(
                    kind="trade-level", role="stop-ref",
                    panel="context", tf=ctx_tf, ts=as_of,
                    price=_stop,
                    label=f" STOP {_fmt(_stop)} (ref)",
                    source_obs_id=sig_id, source_kind="signal"))
            shown, _total = chart_targets(
                getattr(lc, "targets", None), entry=_entry,
                direction=_direction(getattr(lc, "direction", None)))
            for rank, t in shown:
                objects.append(ChartObject(
                    kind="trade-level", role=f"target-{rank}-ref",
                    panel="context", tf=ctx_tf, ts=as_of,
                    price=t,
                    label=f" T{rank} {_fmt(t)} (ref)",
                    source_obs_id=sig_id, source_kind="signal"))
        if isinstance(workspace, dict):
            _raw_lvls = workspace.get("session_levels")
            for lvl in _raw_lvls[:64] if isinstance(
                    _raw_lvls, (list, tuple)) else ():
                if not isinstance(lvl, dict):
                    continue
                _hi, _lo = _price(lvl.get("high")), _price(lvl.get("low"))
                if _hi is None or _lo is None or _hi < _lo:
                    continue
                if not (_attained(ctx_frame, _hi)
                        and _attained(ctx_frame, _lo)):
                    refuse("session-level", "session-high", _hi,
                           "session high/low never printed in "
                           "the context frame")
                    continue
                if not sit_id:
                    refuse("session-level", "session-high", _hi,
                           "no situation_id — a session level is "
                           "state-derived and cannot be sourced")
                    break
                for key, role, price in (
                        ("high", "session-high", _hi),
                        ("low", "session-low", _lo)):
                    objects.append(ChartObject(
                        kind="session-level", role=role,
                        panel="context", tf=ctx_tf, ts=as_of,
                        price=price,
                        label=f" {_text(lvl.get('label_' + key), 64) or role} "
                              f"{_fmt(price)} ",
                        source_obs_id=sit_id,
                        source_kind="situation"))
            _sr = workspace.get("session_range")
            band = _sr.get("prior") if isinstance(_sr, dict) else None
            if isinstance(band, dict):
                top, bottom = _price(band.get("top")), _price(band.get("bottom"))
                _sb, _eb = band.get("start_bar"), band.get("end_bar")
                if top is not None and bottom is not None \
                        and top > bottom \
                        and isinstance(_sb, int) \
                        and not isinstance(_sb, bool) \
                        and isinstance(_eb, int) \
                        and not isinstance(_eb, bool):
                    bar = _attaining_bar(ctx_frame, top, _sb, _eb)
                    if bar is not None:
                        ts = _text(str(ctx_frame.index[bar]), 64)
                        src = bar_obs_id(ctx_tf, ts)
                        kind = "bar"
                    elif sit_id:
                        ts, src, kind = as_of, sit_id, "situation"
                        bar = 0
                    else:
                        refuse("session-range", "session-range",
                               top, "no attaining bar in the session "
                               "window and no situation_id")
                        bar = -1
                    if bar is not None and bar >= 0:
                        objects.append(ChartObject(
                            kind="session-range",
                            role="session-range",
                            panel="context", tf=ctx_tf, ts=ts,
                            price=top,
                            label=f" {_text(band.get('label'), 64)} "
                                  f"{_fmt(top)} ",
                            source_obs_id=src, source_kind=kind))
            path = workspace.get("expected_path")
            if isinstance(path, dict):
                _tp = _price(path.get("target_price"))
                if _tp is not None:
                    if not _attained(ctx_frame, _tp):
                        refuse("expected-path", "expected-path",
                               _tp,
                               "expected-path target never "
                               "printed in the context frame")
                    elif not sit_id:
                        refuse("expected-path", "expected-path", _tp,
                               "no situation_id — the expected path is "
                               "state-derived and cannot be sourced")
                    else:
                        objects.append(ChartObject(
                            kind="expected-path",
                            role="expected-path",
                            panel="context", tf=ctx_tf, ts=as_of,
                            price=_tp,
                            label=" EXPECTED ",
                            source_obs_id=sit_id,
                            source_kind="situation"))

    # -------------------------------------------- role C: the entry
    es = entry_study
    if es is not None:
        qm = getattr(es, "qm_pattern", None)
        if isinstance(qm, dict):
            for key, role in (("head", "qm-head"),
                              ("neckline", "qm-neckline"),
                              ("level", "qm-level")):
                price = _price(qm.get(key))
                if price is None:
                    continue
                touch_ts = _epoch(qm.get("touch_ts"))
                _bar_ts = _containing_bar_ts(
                    frames.get(entry_tf), touch_ts)
                if _bar_ts is not None:
                    ts = _bar_ts
                    src = bar_obs_id(entry_tf, ts)
                    kind = "bar"
                else:
                    ts, src, kind = as_of, sig_id, "signal"
                objects.append(ChartObject(
                    kind=role, role=role, panel="entry",
                    tf=entry_tf, ts=ts, price=price,
                    label=f" QM {key.upper()} {_fmt(price)} ",
                    source_obs_id=src, source_kind=kind))
        _ez = getattr(es, "entry_zone", None)
        if isinstance(_ez, (list, tuple)) and len(_ez) >= 2:
            _a, _b = _price(_ez[0]), _price(_ez[1])
            if _a is not None and _b is not None and _a != _b:
                zlo, zhi = min(_a, _b), max(_a, _b)
                objects.append(ChartObject(
                    kind="entry-zone", role="entry-zone",
                    panel="entry", tf=entry_tf, ts=as_of,
                    price=0.5 * (zlo + zhi),
                    label=f" ENTRY ZONE {_fmt(zlo)}–{_fmt(zhi)}",
                    source_obs_id=sig_id, source_kind="signal",
                    edge_label=False))
        entry_frame = frames.get(entry_tf)
        if entry_frame is not None \
                and hasattr(entry_frame, "index") \
                and len(entry_frame):
            for ts_epoch, role, label in (
                    (getattr(es, "formation_ts", None), "formed",
                     "FORMED"),
                    (getattr(es, "first_touch_ts", None),
                     "first-touch", "FIRST TOUCH")):
                _bar_ts = _containing_bar_ts(entry_frame, ts_epoch)
                if _bar_ts is None:
                    continue  # outside the frame: not drawn
                objects.append(ChartObject(
                    kind="marker", role=role, panel="entry",
                    tf=entry_tf, ts=_bar_ts, price=None,
                    label=f" {label} ",
                    source_obs_id=bar_obs_id(entry_tf, _bar_ts),
                    source_kind="bar", edge_label=False))
    return objects, refused


def _attaining_bar(frame, price, start_bar, end_bar):
    """Last bar in [start_bar, end_bar] whose high attains price."""
    if not isinstance(frame, pd.DataFrame) \
            or len(frame) == 0 or _price(price) is None \
            or isinstance(start_bar, bool) \
            or not isinstance(start_bar, int) \
            or isinstance(end_bar, bool) \
            or not isinstance(end_bar, int) \
            or list(frame.columns).count("high") != 1 \
            or not _numeric_dtype(frame["high"]):
        return None
    lo = max(0, start_bar)
    hi = min(len(frame) - 1, end_bar)
    if hi < lo:
        return None
    window = frame.iloc[lo:hi + 1]
    highs = pd.to_numeric(window["high"], errors="coerce") \
        .to_numpy(dtype=float)
    # Attains means printed AT the price: a high far above it
    # never printed the level it was claimed to source.
    hits = np.flatnonzero(
        np.isfinite(highs)
        & (np.abs(highs - price)
           <= max(1e-9, abs(price) * 1e-12)))
    if len(hits) == 0:
        return None
    return lo + int(hits[-1])


def _fib_anchor_bar(h1, fib_range):
    """(tf, iso ts) of the bar that made the dealing range high —
    the single bar every Fib level of that range derives from."""
    if not isinstance(h1, pd.DataFrame) or len(h1) == 0 \
            or not isinstance(fib_range, (list, tuple)) \
            or len(fib_range) < 2 \
            or list(h1.columns).count("high") != 1 \
            or not _numeric_dtype(h1["high"]):
        return None
    _lo, hi = _price(fib_range[0]), _price(fib_range[1])
    if _lo is None or hi is None or hi <= _lo:
        return None
    highs = pd.to_numeric(h1["high"], errors="coerce") \
        .to_numpy(dtype=float)
    hits = np.flatnonzero(
        np.isfinite(highs)
        & (np.abs(highs - hi) <= max(1e-9, abs(hi) * 1e-12)))
    if len(hits) == 0:
        return None
    return "H1", _text(str(h1.index[int(hits[-1])]), 64)


# ------------------------------------------------------- the record
def _bounded_json(value, _depth=0):
    """Strict-JSON-safe, bounded copy: non-finite floats and
    absurd ints become None, strings are single-line capped,
    containers are depth/size capped, cycles become None.
    The record is a JSON sidecar — an Infinity token or a
    100k-char smuggled field in it is a corrupt artifact."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _text(value, 512)
    if isinstance(value, int) and not isinstance(value, bool):
        return value if abs(value) < 10 ** 15 else None
    v = _fin(value)
    if v is not None:
        return v
    if _depth > 6:
        return None
    if isinstance(value, dict):
        return {_text(str(k), 128): _bounded_json(val, _depth + 1)
                for k, val in list(value.items())[:64]}
    if isinstance(value, (list, tuple)):
        return [_bounded_json(v, _depth + 1)
                for v in list(value)[:2000]]
    return None


def build_artifact_record(*, chart_id: str, instrument: str,
                          playbook: str, tf: str, as_of: str,
                          objects, refused, provenance: dict,
                          renderer: str, panels: list) -> dict:
    """The artifact record: one dict, JSON-serializable, hashed.

    ``provenance`` is the P0 provenance (commit / dirty_tree /
    run_id).  ``panels`` carries each panel's role, tf, ylim,
    height_px and frame span, as the collector computed them.
    ``record_sha`` is the SHA-256 of the canonical JSON of the
    record without the hash field itself. Only the record's
    own fields ride along — a smuggled key on an object/panel
    dict never reaches the sidecar."""
    def _objects(items):
        out = []
        for o in items[:2000] if isinstance(items, (list, tuple)) else ():
            if isinstance(o, ChartObject):
                out.append(o.as_dict())
            elif isinstance(o, dict):
                out.append(ChartObject(
                    kind=o.get("kind"), role=o.get("role"),
                    panel=o.get("panel"), tf=o.get("tf"),
                    ts=o.get("ts"), price=o.get("price"),
                    label=o.get("label"),
                    source_obs_id=o.get("source_obs_id"),
                    source_kind=o.get("source_kind"),
                    edge_label=o.get("edge_label") is True,
                ).as_dict())
        return out

    def _refused(items):
        out = []
        for o in items[:2000] if isinstance(items, (list, tuple)) else ():
            if isinstance(o, dict):
                out.append({
                    "kind": _text(o.get("kind"), 64),
                    "role": _text(o.get("role"), 64),
                    "price": _price(o.get("price")),
                    "reason": _text(o.get("reason"), 512)})
        return out

    def _panels(items):
        out = []
        for o in items[:16] if isinstance(items, (list, tuple)) else ():
            if isinstance(o, dict):
                ylim = o.get("ylim")
                try:
                    lo, hi = _fin(ylim[0]), _fin(ylim[1])
                except (TypeError, IndexError, KeyError):
                    lo = hi = None
                height = _fin(o.get("height_px"))
                out.append({
                    "role": _text(o.get("role"), 32),
                    "tf": _text(o.get("tf"), 32),
                    "ylim": [lo, hi] if lo is not None
                    and hi is not None and hi > lo else [0.0, 1.0],
                    "height_px": height if height is not None
                    and 0 < height <= 100000 else 0.0,
                    "frame_start": _text(o.get("frame_start"), 64),
                    "frame_end": _text(o.get("frame_end"), 64)})
        return out

    record = {
        "chart_id": _text(chart_id),
        "instrument": _text(instrument),
        "playbook": _text(playbook),
        "tf": _text(tf),
        "as_of": _text(as_of),
        "renderer": _text(renderer),
        "provenance": _bounded_json(provenance)
        if isinstance(provenance, dict) else {},
        "objects": _objects(objects),
        "refused": _refused(refused),
        "panels": _panels(panels),
    }
    record["record_sha"] = record_sha(record)
    return record

def record_sha(record: dict) -> str:
    """SHA-256 of the record's canonical JSON (minus the hash)."""
    if not isinstance(record, dict):
        record = {}
    body = {k: v for k, v in record.items() if k != "record_sha"}
    raw = json.dumps(_bounded_json(body), sort_keys=True,
                     separators=(",", ":"),
                     allow_nan=False).encode("utf-8")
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
    start = end = ""
    try:
        if frame is not None and len(frame):
            start = _text(str(frame.index[0]), 64)
            end = _text(str(frame.index[-1]), 64)
    except Exception:
        start = end = ""
    return {
        "role": _text(role, 32), "tf": _text(tf, 32),
        "ylim": [lo, hi],
        "height_px": height if height is not None
        and 0 < height <= 100000 else 0.0,
        "frame_start": start,
        "frame_end": end,
    }


def panels_for_trio(*, frames, lifecycle, context=None,
                    entry_study=None, clocks=None, workspace=None,
                    sub_entry: bool = False) -> list:
    """The trio's three panel records, ylims recomputed with the
    renderer's own functions and the scaffold-measured heights."""
    if clocks is not None:
        mgmt_tf = _text(getattr(clocks, "management_tf", ""), 32) or "H1"
        ctx_tf = _text(getattr(clocks, "context_tf", ""), 32) or "H1"
        entry_tf = _text(getattr(clocks, "entry_tf", ""), 32) or "M15"
    else:
        mgmt_tf = ctx_tf = "H1"
        entry_tf = "M15"
    geo = panel_geometry(sub=False)
    geo_sub = panel_geometry(sub=True) if sub_entry else geo
    panels = []
    frames = {k: v for k, v in frames.items()
              if isinstance(v, pd.DataFrame)} \
        if isinstance(frames, dict) else {}
    mgmt_frame = frames.get(mgmt_tf)
    if lifecycle is not None and mgmt_frame is not None \
            and hasattr(mgmt_frame, "iloc") and len(mgmt_frame) \
            and _sound_bounds(mgmt_frame.iloc[-10000:]) is not None:
        panels.append(panel_record(
            "trade", mgmt_tf,
            _panel_ylim_trade(mgmt_frame, lifecycle),
            geo["height_px"], mgmt_frame))
    ctx_frame = frames.get(ctx_tf)
    if lifecycle is not None and ctx_frame is not None \
            and hasattr(ctx_frame, "iloc") and len(ctx_frame) \
            and _sound_bounds(
                ctx_frame.iloc[-_CONTEXT_VIEW_BARS:]) is not None:
        panels.append(panel_record(
            "context", ctx_tf,
            _panel_ylim_context(ctx_frame, lifecycle, context,
                                workspace),
            geo["height_px"], ctx_frame))
    entry_frame = frames.get(entry_tf)
    if lifecycle is not None and entry_frame is not None \
            and hasattr(entry_frame, "iloc") and len(entry_frame) \
            and _sound_bounds(
                entry_frame.iloc[-_ENTRY_VIEW_BARS:]) is not None:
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
    with _GEOMETRY_LOCK:
        if "blueprint" in _GEOMETRY_CACHE:
            return dict(_GEOMETRY_CACHE["blueprint"])
        from ._mpl import plt as _mpl_plt

        plt = _mpl_plt()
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
        panel_tfs = [_text(getattr(clocks, "management_tf", ""), 32) or "H4",
                     _text(getattr(clocks, "context_tf", ""), 32) or "H1",
                     _text(getattr(clocks, "entry_tf", ""), 32) or "M15"]
    else:
        panel_tfs = ["H4", "H1", "M15"]
    roles = ["trade", "context", "entry"]

    def _win(w, default):
        if isinstance(w, (bool, str, bytes)) \
                or type(w).__name__ == "bool_":
            return default
        try:
            v = int(w)
        except (TypeError, ValueError, OverflowError):
            return default
        return min(v, 10000) if v == w and v > 0 else default

    wins = [_win(window, 120), _win(h4_window, 60),
            _win(entry_window, 60)]
    frames = {k: v for k, v in frames.items()
              if isinstance(v, pd.DataFrame)} \
        if isinstance(frames, dict) else {}
    show_zone = [False, True, False]
    geo = panel_geometry_blueprint()
    panels = []
    for i, (role, tf, win, sz) in enumerate(
            zip(roles, panel_tfs, wins, show_zone)):
        frame = frames.get(tf)
        if frame is None or not hasattr(frame, "iloc") \
                or len(frame) == 0:
            continue
        view = frame.iloc[-win:]
        if _sound_bounds(view) is None:
            continue  # unavailable panel, not a fabricated axis
        qm_extra = []
        if i == 2 and isinstance(qm_pattern, dict):
            qm_extra = [v for v in (_price(qm_pattern.get(k))
                                    for k in ("head", "neckline",
                                              "level"))
                        if v is not None and v > 0]
        ylim = _mt5_panel_ylim(
            view, entry=_price(entry), stop=_price(stop),
            broker_stop=_price(broker_stop),
            targets=[v for v in (_price(t) for t in
                                 (targets[:1000] if isinstance(
                                     targets, (list, tuple))
                                  else ()))
                     if v is not None],
            fill_price=_price(fill_price),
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
        if not isinstance(objects, list) or not objects \
                or len(objects) > 2000:
            raise ValueError("record carries no objects")
        if not isinstance(panel_list, list) or not panel_list \
                or len(panel_list) > 16:
            raise ValueError("record carries no panels")
        if not isinstance(frames, dict):
            frames = {}
        _sha = record.get("record_sha")
        if not isinstance(_sha, str) or _sha != record_sha(record):
            # A missing hash is tampering too: deleting the
            # field must not skip the integrity check.
            defect("record-sha",
                   "record_sha is missing or does not match the "
                   "record body — the record was tampered with "
                   "after hashing")
        if refused is None:
            refused = []
        if not isinstance(refused, list) or len(refused) > 2000:
            raise ValueError(
                "record refused list is corrupt")
        panels = {}
        for panel in panel_list:
            if not isinstance(panel, dict) \
                    or panel.get("role") not in (
                        "trade", "context", "entry") \
                    or not _text(panel.get("tf"), 32):
                raise ValueError("record panel is corrupt")
            if panel["role"] in panels:
                defect("duplicate-panel",
                       f"panel {panel['role']} is described twice")
                continue
            ylim = panel.get("ylim")
            try:
                lo, hi = _fin(ylim[0]), _fin(ylim[1])
            except (TypeError, IndexError, KeyError):
                lo = hi = None
            height = _fin(panel.get("height_px"))
            if lo is None or hi is None or hi <= lo or hi <= 0 \
                    or lo < -0.5 * hi or hi > 1e12 \
                    or height is None or not 0 < height <= 100000:
                raise ValueError(
                    f"panel {panel.get('role')} geometry is corrupt")
            panels[panel["role"]] = panel
        _known_kinds = {
            "trade-level", "entry-zone", "zone-band", "zone-level",
            "fib-level", "ote-band", "qm-head", "qm-neckline",
            "qm-level", "marker", "pool", "htf-level",
            "swing-marker", "structure-event", "session-level",
            "session-range", "expected-path"}
        _known_roles = {
            "entry", "stop", "fill", "broker-stop",
            "broker-stop-now", "partial", "exit", "2r",
            "entry-ref", "stop-ref", "entry-zone", "zone", "fvg",
            "ob", "support", "resistance", "fib", "ote", "qm-head",
            "qm-neckline", "qm-level", "qm-touch", "formed",
            "first-touch", "bsl", "ssl", "htf", "swing",
            "session-high", "session-low", "session-range",
            "expected-path", "break", "failed_break", "sweep",
            "bos", "choch"}
        _singleton = {
            "entry", "stop", "fill", "broker-stop",
            "broker-stop-now", "exit", "2r", "entry-ref",
            "stop-ref", "entry-zone", "zone", "ote", "qm-head",
            "qm-neckline", "qm-level", "qm-touch", "formed",
            "first-touch", "session-range", "expected-path"}
        _seen_exact = set()
        _seen_single = set()
        _signal_ids = set()
        for o in objects:
            if not isinstance(o, dict):
                raise ValueError(
                    "record object is corrupt")
            kind, role = o.get("kind"), o.get("role")
            _target_role = isinstance(role, str) and (
                (role.startswith("target-")
                 and role[7:].isdigit() and len(role[7:]) <= 6)
                or (role.startswith("target-")
                    and role.endswith("-ref")
                    and role[7:-4].isdigit()
                    and len(role[7:-4]) <= 6))
            if kind not in _known_kinds or not (
                    role in _known_roles or _target_role):
                defect("unknown-object",
                       f"object kind {kind!r} role {role!r} is not "
                       f"a chart object the collector emits",
                       _text(o.get("source_obs_id"), 256))
            if not isinstance(o.get("edge_label"), bool) \
                    or not _text(o.get("tf"), 32) \
                    or not _text(o.get("label"), 512) \
                    or not _text(o.get("ts"), 64):
                defect("corrupt-object",
                       f"object {role!r} carries junk "
                       f"tf/ts/label/edge_label fields",
                       _text(o.get("source_obs_id"), 256))
            price = o.get("price")
            if price is None:
                if kind != "marker":
                    defect("corrupt-price",
                           f"object {role!r} has no price but is "
                           f"not a marker",
                           _text(o.get("source_obs_id"), 256))
            elif _price(price) is None:
                defect("corrupt-price",
                       f"object {role!r} price {price!r} is not a "
                       f"usable positive price",
                       _text(o.get("source_obs_id"), 256))
            # The label must name the price the object sits at:
            # a label claiming 9,999.9 on a 2,000.0 line is a
            # fabricated level however honest the price field is.
            if kind in ("trade-level", "session-level",
                        "zone-level", "htf-level", "pool",
                        "qm-head", "qm-neckline", "qm-level",
                        "session-range", "expected-path") \
                    and _price(price) is not None:
                for _num in re.findall(
                        r"\d{1,3}(?:,\d{3})+\.\d+|\d+\.\d+",
                        _text(o.get("label"), 512)):
                    if abs(float(_num.replace(",", ""))
                           - _price(price)) > 0.06:
                        defect("label-price",
                               f"object {role!r} label "
                               f"{o.get('label')!r} names a price "
                               f"the object does not sit at",
                               _text(o.get("source_obs_id"), 256))
                        break
            # No lookahead: an object timestamped after the
            # record's as_of was drawn from the future.
            try:
                _asof_ts = pd.Timestamp(record.get("as_of"))
                _obj_ts = pd.Timestamp(o.get("ts"))
                if pd.isna(_asof_ts) or pd.isna(_obj_ts):
                    raise ValueError("na ts")
                if _asof_ts.tzinfo is None:
                    _asof_ts = _asof_ts.tz_localize("UTC")
                if _obj_ts.tzinfo is None:
                    _obj_ts = _obj_ts.tz_localize("UTC")
                if _obj_ts > _asof_ts + pd.Timedelta(seconds=300):
                    defect("lookahead",
                           f"object {role!r} ts {o.get('ts')!r} "
                           f"is after the record as_of "
                           f"{record.get('as_of')!r}",
                           _text(o.get("source_obs_id"), 256))
            except (TypeError, ValueError, OverflowError):
                defect("corrupt-object",
                       f"object {role!r} ts/as_of is not a real "
                       f"timestamp",
                       _text(o.get("source_obs_id"), 256))
            _exact = tuple(sorted(
                (str(k), repr(v)[:256]) for k, v in o.items()))
            if _exact in _seen_exact:
                defect("duplicate-object",
                       f"object {role!r} on panel "
                       f"{o.get('panel')!r} is duplicated exactly",
                       _text(o.get("source_obs_id"), 256))
            _seen_exact.add(_exact)
            if role in _singleton or _target_role:
                _key = (o.get("panel"), role)
                if _key in _seen_single:
                    defect("duplicate-object",
                           f"singleton role {role!r} appears twice "
                           f"on panel {o.get('panel')!r}",
                           _text(o.get("source_obs_id"), 256))
                _seen_single.add(_key)
            if o.get("source_kind") == "signal" \
                    and _text(o.get("source_obs_id"), 256):
                _signal_ids.add(o["source_obs_id"])
        if len(_signal_ids) > 1:
            defect("inconsistent-source",
                   "signal-sourced objects name different signals: "
                   + ", ".join(sorted(_signal_ids)[:4]))
        for r in refused:
            if not isinstance(r, dict):
                raise ValueError(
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
            _sk = o.get("source_kind")
            _sid = o.get("source_obs_id")
            _role = o.get("role")
            if _sid:
                if _sk not in ("bar", "signal", "event",
                               "situation") \
                        or not isinstance(_sid, str) \
                        or not _sid.startswith(f"{_sk}:"):
                    defect("unverifiable-source",
                           f"object {_role!r} source kind {_sk!r} "
                           f"does not match source id {_sid!r}",
                           _text(_sid, 256))
                elif _sk == "signal":
                    _parts = _sid.split(":", 2)
                    _asof = _text(record.get("as_of"), 64)
                    if len(_parts) != 3 or not _parts[1] \
                            or not _parts[2] \
                            or (_asof and _parts[2] != _asof):
                        defect("unverifiable-source",
                               f"signal source {_sid!r} does not "
                               f"name this record's as_of",
                               _sid)
                elif _sk == "event":
                    _parts = _sid.split(":", 2)
                    _ep = None
                    if len(_parts) == 3 and _parts[1] in (
                            "fill", "sl", "partial", "exit"):
                        try:
                            _ep = _epoch(float(_parts[2]))
                        except (TypeError, ValueError):
                            _ep = None
                    if _ep is None:
                        defect("unverifiable-source",
                               f"event source {_sid!r} is not a "
                               f"valid event observation id", _sid)
                    elif _text(o.get("ts"), 64) \
                            and o["ts"] != _iso_from_epoch(_ep) \
                            and not _ts_within_ms(o["ts"], _ep):
                        defect("unverifiable-source",
                               f"event-sourced object {_role!r} "
                               f"ts {o['ts']!r} does not match its "
                               f"event source {_sid!r}", _sid)
                elif _sk == "situation" and not _sid[10:]:
                    defect("unverifiable-source",
                           "situation source names no situation",
                           _sid)
                # Trade levels are the signal's own geometry (or
                # its fill/stop/partial/exit events) — a situation
                # or bar cannot attest an entry/stop/target.
                if _role in ("entry", "stop", "2r", "entry-ref",
                             "stop-ref", "broker-stop",
                             "entry-zone") \
                        or (isinstance(_role, str)
                            and _role.startswith("target-")):
                    if _sk != "signal":
                        defect("unverifiable-source",
                               f"trade level {_role!r} is sourced "
                               f"from {_sk!r}, not the signal",
                               _text(_sid, 256))
                elif _role in ("fill", "broker-stop-now",
                               "partial", "exit") \
                        and _sk not in ("signal", "event"):
                    defect("unverifiable-source",
                           f"trade level {_role!r} is sourced "
                           f"from {_sk!r}, not the signal or "
                           f"its event", _text(_sid, 256))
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
                    try:
                        _ots = pd.Timestamp(o.get("ts"))
                        if _ots.tzinfo is None:
                            _ots = _ots.tz_localize("UTC")
                        _sts = ts if ts.tzinfo is not None \
                            else ts.tz_localize("UTC")
                        if _ots != _sts:
                            defect("unverifiable-source",
                                   f"bar-sourced object "
                                   f"{o.get('role', '?')} ts "
                                   f"{o.get('ts')!r} does not "
                                   f"match its source bar "
                                   f"{ts.isoformat()}",
                                   o.get("source_obs_id", ""))
                    except (TypeError, ValueError,
                            OverflowError):
                        _ots = None  # corrupt ts defected above
                    frame = frames.get(tf)
                    if frame is None or not hasattr(frame, "index") \
                            or len(frame) == 0:
                        defect("unverifiable-source",
                               f"bar-sourced object "
                               f"{o.get('role', '?')} names TF {tf} "
                               f"but no {tf} frame was supplied",
                               o.get("source_obs_id", ""))
                    else:
                        try:
                            _idx = frame.index
                            _lo_ts, _hi_ts = _idx.min(), _idx.max()
                            _exact = ts in _idx
                        except Exception:
                            _exact = False
                            _lo_ts = _hi_ts = None
                        if not _exact:
                            if _lo_ts is not None and not (
                                    _lo_ts <= ts <= _hi_ts):
                                defect("stale-level",
                                       f"{o.get('kind', '?')} "
                                       f"{o.get('role', '?')} at "
                                       f"{o.get('price', '?')}: source bar "
                                       f"{ts.isoformat()} is outside the "
                                       f"{tf} owned frame "
                                       f"{_lo_ts} .. {_hi_ts}",
                                       o.get("source_obs_id", ""))
                            else:
                                defect("unverifiable-source",
                                       f"bar-sourced object "
                                       f"{o.get('role', '?')} names "
                                       f"{ts.isoformat()}, which is "
                                       f"not a bar in the {tf} frame",
                                       o.get("source_obs_id", ""))
            price = _price(o.get("price"))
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
                       and o.get("edge_label") is True
                       and _price(o.get("price")) is not None
                       and i not in off_screen]
            if len(members) < 2:
                continue
            orig = [((_price(o["price"]) - lo) / span) * height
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
                    f"'{_text(o.get('label'), 512).strip() or o.get('role', '?')}'"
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
                           f"'{_text(oa.get('label'), 512).strip() or oa.get('role', '?')}'"
                           f" and "
                           f"'{_text(ob.get('label'), 512).strip() or ob.get('role', '?')}'"
                           f" sit {adj[b] - adj[a]:.1f}px apart "
                           f"after de-collision — under the "
                           f"{MIN_LABEL_GAP_PX:.0f}px minimum")
                    break
        # ---- signal mismatch (one tick)
        if not isinstance(signal, dict) or not signal:
            # No signal to check against is not a pass: the
            # trade levels would be unattested fabrications.
            defect("signal-mismatch",
                   "no signal supplied — trade levels cannot be "
                   "checked against the signal they claim")
        if isinstance(signal, dict) and signal:
            tol = SIGNAL_MISMATCH_TOL + 1e-9
            by_role = {}
            for o in objects:
                if o.get("panel") == "trade":
                    by_role.setdefault(o.get("role"), o)

            def _sig_price(key, *aliases):
                for k in (key,) + aliases:
                    if k in signal and signal[k] is not None:
                        v = _price(signal[k])
                        if v is None:
                            defect("signal-mismatch",
                                   f"{key}: signal value "
                                   f"{signal[k]!r} is not a usable "
                                   f"price — the chart cannot be "
                                   f"checked against it")
                        return v
                return None

            entry = _sig_price("entry")
            stop = _sig_price("stop")
            fill_sig = _sig_price("fill_price", "fill")
            broker_sig = _sig_price("broker_stop")
            if "direction" in signal \
                    and signal["direction"] is not None:
                direction = _direction(signal["direction"])
                if direction == 0:
                    defect("signal-mismatch",
                           f"direction: signal value "
                           f"{signal['direction']!r} is not an "
                           f"exact +/-1 direction")
            elif entry is not None and stop is not None \
                    and entry != stop:
                direction = 1 if entry > stop else -1
            else:
                direction = 0
            if entry is not None and stop is not None \
                    and direction in (1, -1) \
                    and (stop - entry) * direction >= 0:
                defect("signal-mismatch",
                       f"stop {stop:.2f} is not on the loss side "
                       f"of entry {entry:.2f} for direction "
                       f"{direction:+d}")
            _targets_raw = signal.get("targets")
            targets = []
            if _targets_raw is not None:
                if not isinstance(_targets_raw, (list, tuple)) \
                        or len(_targets_raw) > 10000:
                    defect("signal-mismatch",
                           "targets: signal targets are not a "
                           "bounded list of prices")
                else:
                    for _t in _targets_raw:
                        _v = _price(_t)
                        if _v is None:
                            defect("signal-mismatch",
                                   f"targets: signal target "
                                   f"{_t!r} is not a usable price")
                        else:
                            targets.append(_v)
            shown, _total = chart_targets(
                targets, entry=entry, direction=direction)
            shown_ranks = {rank: t for rank, t in shown}

            def _check(role, expected, what):
                o = by_role.get(role)
                if expected is None:
                    return o
                if o is None:
                    defect("signal-mismatch",
                           f"{what}: chart shows no such level, "
                           f"signal says {expected:.2f}")
                elif _price(o.get("price")) is None or abs(
                        _price(o["price"]) - expected) > tol:
                    defect("signal-mismatch",
                           f"{what}: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{expected:.2f}")
                return o

            if entry is not None:
                e = by_role.get("entry")
                f = by_role.get("fill")
                if e is not None:
                    if _price(e.get("price")) is None or abs(
                            _price(e["price"]) - entry) > tol:
                        defect("signal-mismatch",
                               f"entry: chart shows "
                               f"{e.get('price')!r}, signal "
                               f"says {entry:.2f}")
                elif f is None:
                    defect("signal-mismatch",
                           "entry: chart shows no entry and no "
                           "fill, signal says "
                           f"{entry:.2f}")
            if stop is not None:
                _check("stop", stop, "stop")
            for rank, t in shown:
                _check(f"target-{rank}", t, f"target-{rank}")
            # Extra / wrong-side / ladder-capped-out targets and
            # refs on any panel are fabricated planned levels.
            for o in objects:
                role = o.get("role")
                if not isinstance(role, str) \
                        or not role.startswith("target-"):
                    continue
                core = role[7:-4] if role.endswith("-ref") \
                    else role[7:]
                if not core.isdigit() \
                        or int(core) not in shown_ranks:
                    defect("signal-mismatch",
                           f"{role}: chart shows a planned target "
                           f"the signal ladder does not show "
                           f"(wrong side, beyond the ladder cap, "
                           f"or not in the signal)",
                           _text(o.get("source_obs_id"), 256))
                elif _price(o.get("price")) is None or abs(
                        _price(o["price"])
                        - shown_ranks[int(core)]) > tol:
                    defect("signal-mismatch",
                           f"{role}: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{shown_ranks[int(core)]:.2f}",
                           _text(o.get("source_obs_id"), 256))
            # Entry/stop refs on other panels match too.
            for o in objects:
                if o.get("role") == "entry-ref" \
                        and entry is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - entry) > tol):
                    defect("signal-mismatch",
                           f"entry-ref: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{entry:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") == "stop-ref" \
                        and stop is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - stop) > tol):
                    defect("signal-mismatch",
                           f"stop-ref: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{stop:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") == "fill" \
                        and fill_sig is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - fill_sig) > tol):
                    defect("signal-mismatch",
                           f"fill: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{fill_sig:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") in ("broker-stop",
                                     "broker-stop-now") \
                        and broker_sig is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - broker_sig)
                            > tol):
                    defect("signal-mismatch",
                           f"broker-stop: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{broker_sig:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") == "2r":
                    if entry is None or stop is None \
                            or direction not in (1, -1):
                        defect("signal-mismatch",
                               "2r: chart shows a 2R level with "
                               "no exact direction/entry/stop to "
                               "derive it from",
                               _text(o.get("source_obs_id"), 256))
                    else:
                        _2r = entry + direction * 2.0 * abs(
                            entry - stop)
                        if _price(o.get("price")) is None or abs(
                                _price(o["price"]) - _2r) > tol:
                            defect("signal-mismatch",
                                   f"2r: chart shows "
                                   f"{o.get('price')!r}, derived "
                                   f"2R is {_2r:.2f}",
                                   _text(o.get("source_obs_id"),
                                         256))
    except Exception as exc:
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
    _sha = record.get("record_sha")
    stamps = {
        "Chart-Record": _sha if isinstance(_sha, str)
        and re.fullmatch(r"[0-9a-f]{64}", _sha) else "",
        "Chart-Commit": _text(prov.get("commit"), 128),
        "Chart-Run": _text(prov.get("run_id"), 128),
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

    if not isinstance(a, (bytes, bytearray)) \
            or not isinstance(b, (bytes, bytearray)) \
            or not a or not b \
            or len(a) > 64_000_000 or len(b) > 64_000_000:
        raise ValueError("not a readable PNG: junk or oversize input")
    for _png in (a, b):
        # Dimensions from the IHDR header BEFORE decoding: a
        # small compressed PNG can expand to gigapixels, and
        # the post-decode size check runs too late to bound it.
        if len(_png) < 33 or _png[:8] != b"\x89PNG\r\n\x1a\n" \
                or _png[12:16] != b"IHDR":
            raise ValueError("not a readable PNG: bad signature")
        _w = int.from_bytes(_png[16:20], "big")
        _h = int.from_bytes(_png[20:24], "big")
        if _w == 0 or _h == 0 or _w * _h > 40_000_000:
            raise ValueError(
                f"PNG dimensions are not usable: {_w}x{_h}")
    try:
        arr_a = mpimg.imread(io.BytesIO(a))
        arr_b = mpimg.imread(io.BytesIO(b))
    except Exception as exc:
        raise ValueError(f"not a readable PNG: {exc}") from exc
    if arr_a.shape != arr_b.shape:
        raise ValueError(
            f"PNG shape mismatch: {arr_a.shape} vs {arr_b.shape}")
    if arr_a.ndim not in (2, 3) or arr_a.size == 0 \
            or arr_a.size > 100_000_000:
        raise ValueError(f"PNG shape is not usable: {arr_a.shape}")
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
