"""Evidence map surface: what carries measured weight, in plain words.

The per-playbook evidence map (execution/evidence_map.py) was
test-only — pinned against the registry, shown nowhere. This is
its one human surface, rendered as a section of the signal web
(the page a human already opens to read the verdict; /status in
Telegram is a condensed hub with no room for the whole
registry, and a CLI print is a surface nobody reads). One mechanism: this module
builds the model from the map itself and renders the section;
the signal web embeds it. No second copy of the facts exists —
playbook rows come from PLAYBOOK_EVIDENCE, census recorded-only
reasons from execution/census_reads.RECORDED_ONLY_REASONS (the
measurement's own verdicts), census vote lines from the same
measurement as recorded in census_reads' docstring.

Design provenance (DESIGN-FIRST; patterns adapted to vanilla
HTML/CSS — this page runs no React runtime):
- Audit Log, @skovhm, 21st.dev
  (https://21st.dev/@skovhm/components/audit-log) — compound
  list of events with filters and expandable per-event detail.
  Here: grouped evidence rows, each expanding to detector /
  authority / notes. Source sits behind a free account; the
  usage shape was read on the page.
- Data Table, @aadixc0de, 21st.dev
  (https://21st.dev/@aadixc0de/components/data-table) — typed
  columns with status badges. Here: the census table's
  votes / recorded-only badges.
- shadcn/ui Badge + Table, MIT (https://ui.shadcn.com) — the
  badge language the signal web already speaks.
- Mobbin dashboard patterns (verdict first, filter-context
  line, no wall of KPIs) — the section leads with its verdict
  sentence and counts, detail below.

Rules: verdict first; plain words; every state code explained
next to it; recorded-only is presented as a deliberate measured
state with its reason, never as missing; a group with no rows
is omitted, never rendered empty. Numbers are the map's own —
nothing is re-measured or invented here.
"""
from __future__ import annotations

import html

from ..execution.census_reads import RECORDED_ONLY_REASONS
from ..execution.evidence_map import evidence_map

#: Evidence state -> (badge words, plain-words meaning). A code
#: with no entry here is a bug, not a silent label. Order is the
#: reading order: measured first, then the states a reader must
#: not over-read, then the unremarkable rest.
STATES = {
    "measured": (
        "Measured",
        ("a number from a real replay on the MT5 export backs "
        "this playbook — the note carries it")),
    "unvalidated": (
        "Unvalidated",
        ("live on demo with no backtest and no win rate — "
        "forward performance is the measurement")),
    "does_not_reproduce": (
        "Does not reproduce",
        ("measured on this feed and it did not hold up — do "
        "not cite it as live evidence")),
    "uncertain": (
        "Open question",
        ("a flagged uncertainty, stated instead of resolved "
        "by guess")),
    "noted": (
        "Read the note",
        "live, with a boundary a reader must not over-read"),
    "plain": (
        "No special note",
        ("live; its detector reads its own timeframe and the "
        "shared inputs below do the rest")),
}

#: Census families that earned a judgment read, with the
#: measured shift (execution/census_reads.py docstring). Keys
#: must equal CENSUS_DECISION; a test pins that.  Empty since
#: the 2026-12-12 re-measure demoted premium/discount and the
#: named-candle taxonomy to recorded-only (failed confirmation
#: on the full inversion population).
CENSUS_VOTE_LINES: dict = {}

_FAMILY_WORDS = {
    "premium_discount": "Premium / discount",
    "named_candlestick_taxonomy": "Named candle patterns",
    "chart_patterns": "Chart patterns",
    "breaker_blocks": "Breaker blocks",
    "mitigation_blocks": "Mitigation blocks",
    "relative_strength": "Relative strength",
    "engulfing": "Engulfing candles",
    "internal_external_structure":
        "Internal / external structure",
}


def _state_of(row: dict) -> str:
    if not isinstance(row, dict):
        return "plain"
    notes = row.get("notes")
    notes = notes if isinstance(notes, str) else ""
    # Case/space-respelled notes are the same verdict: lowercase
    # "does not reproduce" read as a mere note (over-read).
    norm = " ".join(notes.upper().split())
    if "DOES NOT REPRODUCE" in norm:
        return "does_not_reproduce"
    if norm.startswith(("MEASURED", "REGISTERED")):
        return "measured"
    if norm.startswith("UNVALIDATED"):
        return "unvalidated"
    if "UNCERTAIN" in norm:
        return "uncertain"
    if norm:
        return "noted"
    return "plain"


