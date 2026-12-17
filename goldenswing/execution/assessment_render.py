"""Render ONE funnel evaluation record as a MARKET ASSESSMENT.

The visible market-reading milestone (owner, 2026-10-23):
"print signals" means a readable, structured assessment the
owner can look at and challenge — not a bare BUY/SELL and not a
score.  Phase 2 made every evaluation record carry an
``assessment`` block (funnel.assessment_block: verdict in the
owner's vocabulary, plain-language reason, structure read, HTF
context, itemized evidence with detector + source-bar
timestamps, correlation groups, competing scenarios, capability
markers).  This module is the PRESENTATION layer for that
block: a pure function from record to plain text.

Honesty contract (test-pinned):

- the renderer prints ONLY what the record carries.  A section
  the route did not produce renders as an explicit
  "not produced" / "none recorded" line — never invented prose,
  never a silently omitted section;
- a record with NO assessment block renders an explicit
  not-produced statement, not a fabricated read;
- JUDGMENT records (type "judgment", or legacy shadow
  evaluations from pre-rework journals) are labelled
  JUDGMENT in the header and can never render as a signal
  — a verdict record is not a signal;
- capability markers (absent / not-integrated census facts) are
  rendered as explicit lines, exactly as the record carries
  them;
- supporting and contradictory evidence render in SEPARATE
  groups; evidence items carry their correlation group, so
  correlated observations never read as stacked independent
  confirmations.
"""
from __future__ import annotations

import re as _re

#: Verdict words the renderer will ever print (the owner's
#: vocabulary, funnel.ASSESSMENT_VERDICTS).  An unknown verdict
#: on a record renders verbatim but is never upgraded.
_VERDICT_EMOJI = {
    "signal": "🟢",
    "watch": "👀",
    "no-setup": "➖",
    "rejected": "⛔",
    "expired": "⌛",
}


def is_judgment_record(record: dict) -> bool:
    """True when the record is a judgment verdict record
    (type "judgment", or the legacy "judgment_shadow" type
    from pre-rework journals) — or, for old journal lines,
    a shadow evaluation (the evidence shadow flag, a shadow
    decision result, or the path.shadow_route reason code).
    Both shapes are verdict/accounting records, never
    signals: the runner never announces them, and the render
    says so.  Live records carry the "judgment" type; the
    legacy markers exist only so old journals still render
    honestly."""
    if not isinstance(record, dict):
        return False
    if record.get("type") in ("judgment", "judgment_shadow"):
        return True
    ev = record.get("evidence") or {}
    if isinstance(ev, dict) and ev.get("shadow") is True:
        return True
    dec = record.get("decision") or {}
    if isinstance(dec, dict) and dec.get("result") == "shadow":
        return True
    codes = {record.get("reason_code"),
             dec.get("reason_code") if isinstance(dec, dict)
             else None}
    return "path.shadow_route" in codes


def record_provenance(record: dict) -> dict:
    """The candidate provenance block a record carries (evidence
    block first, then the candidate's own — the two shapes the
    routes emit), or {} when the record carries none."""
    if not isinstance(record, dict):
        return {}
    ev = record.get("evidence") or {}
    if isinstance(ev, dict) and isinstance(ev.get("provenance"),
                                           dict):
        return ev["provenance"]
    cand = record.get("candidate") or {}
    if isinstance(cand, dict) and isinstance(
            cand.get("provenance"), dict):
        return cand["provenance"]
    return {}


#: Evaluation sources that are analytical records only (never
#: live decisions) — the renderer banners them so a warmup or
#: replay record can never be read as a live call.
_NON_LIVE_SOURCES = ("warmup_scan", "replay", "backfill")


