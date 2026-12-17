"""Structured raw-signal persistence: every emission, every decision.

The engine already journals human-readable notes for gated/accepted
signals, and keeps blocked-leg counters in memory only (a restart
wipes them).  That answers "what happened" in prose, but it cannot
answer the audit question mechanically: *what was seen, what blocked
it, and which playbook produced it?*

This module is the structured half of that answer — the owner's
bot's ``raw_signals`` table (signal + rejected_reason + filters
passed/failed + link to the accepted signal) translated into this
engine's append-only JSONL journal.  No parallel store: records go
through :class:`TradeJournal.append` with ``type == "signal"``,
carrying the same ``alert_id`` the open record will carry, so a
signal joins to its trade exactly like opens join to closes.

Decisions recorded: ``accepted`` (ordered), ``shadow`` (evaluated,
never ordered — HISTORICAL: the MT5 path no longer emits it since
the A14 unshadow; the paper runner's records may still carry it),
``gated`` (confluence/hierarchy gate), ``below_floor``
(score floor), ``manipulation_blocked``, ``invalidated`` (order
selection), ``watch`` (rework §5: runaway from the zone — the
setup is parked in PullbackWatch, not reset).  Path-level blocks
(paused, market-closed) and playbook crashes produce no emission,
so they produce no signal record — there is nothing to
attribute; the text notes already cover them.

Rework records (§6) additionally carry the Asymmetry Score
breakdown (``score_breakdown``), the trigger source
(``trigger_source``: resting_limit | arrival_score | funding_layer)
and the RiskPool state (``pool``) — per-decision, per-playbook
evidence; under A14 this journal IS the per-playbook confirmation
record (fills, management and R outcomes join on alert_id).

``summarize_signals`` aggregates the records back into filter
stats: per-playbook counts by decision, and per-reason counts for
every gated/invalidated record.  It reads journal records, so the
stats survive restarts — unlike the in-memory blocked-leg counters
(which stay for /status; this is the durable record, not a
replacement for the live counters).
"""
from __future__ import annotations

import math
import re
import unicodedata

from ..live.preflight import _canon, _redact, _respelled_keys

#: Decisions a raw signal record can carry.  "management" (P3)
#: covers position-management events journaled against an open
#: trade (be_earned / progress / drift / tp_zone / pre_print) —
#: the reason string names the action.
DECISIONS = (
    "accepted", "shadow", "gated", "below_floor",
    "manipulation_blocked", "invalidated", "watch", "management",
    # The trigger path's own refusals (reader wait, judgment
    # abstain, confirmation gate): these were coerced to "gated"
    # with the real reason overwritten by the coercion note —
    # the record lost WHY.  Named decisions, reason verbatim.
    "wait_for_confirmation", "judgment_refused",
    "confirmation_blocked",
)

def _exact_num(value):
    """Finite exact numeric or None: bool/string/huge/NaN is
    absent evidence, never a journaled number (size5b)."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(api[ _-]?key|access[ _-]?token|bot[ _-]?token|"
    r"token|secret|password|passwd)\s+\S+")


def _redact_text(text: str) -> str:
    return _SECRET_SPACE_RE.sub(r"\1=<redacted>", _redact(text))


def _canon_id(value) -> str:
    text = unicodedata.normalize(
        "NFKC", str.__str__(value) if isinstance(value, str)
        else str(value))
    text = "".join(ch for ch in text
                   if ch not in "\u200b\u200c\u200d\ufeff\u00ad")
    return " ".join(text.split()).casefold()


def _plain(value, depth=0):
    """Stored-items snapshot + secret redaction for journaled
    blocks: deepcopy preserved a lying dict subclass and
    secret strings verbatim (jrnl7b)."""
    if isinstance(value, dict):
        if depth > 5:
            return {}
        return {(str.__str__(k) if isinstance(k, str) else k):
                _plain(v, depth + 1)
                for k, v in dict.items(value)}
    if isinstance(value, (list, tuple)):
        return [_plain(v, depth + 1)
                for v in list(value)[:500]] if depth <= 5 else []
    if isinstance(value, str):
        return _redact_text(str.__str__(value))
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    return value


def _label(value, cap=128) -> str:
    """One-line label; junk identity reads "?", never str(None)
    aliasing every missing id into one (size5b)."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not value.strip():
        return "?"
    text = unicodedata.normalize("NFKC", str.__str__(value))
    text = "".join(ch for ch in text
                   if ch not in "\u200b\u200c\u200d\ufeff\u00ad")
    text = "".join(ch if ch.isprintable() else " "
                   for ch in text)
    return _redact_text(" ".join(text.split()))[:cap] or "?"


