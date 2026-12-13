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

import html as _html
import math
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..charts.safe_json import dumps_for_html
from .data import sound_bars, to_utc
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
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / LIB_FILENAME
    if not dest.exists():
        shutil.copyfile(library_path(), dest)
    return dest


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

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "timestamp": pd.Timestamp(self.timestamp).isoformat(),
            "price": self.price,
            "price_end": self.price_end,
            "label": self.label,
            "source": self.source,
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

    def as_dict(self) -> dict:
        return {
            "timeframe": self.timeframe,
            "as_of": pd.Timestamp(self.as_of).isoformat(),
            "candles": self.candles,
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
    (exact bar time + price, sourced from the reader)."""
    as_of = to_utc(as_of)
    if not isinstance(n_candles, (int, float)) \
            or isinstance(n_candles, bool) \
            or not math.isfinite(n_candles) or n_candles <= 0:
        n_candles = 60
    frame = sound_bars(frame)
    if len(frame):
        from .data import TF_MINUTES
        minutes = TF_MINUTES.get(timeframe)
        if minutes is not None:
            frame = frame[frame.index
                          + pd.Timedelta(minutes=minutes) <= as_of]
    view = frame.tail(int(n_candles))
    candles = [{
        "ts": idx.isoformat(), "open": float(r["open"]),
        "high": float(r["high"]), "low": float(r["low"]),
        "close": float(r["close"]),
        "volume": float(r["volume"]) if "volume" in r else 0.0,
    } for idx, r in view.iterrows()]
    ovs: list[Overlay] = []
    for s in state.swings:
        if not (isinstance(s.get("price"), (int, float))
                and math.isfinite(s["price"]) and s["price"] > 0):
            continue
        kind = "swing_high" if s["kind"] == "high" else "swing_low"
        ovs.append(Overlay(
            kind=kind, timestamp=s["ts"], price=s["price"],
            label=f"{timeframe} swing {s['kind']} {s['price']:.2f}",
            source=f"{timeframe} reader pivot-window 3"))
    for lv in state.levels[:4]:
        if not (isinstance(lv.get("price"), (int, float))
                and math.isfinite(lv["price"]) and lv["price"] > 0):
            continue
        ovs.append(Overlay(
            kind="level", timestamp=lv["ts"], price=lv["price"],
            label=f"{timeframe} {lv['kind']} {lv['price']:.2f}",
            source=f"{timeframe} reader swing levels"))
    ovs.extend(o for o in (overlays or [])
               if isinstance(o.price, (int, float))
               and math.isfinite(o.price) and o.price > 0
               and (o.price_end is None
                    or (isinstance(o.price_end, (int, float))
                        and math.isfinite(o.price_end)
                        and o.price_end > 0)))
    title = (f"{symbol} {timeframe} — {state.structure}/{state.regime} "
             f"as of {as_of}")
    return ChartSpec(
        timeframe=timeframe, as_of=as_of, candles=candles, overlays=ovs,
        title=title, provenance=state.provenance)


# --- Session boundaries -------------------------------------------------
# Gold sessions (UTC): Asia opens 00:00, London 07:00, New York 12:00.
# A session-open bar is marked only on intraday charts, where the
# boundary is sparse enough to read; on H1/H4 a bar spans sessions,
# so the session is named in the header instead.
SESSION_OPENS = ((0, "ASIA"), (7, "LDN"), (12, "NY"))
SESSION_TFS = ("M30", "M15", "M5", "M3", "M1")


def session_markers(spec: ChartSpec) -> list[dict]:
    """Session-open markers for an intraday chart (bar time + label)."""
    if spec.timeframe not in SESSION_TFS:
        return []
    out = []
    for c in spec.candles:
        ts = pd.Timestamp(c["ts"])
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
    session markers, header facts) — all from the spec."""
    has_volume = any(c.get("volume", 0) > 0 for c in spec.candles)
    return {
        "symbol": symbol,
        "timeframe": spec.timeframe,
        "title": spec.title,
        "as_of": pd.Timestamp(spec.as_of).isoformat(),
        "session": session_at(spec.as_of),
        "has_volume": has_volume,
        "candles": [{
            "time": int(pd.Timestamp(c["ts"]).timestamp()),
            "open": c["open"], "high": c["high"], "low": c["low"],
            "close": c["close"], "volume": c.get("volume", 0.0),
        } for c in spec.candles],
        "overlays": [{
            "kind": ov.kind,
            "time": int(pd.Timestamp(ov.timestamp).timestamp()),
            "price": ov.price, "price_end": ov.price_end,
            "label": ov.label, "source": ov.source,
        } for ov in spec.overlays],
        "sessions": session_markers(spec),
    }


def _legend_html(spec: ChartSpec, data: dict) -> str:
    """One legend line naming only what this chart actually shows."""
    kinds = {ov.kind for ov in spec.overlays}
    parts = []
    if "swing_high" in kinds or "swing_low" in kinds:
        parts.append(
            '<span class="sw-h">&#9660; SH</span> swing high &nbsp;'
            '<span class="sw-l">&#9650; SL</span> swing low')
    if "level" in kinds:
        parts.append('<span class="lvl">- - -</span> reader S/R level')
    if "touch" in kinds:
        touch = next(ov for ov in spec.overlays if ov.kind == "touch")
        parts.append(
            f'<span class="tgt">&#9679; TOUCH</span> {touch.label}')
    if {"entry", "stop", "target"} <= kinds:
        parts.append(
            '<span class="ent">ENTRY</span> &nbsp;'
            '<span class="stp">STOP</span> &nbsp;'
            '<span class="tgt">TARGET</span> (price-axis labels)')
    if "zone" in kinds:
        zone = next(ov for ov in spec.overlays if ov.kind == "zone")
        parts.append(
            f'<span class="tgt">shaded band</span> = {zone.label}')
    if data["sessions"]:
        parts.append('<span class="lvl">&#9679; LDN / NY / ASIA</span> '
                     'session open')
    if not data["has_volume"]:
        parts.append('volume: n/a (bid feed carries no volume)')
    return " &nbsp;&middot;&nbsp; ".join(parts)


def _chart_head_html(spec: ChartSpec, data: dict) -> str:
    subtitle = spec.title.split(" — ", 1)[1] if " — " in spec.title \
        else spec.title
    return (
        f'<div class="chart-head"><b>{data["symbol"]} {spec.timeframe}'
        f'</b> &nbsp; <span class="dim">{subtitle} &middot; '
        f'{data["session"]} (UTC)</span></div>'
        f'<div class="legend">{_legend_html(spec, data)}</div>')


def render_chart_html(spec: ChartSpec, path: str, symbol: str = "XAUUSD") -> str:
    """Render one chart spec to a standalone HTML page (Lightweight
    Charts, vendored library, no CDN).  Sets ``spec.image_path``."""
    data = _chart_data(spec, symbol)
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_html.escape(str(data["title"]))}</title>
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
    spec.image_path = path
    return path


