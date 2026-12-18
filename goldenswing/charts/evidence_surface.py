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

import base64
import html
import re
import unicodedata

from ..execution.census_reads import (
    CENSUS_READ_NAMES,
    RECORDED_ONLY_REASONS,
)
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
    # A contradicting word anywhere beats a MEASURED lead
    # (web8c): "MEASURED but UNCERTAIN" / "MEASURED? No:
    # UNVALIDATED" rendered Measured.
    if "UNVALIDATED" in norm:
        return "unvalidated"
    if "UNCERTAIN" in norm:
        return "uncertain"
    # Contradicting qualifiers beat a MEASURED lead (web9c):
    # not-measured / withdrawn / zero-trade / impossible-rate
    # notes rendered Measured. A headline superseded by a
    # re-measure stays measured: superseded alone is not a
    # retraction of this note.
    if any(phrase in norm for phrase in (
            "NOT MEASURED", "NO MEASUREMENT", "WITHDRAWN",
            "RETRACTED", "DO NOT CITE", "0 TRADES",
            "N 0", "ZERO TRADES")):
        return "uncertain"
    _rates = [float(v) for v in re.findall(
        r"(\d+(?:\.\d+)?)\s*%", notes)]
    _exps = [float(v) for v in re.findall(
        r"(?i)exp\s*\+?(\d+(?:\.\d+)?)", notes)]
    if any(v > 100 for v in _rates) or any(
            v > 10 for v in _exps):
        return "uncertain"
    if norm.startswith("MEASURED"):
        # REGISTERED alone is not a measurement (chart6b).
        return "measured"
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
        [{"family": f, "words": _FAMILY_WORDS.get(f, "Unknown census family"),
          "state": "votes", "line": CENSUS_VOTE_LINES[f]}
         for f in m["census_decision"]]
        + [{"family": f, "words": _FAMILY_WORDS.get(f, "Unknown census family"),
            "state": "recorded_only",
            "line": "recorded only, by measurement — "
                    + RECORDED_ONLY_REASONS.get(
                        f, "no recorded reason")}
           for f in m["census_evidence_only"]
           if f not in m["census_decision"]])
    total = sum(g["count"] for g in groups)
    counts = {g["code"]: g["count"] for g in groups}
    # Census counts from the rows built, never the source
    # lists (census7c): a family in both lists renders once,
    # so the verdict must count it once.
    vote_rows = sum(1 for c in census if c["state"] == "votes")
    recorded_rows = len(census) - vote_rows
    verdict_line = (
        f"{total} playbooks on the roster. "
        f"{counts.get('measured', 0)} carry a measured number, "
        f"{counts.get('unvalidated', 0)} are unvalidated, "
        f"{counts.get('does_not_reproduce', 0)} does not "
        f"reproduce on this feed. Of the census families, "
        f"{vote_rows} vote in the judgment and "
        f"{recorded_rows} are recorded only — "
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
    r"(?i)(pass[\s_-]*word|passwd|api[ _-]?key|secret|token|bearer|"
    r"credential|cookie|authorization|private[ _-]?key"
    r"|://|(?:^|\s)(?:/[\w.-]+){2,}|~/|\.\./"
    r"|\b[\w.-]+/[\w.-]+/[\w.-]+"
    # Round7 shapes: Basic auth, bare JWT, Windows/UNC paths,
    # bot-token and AWS-key shapes with no keyword beside them.
    r"|\bbasic\s+[A-Za-z0-9+/=]{8,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}"
    r"|[A-Za-z]:\\|\\\\[\w.-]+\\"
    r"|(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    # Census8c provider-token shapes with no keyword beside
    # them, an email identity, and a UUID: all rendered
    # verbatim in a detector/note field before.
    r"|signing[ _-]?key|auth[ _-]?key|access[ _-]?key"
    r"|passphrase|passcode|mnemonic|seed[ _-]?phrase"
    r"|\b(?:otp|totp)\b|pass[-_./|]word"
    r"|\b(?:sk-(?:proj-)?|ghp_|gho_|github_pat_|glpat-|npm_"
    r"|pypi-|hf_|xox[baprs]-)[A-Za-z0-9_-]{8,}"
    r"|\bAIza[A-Za-z0-9_-]{20,}"
    r"|\b[\w.+-]+@[\w-]+\.[\w.-]+\b"
    r"|\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b)")

