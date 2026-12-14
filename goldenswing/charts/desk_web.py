"""Desk web: the consolidated desk's web home.

The desk measured itself (coverage, participation, expectancy by
risk class and playbook, missed vs justified rejections — the
durable ledger) but a human could only see it as a PNG card or
Telegram lines. This page is that measurement as a surface:
verdict first, KPI strip, risk-class and playbook tables with
only rows that have something to say, missed/justified verdicts.

Design provenance (DESIGN-FIRST — hunted 2026-12-12, patterns
adapted to vanilla HTML/CSS, offline, no network):
- Shakuro, Financial Data & Analytics SaaS Dashboard, Dribbble
  (https://dribbble.com/shots/25933160-Financial-Data-Analytics-SaaS-Dashboard-UI-UX-Design)
  — hierarchy and scanning speed, calm supporting structure,
  restrained gain/loss colour, no aggressive contrast.
- Finhub Agency, Prop Firm Trader Dashboard, Dribbble
  (https://dribbble.com/shots/26965214-Prop-Firm-Trader-Dashboard)
  — risk/progress/rules where the eyes go first; "traders don't
  need more data, they need clear signals."
- Finance Dashboard Workspace, @wrapcoders, 21st.dev
  (https://21st.dev/@wrapcoders/components/finance-dashboard-workspace)
  — max-width workspace in a rounded bordered frame, KPI cards.
- Mobbin dashboard patterns (https://mobbin.com/blog/
  what-good-dashboard-design-looks-like) — lead with what to
  care about, no wall of KPIs, zero rows collapsed.

Per-surface font: this page speaks grotesque-sans (Sora / Inter
stack) with tabular numerals — distinct from the signal web's
serif display, the signal page's Roboto Mono terminal and the
live terminal's IBM Plex Mono.

Data contract: ``render_desk_web`` takes the desk ledger's own
``stats()`` dict and nothing else. Numbers are never re-derived;
display rounds, full precision rides in the embedded JSON. A
split with no closed trades is omitted, never an empty table.
Expectancy with no closes says so plainly, never 0.00R dressed
as a result.
"""
from __future__ import annotations

import html
import math

from .safe_json import dumps_strict

_CSS = """
:root{--bg:#0b0e13;--panel:#12161f;--edge:#232a38;--text:#e8ecf3;
--muted:#8b94a7;--up:#2fbf71;--down:#e5484d;--amber:#f5b544;
--font-display:"Sora","Inter","Segoe UI",system-ui,sans-serif;
--font-num:"Sora","Inter",system-ui,sans-serif}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font-family:var(--font-display);font-size:14px;line-height:1.45}
.wrap{max-width:1080px;margin:0 auto;padding:20px 16px 40px}
.frame{border:1px solid var(--edge);border-radius:16px;
background:var(--panel);padding:20px}
.brand{font-size:12px;letter-spacing:.18em;color:var(--amber);
font-weight:700}
.verdict{font-size:40px;line-height:1.05;font-weight:800;margin:6px 0}
.sub{color:var(--muted)}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
gap:12px;margin:18px 0}
.kpi{border:1px solid var(--edge);border-radius:12px;padding:12px}
.kpi .lab{font-size:11px;letter-spacing:.12em;color:var(--muted);
text-transform:uppercase}
.kpi .val{font-family:var(--font-num);font-size:24px;font-weight:700;
font-variant-numeric:tabular-nums;margin-top:2px}
.up{color:var(--up)}.down{color:var(--down)}
h2{font-size:17px;margin:22px 0 8px}
table{width:100%;border-collapse:collapse}
th,td{padding:7px 8px;border-bottom:1px solid var(--edge);
text-align:right;font-variant-numeric:tabular-nums}
th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-size:11px;letter-spacing:.1em;
text-transform:uppercase}
.foot{color:var(--muted);font-size:12px;margin-top:20px}
"""


