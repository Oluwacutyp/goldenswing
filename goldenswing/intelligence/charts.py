"""Canonical chart specs, renderer, and deterministic visual QA
(blueprint §7.3, §7.4).

A chart spec is built from the SAME canonical analysis objects the
reader produced — the renderer never invents a fact.  Every overlay
is an exact object in DATA coordinates (time and price), never a
screen-pixel guess.  The thesis annotation says what formed, what
triggered, what confirms, and what invalidates.

The renderer is TradingView Lightweight Charts (vendored
``static/lightweight-charts.standalone.production.js``, v5.0.8,
Apache 2.0) — dark professional theme, real candlesticks, a volume
pane, price-axis labels that never collide, swing markers with a
legend, session boundaries, and a synchronized crosshair.  No
matplotlib: charts are JS canvas, per the owner's standing order.
The output is a self-contained HTML bundle the owner opens in a
browser — no build step, no CDN.

Visual QA (§7.4) is DETERMINISTIC: it checks that every annotation
matches the exact event time/price (no lookahead, no misaligned
overlay) against the canonical bar data.  A vision model is NOT the
judge and never replaces these checks.
"""
from __future__ import annotations

import datetime as _dt
import html as _html
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..charts.safe_json import dumps_for_html
from .data import (
    TF_MINUTES,
    closed_bars,
    exact_int,
    finite_number,
    sound_bars,
    to_utc,
    valid_tf,
)
from .timeframe import TimeframeState

OVERLAY_KINDS = ("swing_high", "swing_low", "level", "entry", "stop",
                 "target", "touch", "annotation", "zone")

# TradingView dark theme.
THEME = {
    "background": "#131722",
    "grid": "rgba(42, 46, 57, 0.6)",
    "grid_border": "#2a2e39",
    "text": "#d1d4dc",
    "up": "#26a69a",
    "down": "#ef5350",
    "level": "#787b86",
    "swing_high": "#ab47bc",
    "swing_low": "#2962ff",
    "entry": "#2962ff",
    "stop": "#ef5350",
    "target": "#26a69a",
    "zone_fill": "rgba(38, 166, 154, 0.18)",
    "zone_line": "#26a69a",
    "session": "#787b86",
    "crosshair": "#758696",
}

LIB_FILENAME = "lightweight-charts.standalone.production.js"
LIB_VERSION = "5.0.8"


def library_path() -> Path:
    """The vendored Lightweight Charts library (offline, no CDN)."""
    return Path(__file__).resolve().parent / "static" / LIB_FILENAME


def copy_library(out_dir: Path) -> Path:
    """Copy the vendored library next to the HTML bundle."""
    if not isinstance(out_dir, (str, Path)) or not str(out_dir):
        raise ValueError(f"out_dir must be a path: {out_dir!r}")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / LIB_FILENAME
    if not dest.exists():
        shutil.copyfile(library_path(), dest)
    return dest


def _aware_ts(v):
    """Aware timestamp or None (naive/numeric/junk is absent)."""
    if not isinstance(v, _dt.datetime) or v.tzinfo is None:
        return None
    try:
        return to_utc(v)
    except ValueError:
        return None


def _clean_overlay(o, as_of=None):
    """A validated Overlay built from ``o``'s fields, or None.
    Forged kind/price-True/future-ts/inverted-zone overlays are
    absent, never drawn."""
    kind = getattr(o, "kind", None)
    if kind not in OVERLAY_KINDS:
        return None
    ts = _aware_ts(getattr(o, "timestamp", None))
    price = finite_number(getattr(o, "price", None))
    label, source = getattr(o, "label", None), getattr(o, "source", None)
    if ts is None or price is None or price <= 0 \
            or not isinstance(label, str) or not label \
            or not isinstance(source, str) or not source:
        return None
    if as_of is not None and ts > as_of:
        return None
    price_end = getattr(o, "price_end", None)
    if kind == "zone":
        price_end = finite_number(price_end)
        if price_end is None or price_end <= price:
            return None
    elif price_end is not None:
        return None
    return Overlay(kind=kind, timestamp=ts, price=price, label=label,
                   source=source, price_end=price_end)


def _candle_error(c, timeframe, as_of):
    """Why candle ``c`` is not a sound closed bar, or None."""
    if not isinstance(c, dict):
        return "candle is not an object"
    ts_raw = c.get("ts")
    if isinstance(ts_raw, str):
        try:
            ts = pd.Timestamp(ts_raw)
        except Exception:  # noqa: BLE001 - named failure below
            return f"candle ts {ts_raw!r} unparseable"
        if pd.isna(ts) or ts.tzinfo is None:
            return f"candle ts {ts_raw!r} is naive/NaT"
        ts = ts.tz_convert("UTC")
    else:
        ts = _aware_ts(ts_raw)
        if ts is None:
            return f"candle ts {ts_raw!r} is not an aware timestamp"
    if valid_tf(timeframe) and as_of is not None and (
            ts + pd.Timedelta(minutes=TF_MINUTES[timeframe]) > as_of):
        return f"candle {ts} not closed by as_of (lookahead)"
    vals = {}
    for name in ("open", "high", "low", "close"):
        v = finite_number(c.get(name))
        if v is None or v <= 0:
            return f"candle {name} {c.get(name)!r} not finite positive"
        vals[name] = v
    if vals["high"] < vals["low"] or not (
            vals["low"] <= vals["open"] <= vals["high"]) or not (
            vals["low"] <= vals["close"] <= vals["high"]):
        return "candle geometry impossible"
    if "volume" in c:
        v = finite_number(c.get("volume"))
        if v is None or v < 0:
            return "candle volume not finite non-negative"
    return None