def _copied(value):
    return _plain(value) if isinstance(
        value, (dict, list, tuple)) else value


def log_signal(journal, *, signal_id: str, playbook: str,
               direction: int, score: float, decision: str,
               reason: str = "", confluence: float | None = None,
               bar_ts=None, entry: float | None = None,
               stop: float | None = None,
               targets: list | tuple | None = None,
               factors: list | tuple | None = None,
               dxy_corr: float | None = None,
               urgency: float | None = None,
               hierarchy: dict | None = None,
               reasoning: str | None = None,
               study: dict | None = None,
               score_breakdown: dict | None = None,
               trigger_source: str | None = None,
               pool: dict | None = None,
               context: dict | None = None,
               reader: dict | None = None,
               reason_code: str | None = None,
               floor_verdict: dict | None = None) -> dict:
    """Append one structured signal record.  Never raises: a logging
    failure must not break the signal path (the caller treats the
    record as best-effort audit, like the text notes).

    ``floor_verdict`` is the below-floor / hard-line verdict
    block (execution/geometry_floor.floor_verdict_block, or the
    runner's composite with the asymmetry floor + hard-line
    findings): reason code, plain-words line and the numbers
    that refused it, ON the signal record itself — the journal
    explains itself without the prose note beside it.  When it
    rides and no reason was given, its line IS the reason (a
    floor refusal never journals ``reason: ""``).  Absent on
    clean passes and other refusals: those records are
    byte-identical to before."""
    try:
        if type(decision) is not str or decision not in DECISIONS:
            # Name the ORIGINAL decision: the coercion note
            # used to read "was: 'gated'" (the value after
            # reassignment), losing why it was coerced.
            _was = _label(decision, 64) \
                if isinstance(decision, str) else "?"
            reason = (f"unknown decision recorded as gated; "
                      f"was: {_was!r}"
                      + (f"; {reason}" if reason else ""))
            decision = "gated"
        if not isinstance(floor_verdict, dict):
            floor_verdict = None
        else:
            floor_verdict = _plain(floor_verdict)
        if not isinstance(reason, str):
            reason = ""
        reason = _redact_text(str.__str__(reason))
        if floor_verdict and not reason:
            reason = _redact_text(
                str(floor_verdict.get("line") or ""))
        if reason_code is None and floor_verdict:
            reason_code = floor_verdict.get("reason_code")
        clean_direction = (direction if isinstance(direction, int)
                           and not isinstance(direction, bool)
                           and direction in (1, -1) else 0)
        clean_score = _exact_num(score)
        record = {
            "type": "signal",
            "signal_id": _label(signal_id),
            "playbook": _label(playbook),
            "direction": clean_direction,
            "score": clean_score,
            "decision": decision,
            "reason": reason or "",
            "confluence": _exact_num(confluence),
            "bar_ts": str(bar_ts) if isinstance(
                bar_ts, (str, int, float))
                and not isinstance(bar_ts, bool) else None,
            "entry": _exact_num(entry),
            "stop": _exact_num(stop),
            "targets": [n for n in (
                        _exact_num(x) for x in targets)
                        if n is not None]
                       if isinstance(targets, (list, tuple)) else [],
            "factors": _plain(list(factors))
                       if isinstance(factors, (list, tuple)) else [],
            "dxy_corr": _exact_num(dxy_corr),
            "urgency": _exact_num(urgency),
            "hierarchy": _copied(hierarchy),
            # Dynamic reasoning + study package (accepted signals):
            # the why + the key levels/data behind it, on the record.
            "reasoning": _redact_text(str.__str__(reasoning))
                         if isinstance(reasoning, str) else None,
            "study": _copied(study),
            # Rework §6 fields (None on legacy-path records).
            "score_breakdown": _copied(score_breakdown),
            "trigger_source": _label(trigger_source, 64)
                              if isinstance(trigger_source, str)
                              and trigger_source.strip() else None,
            "pool": _copied(pool),
            # P3 scenario context (spec v3 §12 J): regime label +
            # posture, day type, ADR state, session posture, SMT,
            # trigger clock — the scenario the decision was made
            # IN, on the record.  None on legacy-path records.
            "context": _copied(context),
            # Paul-reader measurement block when the reader ran
            # for this signal (execution/reader_record.py shape);
            # None on records where it did not.
            "reader": _copied(reader),
        }
        if isinstance(reason_code, str) and reason_code:
            record["reason_code"] = _label(reason_code, 128)
        if floor_verdict:
            record["floor_verdict"] = floor_verdict
        # The common evidence ledger is deliberately a shadow-only addition.
        # Existing playbook decisions and execution gates are unchanged until
        # chronological, cost-aware testing supports promotion. A provider is
        # attached by the MT5 runner; standalone/paper users remain compatible.
        provider = getattr(journal, "shared_evidence_provider", None)
        if decision != "management" and callable(provider):
            try:
                record["shared_evidence"] = provider(
                    direction=clean_direction,
                    playbook=_label(playbook),
                    entry=_exact_num(entry), bar_ts=bar_ts, context=context or {})
            except Exception as exc:  # observational failure never blocks a signal
                record["shared_evidence"] = {
                    "status": "unavailable",
                    "reason_code": "shared_evidence.provider_error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "execution_gate": False,
                }
        return journal.append(record)
    except Exception:
        return {}