# Confusable skeleton (web7c): a Cyrillic/Greek lookalike name
# is the same playbook identity, counted and rendered once —
# NFKC/casefold alone let "аlpha" (Cyrillic а) duplicate
# "alpha" as a second measured row.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "А": "A", "В": "B", "Е": "E",
    "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
    "С": "C", "Т": "T", "Х": "X", "α": "a", "ο": "o",
    "ρ": "p", "τ": "t", "ν": "v", "ι": "i", "κ": "k",
})


def _skeleton(text: str) -> str:
    return text.translate(_CONFUSABLES)



_DRESSED_FORGED = frozenset({
    "take", "live", "signal", "verdict", "executed",
    "guaranteed", "token", "secret", "password", "passwd",
    "apikey", "bearer", "credential", "credentials",
    "privatekey", "auth"})
_DRESSED_SHAPE = re.compile(
    r"(?i)(?:\b(?:sk-(?:proj-|live-)?|ghp_|gho_"
    r"|github_pat_|glpat-|xox[baprs]-)[A-Za-z0-9_-]{3,}"
    r"|\bAKIA[0-9A-Z]{12,}"
    r"|\b(?:owner|mirror|chat)[ _-]?id\b[^0-9-]{0,4}"
    r"-?\d{5,}|\bmirror\b[^0-9-]{0,4}-?\d{7,})")


def _dressed_forged(text: str) -> bool:
    """Leet/encoded/dotted TAKE/LIVE/SIGNAL/secret, provider
    token, or owner/mirror/chat id text (chart8b): plain
    analysis words ride, the dressed spelling is a forged
    claim or disclosure riding a free-text seam."""
    if _DRESSED_SHAPE.search(text):
        return True
    for run in re.findall(r"(?:%[0-9a-fA-F]{2}){3,}", text):
        try:
            decoded = bytes(
                int(run[i + 1:i + 3], 16)
                for i in range(0, len(run), 3)).decode(
                    "ascii").casefold()
        except (ValueError, UnicodeDecodeError):
            continue
        if any(w in decoded for w in _DRESSED_FORGED):
            return True
    singles = []
    for tok in text.split():
        clean = tok.strip(",;()[]{}<>\"'")
        compact = re.sub(r"[^a-z0-9]", "", clean.casefold())
        if len(compact) == 1 and compact.isalpha():
            singles.append(compact)
            continue
        if "".join(singles) in _DRESSED_FORGED:
            return True
        singles = []
        if compact and any(c.isdigit() or c in "@$._-"
                           for c in clean):
            for one in ("i", "l"):
                folded = compact.translate(str.maketrans({
                    "0": "o", "1": one, "3": "e", "4": "a",
                    "5": "s", "7": "t", "@": "a", "$": "s"}))
                if folded in _DRESSED_FORGED:
                    return True
        decoded = []
        if len(clean) >= 8 and len(clean) % 2 == 0 \
                and re.fullmatch(r"[0-9a-fA-F]+", clean):
            try:
                decoded.append(bytes.fromhex(clean))
            except ValueError:
                pass
        if len(clean) >= 8 and re.fullmatch(
                r"[A-Za-z0-9+/]+={0,2}", clean) and (
                clean.endswith("=") or len(clean) % 4 == 0):
            try:
                decoded.append(base64.b64decode(
                    clean + "=" * (-len(clean) % 4),
                    validate=True))
            except Exception:  # noqa: BLE001, S110
                pass
        for raw in decoded:
            try:
                word = raw.decode("ascii").casefold()
            except UnicodeDecodeError:
                continue
            if word.isprintable() and any(
                    w in word for w in _DRESSED_FORGED):
                return True
    return "".join(singles) in _DRESSED_FORGED

def _squashed(text: str) -> str:
    # Spaced/percent-encoded dressing (census9c):
    # "s k - p r o j - X", "sk%2Dproj%2DX", "AKIA X" and
    # "owner @ example.com" are the same secret with the
    # separators dressed; squashing reads it whole.
    decoded = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), text)
    return re.sub(r"\s+", "", decoded)