@dataclass
class Overlay:
    """One annotation in data coordinates (exact bar time + price).

    ``price_end`` is set only for a ``zone`` overlay (the band's
    other bound); every other kind is a single price."""
    kind: str
    timestamp: pd.Timestamp
    price: float
    label: str
    source: str          # the analysis object that produced it
    price_end: float | None = None

    def __post_init__(self):
        if self.kind not in OVERLAY_KINDS:
            raise ValueError(f"unknown overlay kind {self.kind!r}")
        ts = _aware_ts(self.timestamp)
        if ts is None:
            raise ValueError("overlay timestamp must be aware")
        self.timestamp = ts
        price = finite_number(self.price)
        if price is None or price <= 0:
            raise ValueError("overlay price must be finite positive")
        self.price = price
        if not isinstance(self.label, str) or not self.label \
                or not isinstance(self.source, str) or not self.source:
            raise ValueError("overlay label/source must be text")
        if self.kind == "zone":
            end = finite_number(self.price_end)
            if end is None or end <= price:
                raise ValueError("zone bounds must be ordered finite")
            self.price_end = end
        elif self.price_end is not None:
            raise ValueError("only a zone overlay carries price_end")

    def as_dict(self) -> dict:
        clean = _clean_overlay(self)
        if clean is None:
            raise ValueError("overlay fields are forged/invalid")
        return {
            "kind": clean.kind,
            "timestamp": clean.timestamp.isoformat(),
            "price": clean.price,
            "price_end": clean.price_end,
            "label": clean.label,
            "source": clean.source,
        }


@dataclass
class ChartSpec:
    """One timeframe's chart: candles + overlays + provenance."""
    timeframe: str
    as_of: pd.Timestamp
    candles: list = field(default_factory=list)  # [{ts,open,high,low,close,volume}]
    overlays: list = field(default_factory=list)  # [Overlay]
    title: str = ""
    provenance: str = ""
    image_path: str | None = None  # rendered file (now an .html page)

    def __post_init__(self):
        if not valid_tf(self.timeframe):
            raise ValueError(f"unknown timeframe {self.timeframe!r}")
        self.as_of = to_utc(self.as_of)
        if not isinstance(self.candles, list) \
                or not isinstance(self.overlays, list):
            raise ValueError("spec candles/overlays must be lists")  # noqa: TRY004 - named refusal, not TypeError
        seen = set()
        for c in self.candles:
            err = _candle_error(c, self.timeframe, self.as_of)
            if err:
                raise ValueError(f"spec candle invalid: {err}")
            ts = pd.Timestamp(c["ts"]).tz_convert("UTC")
            if ts in seen:
                raise ValueError(f"spec duplicate candle ts {ts}")
            seen.add(ts)
        cleaned = []
        for o in self.overlays:
            clean = _clean_overlay(o, self.as_of)
            if clean is None:
                raise ValueError("spec overlay invalid/forged")
            cleaned.append(clean)
        self.overlays = cleaned
        if not isinstance(self.title, str) \
                or not isinstance(self.provenance, str):
            raise ValueError("spec title/provenance must be text")  # noqa: TRY004 - named refusal, not TypeError
        if self.image_path is not None \
                and not isinstance(self.image_path, str):
            raise ValueError("spec image_path must be text or None")

    def as_dict(self) -> dict:
        # Re-validate (mutation past construction is forgery).
        ChartSpec(timeframe=self.timeframe, as_of=self.as_of,
                  candles=self.candles, overlays=self.overlays,
                  title=self.title, provenance=self.provenance,
                  image_path=self.image_path)
        return {
            "timeframe": self.timeframe,
            "as_of": to_utc(self.as_of).isoformat(),
            "candles": [dict(c) for c in self.candles],
            "overlays": [o.as_dict() for o in self.overlays],
            "title": self.title,
            "provenance": self.provenance,
            "image_path": self.image_path,
        }


