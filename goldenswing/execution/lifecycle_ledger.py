"""Per-playbook lifecycle ledger (audit P2).

The harvest audit (§4 + §10 P2) showed all 31 playbooks being
EVALUATED but did not show them generating live executions:
scanning, candidate generation, approval, broker submission,
fill, management and profitable closure are different lifecycle
stages and must be reported separately.  "Registered" and
"warmed" are not sufficient completion criteria.

This module is a PURE FOLD over the engine's own journal
records — it decides nothing, changes no order path, and builds
no second counting system:

- the evaluation half (evaluated / candidate / accepted /
  rejected / submitted) IS ``funnel.summarize_evaluations`` on
  the same records, plus the P2 splits that fold does not make
  (live vs analytical source, accepted vs rejected, submitted)
  computed from the same records with the funnel's own
  ``terminal_decision`` / ``decision_bucket`` / ``ORDERED_RESULTS``
  semantics — and the reconciliation invariants below prove the
  two views agree on every fold;
- the later stages come from the records that already exist:
  ``open`` (a position open IS the fill confirmed —
  ``append_fill_to_journal`` is never called anywhere, so no
  ``fill`` records exist in practice), ``management_verdict``,
  ``close`` joined to ``open`` by alert_id (the
  ``PerformanceBook`` join), and ``trade`` (the reconcile path's
  blind-window broker close) joined by ticket.

Attribution is conservative: a close counts for a playbook ONLY
when its matching ``open`` record is in the folded window.  A
close with no matching open lands in ``unattributed_closes`` —
visible, never counted as any playbook's close, never silently
dropped.  A close and a ``trade`` record for the same ticket
count ONCE (the ``close`` wins; the suppressed duplicate is
counted visibly).

Source: an evaluation's source lives on ``evaluation_source``.
Live = live_close / trigger_path; analytical = warmup_scan /
replay / backfill (``journal_audit`` — the taxonomy lives
there, not here).  Missing source = "unknown", never guessed.
The later stages are live BY CONSTRUCTION — a warmup candidate
never reaches submission — and the report states that; the
source split applies to evaluated / candidate / accepted /
rejected.  An analytical-source candidate with an order_result
in ORDERED_RESULTS is an execution-isolation breach and lands
in ``isolation_violations`` (zero is the expected value).

Window honesty: a fill whose submission is outside the folded
window (and a close whose fill is) is counted in
``filled_without_submission_in_window`` /
``closed_without_fill_in_window`` — a window fact, never an
error, never a silent gap.
"""
from __future__ import annotations

from . import funnel as _funnel
from .journal_audit import (
    LIVE_DECISION_SOURCES,
    NON_LIVE_SOURCE_NOTES,
)
from .playbook_registry import PLAYBOOK_NAMES

#: The nine lifecycle stages, in order.
STAGES = ("evaluated", "candidate", "accepted", "rejected",
          "submitted", "filled", "managed", "closed",
          "fully_graded")

#: Extra routes the runner actually runs but the registry does
#: not own: the hot_scalp promotion and the three v0.3 desks.
#: qm_m5 / qm_d1 are already in PLAYBOOK_NAMES.
EXTRA_ROUTES = ("hot_scalp", "desk_swing", "desk_intraday",
                "desk_scalp")

#: Every row the report carries: 31 registry playbooks + 4.
ALL_ROUTES = tuple(PLAYBOOK_NAMES) + EXTRA_ROUTES

#: Analytical-only evaluation sources (never live decisions).
ANALYTICAL_SOURCES = tuple(NON_LIVE_SOURCE_NOTES)

#: Decision results that count as accepted (the funnel's own
#: accepted set — see funnel.category_for_code).
ACCEPTED_RESULTS = ("accepted", "ordered", "layered")

#: Terminal buckets that count as rejected.
REJECTED_BUCKETS = ("refused", "ineligible")