def _text(value) -> str:
    # Only real text renders: numbers/bool/objects stringified
    # ("nan", "inf", a 5000-digit int crash) are absent data.
    if not isinstance(value, str):
        return ""
    clean = "".join(
        c if c.isprintable() else
        "" if ord(c) in (0x200b, 0x200c, 0x200d, 0xfeff,
                         0x2060, 0x00ad) else " "
        for c in str.__str__(value)[:8192])
    # Respelled secrets fold (chart7b): "t o k e n",
    # invisible-character and p@ssword spellings leaked.
    folded = unicodedata.normalize(
        "NFKC", clean).casefold().translate(
        _CONFUSABLES).translate(str.maketrans({
            "0": "o", "1": "i", "3": "e", "4": "a",
            "5": "s", "7": "t", "@": "a", "$": "s"}))
    folded = re.sub(r"\b(?:\w )+(\w)\b",
                    lambda m: m.group(0).replace(" ", ""),
                    folded)
    if _dressed_forged(clean) \
            or _SECRET_TEXT.search(clean) \
            or _SECRET_TEXT.search(folded) \
            or _SECRET_TEXT.search(_squashed(clean)) \
            or _SECRET_TEXT.search(
                _squashed(clean).casefold().translate(
                    str.maketrans({"@": "a", "0": "o",
                                   "1": "i", "3": "e"}))) \
            or re.search(r"AKIA[0-9A-Z]{12,}",
                         _squashed(clean)) \
            or any(len(tok) >= 32 and (
                       tok.isalnum()
                       or (all(c.isalnum() or c in "_-."
                               for c in tok)
                           and any(c.isdigit() for c in tok)
                           and any(c.isupper() for c in tok)
                           and any(c.islower() for c in tok)))
                   for tok in clean.split()):
        # A bare long hex/alnum token is a key shape with no
        # keyword beside it (census8c; assessment parity).
        # Pure-alnum tokens need no mixed case: a 49-char
        # lowercase hex+digit key rendered verbatim while
        # every sibling renderer redacted it (battery51).
        # Separator-bearing tokens (long playbook names)
        # keep the mixed-case requirement.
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
        if not isinstance(value, str):
            return ""
        return "".join(
            c for c in str.__str__(value)
            if c.isprintable() or c in " \t").strip()

    # Census: identity is the FAMILY, never claimed words
    # (census7c).  Words, state and reason are derived from
    # the measurement (census_reads / CENSUS_VOTE_LINES): a
    # row claiming another family's words, a vote no family
    # earned, or an invented family renders nothing, and the
    # verdict counts only rows shown.
    census, seen_families = [], set()
    for c in _rows(_get(model, "census")):
        family = _canon(_get(c, "family"))
        if family in seen_families or family not in _FAMILY_WORDS:
            continue
        votes = family in CENSUS_READ_NAMES
        recorded = family in RECORDED_ONLY_REASONS
        if votes == recorded:
            # Neither measured state, or corruptly both.
            continue
        seen_families.add(family)
        if votes:
            census.append((_FAMILY_WORDS[family], "votes",
                           CENSUS_VOTE_LINES.get(family, "")))
        else:
            census.append((
                _FAMILY_WORDS[family], "recorded_only",
                "recorded only, by measurement — "
                + RECORDED_ONLY_REASONS[family]))
    # Playbooks: one row per name across all groups.  The
    # group code must be a real state and its title/meaning
    # are derived from STATES (census7c) — a claimed
    # "Measured" title on a bogus/plain group is forged.
    # Identity is normalized (NFKC, invisible/bidi stripped)
    # so a respelled duplicate is one playbook, counted once.
    groups, seen_names, counts = [], set(), {}
    _total_rows = [0]  # bounded total (web8c): 50x50 groups
    # rendered 2,500 rows / a half-megabyte section.
    by_code = {}
    for g in _rows(_get(model, "groups")):
        code = _canon(_get(g, "code"))
        if code not in STATES and _get(g, "code") is not None:
            continue  # bogus claimed code: forged group
        for row in _rows(_get(g, "playbooks")):
            # No code claimed: the row's notes are its state,
            # never the claimed title (chart6b contract).
            row_code = code if code in STATES \
                else _state_of(row)
            items = by_code.setdefault(row_code, [])
            name = _canon(_get(row, "name"))
            # Separator/accent respellings are one identity
            # (web8c): alpha_pb / alpha-pb / alpha pb /
            # \u00e1lpha_pb counted four playbooks.
            # Leet/encoded dress is the same identity too
            # (census9b): a1pha_pb beside alpha_pb counted
            # two playbooks on the roster.
            _decoded = name
            for _ in range(3):
                _q = html.unescape(_decoded)
                _q = re.sub(
                    r"%([0-9a-fA-F]{2})",
                    lambda m: chr(int(m.group(1), 16)), _q)
                if _q == _decoded:
                    break
                _decoded = _q
            _nfkd = unicodedata.normalize(
                "NFKD", _skeleton(unicodedata.normalize(
                    "NFKC", _decoded)).casefold().translate(
                    str.maketrans({
                        "0": "o", "1": "i", "3": "e", "4": "a",
                        "5": "s", "7": "t", "8": "b", "@": "a",
                        "$": "s", "l": "i", "|": "i"})))
            ident = re.sub(
                r"[^a-z0-9]+", "_", "".join(
                    c for c in _nfkd
                    if not unicodedata.combining(c))).strip("_")
            if not name or ident in seen_names:
                continue
            # The row's own notes contradicting its group is a
            # forged verdict (web7c): "measured" over notes
            # saying DOES NOT REPRODUCE (or any non-measured
            # note), a measured note under a lesser group, or
            # an unvalidated/uncertain note elsewhere — absent.
            # Silent notes keep the group authority (census7c).
            _derived = _state_of(row)
            _notes = _canon(_get(row, "notes"))
            if (_derived in ("does_not_reproduce",
                             "unvalidated", "uncertain",
                             "measured")
                    and _derived != row_code) or (
                    row_code == "measured" and _notes
                    and _derived != "measured"):
                continue
            if _total_rows[0] >= 1000:
                continue
            _total_rows[0] += 1
            seen_names.add(ident)
            items.append(row)
    for code in STATES:
        items = by_code.get(code) or []
        if not items:
            continue
        counts[code] = len(items)
        groups.append((code, items))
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
    for words, state, line in census:
        badge = "votes" if state == "votes" else "recorded only"
        cls = "agree" if state == "votes" else "missing"
        rows.append(
            f"<tr><td>{_text(words)}</td>"
            f'<td><span class="pillstate {cls}">{badge}</span></td>'
            f"<td>{_text(line)}</td></tr>")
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
    for code, playbooks in groups:
        items = []
        for row in playbooks:
            note_text = _text(_get(row, "notes"))
            note = (f"<p><b>Note:</b> {note_text}</p>"
                    if note_text else "")
            items.append(
                f'<details class="ev-row"><summary>'
                f"<b>{_text(_skeleton(_canon(_get(row, 'name'))))}</b> "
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
            f"<b>{_text(STATES[code][0])}</b> · {len(items)} — "
            f"{_text(STATES[code][1])}</div>"
            + "".join(items))

    def _items(value) -> str:
        if isinstance(value, list):
            seq = list.__getitem__(value, slice(200))
        elif isinstance(value, tuple):
            seq = tuple.__getitem__(value, slice(200))
        else:
            return ""
        seen, out_items = set(), []
        for v in seq:
            if not isinstance(v, str):
                continue
            # Leet/encoded twin is one shared input (9b).
            ident = re.sub(
                r"[^a-z0-9]+", ".",
                unicodedata.normalize(
                    "NFKD", _skeleton(html.unescape(
                        re.sub(r"%([0-9a-fA-F]{2})",
                               lambda m: chr(
                                   int(m.group(1), 16)),
                               _canon(v))))).casefold(
                    ).translate(str.maketrans({
                        "0": "o", "1": "i", "3": "e", "4": "a",
                        "5": "s", "7": "t", "8": "b", "@": "a",
                        "$": "s", "l": "i", "|": "i"}))).strip(".")
            if ident and ident not in seen:
                seen.add(ident)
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