def build_chart_spec(symbol: str, timeframe: str, as_of: pd.Timestamp,
                     frame: pd.DataFrame, state: TimeframeState,
                     overlays: list[Overlay] | None = None,
                     n_candles: int = 60) -> ChartSpec:
    """Build a chart spec from the canonical frame + snapshot.
    Overlays default to the timeframe's own swings and levels
    (exact bar time + price, sourced from the reader).

    Unknown timeframe is an error, never an unfiltered frame
    (W1/m5 used to include future candles); forged overlays /
    swings are absent; a missing state is a named error."""
    as_of = to_utc(as_of)
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError(f"symbol must be non-empty text: {symbol!r}")
    if not valid_tf(timeframe):
        raise ValueError(f"unknown timeframe {timeframe!r}")
    if not isinstance(state, TimeframeState):
        raise ValueError("chart spec needs a TimeframeState state")  # noqa: TRY004 - named refusal, not TypeError
    if state.timeframe != timeframe:
        raise ValueError(
            f"state timeframe {state.timeframe!r} != chart "
            f"timeframe {timeframe!r}")
    n = exact_int(n_candles, 1, 10000)
    if n is None:
        n = 60
    if overlays is not None and not isinstance(overlays, (list, tuple)):
        raise ValueError("overlays must be a list")
    frame = closed_bars(frame, timeframe, as_of)
    view = frame.tail(n)
    candles = [{
        "ts": idx.isoformat(), "open": float(r["open"]),
        "high": float(r["high"]), "low": float(r["low"]),
        "close": float(r["close"]),
        "volume": float(r["volume"]) if "volume" in r else 0.0,
    } for idx, r in view.iterrows()]
    ovs: list[Overlay] = []
    swings = state.swings if isinstance(
        state.swings, (list, tuple)) else []
    for sw in swings:
        if not isinstance(sw, dict) or sw.get("kind") not in (
                "high", "low"):
            continue
        price = finite_number(sw.get("price"))
        if price is None or price <= 0:
            continue
        kind = "swing_high" if sw["kind"] == "high" else "swing_low"
        clean = _clean_overlay(Overlay(
            kind=kind, timestamp=sw.get("ts"), price=price,
            label=f"{timeframe} swing {sw['kind']} {price:.2f}",
            source=f"{timeframe} reader pivot-window 3"), as_of) \
            if _aware_ts(sw.get("ts")) is not None else None
        if clean is not None:
            ovs.append(clean)
    levels = state.levels if isinstance(
        state.levels, (list, tuple)) else []
    for lv in list(levels)[:4]:
        if not isinstance(lv, dict) or lv.get("kind") not in (
                "support", "resistance"):
            continue
        price = finite_number(lv.get("price"))
        if price is None or price <= 0 \
                or _aware_ts(lv.get("ts")) is None:
            continue
        clean = _clean_overlay(Overlay(
            kind="level", timestamp=lv["ts"], price=price,
            label=f"{timeframe} {lv['kind']} {price:.2f}",
            source=f"{timeframe} reader swing levels"), as_of)
        if clean is not None:
            ovs.append(clean)
    for o in overlays or []:
        clean = _clean_overlay(o, as_of)
        if clean is not None:
            ovs.append(clean)
    structure = state.structure if isinstance(
        state.structure, str) else "unclear"
    regime = state.regime if isinstance(state.regime, str) else "unclear"
    title = (f"{symbol} {timeframe} — {structure}/{regime} "
             f"as of {as_of}")
    provenance = state.provenance if isinstance(
        state.provenance, str) else ""
    return ChartSpec(
        timeframe=timeframe, as_of=as_of, candles=candles, overlays=ovs,
        title=title, provenance=provenance)


# --- Session boundaries -------------------------------------------------
# Gold sessions (UTC): Asia opens 00:00, London 07:00, New York 12:00.
# A session-open bar is marked only on intraday charts, where the
# boundary is sparse enough to read; on H1/H4 a bar spans sessions,
# so the session is named in the header instead.
SESSION_OPENS = ((0, "ASIA"), (7, "LDN"), (12, "NY"))
SESSION_TFS = ("M30", "M15", "M5", "M3", "M1")


def _esc(v) -> str:
    """Escape any interpolated value for HTML text/attribute."""
    return _html.escape("" if v is None else str(v), quote=True)


def _fmt(v) -> str:
    f = finite_number(v)
    return f"{f:.2f}" if f is not None else "n/a"


def session_markers(spec: ChartSpec) -> list[dict]:
    """Session-open markers for an intraday chart (bar time + label)."""
    if getattr(spec, "timeframe", None) not in SESSION_TFS:
        return []
    candles = spec.candles if isinstance(
        getattr(spec, "candles", None), list) else []
    out = []
    for c in candles:
        if not isinstance(c, dict):
            continue
        try:
            ts = pd.Timestamp(c.get("ts"))
        except Exception:  # noqa: BLE001,S112 - junk candle, no marker
            continue
        if pd.isna(ts) or ts.tzinfo is None:
            continue
        ts = ts.tz_convert("UTC")
        for hour, label in SESSION_OPENS:
            if ts.hour == hour and ts.minute == 0:
                out.append({"time": int(ts.timestamp()), "label": label})
    return out


def session_at(as_of: pd.Timestamp) -> str:
    """Which session the decision instant falls in (UTC)."""
    h = to_utc(as_of).hour
    if 0 <= h < 7:
        return "Asia session"
    if 7 <= h < 12:
        return "London session"
    if 12 <= h < 21:
        return "New York session"
    return "after New York close"


# --- Lightweight Charts rendering ---------------------------------------
# The chart data is embedded as JSON; the renderer is plain JS that
# reads it.  Nothing in the page invents a fact: candles, overlays,
# and session markers all come from the spec.

