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
import numbers
import os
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


#: Plausible price ceiling: 1e308 "prices" stretched the axis
#: to nothing; string/bool/huge-int prices are absent.
_PRICE_CAP = 1e7
_MAX_TARGETS = 20


def _text(value, cap=256):
    """Bounded printable text or '': junk types (huge int, NaN,
    objects) are absent, never str()-rendered as fact."""
    if not isinstance(value, str):
        return ""
    clean = "".join(c if c.isprintable() else " " for c in value)
    return " ".join(clean.split())[:cap]


def _price(value) -> float | None:
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and 0 < v <= _PRICE_CAP else None


def _field(read, name, default=None):
    if read is None:
        return default
    if isinstance(read, dict):
        return read.get(name, default)
    return getattr(read, name, default)


def _ts_of(index_value):
    """Unix seconds for a bar timestamp (LWC time), or None for
    bool/string/huge junk — int(True)=1 drew a 1970 bar."""
    if isinstance(index_value, bool):
        return None
    try:
        ts = int(index_value.timestamp())
    except Exception:  # noqa: BLE001 — maybe already epoch seconds
        if not isinstance(index_value, numbers.Integral):
            return None
        ts = int(index_value)
    return ts if 0 <= ts <= 4_102_444_800 else None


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
    frames = frames if isinstance(frames, dict) else {}
    reads = reads if isinstance(reads, dict) else {}
    direction = int(direction) if isinstance(
        direction, numbers.Integral) \
        and not isinstance(direction, bool) \
        and direction in (1, -1) else 0
    entry, stop = _price(entry), _price(stop)
    try:
        frame = frames.get(entry_clock)
    except TypeError:  # unhashable clock name
        frame = None
    bars = []
    times = []
    try:
        tail = frame.iloc[-MAX_BARS:] if frame is not None \
            and len(frame) else None
    except Exception:  # noqa: BLE001 — unmeasurable frame, no bars
        tail = None
    if tail is not None:
        for ts, row in tail.iterrows():
            try:
                t = _ts_of(ts)
                vals = [_price(row[k]) for k in
                        ("open", "high", "low", "close")]
                vol = row.get("volume", 0.0)
                vol = float(vol) if isinstance(vol, numbers.Real) \
                    and not isinstance(vol, bool) else 0.0
                if t is None or any(v is None for v in vals):
                    continue
                bar = {"time": t, "open": vals[0], "high": vals[1],
                       "low": vals[2], "close": vals[3],
                       "volume": vol if math.isfinite(vol)
                       and vol > 0 else 0.0}
            except Exception:  # noqa: BLE001, S112 — a corrupt bar is
                # dropped by clean_bar_dicts / skipped, never drawn
                continue
            times.append(t)
            bars.append(bar)
    bars = clean_bar_dicts(bars)
    times = [b["time"] for b in bars]
    # RSI(14) on the CLEANED bars' closes, timestamped with
    # their times: raw closes misaligned RSI after dedupe /
    # corrupt-bar drops and could emit duplicate times.
    rsi = []
    if len(bars) > RSI_PERIOD:
        try:
            values = rsi_wilder([b["close"] for b in bars],
                                RSI_PERIOD)
            rsi = [{"time": b["time"], "value": round(float(v), 1)}
                   for b, v in zip(bars[-len(values):], values)
                   if isinstance(v, numbers.Real)
                   and math.isfinite(float(v))]
        except Exception:  # noqa: BLE001 — no RSI measured
            rsi = []
    # Fib from the entry clock's read.
    fib = []
    try:
        entry_read = reads.get(entry_clock)
    except TypeError:
        entry_read = None
    raw_fib = _field(entry_read, "fib_levels") or []
    if isinstance(raw_fib, (list, tuple)):
        for item in raw_fib[:20]:
            try:
                raw_frac = item[0]
                frac = float(raw_frac) if isinstance(
                    raw_frac, numbers.Real) and not isinstance(
                    raw_frac, bool) else None
                price = _price(item[1])
            except (TypeError, ValueError, IndexError, KeyError,
                    OverflowError):
                continue
            if price is not None and frac is not None \
                    and math.isfinite(frac) and abs(frac) <= 10:
                fib.append({"frac": frac, "price": price})
    # Trendlines from the H4/H1 reads: (bar index, price) -> time
    # via that TF's own frame index.
    trendlines = []
    for tf in ("H4", "H1"):
        read = reads.get(tf)
        tf_frame = frames.get(tf)
        try:
            n_tf = len(tf_frame) if tf_frame is not None else 0
        except TypeError:
            n_tf = 0
        if read is None or not n_tf:
            continue
        for kind, attr in (("resistance", "trendline_high"),
                           ("support", "trendline_low")):
            points = _field(read, attr)
            if not isinstance(points, (list, tuple)) \
                    or len(points) != 2:
                continue
            try:
                if not all(isinstance(points[j][0], numbers.Integral)
                           and not isinstance(points[j][0], bool)
                           for j in (0, 1)):
                    continue
                i1, i2 = int(points[0][0]), int(points[1][0])
                price1, price2 = _price(points[0][1]), \
                    _price(points[1][1])
                # A negative/stale index wraps to a different bar
                # on a capped frame — never drawn.
                if not (0 <= i1 < n_tf and 0 <= i2 < n_tf) \
                        or price1 is None or price2 is None:
                    continue
                t1 = _ts_of(tf_frame.index[i1])
                t2 = _ts_of(tf_frame.index[i2])
                if t1 is None or t2 is None:
                    continue
                p1 = {"time": t1, "price": price1}
                p2 = {"time": t2, "price": price2}
            except (IndexError, ValueError, TypeError, KeyError):
                continue
            trendlines.append({
                "p1": p1, "p2": p2,
                "color": _TRENDLINE_COLORS[kind],
                "label": f"{tf} {kind}",
            })
    # Levels: the confluence zone, then the candidate's geometry.
    levels = []
    if isinstance(zone, dict):
        top, bottom = _price(zone.get("top")), _price(zone.get("bottom"))
        if top is not None and bottom is not None and top >= bottom:
            levels.append({"price": top, "label": "zone top",
                           "color": _LEVEL_COLORS["zone_top"]})
            levels.append({"price": bottom, "label": "zone bottom",
                           "color": _LEVEL_COLORS["zone_bottom"]})
    if entry is not None:
        levels.append({"price": entry, "label": "entry",
                       "color": _LEVEL_COLORS["entry"]})
    if stop is not None:
        levels.append({"price": stop, "label": "stop",
                       "color": _LEVEL_COLORS["stop"]})
    if isinstance(targets, (list, tuple)):
        for i, target in enumerate(targets[:_MAX_TARGETS]):
            price = _price(target)
            if price is not None:
                levels.append({"price": price,
                               "label": f"target {i + 1}",
                               "color": _LEVEL_COLORS["target"]})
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
    side = {1: "+1", -1: "-1", 0: "no direction"}[direction]
    symbol = _text(symbol, 32)
    entry_clock = _text(entry_clock, 16)
    title = " ".join(x for x in (
        symbol, entry_clock, "—", _text(playbook, 128), side,
        _text(alert_id, 128)) if x)[:512]
    note = " ".join(x for x in (_text(confluence_note, 512),
                                _text(entry_source_note, 512))
                    if x)[:1024]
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
    if not isinstance(reader, dict) \
            or reader.get("available") is not True:
        line = _text(reader.get("verdict_line"), 512) \
            if isinstance(reader, dict) else ""
        line = line or "Reader: no measurement on this page."
        return f'<p class="note">{html.escape(line)}</p>'
    state_word = {"agree": "agrees", "conflict": "fights it",
                  "neutral": "no direction", "missing": "no data"}
    rows = []
    raw_rows = reader.get("rows")
    for r in (raw_rows[:50] if isinstance(raw_rows, (list, tuple))
              else []):
        if not isinstance(r, dict):
            continue
        poc_v = _price(r.get("poc"))
        poc = f"{poc_v:,.1f}" if poc_v is not None else "—"
        rows.append(
            f"<tr><td>{html.escape(_text(r.get('tf'), 32))}</td>"
            f"<td>{html.escape(_text(r.get('bias_word'), 64) or '—')}</td>"
            f"<td>{html.escape(_text(r.get('phase'), 64) or '—')}</td>"
            f"<td>{html.escape(state_word.get(r.get('state') if isinstance(r.get('state'), str) else '', '—'))}</td>"
            f"<td>{poc}</td>"
            f"<td>{html.escape(_text(r.get('reaction'), 128) or '—')}</td></tr>")
    lines = "".join(
        f'<p class="note">{html.escape(_text(reader[k], 512))}</p>'
        for k in ("confluence_line", "entry_line", "validity_line")
        if _text(reader.get(k), 512))
    return (
        f'<p class="verdict">'
        f'{html.escape(_text(reader.get("verdict_line"), 512))}</p>'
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
    if not isinstance(model, dict):
        return None
    try:
        lwc_js = _LWC_BUNDLE.read_text(encoding="utf-8")
        reader_js = _READER_JS.read_text(encoding="utf-8")
        model_json = dumps_for_html(model, separators=(",", ":"))
        title = html.escape(_text(model.get("title"), 512)
                            or "reader chart")
        note = html.escape(_text(model.get("note"), 1024))
        reader_html = _reader_html(model.get("reader"))
    except Exception:  # noqa: BLE001 — never raises into the
        # signal path; the text alert still goes out
        return None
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
        # Symlink write-through: a planted link at the page path
        # (or any parent component) must not redirect the write
        # onto another file. Refuse, never follow.
        probe = out
        while True:
            if probe.is_symlink():
                return None
            if probe.parent == probe:
                break
            probe = probe.parent
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.is_symlink() or out.parent.is_symlink():
            return None
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                     | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(page)
        return out
    except (OSError, ValueError, TypeError):
        return None
