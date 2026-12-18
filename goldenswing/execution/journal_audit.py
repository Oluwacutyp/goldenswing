"""Journal auditability helpers (owner, 2026-10-26).

The 2026-10-26 assessment read exposed three ways a MARKET
ASSESSMENT could mislead without lying: a record with no
evaluation timestamp ("evaluated not recorded"), a record with
no freshness measurement, and an observed candidate whose only
refusal explanation was the outcome code
``path.trigger_not_fired`` — an outcome, not the trigger
decision itself.  This module is the pure, testable core of
the fix.  It decides nothing and changes no order path; it
only computes the audit facts every evaluation record must
carry so the renderer can print them truthfully:

- FRESHNESS: seconds from the last CLOSED bar's close to the
  evaluation clock, per timeframe period — the same basis the
  QM routes already use (last bar + one period, tick clock
  preferred, wall clock fallback).  A market-closed feed is
  not "stale" by this measure alone; the number is reported
  and the calendar verdict lives in freshness_line / the
  market-hours gate.  ``None`` means unmeasurable (no bar, no
  clock, unknown timeframe) — never 0.0 by default, because
  0.0 reads as "just now".
- SOURCE: only ``live_close`` and ``trigger_path`` evaluations
  are live decisions.  ``warmup_scan``, ``replay`` and
  ``backfill`` are analytical records: they describe what a
  scan saw on historical bars and can never be mistaken for a
  live decision, whatever verdict they carry.
- TRIGGER DECISION: for a scheduled-scan candidate, the
  complete, checkable account of why no order followed: the
  scan route holds no order authority by design, the scan
  does NOT run the h1_trigger streaming evaluation (so it
  cannot claim that evaluation fired or failed — only that
  this scan is not it), the source eligibility, and the
  detector's own facts (the signal's live_context, with bar
  indices mapped to timestamps when a frame is given).
  For roster playbooks the detector facts ARE the trigger
  predicates in substance: e.g. inversion fires exactly when
  a gap formed, closed through, and was retested without a
  reclaim — those indices, on the record, are the predicate
  outcomes.  What the scan cannot supply is the streaming
  trigger-path verdict for the same instance; the block says
  so instead of inventing it.
"""
from __future__ import annotations

import datetime
import math
import re
import unicodedata

#: Bar period in seconds per timeframe (MT5 clock: a bar's
#: close is its open timestamp + one period).
TF_PERIOD_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
    "W1": 604800,
    "MN1": 2592000,
}

#: Sources whose evaluations are live decisions.
LIVE_DECISION_SOURCES = ("live_close", "trigger_path")

#: Sources that are analytical records only, with the note the
#: renderer prints for each.
NON_LIVE_SOURCE_NOTES = {
    "warmup_scan": "startup scan over historical bars — "
                   "analytical only, never routed to orders",
    "replay": "replay evaluation — analytical only, never "
              "routed to orders",
    "backfill": "backfill evaluation — analytical only, "
                "never routed to orders",
}



# Confusable homoglyphs / leet / encoded respellings (journal8a):
# audit facts and identity fields must not display as a different
# fact, route, source or secret key than they are.
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0455": "s",
    "\u0456": "i", "\u0458": "j", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0405": "S",
    "\u0406": "I", "\u0408": "J",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u03c9": "w", "\u03b2": "b",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z",
}
_ENCODED_RE = re.compile(
    r"%[0-9a-fA-F]{2}|&#[xX]?[0-9a-fA-F]+;"
    r"|\\u[0-9a-fA-F]{4}|\\x[0-9a-fA-F]{2}")
_LEET = {"0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s"}


def _has_confusable(text) -> bool:
    return any(c in _CONFUSABLES for c in text)


def _decode_encoded(text: str) -> str:
    def pct(m):
        return chr(int(m.group(0)[1:], 16))
    def ent(m):
        body = m.group(0)[2:-1]
        try:
            return chr(int(body[1:], 16) if body[:1] in "xX"
                       else int(body))
        except (ValueError, OverflowError):
            return m.group(0)
    text = re.sub(r"%[0-9a-fA-F]{2}", pct, text)
    text = re.sub(r"&#[xX]?[0-9a-fA-F]+;", ent, text)
    text = re.sub(r"\\u([0-9a-fA-F]{4})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\x([0-9a-fA-F]{2})",
                  lambda m: chr(int(m.group(1), 16)), text)
    return text


def _skeleton(text: str) -> str:
    folded = unicodedata.normalize("NFKC", _decode_encoded(text))
    folded = "".join(_CONFUSABLES.get(c, c) for c in folded)
    folded = "".join(_LEET.get(c, c) for c in folded.casefold())
    return "".join(c for c in folded if c not in "._- ")