_CHART_JS = r"""
function fmtUTC(t) {
  var d = (typeof t === 'number') ? new Date(t * 1000) : new Date(t.year, t.month - 1, t.day);
  var p = function (n) { return String(n).padStart(2, '0'); };
  return p(d.getUTCMonth() + 1) + '-' + p(d.getUTCDate()) + ' ' + p(d.getUTCHours()) + ':' + p(d.getUTCMinutes());
}

// Shaded price band (the setup zone on wide charts).  A custom
// series primitive: Lightweight Charts has no built-in band, so the
// band is drawn from the series' own price-to-coordinate mapping.
class ZoneBand {
  constructor(top, bottom, color) { this._top = top; this._bottom = bottom; this._color = color; }
  attached(params) { this._series = params.series; }
  detached() {}
  updateAllViews() {}
  updateNewViews() {}
  hitTest() { return null; }
  paneViews() { return [this]; }
  priceAxisViews() { return []; }
  timeAxisViews() { return []; }
  renderer() {
    var self = this;
    return {
      draw: function (target) {
        target.useMediaCoordinateSpace(function (params) {
          var top = self._series.priceToCoordinate(self._top);
          var bottom = self._series.priceToCoordinate(self._bottom);
          if (top === null || bottom === null) return;
          var ctx = params.context;
          ctx.save();
          ctx.fillStyle = self._color;
          ctx.fillRect(0, Math.min(top, bottom), params.mediaSize.width, Math.abs(bottom - top));
          ctx.restore();
        });
      }
    };
  }
}

function buildChart(el, data) {
  var LW = window.LightweightCharts;
  var hasVolume = data.candles.some(function (c) { return c.volume > 0; });
  var chart = LW.createChart(el, {
    width: el.clientWidth,
    height: 420,
    layout: {
      background: { type: LW.ColorType.Solid, color: '#131722' },
      textColor: '#d1d4dc',
      fontSize: 12,
      fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
    },
    grid: { vertLines: { color: 'rgba(42, 46, 57, 0.6)' }, horzLines: { color: 'rgba(42, 46, 57, 0.6)' } },
    crosshair: {
      mode: LW.CrosshairMode.Normal,
      vertLine: { color: '#758696', labelBackgroundColor: '#5d6b7a' },
      horzLine: { color: '#758696', labelBackgroundColor: '#5d6b7a' }
    },
    rightPriceScale: { borderColor: '#2a2e39' },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#2a2e39', rightOffset: 4, barSpacing: 9 },
    localization: { locale: 'en-US', timeFormatter: fmtUTC }
  });

  var candles = chart.addSeries(LW.CandlestickSeries, {
    upColor: '#26a69a', downColor: '#ef5350',
    borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350',
    priceFormat: { type: 'price', precision: 2, minMove: 0.01 }
  });
  candles.setData(data.candles.map(function (c) {
    return { time: c.time, open: c.open, high: c.high, low: c.low, close: c.close };
  }));
  candles.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: hasVolume ? 0.22 : 0.05 } });

  if (hasVolume) {
    var vol = chart.addSeries(LW.HistogramSeries, {
      priceFormat: { type: 'volume' }, priceScaleId: 'volume'
    });
    vol.setData(data.candles.map(function (c) {
      return { time: c.time, value: c.volume, color: c.close >= c.open ? 'rgba(38,166,154,0.5)' : 'rgba(239,83,80,0.5)' };
    }));
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  }

  // Price lines: setup levels get axis labels (they are the thesis);
  // reader S/R levels are lines only, so labels can never collide.
  var LINE_COLOR = { entry: '#2962ff', stop: '#ef5350', target: '#26a69a' };
  var LINE_LABEL = { entry: 'ENTRY', stop: 'STOP', target: 'TARGET' };
  data.overlays.forEach(function (ov) {
    if (ov.kind === 'entry' || ov.kind === 'stop' || ov.kind === 'target') {
      candles.createPriceLine({
        price: ov.price, color: LINE_COLOR[ov.kind], lineWidth: 1,
        lineStyle: ov.kind === 'entry' ? LW.LineStyle.Dashed : LW.LineStyle.Solid,
        axisLabelVisible: true, title: LINE_LABEL[ov.kind] + ' ' + ov.price.toFixed(2)
      });
    } else if (ov.kind === 'level') {
      candles.createPriceLine({
        price: ov.price, color: '#787b86', lineWidth: 1,
        lineStyle: LW.LineStyle.Dotted, axisLabelVisible: false
      });
    } else if (ov.kind === 'zone') {
      // The zone's label lives in the legend ("shaded band = M5 setup
      // zone 4320.64-4330.40"): giving the top boundary an axis label
      // too would collide with the last-price label, which sits a
      // point away on wide charts.  The band + boundary lines + legend
      // carry the zone; the axis stays clean.
      candles.createPriceLine({
        price: ov.price_end, color: '#26a69a', lineWidth: 1,
        lineStyle: LW.LineStyle.Dashed, axisLabelVisible: false
      });
      candles.createPriceLine({
        price: ov.price, color: '#26a69a', lineWidth: 1,
        lineStyle: LW.LineStyle.Dashed, axisLabelVisible: false
      });
      candles.attachPrimitive(new ZoneBand(ov.price_end, ov.price, 'rgba(38, 166, 154, 0.18)'));
    }
  });

  // Markers: swing highs/lows above/below the bar, the QM touch
  // (circle only, no text — its text would collide with the ENTRY
  // line's title at the same price), and session opens.  Text is
  // short; the legend explains them.
  var markers = [];
  data.overlays.forEach(function (ov) {
    if (ov.kind === 'swing_high') markers.push({ time: ov.time, position: 'aboveBar', color: '#ab47bc', shape: 'arrowDown', text: 'SH' });
    else if (ov.kind === 'swing_low') markers.push({ time: ov.time, position: 'belowBar', color: '#2962ff', shape: 'arrowUp', text: 'SL' });
    else if (ov.kind === 'touch') markers.push({ time: ov.time, position: 'inBar', color: '#26a69a', shape: 'circle', text: '' });
  });
  data.sessions.forEach(function (s) {
    markers.push({ time: s.time, position: 'inBar', color: '#787b86', shape: 'circle', text: s.label });
  });
  markers.sort(function (a, b) { return a.time - b.time; });
  // v5 moved markers to a plugin: createSeriesMarkers, not
  // series.setMarkers (removed in v5).
  if (markers.length) LW.createSeriesMarkers(candles, markers);

  chart.timeScale().fitContent();
  return { chart: chart, series: candles };
}
"""