def evidence_surface_model() -> dict:
    """The evidence section's model, built from the real map."""
    m = evidence_map()
    groups = []
    for code, (title, meaning) in STATES.items():
        members = [
            {"name": name, "route": row["route"],
             "detector": row["detector"],
             "authority": row["authority"],
             "notes": row["notes"]}
            for name, row in m["playbooks"].items()
            if _state_of(row) == code]
        if not members:
            continue
        groups.append({"code": code, "title": title,
                       "meaning": meaning,
                       "count": len(members),
                       "playbooks": members})
    census = (
        [{"family": f, "words": _FAMILY_WORDS.get(f, f),
          "state": "votes", "line": CENSUS_VOTE_LINES[f]}
         for f in m["census_decision"]]
        + [{"family": f, "words": _FAMILY_WORDS.get(f, f),
            "state": "recorded_only",
            "line": "recorded only, by measurement — "
                    + RECORDED_ONLY_REASONS.get(
                        f, "no recorded reason")}
           for f in m["census_evidence_only"]
           if f not in m["census_decision"]])
    total = sum(g["count"] for g in groups)
    counts = {g["code"]: g["count"] for g in groups}
    verdict_line = (
        f"{total} playbooks on the roster. "
        f"{counts.get('measured', 0)} carry a measured number, "
        f"{counts.get('unvalidated', 0)} are unvalidated, "
        f"{counts.get('does_not_reproduce', 0)} does not "
        f"reproduce on this feed. Of the census families, "
        f"{len(m['census_decision'])} vote in the judgment and "
        f"{len(m['census_evidence_only'])} are recorded only — "
        f"each by measurement, with the reason below.")
    return {
        "verdict_line": verdict_line,
        "total": total,
        "groups": groups,
        "census": census,
        "shared_decision_inputs": m["shared_decision_inputs"],
        "shared_management_only": m["shared_management_only"],
    }


def _rows(value) -> list:
    return [r for r in value[:1000] if isinstance(r, dict)] \
        if isinstance(value, (list, tuple)) else []


def _text(value) -> str:
    # Only real text renders: numbers/bool/objects stringified
    # ("nan", "inf", a 5000-digit int crash) are absent data.
    if not isinstance(value, str):
        return ""
    clean = "".join(c if c.isprintable() else " " for c in value)
    return html.escape(clean[:4096])


def render_evidence_section(model) -> str:
    """The section HTML for an evidence_surface_model dict.

    Total on a degenerate model: a missing/junk section reads as
    its named absence, never a KeyError blanking the page (the
    live /evidence route serves this directly).
    """
    if not isinstance(model, dict):
        model = {}
    _v = model.get("verdict_line")
    verdict = _v if isinstance(_v, str) and _v else \
        "Evidence map: no measurement on this page."
    out = [(f'<p class="reader-verdict">{_text(verdict)}</p>')]
    # Census first: what votes, what is recorded only and why.
    rows = []
    for c in _rows(model.get("census")):
        if c.get("state") not in ("votes", "recorded_only"):
            continue  # junk state is not a measured state
        badge = ("votes" if c.get("state") == "votes"
                 else "recorded only")
        cls = "agree" if c.get("state") == "votes" else "missing"
        rows.append(
            f"<tr><td>{_text(c.get('words'))}</td>"
            f'<td><span class="pillstate {cls}">{badge}</span></td>'
            f"<td>{_text(c.get('line'))}</td></tr>")
    if rows:
        out.append(
            '<div class="mut" style="margin-top:12px">Census '
            "families — recorded on every evaluation; only the "
            "measured ones vote. Recorded only is a deliberate "
            "measured state, not a gap.</div>"
            '<div class="tblwrap"><table class="reader ev-census">'
            "<thead><tr><th>Family</th><th>State</th>"
            "<th>Why — the measurement</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>")
    else:
        out.append(
            '<div class="mut" style="margin-top:12px">'
            "No census families on this page.</div>")
    # Playbooks grouped by evidence state, expandable detail
    # (the Audit Log shape: summary row, detail on open).
    for g in _rows(model.get("groups")):
        items = []
        for p in _rows(g.get("playbooks")):
            note = (f'<p><b>Note:</b> {_text(p.get("notes"))}</p>'
                    if p.get("notes") else "")
            items.append(
                f'<details class="ev-row"><summary>'
                f'<b>{_text(p.get("name"))}</b> '
                f'<span class="mut">· {_text(p.get("route"))}'
                f"</span></summary>"
                f'<div class="ev-detail">'
                f'<p><b>What it reads:</b> '
                f'{_text(p.get("detector"))}</p>'
                f'<p><b>Who may order:</b> '
                f'{_text(p.get("authority"))}</p>{note}'
                f"</div></details>")
        if not items:
            continue  # an empty group is omitted, never a header
        count = len(items)  # the rows shown are the count
        out.append(
            f'<div class="mut" style="margin-top:14px">'
            f'<b>{_text(g.get("title"))}</b> · {count} — '
            f'{_text(g.get("meaning"))}</div>'
            + "".join(items))
    def _items(value) -> str:
        if not isinstance(value, (list, tuple)):
            return ""
        return "".join(f"<li>{_text(v)}</li>"
                       for v in value[:1000]
                       if isinstance(v, str))

    shared = _items(model.get("shared_decision_inputs"))
    mgmt = _items(model.get("shared_management_only"))
    out.append(
        '<div class="mut" style="margin-top:14px"><b>Shared '
        "decision inputs</b> — what the trigger path adds beyond "
        "any one detector, so it is never credited to a single "
        f'playbook:</div><ul class="ev-list">{shared}</ul>'
        '<div class="mut"><b>Management only</b> — never entry '
        f'evidence:</div><ul class="ev-list">{mgmt}</ul>')
    return "\n".join(out)
