"""Signal web: the web home for GoldenSwing's signal verdict.

The signal candidates, the verdict and the status hub had no web home
at all — the live path to a human was Telegram (/status + cards) and
the web surfaces were the TV pages, the terminal and the reader chart.
This module is that home: one self-contained HTML page (vendored
Lightweight Charts, inlined — no network, no React, no Tailwind)
rendering the engine's REAL signal data:

- verdict first (TAKE / HOLD, from the finished candidates' own R),
- candidate cards grouped by outcome, in plain words,
- the status hub (last price, ATR, RSI, per-timeframe trend/regime),
- the chart shell: Paul's 1H chart as the primary view, with fib,
  named session levels, volume and RSI — the alert trio and the
  journal trade chart draw none of those (AUDIT.md §CHARTS).

Design provenance (DESIGN-FIRST — real code read, not screenshots;
each pattern adapted to vanilla JS/CSS because these pages run no
React runtime; the adaptation keeps the design's look and behaviour,
not its framework):

- Finance Dashboard Workspace, @wrapcoders, 21st.dev
  (https://21st.dev/@wrapcoders/components/finance-dashboard-workspace)
  — the shell: header with an active-route pill, a max-width
  workspace in a rounded bordered frame, KPI sparklines, flow chart,
  breakdown. Its quick-transfer / wallet routes have no honest
  mapping on a read-only signal page and were NOT ported; only the
  layout language was taken. Component source sits behind a free
  account; the usage code was read on the page.
- Stocks Dashboard, Moumen Soliman / UI TripleD, MIT
  (https://21st.dev/@moumensoliman/components/stocks-dashboard-shadcnui,
  source https://ui.tripled.work/r/stocks-dashboard-shadcnui.json,
  repo https://github.com/moumen-soliman/uitripled — MIT)
  — summary status cards (staggered entry, AA-contrast gain/loss
  colours), the holdings table, and the click-through detail dialog
  (headline figures + definition list). Here: status cards become
  the verdict metrics, the holdings table becomes the candidate
  table, the dialog becomes the per-trade detail.
- Magic UI Bento Grid, MIT (https://magicui.design/r/bento-grid.json)
  — 3-column grid, auto rows, hero card spanning columns, hover lift
  with a CTA reveal.
- Magic UI Number Ticker, MIT
  (https://magicui.design/r/number-ticker.json) — spring count-up
  to the target number, tabular numerals. Ported with a rAF spring
  (same damping/stiffness feel) instead of motion/react.
- Magic UI Magic Card, MIT (https://magicui.design/r/magic-card.json)
  — pointer-tracking spotlight: a radial gradient follows the
  pointer, colouring the card border.
- Magic UI Border Beam, MIT (https://magicui.design/r/border-beam.json)
  — a beam of light travelling along the border (offset-path rect,
  6 s linear loop). Used on the data-freshness pill only, and only
  while the data is fresh.
- Performance Stats Bento, @wrapcoders, 21st.dev
  (https://www.21st.md/@wrapcoders/components/performance-stats-bento)
  — asymmetric split KPI bento: editorial summary + timeframe
  switcher + three tabular metric cards. The verdict hero follows
  it: verdict words left, timeframe switcher right, three metric
  cards below.
- MAHORAGA trading dashboard HUD (design reference only, not code)
  (https://deepwiki.com/vladchatware/trade.vlad.chat/7-dashboard-ui)
  — 12-column grid, HeaderBar with market status, AccountPanel,
  PositionsPanel with sparklines, SignalsPanel, ActivityFeed,
  SignalResearchPanel, HUD CSS variables, read-only by design.
- Tremor KPI cards + BarList, Apache-2.0 (blocks MIT)
  (https://tremor.so) — the status-hub KPI cards and the outcome
  bar list (counts by outcome, drawn as bars).
- shadcn/ui Card + Badge + Table, MIT (https://ui.shadcn.com) —
  the candidate table rows grouped by outcome with outcome badges.
- Mobbin dashboard patterns (https://mobbin.com/blog/
  what-good-dashboard-design-looks-like and the derived shell
  rules) — the dashboard leads with what to care about (the
  verdict), metric widgets carry a filter-context line, no
  wall-of-KPIs.

NOT ported, and why (a weak copy is worse than no copy):
- Aceternity 3D Card — a tilt effect is decoration on numbers;
  it would dress the verdict up without saying more.
- Aceternity Bento Grid — the same job Magic UI's bento already
  does, and its licence is contested (MIT claims vs a custom
  source-available licence with no LICENSE file on record).
- Dribbble trading shots (e.g. Shakuro's stock-trading platform)
  — images only, no code; look reference, never a port.

Data contract: ``build_signal_web_model`` takes the engine's own
measurements — frames per timeframe and the playbook's candidate
outcomes — and nothing else. Numbers are never re-rounded in the
model (display rounds to 2dp; the full precision rides in the
embedded JSON). A group with no candidates is omitted entirely,
never rendered as an empty row. Every outcome code is explained
in plain words next to it. The page says what the data is: a
replay on the named export, never live, never a live expectation.

Scope boundary: this module builds a chart SHELL around the
existing measurements (``charts.structure``, ``rsi_wilder``). It
does NOT touch the chart model internals (``signal_model.py``
study kinds, ``engine.py``) — those belong to the later CHARTS
slice.
"""
from __future__ import annotations

import html
import math
import numbers
import re
from pathlib import Path

import pandas as pd

from ..features.divergence import rsi_wilder
from .safe_json import clean_bar_dicts, dumps_for_html
from .structure import (
    label_swings,
    measure_workspace,
    mtf_state,
    swing_points,
    volatility_regime,
)

_ASSETS = Path(__file__).resolve().parent / "assets"
_LWC_BUNDLE = _ASSETS / "lightweight-charts.standalone.production.js"

#: Timeframes the chart shell can switch between (H1 first: Paul's
#: 1H chart is the primary view).
CHART_TFS = ("H1", "M15", "M30", "H4")
#: Bars on each chart (the recent history a trader reads).
MAX_BARS = 200
#: RSI period (Paul's chart: RSI below, 14).
RSI_PERIOD = 14
#: Fib fractions (Paul's chart: fib 0–1.2).
FIB_FRACS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.2)

#: Outcome code -> (group title, plain-words meaning). A code with
#: no entry here is a bug, not a silent label.
OUTCOMES = {
    "target": ("Reached the target",
               "the trade paid in full — price reached the target"),
    "stop": ("Hit the stop",
             "the level failed — price hit the stop first"),
    "timeout": ("Ran out of time",
                "neither target nor stop before the clock ran out"),
    "invalidation": ("Idea cancelled",
                     ("the level broke the other way, so the idea "
                      "was cancelled before it could pay")),
    "open": ("Still running",
             "the trade has not finished yet"),
}

#: Verdict rule, stated plainly so the verdict is checkable: the
#: route earns on this replay when it averages at least +0.50R per
#: finished trade, wins at least half its trades, and banks at
#: least 1.5R for every 1R it loses. Anything else is HOLD.
VERDICT_MIN_EXP = 0.5
VERDICT_MIN_WIN_RATE = 0.5
VERDICT_MIN_PF = 1.5
#: A finished trade beyond +/-100R is corrupt data, not a result
#: (1e9R earned TAKE). String/bool R is likewise absent.
MAX_ABS_R = 100.0
#: Intake/display bounds: an unbounded candidate list froze the
#: page build and the rendered table.
MAX_CANDIDATES = 100_000
MAX_GROUP_ROWS = 2_000
MAX_COUNT = 10_000_000
_FINISHED = ("target", "stop", "timeout", "invalidation")


def _exact(value):
    """Exact finite float or None: bool/str/bytes, 10**400 and
    absurd magnitudes are absent, never a measurement."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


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


def _wilder_atr(frame) -> float:
    """ATR(14) is already inside volatility_regime's return."""
    return float(volatility_regime(frame)["atr"])


def _fib_from_swings(h1_frame):
    """Fib 0–1.2 from the last H1 swing high and swing low.

    Returns (levels, anchor_note): levels are (frac, price) pairs;
    the anchor note names the two swings in plain words. An empty
    frame, or fewer than one high and one low, yields ([], note) —
    never an invented fib.
    """
    swings = label_swings(swing_points(h1_frame))
    highs = [s for s in swings if s["kind"] == "high"]
    lows = [s for s in swings if s["kind"] == "low"]
    if not highs or not lows:
        return [], "no swing high and low to anchor a fib on"
    hi, lo = highs[-1], lows[-1]
    span = hi["price"] - lo["price"]
    if span <= 0:
        return [], "the last swings do not span a range"
    levels = [(f, lo["price"] + f * span) for f in FIB_FRACS]
    note = (f"from the {hi['label']} high {hi['price']:,.2f} "
            f"({hi['ts']}) to the {lo['label']} low {lo['price']:,.2f} "
            f"({lo['ts']})")
    return levels, note