_CSS = """
body { margin: 0; background: #131722; color: #d1d4dc;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
.page { max-width: 1100px; margin: 0 auto; padding: 16px; }
h1 { font-size: 20px; margin: 4px 0 2px; color: #fff; }
h2 { font-size: 16px; margin: 22px 0 4px; color: #fff; }
.sub { color: #787b86; font-size: 13px; margin: 0 0 12px; }
.meta { font-size: 13px; line-height: 1.55; background: #1e222d;
  border: 1px solid #2a2e39; border-radius: 6px; padding: 12px 14px; margin: 10px 0; }
.meta b { color: #fff; }
.chart-head { font-size: 14px; margin: 0 0 4px; }
.chart-head b { color: #fff; }
.chart-head .dim { color: #787b86; font-size: 12px; }
.legend { font-size: 12px; color: #9aa0af; margin: 4px 0 10px; line-height: 1.5; }
.legend .sw-h { color: #ab47bc; } .legend .sw-l { color: #2962ff; }
.legend .ent { color: #2962ff; } .legend .stp { color: #ef5350; }
.legend .tgt { color: #26a69a; } .legend .lvl { color: #787b86; }
.chart { width: 100%; height: 420px; border: 1px solid #2a2e39; border-radius: 6px; }
.note { font-size: 12px; color: #787b86; margin: 6px 0 0; }
"""


def _chart_data(spec: ChartSpec, symbol: str) -> dict:
    """The chart's data as JSON-able objects (candles, overlays,
    session markers, header facts) — all from the spec.  A forged
    spec is a named ValueError, never a KeyError crash or a
    silently drawn junk candle."""
    if not isinstance(spec, ChartSpec):
        raise ValueError("chart data needs a ChartSpec")  # noqa: TRY004 - named refusal, not TypeError
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError(f"symbol must be non-empty text: {symbol!r}")
    ChartSpec(timeframe=spec.timeframe, as_of=spec.as_of,
              candles=spec.candles, overlays=spec.overlays,
              title=spec.title, provenance=spec.provenance,
              image_path=spec.image_path)
    has_volume = any(finite_number(c.get("volume")) not in (None, 0.0)
                     for c in spec.candles)
    return {
        "symbol": symbol,
        "timeframe": spec.timeframe,
        "title": spec.title,
        "as_of": to_utc(spec.as_of).isoformat(),
        "session": session_at(spec.as_of),
        "has_volume": has_volume,
        "candles": [{
            "time": int(pd.Timestamp(c["ts"]).timestamp()),
            "open": finite_number(c["open"]),
            "high": finite_number(c["high"]),
            "low": finite_number(c["low"]),
            "close": finite_number(c["close"]),
            "volume": finite_number(c.get("volume")) or 0.0,
        } for c in spec.candles],
        "overlays": [{
            "kind": ov.kind,
            "time": int(_aware_ts(ov.timestamp).timestamp()),
            "price": finite_number(ov.price),
            "price_end": finite_number(ov.price_end),
            "label": ov.label, "source": ov.source,
        } for ov in spec.overlays],
        "sessions": session_markers(spec),
    }


