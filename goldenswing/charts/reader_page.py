"""Paul-shaped reader chart page (Paul reader, slice 3.11).

The reader's chart output is a LIVING interactive page, not a
picture: JavaScript/TypeScript, canvas-based (TradingView
Lightweight Charts v5, vendored offline), bars + fib + trendlines
+ levels + volume + RSI, zoom/pan/live.  Static Python
matplotlib PNGs are out — Python is not cut out for the
masterpiece dynamic charts, and the chart is the reader's
evidence, not a verdict dump.

Two functions:
- ``build_reader_chart_model`` — the JSON model from the
  reader's per-TF ChartReads + the stack frames + the
  candidate's geometry.  RSI values are computed here in
  Python (``features/divergence.rsi_wilder`` — data, not
  rendering); rendering is JS.
- ``build_reader_chart_page`` — a self-contained HTML page
  (vendored LWC + compiled ``reader_chart.js`` + JSON model,
  inlined — no network) written next to the journal at
  ``data/mt5_charts/<alert_id>-reader.html``.  The alert text
  names it.

The compiled ``reader_chart.js`` is checked in beside
``reader_chart.ts`` (the source of truth); see
``README-reader.md`` for the compile command.
"""
from __future__ import annotations

import html
import math
from pathlib import Path

from ..features.divergence import rsi_wilder
from .safe_json import clean_bar_dicts, dumps_for_html

_ASSETS = Path(__file__).resolve().parent / "assets"
_LWC_BUNDLE = _ASSETS / "lightweight-charts.standalone.production.js"
_READER_JS = Path(__file__).resolve().parent / "reader_chart.js"

#: Bars on the chart (the recent history a trader reads).
MAX_BARS = 200
#: RSI period (Paul's chart: RSI below, 14).
RSI_PERIOD = 14

#: Level colours: zone edges gold, entry teal, stop red, target green.
_LEVEL_COLORS = {
    "zone_top": "#f0b90b", "zone_bottom": "#f0b90b",
    "entry": "#26a69a", "stop": "#ef5350", "target": "#089981",
}
_TRENDLINE_COLORS = {"support": "#26a69a", "resistance": "#ef5350"}


def _ts_of(index_value) -> int:
    """Unix seconds for a bar timestamp (LWC time)."""
    try:
        return int(index_value.timestamp())
    except Exception:  # noqa: BLE001 — a non-timestamp index
        # is already an int; the fallback keeps the chart rendering
        return int(index_value)


def build_reader_chart_model(*, frames, reads, entry_clock,
                             zone=None, entry=None, stop=None,
                             targets=None, direction=0,
                             playbook="", alert_id="",
                             symbol="XAUUSD", confluence_note="",
                             entry_source_note="",
                             reader_model=None) -> dict:
    """The chart model from the reader's measurement.

    ``frames`` is the stack's frames (TF -> closed bars);
    ``reads`` the per-TF ChartReads (TF -> ChartRead | None).
    The main chart is the entry clock's bars; the fib is that
    TF's read; the trendlines come from the H4/H1 reads; the
    levels are the confluence zone + the candidate's geometry.
    A TF whose read is absent contributes nothing — never
    invented.
    """
    frame = (frames or {}).get(entry_clock)
    bars = []
    times = []
    if frame is not None and len(frame):
        tail = frame.iloc[-MAX_BARS:]
        for ts, row in tail.iterrows():
            t = _ts_of(ts)
            times.append(t)
            bars.append({
                "time": t,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume", 0.0) or 0.0),
            })
    raw_times = times
    bars = clean_bar_dicts(bars)
    times = [b["time"] for b in bars]
    # RSI(14) on the entry clock's closes (data, not rendering).
    rsi = []
    if frame is not None and len(frame) > RSI_PERIOD:
        closes = frame["close"].to_numpy(dtype=float)[-MAX_BARS:]
        values = rsi_wilder(closes, RSI_PERIOD)
        rsi = [{"time": int(t), "value": round(float(v), 1)}
               for t, v in zip(raw_times[-len(values):], values)
               if math.isfinite(v)]
    # Fib from the entry clock's read.
    fib = []
    entry_read = (reads or {}).get(entry_clock)
    if entry_read is not None:
        fib = [{"frac": float(f), "price": float(p)}
               for f, p in (entry_read.fib_levels or [])]
    # Trendlines from the H4/H1 reads: (bar index, price) -> time
    # via that TF's own frame index.
    trendlines = []
    for tf in ("H4", "H1"):
        read = (reads or {}).get(tf)
        tf_frame = (frames or {}).get(tf)
        if read is None or tf_frame is None or not len(tf_frame):
            continue
        for kind, attr in (("resistance", "trendline_high"),
                           ("support", "trendline_low")):
            points = getattr(read, attr, None)
            if not points or len(points) != 2:
                continue
            try:
                p1 = {"time": _ts_of(tf_frame.index[int(points[0][0])]),
                      "price": float(points[0][1])}
                p2 = {"time": _ts_of(tf_frame.index[int(points[1][0])]),
                      "price": float(points[1][1])}
            except (IndexError, ValueError, TypeError):
                continue
            trendlines.append({
                "p1": p1, "p2": p2,
                "color": _TRENDLINE_COLORS[kind],
                "label": f"{tf} {kind}",
            })
    # Levels: the confluence zone, then the candidate's geometry.
    levels = []
    if zone:
        try:
            top = float(zone.get("top"))
            bottom = float(zone.get("bottom"))
            levels.append({"price": top, "label": "zone top",
                           "color": _LEVEL_COLORS["zone_top"]})
            levels.append({"price": bottom, "label": "zone bottom",
                           "color": _LEVEL_COLORS["zone_bottom"]})
        except (TypeError, ValueError):
            pass
    if entry is not None:
        levels.append({"price": float(entry), "label": "entry",
                       "color": _LEVEL_COLORS["entry"]})
    if stop is not None:
        levels.append({"price": float(stop), "label": "stop",
                       "color": _LEVEL_COLORS["stop"]})
    for i, target in enumerate(targets or []):
        try:
            levels.append({"price": float(target),
                           "label": f"target {i + 1}",
                           "color": _LEVEL_COLORS["target"]})
        except (TypeError, ValueError):
            continue
    # Markers: the entry on the last bar.
    markers = []
    if times and entry is not None and direction in (1, -1):
        markers.append({
            "time": times[-1],
            "position": "belowBar" if direction > 0 else "aboveBar",
            "color": _LEVEL_COLORS["entry"],
            "shape": "arrowUp" if direction > 0 else "arrowDown",
            "text": "entry",
        })
    title = (f"{symbol} {entry_clock} — {playbook} "
             f"{'+' if direction > 0 else '-'}1 {alert_id}")
    note = " ".join(p for p in (confluence_note, entry_source_note)
                    if p)
    return {
        "symbol": symbol, "tf": entry_clock, "title": title,
        "note": note, "bars": bars, "fib": fib,
        "reader": reader_model,
        "trendlines": trendlines, "levels": levels,
        "rsi": rsi, "markers": markers,
    }