def freshness_lines(record: dict) -> list[str]:
    """Runtime Truth item 3: the per-candidate freshness facts —
    source bar, pattern touch, creation, evaluated bar, age vs
    the declared horizon (evidence only — owner 2026-12-12:
    age never expires a setup; validity conviction decides),
    and the eligibility reason
    — rendered from the record's own provenance, never invented.
    An EXPIRED verdict leads the section: a historical record
    must not read as the current market assessment.

    Owner 2026-10-26: the section is no longer omitted when a
    record carries no freshness measurement — an absent
    measurement renders as an explicit not-recorded line (with
    the bar and timeframe it was missing for), so a reader can
    tell "not measured" from "fresh" at a glance."""
    rec = record or {}
    prov = record_provenance(rec)
    fresh = rec.get("data_freshness_s")
    if not prov and fresh is None \
            and rec.get("last_bar_ts") is None:
        return []
    a = rec.get("assessment") or {}
    dec = rec.get("decision") or {}
    lines = ["Freshness & provenance:"]
    if str(a.get("verdict") or "") == "expired":
        lines.append("  ⌛ EXPIRED — historical record; NOT a "
                     "current actionable setup")
    if prov.get("evaluated_bar_ts") is not None:
        lines.append(f"  source bar (evaluated): "
                     f"{prov['evaluated_bar_ts']}")
    if prov.get("pattern_touch_ts") is not None:
        bits = f"  pattern touch: {prov['pattern_touch_ts']}"
        if prov.get("pattern_formation_ts") is not None:
            bits += f" · formed {prov['pattern_formation_ts']}"
        lines.append(bits)
    if prov.get("candidate_created_ts") is not None \
            or prov.get("source") is not None:
        bits = "  candidate created: " \
            f"{prov.get('candidate_created_ts') or 'not recorded'}"
        if prov.get("source") is not None:
            bits += f" · source {prov['source']}"
        lines.append(bits)
    age = prov.get("touch_age_bars")
    window = prov.get("validity_window_bars")
    if age is not None and window is not None:
        state = ("past the declared horizon — age is evidence, "
                 "validity conviction decides"
                 if int(age) > int(window) else
                 "inside the declared horizon")
        lines.append(f"  age: touch {age} bar(s) before the "
                     f"evaluated bar · declared horizon {window} "
                     f"bar(s) → {state}")
    if "execution_eligible" in prov:
        if prov.get("execution_eligible"):
            lines.append("  execution eligibility: eligible")
        else:
            code = prov.get("eligibility_code") or "no code"
            reason = dec.get("reason") or ""
            lines.append(f"  execution eligibility: REFUSED "
                         f"({code})"
                         + (f" — {reason}" if reason else ""))
    if fresh is not None:
        lines.append(f"  data freshness: {fresh}s since last "
                     f"closed bar (bar clock, not tick age — "
                     f"tick-age gate is separate)")
    else:
        lines.append("  data freshness: not recorded — no "
                     "freshness measurement on this record")
    return lines


def trigger_decision_lines(record: dict) -> list[str]:
    """The complete trigger account for an observed candidate
    (evidence["trigger_decision"], journal_audit): route
    authority, source eligibility, the scan's explicit
    non-evaluation of the trigger path, and the detector's own
    facts.  Absent on records that carry no such block — the
    section never invents a trigger verdict."""
    ev = record.get("evidence") if isinstance(record, dict) else None
    td = ev.get("trigger_decision") if isinstance(ev, dict) else None
    if not isinstance(td, dict):
        return []
    lines = ["Trigger decision:"]
    if td.get("route") is not None:
        lines.append(f"  route: {td['route']}")
    if td.get("order_authority") is not None:
        lines.append(f"  order authority: {td['order_authority']}")
    if td.get("source") is not None:
        live = td.get("source_is_live_decision")
        lines.append(f"  source: {td['source']}"
                     + (" (live decision)" if live is True
                        else " (analytical only)"
                        if live is False else ""))
    if td.get("source_eligibility") is not None:
        lines.append(f"  source eligibility: "
                     f"{td['source_eligibility']}")
    if td.get("trigger_path_note") is not None:
        lines.append(f"  trigger path: {td['trigger_path_note']}")
    facts = td.get("detector_facts")
    if isinstance(facts, dict) and facts:
        lines.append("  detector facts (the playbook's own "
                     "predicate inputs for this candidate):")
        for key in sorted(facts):
            lines.append(f"    {key}: {facts[key]}")
    elif isinstance(facts, dict):
        lines.append("  detector facts: none recorded on this "
                     "candidate")
    return lines


def latest_evaluations(records) -> dict:
    """Latest playbook_eval record per playbook, in journal
    order (later records win).  Trigger-lifecycle records are
    not playbook assessments and are skipped."""
    latest: dict[str, dict] = {}
    for r in records or []:
        if r.get("type") != "evaluation":
            continue
        if r.get("kind") not in (None, "playbook_eval"):
            continue
        name = r.get("playbook")
        if name:
            latest[str(name)] = r
    return latest


def _fmt_num(v) -> str:
    if type(v) is bool:
        return str(v)
    if type(v) is str:
        return _clean_label(v)
    f = _strict_num(v)
    if f is None:
        return "not recorded"
    if f == int(f) and abs(f) < 1e15:
        return f"{f:,.2f}" if abs(f) >= 100 else f"{f:g}"
    return f"{f:,.4f}".rstrip("0").rstrip(".")


def _fmt_price(v) -> str:
    f = _strict_price(v)
    return f"{f:,.2f}" if f is not None else "not recorded"


_SECRET_LABEL = _re.compile(
    r"(?i)(pass\s*word|passwd|api[ _-]?key|secret|token|bearer|"
    r"credential|cookie|authorization|private[ _-]?key)")