def signal_records(records: list[dict]) -> list[dict]:
    """All structured signal records in a journal read."""
    if isinstance(records, (str, bytes, dict)) or records is None \
            or not hasattr(records, "__iter__"):
        return []
    out = []
    for r in records:
        if not isinstance(r, dict):
            continue
        plain = _plain(r)
        rtype = plain.get("type")
        if rtype == "signal":
            out.append(plain)
        elif isinstance(rtype, str) \
                and _canon(rtype).strip() == "signal":
            # Respelled type hid a gated record entirely;
            # named unknown, never dropped (jrnl7b).
            out.append({"type": "signal", "playbook": "?",
                        "decision": "?", "_respelled": True})
    return out


def summarize_signals(records: list[dict]) -> dict:
    """Filter stats from signal records: per-playbook counts by
    decision, and per-reason counts for blocked records.

    Returns ``{"by_playbook": {name: {decision: n, ...}}, "by_reason":
    {reason: n}}``.  Empty input -> empty maps, never a crash.
    """
    by_playbook: dict[str, dict[str, int]] = {}
    by_reason: dict[str, int] = {}
    by_reason_code: dict[str, int] = {}
    seen = set()
    for r in signal_records(records):
        if _respelled_keys(r, ("type", "playbook", "decision",
                               "signal_id", "reason", "bar_ts",
                               "reason_code", "floor_verdict")):
            slot = by_playbook.setdefault("?", {})
            slot["?"] = slot.get("?", 0) + 1
            slot["total"] = slot.get("total", 0) + 1
            continue
        pb = _label(r.get("playbook"))
        dec = r.get("decision")
        # Unknown/forged decisions (incl. "total", which would
        # collide with the slot total and double-count) read
        # "?" — counted, never dressed as a real decision.
        dec = dec if dec in DECISIONS else "?"
        sid = r.get("signal_id")
        if isinstance(sid, (str, int)) \
                and not isinstance(sid, bool) and str(sid):
            key = (_canon_id(sid), _canon_id(pb), dec,
                   r.get("reason") if isinstance(
                       r.get("reason"), str) else "",
                   str(r.get("bar_ts") or ""))
            if key in seen:
                continue  # exact re-emit is one signal
            seen.add(key)
        slot = by_playbook.setdefault(pb, {})
        slot[dec] = slot.get(dec, 0) + 1
        slot["total"] = slot.get("total", 0) + 1
        reason = r.get("reason")
        reason = _label(reason, 256) if isinstance(
            reason, str) and reason.strip() else ""
        if dec in ("gated", "invalidated", "manipulation_blocked",
                   "below_floor") and reason:
            by_reason[reason] = by_reason.get(reason, 0) + 1
        # The machine-readable twin: a floor refusal's reason
        # text carries its numbers, so text counts fragment —
        # the code counts cleanly.
        verdict = r.get("floor_verdict")
        code = r.get("reason_code") or (
            verdict.get("reason_code")
            if isinstance(verdict, dict) else None)
        if isinstance(code, str) and code.strip():
            code = _label(code, 128)
            by_reason_code[code] = by_reason_code.get(code, 0) + 1
    return {"by_playbook": by_playbook, "by_reason": by_reason,
            "by_reason_code": by_reason_code}