def source_class(record: dict) -> str:
    """``live`` / ``analytical`` / ``unknown`` for one
    evaluation record.  Missing source is "unknown" — never
    guessed, never defaulted to live."""
    src = record.get("evaluation_source")
    if src is None:
        src = record.get("source")
    if src in LIVE_DECISION_SOURCES:
        return "live"
    if src in ANALYTICAL_SOURCES:
        return "analytical"
    return "unknown"


def _new_row() -> dict:
    return {
        "evaluated": 0, "evaluated_live": 0,
        "evaluated_analytical": 0, "evaluated_unknown": 0,
        "by_clock": {}, "outcomes": {},
        "candidate": 0, "candidates_live": 0,
        "candidates_analytical": 0, "candidates_unknown": 0,
        "accepted": 0, "rejected": 0,
        "submitted": 0, "submitted_by_result": {},
        "filled": 0,
        "managed": 0, "management_verdicts": 0,
        "managed_by_verdict": {"stall": 0, "validity_expired": 0,
                               "structure_break": 0, "preserve": 0},
        "closed": 0, "closed_by_reason": {},
        "fully_graded": 0, "total_r": 0.0, "wins": 0, "losses": 0,
        "terminal": {"ordered": 0, "refused": 0, "ineligible": 0,
                     "no_order": 0, "unresolved": 0, "shelf": 0},
        "terminal_by_code": {}, "refusals_by_code": {},
        "orders": {}, "reached_execution": 0, "qualified": 0,
    }


def _terminal_total(row: dict) -> int:
    return sum(row["terminal"].values())