def _clean_label(value, fallback="not recorded") -> str:
    """One-line plain label from stored text only (census7c):
    newline/bidi/zero-width cannot fake a row, a secret-shaped
    value never renders, non-text is absent data."""
    if type(value) is not str:
        return fallback
    clean = " ".join(
        "".join(c if c.isprintable() else " "
                for c in value).split())
    clean = _re.sub(r"(?i)\bverdict\s*:", "verdict", clean)
    if not clean or _SECRET_LABEL.search(clean):
        return fallback
    return clean[:80]


def _strict_num(v):
    """Finite float; bool/string/NaN/inf are not numbers here —
    a corrupt geometry field renders absent, never as a price."""
    import math
    if type(v) not in (int, float):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _strict_price(v):
    f = _strict_num(v)
    return f if f is not None and f > 0 else None


def _strict_direction(v):
    """Exactly +/-1 as an int; 0/2/True/"1" name no side."""
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v if v in (1, -1) else None


def _shown_targets(cand, direction, entry):
    """(label, price) target rows for the geometry table.

    ``planned_targets`` — the ladder actually sent to the order
    path — wins over the raw signal targets whenever the record
    carries it (even empty: a targetless plan shows no target,
    never the raw levels it declined to send).  Only strict
    prices ahead of entry render, deduplicated; a string field
    is never iterated into per-character targets, and without a
    valid side/entry no target can be validated, so none show.
    """
    if direction is None or entry is None:
        return []
    if "planned_targets" in cand:
        raw, label = cand.get("planned_targets"), "planned target"
    else:
        raw, label = cand.get("targets"), "target"
    if not isinstance(raw, (list, tuple)):
        return []
    rows, seen = [], set()
    for t in raw:
        v = _strict_price(t)
        if v is None or v in seen or (v - entry) * direction <= 0:
            continue
        seen.add(v)
        rows.append((label if not rows
                     else f"{label} {len(rows) + 1}", v))
    return rows


def _kv_lines(block: dict, skip=("status", "note")) -> list[str]:
    """Itemized key/value lines for a context block (structure
    read / HTF context).  Nested values render compactly; the
    block's own facts only."""
    lines = []
    for key, value in block.items():
        if key in skip or value is None:
            continue
        if isinstance(value, dict):
            # A nested read with its own plain-words note (the
            # tf_agreement note: agree / conflict / no-direction
            # — read, flat / missing — no data) renders as the
            # note, not a k=v dump — the note IS the read, and
            # it says plainly why a TF counts as absent.  The
            # majority vote is not in the note, so it rides
            # beside it (same number as before, only arranged).
            note = value.get("note")
            if isinstance(note, str) and note:
                extra = ""
                if value.get("majority") is not None:
                    _maj = value["majority"]
                    extra = (" · majority "
                             + ("long" if _maj == 1 else
                                "short" if _maj == -1 else
                                "none (split)"))
                lines.append(f"  {key}: {note}{extra}")
                continue
            inner = ", ".join(
                f"{k}={_fmt_num(v)}" for k, v in value.items()
                if v is not None)
            lines.append(f"  {key}: {inner or '(empty)'}")
        elif isinstance(value, (list, tuple)):
            inner = ", ".join(_fmt_num(v) for v in value)
            lines.append(f"  {key}: {inner}")
        else:
            lines.append(f"  {key}: {_fmt_num(value)}")
    return lines


def _context_section(title: str, block, absent_label: str) -> list[str]:
    """One context section (structure read / HTF context): the
    block's facts, or ONE explicit not-produced line when the
    route produced none — a marked absence is a fact, a missing
    section would be a silent gap."""
    if not isinstance(block, dict) or not block:
        return [f"{title}: not produced — {absent_label}"]
    if block.get("status") == "absent":
        note = block.get("note") or absent_label
        return [f"{title}: not produced — {note}"]
    lines = _kv_lines(block)
    if not lines:
        return [f"{title}: not produced — {absent_label}"]
    return [f"{title}:"] + lines