def render_bundle_page(bundle, path: str) -> str:
    """Render the whole bundle as one HTML page: thesis, setup,
    relationships, and all nine charts with a synchronized crosshair
    (hovering one chart moves the crosshair on the others)."""
    datas = {tf: _chart_data(spec, bundle.symbol)
             for tf, spec in bundle.charts.items()}
    setup = bundle.setup
    outcome = bundle.outcome
    if outcome.filled:
        outcome_text = (
            f"filled at {outcome.fill_price:.2f}, exit {outcome.exit} "
            f"at {outcome.exit_price or 0:.2f}, "
            f"{outcome.r_net or 0:+.2f}R")
    else:
        outcome_text = "not filled"
    sections = []
    # Ladder order: bundle.charts is built in NINE_TFS order.
    for tf in bundle.charts:
        spec = bundle.charts[tf]
        sections.append(
            f'<h2>{bundle.symbol} {tf}</h2>\n'
            f'{_chart_head_html(spec, datas[tf])}\n'
            f'<div class="chart" id="chart-{tf.lower()}"></div>')
    rel_text = bundle.relationships.plain_language
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoldenSwing signal bundle — {bundle.symbol} as of {bundle.as_of}</title>
<style>{_CSS}</style>
<script src="{LIB_FILENAME}"></script>
</head>
<body>
<div class="page">
<h1>GoldenSwing signal bundle — {bundle.symbol}</h1>
<p class="sub">Decision instant {bundle.as_of} (UTC) &middot; feed snapshot
<code>{bundle.feed_snapshot_id}</code> &middot; strategy
{bundle.strategy_version}</p>
<div class="meta">
<b>Setup:</b> {setup.playbook} {setup.setup_id} &middot;
direction {'LONG' if setup.direction > 0 else 'SHORT'} &middot;
entry {setup.entry:.2f} &middot; stop {setup.stop:.2f} &middot;
targets {', '.join(f'{t:.2f}' for t in setup.targets)}<br>
<b>Role map:</b> context {setup.role_map.context_tf} &middot; formation
{setup.role_map.formation_tf} &middot; refinement
{setup.role_map.refinement_tf} &middot; trigger
{setup.role_map.trigger_tf} &middot; entry {setup.role_map.entry_tf}
&middot; management {setup.role_map.management_tf} &middot;
invalidation {setup.role_map.invalidation_tf} &middot; horizon
{setup.role_map.expected_horizon}<br>
<b>Simulated outcome:</b> {outcome_text}<br>
<b>Thesis:</b> {bundle.thesis.formed}<br>
<b>Triggered:</b> {bundle.thesis.triggered}<br>
<b>Confirms:</b> {bundle.thesis.confirms}<br>
<b>Invalidates:</b> {bundle.thesis.invalidates}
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
    return path