def _chart_tf_model(frame, *, tf: str) -> dict:
    """Bars + volume + RSI(14) for one timeframe's chart.

    RSI is computed on the CLEANED bars' closes and timestamped
    with their times: computing it on raw closes while bars were
    deduped/corrupt-dropped misaligned every RSI point and could
    emit duplicate times LWC throws on."""
    bars = []
    try:
        tail = frame.iloc[-MAX_BARS:] if frame is not None \
            and len(frame) else None
    except Exception:  # noqa: BLE001 — junk frame, no bars
        tail = None
    if tail is not None:
        try:
            rows = list(tail.iterrows())
        except Exception:  # noqa: BLE001
            rows = []
        for ts, row in rows:
            t = _ts_of(ts)
            if t is None:
                continue
            try:
                vals = [_exact(row[k]) for k in
                        ("open", "high", "low", "close")]
                vol = _exact(row.get("volume", 0.0))
            except Exception:  # noqa: BLE001, S112 — corrupt bar
                continue
            if any(v is None for v in vals):
                continue
            bars.append({
                "time": t, "open": vals[0], "high": vals[1],
                "low": vals[2], "close": vals[3],
                "volume": vol if vol is not None and vol > 0 else 0.0,
            })
    bars = clean_bar_dicts(bars)
    rsi = []
    if len(bars) > RSI_PERIOD:
        try:
            closes = [b["close"] for b in bars]
            values = rsi_wilder(closes, RSI_PERIOD)
            rsi = [{"time": b["time"], "value": round(float(v), 1)}
                   for b, v in zip(bars[-len(values):], values)
                   if _exact(v) is not None]
        except Exception:  # noqa: BLE001 — no RSI measured
            rsi = []
    return {"tf": tf, "bars": bars, "rsi": rsi,
            "last_close": bars[-1]["close"] if bars else None,
            "last_time": bars[-1]["time"] if bars else None}


def _frame_of(frames, tf):
    """A usable frame or None: junk frames dict / junk frame
    values degrade to the named absence, never crash the model."""
    if not isinstance(frames, dict):
        return None
    frame = frames.get(tf)
    if frame is None or not hasattr(frame, "iloc") \
            or not hasattr(frame, "columns"):
        return None
    try:
        if not {"open", "high", "low", "close"} <= set(frame.columns):
            return None
        len(frame)
    except Exception:  # noqa: BLE001
        return None
    return frame


def build_signal_web_model(*, frames, candidates, symbol="XAUUSD",
                           playbook="levels_h4", as_of=None,
                           reader=None, coverage=None) -> dict:
    """The signal-web model from the engine's own measurements.

    ``frames`` is TF -> closed bars (at least H1; M15/M30/H4 feed
    the chart switcher and the status hub). ``candidates`` is the
    playbook's finished outcome rows — dicts with bar, time, entry,
    stop, target, atr, r, reason, hold — as produced by the
    playbook's own ``candidates()`` (see
    ``build_signal_web_from_export``). No row is invented, no
    number re-rounded.
    """
    rows = [dict(c) for c in candidates[:MAX_CANDIDATES]
            if isinstance(c, dict)] \
        if isinstance(candidates, (list, tuple)) else []
    # Corrupt numerics are absent, never a verdict: a NaN r rendered
    # "+nanR" and an inf r earned TAKE (web2 lane). Non-finite
    # fields sanitize to None; rows whose r is corrupt are excluded
    # from the finished-trade math and counted, never judged.
    for c in rows:
        for key in ("entry", "stop", "target", "atr", "r"):
            c[key] = _exact(c.get(key))
        if c["r"] is not None and abs(c["r"]) > MAX_ABS_R:
            c["r"] = None  # absurd R is corrupt, never a verdict
    rows.sort(key=lambda c: str(c.get("time", "")))
    # Only a KNOWN finished reason closes a trade: an unknown /
    # missing reason with a fat r earned TAKE while appearing in
    # no outcome group — judged nowhere, counted everywhere.
    closed = [c for c in rows if c.get("reason") in _FINISHED
              and c.get("r") is not None]
    corrupt_closed = sum(
        1 for c in rows
        if c.get("reason") != "open"
        and (c.get("reason") not in _FINISHED
             or c.get("r") is None))
    n = len(closed)
    wins = [c for c in closed if c["r"] > 0]
    gross_win = sum(c["r"] for c in wins)
    gross_loss = -sum(c["r"] for c in closed if c["r"] <= 0)
    total_r = sum(c["r"] for c in closed)
    exp = total_r / n if n else 0.0
    win_rate = len(wins) / n if n else 0.0
    # No losing trade: PF is undefined (None), never inf — inf
    # rode the model and rendered as a measured infinity.
    pf = gross_win / gross_loss if gross_loss > 0 else None
    verdict = ("TAKE" if (n >= 10 and exp >= VERDICT_MIN_EXP
                          and win_rate >= VERDICT_MIN_WIN_RATE
                          and (pf is None or pf >= VERDICT_MIN_PF))
               else "HOLD")
    if verdict == "TAKE":
        verdict_line = (
            f"This route earns on the replay: {n} finished trades, "
            f"{len(wins)} winners, +{total_r:.2f}R in total — "
            f"+{exp:.2f}R per trade on average, {win_rate:.0%} winners, "
            + ("no losing trade." if pf is None
               else f"{pf:.2f}R banked for every 1R lost."))
    elif n == 0:
        verdict_line = ("No finished trade to judge the route on — "
                        "nothing has closed yet.")
    elif n < 10:
        verdict_line = (
            f"Only {n} finished trades — too few to judge the route "
            f"on (the rule needs at least 10). What they show: "
            f"{total_r:+.2f}R in total, {exp:+.2f}R per trade on "
            f"average, {win_rate:.0%} winners.")
    else:
        verdict_line = (
            f"This route does not earn on the replay: {n} finished "
            f"trades, {total_r:+.2f}R in total, {exp:+.2f}R per trade "
            f"on average, {win_rate:.0%} winners. Hold — do not take "
            f"the next signal on this route's word alone.")
    if corrupt_closed:
        verdict_line += (
            f" {corrupt_closed} finished row(s) carried a corrupt "
            f"result and were excluded, never judged.")
    # Groups by outcome, in the order a trader reads them; a group
    # with no candidates is left out entirely.
    groups = []
    for code in ("target", "stop", "timeout", "invalidation", "open"):
        members = [c for c in rows if c.get("reason") == code]
        if not members:
            continue
        title, meaning = OUTCOMES[code]
        groups.append({
            "code": code, "title": title, "meaning": meaning,
            "count": len(members),
            "total_r": sum(c["r"] for c in members
                           if c.get("r") is not None),
            "candidates": members[-MAX_GROUP_ROWS:],
        })
    # Status hub: each timeframe's own measured state, from its own
    # bars — trend from its own swings, regime from its own ATR.
    hub = []
    for tf in ("H1", "M15", "M30", "H4", "D1"):
        frame = _frame_of(frames, tf)
        if frame is None or not len(frame):
            hub.append({"tf": tf, "available": False,
                        "reason": "no bars in this export"})
            continue
        try:
            st = mtf_state(frame, tf=tf)
            last_close = _exact(frame["close"].iloc[-1])
            atr = _exact(_wilder_atr(frame))
            if not isinstance(st, dict) or last_close is None:
                raise ValueError("unmeasurable frame")
        except Exception:  # noqa: BLE001 — named absence
            hub.append({"tf": tf, "available": False,
                        "reason": "bars not measurable"})
            continue
        hub.append({
            "tf": tf, "available": True,
            "trend": st.get("trend", "unknown"),
            "regime": st.get("regime", "unknown"),
            "last_close": last_close,
            "atr": atr,
            "last_ts": st.get("last_ts"),
            "bars": len(frame),
        })
    # Standing reader state (Paul reader): per-TF bias/phase +
    # majority from the same TFReader the live trigger path uses.
    # A TF absent from the export reads missing, never invented.
    # This is the status hub's one-line standing state; the reader
    # evidence section below carries the reader_surface model the
    # caller measured (``reader`` parameter) — two honest shapes,
    # never conflated.
    try:
        from ..live.tf_reader import TFReader
        reader_state = TFReader(
            frames if isinstance(frames, dict) else {}).summary()
    except Exception as exc:  # noqa: BLE001 — honest failure line
        reader_state = {"available": False, "per_tf": {},
                        "majority": 0, "votes": {1: 0, -1: 0},
                        "line": f"reader: read failed "
                                f"({type(exc).__name__}: {exc})"}
    h1 = _frame_of(frames, "H1")
    try:
        fib, fib_note = ([], "no H1 bars to anchor a fib on") \
            if h1 is None or not len(h1) else _fib_from_swings(h1)
    except Exception:  # noqa: BLE001
        fib, fib_note = [], "fib not measurable on these bars"
    fib = [(f, p) for f, p in fib
           if _exact(f) is not None and _exact(p) is not None] \
        if isinstance(fib, (list, tuple)) else []
    rsi_last = None
    h1_chart = _chart_tf_model(h1, tf="H1") if h1 is not None else None
    if h1_chart and h1_chart["rsi"]:
        rsi_last = h1_chart["rsi"][-1]["value"]
    # Named session levels on the H1 chart, measured on H1's own
    # bars (the terminal's reference set: candles, named levels,
    # the expected path — nothing else rides by default).
    workspace = None
    if h1 is not None and len(h1):
        try:
            workspace = measure_workspace(h1)
        except Exception:  # noqa: BLE001
            workspace = None
    if not isinstance(workspace, dict):
        workspace = None
    charts = {}
    for tf in CHART_TFS:
        frame = _frame_of(frames, tf)
        if frame is not None:
            charts[tf] = h1_chart if tf == "H1" and h1_chart \
                else _chart_tf_model(frame, tf=tf)
    if not as_of:
        m5 = _frame_of(frames, "M5")
        src = m5 if m5 is not None and len(m5) else h1
        try:
            as_of = str(src.index[-1]) if src is not None \
                and len(src) else ""
        except Exception:  # noqa: BLE001
            as_of = ""
    h1_atr = None
    if h1 is not None and len(h1):
        try:
            h1_atr = _exact(_wilder_atr(h1))
        except Exception:  # noqa: BLE001
            h1_atr = None
    return {
        "symbol": symbol, "playbook": playbook, "as_of": as_of,
        "verdict": verdict, "verdict_line": verdict_line,
        "summary": {"n": n, "wins": len(wins), "total_r": total_r,
                    "expectancy": exp, "win_rate": win_rate,
                    "profit_factor": pf},
        "groups": groups,
        "r_sequence": [c["r"] for c in rows
                       if c.get("r") is not None][-5000:],
        "hub": hub,
        "reader_line": (reader_state or {}).get("line")
        or "reader: not measured in this export",
        "h1": {"atr": h1_atr,
               "rsi": rsi_last,
               "last_close": h1_chart["last_close"]
               if h1_chart else None},
        "fib": [{"frac": f, "price": p} for f, p in fib],
        "fib_note": fib_note,
        "session_levels": [lv for lv in
                           (workspace or {}).get("session_levels")
                           or [] if isinstance(lv, dict)]
        if workspace else [],
        "expected_path": (workspace or {}).get("expected_path")
        if workspace and isinstance(
            workspace.get("expected_path"), dict) else None,
        "charts": charts,
        "candidate_count": len(rows),
        # The Paul reader's evidence (live/reader_surface.py model),
        # measured by the reader itself — never re-measured here.
        # None = the reader did not run; the page says so plainly.
        "reader": reader,
        # The evidence map (execution/evidence_map.py) on its one
        # human surface — built from the map itself, never copied.
        "evidence": _evidence_model(),
        # Coverage depth, route slice (execution/coverage_depth):
        # where in the day this route constructs candidates and
        # what they earned there.  A caller-measured full report
        # wins; otherwise measured here from the candidate rows
        # themselves — never invented.
        "coverage": coverage if coverage is not None
        else _route_coverage(rows),
    }