_SECRET_KEY_EXACT = {
    "token", "auth", "bearer", "password", "passwd", "secret",
    "apikey", "privatekey", "accesstoken", "refreshtoken",
    "fencingtoken", "authorization", "credential", "credentials",
    "clientsecret", "sessionkey", "encryptionkey", "signingkey",
    "secretkey", "sharedsecret", "jwt", "cookie", "setcookie",
}
# Compound shapes (journal9a): "api_key_value", "bearer_token"
# and "client_secret_value" carry the secret marker mid-key,
# where exact/suffix matching never saw it and the plain value
# reached durability.
_SECRET_KEY_MARKERS = (
    "password", "passwd", "apikey", "privatekey", "accesstoken",
    "refreshtoken", "fencingtoken", "bearertoken", "sessiontoken",
    "authtoken", "authorization", "credential", "secret",
    "tokenvalue", "cookie", "jwt")
_SECRET_KEY_ALLOW = {
    "tokenversion", "tokencount", "tokentype", "tokenid",
    "tokenname", "secretnote", "passwordhint"}
_SECRET_VALUE_RE = re.compile(
    r"(?:Bearer|Basic)\s+\S+|sk[-_][A-Za-z0-9_-]{8,}"
    r"|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"
    r"|://[^/\s:@]+:[^/\s@]+@"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def _is_secret_key(key: str) -> bool:
    squashed = "".join(c for c in _skeleton(key) if c.isalnum())
    if squashed in _SECRET_KEY_ALLOW:
        return False
    if squashed.startswith("secretary"):
        return False
    return squashed in _SECRET_KEY_EXACT or any(
        marker in squashed for marker in _SECRET_KEY_MARKERS)

def _clean_text(value, cap: int) -> str:
    """Plain text snapshot: no subclass lie, no lone surrogate,
    no control / bidi / zero-width formatting characters."""
    # Slice the STORED string before encoding (journal9a):
    # encoding a megabyte fact whole to keep 512 chars was
    # the budget the cap was supposed to enforce.
    plain = str.encode(
        str.__str__(value)[:cap], "utf-8", "replace").decode(
        "utf-8", "replace")
    return "".join(
        c if ord(c) >= 32 and ord(c) != 127
        and unicodedata.category(c) not in ("Cf", "Zl", "Zp")
        else " " for c in plain)


def _fact_key_ok(key) -> bool:
    # Exact str, bounded, no control/formatting respelling, and
    # never the reserved generated "<name>_idx_ts" twin namespace:
    # a supplied twin overwrote the frame-mapped timestamp.
    return (type(key) is str and len(key) <= 128
            and not _has_confusable(key)
            and not _ENCODED_RE.search(key)
            and not _skeleton(key).endswith("idxts")
            and not key.endswith("_idx_ts")
            and not any(ord(c) < 32 or ord(c) == 127
                        or 0xD800 <= ord(c) <= 0xDFFF
                        or unicodedata.category(c)
                        in ("Cf", "Zl", "Zp") for c in key))


def _measurable_ts(value) -> bool:
    """A timestamp shape carrying a time of day.  Epoch numbers
    read as nanoseconds and date-only stamps as midnight — both
    rendered an unmeasured feed 0.0s fresh (journal6b)."""
    if isinstance(value, (bool, int, float)):
        return False
    if isinstance(value, datetime.date) and not isinstance(
            value, datetime.datetime):
        return False
    if isinstance(value, str):
        # Bounded plain ASCII (journal8a): truncation dropped a
        # padded string's UTC offset, fullwidth digits parsed as
        # a date, and a NUL separator was cleaned into a space.
        if len(value) > 64 or not value.isascii() or any(
                ord(c) < 32 or ord(c) == 127 for c in value):
            return False
        text = value.strip()
        # Date AND time (journal7a): a time-only stamp ("12:00")
        # parsed as today and read 0.0s fresh; a date-only stamp
        # parsed as midnight (journal6b).  Neither measures age.
        has_date = re.search(
            r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}",
            text) is not None
        has_time = re.search(
            r"\d{1,2}:\d{2}|T\d{2}(?::|Z|[+-]|$)",
            text) is not None
        return has_date and has_time
    if isinstance(value, datetime.datetime):
        return True
    # numpy datetime64 bars are a real caller shape; every other
    # object (Decimal epoch, printable evil) is unmeasurable.
    return type(value).__module__ == "numpy" \
        and type(value).__name__ == "datetime64"