def _legend_html(spec: ChartSpec, data: dict) -> str:
    """One legend line naming only what this chart actually shows."""
    overlays = [o for o in spec.overlays
                if _clean_overlay(o) is not None] \
        if isinstance(getattr(spec, "overlays", None), list) else []
    kinds = {ov.kind for ov in overlays}
    parts = []
    if "swing_high" in kinds or "swing_low" in kinds:
        parts.append(
            '<span class="sw-h">&#9660; SH</span> swing high &nbsp;'
            '<span class="sw-l">&#9650; SL</span> swing low')
    if "level" in kinds:
        parts.append('<span class="lvl">- - -</span> reader S/R level')
    if "touch" in kinds:
        touch = next(ov for ov in overlays if ov.kind == "touch")
        parts.append(
            f'<span class="tgt">&#9679; TOUCH</span> '
            f'{_esc(touch.label)}')
    if {"entry", "stop", "target"} <= kinds:
        parts.append(
            '<span class="ent">ENTRY</span> &nbsp;'
            '<span class="stp">STOP</span> &nbsp;'
            '<span class="tgt">TARGET</span> (price-axis labels)')
    if "zone" in kinds:
        zone = next(ov for ov in overlays if ov.kind == "zone")
        parts.append(
            f'<span class="tgt">shaded band</span> = '
            f'{_esc(zone.label)}')
    if isinstance(data, dict) and data.get("sessions"):
        parts.append('<span class="lvl">&#9679; LDN / NY / ASIA</span> '
                     'session open')
    if not (isinstance(data, dict) and data.get("has_volume")):
        parts.append('volume: n/a (bid feed carries no volume)')
    return " &nbsp;&middot;&nbsp; ".join(parts)


def _chart_head_html(spec: ChartSpec, data: dict) -> str:
    title = spec.title if isinstance(spec.title, str) else ""
    subtitle = title.split(" — ", 1)[1] if " — " in title else title
    return (
        f'<div class="chart-head"><b>{_esc(data.get("symbol"))} '
        f'{_esc(spec.timeframe)}</b> &nbsp; '
        f'<span class="dim">{_esc(subtitle)} &middot; '
        f'{_esc(data.get("session"))} (UTC)</span></div>'
        f'<div class="legend">{_legend_html(spec, data)}</div>')