def _num(value, default=0.0):
    """Exact finite float or the default: str/bytes/bool/NaN/inf,
    10**400 and absurd magnitudes (expectancy -1e308 rendered
    309 digits) are absent, never a verdict."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return default
    try:
        v = float(value)
    except OverflowError:
        return default
    return v if math.isfinite(v) and abs(v) <= 1e15 else default


def _count_or_none(value) -> int | None:
    """Exact count or None: absent/NaN/str/2.9/negative/huge is
    unknown, never 0 or a truncation dressed as measured."""
    v = _num(value, None)
    if v is None or v < 0 or v > 1_000_000_000 or v != int(v):
        return None
    return int(v)


def _count(value) -> int:
    return _count_or_none(value) or 0


def _rate(value):
    """A 0..1 rate or None: 500%/-100% are corrupt, not fact."""
    v = _num(value, None)
    return v if v is not None and 0.0 <= v <= 1.0 else None


def _cls(v: float) -> str:
    return "up" if v > 0 else "down" if v < 0 else ""


def _split_table(title: str, split) -> str:
    if not isinstance(split, dict):
        return ""
    rows = [(k, v) for k, v in sorted(
        split.items(), key=lambda kv: str(kv[0])[:128])
        if isinstance(v, dict) and _count_or_none(v.get("closed"))]
    rows = rows[:500]  # flood bound on rendered labels
    if not rows:
        return ""
    def _row(k, v):
        exp = _num(v.get("expectancy"), None)
        win = _rate(v.get("win_rate"))
        return (
            f"<tr><td>{html.escape(str(k)[:128])}</td>"
            f"<td>{_count_or_none(v.get('closed'))}</td>"
            f"<td class='{_cls(exp or 0.0)}'>"
            f"{'—' if exp is None else f'{exp:+.3f}R'}</td>"
            f"<td>{'—' if win is None else f'{win:.0%}'}</td></tr>")

    body = "".join(_row(k, v) for k, v in rows)
    return (f"<h2>{html.escape(title)}</h2><table><tr><th>Name</th>"
            f"<th>Closed</th><th>Expectancy</th><th>Win rate</th>"
            f"</tr>{body}</table>")


def _payload(obj, depth=0):
    """Bounded strict-JSON payload: huge ints/strings/labels
    flood-capped before embedding."""
    if depth > 8:
        return None
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, int):
        return obj if abs(obj) <= 10 ** 15 else None
    if isinstance(obj, float):
        return obj if math.isfinite(obj) and abs(obj) <= 1e15 else None
    if isinstance(obj, str):
        return obj[:512]
    if isinstance(obj, dict):
        return {str(k)[:128]: _payload(v, depth + 1)
                for k, v in list(obj.items())[:1000]}
    if isinstance(obj, (list, tuple)):
        return [_payload(v, depth + 1) for v in obj[:1000]]
    return None


def render_desk_web(stats: dict, *, day: str = "") -> str:
    """One self-contained HTML page from the desk ledger stats."""
    if not isinstance(stats, dict):
        stats = {}
    closed = _count_or_none(stats.get("closed"))
    exp = _num(stats.get("expectancy"), None)
    # Contradiction check: readable numbers that cannot all be
    # true (closed=0 beside a playbook split closing 3 and a
    # +1.5R expectancy; proposed > evaluated; participation
    # disagreeing with its own counts) must be NAMED, never
    # dressed as a verdict/KPI fact.
    contradictions = []
    evaluated = _count_or_none(stats.get("evaluated"))
    proposed = _count_or_none(stats.get("proposed"))
    missed = _count_or_none(stats.get("missed"))
    justified = _count_or_none(stats.get("justified"))
    part = _rate(stats.get("participation_rate"))
    if evaluated is not None and proposed is not None \
            and proposed > evaluated:
        contradictions.append("proposed exceeds evaluated")
    if evaluated is not None and missed is not None \
            and justified is not None \
            and missed + justified > evaluated:
        contradictions.append("missed + justified exceeds evaluated")
    if evaluated and proposed is not None and part is not None \
            and abs(part - proposed / evaluated) > 0.01:
        contradictions.append(
            "participation disagrees with proposed/evaluated")
    if closed == 0 and exp not in (None, 0.0):
        contradictions.append(
            "expectancy with no closed trades")
    for split_key in ("by_risk_class", "by_playbook"):
        split = stats.get(split_key)
        if closed is None or not isinstance(split, dict) or not split:
            continue
        counts = [_count_or_none(v.get("closed"))
                  for v in split.values() if isinstance(v, dict)]
        # A split may be partial (sum < closed is a shown
        # subset); sum > closed cannot be true at all.
        if counts and all(c is not None for c in counts) \
                and sum(counts) > closed:
            contradictions.append(
                f"{split_key} closed sum disagrees with closed")
    if contradictions:
        verdict = ("Desk stats contradict themselves ("
                   + "; ".join(contradictions)
                   + ") — numbers below are not trusted")
        vcls = ""
    elif closed is None and stats:
        # Partial stats with no readable closed count: unknown,
        # never 0.  (No stats at all is the empty-desk state;
        # its Closed KPI still dashes below.)
        verdict = "Closed trades unknown — desk is measuring"
        vcls = ""
    elif closed and exp is not None:
        verdict = (f"Desk expectancy {exp:+.3f}R "
                   f"over {closed} closed")
        vcls = _cls(exp)
    elif closed:
        # Closed trades but no measured expectancy: say so, never
        # +0.000R dressed as a result.
        verdict = (f"Desk closed {closed} — "
                   f"expectancy not measured")
        vcls = ""
    else:
        verdict = "No closed trades yet — desk is measuring"
        vcls = ""
    def _kpi_count(key):
        v = _count_or_none(stats.get(key))
        return "—" if v is None else f"{v}"

    kpis = [
        ("Evaluated", _kpi_count("evaluated")),
        ("Proposed", _kpi_count("proposed")),
        ("Participation", "—" if part is None else f"{part:.0%}"),
        ("Closed", "—" if closed is None else f"{closed}"),
        ("Missed", _kpi_count("missed")),
        ("Justified", _kpi_count("justified")),
    ]
    kpi_html = "".join(
        f"<div class='kpi'><div class='lab'>{lab}</div>"
        f"<div class='val'>{val}</div></div>"
        for lab, val in kpis)
    tables = (
        _split_table("Expectancy by risk class",
                     stats.get("by_risk_class") or {})
        + _split_table("Expectancy by playbook",
                       stats.get("by_playbook") or {}))
    payload = html.escape(dumps_strict(
        _payload(stats), sort_keys=True))
    day_line = (f" · {html.escape(str(day)[:64])}"
                if day else "")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GoldenSwing Desk</title><style>{_CSS}</style></head>
<body><div class="wrap"><div class="frame">
<div class="brand">GOLDENSWING · DESK{day_line}</div>
<div class="verdict {vcls}">{html.escape(verdict)}</div>
<div class="sub">Coverage and expectancy from the desk ledger —
what was evaluated, what was taken, what was missed.</div>
<div class="kpis">{kpi_html}</div>
{tables}
<div class="foot">Powered by Peacethefirst · ledger numbers,
never re-derived · <span hidden id="stats">{payload}</span></div>
</div></div></body></html>"""
