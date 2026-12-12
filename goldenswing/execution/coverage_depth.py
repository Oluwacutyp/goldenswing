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

Observation-only: nothing here feeds a decision.  Absent data
reads as named absence throughout.
"""
from __future__ import annotations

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


def _session_of_record(rec: dict) -> str:
    """The record's own session stamp (evaluation instant first,
    candidate bar second); ``unknown`` when unstamped — named,
    never derived here from a second clock."""
    stamp = rec.get("session") or {}
    for key in ("evaluation", "candidate_bar"):
        part = stamp.get(key) or {}
        name = part.get("session")
        if name:
            return str(name)
    return "unknown"


def _session_of_ts(ts) -> str:
    """Session for a bare timestamp (missed_at, candidate time)
    through the one DST-aware authority.  Unparseable = unknown."""
    if ts is None:
        return "unknown"
    try:
        from datetime import datetime

        from ..reader.session_timeframes import session_of
        if isinstance(ts, str):
            ts = datetime.fromisoformat(
                ts.replace("Z", "+00:00"))
        return str(session_of(ts)[0])
    except Exception:  # noqa: BLE001 — absence stays named
        return "unknown"


# ------------------------------------------------------------ fold

def new_state() -> dict:
    """Incremental fold state (the runner folds each evaluation
    record as it is emitted, like the funnel counters; a restart
    resets it — the journal is the durable record and
    :func:`measure_records` replays it through the same fold)."""
    return {"evaluations": 0, "sessions": {}, "playbooks": {},
            "first_ts": None, "last_ts": None}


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
    name = str(rec.get("playbook") or "?")
    outcome = str(rec.get("outcome") or "?")
    state["evaluations"] += 1
    ts = rec.get("ts")
    if ts:
        if state["first_ts"] is None:
            state["first_ts"] = str(ts)
        state["last_ts"] = str(ts)
    for slot in (state["sessions"].setdefault(session, _slot()),
                 state["playbooks"].setdefault(name, _slot())):
        slot["evaluations"] += 1
        slot["outcomes"][outcome] = \
            slot["outcomes"].get(outcome, 0) + 1
    state["sessions"][session]["playbooks"][name] = \
        state["sessions"][session]["playbooks"].get(name, 0) + 1
    state["playbooks"][name]["sessions"][session] = \
        state["playbooks"][name]["sessions"].get(session, 0) + 1
    if outcome == "candidate_emitted":
        dec = terminal_decision(rec.get("decision")) or {}
        bucket = decision_bucket(dec)
        code = dec.get("reason_code") or rec.get("reason_code") \
            or "no_code_recorded"
        for slot in (state["sessions"][session],
                     state["playbooks"][name]):
            slot["candidates"] += 1
            slot["terminal"][bucket] += 1
            if bucket == "refused":
                slot["refusals_by_code"][code] = \
                    slot["refusals_by_code"].get(code, 0) + 1


# ------------------------------------------------------------ measure

def _diversity(counts: dict) -> dict | None:
    """Concentration of takes: top contributor + share, HHI, and
    the effective number of contributors (1/HHI — "the takes
    behave like N equal contributors").  None when nothing was
    taken: absence, not zero diversity."""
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
        name = str(o.get(key) or "unknown")
        try:
            groups.setdefault(name, []).append(float(o["r"]))
        except (KeyError, TypeError, ValueError):
            continue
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
    routes = {str(n): str(r) for n, r in registered}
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

    missed_rows = list(missed or [])
    missed_by_session: dict[str, dict] = {}
    missed_by_playbook: dict[str, int] = {}
    missed_by_reason: dict[str, int] = {}
    for m in missed_rows:
        sess = _session_of_ts(m.get("missed_at"))
        row = missed_by_session.setdefault(sess, {
            "session": sess, "plain": SESSION_PLAIN.get(
                sess, sess), "total": 0, "avoidable": 0,
            "avoidable_cost_r": 0.0})
        row["total"] += 1
        if m.get("avoidability") == "avoidable":
            row["avoidable"] += 1
            cf = m.get("counterfactual") or {}
            if cf.get("realized_r") is not None:
                row["avoidable_cost_r"] += float(cf["realized_r"])
        pb = str(m.get("playbook") or "?")
        missed_by_playbook[pb] = missed_by_playbook.get(pb, 0) + 1
        code = str(m.get("reason_code") or "?")
        missed_by_reason[code] = missed_by_reason.get(code, 0) + 1
    for row in missed_by_session.values():
        row["avoidable_cost_r"] = round(row["avoidable_cost_r"], 2)

    outcome_rows = list(outcomes or [])
    report = {
        "evaluations": state["evaluations"],
        "first_ts": state["first_ts"], "last_ts": state["last_ts"],
        "sessions": sessions,
        "absent_sessions": absent_sessions,
        "playbooks": playbooks,
        "playbooks_by_class": by_class,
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

def candidate_sessions(rows) -> dict:
    """One route's candidate rows (signal-web replay shape: time,
    r, reason) split by session through the DST-aware authority —
    where in the day this route actually constructs candidates,
    and what they earned there.  Sessions with no candidate are
    named absent; open rows count as candidates, not earnings."""
    by: dict[str, dict] = {}
    for row in rows or []:
        sess = _session_of_ts(row.get("time"))
        slot = by.setdefault(sess, {
            "session": sess,
            "plain": SESSION_PLAIN.get(sess, sess),
            "candidates": 0, "finished": 0, "total_r": 0.0})
        slot["candidates"] += 1
        if row.get("reason") != "open":
            slot["finished"] += 1
            slot["total_r"] += float(row.get("r") or 0.0)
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
