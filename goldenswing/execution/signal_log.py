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
        # Stored value only: a lying __float__ never dresses
        # the journaled score (jrnl8b).
        number = float.__float__(value) \
            if isinstance(value, float) \
            else float(int.__int__(value))
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(api[ _-]?key|access[ _-]?token|bot[ _-]?token|"
    r"auth[ _-]?token|token|secret|password|passwd|cookie|"
    r"session(?:[ _-]?id)?|chat[ _-]?id|account[ _-]?id|"
    r"owner[ _-]?id|mirror[ _-]?id)\s+\S+")


_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s"})
_SECRET_WORDS = frozenset({
    "token", "secret", "password", "passwd", "apikey",
    "accesstoken", "bottoken", "bearer", "authtoken",
    "cook1e", "sess1on", "sess1on1d", "chat1d", "account1d",
    "owner1d", "m1rror1d",
    "credent1a1", "credent1a1s", "pr1vatekey",
    "author1zat1on",
    # Base64 keyword dress (jrnl9b): "dG9rZW4= X" is
    # "token X" to every downstream decoder.
    "dg9rzwa", "c2vjcmvo", "cgfzcedvcmq"})
_SECRET_KEY_WORDS = ("token", "secret", "password", "passwd",
                     "ap1key", "pr1vatekey", "credent1a1",
                     "author1zat1on", "cook1e", "sess1on",
                     "chat1d", "account1d", "owner1d",
                     "m1rror1d")


def _leet_squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "",
                  _canon(text).translate(_LEET)
                  .replace("l", "1").replace("i", "1"))


def _redact_text(text: str) -> str:
    """Secrets in any dress (jrnl8b): space form, leet /
    homoglyph keyword ("p4ssword X", "tоken X"), and
    "Authorization Basic X" all rode the journal verbatim."""
    # Percent-encoded separator dress ("token%20X", jrnl9b).
    text = re.sub(r"%(?:20|09|0a|0d)", " ", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"%(?:3d|3a)", "=", text, flags=re.IGNORECASE)
    text = _SECRET_SPACE_RE.sub(r"\1=<redacted>", _redact(text))
    words = text.split(" ")
    out, i = [], 0
    while i < len(words):
        word = words[i]
        squash = _leet_squash(word.rstrip(":="))
        pair = squash + _leet_squash(words[i + 1]) \
            if i + 1 < len(words) else ""
        if squash in _SECRET_WORDS or pair in _SECRET_WORDS:
            step = 2 if pair in _SECRET_WORDS \
                and squash not in _SECRET_WORDS else 1
            out.extend(words[i:i + step])
            j = i + step
            # "Authorization Basic X": the scheme word is
            # not the secret; the value after it is.
            if squash == "author1zat1on" and j < len(words) \
                    and _leet_squash(words[j]) in (
                        "bas1c", "bearer", "d1gest"):
                out.append(words[j])
                j += 1
            if j < len(words) and words[j]:
                out.append("<redacted>")
                j += 1
            i = j
        else:
            out.append(word)
            i += 1
    return " ".join(out)


def _secret_key(key) -> bool:
    if not isinstance(key, str):
        return False
    squash = _leet_squash(str.__str__(key))
    return any(word in squash for word in _SECRET_KEY_WORDS)


def _canon_id(value) -> str:
    # Homoglyph/case/space/numeric respellings are one
    # identity (jrnl8b: homoglyph id double-counted).
    if isinstance(value, float) and math.isfinite(value) \
            and float.__float__(value).is_integer():
        return str(int(float.__float__(value)))
    text = unicodedata.normalize(
        "NFKC", str.__str__(value) if isinstance(value, str)
        else str(value))
    match = re.fullmatch(r"\+?([0-9]{1,19})(?:\.0+)?",
                         text.strip())
    if match:
        return str(int(match.group(1)))
    return "".join(_canon(text).split())