def _route_coverage(rows) -> dict:
    from ..execution.coverage_depth import candidate_sessions
    return candidate_sessions(rows)


_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoldenSwing — Signal Web</title>
<style>
/* Signal Web's own face: HUD-dark (MAHORAGA), serif display type.
   This surface never copies the Games/Arena font or the dashboard's
   system-ui-everywhere look. */
:root{
  --hud-bg:#0b0e13; --hud-panel:#12161f; --hud-panel-2:#171c28;
  --hud-border:#2a3242; --hud-text:#e6e9ef; --hud-muted:#9aa3b2;
  --hud-accent:#38bdf8; --hud-gold:#f0b90b; --hud-up:#34c487; --hud-dn:#ef5350;
  --hud-beam-from:#f0b90b; --hud-beam-to:#7c3aed;
  --font-display:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
  --font-body:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  --font-num:ui-monospace,"SF Mono",SFMono-Regular,Menlo,monospace;
}
*{box-sizing:border-box}
body{margin:0;background:var(--hud-bg);color:var(--hud-text);font-family:var(--font-body);font-size:14px;line-height:1.45}
a{color:var(--hud-accent)}
header.topbar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;
  padding:12px 20px;border-bottom:1px solid var(--hud-border);background:var(--hud-panel)}
.brand{font-family:var(--font-display);font-size:22px;font-weight:700;letter-spacing:.02em}
.brand span{color:var(--hud-gold)}
.pill{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--hud-border);border-radius:999px;
  padding:5px 12px;font-size:13px;color:var(--hud-muted);background:var(--hud-panel-2)}
.pill b{color:var(--hud-text)}
.pill.route{background:rgba(56,189,248,.12);color:var(--hud-accent);border-color:rgba(56,189,248,.4)}
/* Magic UI Border Beam, ported: a beam of light travels the pill's border (offset-path rect, 6s loop). */
.pill.beam{position:relative;overflow:visible}
.pill.beam::after{content:"";position:absolute;inset:-1px;border-radius:999px;pointer-events:none;
  width:44px;height:14px;offset-path:rect(0 auto auto 0 round 999px);
  background:linear-gradient(90deg,var(--hud-beam-from),var(--hud-beam-to),transparent);
  animation:beam 6s linear infinite}
@keyframes beam{from{offset-distance:0%}to{offset-distance:100%}}
main{max-width:1280px;margin:0 auto;padding:16px 20px 32px}
/* Finance Workspace shell: a rounded bordered workspace holding the page. */
.shell{border:1px solid var(--hud-border);border-radius:24px;background:var(--hud-panel);padding:16px}
@media (max-width:720px){.shell{border-radius:16px;padding:10px}}
/* MAHORAGA 12-column grid. */
.grid12{display:grid;grid-template-columns:repeat(12,1fr);gap:14px}
.span8{grid-column:span 8}.span4{grid-column:span 4}.span12{grid-column:span 12}
@media (max-width:900px){.span8,.span4{grid-column:span 12}}
/* Magic UI Bento Grid, ported: 3-col grid, hero spans, hover lift + CTA reveal. */
.bento{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.bento .hero{grid-column:span 2}
@media (max-width:900px){.bento{grid-template-columns:1fr}.bento .hero{grid-column:span 1}}
/* Magic UI Magic Card, ported: pointer-tracking spotlight border. */
.card{position:relative;overflow:hidden;border-radius:14px;border:1px solid var(--hud-border);
  background:linear-gradient(var(--hud-panel) 0 0) padding-box,
    radial-gradient(220px circle at var(--mx,50%) var(--my,50%),var(--hud-accent),var(--hud-border) 100%) border-box;
  background-color:var(--hud-panel);padding:16px;transition:transform .25s ease,box-shadow .25s ease}
.card:hover{transform:translateY(-2px);box-shadow:0 12px 32px rgba(0,0,0,.45)}
.card h2{font-family:var(--font-display);font-size:19px;margin:0 0 4px}
.card h3{font-family:var(--font-display);font-size:17px;margin:0 0 4px}
.card .mut{color:var(--hud-muted);font-size:13px}
.card .cta{display:inline-flex;margin-top:10px;color:var(--hud-accent);font-size:13px;font-weight:600;
  background:none;border:0;padding:0;cursor:pointer}
.card .cta:hover{text-decoration:underline}
.verdict{font-family:var(--font-display);font-size:44px;line-height:1;margin:2px 0 6px}
.verdict.take{color:var(--hud-up)}.verdict.hold{color:var(--hud-gold)}
.metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:12px}
.metric{border:1px solid var(--hud-border);border-radius:10px;padding:10px 12px;background:var(--hud-panel-2)}
.metric .lbl{font-size:12px;color:var(--hud-muted)}
.metric .val{font-family:var(--font-num);font-size:22px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:2px}
.metric .val.up{color:var(--hud-up)}.metric .val.dn{color:var(--hud-dn)}
.metric .note{font-size:12px;color:var(--hud-muted)}
/* Tremor BarList, ported: outcome counts as bars. */
.barlist{margin-top:8px}
.barlist .row{display:grid;grid-template-columns:150px 1fr 52px;gap:8px;align-items:center;margin:7px 0;font-size:13px}
.barlist .bar{height:8px;border-radius:99px;background:var(--hud-panel-2);overflow:hidden}
.barlist .bar i{display:block;height:100%;border-radius:99px}
.barlist .n{text-align:right;font-family:var(--font-num)}
/* Status hub KPI cards (Stocks Dashboard status cards, ported). */
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:12px}
.kpi{border:1px solid var(--hud-border);border-radius:10px;padding:10px 12px;background:var(--hud-panel-2)}
.kpi .lbl{font-size:12px;color:var(--hud-muted)}
.kpi .val{font-family:var(--font-num);font-size:17px;font-weight:700;font-variant-numeric:tabular-nums}
table.hub{width:100%;border-collapse:collapse;font-size:13px}
table.hub td{padding:5px 0;border-bottom:1px solid var(--hud-border)}
table.hub td:last-child{text-align:right;font-family:var(--font-num)}
.up{color:var(--hud-up)}.dn{color:var(--hud-dn)}
/* Reader evidence: MTF bias table (MTF Candle Bias Table shape) in
   this surface's HUD language. */
table.reader{width:100%;border-collapse:collapse;font-size:13px;margin-top:10px}
table.reader th{font-size:12px;color:var(--hud-muted);font-weight:500;text-align:left;
  padding:6px 8px;border-bottom:1px solid var(--hud-border)}