def _reader_html(reader) -> str:
    """The reader's evidence above the chart, or its named absence.

    Verdict first, then confluence/entry/validity in plain words,
    then the per-TF bias table — the chart below is the picture of
    this evidence, not a substitute for naming it.
    """
    if not reader or not reader.get("available"):
        line = (reader or {}).get(
            "verdict_line", "Reader: no measurement on this page.")
        return f'<p class="note">{html.escape(line)}</p>'
    state_word = {"agree": "agrees", "conflict": "fights it",
                  "neutral": "no direction", "missing": "no data"}
    rows = []
    for r in reader["rows"]:
        poc = f"{r['poc']:,.1f}" if r.get("poc") is not None else "—"
        rows.append(
            f"<tr><td>{r['tf']}</td><td>{html.escape(r['bias_word'])}</td>"
            f"<td>{html.escape(r['phase'] or '—')}</td>"
            f"<td>{state_word.get(r['state'], r['state'])}</td>"
            f"<td>{poc}</td>"
            f"<td>{html.escape(r['reaction'] or '—')}</td></tr>")
    lines = "".join(
        f'<p class="note">{html.escape(reader[k])}</p>'
        for k in ("confluence_line", "entry_line", "validity_line")
        if reader.get(k))
    return (
        f'<p class="verdict">{html.escape(reader["verdict_line"])}</p>'
        f"{lines}"
        f'<table class="reader"><thead><tr><th>TF</th><th>Bias</th>'
        f"<th>Phase</th><th>State</th><th>POC</th><th>Reaction</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table>")


def build_reader_chart_page(model: dict, *, path) -> Path | None:
    """Write the self-contained reader chart page.

    Inlines the vendored LWC bundle + the compiled reader
    chart + the JSON model — no network, no server.  Returns
    the path written, or None on failure (never raises into
    the signal path — the text alert still goes out).
    """
    try:
        lwc_js = _LWC_BUNDLE.read_text(encoding="utf-8")
        reader_js = _READER_JS.read_text(encoding="utf-8")
    except OSError:
        return None
    model_json = dumps_for_html(model, separators=(",", ":"))
    title = html.escape(str(model.get("title") or "reader chart"))
    note = html.escape(str(model.get("note") or ""))
    reader_html = _reader_html(model.get("reader"))
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{title}</title>
<style>
body {{ margin: 0; background: #131722; color: #d1d4dc;
  font-family: -apple-system, 'Segoe UI', Roboto, Arial, sans-serif; }}
header {{ padding: 12px 16px 4px; }}
h1 {{ font-size: 15px; margin: 0 0 4px; color: #f0b90b; }}
p.note {{ font-size: 12px; margin: 0 0 8px; color: #9aa0aa; }}
p.verdict {{ font-size: 14px; margin: 0 0 6px; color: #e6e9ef; }}
table.reader {{ border-collapse: collapse; font-size: 12px; margin: 0 0 10px; }}
table.reader th, table.reader td {{ padding: 3px 10px 3px 0; text-align: left;
  border-bottom: 1px solid #2a2e39; color: #d1d4dc; }}
table.reader th {{ color: #9aa0aa; font-weight: 500; }}
#chart {{ width: 100%; height: 640px; }}
footer {{ padding: 6px 16px 12px; font-size: 11px; color: #787b86; }}
</style></head><body>
<header><h1>{title}</h1><p class="note">{note}</p>{reader_html}</header>
<div id="chart"></div>
<footer>Paul-shaped reader chart — bars + fib (0&ndash;1.2) + trendlines
+ levels + volume + RSI(14). Drag to pan, scroll to zoom, hover to inspect.</footer>
<script>{lwc_js}</script>
<script>{reader_js}</script>
<script>
window.__READER_MODEL = {model_json};
buildReaderChart(document.getElementById('chart'), window.__READER_MODEL);
</script>
</body></html>
"""
    try:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        return out
    except OSError:
        return None