def freshness_seconds(now, last_bar_ts, timeframe) -> float | None:
    """Seconds from the last closed bar's close to ``now``.

    ``last_bar_ts`` is the bar's OPEN timestamp; its close is
    open + one period of ``timeframe``.  Returns ``None`` when
    the measurement cannot be made (missing clock, missing
    bar, unknown timeframe) — an unmeasured feed must not
    render as fresh.
    """
    if type(timeframe) is not str:
        return None
    period = TF_PERIOD_SECONDS.get(timeframe.upper())
    if period is None or now is None or last_bar_ts is None \
            or not _measurable_ts(now) \
            or not _measurable_ts(last_bar_ts):
        return None
    try:
        import pandas as pd

        def _stamp(value):
            if isinstance(value, str):
                return pd.Timestamp(value.strip())
            if isinstance(value, datetime.datetime):
                # Stored fields + ONE utcoffset call (journal8a):
                # a flipping tzinfo / lying subclass property
                # must not move the measurement between reads.
                tz = datetime.datetime.tzinfo.__get__(value)
                plain = datetime.datetime(
                    datetime.datetime.year.__get__(value),
                    datetime.datetime.month.__get__(value),
                    datetime.datetime.day.__get__(value),
                    datetime.datetime.hour.__get__(value),
                    datetime.datetime.minute.__get__(value),
                    datetime.datetime.second.__get__(value),
                    datetime.datetime.microsecond.__get__(value))
                if tz is None:
                    return pd.Timestamp(plain)
                offset = tz.utcoffset(plain)
                if offset is None:
                    return pd.Timestamp(plain)
                if not isinstance(offset, datetime.timedelta):
                    return None
                # Exact stored offset: a timedelta subclass
                # with lying __abs__/__rsub__ moved the stamp.
                offset = datetime.timedelta(
                    days=datetime.timedelta.days.__get__(offset),
                    seconds=datetime.timedelta.seconds.__get__(
                        offset),
                    microseconds=datetime.timedelta
                    .microseconds.__get__(offset))
                if abs(offset) >= datetime.timedelta(days=1):
                    return None
                return pd.Timestamp(
                    plain - offset).tz_localize("UTC")
            return pd.Timestamp(value)

        now_ts = _stamp(now)
        bar_ts = _stamp(last_bar_ts)
        if now_ts is None or bar_ts is None:
            return None
        # NaT arithmetic yields NaN and max(0.0, nan) read as
        # 0.0 — an unmeasured feed rendered "just now".
        if pd.isna(now_ts) or pd.isna(bar_ts):
            return None
        if now_ts.tzinfo is None:
            now_ts = now_ts.tz_localize("UTC")
        if bar_ts.tzinfo is None:
            bar_ts = bar_ts.tz_localize("UTC")
        close_ts = bar_ts + pd.Timedelta(seconds=period)
        seconds = (now_ts - close_ts).total_seconds()
        if not math.isfinite(seconds):
            return None
        if seconds < -period:
            # Close more than a full period in the future is
            # a forged/skewed bar, not "just now": clamping
            # rendered a year-future bar fresh (journal5a).
            return None
        return max(0.0, seconds)
    except Exception:
        return None


def is_live_decision_source(source) -> bool:
    """True only for evaluations that are live decisions."""
    # Exact str: a subclass with lying __eq__ read as live.
    return type(source) is str \
        and source in LIVE_DECISION_SOURCES


def source_note(source) -> str | None:
    """The analytical-only note for a non-live source, else None."""
    return (NON_LIVE_SOURCE_NOTES.get(source)
            if type(source) is str else None)