table.reader td{padding:6px 8px;border-bottom:1px solid var(--hud-border);
  font-family:var(--font-num);font-variant-numeric:tabular-nums}
table.reader td:first-child{font-weight:700}
.pillstate{display:inline-block;border-radius:999px;padding:2px 9px;font-size:12px;font-family:var(--font-body)}
.pillstate.agree{background:rgba(52,196,135,.16);color:var(--hud-up)}
.pillstate.conflict{background:rgba(239,83,80,.16);color:var(--hud-dn)}
.pillstate.neutral{background:rgba(240,185,11,.16);color:var(--hud-gold)}
.pillstate.missing{background:rgba(154,163,178,.2);color:var(--hud-muted)}
.reader-verdict{font-family:var(--font-display);font-size:19px;margin:4px 0 6px}
.reader-lines p{margin:4px 0}
/* Evidence map section (Audit Log expandable rows + Data Table badges). */
table.ev-census td{font-family:var(--font-body)}
details.ev-row{border-bottom:1px solid var(--hud-border);padding:6px 8px}
details.ev-row summary{cursor:pointer;font-size:13px}
details.ev-row summary b{font-family:var(--font-num)}
.ev-detail{padding:4px 0 6px 14px;font-size:13px;color:var(--hud-muted)}
.ev-detail p{margin:4px 0}.ev-detail b{color:var(--hud-text)}
ul.ev-list{margin:6px 0 12px;padding-left:18px;font-size:13px;color:var(--hud-muted)}

/* Coverage: KPI strip (21st KPI Stat Card shape) + Tremor CategoryBar
   (share of candidates) + Tremor Tracker (one cell per session, day
   order, blind cells named) + Tremor DeltaBar (total R from zero). */
.cov-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}
.cov-kpi{border:1px solid var(--hud-border);border-radius:10px;padding:10px 12px;background:var(--hud-panel-2)}
.cov-kpi .lbl{font-size:12px;color:var(--hud-muted)}
.cov-kpi .val{font-family:var(--font-num);font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}
.cov-kpi .note{font-size:12px;color:var(--hud-muted)}
.cov-kpi.blind .val{color:var(--hud-gold)}
.catbar{display:flex;height:14px;border-radius:99px;overflow:hidden;background:var(--hud-panel-2);margin:6px 0 8px}
.catbar i{display:block;height:100%}
.catlegend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12px;color:var(--hud-muted);margin-bottom:14px}
.catlegend b{color:var(--hud-text);font-family:var(--font-num);font-weight:600}
.catlegend .dot{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:6px}
.tracker{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:8px;margin:12px 0 14px}
.tracker .cell{border:1px solid var(--hud-border);border-radius:10px;padding:9px 11px;background:var(--hud-panel-2)}
.tracker .cell .name{font-size:12px;color:var(--hud-muted)}
.tracker .cell .n{font-family:var(--font-num);font-size:18px;font-weight:700;font-variant-numeric:tabular-nums}
.tracker .cell .sub{font-size:12px;color:var(--hud-muted)}
.tracker .cell.blind{border-style:dashed;background:transparent}
.tracker .cell.blind .n{color:var(--hud-gold);font-size:14px;font-family:var(--font-body)}
.deltabar{position:relative;height:8px;border-radius:99px;background:var(--hud-panel-2);min-width:90px}
.deltabar::before{content:"";position:absolute;left:50%;top:-2px;bottom:-2px;width:1px;background:var(--hud-border)}
.deltabar i{position:absolute;top:0;height:100%;border-radius:99px}
td .share{color:var(--hud-muted);font-size:12px}
/* Chart shell. */
.tfbar{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 10px}
button.tf,button.flt{border:1px solid var(--hud-border);border-radius:999px;padding:7px 14px;font-size:13px;
  background:var(--hud-panel-2);color:var(--hud-text);cursor:pointer}