def _census_table(record: dict) -> list[str]:
    """The wired census evidence (live/census_evidence.py) as a
    table: family | reading.  No family currently carries a
    judgment read (premium/discount + named candles demoted
    2026-12-12 — execution/census_reads.py); every row is
    recorded evidence only, and says so.  A family with no read
    gets one explicit unavailable row, never a silent gap.

    Census7c: all eight census families are accounted for
    (internal/external structure rides candidate context, not
    the snapshot — its row says so instead of vanishing);
    junk sections render unavailable instead of crashing the
    card; claimed counts/directions/prices are validated
    against stored rows, never rendered as claimed."""
    from .clarity import mono_table
    ev = record.get("evidence") or {}
    census = ev.get("census") if isinstance(ev, dict) else None
    if not isinstance(census, dict):
        return [("Wired census evidence: not recorded on "
                 "this record")]
    if census.get("status") != "recorded":
        reason = _clean_label(census.get("reason"),
                              "unavailable")
        return [f"Wired census evidence: not recorded — {reason}"]

    def section(key):
        value = census.get(key)
        return value if type(value) is dict else None

    def direction(value):
        return value if type(value) is int \
            and value in (1, -1, 0) else None

    rows: list[list[str]] = []
    cp = section("chart_patterns")
    active = cp.get("active") if cp else None
    if cp is None or not isinstance(active, (list, tuple)):
        rows.append(["chart patterns",
                     ("unavailable — no sound read · "
                      "recorded only")])
    elif active:
        bits = []
        for pat in active[:20]:
            if type(pat) is not dict \
                    or direction(pat.get("direction")) \
                    not in (1, -1):
                continue
            side = "long" if pat["direction"] > 0 else "short"
            bits.append(
                f"{_clean_label(pat.get('kind'), 'pattern')} "
                f"({side}, "
                f"{_clean_label(pat.get('status'), 'active')}), "
                f"neckline {_fmt_price(pat.get('neckline'))}, "
                f"target {_fmt_price(pat.get('target'))}")
        rows.append(["chart patterns",
                     ("; ".join(bits) + " · recorded only")
                     if bits else
                     "unavailable — no sound pattern row · "
                     "recorded only"])
    else:
        rows.append(["chart patterns",
                     "none active · recorded only"])
    if cp and isinstance(cp.get("event"), dict):
        ev_p = cp["event"]
        rows.append(["chart pattern event",
                     (f"{_clean_label(ev_p.get('kind'), 'event')} "
                      f"({_clean_label(ev_p.get('status'))}) "
                      "this bar")])
    pd_read = section("premium_discount")
    if pd_read and pd_read.get("status") == "recorded":
        allowed = direction(pd_read.get("allowed_direction"))
        detail = _clean_label(pd_read.get("detail"), "") or (
            "shorts only" if allowed == -1 else
            "longs only" if allowed == 1 else "either side")
        rows.append(["premium/discount",
                     (f"{_clean_label(pd_read.get('zone'))} — "
                      f"{detail} · OTE "
                      f"{_fmt_price(pd_read.get('ote_low'))}–"
                      f"{_fmt_price(pd_read.get('ote_high'))} "
                      "· recorded only")])
    else:
        rows.append(["premium/discount",
                     ("unavailable — "
                      f"{_clean_label((pd_read or {}).get('reason'), 'no read')}")])
    for key, label in (("breaker_blocks", "breaker blocks"),
                       ("mitigation_blocks",
                        "mitigation blocks")):
        blk = section(key)
        freshest = blk.get("freshest") if blk else None
        count = blk.get("count") if blk else None
        # A claimed count is evidence only when it is an exact
        # bounded int consistent with the stored rows.
        if blk is None or not isinstance(freshest,
                                         (list, tuple)) \
                or type(count) is not int \
                or not len(freshest) <= count <= 100000:
            rows.append([label, ("count not recorded · "
                                 "recorded only")])
            continue
        bit = f"{count}"
        sound = [f for f in freshest if type(f) is dict]
        if sound:
            f0 = sound[0]
            bit += (f" (freshest: "
                    f"{_clean_label(f0.get('kind'), 'block')} "
                    f"{_fmt_price(f0.get('bottom'))}–"
                    f"{_fmt_price(f0.get('top'))}, bar "
                    f"{_clean_label(f0.get('bar_ts'))})")
        rows.append([label, bit + " · recorded only"])
    rs = section("relative_strength")
    if rs and rs.get("status") == "recorded":
        dol = rs.get("dollar")
        dol = dol if type(dol) is dict else {}
        rows.append(["relative strength",
                     ("H1 vs DXY: trend "
                      f"{_clean_label(dol.get('trend'))}, "
                      f"percentile "
                      f"{_fmt_num(dol.get('percentile'))}, ratio "
                      f"{_fmt_num(dol.get('ratio'))} · silver: no "
                      "live feed (unavailable)")])
    else:
        rows.append(["relative strength",
                     ("unavailable — "
                      f"{_clean_label((rs or {}).get('reason'), 'no peer read')}")])
    candles = section("candles")
    eng = candles.get("engulfing") if candles else None
    eng_dir = direction(eng.get("direction")) \
        if type(eng) is dict else None
    if eng_dir is None:
        rows.append(["engulfing",
                     ("unavailable — no sound read · "
                      "recorded only")])
    else:
        rows.append(["engulfing",
                     f"direction {eng_dir} (last two bars)"])
    tax = candles.get("taxonomy") if candles else None
    if not isinstance(tax, (list, tuple)):
        rows.append(["named candles",
                     ("unavailable — no sound read · "
                      "recorded only")])
    elif tax:
        bits = []
        for pat in tax[:20]:
            if type(pat) is not dict:
                continue
            name = _clean_label(pat.get("name"), "")
            age = pat.get("bars_ago")
            if not name or type(age) is not int \
                    or not 0 <= age <= 10000:
                continue
            d = direction(pat.get("direction"))
            bits.append(
                f"{name} ({d:+d}, {age} bar(s) ago)"
                if d is not None
                else f"{name} ({age} bar(s) ago)")
        rows.append(["named candles",
                     ("; ".join(bits) + " · recorded only")
                     if bits else
                     "unavailable — no sound candle row · "
                     "recorded only"])
    else:
        rows.append(["named candles",
                     "none in the last 10 bars"])
    ies = section("internal_external_structure")
    if ies and ies.get("status") == "recorded":
        rows.append(["internal/external structure",
                     (_clean_label(ies.get("detail"),
                                   "recorded")
                      + " · recorded only")])
    else:
        rows.append(["internal/external structure",
                     ("not in census snapshot — rides "
                      "candidate context · recorded only")])
    head = [("Wired census evidence (recorded only — no census "
             "family carries decision weight; "
             f"frame {_clean_label(census.get('frame'))}, bar "
             f"{_clean_label(census.get('bar_ts'))}):")]
    return head + mono_table(["family", "reading"], rows)


