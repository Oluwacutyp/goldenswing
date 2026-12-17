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
import re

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
    notes = dict.get(row, "notes")
    # Canonical plain text (chart6b): a lying str subclass
    # claimed MEASURED while its content said the opposite,
    # and punctuation respellings ("does-not-reproduce") are
    # the same verdict.
    notes = str.__str__(notes) if isinstance(notes, str) else ""
    norm = " ".join(re.sub(
        r"[^A-Z0-9]+", " ", notes.upper()).split())
    if "DOES NOT REPRODUCE" in norm:
        return "does_not_reproduce"
    if norm.startswith("MEASURED"):
        # REGISTERED alone is not a measurement (chart6b).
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
    if isinstance(value, list):
        items = list.__getitem__(value, slice(1000))
    elif isinstance(value, tuple):
        items = tuple.__getitem__(value, slice(1000))
    else:
        return []
    return [r for r in items if isinstance(r, dict)]


_SECRET_TEXT = re.compile(
    r"(?i)(pass\s*word|passwd|api[ _-]?key|secret|token|bearer|"
    r"credential|cookie|authorization|private[ _-]?key"
    r"|://|(?:^|\s)(?:/[\w.-]+){2,}|~/|\.\./"
    r"|\b[\w.-]+/[\w.-]+/[\w.-]+)")


def _text(value) -> str:
    # Only real text renders: numbers/bool/objects stringified
    # ("nan", "inf", a 5000-digit int crash) are absent data.
    if not isinstance(value, str):
        return ""
    clean = "".join(
        c if c.isprintable() else " "
        for c in str.__str__(value))
    if _SECRET_TEXT.search(clean):
        return ""
    return html.escape(clean[:4096])


def render_evidence_section(model) -> str:
    """The section HTML for an evidence_surface_model dict.

    Total on a degenerate model: a missing/junk section reads as
    its named absence, never a KeyError blanking the page (the
    live /evidence route serves this directly). Stored data
    only (chart6b): lying dicts/str subclasses, duplicate or
    conflicting rows and a forged verdict line never render as
    measured — the verdict is recomputed from the rows shown.
    """
    if not isinstance(model, dict):
        model = {}

    def _get(mapping, key):
        return dict.get(mapping, key) \
            if isinstance(mapping, dict) else None

    def _canon(value):
        return str.__str__(value).strip() \
            if isinstance(value, str) else ""

    # Census: one row per family; conflicting states for one
    # family are corrupt and neither renders.
    census_rows, census_states = [], {}
    for c in _rows(_get(model, "census")):
        state = _canon(_get(c, "state"))
        words = _canon(_get(c, "words"))
        if state not in ("votes", "recorded_only") or not words:
            continue
        census_states.setdefault(words, set()).add(state)
        census_rows.append((words, state, c))
    census_rows = [r for r in census_rows
                   if len(census_states[r[0]]) == 1]
    seen_families, census = set(), []
    for words, state, c in census_rows:
        if words in seen_families:
            continue
        seen_families.add(words)
        census.append((words, state, c))
    # Playbooks: one row per name across all groups.
    groups, seen_names, counts = [], set(), {}
    for g in _rows(_get(model, "groups")):
        items = []
        for row in _rows(_get(g, "playbooks")):
            name = _canon(_get(row, "name"))
            if not name or name in seen_names:
                continue
            seen_names.add(name)
            items.append(row)
        if not items:
            continue
        code = _canon(_get(g, "code"))
        counts[code] = counts.get(code, 0) + len(items)
        groups.append((g, items))
    total = sum(counts.values())
    votes = sum(1 for _w, st, _c in census if st == "votes")
    recorded = len(census) - votes
    if total or census:
        verdict = (
            f"{total} playbooks on the roster. "
            f"{counts.get('measured', 0)} carry a measured "
            f"number, {counts.get('unvalidated', 0)} are "
            f"unvalidated, "
            f"{counts.get('does_not_reproduce', 0)} does not "
            f"reproduce on this feed. Of the census families, "
            f"{votes} vote in the judgment and {recorded} are "
            f"recorded only — each by measurement, with the "
            f"reason below.")
    else:
        verdict = "Evidence map: no measurement on this page."
    out = [(f'<p class="reader-verdict">{_text(verdict)}</p>')]
    rows = []
    for _words, state, c in census:
        badge = "votes" if state == "votes" else "recorded only"
        cls = "agree" if state == "votes" else "missing"
        rows.append(
            f"<tr><td>{_text(_get(c, 'words'))}</td>"
            f'<td><span class="pillstate {cls}">{badge}</span></td>'
            f"<td>{_text(_get(c, 'line'))}</td></tr>")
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
    for g, playbooks in groups:
        items = []
        for row in playbooks:
            note_text = _text(_get(row, "notes"))
            note = (f"<p><b>Note:</b> {note_text}</p>"
                    if note_text else "")
            items.append(
                f'<details class="ev-row"><summary>'
                f"<b>{_text(_get(row, 'name'))}</b> "
                f'<span class="mut">· {_text(_get(row, "route"))}'
                f"</span></summary>"
                f'<div class="ev-detail">'
                f"<p><b>What it reads:</b> "
                f"{_text(_get(row, 'detector'))}</p>"
                f"<p><b>Who may order:</b> "
                f"{_text(_get(row, 'authority'))}</p>{note}"
                f"</div></details>")
        out.append(
            f'<div class="mut" style="margin-top:14px">'
            f"<b>{_text(_get(g, 'title'))}</b> · {len(items)} — "
            f"{_text(_get(g, 'meaning'))}</div>"
            + "".join(items))

    def _items(value) -> str:
        if isinstance(value, list):
            seq = list.__getitem__(value, slice(1000))
        elif isinstance(value, tuple):
            seq = tuple.__getitem__(value, slice(1000))
        else:
            return ""
        seen, out_items = set(), []
        for v in seq:
            if isinstance(v, str) and _canon(v) not in seen:
                seen.add(_canon(v))
                out_items.append(f"<li>{_text(v)}</li>")
        return "".join(out_items)

    shared = _items(_get(model, "shared_decision_inputs"))
    mgmt = _items(_get(model, "shared_management_only"))
    out.append(
        '<div class="mut" style="margin-top:14px"><b>Shared '
        "decision inputs</b> — what the trigger path adds beyond "
        "any one detector, so it is never credited to a single "
        f'playbook:</div><ul class="ev-list">{shared}</ul>'
        '<div class="mut"><b>Management only</b> — never entry '
        f'evidence:</div><ul class="ev-list">{mgmt}</ul>')
    return "\n".join(out)