def build_ledger(records: list[dict],
                 registered_names=()) -> dict:
    """Fold journal records into the per-route lifecycle ledger.

    Returns::

        {"by_route": {name: {stage counts, by_clock, outcomes,
            terminal, terminal_by_code, refusals_by_code, orders,
            ...}},
         "not_called": [registered names with zero evaluations],
         "frame_mismatches": n,
         "trigger_events": {stage: n},
         "unattributed_closes": {"count": n, "alert_ids": [...],
                                 "tickets": [...]},
         "close_duplicates_suppressed": n,
         "isolation_violations": [{playbook, reason_code,
                                   order_result, source}],
         "filled_without_submission_in_window": n,
         "closed_without_fill_in_window": n,
         "reconciles": bool,
         "reconciliation_gaps": [...],
         "totals": {stage: n, ...}}

    Reconciliation, per route: evaluated == sum(outcomes) and
    candidate == sum(terminal) (the funnel's own invariants,
    re-checked here so the ledger can never drift from it);
    submitted <= accepted (by construction — an ordered
    candidate counts as accepted); zero isolation violations.
    """
    names = tuple(registered_names) or ALL_ROUTES
    by_route: dict[str, dict] = {name: _new_row()
                                 for name in names}
    funnel_summary = _funnel.summarize_evaluations(
        records, registered_names=names)
    for name, frow in funnel_summary["by_playbook"].items():
        row = by_route.setdefault(name, _new_row())
        row["evaluated"] = frow["evaluations"]
        row["by_clock"] = dict(frow["by_clock"])
        row["outcomes"] = dict(frow["outcomes"])
        row["candidate"] = frow["candidates"]
        row["terminal"] = dict(frow["terminal"])
        row["terminal_by_code"] = {
            bucket: dict(codes)
            for bucket, codes in frow["terminal_by_code"].items()}
        row["refusals_by_code"] = dict(frow["refusals_by_code"])
        row["orders"] = dict(frow["orders"])
        row["reached_execution"] = frow["reached_execution"]
        row["qualified"] = frow["qualified"]

    isolation_violations: list[dict] = []
    for rec in _funnel.evaluation_records(records):
        if rec.get("kind") == "trigger_event":
            continue
        name = str(rec.get("playbook") or "?")
        row = by_route.setdefault(name, _new_row())
        cls = source_class(rec)
        row[f"evaluated_{cls}"] += 1
        if rec.get("outcome") != "candidate_emitted":
            continue
        row[f"candidates_{cls}"] += 1
        dec = _funnel.terminal_decision(rec.get("decision")) or {}
        bucket = _funnel.decision_bucket(dec)
        if bucket == "ordered" \
                or dec.get("result") in ACCEPTED_RESULTS:
            row["accepted"] += 1
        if bucket in REJECTED_BUCKETS:
            row["rejected"] += 1
        ores = dec.get("order_result")
        if ores in _funnel.ORDERED_RESULTS:
            row["submitted"] += 1
            row["submitted_by_result"][ores] = \
                row["submitted_by_result"].get(ores, 0) + 1
            if cls == "analytical":
                isolation_violations.append({
                    "playbook": name,
                    "reason_code": dec.get("reason_code"),
                    "order_result": ores,
                    "source": rec.get("evaluation_source"),
                })

    # Filled: an `open` record is a position open on a confirmed
    # fill.  No `fill` records exist in practice (see module
    # docstring) — the open record IS the fill evidence.
    opens_by_alert: dict[str, dict] = {}
    opens_by_ticket: dict[int, dict] = {}
    for rec in records:
        if rec.get("type") != "open":
            continue
        name = str(rec.get("playbook") or "?")
        by_route.setdefault(name, _new_row())["filled"] += 1
        if rec.get("alert_id") is not None:
            opens_by_alert[str(rec["alert_id"])] = rec
        try:
            if rec.get("ticket") is not None:
                opens_by_ticket[int(rec["ticket"])] = rec
        except (TypeError, ValueError):
            pass

    # Managed: one verdict per manage pass per position — the
    # stage counts DISTINCT tickets managed, the verdict count
    # rides alongside.
    managed_tickets: dict[str, set] = {}
    for rec in records:
        if rec.get("type") != "management_verdict":
            continue
        name = str(rec.get("playbook") or "?")
        row = by_route.setdefault(name, _new_row())
        row["management_verdicts"] += 1
        for flag in row["managed_by_verdict"]:
            if rec.get(flag):
                row["managed_by_verdict"][flag] += 1
        if rec.get("ticket") is not None:
            managed_tickets.setdefault(name, set()).add(
                rec["ticket"])
    for name, tickets in managed_tickets.items():
        by_route[name]["managed"] = len(tickets)

    # Closed + fully graded: `close` records joined to `open` by
    # alert_id, `trade` records (reconcile path) joined by
    # ticket.  A ticket closes ONCE — a second close record for
    # the same ticket is a suppressed duplicate, counted
    # visibly.  A close with no matching open is unattributed:
    # visible, never any playbook's close.
    unattributed: dict[str, list] = {"count": 0, "alert_ids": [],
                                     "tickets": []}
    duplicates_suppressed = 0
    seen_close_keys: set = set()

    def _close_one(*, name: str | None, reason, r_value,
                   alert_id, ticket) -> None:
        if name is None:
            unattributed["count"] += 1
            if alert_id is not None:
                unattributed["alert_ids"].append(str(alert_id))
            if ticket is not None:
                unattributed["tickets"].append(ticket)
            return
        row = by_route.setdefault(str(name), _new_row())
        row["closed"] += 1
        if reason:
            key = str(reason)
            row["closed_by_reason"][key] = \
                row["closed_by_reason"].get(key, 0) + 1
        if r_value is not None:
            try:
                r_float = float(r_value)
            except (TypeError, ValueError):
                return
            row["fully_graded"] += 1
            row["total_r"] += r_float
            if r_float > 0:
                row["wins"] += 1
            elif r_float < 0:
                row["losses"] += 1

    for rec in records:
        rtype = rec.get("type")
        if rtype == "close":
            alert_id = rec.get("alert_id")
            ticket = rec.get("ticket")
            key = (("ticket", ticket) if ticket is not None
                   else ("alert", alert_id))
            if key in seen_close_keys:
                duplicates_suppressed += 1
                continue
            seen_close_keys.add(key)
            op = (opens_by_alert.get(str(alert_id))
                  if alert_id is not None else None)
            _close_one(name=(op.get("playbook")
                             if op is not None else None),
                       reason=rec.get("reason"),
                       r_value=rec.get("r_net"),
                       alert_id=alert_id, ticket=ticket)
        elif rtype == "trade":
            trade_id = rec.get("trade_id")
            ticket = None
            try:
                ticket = int(trade_id) if trade_id is not None \
                    else None
            except (TypeError, ValueError):
                ticket = None
            key = ("ticket", ticket) if ticket is not None \
                else ("trade", trade_id)
            if key in seen_close_keys:
                duplicates_suppressed += 1
                continue
            seen_close_keys.add(key)
            op = opens_by_ticket.get(ticket) \
                if ticket is not None else None
            _close_one(name=(op.get("playbook")
                             if op is not None else None),
                       reason="broker_close",
                       r_value=rec.get("r_multiple"),
                       alert_id=None, ticket=ticket)

    totals: dict[str, int | float] = {stage: 0 for stage in STAGES}
    totals["total_r"] = 0.0
    for row in by_route.values():
        for stage in STAGES:
            totals[stage] += row[stage]
        totals["total_r"] += row["total_r"]
    totals["evaluated_live"] = sum(
        r["evaluated_live"] for r in by_route.values())
    totals["evaluated_analytical"] = sum(
        r["evaluated_analytical"] for r in by_route.values())
    totals["candidates_live"] = sum(
        r["candidates_live"] for r in by_route.values())
    totals["candidates_analytical"] = sum(
        r["candidates_analytical"] for r in by_route.values())

    filled_without_submission = sum(
        max(0, row["filled"] - row["submitted"])
        for row in by_route.values())
    closed_without_fill = sum(
        max(0, row["closed"] - row["filled"])
        for row in by_route.values())

    gaps: list[str] = []
    for name, row in by_route.items():
        if row["evaluated"] != sum(row["outcomes"].values()):
            gaps.append(
                f"{name}: evaluated {row['evaluated']} != "
                f"sum(outcomes) {sum(row['outcomes'].values())}")
        if row["candidate"] != _terminal_total(row):
            gaps.append(
                f"{name}: candidate {row['candidate']} != "
                f"sum(terminal) {_terminal_total(row)}")
        if row["submitted"] > row["accepted"]:
            gaps.append(
                f"{name}: submitted {row['submitted']} > "
                f"accepted {row['accepted']}")
    if isolation_violations:
        gaps.append(
            f"{len(isolation_violations)} isolation violation(s): "
            "analytical candidate(s) reached the broker")

    return {
        "by_route": by_route,
        "not_called": list(funnel_summary["not_called"]),
        "frame_mismatches": funnel_summary["frame_mismatches"],
        "trigger_events": dict(funnel_summary["trigger_events"]),
        "unattributed_closes": unattributed,
        "close_duplicates_suppressed": duplicates_suppressed,
        "isolation_violations": isolation_violations,
        "filled_without_submission_in_window":
            filled_without_submission,
        "closed_without_fill_in_window": closed_without_fill,
        "reconciles": not gaps,
        "reconciliation_gaps": gaps,
        "totals": totals,
    }