@dataclass
class VisualQAReport:
    passed: bool
    checked: int
    failures: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"passed": self.passed, "checked": self.checked,
                "failures": list(self.failures)}


def visual_qa(bundle) -> VisualQAReport:
    """Deterministic visual QA (§7.4): every annotation must match
    the exact event time/price in the canonical bar data.  Checks:
    (1) no overlay timestamp is after the bundle as_of (lookahead);
    (2) swing overlays match the bar's exact high/low at that time;
    (3) entry/stop/target/level overlays sit inside the visible
    price range and name a source; (4) a zone's bounds sit inside
    the visible range AND match the setup's own stop/target;
    (5) every overlay has a source.
    Returns a report; a vision model is never consulted."""
    failures: list[str] = []
    checked = 0
    as_of = to_utc(bundle.as_of)
    setup = getattr(bundle, "setup", None)
    for tf, spec in bundle.charts.items():
        frame = bundle.frames.get(tf)
        if frame is None or not spec.candles:
            failures.append(f"{tf}: no candles/frame to QA against")
            continue
        lo = min(c["low"] for c in spec.candles)
        hi = max(c["high"] for c in spec.candles)
        for ov in spec.overlays:
            checked += 1
            tag = f"{tf}:{ov.kind}@{ov.timestamp}"
            if to_utc(ov.timestamp) > as_of:
                failures.append(f"{tag} is after as_of (lookahead)")
                continue
            if not ov.source:
                failures.append(f"{tag} has no source")
            if ov.kind == "swing_high":
                if ov.timestamp not in frame.index:
                    failures.append(f"{tag} is not a real bar time")
                elif abs(float(frame.loc[ov.timestamp, "high"])
                         - ov.price) > 0.01:
                    failures.append(
                        f"{tag} price {ov.price} != bar high "
                        f"{float(frame.loc[ov.timestamp, 'high'])}")
            elif ov.kind == "swing_low":
                if ov.timestamp not in frame.index:
                    failures.append(f"{tag} is not a real bar time")
                elif abs(float(frame.loc[ov.timestamp, "low"])
                         - ov.price) > 0.01:
                    failures.append(
                        f"{tag} price {ov.price} != bar low "
                        f"{float(frame.loc[ov.timestamp, 'low'])}")
            elif ov.kind == "zone":
                if ov.price_end is None:
                    failures.append(f"{tag} zone has no upper bound")
                elif not (ov.price < ov.price_end):
                    failures.append(f"{tag} zone bounds inverted")
                elif not (lo - 1.0 <= ov.price <= hi + 1.0
                          and lo - 1.0 <= ov.price_end <= hi + 1.0):
                    failures.append(
                        f"{tag} zone bounds outside visible "
                        f"range [{lo:.2f}, {hi:.2f}]")
                elif setup is not None and (
                        abs(min(ov.price, ov.price_end)
                            - min(setup.stop, setup.targets[0])) > 0.01
                        or abs(max(ov.price, ov.price_end)
                               - max(setup.stop,
                                     setup.targets[0])) > 0.01):
                    failures.append(
                        f"{tag} zone bounds {ov.price:.2f}-"
                        f"{ov.price_end:.2f} != setup stop/target "
                        f"{setup.stop:.2f}/{setup.targets[0]:.2f}")
            elif (ov.kind in ("entry", "stop", "target", "level")
                  and not (lo - 1.0 <= ov.price <= hi + 1.0)):
                failures.append(
                    f"{tag} price {ov.price} outside visible "
                    f"range [{lo:.2f}, {hi:.2f}]")
    return VisualQAReport(passed=not failures, checked=checked,
                          failures=failures)