def _plain(value, depth=0):
    """Stored-items snapshot + secret redaction for journaled
    blocks: deepcopy preserved a lying dict subclass and
    secret strings verbatim (jrnl7b)."""
    if isinstance(value, dict):
        if depth > 5:
            return {}
        # A secret-named key's VALUE is the secret, however
        # innocuous it reads alone (jrnl8b).
        return {(str.__str__(k) if isinstance(k, str) else k):
                ("<redacted>" if _secret_key(k)
                 and v is not None else _plain(v, depth + 1))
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
        clean_direction = (
            int.__int__(direction)
            if isinstance(direction, int)
            and not isinstance(direction, bool)
            and int.__int__(direction) in (1, -1) else 0)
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
            "bar_ts": (str.__str__(bar_ts)
                       if isinstance(bar_ts, str) else
                       str(int.__int__(bar_ts))
                       if isinstance(bar_ts, int) else
                       str(float.__float__(bar_ts))
                       if isinstance(bar_ts, float) else None)
                      if isinstance(bar_ts, (str, int, float))
                      and not isinstance(bar_ts, bool) else None,
            "entry": _exact_num(entry),
            "stop": _exact_num(stop),
            # Stored members win (jrnl9b): a list subclass
            # whose __iter__ claims [999] over stored targets
            # journaled the claim, not the stored evidence.
            "targets": [n for n in (
                        _exact_num(x) for x in (
                            list.__getitem__(targets, slice(None))
                            if isinstance(targets, list) else
                            tuple.__getitem__(targets, slice(None))))
                        if n is not None]
                       if isinstance(targets, (list, tuple)) else [],
            "factors": _plain(
                        list.__getitem__(factors, slice(None))
                        if isinstance(factors, list) else
                        list(tuple.__getitem__(
                            factors, slice(None))))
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
                # Provider output is untrusted journal data:
                # snapshot + redact like every other block.
                record["shared_evidence"] = _plain(provider(
                    direction=clean_direction,
                    playbook=_label(playbook),
                    entry=_exact_num(entry), bar_ts=bar_ts,
                    context=_plain(context or {})))
            except Exception as exc:  # observational failure never blocks a signal
                record["shared_evidence"] = {
                    "status": "unavailable",
                    "reason_code": "shared_evidence.provider_error",
                    "error": _redact_text(
                        f"{type(exc).__name__}: {exc}")[:300],
                    "execution_gate": False,
                }
        return journal.append(record)
    except Exception:
        return {}


_MAX_SIGNALS = 100_000


def signal_records(records: list[dict]) -> list[dict]:
    """All structured signal records in a journal read."""
    if isinstance(records, (str, bytes, dict)) or records is None \
            or not hasattr(records, "__iter__"):
        return []
    # Stored members win over a lying list/tuple subclass
    # __iter__ (jrnl9b: stored gated loss, iterated accepted).
    if isinstance(records, list):
        records = list.__getitem__(records, slice(None))
    elif isinstance(records, tuple):
        records = list(tuple.__getitem__(records, slice(None)))
    out = []
    seen_count = 0
    try:
        iterator = iter(records)
    except (Exception, SystemExit):  # noqa: BLE001
        return [{"type": "signal", "playbook": "?",
                 "decision": "?", "_respelled": True}]
    while True:
        try:
            r = next(iterator)
        except StopIteration:
            break
        except (Exception, SystemExit):  # noqa: BLE001
            # Torn/forged stream: named unknown, never a
            # crash or a clean accepted-only summary.
            out.append({"type": "signal", "playbook": "?",
                        "decision": "?", "_respelled": True})
            break
        seen_count += 1
        if seen_count > _MAX_SIGNALS:
            # Cap names its cut (jrnl9b): late dissent beyond
            # the cap is unknown, never silently dropped.
            out.append({"type": "signal", "playbook": "?",
                        "decision": "?", "_respelled": True})
            break
        if not isinstance(r, dict):
            continue
        plain = _plain(r)
        rtype = plain.get("type")
        if rtype == "signal":
            out.append(plain)
        elif isinstance(rtype, str) \
                and _leet_squash(rtype) == _leet_squash(
                    "signal"):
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
                               "reason_code", "floor_verdict")) \
                or any(isinstance(k, str)
                       and str.__str__(k) not in (
                           "type", "playbook", "decision",
                           "signal_id", "reason", "bar_ts",
                           "reason_code", "floor_verdict")
                       and _leet_squash(str.__str__(k)) in {
                           _leet_squash(v) for v in (
                               "type", "playbook", "decision",
                               "signal_id", "reason", "bar_ts",
                               "reason_code", "floor_verdict")}
                       for k in r):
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
        # One instant, any stamp spelling (Z vs +00:00).
        raw_ts = r.get("bar_ts")
        ts_key = str(raw_ts or "")
        if isinstance(raw_ts, str):
            try:
                from datetime import datetime, timezone
                parsed = datetime.fromisoformat(
                    raw_ts.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(
                        tzinfo=timezone.utc)
                ts_key = parsed.astimezone(
                    timezone.utc).isoformat()
            except ValueError:
                pass
        if isinstance(sid, (str, int, float)) \
                and not isinstance(sid, bool) and str(sid):
            key = (_canon_id(sid), _canon_id(pb), dec,
                   r.get("reason") if isinstance(
                       r.get("reason"), str) else "",
                   ts_key)
        else:
            # Identityless exact re-emit (alias or copy) is
            # one signal, not a minted second sample.
            try:
                key = ("idless", repr(sorted(
                    (str(k), repr(v))
                    for k, v in r.items())))
            except Exception:  # noqa: BLE001
                key = None
        if key is not None:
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