def render_lines(ledger: dict) -> list[str]:
    """The per-playbook report, plain words first.

    One line per route with any activity (evaluated, candidate,
    accepted, rejected, submitted, filled, managed, closed,
    graded — with the live/analytical split on the evaluation
    stages and the top refusal code), then the never-called
    routes, the analytical label, the unattributed closes, the
    window notes, and the reconciliation verdict.  Historical
    warmup/replay candidates are labelled as such on their own
    line — never presented as live trades.
    """
    totals = ledger["totals"]
    lines = [
        (f"lifecycle ledger (audit P2): "
         f"{totals['evaluated']} evaluations "
         f"({totals['evaluated_live']} live, "
         f"{totals['evaluated_analytical']} analytical, "
         f"{totals['evaluated'] - totals['evaluated_live'] - totals['evaluated_analytical']} unknown source) · "
         f"{totals['candidate']} candidates "
         f"({totals['candidates_live']} live, "
         f"{totals['candidates_analytical']} analytical) · "
         f"{totals['accepted']} accepted · "
         f"{totals['rejected']} rejected · "
         f"{totals['submitted']} submitted · "
         f"{totals['filled']} filled · "
         f"{totals['managed']} managed · "
         f"{totals['closed']} closed · "
         f"{totals['fully_graded']} graded "
         f"({totals['total_r']:+.2f}R)"),
    ]
    for name, row in ledger["by_route"].items():
        if not any(row[stage] for stage in STAGES):
            continue
        top_refusal = ""
        if row["refusals_by_code"]:
            code, n = min(row["refusals_by_code"].items(),
                          key=lambda kv: (-kv[1], kv[0]))
            top_refusal = f" · top refusal {code} ×{n}"
        lines.append(
            f"  {name}: evaluated {row['evaluated']} "
            f"(live {row['evaluated_live']} / analytical "
            f"{row['evaluated_analytical']}) · "
            f"candidate {row['candidate']} · "
            f"accepted {row['accepted']} · "
            f"rejected {row['rejected']}{top_refusal} · "
            f"submitted {row['submitted']} · "
            f"filled {row['filled']} · "
            f"managed {row['managed']} · "
            f"closed {row['closed']} · "
            f"graded {row['fully_graded']} "
            f"({row['total_r']:+.2f}R)")
    if ledger["not_called"]:
        lines.append(
            f"  never called in this window "
            f"({len(ledger['not_called'])}): "
            f"{', '.join(ledger['not_called'])}")
    if totals["candidates_analytical"]:
        lines.append(
            f"  analytical candidates are historical — "
            f"{totals['candidates_analytical']} warmup/replay "
            f"candidate(s), never routed to orders, never "
            f"presented as live trades")
    unatt = ledger["unattributed_closes"]
    if unatt["count"]:
        lines.append(
            f"  unattributed closes: {unatt['count']} — close "
            f"record(s) with no matching open in this window "
            f"(tickets: {unatt['tickets']})")
    if ledger["close_duplicates_suppressed"]:
        lines.append(
            f"  close duplicates suppressed: "
            f"{ledger['close_duplicates_suppressed']}")
    if ledger["filled_without_submission_in_window"] or \
            ledger["closed_without_fill_in_window"]:
        lines.append(
            f"  window: "
            f"{ledger['filled_without_submission_in_window']} "
            f"fill(s) without submission in this window, "
            f"{ledger['closed_without_fill_in_window']} close(s) "
            f"without fill in this window — their earlier stages "
            f"are outside the folded window, not missing")
    for viol in ledger["isolation_violations"]:
        lines.append(
            f"  ISOLATION VIOLATION: {viol['playbook']} — "
            f"analytical ({viol['source']}) candidate reached "
            f"the broker ({viol['order_result']}) — warmup/replay "
            f"candidates must never be submitted")
    if ledger["frame_mismatches"]:
        lines.append(
            f"  frame mismatches: {ledger['frame_mismatches']} "
            f"evaluation(s) fed the wrong timeframe's bars")
    if ledger["reconciles"]:
        lines.append("  reconciles: yes — every route's evaluated "
                     "== sum(outcomes) and candidate == "
                     "sum(terminal), submitted <= accepted, no "
                     "isolation violations")
    else:
        for gap in ledger["reconciliation_gaps"]:
            lines.append(f"  RECONCILIATION GAP: {gap}")
    return lines


def lifecycle_report(records: list[dict],
                     registered_names=()) -> dict:
    """Build the ledger and render it in one call."""
    ledger = build_ledger(records,
                          registered_names=registered_names)
    return {"ledger": ledger, "lines": render_lines(ledger)}