def _clean_facts(ctx, frame=None) -> dict:
    """Scalar journal facts from a mapping, injection-safe."""
    if not isinstance(ctx, dict):
        return {}
    # dict.items reads real storage: a lying subclass __iter__ /
    # __getitem__ / items() fabricated facts (journal6b).
    # Non-scalar values are filtered BEFORE the cap: 64 nested
    # junk keys alphabetically first hid every real fact.
    # Budget (journal9a): an unbounded context materialized
    # every candidate before the 64-key cap applied.  Past
    # the scan budget the facts fail closed to {} rather
    # than a partial, misleading subset.
    candidates = {}
    for scanned, (key, value) in enumerate(
            list(dict.items(ctx)), 1):
        if scanned > 100_000:
            return {}
        if _fact_key_ok(key) and (
                value is None
                or isinstance(value, (bool, int, float, str))):
            candidates[key] = value
    facts: dict = {}
    seen_skeletons: set = set()
    # Sorted walk, not nsmallest(64) (journal9a): 64 skeleton
    # twins alphabetically first hid every real fact behind
    # the cap; twins now consume no fact slot.
    for key in sorted(candidates):
        skeleton = _skeleton(key)
        if skeleton in seen_skeletons:
            continue  # leet/respelled twin of an earlier fact
        seen_skeletons.add(skeleton)
        value = candidates[key]
        if _is_secret_key(key):
            facts[key] = "[redacted]"
            if len(facts) >= 32:
                break
            continue
        if isinstance(value, bool):
            facts[key] = value
        elif isinstance(value, int):
            # Plain snapshot bypassing subclass lies; numpy
            # ints are not int subclasses and stay dropped.
            plain = int.__int__(value)
            facts[key] = plain if abs(plain) <= 10 ** 15 else None
        elif isinstance(value, float):
            plain = float.__float__(value)
            facts[key] = (plain + 0.0 if plain == 0 else plain) \
                if math.isfinite(plain) else None
        elif isinstance(value, str):
            cleaned = _clean_text(value, 512)
            facts[key] = ("[redacted]"
                          if _SECRET_VALUE_RE.search(cleaned)
                          else cleaned)
        elif value is None:
            facts[key] = None
        if isinstance(value, int) and not isinstance(value, bool) \
                and key.endswith("_idx") and frame is not None \
                and len(facts) < 32:
            try:
                if 0 <= int.__int__(value) < len(frame):
                    # Index labels are data too: a forged frame
                    # label carried newlines/huge text raw.
                    facts[key + "_ts"] = _clean_text(
                        str(frame.index[int.__int__(value)]), 512)
            except Exception:
                pass
        if len(facts) >= 32:
            break
    return facts


def detector_facts(signal, frame=None) -> dict:
    """The detector's own facts for one signal, as plain scalars.

    From the signal's ``live_context``: numbers, strings and
    booleans pass through; bar-index keys (``*_idx``) gain a
    timestamp twin (``*_ts``) mapped through ``frame`` when the
    index is in range.  Nested structures are dropped — a
    journal fact must be readable, not a dump.  Returns {} when
    the signal carries no live_context.
    """
    try:
        # No `or {}`: a lying __bool__ hid real facts, and a
        # raising property crashed the scan (journal6b).
        ctx = getattr(signal, "live_context", None)
    except Exception:  # noqa: BLE001 — degenerate property
        return {}
    if not isinstance(ctx, dict):
        return {}
    return _clean_facts(ctx, frame)


def trigger_decision_block(*, route: str, source: str,
                           reason_code: str | None,
                           detector_facts: dict | None) -> dict:
    """The complete trigger account for a scheduled-scan candidate.

    The scan route never orders: that is the first fact, not a
    footnote.  The second fact is the scan's own limit — it did
    not run the trigger-path streaming evaluation on the
    playbook's own trigger clock, so it records no verdict for
    it.  A reader who wants the streaming verdict finds it on
    the trigger record for the same playbook + instance, never
    inferred from this scan.  The candidate IS registered as a
    live setup instance by the scan (owner order 2026-11-25/27:
    nothing shadowed) — the trigger path routes it, the scan
    itself never orders.
    """
    def _text(value):
        if not isinstance(value, str):
            return None
        # Stored snapshot + length (journal9a): a subclass
        # lying about __len__ truncated a 300-char route into
        # a displayed identity it is not; overlong identity
        # text is refused, never truncated into another.
        plain = str.__str__(value)
        if len(plain) > 256 or _has_confusable(plain) \
                or _ENCODED_RE.search(plain):
            # A homoglyph route/source displays as the live
            # identity it is not (journal8a).
            return None
        return _clean_text(plain, 256)

    authority = ("none — scheduled scan: the scan observes, "
                 "journals and registers the candidate as a live "
                 "setup; only the trigger-path streaming "
                 "evaluation on the playbook's own trigger clock "
                 "can route it to orders")
    if type(source) is str and source == "live_close":
        eligibility = ("live-close scan — the candidate is "
                       "registered live; order authority belongs "
                       "to the trigger path (see above)")
    else:
        eligibility = (source_note(source) or
                       f"source {_text(source)!r} — analytical record")
    return {
        "route": _text(route),
        "order_authority": authority,
        "source": _text(source),
        "source_is_live_decision": is_live_decision_source(source),
        "source_eligibility": eligibility,
        "trigger_path_evaluated_by_this_scan": False,
        "trigger_path_note": (
            "this scan does not run the trigger-path streaming "
            "evaluation and records no verdict for it — it "
            "neither fired nor failed here.  Execution requires "
            "the streaming instance to emit the same instance "
            "on a live close; that verdict, if any, lives on "
            "the trigger record for the same playbook and "
            "instance key"),
        "reason_code": _text(reason_code),
        # Sanitized, never a shallow copy: caller-supplied
        # NaN / nested / huge-key facts rode the block raw.
        "detector_facts": (_clean_facts(detector_facts)
                           if isinstance(detector_facts, dict)
                           else {}),
    }
