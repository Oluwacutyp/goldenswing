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
import re
import unicodedata

from ..live.preflight import _canon, _redact, _respelled_keys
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


_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s"})


def _leet_canon(text: str) -> str:
    """Vocabulary identity incl. leet dress (jrnl8b: "cl0se" /
    "w4rmup_scan" hid a loss / isolation breach behind the
    homoglyph-only canon).  Compared only against known
    vocabularies, never used to rewrite a label."""
    return _canon(text).translate(_LEET) \
        .replace("l", "1").replace("i", "1")


def _leet_respelled_keys(rec: dict, known) -> bool:
    """A key whose leet-squashed spelling is a known field
    ("r_n3t" beside r_net) is a respelled twin."""
    known_sq = {re.sub(r"[^a-z0-9]", "", _leet_canon(k))
                for k in known}
    return any(isinstance(k, str)
               and str.__str__(k) not in known
               and re.sub(r"[^a-z0-9]", "",
                          _leet_canon(str.__str__(k)))
               in known_sq
               for k in rec)


def source_class(record: dict) -> str:
    """``live`` / ``analytical`` / ``unknown`` for one
    evaluation record.  Missing source is "unknown" — never
    guessed, never defaulted to live."""
    if not isinstance(record, dict):
        return "unknown"
    src = record.get("evaluation_source")
    if src is None:
        src = record.get("source")
    if not isinstance(src, str):
        return "unknown"
    if src in LIVE_DECISION_SOURCES:
        return "live"
    if src in ANALYTICAL_SOURCES:
        return "analytical"
    # A respelled analytical source ("Warmup_Scan") that
    # reached the broker hid the isolation violation behind
    # "unknown" (jrnl7b): analytical respellings classify
    # analytical; a respelled LIVE source stays unknown,
    # never minted live.
    canon = _leet_canon(src).strip().replace("-", "_") \
        .replace(" ", "_")
    if canon in {_leet_canon(s) for s in ANALYTICAL_SOURCES}:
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


_FORMAT_CHARS = "\u200b\u200c\u200d\ufeff\u00ad\u2060\ufe0f"


def _integral_dress(value):
    """Exact integral identity in Decimal/Fraction/numpy dress
    (jrnl9b: a Decimal/numpy ticket orphaned its close as
    unattributed while the route reconciled clean).  Economics
    in such dress stay ungraded; identity is exact or absent."""
    if isinstance(value, bool):
        return None
    module = type(value).__module__
    if module in ("decimal", "fractions", "numpy"):
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            return None
        try:
            if value != number or abs(number) > 10 ** 18:
                return None
        except Exception:  # noqa: BLE001 - evil dress
            return None
        return number
    return None


def _identity(value):
    """An alert/ticket identity: non-empty str or exact int,
    normalized to str.  Bool/float/list identities collided
    with real ones under str() ("True", "1.0")."""
    if isinstance(value, str) and value:
        # " a1<zw>" / "A1" / homoglyph / "+001" is the same
        # alert respelled, not a second identity that orphans
        # the close (jrnl7b/8b; summary canon_id agrees).
        text = unicodedata.normalize("NFKC", str.__str__(value))
        text = "".join(ch for ch in text
                       if ch not in _FORMAT_CHARS)
        match = re.fullmatch(
            r"\+?\s*([0-9]{1,19})(?:\.0*)?",
            text.strip())
        if match:
            return str(int(match.group(1)))
        text = "".join(_canon(text).split())
        return text or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(int.__int__(value))
    if isinstance(value, float) and math.isfinite(value) \
            and float.__float__(value).is_integer() \
            and abs(value) <= 10 ** 18:
        return str(int(float.__float__(value)))
    dress = _integral_dress(value)
    return str(dress) if dress is not None else None


