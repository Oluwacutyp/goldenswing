"""Per-playbook lifecycle ledger (audit P2).

The harvest audit (§4 + §10 P2) showed every registered
playbook being EVALUATED but did not show them generating
live executions:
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

import math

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

#: Every row the report carries: every registry playbook
#: (derived, never counted by hand) + EXTRA_ROUTES.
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


def _plain_copy(value):
    """Deep copy of plain ledger data (dict/list/scalars).

    ``copy.deepcopy`` on the ~129-route ledger was a measurable
    slice of /status details latency (statuslat lane): its
    generic dispatch/memo machinery per node dwarfs the data.
    Ledger values are only dicts, lists and scalars by
    construction, so this recursive copy is exact — callers
    still cannot mutate folded state through the result."""
    if isinstance(value, dict):
        return {k: _plain_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain_copy(v) for v in value]
    return value


def _terminal_total(row: dict) -> int:
    return sum(row["terminal"].values())


class LedgerFold:
    """Incremental per-record fold for the lifecycle ledger —
    the SAME fold :func:`build_ledger` does, one record at a
    time, so /status details never loads the whole journal.

    ``build_ledger`` delegates to this class (one code path,
    never two copies that could drift).  The per-record fold
    assumes the journal's append-only order — an open always
    precedes its close — which is exactly the order
    ``build_ledger``'s five passes see in a real journal: the
    close loop there attributes against opens anywhere in the
    list, the fold against opens seen so far; on append-only
    input the two agree on every record.

    The runner owns one fold, subscribed to the journal index
    (``index_record`` / ``index_reset``), so the fold builds
    once at engine start and then advances with new records
    only.  :meth:`result` returns a deep copy — callers can
    never mutate the folded state.
    """

    def __init__(self, registered_names=()):
        if isinstance(registered_names, str):
            registered_names = (registered_names,)
        self._names = tuple(registered_names or ()) or ALL_ROUTES
        self.reset()

    def reset(self) -> None:
        """Clear all folded state (journal rebuilt / rotated)."""
        self._records_seen = 0
        self._by_route: dict[str, dict] = {
            name: _new_row() for name in self._names}
        self._funnel_by_playbook: dict[str, dict] = {}
        self._funnel_state: dict = {
            "frame_mismatches": 0, "trigger_events": {}}
        self._isolation_violations: list[dict] = []
        self._opens_by_alert: dict[str, dict] = {}
        self._opens_by_ticket: dict[int, dict] = {}
        self._managed_tickets: dict[str, set] = {}
        self._unattributed: dict[str, list] = {
            "count": 0, "alert_ids": [], "tickets": []}
        self._duplicates_suppressed = 0
        self._seen_close_keys: set = set()

    # -- journal-index subscriber interface --
    def index_record(self, rec: dict) -> None:
        self.add_record(rec)

    def index_reset(self) -> None:
        self.reset()

    @property
    def records_seen(self) -> int:
        """Records folded so far — the runner compares this to
        the journal index's record count before trusting the
        fold: equal means the fold saw every record."""
        return self._records_seen

    def add_record(self, rec: dict) -> None:
        """Fold one journal record, in journal order."""
        if not isinstance(rec, dict):
            return
        self._records_seen += 1
        rtype = rec.get("type")
        if rtype == "evaluation":
            self._add_evaluation(rec)
        elif rtype == "open":
            self._add_open(rec)
        elif rtype == "management_verdict":
            self._add_management(rec)
        elif rtype == "close":
            self._add_close(rec)
        elif rtype == "trade":
            self._add_trade(rec)

    def _add_evaluation(self, rec: dict) -> None:
        # The funnel half: the funnel's own per-record fold.
        _funnel.funnel_fold_record(
            self._funnel_by_playbook, self._funnel_state, rec)
        if rec.get("kind") == "trigger_event":
            return
        # The P2 splits the funnel does not make (live vs
        # analytical source, accepted vs rejected, submitted).
        name = str(rec.get("playbook") or "?")
        row = self._by_route.setdefault(name, _new_row())
        cls = source_class(rec)
        row[f"evaluated_{cls}"] += 1
        if rec.get("outcome") != "candidate_emitted":
            return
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
                self._isolation_violations.append({
                    "playbook": name,
                    "reason_code": dec.get("reason_code"),
                    "order_result": ores,
                    "source": rec.get("evaluation_source"),
                })

    def _add_open(self, rec: dict) -> None:
        # Filled: an `open` record is a position open on a
        # confirmed fill (see the module docstring).  A
        # duplicate open for an alert still outstanding is a
        # replayed record, not a second fill, and never
        # rewrites attribution; a fresh open after a close
        # is id reuse and clears close suppression.
        name = str(rec.get("playbook") or "?")
        alert_key = (str(rec["alert_id"])
                     if rec.get("alert_id") not in (None, "")
                     else None)
        if alert_key is not None and alert_key in self._opens_by_alert:
            return
        self._by_route.setdefault(name, _new_row())["filled"] += 1
        if alert_key is not None:
            self._opens_by_alert[alert_key] = rec
            self._seen_close_keys.discard(("alert", alert_key))
        ticket = rec.get("ticket")
        if isinstance(ticket, int) and not isinstance(ticket, bool):
            self._opens_by_ticket[ticket] = rec
            self._seen_close_keys.discard(("ticket", ticket))

    def _add_management(self, rec: dict) -> None:
        name = str(rec.get("playbook") or "?")
        row = self._by_route.setdefault(name, _new_row())
        row["management_verdicts"] += 1
        for flag in row["managed_by_verdict"]:
            if rec.get(flag) is True:
                row["managed_by_verdict"][flag] += 1
        if rec.get("ticket") is not None:
            self._managed_tickets.setdefault(name, set()).add(
                str(rec["ticket"]))

    def _close_one(self, *, name, reason, r_value,
                   alert_id, ticket) -> None:
        if name is None:
            self._unattributed["count"] += 1
            if alert_id is not None:
                self._unattributed["alert_ids"].append(str(alert_id))
            if ticket is not None:
                self._unattributed["tickets"].append(ticket)
            return
        row = self._by_route.setdefault(str(name), _new_row())
        row["closed"] += 1
        if reason:
            key = str(reason)
            row["closed_by_reason"][key] = \
                row["closed_by_reason"].get(key, 0) + 1
        if r_value is not None and not isinstance(r_value, bool):
            try:
                r_float = float(r_value)
            except (TypeError, ValueError):
                return
            if not math.isfinite(r_float):
                return  # corrupt R is ungraded, never averaged
            row["fully_graded"] += 1
            row["total_r"] += r_float
            if r_float > 0:
                row["wins"] += 1
            elif r_float < 0:
                row["losses"] += 1

    def _add_close(self, rec: dict) -> None:
        alert_id = rec.get("alert_id")
        ticket = rec.get("ticket")
        alert_key = (str(alert_id)
                     if alert_id not in (None, "") else None)
        ticket_key = (ticket if isinstance(ticket, int)
                      and not isinstance(ticket, bool) else None)
        # Suppress on EITHER identity: a duplicate close
        # carrying only the alert_id after one carrying the
        # ticket (or vice versa) is still the same outcome.
        keys = [k for k in (("ticket", ticket_key),
                            ("alert", alert_key)) if k[1] is not None]
        if any(k in self._seen_close_keys for k in keys):
            self._duplicates_suppressed += 1
            return
        self._seen_close_keys.update(keys)
        # Attribution is consumed: the open is closed, a
        # later open reusing the id starts a new trade.
        op = (self._opens_by_alert.pop(alert_key, None)
              if alert_key is not None else None)
        if ticket_key is not None:
            self._opens_by_ticket.pop(ticket_key, None)
        if op is not None and isinstance(op.get("ticket"), int) \
                and not isinstance(op.get("ticket"), bool):
            self._opens_by_ticket.pop(op["ticket"], None)
        self._close_one(
            name=(op.get("playbook") if op is not None else None),
            reason=rec.get("reason"),
            r_value=rec.get("r_net"),
            alert_id=alert_id, ticket=ticket)

    def _add_trade(self, rec: dict) -> None:
        trade_id = rec.get("trade_id")
        ticket = (trade_id if isinstance(trade_id, int)
                  and not isinstance(trade_id, bool) else None)
        if ticket is None and isinstance(trade_id, str) \
                and trade_id.strip().lstrip("-").isdigit():
            ticket = int(trade_id)
        key = (("ticket", ticket) if ticket is not None
               else ("trade", str(trade_id)))
        if key in self._seen_close_keys:
            self._duplicates_suppressed += 1
            return
        self._seen_close_keys.add(key)
        op = self._opens_by_ticket.pop(ticket, None) \
            if ticket is not None else None
        if op is not None and op.get("alert_id") not in (None, ""):
            self._opens_by_alert.pop(str(op["alert_id"]), None)
        self._close_one(
            name=(op.get("playbook") if op is not None else None),
            reason="broker_close",
            r_value=rec.get("r_multiple"),
            alert_id=None, ticket=ticket)

    def result(self) -> dict:
        """The ledger dict, exactly as :func:`build_ledger`
        returns it — a deep copy, so callers can never mutate
        the folded state."""
        by_route = self._by_route
        # The funnel half lands on the rows (assignment, as
        # build_ledger does — never +=, so result() is
        # idempotent no matter how often it is called).
        for name, frow in self._funnel_by_playbook.items():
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
        for name, tickets in self._managed_tickets.items():
            by_route[name]["managed"] = len(tickets)
        totals: dict[str, int | float] = {
            stage: 0 for stage in STAGES}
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
        if self._isolation_violations:
            gaps.append(
                f"{len(self._isolation_violations)} isolation "
                f"violation(s): analytical candidate(s) reached "
                f"the broker")
        return _plain_copy({
            "by_route": by_route,
            "not_called": [str(n) for n in self._names
                           if n not in self._funnel_by_playbook],
            "frame_mismatches":
                self._funnel_state.get("frame_mismatches", 0),
            "trigger_events":
                dict(self._funnel_state.get("trigger_events", {})),
            "unattributed_closes": self._unattributed,
            "close_duplicates_suppressed":
                self._duplicates_suppressed,
            "isolation_violations": self._isolation_violations,
            "filled_without_submission_in_window":
                filled_without_submission,
            "closed_without_fill_in_window": closed_without_fill,
            "reconciles": not gaps,
            "reconciliation_gaps": gaps,
            "totals": totals,
        })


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

    Implemented as one :class:`LedgerFold` over the records —
    the incremental fold IS this fold, so the two can never
    disagree.
    """
    fold = LedgerFold(registered_names=registered_names)
    if isinstance(records, (str, bytes, dict)):
        records = []
    for rec in records or []:
        fold.add_record(rec)
    return fold.result()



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