#: Capability-marker names in plain words for the coverage line.
_MARKER_LABELS = {
    "named_candlestick_taxonomy": "named candles",
    "premium_discount": "premium/discount",
    "legacy_smc_block": "blocks",
    "chart_patterns": "chart patterns",
    "relative_strength": "relative strength",
    "engulfing": "engulfing",
    "data_freshness": "data freshness",
}


def _coverage_line(markers: dict) -> str:
    """One compact coverage line for the capability markers.

    Census7c: status is read from the marker's declared
    prefix, fail-closed — "no data" / "absent" / "failed" /
    unknown text is never "yes" (the old substring scan
    defaulted everything unrecognized to yes, and "not
    partial — unavailable" read partial).  Respelled
    duplicate markers that disagree read unknown; an unknown
    marker name is one sanitized line, never a faked row."""
    if type(markers) is not dict:
        return ""
    by_label: dict[str, set] = {}
    order: list[str] = []
    for name, text in markers.items():
        if type(name) is not str:
            continue
        canon = "_".join(
            _re.sub(r"[^a-z0-9]+", " ", name.lower()).split())
        label = _MARKER_LABELS.get(canon) or _clean_label(
            name, "unknown marker")
        head = ""
        if type(text) is str:
            head = _re.split(r"[—:\-]", text.strip().lower(),
                             maxsplit=1)[0].strip()
            head = "_".join(head.split())
        if head in ("integrated", "recorded", "available",
                    "yes", "ok"):
            status = "yes"
        elif head in ("partially_integrated", "partial"):
            status = "partial"
        elif head in ("not_recorded", "unavailable", "absent",
                      "missing", "failed", "error", "invalid",
                      "stale", "no", "none",
                      "recorded_as_unavailable") or (
                isinstance(text, str) and text.strip().lower(
                ).startswith("recorded as unavailable")):
            status = "no"
        else:
            status = "unknown"
        if label not in by_label:
            by_label[label] = set()
            order.append(label)
        by_label[label].add(status)
    bits = []
    for label in order:
        statuses = by_label[label]
        status = statuses.pop() if len(statuses) == 1 \
            else "unknown"
        bits.append(f"{label} {status}")
    return " · ".join(bits)


def _grouped_evidence_section(items: list[dict],
                              groups) -> list[str]:
    """Evidence grouped by independent group: one heading per
    group, items marked + (for the trade) or − (against it).
    Items with no group go under "ungrouped".  The detector and
    source bar ride each item (provenance, never dropped)."""
    if not items:
        return ["Evidence:", "  ➖ none recorded"]
    by_group: dict = {}
    for it in items:
        by_group.setdefault(it.get("evidence_group"), []).append(it)
    order = [str(g) for g in (groups or [])]
    keys = [g for g in order if g in by_group]
    keys += [g for g in by_group if g not in keys and g is not None]
    if None in by_group:
        keys.append(None)
    lines = [("Evidence — each group is ONE event (its items do "
              "not stack as separate confirmations). + counts for "
              "the trade, − counts against it:")]
    for key in keys:
        lines.append(f"  {key or 'ungrouped'}:")
        for it in by_group[key]:
            mark = "+" if it.get("stance") == "supporting" else "−"
            det = it.get("detector") or "detector not recorded"
            ts = it.get("source_bar_ts") or "bar ts not recorded"
            lines.append(f"    {mark} {it.get('item')} "
                         f"({det}, bar {ts})")
    return lines