button.tf.on,button.flt.on{background:var(--hud-gold);color:#111;border-color:var(--hud-gold);font-weight:700}
button.tf:hover,button.flt:hover{border-color:var(--hud-accent)}
#chart{height:420px;width:100%}
#chart canvas{border-radius:8px}
.legend{font-size:12px;color:var(--hud-muted);margin-top:8px}
.legend b{color:var(--hud-text)}
/* Candidate table (shadcn Table + Stocks Dashboard holdings table, ported). */
.tblwrap{overflow-x:auto}
table.cands{width:100%;min-width:760px;border-collapse:collapse;font-size:13px}
table.cands caption{text-align:left;color:var(--hud-muted);font-size:12px;padding-bottom:6px}
table.cands th{font-size:12px;color:var(--hud-muted);font-weight:500;text-align:right;padding:8px 10px;
  border-bottom:1px solid var(--hud-border);white-space:nowrap}
table.cands th:first-child,table.cands td:first-child{text-align:left}
table.cands td{padding:9px 10px;text-align:right;border-bottom:1px solid var(--hud-border);
  font-family:var(--font-num);font-variant-numeric:tabular-nums;white-space:nowrap}
table.cands tbody tr{cursor:pointer}
table.cands tbody tr:hover{background:rgba(56,189,248,.07)}
.badge{display:inline-block;border-radius:999px;padding:2px 9px;font-size:12px;font-family:var(--font-body)}
.badge.target{background:rgba(52,196,135,.16);color:var(--hud-up)}
.badge.stop{background:rgba(239,83,80,.16);color:var(--hud-dn)}
.badge.timeout{background:rgba(240,185,11,.16);color:var(--hud-gold)}
.badge.invalidation{background:rgba(154,163,178,.2);color:var(--hud-muted)}
.badge.open{background:rgba(56,189,248,.16);color:var(--hud-accent)}
.grouphead td{font-family:var(--font-body)!important;font-weight:700;background:var(--hud-panel-2);text-align:left!important}
dialog{background:var(--hud-panel);color:var(--hud-text);border:1px solid var(--hud-border);border-radius:14px;
  max-width:520px;width:calc(100vw - 40px);padding:20px}
dialog::backdrop{background:rgba(0,0,0,.6)}
dialog h3{font-family:var(--font-display);margin:0 0 2px}
dialog dl{display:grid;grid-template-columns:1fr 1fr;gap:10px 20px;margin:16px 0;border-top:1px solid var(--hud-border);padding-top:14px}
dialog dt{font-size:12px;color:var(--hud-muted)}
dialog dd{margin:2px 0 0;font-family:var(--font-num);font-size:16px;font-weight:600}
dialog .close{border:1px solid var(--hud-border);border-radius:999px;padding:8px 16px;background:var(--hud-panel-2);
  color:var(--hud-text);cursor:pointer;font-size:13px}
footer{color:var(--hud-muted);font-size:12px;margin-top:18px;line-height:1.6}
footer b{color:var(--hud-text)}
@media (prefers-reduced-motion:reduce){
  .card{transition:none}.pill.beam::after{animation:none;display:none}
}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">GoldenSwing <span>· Signal Web</span></div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <span class="pill route">Active view: <b>Signals</b></span>
    <span class="pill">Symbol: <b>%%SYMBOL%%</b></span>
    <span class="pill beam" title="The data below comes from an exported replay, not a live feed.">Data: <b>exported replay — last bar %%AS_OF%% UTC</b></span>
  </div>
</header>
<main>
<div class="shell">
<div class="grid12">
  <section class="span12 bento">
    <div class="card hero" data-spot>
      <div class="mut">Verdict — %%PLAYBOOK%% route, %%N%% finished trades</div>
      <div class="verdict %%VERDICT_CLASS%%">%%VERDICT%%</div>
      <p style="margin:0">%%VERDICT_LINE%%</p>
      <div class="metrics">
        <div class="metric"><div class="lbl">Average per trade</div>
          <div class="val %%EXP_CLASS%%"><span class="ticker" data-value="%%EXP%%" data-decimals="2" data-suffix="R">0</span></div>
          <div class="note">expectancy — R won or lost per trade, on average</div></div>
        <div class="metric"><div class="lbl">Total</div>
          <div class="val %%TOTAL_CLASS%%"><span class="ticker" data-value="%%TOTAL_R%%" data-decimals="2" data-suffix="R">0</span></div>
          <div class="note">all finished trades added up</div></div>
        <div class="metric"><div class="lbl">Winners</div>
          <div class="val"><span class="ticker" data-value="%%WIN_PCT%%" data-decimals="0" data-suffix="%">0</span></div>
          <div class="note">%%WINS%% of %%N%% finished trades won · profit factor %%PF%%</div></div>
      </div>
      <div style="margin-top:12px"><div class="mut">Running total, trade by trade (R)</div>
      <canvas id="spark" width="640" height="64" style="width:100%;height:64px;display:block"></canvas></div>
      <p class="mut" style="margin:10px 0 0">A replay on the %%AS_OF%% export — what the route did, not what it will do live.</p>
    </div>
    <div class="card" data-spot>
      <h2>Status hub</h2>
      <div class="mut">XAUUSD, measured on each timeframe's own bars</div>
      <div class="kpis" style="margin-top:12px">
        <div class="kpi"><div class="lbl">Last price (H1)</div><div class="val"><span class="ticker" data-value="%%LAST_CLOSE%%" data-decimals="2">0</span></div></div>
        <div class="kpi"><div class="lbl">ATR (14, H1)</div><div class="val"><span class="ticker" data-value="%%H1_ATR%%" data-decimals="2">0</span></div></div>
        <div class="kpi"><div class="lbl">RSI (14, H1)</div><div class="val"><span class="ticker" data-value="%%H1_RSI%%" data-decimals="0">0</span></div></div>
      </div>
      <table class="hub">
        %%HUB_ROWS%%
      </table>
      <div class="mut" style="margin-top:10px">Reader — %%READER_LINE%%</div>
      <div class="barlist">%%OUTCOME_BARS%%</div>
    </div>
  </section>
  <section class="span8 card" data-spot>
    <h2>Chart — 1-hour, the primary view</h2>
    <div class="mut">Paul's 1H chart first; switch timeframe below. Fib, named session levels, volume and RSI — the pieces the alert charts never draw.</div>
    <div class="tfbar" id="tfbar" style="margin-top:12px">%%TF_BUTTONS%%</div>
    <div id="chart"></div>
    <div class="legend">%%FIB_NOTE%% · %%LEVEL_NOTE%%</div>
  </section>
  <section class="span4 card" data-spot>
    <h2>How the trades ended</h2>
    <div class="mut">Grouped by outcome — only groups with trades in them are shown.</div>
    %%GROUP_CARDS%%
  </section>
  <section class="span12 card" data-spot>
    <h2>What the reader sees — every timeframe, read on its own chart</h2>
    <div class="mut">The Paul reader's evidence at the last bar of the export: per-timeframe bias, confluence at the zone, the entry decision and whether the idea still holds. The same measurement the engine journals at fire time — not a second opinion measured beside it.</div>
    %%READER_SECTION%%
  </section>
  <section class="span12 card" data-spot>
    <h2>What carries weight — the evidence map</h2>
    <div class="mut">Which playbooks carry a measured number, which are unvalidated, and which census families vote versus stay recorded only — each by measurement, with the reason. Open a playbook for what it reads and who may order.</div>
    %%EVIDENCE_SECTION%%
  </section>
  <section class="span12 card" data-spot>
    <h2>Always ready — where in the day this route actually fires</h2>
    <div class="mut">Session coverage measured from the route's own candidates (Asia, London, the overlap, New York, off-hours — DST-aware). A session with no candidate is named, not hidden: abstaining there cannot hide behind the win rate.</div>
    %%COVERAGE_SECTION%%
  </section>
  <section class="span12 card" data-spot>
    <h2>Every finished trade</h2>
    <div class="mut">Pick a row for the full detail. R is the result in units of risk: +2.00R means the trade banked twice what it risked.</div>
    <div class="tfbar" id="fltbar" style="margin-top:12px">%%FILTER_BUTTONS%%</div>
    <div class="tblwrap"><table class="cands">
      <caption>%%TABLE_CAPTION%%</caption>
      <thead><tr><th>Time (UTC)</th><th>Entry</th><th>Stop</th><th>Target</th><th>ATR</th><th>Result</th><th>Held (bars)</th><th>Outcome</th></tr></thead>
      <tbody id="cands-body">%%CAND_ROWS%%</tbody>
    </table></div>
  </section>
</div>
</div>
<footer>
  <b>Designs ported, with licences:</b> Finance Dashboard Workspace — @wrapcoders, 21st.dev (layout language) ·
  Stocks Dashboard — Moumen Soliman / UI TripleD, MIT (status cards, holdings table, detail dialog) ·
  Magic UI Bento Grid, Number Ticker, Magic Card, Border Beam — MIT ·
  Performance Stats Bento — @wrapcoders, 21st.dev (verdict hero) ·
  MAHORAGA trading HUD — DeepWiki design reference (12-column grid, status hub) ·
  Tremor KPI cards + BarList — Apache-2.0 (blocks MIT) · shadcn/ui Card + Badge + Table — MIT ·
  Mobbin dashboard patterns (verdict first, no wall of KPIs) · Tremor CategoryBar + Tracker + DeltaBar (coverage share, session strip, total-R bars) · KPI Stat Card — @emiralbayrak038, 21st.dev (coverage KPI strip) · Audit Log — @skovhm, 21st.dev (expandable evidence rows) · Data Table — @aadixc0de, 21st.dev (status badges).<br>
  <b>Data:</b> %%DATA_LINE%% Numbers are unchanged from the playbook's own outcome records; display rounds to 2 decimals.
  The fib is anchored on the last H1 swings; session levels are measured on H1's own bars. Volume here is MT5 tick volume — activity, not traded contracts.
</footer>
</main>
<dialog id="dlg"><div id="dlg-body"></div><button class="close" onclick="document.getElementById('dlg').close()">Close</button></dialog>
<script type="application/json" id="sw-model">%%MODEL_JSON%%</script>
<script>%%LWC%%</script>
<script>
const MODEL = JSON.parse(document.getElementById('sw-model').textContent);
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;
/* Magic UI Magic Card, ported: the spotlight follows the pointer. */
document.querySelectorAll('[data-spot]').forEach(el=>{
  el.addEventListener('pointermove',e=>{const r=el.getBoundingClientRect();
    el.style.setProperty('--mx',(e.clientX-r.left)+'px'); el.style.setProperty('--my',(e.clientY-r.top)+'px');});
});
/* Magic UI Number Ticker, ported: spring count-up (rAF, critically-damped feel). */
document.querySelectorAll('.ticker').forEach(el=>{
  const target=parseFloat(el.dataset.value), dec=parseInt(el.dataset.decimals||'0',10), suf=el.dataset.suffix||'';
  const fmt=v=>v.toLocaleString('en-US',{minimumFractionDigits:dec,maximumFractionDigits:dec})+(suf?''+suf:'');
  if(REDUCED||!isFinite(target)){el.textContent=fmt(isFinite(target)?target:0);return;}
  const t0=performance.now(), dur=900;
  const step=t=>{const k=Math.min(1,(t-t0)/dur), e=1-Math.pow(1-k,3);
    el.textContent=fmt(target*e); if(k<1) requestAnimationFrame(step);};
  requestAnimationFrame(step);
});
/* R sparkline: cumulative R, trade by trade (MAHORAGA PositionsPanel sparkline). */
(function(){const cv=document.getElementById('spark'); if(!cv) return;
  const g=cv.getContext('2d'), seq=MODEL.r_sequence||[]; if(!seq.length) return;
  let cum=0; const pts=seq.map(v=>cum+=v); const W=cv.width,H=cv.height;
  const lo=Math.min(0,...pts), hi=Math.max(0,...pts), span=(hi-lo)||1;
  const X=i=>8+i*(W-16)/Math.max(1,pts.length-1), Y=v=>H-6-((v-lo)/span)*(H-12);
  g.strokeStyle='#9aa3b2'; g.setLineDash([3,3]); g.beginPath(); g.moveTo(0,Y(0)); g.lineTo(W,Y(0)); g.stroke(); g.setLineDash([]);
  g.strokeStyle=pts[pts.length-1]>=0?'#34c487':'#ef5350'; g.lineWidth=2; g.beginPath();
  pts.forEach((v,i)=>{i?g.lineTo(X(i),Y(v)):g.moveTo(X(i),Y(v));}); g.stroke();
  g.fillStyle=g.strokeStyle; g.beginPath(); g.arc(X(pts.length-1),Y(pts[pts.length-1]),3,0,7); g.fill();
})();
/* Chart shell: H1 primary, LWC candles + volume + RSI pane + fib + session levels. */
let chart=null, candle=null, vol=null, rsiSeries=null, fibLines=[];
function drawChart(tf){
  const wrap=document.getElementById('chart');
  if(chart){chart.remove(); chart=null;}
  const data=MODEL.charts[tf]; if(!data||!data.bars.length){wrap.textContent='No bars for '+tf+' in this export.';return;}
  chart=LightweightCharts.createChart(wrap,{layout:{background:{color:'#12161f'},textColor:'#9aa3b2'},
    grid:{vertLines:{color:'#1c2330'},horzLines:{color:'#1c2330'}},width:wrap.clientWidth,height:420,
    timeScale:{timeVisible:true,secondsVisible:false}});
  candle=chart.addSeries(LightweightCharts.CandlestickSeries,{upColor:'#34c487',downColor:'#ef5350',
    wickUpColor:'#34c487',wickDownColor:'#ef5350',priceFormat:{type:'price',precision:2,minMove:0.01}});
  candle.setData(data.bars);
  vol=chart.addSeries(LightweightCharts.HistogramSeries,{priceFormat:{type:'volume'},priceScaleId:'vol'});
  vol.setData(data.bars.map(b=>({time:b.time,value:b.volume,
    color:b.close>=b.open?'rgba(52,196,135,.45)':'rgba(239,83,80,.45)'})));
  chart.priceScale('vol').applyOptions({scaleMargins:{top:0.74,bottom:0.14}});
  chart.priceScale('right').applyOptions({scaleMargins:{top:0.06,bottom:0.28}});
  if((data.rsi||[]).length){
    rsiSeries=chart.addSeries(LightweightCharts.LineSeries,{color:'#38bdf8',lineWidth:1,
      priceScaleId:'rsi',priceFormat:{type:'price',precision:0,minMove:1}});
    rsiSeries.setData(data.rsi);
    rsiSeries.createPriceLine({price:70,color:'#ef5350',lineWidth:1,lineStyle:2,title:'70'});
    rsiSeries.createPriceLine({price:30,color:'#34c487',lineWidth:1,lineStyle:2,title:'30'});
    chart.priceScale('rsi').applyOptions({scaleMargins:{top:0.88,bottom:0}});
  }
  fibLines=[];
  if(tf==='H1'){
    (MODEL.fib||[]).forEach(f=>{ if(!f||!isFinite(f.price)) return;
      const lbl=f.frac===1.2?'1.2 ext':String(f.frac);
      fibLines.push(candle.createPriceLine({price:f.price,color:'#f0b90b',lineWidth:1,
        lineStyle:2,title:'fib '+lbl}));
    });
    (MODEL.session_levels||[]).forEach(l=>{
      if(!l) return;
      [[l.high,l.label_high,'#ef5350'],[l.low,l.label_low,'#34c487']]
      .forEach(([price,label,col])=>{
        if(typeof price!=='number'||!isFinite(price)) return;
        fibLines.push(candle.createPriceLine({price:price,color:col,
          lineWidth:1,lineStyle:0,
          title:(label||'level')+' '+price.toFixed(2)}));
      });
    });
  }
  chart.timeScale().fitContent();
}
document.querySelectorAll('#tfbar .tf').forEach(b=>b.addEventListener('click',()=>{
  document.querySelectorAll('#tfbar .tf').forEach(x=>x.classList.remove('on')); b.classList.add('on');
  drawChart(b.dataset.tf);
}));
drawChart('H1');
/* Candidate table: outcome filter buttons (counts on the button) + row dialog. */
const BODY=document.getElementById('cands-body');
function showGroup(code){
  BODY.querySelectorAll('tr[data-code]').forEach(tr=>{
    tr.style.display=(code==='all'||tr.dataset.code===code)?'':'none';});
  BODY.querySelectorAll('tr.grouphead').forEach(tr=>{
    const g=tr.dataset.group;
    tr.style.display=(code==='all'||code===g)?'':'none';});
  document.querySelectorAll('#fltbar .flt').forEach(x=>x.classList.toggle('on',x.dataset.code===code));
}
document.querySelectorAll('#fltbar .flt').forEach(b=>b.addEventListener('click',()=>showGroup(b.dataset.code)));
/* Bento group-card CTAs filter the same table. */
document.querySelectorAll('[data-filter]').forEach(b=>b.addEventListener('click',()=>{
  showGroup(b.dataset.filter);
  document.getElementById('cands-body').scrollIntoView({behavior:REDUCED?'auto':'smooth',block:'start'});
}));
BODY.addEventListener('click',e=>{
  const tr=e.target.closest('tr[data-code]'); if(!tr) return;
  const c=MODEL.groups.flatMap(g=>g.candidates).find(x=>String(x.time)===tr.dataset.time);
  if(!c) return;
  const g=MODEL.groups.find(g=>g.code===c.reason);
  const esc=x=>String(x==null?'':x).replace(/[&<>"']/g,
    ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const num=(v,d)=>v==null||!isFinite(Number(v))?'—':Number(v).toFixed(d);
  document.getElementById('dlg-body').innerHTML=
    '<h3>'+esc(c.time)+' UTC</h3><p class="mut" style="margin:0">'+(g?esc(g.title)+' — '+esc(g.meaning):'')+'</p>'+
    '<dl>'+
    '<div><dt>Entry</dt><dd>'+num(c.entry,2)+'</dd></div>'+
    '<div><dt>Stop</dt><dd>'+num(c.stop,2)+'</dd></div>'+
    '<div><dt>Target</dt><dd>'+num(c.target,2)+'</dd></div>'+
    '<div><dt>ATR at entry</dt><dd>'+num(c.atr,2)+'</dd></div>'+
    '<div><dt>Result</dt><dd>'+(c.r==null||!isFinite(Number(c.r))?'—':(Number(c.r)>=0?'+':'')+Number(c.r).toFixed(2)+'R')+'</dd></div>'+
    '<div><dt>Held</dt><dd>'+esc(c.hold)+' bars</dd></div></dl>';
  document.getElementById('dlg').showModal();
});
</script>
</body>
</html>
"""


def _evidence_model() -> dict:
    from .evidence_surface import evidence_surface_model
    return evidence_surface_model()


def _evidence_section(model: dict) -> str:
    from .evidence_surface import render_evidence_section
    return render_evidence_section(model.get("evidence")
                                   or _evidence_model())


def _num(value, default=0.0) -> float:
    v = _exact(value)
    return default if v is None else v


def _count(value) -> int:
    """A display count, capped: 1e18 / 10**400 rendered as a
    measured count (and overflowed float())."""
    v = _exact(value)
    if v is None:
        return 0
    return max(0, min(MAX_COUNT, int(v)))


def _rows(value) -> list:
    return [r for r in value[:5000] if isinstance(r, dict)] \
        if isinstance(value, (list, tuple)) else []


def _esc(value) -> str:
    return html.escape(str(value)) if value is not None else ""


def _fmt(x, digits: int = 2) -> str:
    return f"{_num(x):,.{digits}f}"


def _hub_rows(model: dict) -> str:
    rows = []
    for h in _rows(model.get("hub")):
        if not h.get("available"):
            rows.append(f"<tr><td>{_esc(h.get('tf'))}</td>"
                        f"<td>No bars in this export</td></tr>")
            continue
        trend = h.get("trend")
        cls = "up" if trend == "up" else "dn" if trend == "down" else ""
        rows.append(
            f"<tr><td><b>{_esc(h.get('tf'))}</b> · "
            f"<span class=\"{cls}\">{_esc(trend)}</span> · "
            f"{_esc(h.get('regime'))}</td>"
            f"<td>{_fmt(h.get('last_close'))} · ATR "
            f"{_fmt(h.get('atr'))}</td></tr>")
    return "\n".join(rows)


def _outcome_bars(model: dict) -> str:
    groups = _rows(model.get("groups"))
    total = max(1, sum(_count(g.get("count")) for g in groups))
    colors = {"target": "#34c487", "stop": "#ef5350",
              "timeout": "#f0b90b", "invalidation": "#9aa3b2",
              "open": "#38bdf8"}
    rows = []
    for g in groups:
        pct = 100.0 * _count(g.get("count")) / total
        rows.append(
            f"<div class=\"row\"><span>{_esc(g.get('title'))}</span>"
            f"<span class=\"bar\"><i style=\"width:{pct:.0f}%;"
            f"background:{colors.get(g.get('code') if isinstance(g.get('code'), str) else '', '#9aa3b2')}\"></i></span>"
            f"<span class=\"n\">{_count(g.get('count'))}</span></div>")
    return ("<div class=\"mut\" style=\"margin-top:14px\">Outcomes — "
            "share of all trades</div>" + "\n".join(rows))


def _group_cards(model: dict) -> str:
    cards = []
    for g in _rows(model.get("groups")):
        total_r = _num(g.get("total_r"))
        sign = "+" if total_r >= 0 else ""
        cls = "up" if total_r >= 0 else "dn"
        cards.append(
            f"<div class=\"card\" data-spot style=\"margin-bottom:14px\">"
            f"<h3>{_esc(g.get('title'))} · {_count(g.get('count'))}</h3>"
            f"<div class=\"mut\">{_esc(g.get('meaning'))}</div>"
            f"<div style=\"margin-top:8px;font-family:var(--font-num);"
            f"font-size:18px\" class=\"{cls}\">{sign}"
            f"{total_r:.2f}R in total</div>"
            f"<button class=\"cta\" data-filter=\"{_esc(g.get('code'))}\">"
            f"Show these trades →</button></div>")
    return "\n".join(cards)


def _cand_rows(model: dict) -> str:
    out = []
    emitted = 0
    for g in _rows(model.get("groups")):
        code = _esc(g.get("code"))
        out.append(
            f"<tr class=\"grouphead\" data-group=\"{code}\">"
            f"<td colspan=\"8\">{_esc(g.get('title'))} — "
            f"{_count(g.get('count'))} trade(s) · "
            f"{_esc(g.get('meaning'))}</td></tr>")
        for c in _rows(g.get("candidates")):
            if emitted >= MAX_GROUP_ROWS:
                break
            emitted += 1
            r = _num(c.get("r"))
            cls = "up" if r >= 0 else "dn"
            out.append(
                f"<tr data-code=\"{code}\" "
                f"data-time=\"{_esc(c.get('time'))}\">"
                f"<td>{_esc(c.get('time'))}</td>"
                f"<td>{_fmt(c.get('entry'))}</td>"
                f"<td>{_fmt(c.get('stop'))}</td>"
                f"<td>{'—' if c.get('target') is None else _fmt(c.get('target'))}</td>"
                f"<td>{_fmt(c.get('atr'))}</td>"
                f"<td class=\"{cls}\">{r:+.2f}R</td>"
                f"<td>{_count(c.get('hold'))}</td>"
                f"<td><span class=\"badge {code}\">"
                f"{_esc(g.get('title'))}</span></td></tr>")
    return "\n".join(out)


def _reader_section(model: dict) -> str:
    """The reader evidence section, or its named absence."""
    reader = model.get("reader") if isinstance(model, dict) else None
    if not isinstance(reader, dict) or not reader.get("available"):
        line = (reader or {}).get(
            "verdict_line",
            "Reader: no measurement on this page.") \
            if isinstance(reader, dict) else \
            "Reader: no measurement on this page."
        return f'<p class="reader-verdict">{_esc(line)}</p>'
    state_word = {"agree": "agrees", "conflict": "fights it",
                  "neutral": "no direction", "missing": "no data"}
    rows = []
    for r in _rows(reader.get("rows")):
        poc = f"{_num(r.get('poc')):,.1f}" \
            if r.get("poc") is not None else "—"
        band = r.get("ote_band")
        ote = ("–".join(f"{_num(v):,.1f}" for v in band)
               if isinstance(band, (list, tuple)) and band else "—")
        bias_cls = ("up" if r.get("bias_word") == "long"
                    else "dn" if r.get("bias_word") == "short" else "")
        state = r.get("state") if isinstance(
            r.get("state"), str) else None
        rows.append(
            f"<tr><td>{_esc(r.get('tf'))}</td>"
            f"<td class=\"{bias_cls}\">{_esc(r.get('bias_word'))}</td>"
            f"<td>{_esc(r.get('phase') or '—')}</td>"
            f"<td><span class=\"pillstate {_esc(state)}\">"
            f"{_esc(state_word.get(state, state))}</span></td>"
            f"<td>{poc}</td><td>{ote}</td>"
            f"<td>{_esc(r.get('reaction') or '—')}</td></tr>")
    lines = "".join(
        f"<p>{_esc(reader[k])}</p>"
        for k in ("confluence_line", "entry_line", "validity_line")
        if reader.get(k))
    as_of = (f'<p class="mut">Read on closed bars as of '
             f"{_esc(reader.get('as_of'))} UTC.</p>"
             if reader.get("as_of") else "")
    return (
        f'<p class="reader-verdict">'
        f"{_esc(reader.get('verdict_line'))}</p>"
        f'<div class="reader-lines">{lines}</div>'
        f'<div class="tblwrap"><table class="reader"><thead><tr>'
        f"<th>Timeframe</th><th>Bias</th><th>Phase</th><th>State</th>"
        f"<th>Point of control</th><th>OTE band</th>"
        f"<th>Reaction at the level</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>{as_of}")


_SESSION_COLORS = {
    "asia": "#38bdf8", "london": "#f0b90b",
    "overlap": "#a78bfa", "newyork": "#34c487",
    "off": "#9aa3b2", "unknown": "#64748b",
}


def _coverage_section(model: dict) -> str:
    """Session coverage, design-first (round 5): verdict first
    (serif), a KPI strip, a Tremor CategoryBar of candidate
    share, a Tremor Tracker strip in day order (blind sessions
    named in place), then the exact table with a DeltaBar for
    total R. Presentation only — every number is the model's,
    unchanged; shares/widths are proportions of those numbers.
    Only present sessions get table rows; absent sessions
    collapse into the tracker cells + one named line."""
    cov = model.get("coverage") if isinstance(model, dict) else None
    if not isinstance(cov, dict) or not cov:
        return ('<p class="reader-verdict">Coverage: no '
                'measurement on this page.</p>')
    # Normalize once: every sink below reads plain/counts/total_r
    # directly, so junk here crashed or printed NaN in the table.
    sessions = [{
        **row,
        "plain": str(row.get("plain") or row.get("session") or ""),
        "candidates": _count(row.get("candidates")),
        "finished": _count(row.get("finished")),
        "total_r": _num(row.get("total_r")),
        "expectancy": (None if row.get("expectancy") is None
                       else _num(row.get("expectancy"))),
    } for row in _rows(cov.get("sessions"))]
    present = [s for s in sessions if s.get("present")]
    absent = cov.get("absent_sessions")
    absent = absent if isinstance(absent, (list, tuple)) else []
    total = sum(_count(s.get("candidates")) for s in sessions)
    finished = sum(_count(s.get("finished")) for s in sessions)
    canonical = [s for s in sessions
                 if isinstance(s.get("session"), str)
                 and s.get("session") in _SESSION_COLORS
                 and s.get("session") != "unknown"]
    present_canonical = sum(1 for s in canonical
                            if s.get("present"))
    verdict = (f'<p class="reader-verdict">'
               f"{html.escape(cov.get('verdict_line') or '')}</p>")

    # Tracker: every canonical session in day order, blind named.
    cells = []
    for s in canonical:
        name = html.escape(s["plain"])
        if s.get("present"):
            share = (100.0 * s["candidates"] / total
                     if total else 0.0)
            cells.append(
                f'<div class="cell" style="border-top:3px solid '
                f'{_SESSION_COLORS[s["session"]]}">'
                f'<div class="name">{name}</div>'
                f'<div class="n">{s["candidates"]}</div>'
                f'<div class="sub">candidates · {share:.0f}% '
                f'of the route</div></div>')
        else:
            cells.append(
                f'<div class="cell blind"><div class="name">'
                f'{name}</div><div class="n">blind</div>'
                f'<div class="sub">no candidate constructed'
                f'</div></div>')
    tracker = ""
    if cells:
        blind_names = ", ".join(
            s["plain"] for s in canonical
            if not s.get("present"))  # label escapes the whole attr
        label = html.escape(
            f"Session tracker: {present_canonical} of "
                 f"{len(canonical)} sessions have candidates"
                 + (f"; blind in {blind_names}" if blind_names
                    else ""))
        tracker = (f'<div class="tracker" role="img" '
                   f'aria-label="{label}">'
                   + "".join(cells) + "</div>")
    if not present:
        return verdict + tracker

    blind_note = ("none — every session fires" if not absent
                  else "named below, not hidden")
    kpis = (
        '<div class="cov-kpis">'
        f'<div class="cov-kpi"><div class="lbl">Sessions '
        f'with candidates</div><div class="val">'
        f'{present_canonical} of {len(canonical)}</div>'
        f'<div class="note">in day order below</div></div>'
        f'<div class="cov-kpi"><div class="lbl">Candidates'
        f'</div><div class="val">{total}</div>'
        f'<div class="note">constructed by this route</div>'
        f'</div>'
        f'<div class="cov-kpi"><div class="lbl">Finished'
        f'</div><div class="val">{finished}</div>'
        f'<div class="note">closed, so R is real</div></div>'
        f'<div class="cov-kpi{" blind" if absent else ""}">'
        f'<div class="lbl">Blind sessions</div>'
        f'<div class="val">{len(absent)}</div>'
        f'<div class="note">{blind_note}</div></div></div>')

    # CategoryBar: share of candidates, present sessions only.
    segs, legend = [], []
    for s in present:
        share = 100.0 * s["candidates"] / total if total else 0.0
        color = _SESSION_COLORS.get(
            s["session"] if isinstance(s.get("session"), str)
            else "", "#9aa3b2")
        segs.append(
            f'<i style="width:{share:.1f}%;background:{color}" '
            f'title="{html.escape(s["plain"])}: '
            f'{s["candidates"]} ({share:.0f}%)"></i>')
        legend.append(
            f'<span><span class="dot" style="background:'
            f'{color}"></span>{html.escape(s["plain"])} '
            f'<b>{s["candidates"]} · {share:.0f}%</b></span>')
    catbar = (
        '<div class="mut">Where the candidates come from — '
        'share of all candidates</div>'
        '<div class="catbar" role="img" aria-label="Candidate '
        'share by session">' + "".join(segs) + "</div>"
        '<div class="catlegend">' + "".join(legend) + "</div>")

    # Exact table; DeltaBar scales to the largest |total R|.
    max_abs = max((abs(s["total_r"]) for s in present),
                  default=0.0) or 1.0
    rows = []
    for s in present:
        exp = s.get("expectancy")
        cls = "up" if (exp or 0) >= 0 else "dn"
        share = 100.0 * s["candidates"] / total if total else 0.0
        width = 50.0 * abs(s["total_r"]) / max_abs
        side = "left:50%" if s["total_r"] >= 0 else \
            "right:50%"
        bar_color = "var(--hud-up)" if s["total_r"] >= 0 \
            else "var(--hud-dn)"
        rows.append(
            f"<tr><td>{html.escape(s['plain'])}</td>"
            f"<td>{s['candidates']} "
            f"<span class=\"share\">({share:.0f}%)</span></td>"
            f"<td>{s['finished']}</td>"
            f'<td><div class="deltabar" role="img" '
            f'aria-label="total {s["total_r"]:+.2f}R">'
            f'<i style="{side};width:{width:.1f}%;'
            f'background:{bar_color}"></i></div></td>'
            f"<td class=\"{cls}\">{s['total_r']:+.2f}R</td>"
            f"<td>{'—' if exp is None else f'{exp:+.2f}R'}</td>"
            f"</tr>")
    table = (
        '<div class="tblwrap"><table class="reader"><thead><tr>'
        "<th>Session</th><th>Candidates</th><th>Finished</th>"
        "<th>Total R, from zero</th><th>Total</th>"
        "<th>Per trade</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>")
    absent_line = ""
    if absent:
        from ..execution.coverage_depth import SESSION_PLAIN
        absent_line = (
            '<p class="mut">No candidate constructed in '
            + html.escape(", ".join(
                str(SESSION_PLAIN.get(s, s))
                if isinstance(s, str) else str(s) for s in absent))
            + " — blind there on this replay.</p>")
    return verdict + kpis + catbar + tracker + table + absent_line


def build_signal_web_page(model) -> str:
    """The self-contained signal-web page for a model dict.

    Total on a degenerate model (absent sections read as their
    named absence, numbers finite or zero) and single-pass
    placeholder substitution: sequential ``str.replace`` let a
    payload string containing e.g. ``%%N%%`` be rewritten by a
    later replacement — placeholder injection corrupting the
    embedded model JSON.
    """
    if not isinstance(model, dict):
        model = {}
    lwc = _LWC_BUNDLE.read_text(encoding="utf-8")
    summary = model.get("summary")
    s = summary if isinstance(summary, dict) else {}
    h1_raw = model.get("h1")
    h1 = h1_raw if isinstance(h1_raw, dict) else {}
    groups = _rows(model.get("groups"))
    candidate_count = _count(model.get("candidate_count"))
    playbook = _esc(model.get("playbook"))
    as_of = _esc(model.get("as_of"))
    exp = _num(s.get("expectancy"))
    total_r = _num(s.get("total_r"))
    pf = _exact(s.get("profit_factor"))
    pf_text = "—" if pf is None else f"{pf:.2f}"
    levels = model.get("session_levels")
    fib_note = ("Fib 0–1.2 " + _esc(model.get("fib_note"))
                if model.get("fib") else "No fib: " +
                _esc(model.get("fib_note")))
    values = {
        "MODEL_JSON": dumps_for_html(model, separators=(",", ":")),
        "LWC": lwc,
        "SYMBOL": _esc(model.get("symbol")),
        "PLAYBOOK": playbook,
        "AS_OF": as_of,
        "N": str(_count(s.get("n"))),
        "WINS": str(_count(s.get("wins"))),
        "VERDICT": _esc(model.get("verdict")),
        "VERDICT_CLASS": "take" if model.get("verdict") == "TAKE"
                         else "hold",
        "VERDICT_LINE": _esc(model.get("verdict_line")),
        "EXP": f"{exp:.2f}",
        "EXP_CLASS": "up" if exp >= 0 else "dn",
        "TOTAL_R": f"{total_r:.2f}",
        "TOTAL_CLASS": "up" if total_r >= 0 else "dn",
        "WIN_PCT": f"{100.0 * _num(s.get('win_rate')):.0f}",
        "PF": pf_text,
        "LAST_CLOSE": f"{_num(h1.get('last_close')):.2f}"
                      if h1.get("last_close") is not None else "0",
        "H1_ATR": f"{_num(h1.get('atr')):.2f}"
                  if h1.get("atr") is not None else "0",
        "H1_RSI": f"{_num(h1.get('rsi')):.0f}"
                  if h1.get("rsi") is not None else "0",
        "HUB_ROWS": _hub_rows(model),
        "READER_LINE": _esc(model.get("reader_line")
                            or "reader: not measured in this export"),
        "READER_SECTION": _reader_section(model),
        "EVIDENCE_SECTION": _evidence_section(model),
        "COVERAGE_SECTION": _coverage_section(model),
        "OUTCOME_BARS": _outcome_bars(model),
        "GROUP_CARDS": _group_cards(model),
        "CAND_ROWS": _cand_rows(model),
        "TF_BUTTONS": "".join(
            f"<button class=\"tf{' on' if tf == 'H1' else ''}\" "
            f"data-tf=\"{tf}\">{tf}</button>" for tf in CHART_TFS),
        "FILTER_BUTTONS": "".join(
            [(f"<button class=\"flt on\" data-code=\"all\">All "
              f"({candidate_count})</button>")] +
            [f"<button class=\"flt\" data-code=\"{_esc(g.get('code'))}\">"
             f"{_esc(g.get('title'))} ({_count(g.get('count'))})</button>"
             for g in groups]),
        "TABLE_CAPTION": (
            f"{candidate_count} trades from the {playbook} route, "
            f"grouped by outcome, oldest first inside each group."),
        "FIB_NOTE": fib_note,
        "LEVEL_NOTE": (f"{len(levels)} named session level(s) drawn"
                       if isinstance(levels, (list, tuple)) and levels
                       else "no named session level measured"),
        "DATA_LINE": (
            f"Replay of the {playbook} route on the export ending "
            f"{as_of} UTC — {candidate_count} trades, "
            f"{_count(s.get('n'))} finished. "),
    }
    return re.sub(r"%%([A-Z0-9_]+)%%",
                  lambda m: values.get(m.group(1), m.group(0)),
                  _PAGE_TEMPLATE)


def load_export_frames(export_dir) -> dict:
    """TF -> closed bars from a gs-mt5-export directory.

    The export stitches monthly chunks and repeats the
    month-boundary bar verbatim (exact duplicate rows, one
    stamp): one instant is one bar, so duplicates keep the
    last read and the clock is sorted — a duplicated clock
    otherwise reads as corrupt downstream (the backtest
    harness refuses it, zeroing every candidate outcome)
    and double-counts the boundary bar in scans."""
    frames = {}
    for tf in ("M5", "M15", "M30", "H1", "H4", "D1"):
        path = Path(export_dir) / f"mt5-{tf}-20251201-20261211.csv"
        if not path.exists():
            path = next(Path(export_dir).glob(f"mt5-{tf}-*.csv"), None)
        if path is None:
            continue
        frame = pd.read_csv(path, parse_dates=["time"],
                            index_col="time")
        frames[tf] = frame[
            ~frame.index.duplicated(keep="last")].sort_index()
    return frames


def build_signal_web_from_export(export_dir, *, out_path,
                                playbook="levels_h4") -> tuple:
    """Run the playbook on the fresh export and write the page.

    The candidates come from the playbook's own ``candidates()``
    on the export's frames — the same recorded-decision path as
    the route-fix remeasurement — never from fixtures. Returns
    (out_path, model).
    """
    from ..playbooks.base import EngineContext
    from ..playbooks.levels_h4 import LevelsH4SupBuyPlaybook

    frames = load_export_frames(export_dir)
    if "M15" not in frames or "H4" not in frames:
        raise ValueError("export needs at least M15 + H4 frames")
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(frames["H4"], "H4")
    ctx = EngineContext(df=frames["M15"], states=[], years=1.0,
                        instrument="XAUUSD")
    rows = []
    for c in pb.candidates(ctx):
        oc = c.outcome
        rows.append({
            "bar": int(oc.entry_index),
            "time": str(frames["M15"].index[oc.entry_index]),
            "entry": float(oc.signal.entry_ref),
            "stop": float(oc.signal.invalidation),
            "target": float(oc.signal.targets[0])
            if oc.signal.targets else None,
            "atr": float(oc.signal.atr),
            "r": float(oc.r_net),
            "reason": oc.exit_reason,
            "hold": int(oc.hold_bars),
        })
    # The reader's evidence on the same export: direction/level/stop
    # from the most recent candidate (the trade the page verdict is
    # about); no candidate -> direction 0, read against the majority.
    from ..live.reader_surface import measure_reader_on_frames, reader_surface_model
    reader_frames = dict(frames)
    for tf in ("H2", "M30", "M3", "M1"):
        extra = next(Path(export_dir).glob(f"mt5-{tf}-*.csv"), None)
        if extra is not None and tf not in reader_frames:
            reader_frames[tf] = pd.read_csv(
                extra, parse_dates=["time"], index_col="time")
    last = rows[-1] if rows else {}
    direction = (1 if float(last["entry"]) > float(last["stop"])
                 else -1) if last else 0
    reader_data = measure_reader_on_frames(
        reader_frames, direction=direction,
        level=float(last["entry"]) if last else None,
        stop=float(last["stop"]) if last else None,
        playbook=playbook)
    as_of = str(frames["M15"].index[-1]) if len(frames["M15"]) else ""
    reader_model = reader_surface_model(
        reader_data, direction=direction, as_of=as_of)
    model = build_signal_web_model(frames=frames, candidates=rows,
                                   playbook=playbook,
                                   reader=reader_model)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_signal_web_page(model), encoding="utf-8")
    return out, model


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", required=True,
                    help="gs-mt5-export directory")
    ap.add_argument("--out", required=True, help="HTML file to write")
    args = ap.parse_args()
    path, model = build_signal_web_from_export(
        args.export, out_path=args.out)
    s = model["summary"]
    print(f"wrote {path}")
    print(f"verdict {model['verdict']}: n={s['n']} wins={s['wins']} "
          f"totalR={s['total_r']:+.2f} exp={s['expectancy']:+.3f} "
          f"PF={s['profit_factor']:.2f}"
          if s['profit_factor'] is not None else "PF=—")