def render_chart_html(spec: ChartSpec, path: str, symbol: str = "XAUUSD") -> str:
    """Render one chart spec to a standalone HTML page (Lightweight
    Charts, vendored library, no CDN).  Sets ``spec.image_path``."""
    if not isinstance(path, (str, Path)) or not str(path):
        raise ValueError(f"path must be a file path: {path!r}")
    data = _chart_data(spec, symbol)
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(data["title"])}</title>
<style>{_CSS}</style>
<script src="{LIB_FILENAME}"></script>
</head>
<body>
<div class="page">
{_chart_head_html(spec, data)}
<div class="chart" id="chart"></div>
<p class="note">Times in UTC. Every annotation comes from the canonical
analysis objects for this timeframe (see provenance in bundle.json);
no line is drawn that the data did not produce.</p>
</div>
<script>
{_CHART_JS}
var DATA = {dumps_for_html(data)};
var BUILT = buildChart(document.getElementById('chart'), DATA);
window.addEventListener('resize', function () {{
  var el = document.getElementById('chart');
  BUILT.chart.applyOptions({{ width: el.clientWidth }});
}});
</script>
</body>
</html>
"""
    Path(path).write_text(html, encoding="utf-8")
    spec.image_path = str(path)
    return str(path)


def render_bundle_page(bundle, path: str) -> str:
    """Render the whole bundle as one HTML page: thesis, setup,
    relationships, and all nine charts with a synchronized crosshair
    (hovering one chart moves the crosshair on the others).
    Every interpolated value is escaped — symbol/title/labels/
    thesis/reason are data, never markup."""
    if not isinstance(path, (str, Path)) or not str(path):
        raise ValueError(f"path must be a file path: {path!r}")
    charts = getattr(bundle, "charts", None)
    if not isinstance(charts, dict):
        raise ValueError("bundle charts must be a dict")  # noqa: TRY004 - named refusal, not TypeError
    symbol = getattr(bundle, "symbol", "")
    datas = {tf: _chart_data(spec, symbol)
             for tf, spec in charts.items() if valid_tf(tf)}
    setup = getattr(bundle, "setup", None)
    outcome = getattr(bundle, "outcome", None)
    if getattr(outcome, "filled", False):
        r = finite_number(getattr(outcome, "r_net", None))
        outcome_text = (
            f"filled at {_fmt(getattr(outcome, 'fill_price', None))}, "
            f"exit {_esc(getattr(outcome, 'exit', ''))} at "
            f"{_fmt(getattr(outcome, 'exit_price', None))}, "
            f"{r:+.2f}R" if r is not None else
            f"filled at {_fmt(getattr(outcome, 'fill_price', None))}, "
            f"exit {_esc(getattr(outcome, 'exit', ''))} at "
            f"{_fmt(getattr(outcome, 'exit_price', None))}")
    else:
        outcome_text = "not filled"
    sections = []
    for tf, spec in ((tf, charts[tf]) for tf in datas):
        sections.append(
            f'<h2>{_esc(symbol)} {_esc(tf)}</h2>\n'
            f'{_chart_head_html(spec, datas[tf])}\n'
            f'<div class="chart" id="chart-{tf.lower()}"></div>')
    rel = getattr(bundle, "relationships", None)
    rel_text = _esc(getattr(rel, "plain_language", ""))
    role = getattr(setup, "role_map", None)
    targets = getattr(setup, "targets", None)
    target_text = ", ".join(
        _fmt(t) for t in targets) if isinstance(
            targets, (list, tuple)) else ""
    thesis = getattr(bundle, "thesis", None)
    direction = getattr(setup, "direction", 0)
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoldenSwing signal bundle — {_esc(symbol)} as of {_esc(getattr(bundle, 'as_of', ''))}</title>
<style>{_CSS}</style>
<script src="{LIB_FILENAME}"></script>
</head>
<body>
<div class="page">
<h1>GoldenSwing signal bundle — {_esc(symbol)}</h1>
<p class="sub">Decision instant {_esc(getattr(bundle, 'as_of', ''))} (UTC) &middot; feed snapshot
<code>{_esc(getattr(bundle, 'feed_snapshot_id', ''))}</code> &middot; strategy
{_esc(getattr(bundle, 'strategy_version', ''))}</p>
<div class="meta">
<b>Setup:</b> {_esc(getattr(setup, 'playbook', ''))} {_esc(getattr(setup, 'setup_id', ''))} &middot;
direction {'LONG' if direction == 1 else 'SHORT' if direction == -1 else 'n/a'} &middot;
entry {_fmt(getattr(setup, 'entry', None))} &middot; stop {_fmt(getattr(setup, 'stop', None))} &middot;
targets {target_text}<br>
<b>Role map:</b> context {_esc(getattr(role, 'context_tf', ''))} &middot; formation
{_esc(getattr(role, 'formation_tf', ''))} &middot; refinement
{_esc(getattr(role, 'refinement_tf', ''))} &middot; trigger
{_esc(getattr(role, 'trigger_tf', ''))} &middot; entry {_esc(getattr(role, 'entry_tf', ''))}
&middot; management {_esc(getattr(role, 'management_tf', ''))} &middot;
invalidation {_esc(getattr(role, 'invalidation_tf', ''))} &middot; horizon
{_esc(getattr(role, 'expected_horizon', ''))}<br>
<b>Simulated outcome:</b> {outcome_text}<br>
<b>Thesis:</b> {_esc(getattr(thesis, 'formed', ''))}<br>
<b>Triggered:</b> {_esc(getattr(thesis, 'triggered', ''))}<br>
<b>Confirms:</b> {_esc(getattr(thesis, 'confirms', ''))}<br>
<b>Invalidates:</b> {_esc(getattr(thesis, 'invalidates', ''))}
</div>
<div class="meta"><b>How the timeframes relate:</b><br>{rel_text}</div>
<p class="note">Hover any chart — the crosshair follows on all nine.
Times in UTC. Markers and lines come from the canonical analysis
objects; nothing is drawn that the data did not produce.</p>
{''.join(sections)}
</div>
<script>
{_CHART_JS}
var DATAS = {dumps_for_html(datas)};
var REGISTRY = [];
function syncFrom(source, param) {{
  if (!param || param.time === undefined) {{
    REGISTRY.forEach(function (c) {{ c.chart.clearCrosshairPosition(); }});
    return;
  }}
  REGISTRY.forEach(function (c) {{
    if (c.chart === source) return;
    var times = c.times;
    var lo = 0, hi = times.length - 1, idx = -1;
    while (lo <= hi) {{
      var mid = (lo + hi) >> 1;
      if (times[mid] <= param.time) {{ idx = mid; lo = mid + 1; }}
      else hi = mid - 1;
    }}
    if (idx < 0) return;
    c.chart.setCrosshairPosition(c.closes[idx], param.time, c.series);
  }});
}}
Object.keys(DATAS).forEach(function (tf) {{
  var built = buildChart(document.getElementById('chart-' + tf.toLowerCase()), DATAS[tf]);
  var times = DATAS[tf].candles.map(function (c) {{ return c.time; }});
  var closes = DATAS[tf].candles.map(function (c) {{ return c.close; }});
  REGISTRY.push({{ chart: built.chart, series: built.series, times: times, closes: closes }});
  built.chart.subscribeCrosshairMove(function (param) {{ syncFrom(built.chart, param); }});
}});
window.addEventListener('resize', function () {{
  // Keep each chart full width when the window changes size.
  var ids = Object.keys(DATAS).map(function (tf) {{ return tf.toLowerCase(); }});
  REGISTRY.forEach(function (c, i) {{
    var el = document.getElementById('chart-' + ids[i]);
    if (el) c.chart.applyOptions({{ width: el.clientWidth }});
  }});
}});
</script>
</body>
</html>
"""
    Path(path).write_text(html, encoding="utf-8")
    return str(path)


@dataclass
class VisualQAReport:
    passed: bool
    checked: int
    failures: list = field(default_factory=list)

    def as_dict(self) -> dict:
        failures = self.failures if isinstance(
            self.failures, (list, tuple)) else []
        return {"passed": bool(self.passed) and not failures,
                "checked": exact_int(self.checked, 0, 10**9) or 0,
                "failures": [str(f) for f in failures]}