def render_assessment(record: dict, *,
                      symbol: str | None = None) -> str:
    """Render one evaluation record's market assessment as
    plain text (Telegram-shaped, no markup beyond the house
    emoji vocabulary).  Pure: no I/O, no state, no invention —
    every line traces to a field on the record."""
    rec = record or {}
    playbook = rec.get("playbook") or "unknown playbook"
    tf = rec.get("intended_tf") or rec.get("actual_input_tf") \
        or "TF not recorded"
    clock = rec.get("evaluation_clock") or "clock not recorded"
    instrument = symbol or rec.get("instrument") \
        or "instrument not recorded"
    shadow = is_judgment_record(rec)
    lines: list[str] = []
    lines.append(f"🧭 MARKET ASSESSMENT — {instrument}")
    route = (rec.get("evidence") or {}).get("route") \
        if isinstance(rec.get("evidence"), dict) else None
    head = f"{playbook} · {tf} · {clock}"
    if route:
        head += f" · route {route}"
    lines.append(head)
    prov = record_provenance(rec)
    ev = rec.get("evidence") or {}
    cand = rec.get("candidate") or {}
    # Journal auditability (owner, 2026-10-26): the record's own
    # evaluation timestamp first — provenance evaluation_ts is
    # the fallback for pre-fix journal lines.  A record with
    # neither still says so, explicitly.
    evaluated = rec.get("ts") or prov.get("evaluation_ts") \
        or "not recorded"
    bar_ts = rec.get("last_bar_ts") or "bar ts not recorded"
    lines.append(f"bar {bar_ts} · evaluated {evaluated}")
    source = rec.get("evaluation_source") or prov.get("source") \
        or "not recorded"
    lines.append(f"source: {source}")
    if source in _NON_LIVE_SOURCES:
        if rec.get("outcome") == "stamp_proceeding":
            # Survey 4.3-remainder: the stamp record's candidate
            # DID proceed to the order path — the blanket
            # "never routed to orders" claim would be false on
            # this record (it rides the journal line itself via
            # _emit_eval's assessment_text).  The record is still
            # not a live decision — the live decision is the
            # executor's terminal record — but the routing claim
            # must say the candidate proceeded.
            lines.append("⚠️ NOT A LIVE DECISION — source "
                         f"{source}: startup/replay scan; the stamp "
                         "is evidence only, the candidate proceeded "
                         "to the order path (survey 4.3-remainder)")
        else:
            lines.append("⚠️ NOT A LIVE DECISION — source "
                         f"{source}: startup/replay scan, "
                         "analytical only, never routed to orders")
    if shadow:
        lines.append("⚠️ JUDGMENT RECORD — a verdict on a "
                     "candidate, journaled for grading; this "
                     "is not a signal")
    lines.append("")

    assessment = rec.get("assessment")
    dec = rec.get("decision") or {}
    if not isinstance(assessment, dict):
        # Honesty floor: a record with no assessment block (a
        # pre-Phase-2 journal line, or the funnel's assessment
        # step failed) renders the absence itself, plus the
        # decision facts the record DOES carry — never a
        # fabricated read.
        lines.append("⚠️ Market assessment: NOT PRODUCED — this "
                     "record carries no assessment block")
        if dec:
            lines.append(
                f"Decision on record: {dec.get('result', '?')} "
                f"({dec.get('reason_code') or 'no code'}) — "
                f"{dec.get('reason') or 'no reason recorded'}")
        elif rec.get("outcome"):
            lines.append(
                f"Outcome on record: {rec.get('outcome')} — "
                f"{rec.get('reason') or 'no reason recorded'}")
        return "\n".join(lines)

    # --- verdict + plain-language reason ----------------------
    # Verdict first, as a table: what happened, the geometry,
    # and what the order did — a non-technical reader gets the
    # whole decision from the first lines (clarity pass, owner
    # 2026-12-11: raw figure dumps do not read like a table).
    from .clarity import explain_code, kv_lines, plain_reason
    verdict = str(assessment.get("verdict") or "no-setup")
    if shadow and verdict == "signal":
        # Belt and braces: a judgment record's derived verdict
        # is "watch" by construction; if a future record shape
        # ever carried signal here, it still must not render
        # as one.
        verdict = "watch"
    emoji = _VERDICT_EMOJI.get(verdict, "•")
    lines.append(f"{emoji} VERDICT: {verdict.upper()}")
    reason_text = assessment.get("reason_text") \
        or rec.get("reason_text") or dec.get("reason") \
        or rec.get("reason") or "no reason recorded"
    lines.append(f"Reason: {reason_text}")
    reason_code = dec.get("reason_code") or rec.get("reason_code")
    if reason_code:
        lines.append(f"Reason code: {explain_code(reason_code)}")

    # --- below-floor / hard-line verdict, with its numbers ---
    # Wherever the record carries it (top level, decision,
    # candidate or assessment), the card shows the verdict and
    # the legs against their floors — the record explains
    # itself, no prose note needed beside it.
    _fv = (rec.get("floor_verdict") or dec.get("floor_verdict")
           or cand.get("floor_verdict")
           or assessment.get("floor_verdict"))
    if isinstance(_fv, dict) and _fv:
        lines.append(f"Floor verdict: {_fv.get('line') or ''}")
        _geo = _fv.get("geometry") or _fv
        _floors = _geo.get("floors") or {}
        _pairs = []
        for _key, _label in (
                ("invalidation_atr", "invalidation"),
                ("target_atr", "target")):
            if _geo.get(_key) is not None:
                _floor = _floors.get(_key)
                _pairs.append((
                    _label,
                    f"{float(_geo[_key]):.2f}x ATR"
                    + (f" (floor {float(_floor):.2f}x)"
                       if _floor is not None else "")))
        _asym = _fv.get("asymmetry_floor") or {}
        if _asym.get("total") is not None:
            _pairs.append((
                "asymmetry score",
                (f"{float(_asym['total']):.0f} vs floor "
                 f"{float(_asym.get('floor') or 0):.0f} "
                 f"({_asym.get('path') or '?'}) — "
                 f"{_asym.get('verdict') or ''}")))
        for _hl in (_fv.get("hard_lines") or []):
            if isinstance(_hl, dict) and not _hl.get("ok", True):
                _pairs.append((
                    f"hard line {_hl.get('check') or '?'}",
                    str(_hl.get("reason") or "failed")))
        if _pairs:
            lines.extend(kv_lines(_pairs))

    # --- candidate geometry: a table, not a sentence -----------
    # Strict (geo4): direction exactly +/-1 or no side is named
    # (0/"x" used to render SHORT / crash); entry/stop/targets
    # are strict prices or absent (NaN/inf/True/"120" rendered
    # as geometry); planned_targets (sent) over raw targets.
    if isinstance(cand, dict) and cand:
        direction = _strict_direction(cand.get("direction"))
        entry = _strict_price(cand.get("entry"))
        stop = _strict_price(cand.get("stop"))
        pairs = []
        if direction is not None:
            pairs.append(("side",
                          "LONG" if direction > 0 else "SHORT"))
        if entry is not None:
            pairs.append(("entry", _fmt_price(entry)))
        if stop is not None and not (
                direction is not None and entry is not None
                and (entry - stop) * direction <= 0):
            pairs.append(("stop (invalidation)", _fmt_price(stop)))
        for label, price in _shown_targets(cand, direction, entry):
            pairs.append((label, _fmt_price(price)))
        if _strict_num(cand.get("asymmetry_score")) is not None:
            pairs.append(("asymmetry score",
                          _fmt_num(cand["asymmetry_score"])))
        if _strict_num(cand.get("sleeve_base_score")) is not None:
            # The sleeve base is a ranking placeholder, never a
            # floor — the qualifier rides the value (it wraps
            # onto a continuation line in the table).
            pairs.append(("sleeve base",
                          _fmt_num(cand["sleeve_base_score"])
                          + " (ranking placeholder, never a floor)"))
        elif _strict_num(cand.get("score")) is not None:
            # Desk score is a market-context score (direction/
            # price/frame), identical for same-side candidates
            # on the same bar — geometry is not an input
            # (solvency lane 2026-12-13, identical 38.4201 x4).
            pairs.append(("score (market context)",
                          _fmt_num(cand["score"])))
        if pairs:
            lines.extend(kv_lines(pairs))

    # --- the two verdict layers, in plain words ----------------
    av = dec.get("analytical_verdict") or {}
    ex = dec.get("execution") or {}
    if av or ex:
        layer = []
        if av:
            layer.append(
                f"strategy: {av.get('verdict', '?')}"
                + (f" ({av['reason_code']})"
                   if av.get("reason_code") else ""))
        if ex:
            outcome = str(ex.get("outcome") or "not_attempted")
            code = ex.get("reason_code")
            # Order-path results that mean an order exists at the
            # broker — re-derived locally from
            # funnel.ORDERED_RESULTS (assessment_render stays
            # self-contained; see audit_validation.py).
            _placed = ("filled", "placed_pending", "layer_filled",
                       "layer_pending")
            _refused = ("refused_in_order_path", "rejected")
            if ex.get("eligible") and outcome in _placed:
                layer.append(f"order: placed ({outcome})")
            elif outcome == "not_attempted":
                layer.append("order: not attempted")
            elif code:
                layer.append(
                    f"order: refused — {plain_reason(code)} "
                    f"({code})")
            elif outcome in _refused:
                layer.append(f"order: refused ({outcome})")
            else:
                # An outcome this renderer does not classify is
                # printed verbatim, never claimed as a refusal.
                layer.append(f"order: {outcome}")
        lines.append(" · ".join(layer))
    elif dec:
        lines.append(
            f"Decision: {dec.get('result', '?')} · "
            f"order result: {dec.get('order_result', 'not_attempted')}")

    # --- freshness & provenance (Runtime Truth item 3) ----------
    _fresh = freshness_lines(rec)
    if _fresh:
        lines.append("")
        lines += _fresh

    # --- trigger decision (owner, 2026-10-26) --------------------
    _trig = trigger_decision_lines(rec)
    if _trig:
        lines.append("")
        lines += _trig

    # --- structure read + HTF context ---------------------------
    lines.append("")
    lines += _context_section(
        "Market structure", assessment.get("structure_read"),
        "this route produces no structure read")
    lines += _context_section(
        "HTF context", assessment.get("htf_context"),
        "this route records no HTF context snapshot")

    # --- observed levels the record carries (QM geometry) -------
    observed = ev.get("observed") if isinstance(ev, dict) else None
    if isinstance(observed, dict):
        pairs = []
        for key, label in (("qm_level", "QM level"),
                           ("head", "head"),
                           ("neckline", "neckline")):
            if observed.get(key) is not None:
                pairs.append((label, _fmt_price(observed[key])))
        if pairs:
            lines.append("Levels:")
            lines.extend(kv_lines(pairs))

    # --- evidence: grouped by independent group -----------------
    # Each group is ONE event — its items do not stack as
    # separate confirmations.  + counts for the trade, − counts
    # against it (clarity pass).
    lines.append("")
    items = assessment.get("evidence_items") or []
    if not items:
        # Fall back to the flat lists (older record shapes):
        # still the record's own evidence, detector/ts marked
        # as not recorded rather than invented.
        _sup: list[dict] = []
        _con: list[dict] = []
        for text in assessment.get("supporting_evidence") or []:
            _sup.append({"item": text, "stance": "supporting",
                         "detector": None, "source_bar_ts": None,
                         "evidence_group": None})
        for text in assessment.get("contradictory_evidence") or []:
            _con.append({"item": text, "stance": "contradictory",
                         "detector": None, "source_bar_ts": None,
                         "evidence_group": None})
        items = _sup + _con
    lines += _grouped_evidence_section(
        items, assessment.get("independent_evidence_groups"))

    # --- competing scenarios: a table, not a list ---------------
    # Scenario | status, with the rejection reason on its own
    # line underneath (clarity pass).
    from .clarity import mono_table
    lines.append("")
    scenarios = assessment.get("competing_scenarios")
    if isinstance(scenarios, list) and scenarios:
        lines.append("Competing scenarios:")
        rows: list[list[str]] = []
        reasons: list[str] = []
        for s in scenarios:
            if isinstance(s, dict):
                scen = str(s.get("scenario") or "?")
                status = str(s.get("status") or "?")
                head, _, tail = status.partition(" — ")
                rows.append([scen, head.strip() or "?"])
                if tail.strip():
                    reasons.append(f"  ↳ {scen}: {tail.strip()}")
            else:
                rows.append([str(s), "?"])
        lines.extend(mono_table(["scenario", "status"], rows))
        lines.extend(reasons)
    elif isinstance(scenarios, dict):
        note = scenarios.get("note") or \
            "this route produces no competing scenarios"
        lines.append(f"Competing scenarios: not produced — {note}")
    else:
        lines.append("Competing scenarios: not produced — "
                     "this route produces no competing scenarios")

    # --- selected action / rejected alternatives ------------------
    if dec.get("selected_action"):
        lines.append(f"Selected action: {dec['selected_action']}")
    for alt in dec.get("rejected_alternatives") or []:
        lines.append(f"Rejected alternative: {alt}")
    if dec.get("floor_authority"):
        lines.append(
            "Floors used (which score floor decided this): "
            f"{dec['floor_authority']}")

    # --- wired census evidence: a table --------------------------
    lines.append("")
    lines += _census_table(rec)

    # --- capability markers, merged into one coverage line -------
    # The markers restate the census facts above (one sentence
    # each); a compact coverage line keeps every fact without
    # the second wall of text.
    lines.append("")
    markers = assessment.get("capability_markers") or {}
    if markers:
        lines.append("Coverage: " + _coverage_line(markers))
    else:
        lines.append("Coverage: none recorded on this record")
    return "\n".join(lines)