def _ticket(value):
    """A broker ticket identity: positive exact int, or its
    digit-string respelling ("1" closed ticket 1 unattributed
    and hid the loss from the route, jrnl7b).  ASCII digits
    only: \\d also matches Arabic-Indic digits, and "١٢٣"
    aliased ticket 123 (battery51) — a respelled junk id is
    unattributed, never another trade's close."""
    if isinstance(value, int) and not isinstance(value, bool) \
            and value > 0:
        return int.__int__(value)
    if isinstance(value, float) and math.isfinite(value) \
            and float.__float__(value).is_integer() \
            and 0 < value <= 10 ** 18:
        return int(float.__float__(value))
    if isinstance(value, str):
        # "+9" / fullwidth / "9.0" / "9<zw>" / "+ 9" / "9."
        # are ticket 9 respelled (jrnl9b format-char dress
        # orphaned the loss as unattributed).
        text = unicodedata.normalize(
            "NFKC", str.__str__(value)).strip()
        text = "".join(ch for ch in text
                       if ch not in _FORMAT_CHARS)
        match = re.fullmatch(
            r"\+?\s*([0-9]{1,19})(?:\.0*)?", text)
        if match:
            number = int(match.group(1))
            return number if number > 0 else None
    dress = _integral_dress(value)
    return dress if dress is not None and dress > 0 else None