def visual_qa(bundle) -> VisualQAReport:
    """Deterministic visual QA (§7.4): every annotation must match
    the exact event time/price in the canonical bar data.  Checks:
    (1) candles are sound closed bars (no future/forming candle,
    no duplicate/junk clock); (2) no overlay timestamp is after
    the bundle as_of (lookahead); (3) swing overlays match the
    bar's exact high/low at that time; (4) entry/stop/target/
    level/touch/annotation overlays sit inside the visible price
    range and name a source; (5) a zone's bounds are ordered,
    inside the visible range AND match the setup's own
    stop/target; (6) every overlay kind/price/label is exact.

    Forged/junk input FAILS with a named failure — it never
    crashes and never passes.  A vision model is never consulted."""
    failures: list[str] = []
    checked = 0
    try:
        as_of = to_utc(getattr(bundle, "as_of", None))
    except ValueError:
        return VisualQAReport(
            passed=False, checked=0,
            failures=["bundle as_of is unusable — cannot QA"])
    charts = getattr(bundle, "charts", None)
    frames = getattr(bundle, "frames", None)
    if not isinstance(charts, dict) or not charts:
        return VisualQAReport(passed=False, checked=0,
                              failures=["bundle has no charts to QA"])
    if not isinstance(frames, dict):
        frames = {}
    setup = getattr(bundle, "setup", None)
    for tf, spec in charts.items():
        if not valid_tf(tf):
            failures.append(f"{tf!r}: unknown timeframe chart")
            continue
        candles = getattr(spec, "candles", None)
        overlays = getattr(spec, "overlays", None)
        if not isinstance(candles, list) or not candles:
            failures.append(f"{tf}: no candles/frame to QA against")
            continue
        if not isinstance(overlays, list):
            failures.append(f"{tf}: overlays is not a list")
            overlays = []
        # Candle soundness + duplicate clock.
        seen_ts = set()
        lo = hi = None
        for c in candles:
            checked += 1
            err = _candle_error(c, tf, as_of)
            if err:
                failures.append(f"{tf}: {err}")
                continue
            ts = pd.Timestamp(c["ts"]).tz_convert("UTC")
            if ts in seen_ts:
                failures.append(f"{tf}: duplicate candle ts {ts}")
            seen_ts.add(ts)
            c_lo, c_hi = finite_number(c["low"]), finite_number(c["high"])
            lo = c_lo if lo is None else min(lo, c_lo)
            hi = c_hi if hi is None else max(hi, c_hi)
        raw_frame = frames.get(tf)
        frame = sound_bars(raw_frame)
        frame_ok = isinstance(raw_frame, pd.DataFrame) and len(frame) \
            and len(frame) == len(raw_frame)
        if not frame_ok:
            failures.append(
                f"{tf}: canonical frame absent/corrupt/duplicate/"
                "naive clock — cannot QA against it")
        for ov in overlays:
            checked += 1
            kind = getattr(ov, "kind", None)
            tag = f"{tf}:{kind}@{getattr(ov, 'timestamp', None)}"
            clean = _clean_overlay(ov, as_of)
            if clean is None:
                failures.append(
                    f"{tag} overlay invalid (kind/price/timestamp/"
                    "label/source/zone bounds, or after as_of)")
                continue
            if lo is None or hi is None:
                failures.append(f"{tag} no visible range to QA against")
                continue
            if kind in ("swing_high", "swing_low"):
                col = "high" if kind == "swing_high" else "low"
                if not frame_ok:
                    continue  # already failed above, named
                if clean.timestamp not in frame.index:
                    failures.append(f"{tag} is not a real bar time")
                elif clean.timestamp + pd.Timedelta(
                        minutes=TF_MINUTES[tf]) > as_of:
                    failures.append(
                        f"{tag} bar not closed by as_of (lookahead)")
                else:
                    bar = finite_number(
                        frame.loc[clean.timestamp, col])
                    if bar is None or abs(bar - clean.price) > 0.01:
                        failures.append(
                            f"{tag} price {clean.price} != bar {col} "
                            f"{bar}")
            elif kind == "zone":
                if not (lo - 1.0 <= clean.price <= hi + 1.0
                        and lo - 1.0 <= clean.price_end <= hi + 1.0):
                    failures.append(
                        f"{tag} zone bounds outside visible range "
                        f"[{lo:.2f}, {hi:.2f}]")
                    continue
                stop = finite_number(getattr(setup, "stop", None))
                targets = getattr(setup, "targets", None)
                target = (finite_number(targets[0])
                          if isinstance(targets, (list, tuple))
                          and targets else None)
                if stop is None or target is None:
                    failures.append(
                        f"{tag} zone has no setup stop/target to "
                        "match against")
                elif abs(clean.price - min(stop, target)) > 0.01 \
                        or abs(clean.price_end
                               - max(stop, target)) > 0.01:
                    failures.append(
                        f"{tag} zone bounds {clean.price:.2f}-"
                        f"{clean.price_end:.2f} != setup stop/target "
                        f"{stop:.2f}/{target:.2f}")
            elif not (lo - 1.0 <= clean.price <= hi + 1.0):
                failures.append(
                    f"{tag} price {clean.price} outside visible "
                    f"range [{lo:.2f}, {hi:.2f}]")
    return VisualQAReport(passed=not failures, checked=checked,
                          failures=failures)
