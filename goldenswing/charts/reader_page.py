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
import time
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
    clean = "".join(c if c.isprintable() else " "
                    for c in str.__str__(value))
    return " ".join(clean.split())[:cap]


def _price(value) -> float | None:
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        if isinstance(value, int):
            v = float(int.__int__(value))
        elif isinstance(value, float):
            v = float.__float__(value)
        elif type(value).__module__ in ("numpy", "fractions"):
            v = float(value)
        else:
            return None  # custom Real: lying __float__ refused
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and 0 < v <= _PRICE_CAP else None


def _field(read, name, default=None):
    if read is None:
        return default
    try:
        if isinstance(read, dict):
            return read.get(name, default)
        return getattr(read, name, default)
    except Exception:  # noqa: BLE001 — lying property, absent
        return default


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
        if isinstance(index_value, int):
            ts = int.__int__(index_value)
        elif type(index_value).__module__ == "numpy":
            ts = int(index_value)
        else:
            return None
    # A bar far in the future is not a live bar (2d tolerance
    # for broker clock offset, web5b).
    return ts if 0 <= ts <= min(
        4_102_444_800, int(time.time()) + 2 * 86400) else None


def _clean_reader(reader):
    """Whitelisted reader surface model or None (web5b).

    The raw reader_model rode the page JSON whole — extra keys
    (tokens, paths, megabyte blobs) crossed into a file the
    alert names.  Only the surface's own fields, bounded,
    survive; rows keep only their measured fields."""
    if not isinstance(reader, dict):
        return None
    reader = {k: reader.get(k) for k in (
        "available", "verdict_line", "confluence_line",
        "entry_line", "validity_line", "as_of", "rows")}
    rows = []
    raw_rows = reader.get("rows")
    for r in (raw_rows[:50] if isinstance(raw_rows, (list, tuple))
              else []):
        if not isinstance(r, dict):
            continue
        r = {k: r.get(k) for k in (
            "tf", "state", "bias_word", "phase", "poc",
            "ote_band", "reaction", "bars_count")}
        ote = r.get("ote_band")
        ote_band = None
        if isinstance(ote, (list, tuple)) and len(ote) == 2:
            lo, hi = _price(ote[0]), _price(ote[1])
            if lo is not None and hi is not None and hi > lo:
                ote_band = [lo, hi]
        bars_count = r.get("bars_count")
        rows.append({
            "tf": _text(r.get("tf"), 32),
            "state": r.get("state") if r.get("state") in (
                "agree", "conflict", "neutral", "missing") else "",
            "bias_word": _text(r.get("bias_word"), 64),
            "phase": _text(r.get("phase"), 64),
            "poc": _price(r.get("poc")),
            "ote_band": ote_band,
            "reaction": _text(r.get("reaction"), 128),
            "bars_count": (int.__int__(bars_count)
                           if isinstance(bars_count, int)
                           and not isinstance(bars_count, bool)
                           and 0 <= int.__int__(bars_count) <= 10 ** 7
                           else 0),
        })
    return {
        "available": reader.get("available") is True,
        "verdict_line": _text(reader.get("verdict_line"), 512),
        "confluence_line": _text(reader.get("confluence_line"), 512),
        "entry_line": _text(reader.get("entry_line"), 512),
        "validity_line": _text(reader.get("validity_line"), 512),
        "as_of": _text(reader.get("as_of"), 64),
        "rows": rows,
    }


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
                if isinstance(vol, bool):
                    vol = 0.0
                elif isinstance(vol, int):
                    vol = float(int.__int__(vol))
                elif isinstance(vol, float):
                    vol = float.__float__(vol)
                elif isinstance(vol, numbers.Real) and \
                        type(vol).__module__ in ("numpy", "fractions"):
                    vol = float(vol)
                else:
                    vol = 0.0
                if t is None or any(v is None for v in vals):
                    continue
                bar = {"time": t, "open": vals[0], "high": vals[1],
                       "low": vals[2], "close": vals[3],
                       "volume": vol if math.isfinite(vol)
                       and 0 < vol <= 1e12 else 0.0}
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
                frac = (float(int.__int__(raw_frac))
                        if isinstance(raw_frac, int)
                        and not isinstance(raw_frac, bool)
                        else float.__float__(raw_frac)
                        if isinstance(raw_frac, float) else None)
                price = _price(item[1])
            except (TypeError, ValueError, IndexError, KeyError,
                    OverflowError):
                continue
            if price is not None and frac is not None \
                    and math.isfinite(frac) and 0.0 <= frac <= 2.0 \
                    and all(f["frac"] != frac for f in fib):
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
                if t1 is None or t2 is None or t2 <= t1:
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
        if top is not None and bottom is not None and top > bottom:
            levels.append({"price": top, "label": "zone top",
                           "color": _LEVEL_COLORS["zone_top"]})
            levels.append({"price": bottom, "label": "zone bottom",
                           "color": _LEVEL_COLORS["zone_bottom"]})
    if entry is not None:
        levels.append({"price": entry, "label": "entry",
                       "color": _LEVEL_COLORS["entry"]})
    # Geometry must agree with direction (web5b): a long stop
    # above entry / target below it is corrupt geometry, never
    # drawn as the trade's levels.
    def _side_ok(price, *, stop_side):
        if direction == 0 or entry is None:
            return True
        if stop_side:
            return price < entry if direction > 0 else price > entry
        return price > entry if direction > 0 else price < entry
    # No direction (or no entry): stop/target sides are
    # unknowable — drawing them labels a guess as geometry.
    if direction == 0 or entry is None:
        stop, targets = None, []
    if stop is not None and _side_ok(stop, stop_side=True):
        levels.append({"price": stop, "label": "stop",
                       "color": _LEVEL_COLORS["stop"]})
    if isinstance(targets, (list, tuple)):
        _prev = entry
        for i, target in enumerate(targets[:_MAX_TARGETS]):
            price = _price(target)
            # Ladder legs must march away from entry: a closer /
            # duplicate later leg contradicts the ladder.
            if price is not None and _side_ok(price, stop_side=False) \
                    and _prev is not None and (
                        price > _prev if direction > 0
                        else price < _prev):
                _prev = price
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
        "reader": _clean_reader(reader_model),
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
    # Whitelist the embedded model (web5b): extra keys / blobs
    # a caller attached never ride the page file.
    from .safe_json import clean_bar_dicts as _clean_bars
    _bars = _clean_bars(model.get("bars"))[:500]
    # Deep whitelist: shallow dict filtering let extra keys
    # (token/path) inside level/fib/marker dicts ride the page.
    import re as _re
    def _color(v):
        return v if isinstance(v, str) and _re.fullmatch(
            r"#[0-9a-fA-F]{3,8}", v) else "#5a6472"
    def _epoch(v):
        return int.__int__(v) if isinstance(v, int) \
            and not isinstance(v, bool) \
            and 0 <= int.__int__(v) <= 4102444800 else None
    def _pt(v):
        if not isinstance(v, dict):
            return None
        t, price = _epoch(v.get("time")), _price(v.get("price"))
        return {"time": t, "price": price} \
            if t is not None and price is not None else None
    def _rows(key):
        v = model.get(key)
        return v if isinstance(v, (list, tuple)) else []
    _fib = []
    for f in _rows("fib")[:20]:
        if isinstance(f, dict) and _price(f.get("price")) is not None:
            frac = f.get("frac")
            frac = float.__float__(frac) if isinstance(frac, float) \
                else float(int.__int__(frac)) \
                if isinstance(frac, int) \
                and not isinstance(frac, bool) else None
            if frac is not None and math.isfinite(frac) \
                    and 0.0 <= frac <= 2.0:
                _fib.append({"frac": frac,
                             "price": _price(f.get("price"))})
    _trend = []
    for t in _rows("trendlines")[:20]:
        if isinstance(t, dict):
            p1, p2 = _pt(t.get("p1")), _pt(t.get("p2"))
            if p1 and p2 and p2["time"] > p1["time"]:
                _trend.append({"p1": p1, "p2": p2,
                               "color": _color(t.get("color")),
                               "label": _text(t.get("label"), 64)})
    _levels = [{"price": _price(lv.get("price")),
                "label": _text(lv.get("label"), 64),
                "color": _color(lv.get("color"))}
               for lv in _rows("levels")[:50]
               if isinstance(lv, dict)
               and _price(lv.get("price")) is not None]
    _rsi = []
    for r in _rows("rsi")[:500]:
        if isinstance(r, dict) and _epoch(r.get("time")) is not None:
            v = r.get("value")
            v = float.__float__(v) if isinstance(v, float) else None
            if v is not None and math.isfinite(v) and 0 <= v <= 100:
                _rsi.append({"time": _epoch(r.get("time")),
                             "value": v})
    _markers = []
    for mk in _rows("markers")[:50]:
        if isinstance(mk, dict) \
                and _epoch(mk.get("time")) is not None:
            _markers.append({
                "time": _epoch(mk.get("time")),
                "position": mk.get("position") if mk.get(
                    "position") in ("aboveBar", "belowBar",
                                    "inBar") else "aboveBar",
                "shape": mk.get("shape") if mk.get("shape") in (
                    "circle", "square", "arrowUp", "arrowDown")
                else "circle",
                "color": _color(mk.get("color")),
                "text": _text(mk.get("text"), 64)})
    model = {
        "symbol": _text(model.get("symbol"), 32),
        "tf": _text(model.get("tf"), 16),
        "title": _text(model.get("title"), 512),
        "note": _text(model.get("note"), 1024),
        "bars": _bars,
        "fib": _fib,
        "reader": _clean_reader(model.get("reader")),
        "trendlines": _trend,
        "levels": _levels,
        "rsi": _rsi,
        "markers": _markers,
    }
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
        # Hardlink write-through: truncating a multiply-linked
        # page path rewrites the other name's file (web5b).
        try:
            if out.exists() and out.stat().st_nlink > 1:
                return None
        except OSError:
            return None
        # FIFO/device/socket at the page path: opening it
        # write-only blocks forever (or writes to a device).
        import stat as _stat
        try:
            if out.exists() and not _stat.S_ISREG(
                    out.lstat().st_mode):
                return None
        except OSError:
            return None
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0), 0o644)
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(page)
        return out
    except (OSError, ValueError, TypeError):
        return None
