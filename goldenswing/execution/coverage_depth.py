"""Coverage depth: is the desk actually present everywhere?

Owner doctrine (2026-12-11): "always ready any time any sessions
any where" — measure coverage, participation, expectancy,
diversity, session coverage and missed opportunities, so
abstaining cannot hide behind win rate.

What existed before this module, traced in code:

- ``OpportunityLedger.stats()`` (consolidated_desk.py) — global
  counts only: evaluated / proposed / rejected / participation /
  expectancy / win rate.  No session, no playbook, no diversity.
- ``MissedTracker.summary()`` (opportunity.py) — global verdict
  counts + avoidable cost.  No session / playbook / reason split.
- ``funnel.summarize_evaluations()`` — per-playbook evaluations,
  outcomes, candidates, terminal buckets, refusals, not_called.
  No session dimension, although every evaluation record already
  carries a DST-aware session stamp (``record["session"]``,
  reader/session_timeframes.py — asia / london / overlap /
  newyork / off).  The stamp was written and never aggregated:
  nothing proved the engine was present and evaluating in every
  session.
- ``coverage_report.py`` — situation-configuration coverage (a
  different axis: which market configurations a live scenario
  describes), not session/playbook participation.

This module folds the records the engine already writes — funnel
evaluation records, missed-opportunity dicts, desk trade
outcomes — into the missing measurements:

- **Session presence**: per canonical session, evaluations,
  distinct playbooks present, candidates, terminal buckets,
  participation (ordered / candidates).  A session with zero
  evaluations is a named absence ("presence unproven"), never a
  silent zero.  Records without a session stamp count under
  ``unknown`` — named, never guessed into a session.
- **Per-playbook participation vs opportunity**: every registered
  playbook classified never_called / evaluated_never_fired /
  fired_never_ordered / ordered, with its no-setup share (the
  opportunity it saw and constructed no candidate from), its top
  refusal code, and the sessions it was present in.
- **Diversity of takes**: ordered candidates by playbook, by
  family (registry route) and by session — top share, Herfindahl
  concentration (HHI) and the effective number of contributors
  (1/HHI).  Zero ordered = named absence, not a fake 0.0.
- **Missed opportunities split** by session (from ``missed_at``
  through the same DST-aware authority), playbook, reason code
  and avoidability, with avoidable cost in R per session.
- **Expectancy split** by playbook, risk class and session.
  Outcome sessions ride the desk proposal's own clock vocabulary
  (asian / london / new_york / late_ny — mt5_runner's fixed-hour
  read for the unified assessment), which is NOT the funnel
  stamp's DST-aware vocabulary; rows are keyed verbatim and the
  source is named, never silently merged.
- **Blind spots** (2026-12-12 lane): the session x playbook
  matrix the fold now carries — where a playbook that fires
  elsewhere never fires (or is never even evaluated), each
  absence classified structural (its own definition restricts
  the entry session; mechanism cited in
  STRUCTURAL_SESSION_GATES) vs statistical (the setup did not
  form there).  ``candidate_matrix`` is the same measurement
  over replay candidate rows, with expectancy per cell and a
  bar-share baseline for near-zero cells; the missed split
  now also carries every resolved counterfactual's R per
  session, avoidable or not.

Observation-only: nothing here feeds a decision.  Absent data
reads as named absence throughout.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from .funnel import decision_bucket, terminal_decision

#: The canonical sessions (reader/session_timeframes.SESSIONS —
#: the DST-aware authority that stamps every evaluation record).
SESSIONS = ("asia", "london", "overlap", "newyork", "off")

SESSION_PLAIN = {
    "asia": "Asia",
    "london": "London",
    "overlap": "London/New York overlap",
    "newyork": "New York",
    "off": "off-hours",
    "unknown": "session not stamped",
}

_TERMINAL = ("ordered", "refused", "ineligible", "no_order",
             "unresolved", "shelf")

#: Playbooks whose ENTRY session is restricted by their own
#: definition (audited in code, 2026-12-12 blind-spot lane) —
#: absence outside ``allowed`` is STRUCTURAL (the mechanism
#: refuses/never forms there), never a statistical surprise.
#: Every other registered playbook declares session_scope="any"
#: and has no session/hour gate in its detector, so a zero cell
#: for it is statistical (the setup did not form / did not
#: survive its own pattern rules in that session).
STRUCTURAL_SESSION_GATES: dict[str, dict] = {
    "killzone_open": {
        "allowed": ("asia", "london", "overlap", "newyork"),
        "mechanism": "OPEN_SESSIONS=(asia, london, overlap, "
                     "newyork) — arms on every session-open "
                     "transition, setup dies at the session "
                     "boundary; off-hours never arms "
                     "(playbooks/killzone_open.py)"},
    "judas_swing": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "sweep is London-session only, of the frozen "
                     "Asia range; confirm/arm/retest phases are "
                     "bar-bounded after it, so Asia/off entries "
                     "are anchored out by construction "
                     "(playbooks/judas_swing.py)"},
    "session_opening_breakout": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "ENTRY_SESSIONS=(london, overlap, newyork) — "
                     "an entry read in Asia/off-hours is refused "
                     "as the family's declared time-honesty "
                     "cutoff (live/session_range.py, "
                     "playbooks/session_range.py)"},
    "session_opening_failure": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "ENTRY_SESSIONS=(london, overlap, newyork) — "
                     "declared time-honesty cutoff "
                     "(live/session_range.py)"},
    "session_drive_reversal": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "ENTRY_SESSIONS=(london, overlap, newyork) — "
                     "declared time-honesty cutoff; the sweep it "
                     "fades is London's raid of the Asia extreme "
                     "(live/session_range.py)"},
    "session_asia_sweep": {
        "allowed": ("london", "overlap", "newyork"),
        "mechanism": "ENTRY_SESSIONS=(london, overlap, newyork) — "
                     "declared time-honesty cutoff; the raid it "
                     "fades is London's (live/session_range.py)"},
    "auction_value_acceptance": {
        "allowed": ("london", "overlap", "newyork", "off"),
        "mechanism": "developing value needs >=10 H1 bars of the "
                     "NY trading day (starts 18:00 ET); Asia "
                     "holds bars 1-8 of the day, so the value "
                     "state is 'insufficient bars' all Asia "
                     "(live/developing_value.py MIN_BARS, "
                     "live/day_context.trading_day_key)"},
    "auction_value_rejection": {
        "allowed": ("london", "overlap", "newyork", "off"),
        "mechanism": "developing value 'insufficient bars' all "
                     "Asia (MIN_BARS=10 H1 bars of the NY "
                     "trading day; live/developing_value.py)"},
    "auction_lvn_traversal": {
        "allowed": ("london", "overlap", "newyork", "off"),
        "mechanism": "developing value 'insufficient bars' all "
                     "Asia (MIN_BARS=10 H1 bars of the NY "
                     "trading day; live/developing_value.py)"},
    "qm_d1": {
        "allowed": ("asia",),
        "mechanism": "D1-clock playbook: the entry bar is a D1 bar "
                     "opening 00:00 UTC, so its session label is "
                     "always asia — a labelling artifact of the "
                     "daily clock, not Asia presence "
                     "(playbooks/qm_d1.py, registry native_tf=D1)"},
}

_TOKEN = re.compile(r"[a-z][a-z0-9_]*\Z")
_CODE = re.compile(r"[a-z][a-z0-9_.]*\Z")


def _token(v, fallback, *, dots=False):
    """Canonical identity token or the named fallback: a
    respelled/homoglyph/whitespace identity is not a second
    playbook/session/code in the census (census5a)."""
    pat = _CODE if dots else _TOKEN
    return v if isinstance(v, str) and len(v) <= 80 \
        and pat.match(v) else fallback


def _sound_r(v):
    """A real R multiple or None: string/bool/NaN/inf is
    corrupt, never coerced into expectancy (census5a)."""
    if isinstance(v, (bool, str, bytes, complex)):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) and abs(f) <= 1e6 else None


def _count(v):
    """Exact non-negative count or 0 for junk."""
    if isinstance(v, bool):
        return 0
    if isinstance(v, int) or (isinstance(v, float)
                              and math.isfinite(v)
                              and v.is_integer()):
        return max(0, min(int(v), 10 ** 12))
    return 0


def _registered_pairs(registered) -> dict:
    """(name, route) pairs, sanitized and deduped first-wins:
    junk entries and respelled duplicates never mint extra
    registered playbooks."""
    if isinstance(registered, dict):
        registered = list(registered.items())
    routes: dict[str, str] = {}
    try:
        entries = list(registered or [])
    except TypeError:
        return routes
    for entry in entries:
        if not isinstance(entry, (tuple, list)) \
                or len(entry) != 2:
            continue
        name = _token(entry[0], None)
        if name is None or name in routes:
            continue
        routes[name] = _token(entry[1], "unregistered")
    return routes


def _parse_ts(ts):
    """Aware/naive timestamp -> comparable UTC-naive datetime,
    or None for junk (bool/number/unparseable)."""
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(
                ts.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(ts, datetime):
        return None
    if ts.tzinfo is not None:
        ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
    return ts


def _session_of_record(rec: dict) -> str:
    """The record's own session stamp (evaluation instant first,
    candidate bar second); ``unknown`` when unstamped — named,
    never derived here from a second clock."""
    stamp = rec.get("session")
    if not isinstance(stamp, dict):
        return "unknown"
    for key in ("evaluation", "candidate_bar"):
        part = stamp.get(key)
        if not isinstance(part, dict):
            continue
        name = part.get("session")
        # Canonical sessions only: "Asia"/homoglyph/123 stamps
        # minted phantom sessions the report never showed, so
        # session rows stopped reconciling with the total.
        if name in SESSIONS:
            return name
    return "unknown"


def _session_of_ts(ts) -> str:
    """Session for a bare timestamp (missed_at, candidate time)
    through the one DST-aware authority.  Unparseable = unknown."""
    parsed = _parse_ts(ts)
    if parsed is None:
        return "unknown"
    try:
        from ..reader.session_timeframes import session_of
        name = session_of(
            parsed.replace(tzinfo=timezone.utc)
            if isinstance(ts, str) and ("+" in ts or "Z" in ts)
            else ts if isinstance(ts, datetime) else parsed)[0]
        return name if name in SESSIONS else "unknown"
    except Exception:  # noqa: BLE001 — absence stays named
        return "unknown"


# ------------------------------------------------------------ fold

def new_state() -> dict:
    """Incremental fold state (the runner folds each evaluation
    record as it is emitted, like the funnel counters; a restart
    resets it — the journal is the durable record and
    :func:`measure_records` replays it through the same fold)."""
    return {"evaluations": 0, "sessions": {}, "playbooks": {},
            "matrix": {}, "first_ts": None, "last_ts": None}


def _slot() -> dict:
    return {"evaluations": 0, "outcomes": {}, "candidates": 0,
            "terminal": {b: 0 for b in _TERMINAL},
            "refusals_by_code": {}, "playbooks": {},
            "sessions": {}}


def fold_record(state: dict, rec: dict) -> None:
    """Fold ONE journal record.  Non-evaluation and trigger-event
    records are ignored (trigger lifecycle is the funnel's count,
    not an evaluation presence).  Never raises into the caller:
    a malformed record counts as an evaluation under unknown
    session/playbook rather than breaking the signal path — the
    runner still guards the call."""
    if not isinstance(rec, dict) \
            or rec.get("type") != "evaluation" \
            or rec.get("kind") == "trigger_event":
        return
    session = _session_of_record(rec)
    name = _token(rec.get("playbook"), "?")
    outcome = _token(rec.get("outcome"), "?")
    state["evaluations"] = _count(state.get("evaluations")) + 1
    ts = _parse_ts(rec.get("ts"))
    if ts is not None:
        # Clock extremes, not arrival order: an out-of-order
        # record must not move last_ts backwards (stale stamp
        # presented as the latest evidence).
        for key, better in (("first_ts", min), ("last_ts", max)):
            cur = _parse_ts(state.get(key))
            state[key] = (better(cur, ts) if cur else ts) \
                .isoformat()
    for slot in (state["sessions"].setdefault(session, _slot()),
                 state["playbooks"].setdefault(name, _slot())):
        slot["evaluations"] += 1
        slot["outcomes"][outcome] = \
            slot["outcomes"].get(outcome, 0) + 1
    state["sessions"][session]["playbooks"][name] = \
        state["sessions"][session]["playbooks"].get(name, 0) + 1
    state["playbooks"][name]["sessions"][session] = \
        state["playbooks"][name]["sessions"].get(session, 0) + 1
    # Session x playbook matrix: the blind-spot fold.  A state
    # built before this fold existed gets the matrix lazily.
    cell = state.setdefault("matrix", {}).setdefault(
        f"{session}|{name}",
        {"evaluations": 0, "candidates": 0, "ordered": 0,
         "refused": 0})
    cell["evaluations"] += 1
    if outcome == "candidate_emitted":
        dec = terminal_decision(rec.get("decision")) or {}
        bucket = decision_bucket(dec)
        code = _token(dec.get("reason_code"), None, dots=True) \
            or _token(rec.get("reason_code"), None, dots=True) \
            or "no_code_recorded"
        for slot in (state["sessions"][session],
                     state["playbooks"][name]):
            slot["candidates"] += 1
            slot["terminal"][bucket] += 1
            if bucket == "refused":
                slot["refusals_by_code"][code] = \
                    slot["refusals_by_code"].get(code, 0) + 1
        cell["candidates"] += 1
        if bucket in ("ordered", "refused"):
            cell[bucket] += 1


# ------------------------------------------------------------ measure

def _blind_class(playbook: str, session: str) -> tuple[str, str]:
    """(class, mechanism) for a zero cell: structural when the
    playbook's own definition restricts its entry session
    (STRUCTURAL_SESSION_GATES), statistical otherwise — the
    setup genuinely did not form/survive there."""
    gate = STRUCTURAL_SESSION_GATES.get(playbook)
    if gate and session not in gate["allowed"]:
        return "structural", gate["mechanism"]
    return "statistical", ""


def blind_spots_from_matrix(matrix: dict, registered=()) -> list[dict]:
    """Per (playbook, session) absences from the fold matrix.

    ``presence_blind``: evaluated in some session, never
    evaluated in this one.  ``fire_blind``: evaluated here,
    constructed no candidate here, but fired elsewhere.
    Each row carries its structural/statistical class and, for
    structural rows, the code mechanism that anchors it out.
    Playbooks with no evaluations at all are never_called (the
    participation class already names them), not blind spots.
    """
    if not isinstance(matrix, dict):
        matrix = {}
    names = list(_registered_pairs(registered)) or sorted(
        {k.split("|", 1)[1] for k in matrix
         if isinstance(k, str) and "|" in k
         and k.split("|", 1)[0] in SESSIONS
         and _token(k.split("|", 1)[1], None)})
    out = []
    for name in names:
        cells = {}
        for sess in SESSIONS:
            raw = matrix.get(f"{sess}|{name}")
            raw = raw if isinstance(raw, dict) else {}
            ev = _count(raw.get("evaluations"))
            cells[sess] = {
                "evaluations": ev,
                # Candidates cannot exceed evaluations.
                "candidates": min(_count(raw.get("candidates")),
                                  ev)}
        total_ev = sum(c["evaluations"] for c in cells.values())
        total_cand = sum(c["candidates"] for c in cells.values())
        if not total_ev:
            continue
        for session in SESSIONS:
            cell = cells[session]
            if not cell["evaluations"]:
                kind = "presence_blind"
            elif not cell["candidates"] and total_cand:
                kind = "fire_blind"
            else:
                continue
            cls, mech = _blind_class(name, session)
            out.append({
                "playbook": name, "session": session,
                "plain": SESSION_PLAIN[session], "kind": kind,
                "class": cls, "mechanism": mech,
                "evaluations": cell["evaluations"],
                "candidates_elsewhere": total_cand
                - cell["candidates"],
                "evaluations_elsewhere": total_ev
                - cell["evaluations"],
            })
    return out


def _diversity(counts: dict) -> dict | None:
    """Concentration of takes: top contributor + share, HHI, and
    the effective number of contributors (1/HHI — "the takes
    behave like N equal contributors").  None when nothing was
    taken: absence, not zero diversity."""
    if not isinstance(counts, dict) or any(
            _count(v) != v or isinstance(v, bool)
            for v in counts.values()):
        return None
    total = sum(counts.values())
    if not total:
        return None
    shares = {k: v / total for k, v in counts.items() if v}
    hhi = sum(s * s for s in shares.values())
    top = max(shares, key=lambda k: shares[k])
    return {"total": total, "contributors": len(shares),
            "top": top, "top_share": round(shares[top], 4),
            "hhi": round(hhi, 4),
            "effective_n": round(1.0 / hhi, 2) if hhi else None}


def _expectancy_rows(outcomes: list[dict], key: str) -> list[dict]:
    groups: dict[str, list[float]] = {}
    for o in outcomes or []:
        if not isinstance(o, dict):
            continue
        r = _sound_r(o.get("r"))
        if r is None:
            continue
        # Desk-clock/risk labels ride verbatim (LOW, asian):
        # ASCII token, case preserved, junk named unknown.
        raw = o.get(key)
        name = raw if isinstance(raw, str) and len(raw) <= 80 \
            and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", raw) \
            else "unknown"
        groups.setdefault(name, []).append(r)
    return [{"name": name, "closed": len(rs),
             "total_r": round(sum(rs), 2),
             "expectancy": round(sum(rs) / len(rs), 3),
             "win_rate": round(
                 sum(1 for r in rs if r > 0) / len(rs), 3)}
            for name, rs in sorted(
                groups.items(),
                key=lambda kv: -len(kv[1]))]


def measure(state: dict, *, registered=(), missed=(),
            outcomes=()) -> dict:
    """The coverage-depth report from a folded state.

    ``registered`` is (name, route) pairs for the whole registry
    (route = the family axis); playbooks seen in records but not
    registered still get rows, route ``unregistered``.
    ``missed`` is MissedTracker dicts; ``outcomes`` desk outcome
    dicts (playbook / risk_class / session / r)."""
    routes = _registered_pairs(registered)
    if not isinstance(state, dict):
        state = new_state()
    for group in ("sessions", "playbooks"):
        slots = state.get(group)
        if not isinstance(slots, dict):
            state[group] = {}
            continue
        for slot_name, slot in list(slots.items()):
            if not isinstance(slot, dict):
                slots[slot_name] = _slot()
                continue
            for field in ("evaluations", "candidates"):
                slot[field] = _count(slot.get(field))
            term = slot.get("terminal")
            slot["terminal"] = {
                b: _count(term.get(b)) if isinstance(term, dict)
                else 0 for b in _TERMINAL}
            for field in ("outcomes", "refusals_by_code",
                          "playbooks", "sessions"):
                vals = slot.get(field)
                slot[field] = {
                    k: _count(v) for k, v in vals.items()
                    if isinstance(k, str)} \
                    if isinstance(vals, dict) else {}
    state["evaluations"] = _count(state.get("evaluations"))
    sessions = []
    for name in SESSIONS + ("unknown",):
        slot = state["sessions"].get(name) or _slot()
        cand = slot["candidates"]
        sessions.append({
            "session": name, "plain": SESSION_PLAIN[name],
            "evaluations": slot["evaluations"],
            "playbooks_present": len(slot["playbooks"]),
            "candidates": cand,
            "terminal": dict(slot["terminal"]),
            "participation": (round(
                slot["terminal"]["ordered"] / cand, 4)
                if cand else None),
            "present": slot["evaluations"] > 0,
        })
    absent_sessions = [s["session"] for s in sessions
                       if s["session"] in SESSIONS
                       and not s["present"]]

    playbooks = []
    names = list(routes) + [n for n in state["playbooks"]
                            if n not in routes]
    for name in names:
        slot = state["playbooks"].get(name) or _slot()
        ev, cand = slot["evaluations"], slot["candidates"]
        ordered = slot["terminal"]["ordered"]
        if not ev:
            cls = "never_called"
        elif not cand:
            cls = "evaluated_never_fired"
        elif not ordered:
            cls = "fired_never_ordered"
        else:
            cls = "ordered"
        refusals = slot["refusals_by_code"]
        top_code = max(refusals, key=lambda c: refusals[c]) \
            if refusals else None
        playbooks.append({
            "name": name,
            "route": routes.get(name, "unregistered"),
            "class": cls, "evaluations": ev,
            "no_setup": slot["outcomes"].get("no_setup", 0),
            "no_setup_share": (round(
                slot["outcomes"].get("no_setup", 0) / ev, 4)
                if ev else None),
            "candidates": cand, "terminal": dict(slot["terminal"]),
            "top_refusal_code": top_code,
            "top_refusal_n": refusals.get(top_code, 0)
            if top_code else 0,
            "sessions_present": sorted(
                s for s in slot["sessions"] if s in SESSIONS),
        })
    by_class: dict[str, list[str]] = {}
    for p in playbooks:
        by_class.setdefault(p["class"], []).append(p["name"])

    ordered_by_pb = {p["name"]: p["terminal"]["ordered"]
                     for p in playbooks}
    ordered_by_family: dict[str, int] = {}
    for p in playbooks:
        ordered_by_family[p["route"]] = \
            ordered_by_family.get(p["route"], 0) \
            + p["terminal"]["ordered"]
    ordered_by_session = {s["session"]: s["terminal"]["ordered"]
                          for s in sessions}
    diversity = {
        "by_playbook": _diversity(ordered_by_pb),
        "by_family": _diversity(ordered_by_family),
        "by_session": _diversity(ordered_by_session),
    }

    missed_rows = [m for m in (missed or [])
                   if isinstance(m, dict)]
    missed_by_session: dict[str, dict] = {}
    missed_by_playbook: dict[str, int] = {}
    missed_by_reason: dict[str, int] = {}
    for m in missed_rows:
        sess = _session_of_ts(m.get("missed_at"))
        row = missed_by_session.setdefault(sess, {
            "session": sess, "plain": SESSION_PLAIN.get(
                sess, sess), "total": 0, "avoidable": 0,
            "avoidable_cost_r": 0.0,
            # Every resolved counterfactual, avoidable or not:
            # the R the refused/absent setups would have made
            # in this session (blind-spot cross-check).
            "counterfactual_n": 0, "counterfactual_r": 0.0,
            "counterfactual_outcomes": {}})
        row["total"] += 1
        cf = m.get("counterfactual")
        cf = cf if isinstance(cf, dict) else {}
        cf_r = _sound_r(cf.get("realized_r"))
        if cf_r is not None:
            row["counterfactual_n"] += 1
            row["counterfactual_r"] += cf_r
        oc = _token(cf.get("outcome"), None)
        if oc:
            row["counterfactual_outcomes"][oc] = \
                row["counterfactual_outcomes"].get(oc, 0) + 1
        if m.get("avoidability") == "avoidable":
            row["avoidable"] += 1
            if cf_r is not None:
                row["avoidable_cost_r"] += cf_r
        pb = _token(m.get("playbook"), "?")
        missed_by_playbook[pb] = missed_by_playbook.get(pb, 0) + 1
        code = _token(m.get("reason_code"), "?", dots=True)
        missed_by_reason[code] = missed_by_reason.get(code, 0) + 1
    for row in missed_by_session.values():
        row["avoidable_cost_r"] = round(row["avoidable_cost_r"], 2)
        row["counterfactual_r"] = round(
            row["counterfactual_r"], 2)

    outcome_rows = [o for o in (outcomes or [])
                    if isinstance(o, dict)
                    and _sound_r(o.get("r")) is not None]
    report = {
        "evaluations": state["evaluations"],
        "first_ts": state["first_ts"], "last_ts": state["last_ts"],
        "sessions": sessions,
        "absent_sessions": absent_sessions,
        "playbooks": playbooks,
        "playbooks_by_class": by_class,
        "blind_spots": blind_spots_from_matrix(
            state.get("matrix") or {},
            registered=list(routes.items())),
        "registered": len(routes),
        "diversity": diversity,
        "missed": {
            "total": len(missed_rows),
            "by_session": [missed_by_session[s]
                           for s in SESSIONS + ("unknown",)
                           if s in missed_by_session],
            "by_playbook": dict(sorted(
                missed_by_playbook.items(),
                key=lambda kv: -kv[1])),
            "by_reason": dict(sorted(
                missed_by_reason.items(), key=lambda kv: -kv[1])),
        },
        "expectancy": {
            "by_playbook": _expectancy_rows(outcome_rows,
                                            "playbook"),
            "by_risk_class": _expectancy_rows(outcome_rows,
                                              "risk_class"),
            # Desk-clock vocabulary, verbatim — see module doc.
            "by_session_desk_clock": _expectancy_rows(
                outcome_rows, "session"),
            "closed": len(outcome_rows),
        },
    }
    report["verdict_line"] = _verdict_line(report)
    return report


def measure_records(records, **kw) -> dict:
    """One-shot report over journal records (the same fold the
    live runner runs incrementally)."""
    state = new_state()
    for rec in records or []:
        fold_record(state, rec)
    return measure(state, **kw)


def _verdict_line(report: dict) -> str:
    ev = report["evaluations"]
    if not ev:
        return ("No evaluation recorded yet — session presence, "
                "participation and diversity are all unproven "
                "until the engine evaluates.")
    present = [s for s in report["sessions"]
               if s["session"] in SESSIONS and s["present"]]
    cand = sum(s["candidates"] for s in report["sessions"])
    ordered = sum(s["terminal"]["ordered"]
                  for s in report["sessions"])
    line = (f"Present in {len(present)} of {len(SESSIONS)} "
            f"sessions · {ev} evaluations · {cand} candidates · "
            f"{ordered} ordered")
    if report["absent_sessions"]:
        line += (" · NO evaluation recorded in "
                 + ", ".join(SESSION_PLAIN[s]
                             for s in report["absent_sessions"])
                 + " — presence there is unproven")
    div = report["diversity"]["by_playbook"]
    if div:
        line += (f" · takes behave like {div['effective_n']} "
                 f"equal playbooks (top: {div['top']} "
                 f"{div['top_share']:.0%})")
    elif cand:
        line += " · candidates fired but nothing ordered yet"
    return line + "."


# ------------------------------------------------------------ rendering

def render_lines(report: dict) -> list[str]:
    """Status-hub block: verdict first, plain words, only rows
    with something to say, zero rows collapsed into one line."""
    lines = [f"Verdict: {report['verdict_line']}"]
    if not report["evaluations"]:
        return lines
    for s in report["sessions"]:
        if not s["present"]:
            continue
        part = (f" · {s['participation']:.0%} of candidates "
                "ordered" if s["participation"] is not None
                else " · no candidate constructed")
        lines.append(
            f"  {s['plain']}: {s['evaluations']} evaluations by "
            f"{s['playbooks_present']} playbooks · "
            f"{s['candidates']} candidates · "
            f"{s['terminal']['ordered']} ordered · "
            f"{s['terminal']['refused']} refused{part}")
    if report["absent_sessions"]:
        lines.append(
            "  absent (zero evaluations — presence unproven): "
            + ", ".join(SESSION_PLAIN[s]
                        for s in report["absent_sessions"]))
    by_class = report["playbooks_by_class"]
    fired = [p for p in report["playbooks"]
             if p["class"] == "fired_never_ordered"]
    fired.sort(key=lambda p: -p["candidates"])
    for p in fired[:6]:
        why = (f" — top refusal {p['top_refusal_code']} "
               f"×{p['top_refusal_n']}"
               if p["top_refusal_code"] else "")
        lines.append(
            f"  {p['name']}: fired {p['candidates']}×, never "
            f"ordered{why}")
    if len(fired) > 6:
        lines.append(
            f"  …and {len(fired) - 6} more fired-never-ordered")
    never_fired = by_class.get("evaluated_never_fired") or []
    if never_fired:
        lines.append(
            f"  evaluated, never fired ({len(never_fired)}): "
            + ", ".join(never_fired))
    never_called = by_class.get("never_called") or []
    if never_called:
        lines.append(
            f"  never called ({len(never_called)} of "
            f"{report['registered']} registered): "
            + ", ".join(never_called))
    # Blind spots, collapsed by session: evaluated there but
    # never fired there, while firing elsewhere.  Structural
    # absences (the playbook's own session definition) are
    # counted apart from statistical ones — only the latter
    # are a coverage question.
    blind = [b for b in report.get("blind_spots") or []
             if b["kind"] == "fire_blind"]
    if blind:
        parts = []
        for session in SESSIONS:
            rows = [b for b in blind if b["session"] == session]
            if not rows:
                continue
            stat = [b["playbook"] for b in rows
                    if b["class"] == "statistical"]
            n_struct = len(rows) - len(stat)
            shown = ", ".join(stat[:4])
            if len(stat) > 4:
                shown += f" +{len(stat) - 4} more"
            part = f"{SESSION_PLAIN[session]} — {shown}" \
                if shown else SESSION_PLAIN[session]
            if n_struct:
                part += f" ({n_struct} structural)"
            parts.append(part)
        lines.append(
            "  blind spots (evaluated, never fired there): "
            + " · ".join(parts))
    div = report["diversity"]
    for axis, label in (("by_family", "family"),
                        ("by_session", "session")):
        d = div.get(axis)
        if d and d["total"] > 1:
            lines.append(
                f"  diversity by {label}: takes behave like "
                f"{d['effective_n']} equal {label}s "
                f"(top {d['top']} {d['top_share']:.0%} of "
                f"{d['total']})")
    missed = report["missed"]
    if missed["total"]:
        parts = [
            f"{r['plain']} {r['total']}"
            + (f" ({r['avoidable']} avoidable, "
               f"{r['avoidable_cost_r']:+.2f}R)"
               if r["avoidable"] else "")
            for r in missed["by_session"]]
        lines.append("  missed by session: " + " · ".join(parts))
    exp = report["expectancy"]
    if exp["closed"]:
        rows = [f"{r['name']} {r['expectancy']:+.2f}R×{r['closed']}"
                for r in exp["by_risk_class"]]
        lines.append(
            f"  expectancy by risk class ({exp['closed']} "
            "closed): " + " · ".join(rows))
    return lines


# ------------------------------------------------------------ route slice
def _reason(row) -> str:
    raw = row.get("reason") or row.get("exit_reason")
    return raw.strip().lower() if isinstance(raw, str) else ""


def _clean_bar_share(bar_share) -> dict:
    """Session bar shares in [0, 1] or absent: a string/NaN/
    >1 share judged near-zero blind spots on junk."""
    if not isinstance(bar_share, dict):
        return {}
    out = {}
    for sess in SESSIONS:
        v = bar_share.get(sess)
        if isinstance(v, (bool, str, bytes, complex)):
            continue
        try:
            f = float(v)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(f) and 0.0 <= f <= 1.0:
            out[sess] = f
    return out


def candidate_sessions(rows) -> dict:
    """One route's candidate rows (signal-web replay shape: time,
    r, reason) split by session through the DST-aware authority —
    where in the day this route actually constructs candidates,
    and what they earned there.  Sessions with no candidate are
    named absent; open rows count as candidates, not earnings."""
    by: dict[str, dict] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        sess = _session_of_ts(row.get("time"))
        slot = by.setdefault(sess, {
            "session": sess,
            "plain": SESSION_PLAIN.get(sess, sess),
            "candidates": 0, "finished": 0, "total_r": 0.0})
        slot["candidates"] += 1
        # Finished means a sound R was realized: a missing/junk
        # r fabricated a 0R finish, and a respelled " Open "
        # counted unfinished work as earnings (census5a).
        r = _sound_r(row.get("r"))
        if _reason(row) != "open" and r is not None:
            slot["finished"] += 1
            slot["total_r"] += r
    out = []
    for name in SESSIONS + ("unknown",):
        slot = by.get(name) or {
            "session": name, "plain": SESSION_PLAIN[name],
            "candidates": 0, "finished": 0, "total_r": 0.0}
        slot = dict(slot)
        slot["total_r"] = round(slot["total_r"], 2)
        slot["expectancy"] = (round(
            slot["total_r"] / slot["finished"], 3)
            if slot["finished"] else None)
        slot["present"] = slot["candidates"] > 0
        out.append(slot)
    absent = [s["session"] for s in out
              if s["session"] in SESSIONS and not s["present"]]
    total = sum(s["candidates"] for s in out)
    if not total:
        verdict = ("No candidate constructed in any session — "
                   "this route's session coverage is empty.")
    elif absent:
        verdict = (
            f"{total} candidates, none in "
            + ", ".join(SESSION_PLAIN[s] for s in absent)
            + " — the route is blind there on this replay.")
    else:
        verdict = (f"{total} candidates across all "
                   f"{len(SESSIONS)} sessions on this replay.")
    return {"sessions": out, "absent_sessions": absent,
            "candidates": total, "verdict_line": verdict}


#: A cell is near-zero when a playbook with at least this many
#: candidates overall puts fewer than a quarter of its
#: bar-share-expected candidates in the session (pre-declared
#: in the 2026-12-12 blind-spot lane, before measuring).
NEAR_ZERO_MIN_TOTAL = 20
NEAR_ZERO_FRACTION = 0.25


def candidate_matrix(rows, *, registered=(), bar_share=None) -> dict:
    """Session x playbook candidate matrix over replay rows.

    ``rows`` are candidate dicts: playbook, time (or entry_time),
    r (or r_net), reason (or exit_reason; "open" = unfinished,
    counted as a candidate, never as earnings — the
    candidate_sessions construction).  ``registered`` is
    (name, route) pairs; unregistered row playbooks still get
    rows.  ``bar_share`` is the measured share of bars per
    session (the participation baseline a cell is judged
    against); without it, near-zero is not judged.

    Returns per-session totals, per-playbook cells, per-family
    (route) cells, and the blind spots: zero cells for a
    playbook that fires elsewhere, plus near-zero cells,
    each classified structural/statistical with the mechanism
    for structural rows.
    """
    routes = _registered_pairs(registered)
    bar_share = _clean_bar_share(bar_share)

    def _cell():
        return {"candidates": 0, "finished": 0, "total_r": 0.0}

    playbooks: dict[str, dict] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        name = _token(row.get("playbook"), "?")
        sess = _session_of_ts(row.get("time")
                              or row.get("entry_time"))
        pb = playbooks.setdefault(name, {
            "name": name,
            "route": routes.get(name, "unregistered"),
            "cells": {s: _cell() for s in SESSIONS + ("unknown",)}})
        cell = pb["cells"][sess]
        cell["candidates"] += 1
        r = _sound_r(row.get("r"))
        if r is None and row.get("r") is None:
            r = _sound_r(row.get("r_net"))
        if _reason(row) != "open" and r is not None:
            cell["finished"] += 1
            cell["total_r"] += r
    for name, route in routes.items():
        playbooks.setdefault(name, {
            "name": name, "route": route,
            "cells": {s: _cell() for s in SESSIONS + ("unknown",)}})

    def _finish(cell):
        out = dict(cell)
        out["total_r"] = round(out["total_r"], 2)
        out["expectancy"] = (round(
            cell["total_r"] / cell["finished"], 3)
            if cell["finished"] else None)
        return out

    pb_rows = []
    for name in list(routes) + [n for n in playbooks
                                if n not in routes]:
        pb = playbooks[name]
        cells = {s: _finish(c) for s, c in pb["cells"].items()}
        total = sum(c["candidates"] for c in cells.values())
        finished = sum(c["finished"] for c in cells.values())
        total_r = round(sum(c["total_r"] for c in cells.values()), 2)
        pb_rows.append({
            "name": name, "route": pb["route"], "cells": cells,
            "candidates": total, "finished": finished,
            "total_r": total_r,
            "expectancy": (round(total_r / finished, 3)
                           if finished else None),
            "sessions_present": [s for s in SESSIONS
                                 if cells[s]["candidates"]],
        })

    sessions = []
    for session in SESSIONS + ("unknown",):
        cand = sum(p["cells"][session]["candidates"]
                   for p in pb_rows)
        finished = sum(p["cells"][session]["finished"]
                       for p in pb_rows)
        total_r = round(sum(p["cells"][session]["total_r"]
                            for p in pb_rows), 2)
        sessions.append({
            "session": session, "plain": SESSION_PLAIN[session],
            "candidates": cand, "finished": finished,
            "total_r": total_r,
            "expectancy": (round(total_r / finished, 3)
                           if finished else None),
            "playbooks_present": sum(
                1 for p in pb_rows
                if p["cells"][session]["candidates"]),
            "bar_share": bar_share.get(session),
        })

    families: dict[str, dict] = {}
    for p in pb_rows:
        fam = families.setdefault(p["route"], {
            "route": p["route"],
            # Unknown-session candidates belong to the family
            # too: omitting them made family totals lie below
            # the playbook totals they sum (census5a).
            "cells": {s: _cell()
                      for s in SESSIONS + ("unknown",)}})
        for session in SESSIONS + ("unknown",):
            c = p["cells"][session]
            fam["cells"][session]["candidates"] += c["candidates"]
            fam["cells"][session]["finished"] += c["finished"]
            fam["cells"][session]["total_r"] += c["total_r"]
    family_rows = [{
        "route": fam["route"],
        "cells": {s: _finish(c) for s, c in fam["cells"].items()},
    } for fam in families.values()]

    blind = []
    for p in pb_rows:
        if not p["candidates"]:
            continue
        for session in SESSIONS:
            cell = p["cells"][session]
            kind = None
            if not cell["candidates"]:
                kind = "zero"
            elif bar_share.get(session) \
                    and p["candidates"] >= NEAR_ZERO_MIN_TOTAL:
                expected = p["candidates"] \
                    * bar_share[session]
                if expected and cell["candidates"] < max(
                        2.0, NEAR_ZERO_FRACTION * expected):
                    kind = "near_zero"
            if kind is None:
                continue
            cls, mech = _blind_class(p["name"], session)
            blind.append({
                "playbook": p["name"], "route": p["route"],
                "session": session,
                "plain": SESSION_PLAIN[session], "kind": kind,
                "class": cls, "mechanism": mech,
                "candidates": cell["candidates"],
                "candidates_total": p["candidates"],
                "expectancy_elsewhere": p["expectancy"],
            })
    return {"sessions": sessions, "playbooks": pb_rows,
            "families": family_rows, "blind_spots": blind,
            "candidates": sum(p["candidates"] for p in pb_rows)}
