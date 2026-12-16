"""Completion-05 — the unified self-audit (owner completion
program, item 05; S3/S4 completed).

S3 reconciles shadow judgments and theses against forward
prices, and flags material bars nobody evaluated.  S4 grades
the judgment core against the gate stack on paired history.
What neither did was audit the DESK as a whole, every cycle,
in the five shapes a trading operation actually loses money
in:

- MISSED OPPORTUNITIES — setups that were detected or armed
  and never became attempts, each with the reason it died;
- WRONG JUDGMENTS — core takes that lost and abstentions that
  would have won, graded on the S4 pairing (clean set: the
  completion-04 degenerate-R exclusions apply unchanged);
- WEAK SETUPS — attempts the gates executed on a thin
  evidence vector, naming the evidence groups that never
  voted;
- PREMATURE EXITS — closed positions whose own target was
  reached only after the exit, inside the measurement
  window;
- EXECUTION FAILURES — attempts refused at the execution
  boundary, fills that differ materially from intent, and
  candidate decisions that never reached a terminal bucket.

This module is the pure core: one cycle is a function of
(journal records since the watermark, the standing state,
the bars the engine already stores, the cycle clock).  The
runner owns the cadence (it rides the S3 H1 cycle), the
state file and the journal append.  Shadow posture
throughout, exactly like S3/S4: the audit MEASURES the desk,
it never steers it.  Findings feed back as journaled
evidence (per-route rates the judgment records can cite);
no parameter changes, no auto-demotion — promotion and
demotion stay the owner's decisions, like graduation.

Honesty mechanics (the category contract):

- every category distinguishes "none found" (measured, zero)
  from "could not measure": a category whose data is missing
  reports ``state == "unmeasurable"`` with the count of
  unmeasurable ITEMS beside the found count — never a silent
  zero dressed as a clean bill;
- a corrupt journal region (a complete line that does not
  parse, mid-window) degrades EVERY category of that cycle
  to unmeasurable: counts are withheld rather than guessed,
  the watermark still advances (one damaged region degrades
  exactly one cycle), and the damage is counted standing.
  A torn FINAL line (crash mid-append, no trailing newline)
  is held for the next read — the S4 precedent — and is not
  damage;
- the cycle is idempotent over the same journal window:
  the byte watermark plus carried pending state mean a
  re-run over the same bytes finds nothing new to count.
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from .funnel import (
    CATEGORY_EXECUTION,
    ORDERED_RESULTS,
    TERMINAL_ORDER_REFUSALS,
    category_for_code,
    decision_bucket,
)
from .judgment_validation import GATE_EXECUTED, build_pairs, gate_class

#: The five audit categories, in report order.
CATEGORIES = ("missed_opportunities", "wrong_judgments",
              "weak_setups", "premature_exits",
              "execution_failures")

#: Worst offenders itemized per category per cycle.
ITEM_LIMIT = 5

#: A candidate whose weighed evidence engaged at most this
#: many of the known correlation groups (score channel
#: included) was judged on a thin vector.
WEAK_MAX_GROUPS = 2

#: The measured reads the code rung's verdict counts
#: (execution/judgment.py DecisionStructure.reads) — the
#: evidence vector a new judgment record carries.  (Rebuild
#: 2026-11-28: the "asymmetry" read was dropped as a vote —
#: no score threshold exists in any organ, so the score rides
#: the record as evidence, never a read — and is gone from
#: this set; a new record that carried it would be stale.)
KNOWN_READS = frozenset({"displacement", "acceptance",
                         "follow_through", "htf_bias"})

#: The retired formula core's correlation groups — the
#: evidence vector a PRE-REWORK journal record carries
#: (evidence_balance groups_for/against + the score
#: channel).  Read only as a legacy fallback so old
#: journals still audit; no live record carries them.
LEGACY_KNOWN_GROUPS = frozenset({
    "htf_structure", "asymmetry_score", "journey_geometry",
    "zone_context", "funding_events", "forecast_ensemble"})

#: Post-exit measurement window (hours): how long after an
#: exit the audit watches for the position's own target —
#: the S3/S4 outer horizon, the setup's own horizon class.
PREMATURE_WINDOW_H = 4

#: A fill whose adverse slippage eats more than this fraction
#: of the trade's own stop distance differs materially from
#: intent (the friction audit's shape, as a finding).
SLIPPAGE_STOP_FRAC = 0.25

#: Carried-state bounds (the S3 pattern: overflow is dropped
#: AND counted, never silent).
PENDING_SHADOW_CAP = 500
PENDING_OPEN_CAP = 500
PENDING_EXIT_CAP = 200

#: A shadow judgment whose reconciliation never lands within
#: this many hours is unmeasurable, not pending forever.
JUDGMENT_MAX_AGE_H = 48
#: An open record whose close never lands within this many
#: hours stops being carried.
OPEN_MAX_AGE_H = 24 * 7


# ------------------------------------------------------------ state
def new_state() -> dict:
    """The standing self-audit state (rides inside the S3
    audit state file, under its own key)."""
    return {
        "journal_offset": 0,
        "cycles": 0,
        "damaged_cycles": 0,
        "pending_shadows": [],
        "pending_opens": {},
        "pending_exits": [],
        "totals": {cat: {"found": 0, "unmeasurable": 0}
                   for cat in CATEGORIES},
        "wrong_judgments_excluded_degenerate_r": 0,
        "dropped": {"shadows": 0, "opens": 0, "exits": 0},
        "routes": {},
        "last_cycle": None,
    }


def _route_slot(state: dict, playbook: str) -> dict:
    if type(state.get("routes")) is not dict:
        state["routes"] = {}
    slot = state["routes"].setdefault(playbook, {
        "takes": 0, "take_losses": 0, "abstains": 0,
        "abstain_wins": 0, "attempts": 0, "weak": 0})
    if type(slot) is not dict:
        slot = state["routes"][playbook] = {
            "takes": 0, "take_losses": 0, "abstains": 0,
            "abstain_wins": 0, "attempts": 0, "weak": 0}
    for key in ("takes", "take_losses", "abstains",
                "abstain_wins", "attempts", "weak"):
        if _count(slot.get(key)) is None:
            slot[key] = 0
    return slot


def _count(value):
    return value if type(value) is int and 0 <= value <= 10 ** 12 \
        else None


def _exact_str(value, allowed=None) -> bool:
    return type(value) is str and bool(value.strip()) and (
        allowed is None or value in allowed)


_SECRET_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|api[-_ ]?key|"
    r"authorization|auth|credential|cookie|jwt)\b\s*[:=]\s*\S+"
    r"|\bBearer\s+\S+")


def _clean(value) -> str:
    text = _SECRET_RE.sub("[redacted]", str(value))
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    return " ".join(text.split())[:200]


def _norm_key(key) -> str:
    text = unicodedata.normalize("NFKC", str(key)).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def _exact_dict(value) -> bool:
    if type(value) is not dict:
        return False
    seen = set()
    for key in value:
        if type(key) is not str or _norm_key(key) in seen:
            return False
        seen.add(_norm_key(key))
    return True


def _materialize(value):
    if value is None or type(value) in (str, bytes, dict):
        return [], 1
    try:
        rows = list(value)
    except Exception:  # noqa: BLE001 - junk evidence
        return [], 1
    exact = [r for r in rows if _exact_dict(r)]
    return exact, len(rows) - len(exact)


def _direction(value):
    return value if type(value) is int and value in (1, -1) else None


def _id_key(value):
    """Carried-join key: exact str as-is, exact int namespaced,
    None/blank/bool never join (every None once joined)."""
    if type(value) is str and value.strip():
        return value
    if type(value) is int:
        return f"int:{value}"
    return None


def route_feedback(state: dict) -> dict:
    """Per-route rates from the standing counters — exact-int
    counts only, and a rate past 1.0 (losses > takes) is
    corrupt state, skipped rather than reported as 500%."""
    out: dict[str, Any] = {}
    routes = state.get("routes") if type(state) is dict else None
    if type(routes) is not dict:
        return out
    for playbook, slot in sorted(routes.items(), key=lambda kv: str(kv[0])):
        if not _exact_str(playbook) or not _exact_dict(slot):
            continue
        counts = {k: _count(slot.get(k, 0)) for k in (
            "takes", "take_losses", "abstains", "abstain_wins",
            "attempts", "weak")}
        if any(v is None for v in counts.values()):
            continue
        if counts["take_losses"] > counts["takes"] \
                or counts["abstain_wins"] > counts["abstains"] \
                or counts["weak"] > counts["attempts"]:
            continue
        takes, abstains, attempts = (counts["takes"],
                                     counts["abstains"],
                                     counts["attempts"])
        if not (takes or abstains or attempts):
            continue
        out[_clean(playbook)] = {
            "wrong_take_rate": (round(
                counts["take_losses"] / takes, 4) if takes else None),
            "wrong_abstain_rate": (round(
                counts["abstain_wins"] / abstains, 4)
                if abstains else None),
            "weak_setup_rate": (round(
                counts["weak"] / attempts, 4) if attempts else None),
            "takes": takes, "abstains": abstains,
            "attempts": attempts,
        }
    return out


# ------------------------------------------------------------ journal window
def read_window(path: str | Path,
                offset: int) -> tuple[list[dict], int, int]:
    """Read journal bytes appended since ``offset``.

    Strict JSON only: duplicate/respelled keys and NaN/Infinity
    literals are damage, not records (last-wins once rewrote a
    note into an evaluation).  Symlink/FIFO/directory paths are
    damage, never opened — a FIFO read blocks forever.  Only
    newline-terminated lines are consumed; a torn final line is
    held, a shrunk file restarts at 0 with the loss counted."""
    if type(offset) is not int or offset < 0:
        return [], 0, 1
    p = Path(path)
    try:
        mode = os.lstat(p).st_mode
    except FileNotFoundError:
        return [], offset, 0
    except OSError:
        return [], offset, 1
    if p.is_symlink() or not stat.S_ISREG(mode):
        return [], offset, 1
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return [], offset, 1
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return [], offset, 1
        with os.fdopen(fd, "rb") as fh:
            data = fh.read()
    except OSError:
        return [], offset, 1
    damaged = 0
    start = offset
    if len(data) < start:
        damaged += 1
        start = 0
    chunk = data[start:]
    last_nl = chunk.rfind(b"\n")
    if last_nl < 0:
        return [], start, damaged
    complete = chunk[:last_nl + 1]
    new_offset = start + len(complete)

    def _strict_object(pairs):
        obj = {}
        seen = set()
        for key, value in pairs:
            norm = _norm_key(key)
            if norm in seen:
                raise ValueError("duplicate/respelled key")
            seen.add(norm)
            obj[key] = value
        return obj

    def _bad_constant(name):
        raise ValueError(f"non-finite literal {name}")

    records: list[dict] = []
    for raw in complete.split(b"\n"):
        line = raw.strip()
        if not line:
            continue
        if len(line) > 10_000_000:
            damaged += 1
            continue
        try:
            row = json.loads(
                line.decode("utf-8"),
                object_pairs_hook=_strict_object,
                parse_constant=_bad_constant)
        except (UnicodeDecodeError, ValueError, RecursionError):
            damaged += 1
            continue
        if _exact_dict(row):
            records.append(row)
        else:
            damaged += 1
    return records, new_offset, damaged


# ------------------------------------------------------------ helpers
def _ts(value) -> Any:
    """Exact-shape timestamp parse; NaT/epoch/bool are not
    instants (NaT comparisons once read as fresh/pending)."""
    if type(value) is str:
        if not re.match(r"^\d{4}-\d{2}-\d{2}", value.strip()):
            return None
    elif not isinstance(value, datetime):
        # pd.Timestamp is a datetime subclass; anything else
        # (epoch numbers, Timedelta, always-equal) is not one.
        return None
    try:
        import pandas as pd

        ts = pd.Timestamp(value)
        return None if ts is pd.NaT or pd.isna(ts) else ts
    except Exception:  # noqa: BLE001 - unreadable clock
        return None


def _f(value) -> float | None:
    """Finite exact number or None (bool/inf/NaN/huge/str are
    not prices or counts)."""
    if type(value) not in (int, float):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _category_of_decision(decision: dict) -> int | None:
    cat = decision.get("reason_category")
    if type(cat) is int and 0 <= cat <= 99:
        return cat
    code = decision.get("reason_code")
    result = decision.get("result")
    return category_for_code(
        code if type(code) is str else None,
        result if type(result) is str else None)


# ------------------------------------------------------------ categories
def _missed_opportunities(records: list[dict]) -> dict:
    """(a) Setups detected/armed that never became attempts.

    Three journal shapes: funnel evaluation records whose
    candidate died before the order path (terminal bucket
    refused / ineligible / no_order / unresolved) — the
    reason it died is the record's own reason code; trigger
    lifecycle records for armed setups that expired or were
    invalidated; and the S3 bar-level missed-opportunity
    events (a material move nobody evaluated at all)."""
    found = 0
    unmeasurable = 0
    by_reason: dict[tuple[str, str], int] = {}
    bar_misses: list[dict] = []

    def _note(playbook: str, code: str) -> None:
        key = (playbook, code)
        by_reason[key] = by_reason.get(key, 0) + 1

    for row in records:
        rtype = row.get("type")
        if _exact_str(rtype, ("judgment_audit_event",)) \
                and _exact_str(row.get("kind"),
                               ("missed_opportunity",)):
            if _direction(row.get("direction")) is None \
                    or _f(row.get("move_atr")) is None \
                    or not _exact_str(row.get("bar")):
                unmeasurable += 1
                continue
            found += 1
            bar_misses.append({
                "bar": _clean(row.get("bar")),
                "direction": row.get("direction"),
                "move_atr": _f(row.get("move_atr")),
                "reason_code": _clean(row.get("reason_code") or "")})
            continue
        if not _exact_str(rtype, ("evaluation",)):
            continue
        kind = row.get("kind")
        if _exact_str(kind, ("trigger_event",)):
            if _exact_str(row.get("trigger_stage"),
                          ("expired", "invalidated")):
                found += 1
                _note("__trigger__",
                      _clean(row.get("reason_code")
                             or "trigger_" + str(
                                 row.get("trigger_stage"))))
            continue
        if _exact_str(kind, ("trigger_binding",)):
            continue
        if not _exact_str(row.get("outcome"),
                          ("candidate_emitted",)):
            continue
        decision = row.get("decision")
        if not _exact_dict(decision):
            # A candidate with no decision block at all: it
            # died somewhere the funnel did not record — the
            # death is a fact, its reason is not measurable.
            unmeasurable += 1
            continue
        bucket = decision_bucket(decision)
        if bucket == "ordered":
            continue
        found += 1
        _note(_clean(row.get("playbook") or "?"),
              _clean(decision.get("reason_code")
                     or row.get("reason_code")
                     or "no_code_recorded"))
    items = [{"playbook": pb, "reason_code": code, "n": n}
             for (pb, code), n in sorted(
                 by_reason.items(), key=lambda kv: -kv[1])]
    bar_misses.sort(key=lambda m: -abs(m["move_atr"]))
    return {"state": "measured", "found": found,
            "unmeasurable": unmeasurable,
            "items": items[:ITEM_LIMIT],
            "bar_misses": bar_misses[:ITEM_LIMIT]}


def _wrong_judgments(state: dict, records: list[dict],
                     now) -> dict:
    """(b) Takes that lost + abstains that would have won,
    graded by the S4 pairing machinery (build_pairs joins
    judgment records to their S3 reconciliations on
    the clean set — degenerate-R pairs arrive excluded and
    are counted, never graded).  Shadows whose outcome has
    not landed yet are carried in the standing state across
    windows; a shadow older than JUDGMENT_MAX_AGE_H with no
    reconciliation is unmeasurable, not pending forever."""
    pending_raw = state.get("pending_shadows")
    pending = [s for s in pending_raw if _exact_dict(s)] \
        if type(pending_raw) is list else []
    pending_keys = {(str(s.get("ts") or ""),
                     str(s.get("playbook") or ""))
                    for s in pending}
    fresh_shadows = []
    for row in records:
        if not _exact_str(row.get("type"),
                          ("judgment", "judgment_shadow")):
            continue
        key = (str(row.get("ts") or ""),
               str(row.get("playbook") or ""))
        if key not in pending_keys:
            fresh_shadows.append(row)
            pending_keys.add(key)
    try:
        pairs = build_pairs(pending + fresh_shadows + list(records),
                            horizon_h=4)
    except Exception:  # noqa: BLE001 - junk shadows unmeasurable
        pairs = []
    resolved: dict[tuple[str, str], dict] = {}
    for pair in pairs:
        key = (pair["ts"], pair["playbook"])
        if pair.get("r_excluded") or pair["realized_r"] is not None:
            resolved[key] = pair
    found_items: list[dict] = []
    found = 0
    unmeasurable = 0
    excluded = 0
    still_pending: list[dict] = []
    for shadow in pending + fresh_shadows:
        key = (str(shadow.get("ts") or ""),
               str(shadow.get("playbook") or ""))
        pair = resolved.get(key)
        if pair is None:
            judged = _ts(shadow.get("ts"))
            if judged is not None and now is not None and (
                    now - judged).total_seconds() \
                    > JUDGMENT_MAX_AGE_H * 3600:
                unmeasurable += 1
            else:
                still_pending.append(shadow)
            continue
        if pair.get("r_excluded"):
            excluded += 1
            continue
        realized = _f(pair["realized_r"])
        if realized is None:
            unmeasurable += 1
            continue
        playbook = pair["playbook"] or "?"
        slot = _route_slot(state, playbook)
        decision = pair.get("judgment_decision")
        wrong = False
        if decision == "take":
            slot["takes"] += 1
            if realized < 0:
                slot["take_losses"] += 1
                wrong = True
        elif decision == "abstain":
            slot["abstains"] += 1
            if realized > 0:
                slot["abstain_wins"] += 1
                wrong = True
        if wrong:
            found += 1
            found_items.append({
                "ts": pair["ts"], "playbook": playbook,
                "decision": decision,
                "realized_r": realized,
                "expected_r": _f(pair.get("expected_r"))})
    # Shadows resolved this cycle leave the pending set;
    # anything in `resolved` that was never pending (both
    # halves landed in this same window) was graded above via
    # fresh_shadows — nothing double-counts because a resolved
    # shadow is never carried forward.
    overflow = len(still_pending) - PENDING_SHADOW_CAP
    if overflow > 0:
        del still_pending[:overflow]
        state["dropped"]["shadows"] = (
            _count(state["dropped"].get("shadows")) or 0) + overflow
    state["pending_shadows"] = still_pending
    state["wrong_judgments_excluded_degenerate_r"] = (
        _count(state.get("wrong_judgments_excluded_degenerate_r"))
        or 0) + excluded
    found_items.sort(key=lambda i: -abs(i["realized_r"]))
    return {"state": "measured", "found": found,
            "unmeasurable": unmeasurable,
            "excluded_degenerate_r": excluded,
            "pending": len(still_pending),
            "items": found_items[:ITEM_LIMIT]}


def _weak_setups(state: dict, records: list[dict]) -> dict:
    """(c) Attempts executed on a thin evidence vector.

    An attempt is a judgment record whose gate class is
    EXECUTED.  The evidence vector is the journaled judgment
    block itself — never reconstructed: the measured reads
    the code rung counted (structure.reads on a new record;
    the evidence_balance groups + the score channel on a
    pre-rework record).  Thin = at most WEAK_MAX_GROUPS of
    the known reads engaged.  The finding names the known
    reads that never voted.  (The retired core's
    min_confidence bar is gone with it — no threshold bar
    exists anymore, so there is no below-bar check.)"""
    found = 0
    unmeasurable = 0
    items: list[dict] = []
    for row in records:
        if not _exact_str(row.get("type"),
                          ("judgment", "judgment_shadow")):
            continue
        if gate_class(row) != GATE_EXECUTED:
            continue
        playbook = _clean(row.get("playbook") or "?")
        slot = _route_slot(state, playbook)
        slot["attempts"] = (_count(slot.get("attempts")) or 0) + 1
        judgment = row.get("judgment")
        if not _exact_dict(judgment):
            unmeasurable += 1
            continue
        structure = judgment.get("structure")
        reads = structure.get("reads") if _exact_dict(structure) \
            else None
        if type(reads) is list:
            known = set(KNOWN_READS)
            # A read with direction 0/None did not vote; counting
            # it once dressed a thin vector as a strong one.
            present = {r["name"] for r in reads
                       if _exact_dict(r)
                       and _exact_str(r.get("name"), tuple(known))
                       and _direction(r.get("direction"))
                       is not None}
        else:
            known = set(LEGACY_KNOWN_GROUPS)
            balance = judgment.get("evidence_balance")
            if not _exact_dict(balance):
                unmeasurable += 1
                continue
            present = set()
            for key in ("groups_for", "groups_against"):
                groups = balance.get(key)
                if type(groups) is list:
                    present |= {g for g in groups
                                if _exact_str(g, tuple(known))}
            score = judgment.get("score")
            if _exact_dict(score) \
                    and _f(score.get("total")) is not None:
                present.add("asymmetry_score")
            present &= known
        engaged = present & known
        absent = sorted(known - present)
        confidence = _f(judgment.get("confidence"))
        if len(engaged) <= WEAK_MAX_GROUPS:
            found += 1
            slot["weak"] = (_count(slot.get("weak")) or 0) + 1
            items.append({
                "ts": row.get("ts"), "playbook": playbook,
                "engaged_groups": sorted(engaged),
                "absent_groups": absent,
                "confidence": confidence,
                "expected_r": _f(judgment.get("expected_r"))})
    items.sort(key=lambda i: (len(i["engaged_groups"]),
                              i["confidence"] or 0.0))
    return {"state": "measured", "found": found,
            "unmeasurable": unmeasurable,
            "items": items[:ITEM_LIMIT]}


def _carry_opens(state: dict, records: list[dict],
                 now) -> None:
    """Join material for premature exits, keyed by exact
    alert identity; duplicate identities are marked, never
    last-wins overwritten."""
    opens = state["pending_opens"]
    if type(opens) is not dict:
        opens = state["pending_opens"] = {}
    for row in records:
        rtype = row.get("type")
        if _exact_str(rtype, ("signal",)):
            key = _id_key(row.get("signal_id"))
            targets = row.get("targets")
            if key is None or type(targets) not in (list, tuple):
                continue
            clean = [t for t in (_f(x) for x in targets)
                     if t is not None and t > 0]
            if not clean:
                continue
            slot = opens.setdefault(key, {})
            if not _exact_dict(slot):
                slot = opens[key] = {}
            if "targets" in slot:
                slot["duplicate"] = True
            slot["targets"] = clean
        elif _exact_str(rtype, ("open",)):
            key = _id_key(row.get("alert_id"))
            if key is None:
                continue
            slot = opens.setdefault(key, {})
            if not _exact_dict(slot):
                slot = opens[key] = {}
            if "ts" in slot:
                slot["duplicate"] = True
            slot.update({
                "ts": row.get("ts"),
                "ticket": row.get("ticket")
                if type(row.get("ticket")) is int else None,
                "playbook": _clean(row.get("playbook") or "?"),
                "direction": row.get("direction"),
                "entry": row.get("entry")})
    if now is not None:
        stale = []
        for key, slot in opens.items():
            if not _exact_dict(slot):
                stale.append(key)
                continue
            ts = _ts(slot.get("ts"))
            if ts is not None and (
                    now - ts).total_seconds() \
                    > OPEN_MAX_AGE_H * 3600:
                stale.append(key)
        for key in stale:
            del opens[key]
            state["dropped"]["opens"] = (
                _count(state["dropped"].get("opens")) or 0) + 1
    overflow = len(opens) - PENDING_OPEN_CAP
    if overflow > 0:
        for key in list(opens)[:overflow]:
            del opens[key]
        state["dropped"]["opens"] = (
            _count(state["dropped"].get("opens")) or 0) + overflow


def _register_closes(state: dict, records: list[dict]) -> int:
    """Closes become pending exits (due one window later);
    a close whose target/open cannot be joined is
    unmeasurable on the spot, with the reason named."""
    unmeasurable = 0
    opens = state["pending_opens"]
    for row in records:
        if not _exact_str(row.get("type"), ("close",)):
            continue
        key = _id_key(row.get("alert_id"))
        opened = opens.pop(key, None) if key is not None else None
        exit_ts = _ts(row.get("ts"))
        if not _exact_dict(opened) or opened.get("duplicate") \
                or _f(opened.get("entry")) is None \
                or _f(opened.get("entry")) <= 0 \
                or _direction(opened.get("direction")) is None:
            unmeasurable += 1
            continue
        raw_targets = opened.get("targets")
        targets = [t for t in (_f(x) for x in raw_targets)
                   if t is not None and t > 0] \
            if type(raw_targets) is list else []
        if not targets:
            unmeasurable += 1
            continue
        if exit_ts is None:
            unmeasurable += 1
            continue
        state["pending_exits"].append({
            "alert_id": row.get("alert_id"),
            "ticket": row.get("ticket")
            if type(row.get("ticket")) is int else None,
            "playbook": opened.get("playbook"),
            "direction": int(opened["direction"]),
            "entry": _f(opened.get("entry")),
            "open_ts": opened.get("ts"),
            "exit_price": _f(row.get("exit")),
            "exit_ts": row.get("ts"),
            "r_net": _f(row.get("r_net")),
            "partial_taken": row.get("partial_taken") is True,
            "target": targets[0],
            "due_ts": str(exit_ts + _hours(PREMATURE_WINDOW_H))})
    overflow = len(state["pending_exits"]) - PENDING_EXIT_CAP
    if overflow > 0:
        del state["pending_exits"][:overflow]
        state["dropped"]["exits"] = (
            _count(state["dropped"].get("exits")) or 0) + overflow
    return unmeasurable


def _hours(n: int):
    import pandas as pd

    return pd.Timedelta(hours=n)


def _measure_exits(state: dict, bars: list[dict],
                   now) -> dict:
    """(d) Premature exits, measured from stored bars.

    An exit is due one PREMATURE_WINDOW_H after it closed.
    Due + bars covering [open, due]: the path is a fact —
    target touched while held means the exit was not
    premature (management's ground); first touched only
    after the exit means it was, and the item carries how
    long after.  Due + bars NOT covering the window:
    unmeasurable, named — a path is never estimated.  A
    partial-taken close is management banking by design and
    is never flagged."""
    found = 0
    unmeasurable = 0
    items: list[dict] = []
    still: list[dict] = []
    bar_rows = []
    junk_bars = 0
    seen_ts = set()
    for b in bars:
        ts = _ts(b.get("ts"))
        high, low = _f(b.get("high")), _f(b.get("low"))
        if ts is None or high is None or low is None \
                or high < low or low <= 0 or ts in seen_ts:
            junk_bars += 1
            continue
        seen_ts.add(ts)
        bar_rows.append((ts, high, low))
    bar_rows.sort(key=lambda r: r[0])
    one_h = _hours(1)
    for item in state["pending_exits"]:
        due = _ts(item.get("due_ts"))
        if due is None or now is None or now < due:
            still.append(item)
            continue
        open_ts = _ts(item.get("open_ts"))
        exit_ts = _ts(item.get("exit_ts"))
        covered = bool(bar_rows) and open_ts is not None \
            and exit_ts is not None \
            and bar_rows[0][0] <= open_ts \
            and bar_rows[-1][0] + one_h >= due
        if not covered or junk_bars:
            unmeasurable += 1
            continue
        direction = _direction(item.get("direction"))
        target = _f(item.get("target"))
        if direction is None or target is None or target <= 0:
            unmeasurable += 1
            continue

        def _touched(ts_lo, ts_hi) -> Any:
            for b_ts, high, low in bar_rows:
                if b_ts + one_h <= ts_lo or b_ts >= ts_hi:
                    continue
                if direction == 1 and high is not None \
                        and high >= target:
                    return b_ts
                if direction == -1 and low is not None \
                        and low <= target:
                    return b_ts
            return None

        if item.get("partial_taken") is True:
            continue  # measured, not premature — banked by design
        if _touched(open_ts, exit_ts) is not None:
            continue  # target reached while held — not premature
        hit = _touched(exit_ts, due)
        if hit is not None:
            found += 1
            items.append({
                "ticket": item.get("ticket"),
                "alert_id": item.get("alert_id"),
                "playbook": item.get("playbook"),
                "exit_ts": item.get("exit_ts"),
                "exit_price": item.get("exit_price"),
                "target": target,
                "r_net": item.get("r_net"),
                "minutes_to_target_after_exit": int(max(
                    0.0, (hit - exit_ts).total_seconds()
                    // 60))})
    state["pending_exits"] = still
    items.sort(key=lambda i: i["minutes_to_target_after_exit"])
    return {"state": "measured", "found": found,
            "unmeasurable": unmeasurable,
            "pending": len(still),
            "items": items[:ITEM_LIMIT]}


def _execution_failures(records: list[dict]) -> dict:
    """(e) Execution failures, three journal shapes:
    attempts refused at the execution boundary (terminal
    order-path refusal or an execution-category decision —
    the friction gate's refusal at this boundary is the
    canonical member); fills differing materially from
    intent (the open record's own slippage vs its stop
    distance); and candidate decisions that never reached a
    terminal bucket (the funnel's own named defect class —
    an unfilled, unaccounted attempt)."""
    found = 0
    unmeasurable = 0
    items: list[dict] = []
    for row in records:
        rtype = row.get("type")
        if _exact_str(rtype, ("open",)):
            slippage = _f(row.get("slippage"))
            stop_distance = _f(row.get("stop_distance"))
            intended = _f(row.get("intended_entry"))
            if slippage is None or stop_distance is None \
                    or intended is None:
                continue
            if stop_distance > 0 and intended > 0 \
                    and slippage >= 0 and slippage \
                    > SLIPPAGE_STOP_FRAC * stop_distance:
                found += 1
                items.append({
                    "kind": "fill_differs_from_intent",
                    "ticket": row.get("ticket")
                    if type(row.get("ticket")) is int else None,
                    "alert_id": row.get("alert_id")
                    if _id_key(row.get("alert_id")) else None,
                    "playbook": _clean(row.get("playbook") or "?"),
                    "intended_entry": intended,
                    "fill_entry": _f(row.get("entry")),
                    "slippage": round(slippage, 4),
                    "slippage_frac_of_stop": round(
                        slippage / stop_distance, 4)})
            continue
        if not _exact_str(rtype, ("evaluation",)) \
                or _exact_str(row.get("kind"), ("trigger_event",
                                                "trigger_binding")):
            continue
        if not _exact_str(row.get("outcome"),
                          ("candidate_emitted",)):
            continue
        decision = row.get("decision")
        if not _exact_dict(decision):
            continue
        bucket = decision_bucket(decision)
        playbook = _clean(row.get("playbook") or "?")
        code = _clean(decision.get("reason_code")
                      or row.get("reason_code")
                      or "no_code_recorded")
        if bucket == "unresolved":
            found += 1
            items.append({
                "kind": "unfilled_unaccounted",
                "ts": row.get("ts"), "playbook": playbook,
                "reason_code": code})
        elif bucket == "refused":
            category = _category_of_decision(decision)
            order_result = decision.get("order_result")
            if category == CATEGORY_EXECUTION \
                    or order_result in TERMINAL_ORDER_REFUSALS:
                found += 1
                items.append({
                    "kind": "refused_at_execution_boundary",
                    "ts": row.get("ts"), "playbook": playbook,
                    "reason_code": code,
                    "reason_category": category,
                    "order_result": order_result})
    return {"state": "measured", "found": found,
            "unmeasurable": unmeasurable,
            "items": items[:ITEM_LIMIT]}


# ------------------------------------------------------------ the cycle
#: Record types the audit consumes — a window containing
#: ONLY other types (notes, forecasts, the audit's own
#: records) produces no audit record: the cycle journals on
#: evidence, not on the clock alone.
_CONSUMED_TYPES = ("evaluation", "judgment",
                       "judgment_shadow",
                   "judgment_reconciliation",
                   "judgment_audit_event", "signal", "open",
                   "close")


def _sanitize_state(state: dict) -> None:
    for key, value in new_state().items():
        state.setdefault(key, value)
    if type(state.get("pending_shadows")) is not list:
        state["pending_shadows"] = []
    if type(state.get("pending_opens")) is not dict:
        state["pending_opens"] = {}
    if type(state.get("pending_exits")) is not list:
        state["pending_exits"] = [
            e for e in state["pending_exits"] if _exact_dict(e)] \
            if type(state.get("pending_exits")) is list else []
    else:
        state["pending_exits"] = [
            e for e in state["pending_exits"] if _exact_dict(e)]
    if type(state.get("routes")) is not dict:
        state["routes"] = {}
    for slot in list(state["routes"].values()):
        if type(slot) is dict:
            for key in ("takes", "take_losses", "abstains",
                        "abstain_wins", "attempts", "weak"):
                if _count(slot.get(key)) is None:
                    slot[key] = 0
    if type(state.get("dropped")) is not dict:
        state["dropped"] = {"shadows": 0, "opens": 0, "exits": 0}
    totals = state.get("totals")
    if type(totals) is not dict:
        totals = state["totals"] = {}
    for cat in CATEGORIES:
        slot = totals.get(cat)
        if type(slot) is not dict:
            slot = totals[cat] = {"found": 0, "unmeasurable": 0}
        for key in ("found", "unmeasurable"):
            if _count(slot.get(key)) is None:
                slot[key] = 0
    for key in ("cycles", "damaged_cycles", "journal_offset",
                "wrong_judgments_excluded_degenerate_r"):
        if _count(state.get(key)) is None:
            state[key] = 0


def _totals_copy(state: dict) -> dict:
    return {c: {"found": _count(state["totals"][c].get("found")) or 0,
                "unmeasurable": _count(
                    state["totals"][c].get("unmeasurable")) or 0}
            for c in CATEGORIES}


def audit_cycle(*, state: dict, records: list[dict],
                bars: list[dict], now,
                damaged_lines: int = 0,
                window: dict | None = None,
                run_id: str | None = None,
                bar: str | None = None) -> dict | None:
    """One unified self-audit cycle over one journal window.

    Mutates ``state`` and returns the ``self_audit`` record, or
    None when nothing consumed came due.  Degenerate evidence
    fails closed: junk/generator-starved records, a non-int
    damaged count ("false" is not zero damage), an unreadable
    clock or a junk state degrade the cycle to unmeasurable —
    never a clean measured zero."""
    if type(state) is not dict:
        state = new_state()
        damaged_lines = 1
    _sanitize_state(state)
    records, junk_records = _materialize(records)
    bars, junk_bars = _materialize(bars)
    now_ts = _ts(now)
    if type(damaged_lines) is not int or damaged_lines < 0:
        damaged_lines = 1
    damaged_lines += junk_records
    clean_bar = _clean(bar) if _exact_str(bar) else None
    clean_run = _clean(run_id) if _exact_str(run_id) else None
    clean_window = window if _exact_dict(window) else None
    if damaged_lines or (now_ts is None and records):
        if not damaged_lines:
            damaged_lines = 1
        state["damaged_cycles"] += 1
        state["cycles"] += 1
        record = {
            "type": "self_audit", "bar": clean_bar,
            "run_id": clean_run, "window": clean_window,
            "journal_damage": {"damaged_lines": damaged_lines},
            "categories": {
                cat: {"state": "unmeasurable", "found": None,
                      "unmeasurable": None,
                      "reason": "journal_damage_in_window"}
                for cat in CATEGORIES},
            "route_feedback": route_feedback(state),
            "totals": _totals_copy(state),
        }
        state["last_cycle"] = record
        return record
    consumed = [r for r in records
                if _exact_str(r.get("type"), _CONSUMED_TYPES)]
    _carry_opens(state, records, now_ts)
    close_unmeasurable = _register_closes(state, records)
    exits = _measure_exits(state, bars, now_ts)
    exits["unmeasurable"] += close_unmeasurable + junk_bars
    missed = _missed_opportunities(records)
    wrong = _wrong_judgments(state, records, now_ts)
    weak = _weak_setups(state, records)
    execution = _execution_failures(records)
    categories = {
        "missed_opportunities": missed,
        "wrong_judgments": wrong,
        "weak_setups": weak,
        "premature_exits": exits,
        "execution_failures": execution,
    }
    due_activity = exits["found"] or exits["unmeasurable"] \
        or wrong["found"] or wrong["unmeasurable"]
    if not consumed and not due_activity:
        return None
    state["cycles"] += 1
    for cat, body in categories.items():
        slot = state["totals"][cat]
        slot["found"] += _count(body.get("found")) or 0
        slot["unmeasurable"] += _count(body.get("unmeasurable")) or 0
    record = {
        "type": "self_audit", "bar": clean_bar,
        "run_id": clean_run, "window": clean_window,
        "journal_damage": None,
        "categories": categories,
        "route_feedback": route_feedback(state),
        "totals": _totals_copy(state),
    }
    state["last_cycle"] = record
    return record


# ------------------------------------------------------------ rendering
_PLAIN = {
    "missed_opportunities": "missed opportunities",
    "wrong_judgments": "wrong judgments",
    "weak_setups": "weak setups (thin evidence)",
    "premature_exits": "premature exits",
    "execution_failures": "execution failures",
}


def render_lines(state: dict) -> list[str]:
    """The /status block.  Junk state renders as no cycle /
    unmeasurable — never raises, never prints a past-limit
    rate or a secret-shaped name verbatim."""
    if type(state) is not dict:
        state = {}
    cycles = _count(state.get("cycles")) or 0
    if not cycles:
        return ["self-audit: no cycle has run yet — the first "
                "audited hour lands here (missed moves, wrong "
                "calls, weak setups, early exits, execution "
                "failures, each counted or named unmeasurable)"]
    last = state.get("last_cycle")
    if type(last) is not dict:
        last = {}
    cats = last.get("categories")
    if type(cats) is not dict:
        cats = {}
    lines = [f"self-audit: {cycles} cycle(s) run"
             + (f", last on bar {_clean(last.get('bar'))}"
                if _exact_str(last.get("bar")) else "")]
    if last.get("journal_damage"):
        lines.append(
            "  last cycle: journal damage in the window — "
            "every category read as unmeasurable rather than "
            "guessed")
    totals = state.get("totals")
    if type(totals) is not dict:
        totals = {}
    for cat in CATEGORIES:
        body = cats.get(cat)
        if type(body) is not dict:
            body = {}
        total = totals.get(cat)
        if type(total) is not dict:
            total = {}
        total_found = _count(total.get("found")) or 0
        total_unmeas = _count(total.get("unmeasurable")) or 0
        if body.get("state") == "unmeasurable" \
                or _count(body.get("found")) is None:
            lines.append(
                f"  {_PLAIN[cat]}: unmeasurable last cycle · "
                f"running {total_found} found / "
                f"{total_unmeas} unmeasurable")
        else:
            lines.append(
                f"  {_PLAIN[cat]}: {body['found']} last "
                f"cycle ({_count(body.get('unmeasurable')) or 0} "
                f"could not be measured) · running {total_found}")
    damaged = _count(state.get("damaged_cycles")) or 0
    if damaged:
        lines.append(
            f"  journal damage degraded {damaged} cycle(s) "
            "so far — those windows were reported unmeasurable, "
            "never cleaned up on paper")
    excluded = _count(
        state.get("wrong_judgments_excluded_degenerate_r")) or 0
    if excluded:
        lines.append(
            f"  degenerate-R records excluded from judgment "
            f"grading: {excluded} (direction counted, R never)")
    for playbook, fb in route_feedback(state).items():
        bits = []
        for rate_key, count_key, label in (
                ("wrong_take_rate", "takes", "takes lost"),
                ("wrong_abstain_rate", "abstains",
                 "abstains that would have won"),
                ("weak_setup_rate", "attempts", "weak setups")):
            rate = fb.get(rate_key)
            count = _count(fb.get(count_key)) or 0
            if type(rate) in (int, float) \
                    and math.isfinite(float(rate)) \
                    and 0.0 <= float(rate) <= 1.0 and count:
                bits.append(
                    f"{label} {round(float(rate) * count)} "
                    f"of {count}")
        if bits:
            lines.append(
                f"  route `{_clean(playbook)}`: "
                + " · ".join(bits))
    return lines