def _count(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        if isinstance(value, float) and math.isfinite(value) \
                and value.is_integer() and value >= 0:
            return min(int(value), 10 ** 12)
        return 0
    return min(max(0, value), 10 ** 12)


def _label(value, cap=128) -> str:
    if not isinstance(value, str) or not value.strip():
        return "?"
    text = "".join(ch if ch.isprintable() else " "
                   for ch in str.__str__(value))
    return _redact_label(" ".join(text.split()))[:cap] or "?"


_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(api[ _-]?key|access[ _-]?token|bot[ _-]?token|"
    r"auth[ _-]?token|token|secret|password|passwd|cookie|"
    r"session(?:[ _-]?id)?|chat[ _-]?id|account[ _-]?id|"
    r"owner[ _-]?id|mirror[ _-]?id|dG9rZW4=|c2VjcmV0|"
    r"cGFzc3dvcmQ=)\s+\S+")


def _redact_label(text: str) -> str:
    # Percent-encoded separator dress ("token%20X", jrnl9b)
    # is a space to every downstream decoder; scan it as one.
    text = re.sub(r"%(?:20|09|0a|0d)", " ", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"%(?:3d|3a)", "=", text, flags=re.IGNORECASE)
    return _SECRET_SPACE_RE.sub(r"\1=<redacted>", _redact(text))


def _plain_snapshot(value, depth=0):
    """Stored-items snapshot: a dict subclass whose get lies
    (stored open, get claims close +5R) folds as stored;
    str/int/float subclasses read as their stored value."""
    if isinstance(value, dict):
        if depth > 4:
            return {}
        return {(str.__str__(k) if isinstance(k, str) else k):
                _plain_snapshot(v, depth + 1)
                for k, v in dict.items(value)}
    if isinstance(value, (list, tuple)):
        return [_plain_snapshot(v, depth + 1)
                for v in list(value)[:1000]] if depth <= 4 else []
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    return value


_KNOWN_FIELDS = (
    "type", "playbook", "alert_id", "ticket", "trade_id",
    "r_net", "r_multiple", "pnl_money", "pnl", "profit",
    "reason", "outcome", "kind",
    "evaluation_source", "source", "decision", "reason_code",
    "stall", "validity_expired", "structure_break", "preserve")
_KNOWN_TYPES = ("evaluation", "open", "management_verdict",
                "close", "trade")


def _fingerprint(rec: dict):
    """Exact-record identity for identityless records: a
    byte-identical re-emit is a replay, not a second trade."""
    try:
        return repr(sorted(
            (str(k), repr(v)) for k, v in rec.items()))
    except (Exception, SystemExit):  # noqa: BLE001
        return None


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
        names: list[str] = []
        if isinstance(registered_names, (list, tuple, set)):
            for name in registered_names:
                if isinstance(name, str) and name \
                        and name not in names:
                    names.append(name)
        self._names = tuple(names) or ALL_ROUTES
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
        self._seen_identityless: set = set()
        self._seen_management: set = set()
        self._corrupt_records = 0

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
            self._corrupt_records += 1
            return
        self._records_seen += 1
        rec = _plain_snapshot(rec)
        if _respelled_keys(rec, _KNOWN_FIELDS) \
                or _leet_respelled_keys(rec, _KNOWN_FIELDS):
            # A respelled twin field ("r_n\u0435t"=-5 beside
            # r_net=+2) is a second read of the row: corrupt,
            # named in reconciliation, never graded on the
            # exact spelling alone (jrnl7b).
            self._corrupt_records += 1
            return
        rtype = rec.get("type")
        if isinstance(rtype, str) and rtype not in _KNOWN_TYPES \
                and _leet_canon(rtype).strip().replace("-", "_") \
                .replace(" ", "_") in {
                    _leet_canon(t) for t in _KNOWN_TYPES}:
            # Respelled type ("Close") hid the loss entirely
            # behind reconciles=yes (jrnl7b).
            self._corrupt_records += 1
            return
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
        # Corrupt decision shapes crashed the funnel fold
        # (decision=[...], reason_code=[...] as a dict key).
        # Fold a sanitized copy: unreadable codes read as
        # absent/unresolved, never as a crash or a verdict.
        decision = rec.get("decision")
        if decision is not None and not isinstance(decision, dict):
            rec = {**rec, "decision": None}
        elif isinstance(decision, dict) and any(
                decision.get(f) is not None
                and not isinstance(decision.get(f), str)
                for f in ("result", "order_result",
                          "reason_code")):
            clean = dict(decision)
            for field in ("result", "order_result",
                          "reason_code"):
                if clean.get(field) is not None \
                        and not isinstance(clean.get(field), str):
                    clean[field] = None
            rec = {**rec, "decision": clean}
        if rec.get("reason_code") is not None \
                and not isinstance(rec.get("reason_code"), str):
            rec = {**rec, "reason_code": None}
        # The funnel half: the funnel's own per-record fold.
        _funnel.funnel_fold_record(
            self._funnel_by_playbook, self._funnel_state, rec)
        if rec.get("kind") == "trigger_event":
            return
        # The P2 splits the funnel does not make (live vs
        # analytical source, accepted vs rejected, submitted).
        name = _label(rec.get("playbook"))
        row = self._by_route.setdefault(name, _new_row())
        cls = source_class(rec)
        row[f"evaluated_{cls}"] += 1
        if rec.get("outcome") != "candidate_emitted":
            outcome = rec.get("outcome")
            if isinstance(outcome, str) \
                    and _leet_canon(outcome).strip() \
                    .replace("-", "_").replace(" ", "_") \
                    == _leet_canon("candidate_emitted"):
                self._corrupt_records += 1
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
        name = _label(rec.get("playbook"))
        alert_key = _identity(rec.get("alert_id"))
        ticket = _ticket(rec.get("ticket"))
        # Duplicate on EITHER identity is a replayed open,
        # not a second fill: a second open on an outstanding
        # ticket overwrote attribution and let one ticket
        # close twice.
        if alert_key is not None \
                and alert_key in self._opens_by_alert:
            return
        if ticket is not None and ticket in self._opens_by_ticket:
            return
        if alert_key is None and ticket is None:
            fp = _fingerprint(rec)
            if fp is not None:
                if fp in self._seen_identityless:
                    return
                self._seen_identityless.add(fp)
        self._by_route.setdefault(name, _new_row())["filled"] += 1
        # Copy: caller mutating the record after folding
        # rewrote attribution ("evil" playbook).
        stored = dict(rec)
        if alert_key is not None:
            self._opens_by_alert[alert_key] = stored
            self._seen_close_keys.discard(("alert", alert_key))
        if ticket is not None:
            self._opens_by_ticket[ticket] = stored
            self._seen_close_keys.discard(("ticket", ticket))

    def _add_management(self, rec: dict) -> None:
        # Re-emit identity is the verdict's known fields: a
        # junk note respelling is not a second verdict.
        fp = _fingerprint({
            k: rec.get(k) for k in (
                "ticket", "alert_id", "playbook", "ts",
                "timestamp", "reason", "verdict", "stall",
                "validity_expired", "structure_break",
                "preserve") if k in rec}) or _fingerprint(rec)
        if fp is not None:
            if fp in self._seen_management:
                return
            self._seen_management.add(fp)
        # A verdict on a known open ticket belongs to that
        # open's playbook — a forged playbook name on the
        # verdict cannot mint managed history for another route.
        ticket = _ticket(rec.get("ticket"))
        opened = self._opens_by_ticket.get(ticket) \
            if ticket is not None else None
        name = _label(opened.get("playbook")) \
            if opened is not None else _label(rec.get("playbook"))
        row = self._by_route.setdefault(name, _new_row())
        row["management_verdicts"] += 1
        for flag in row["managed_by_verdict"]:
            if rec.get(flag) is True:
                row["managed_by_verdict"][flag] += 1
        managed_id = _identity(rec.get("ticket"))
        if managed_id is not None:
            self._managed_tickets.setdefault(name, set()).add(
                managed_id)

    def _graded_r(self, rec: dict, primary: str):
        """The R to grade, or None ungraded.  Present-but-junk
        R (Decimal/str/bool/NaN/inf dress, jrnl9b) and
        economics twins contradicting it (r_multiple / pnl
        sign split) are corrupt named in reconciliation —
        never a clean reconciles=yes over an ungraded or
        sign-split close.  Absent R stays honestly ungraded."""
        def _exact(value):
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)):
                return None
            try:
                number = float.__float__(value) \
                    if isinstance(value, float) \
                    else float(int.__int__(value))
            except OverflowError:
                return None
            return number if math.isfinite(number) else None

        r_value = rec.get(primary)
        twins = [k for k in ("r_net", "r_multiple")
                 if k != primary and rec.get(k) is not None]
        pnl_keys = [k for k in ("pnl_money", "pnl", "profit")
                    if rec.get(k) is not None]
        if r_value is None:
            if twins or pnl_keys:
                self._corrupt_records += 1
            return None
        r_float = _exact(r_value)
        if r_float is None or abs(r_float) > 1000.0:
            self._corrupt_records += 1
            return None
        for key in twins:
            twin = _exact(rec.get(key))
            if twin is None or abs(twin - r_float) > 0.011:
                self._corrupt_records += 1
                return None
        pnl_signs = set()
        for key in pnl_keys:
            pnl = _exact(rec.get(key))
            if pnl is None:
                self._corrupt_records += 1
                return None
            if abs(pnl) >= 0.005:
                pnl_signs.add(pnl > 0)
            if abs(pnl) >= 0.005 and abs(r_float) >= 0.005 \
                    and (pnl > 0) != (r_float > 0):
                self._corrupt_records += 1
                return None
        if len(pnl_signs) > 1:
            self._corrupt_records += 1
            return None
        return r_float

    def _close_one(self, *, name, reason, r_value,
                   alert_id, ticket) -> None:
        if name is None:
            self._unattributed["count"] += 1
            if _identity(alert_id) is not None:
                self._unattributed["alert_ids"].append(
                    _identity(alert_id))
            if _ticket(ticket) is not None:
                self._unattributed["tickets"].append(ticket)
            return
        row = self._by_route.setdefault(_label(name), _new_row())
        row["closed"] += 1
        if reason:
            key = str(reason)
            row["closed_by_reason"][key] = \
                row["closed_by_reason"].get(key, 0) + 1
        if isinstance(r_value, (int, float)) \
                and not isinstance(r_value, bool):
            try:
                r_float = float(r_value)
            except (TypeError, ValueError, OverflowError):
                return
            # String R coerced, huge-int R crashed, 1e308 R
            # summed total_r to inf: corrupt R is ungraded.
            if not math.isfinite(r_float) or abs(r_float) > 1000.0:
                return
            row["fully_graded"] += 1
            row["total_r"] += r_float
            # Sub-cent R rounds to 0.00R: not a win/loss.
            if r_float >= 0.005:
                row["wins"] += 1
            elif r_float <= -0.005:
                row["losses"] += 1

    def _add_close(self, rec: dict) -> None:
        alert_id = rec.get("alert_id")
        ticket = rec.get("ticket")
        alert_key = _identity(alert_id)
        ticket_key = _ticket(ticket)
        # Suppress on EITHER identity: a duplicate close
        # carrying only the alert_id after one carrying the
        # ticket (or vice versa) is still the same outcome.
        if alert_key is None and ticket_key is None:
            fp = _fingerprint(rec)
            if fp is not None:
                if fp in self._seen_identityless:
                    self._duplicates_suppressed += 1
                    return
                self._seen_identityless.add(fp)
        keys = [k for k in (("ticket", ticket_key),
                            ("alert", alert_key)) if k[1] is not None]
        if any(k in self._seen_close_keys for k in keys):
            self._duplicates_suppressed += 1
            return
        self._seen_close_keys.update(keys)
        # Attribution is consumed: the open is closed, a
        # later open reusing the id starts a new trade.
        # Exec5: ticket-only close was unattributed and did
        # not consume the alert identity — same trade closed
        # again by alert_id (double count).
        op = (self._opens_by_alert.pop(alert_key, None)
              if alert_key is not None else None)
        if op is None and ticket_key is not None:
            op = self._opens_by_ticket.pop(ticket_key, None)
        elif ticket_key is not None:
            self._opens_by_ticket.pop(ticket_key, None)
        if op is not None:
            _oa = _identity(op.get("alert_id"))
            _ot = _ticket(op.get("ticket"))
            if _oa is not None:
                self._opens_by_alert.pop(_oa, None)
                self._seen_close_keys.add(("alert", _oa))
            if _ot is not None:
                self._opens_by_ticket.pop(_ot, None)
                self._seen_close_keys.add(("ticket", _ot))
        self._close_one(
            name=(op.get("playbook") if op is not None else None),
            reason=rec.get("reason"),
            r_value=self._graded_r(rec, "r_net"),
            alert_id=alert_id, ticket=ticket)

    def _add_trade(self, rec: dict) -> None:
        trade_id = rec.get("trade_id")
        ticket = _ticket(trade_id)
        if ticket is None and isinstance(trade_id, str) \
                and trade_id.isascii() \
                and trade_id.strip().isdigit() \
                and len(trade_id.strip()) <= 19:
            ticket = _ticket(int(trade_id.strip()))
        # Identityless trades (None/bool/list id) are each
        # unattributed closes — keying them ("trade","None")
        # suppressed every one after the first as a duplicate.
        if ticket is not None:
            key = ("ticket", ticket)
        elif isinstance(trade_id, str) and trade_id:
            key = ("trade", trade_id)
        else:
            key = None
        if key is not None and key in self._seen_close_keys:
            self._duplicates_suppressed += 1
            return
        if key is not None:
            self._seen_close_keys.add(key)
        op = self._opens_by_ticket.pop(ticket, None) \
            if ticket is not None else None
        if op is not None and _identity(op.get("alert_id")):
            self._opens_by_alert.pop(
                _identity(op["alert_id"]), None)
        self._close_one(
            name=(op.get("playbook") if op is not None else None),
            reason="broker_close",
            r_value=self._graded_r(rec, "r_multiple"),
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
        if self._corrupt_records:
            gaps.append(
                f"{self._corrupt_records} corrupt/respelled "
                f"record(s) refused — totals are partial, "
                f"never a clean reconciliation")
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
            "corrupt_records": self._corrupt_records,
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
    if isinstance(records, (str, bytes, dict)) \
            or records is None \
            or not hasattr(records, "__iter__"):
        records = []
    if isinstance(records, list):
        # Stored members win (jrnl9b): a list subclass whose
        # __iter__ claims a +2R win over a stored -2R loss
        # reconciled clean.  Same object listed twice is an
        # alias, not a second evaluation sample.
        stored = list.__getitem__(records, slice(None))
        seen_obj = set()
        for rec in stored:
            if isinstance(rec, dict):
                if id(rec) in seen_obj:
                    continue
                seen_obj.add(id(rec))
            fold.add_record(rec)
        return fold.result()
    if isinstance(records, tuple):
        stored = list(tuple.__getitem__(records, slice(None)))
        seen_obj = set()
        for rec in stored:
            if isinstance(rec, dict):
                if id(rec) in seen_obj:
                    continue
                seen_obj.add(id(rec))
            fold.add_record(rec)
        return fold.result()
    try:
        for rec in records:
            fold.add_record(rec)
    except (Exception, SystemExit):  # noqa: BLE001
        # Torn/forged stream (jrnl9b): corrupt named, totals
        # partial — never a crash, never an empty clean book.
        # KeyboardInterrupt propagates.
        fold._corrupt_records += 1
    return fold.result()



def _bounded_r(value) -> float:
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return 0.0
    try:
        number = float(value)
    except OverflowError:
        return 0.0
    return number if math.isfinite(number) \
        and abs(number) <= 1e6 else 0.0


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
    if not isinstance(ledger, dict):
        ledger = {}
    # Stored items win: an evil ledger whose get claims
    # reconciles=True over stored gaps wore the green verdict.
    ledger = _plain_snapshot(ledger)
    totals_in = ledger.get("totals")
    totals_in = totals_in if isinstance(totals_in, dict) else {}
    totals = {k: _count(totals_in.get(k)) for k in
              ("evaluated", "evaluated_live",
               "evaluated_analytical", "candidate",
               "candidates_live", "candidates_analytical",
               "accepted", "rejected", "submitted", "filled",
               "managed", "closed", "fully_graded")}
    total_r = totals_in.get("total_r")
    try:
        _tr = float(total_r) if isinstance(
            total_r, (int, float)) \
            and not isinstance(total_r, bool) else None
    except (OverflowError, ValueError):
        _tr = None  # Exec5: 10**400 raised in render
    totals["total_r"] = (_tr if _tr is not None
                         and math.isfinite(_tr)
                         and abs(_tr) <= 1e6 else 0.0)
    by_route = ledger.get("by_route")
    by_route = by_route if isinstance(by_route, dict) else {}
    not_called_in = ledger.get("not_called")
    # Caps name their cut (jrnl9b): a silently truncated
    # not-called/gap/ticket list hid late dissent and lied
    # about its own count.
    not_called_total = len(not_called_in) \
        if isinstance(not_called_in, (list, tuple)) else 0
    not_called = ([_label(n) for n in not_called_in[:200]]
                  if isinstance(not_called_in,
                                (list, tuple)) else [])
    unatt_in = ledger.get("unattributed_closes")
    unatt = unatt_in if isinstance(unatt_in, dict) else {}
    _tickets_in = unatt.get("tickets")
    tickets_total = len(_tickets_in) \
        if isinstance(_tickets_in, list) else 0
    unatt = {"count": _count(unatt.get("count")),
             "tickets": [t for t in _tickets_in[:20]
                         if _ticket(t) is not None]
             if isinstance(_tickets_in, list) else []}
    violations_in = ledger.get("isolation_violations")
    violations = ([v for v in violations_in
                   if isinstance(v, dict)]
                  if isinstance(violations_in, list) else [])
    violations_total = len(violations)
    violations = violations[:50]
    gaps_in = ledger.get("reconciliation_gaps")
    gaps_total = len(gaps_in) if isinstance(gaps_in, list) else 0
    gaps = ([_label(g, 256) for g in gaps_in[:50]]
            if isinstance(gaps_in, list) else [])
    ledger = {**ledger, "by_route": by_route,
              "not_called": not_called,
              "unattributed_closes": unatt,
              "isolation_violations": violations,
              "reconciliation_gaps": gaps,
              "close_duplicates_suppressed": _count(
                  ledger.get("close_duplicates_suppressed")),
              "filled_without_submission_in_window": _count(
                  ledger.get(
                      "filled_without_submission_in_window")),
              "closed_without_fill_in_window": _count(
                  ledger.get("closed_without_fill_in_window")),
              "frame_mismatches": _count(
                  ledger.get("frame_mismatches")),
              "corrupt_records": _count(
                  ledger.get("corrupt_records")),
              "reconciles": ledger.get("reconciles") is True
              and not gaps
              and not _count(ledger.get("corrupt_records"))}
    _route_labels = [_canon(str(k)) for k, v in by_route.items()
                     if isinstance(v, dict)]
    _row_sums = {stage: sum(
        _count(v.get(stage)) for v in by_route.values()
        if isinstance(v, dict)) for stage in STAGES}
    def _row_bad(v) -> bool:
        if not isinstance(v, dict):
            return False
        c = {stage: _count(v.get(stage)) for stage in STAGES}
        graded = c["fully_graded"]
        wins, losses = _count(v.get("wins")), _count(
            v.get("losses"))
        total_r = _bounded_r(v.get("total_r"))
        return bool(
            c["candidate"] > c["evaluated"]
            or c["accepted"] > c["candidate"]
            or c["rejected"] > c["candidate"]
            or c["submitted"] > c["accepted"]
            or graded > c["closed"]
            or _count(v.get("evaluated_live"))
            + _count(v.get("evaluated_analytical"))
            > c["evaluated"]
            or abs(total_r) > 1000.0 * graded
            or wins + losses > graded
            # Each win is >= 0.005R, each loss <= -0.005R:
            # a sub-cent total cannot be an all-win book.
            or (graded and wins == graded
                and total_r < 0.005 * graded)
            or (graded and losses == graded
                and total_r > -0.005 * graded))

    inconsistent = (
        # Forged +999R over zero graded trades, duplicate
        # respelled routes, and totals disagreeing with the
        # route rows are withheld, never reconciled (jrnl7b).
        # Stage geometry too (jrnl8b: 999 accepted of 1
        # candidate rendered reconciles=yes).
        any(_row_bad(v) for v in by_route.values())
        or totals["accepted"] > totals["candidate"]
        or totals["rejected"] > totals["candidate"]
        or len(_route_labels) != len(set(_route_labels))
        or abs(totals["total_r"]) > 1000.0 * totals["fully_graded"]
        or (bool(by_route) and any(
            _row_sums[stage] != totals[stage]
            for stage in STAGES))
        or totals["evaluated_live"] + totals["evaluated_analytical"]
        > totals["evaluated"]
        or totals["candidates_live"]
        + totals["candidates_analytical"] > totals["candidate"]
        or totals["candidate"] > totals["evaluated"]
        or totals["fully_graded"] > totals["closed"]
        or totals["submitted"] > totals["accepted"])
    def _r_text(value: float) -> str:
        # Sub-cent R carries no sign (jrnl9b: "-0.00R").
        return "0.00R" if abs(value) < 0.005 \
            else f"{value:+.2f}R"

    if inconsistent:
        lines = [("lifecycle ledger (audit P2): totals "
                  "inconsistent — withheld, never rendered as "
                  "measured (source/graded counts exceed their "
                  "parent totals)")]
    else:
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
             f"({_r_text(totals['total_r'])})"),
        ]
    _routes_shown = 0
    _routes_omitted = 0
    for name, row in ledger["by_route"].items():
        if not isinstance(row, dict):
            continue
        row = {**{stage: _count(row.get(stage))
                   for stage in STAGES},
               "evaluated_live": _count(row.get("evaluated_live")),
               "evaluated_analytical": _count(
                   row.get("evaluated_analytical")),
               "total_r": _bounded_r(row.get("total_r")),
               "refusals_by_code": {
                   _label(k): _count(v) for k, v in
                   row["refusals_by_code"].items()}
               if isinstance(row.get("refusals_by_code"), dict)
               else {}}
        if not any(row[stage] for stage in STAGES):
            continue
        if _routes_shown >= 200:
            _routes_omitted += 1
            continue
        _routes_shown += 1
        top_refusal = ""
        if row["refusals_by_code"]:
            code, n = min(row["refusals_by_code"].items(),
                          key=lambda kv: (-kv[1], kv[0]))
            top_refusal = f" · top refusal {code} ×{n}"
        lines.append(
            f"  {_label(name)}: evaluated {row['evaluated']} "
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
            f"({_r_text(row['total_r'])})")
    if _routes_omitted:
        lines.append(
            f"  … and {_routes_omitted} more active route(s) "
            f"not shown (render cap, totals above include them)")
    if ledger["not_called"]:
        _more = not_called_total - len(ledger["not_called"])
        lines.append(
            f"  never called in this window "
            f"({not_called_total}): "
            f"{', '.join(ledger['not_called'])}"
            + (f", … and {_more} more" if _more > 0 else ""))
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
            f"(tickets: {unatt['tickets']}"
            + (f", … and {tickets_total - 20} more"
               if tickets_total > 20 else "") + ")")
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
            f"  ISOLATION VIOLATION: {_label(viol.get('playbook'))} — "
            f"analytical ({_label(viol.get('source'))}) candidate reached "
            f"the broker ({_label(viol.get('order_result'))}) — warmup/replay "
            f"candidates must never be submitted")
    if violations_total > len(ledger["isolation_violations"]):
        lines.append(
            f"  … and {violations_total - len(ledger['isolation_violations'])} "
            f"more isolation violation(s) not shown")
    if ledger["frame_mismatches"]:
        lines.append(
            f"  frame mismatches: {ledger['frame_mismatches']} "
            f"evaluation(s) fed the wrong timeframe's bars")
    if ledger["corrupt_records"]:
        lines.append(
            f"  corrupt/respelled records refused: "
            f"{ledger['corrupt_records']} — totals partial")
    if ledger["reconciles"] and not inconsistent:
        lines.append("  reconciles: yes — every route's evaluated "
                     "== sum(outcomes) and candidate == "
                     "sum(terminal), submitted <= accepted, no "
                     "isolation violations")
    else:
        for gap in ledger["reconciliation_gaps"]:
            lines.append(f"  RECONCILIATION GAP: {gap}")
        if gaps_total > len(ledger["reconciliation_gaps"]):
            lines.append(
                f"  RECONCILIATION GAP: … and "
                f"{gaps_total - len(ledger['reconciliation_gaps'])} "
                f"more gap(s) not shown")
    return lines


def lifecycle_report(records: list[dict],
                     registered_names=()) -> dict:
    """Build the ledger and render it in one call."""
    ledger = build_ledger(records,
                          registered_names=registered_names)
    return {"ledger": ledger, "lines": render_lines(ledger)}
