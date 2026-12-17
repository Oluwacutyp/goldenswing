"""News calendar + news-adaptive execution for the live engine.

The live engine previously had NO news awareness at all (the only
news-adjacent code was a spike detector in ``live/regime.py`` and
NFP-day flags in the GOD-CE backtest indicators — neither pauses
entries).  This module is the engine's single news source:

- :class:`NewsCalendar` fetches the ForexFactory this-week calendar
  (high-impact events only), caches it for 24h, and falls back to a
  synthetic NFP schedule (first Friday of the month, 08:30 ET) when
  the fetch fails.  Only successful, COVERING fetches are cached —
  a fallback result is never cached for a day (the owner's bot
  cached the fallback, which hides real events); retries are
  bounded (floored, never per-tick) so a network outage cannot
  turn every tick/order-path read into a blocking fetch.  A
  calendar whose every event is fully past is last week's
  calendar — stale, never served as current.
- Coverage (feed4 lane): a partial / future-only /
  stale+future-junk payload is a FAILED fetch, not a calendar.
  Covering means the USD high-impact events sit inside the
  current week (no event older than ~8d or beyond ~8d, the last
  event no older than a day, the first no more than ~2d out) —
  or, for a full FF-shaped payload, the raw rows themselves span
  the week to its Friday end, which proves coverage even when
  the week's first USD print is days out.  Non-covering payloads
  are never cached in memory or on disk, and a poisoned disk
  cache is not served.
- Unknown is distinct from quiet (feed4 lane): when no covering
  calendar is known, ``execution_state`` reads regime
  ``UNKNOWN`` with ``degraded=True`` (``paused`` stays False —
  unknown is not a news window, and the compat fields keep their
  shape), the synthetic-NFP fallback included.  A last-known
  calendar served past its TTL / during revalidation reads
  NORMAL-or-window with ``degraded=True`` and status ``STALE``.
  ``calendar_status()`` exposes the same distinction for
  ``next_extreme_event`` readers: None + UNKNOWN is blindness,
  None + OK is a known-quiet week.
- The fetch never holds the lock (feed4 lane): one fetch in
  flight, concurrent reads serve last-known / fallback at once,
  and an expired-but-usable calendar revalidates in the
  background (stale-while-revalidate).  The default fetch caps
  the response size.
- :meth:`NewsCalendar.execution_state` is what the order path uses:
  inside a high-impact window ``[event-15m, event+45m]`` new entries
  are PAUSED (the owner's window).  Management of already-open
  positions is never paused — the runner only consults this on
  the entry path.

Deliberate non-applications (structural, not oversight):

- The owner's bot also scales SL/TP by ATR multiples in news
  regimes.  This engine's SL/TP are STRUCTURAL (POI invalidation /
  liquidity pools) and R is measured on them — rescaling them by a
  news multiple would corrupt the measured R.  Only the pause is
  applied.
- The owner's bot also has an ``order_mode`` per news regime
  (market / limit_snipe / smart).  This engine already picks the
  order type by setup (``select_order_type``) — a second
  order-mode system is not bolted on.
"""
from __future__ import annotations

import html
import json
import math
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from ..finite import finite_or
from ..state_io import atomic_write_json

FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

#: Pause window around each high-impact event (owner's window).
NEWS_BEFORE_MIN = 15
NEWS_AFTER_MIN = 45
#: Cache TTL for a successful calendar fetch.
NEWS_CACHE_TTL_SEC = 86400
#: Minimum seconds between fetch attempts after a failed / empty /
#: stale / non-covering fetch (bounded retry — never per-tick,
#: never a day).
NEWS_RETRY_SEC = 900.0
#: Floors (feed4 lane): retry_sec=0 / a tiny TTL turned every
#: order-path read into a network fetch.  Config below the floor
#: is clamped up, never honoured as a hammer.
NEWS_MIN_RETRY_SEC = 60.0
NEWS_MIN_CACHE_TTL_SEC = 3600.0
NEWS_MAX_CACHE_TTL_SEC = 7 * 86400.0
NEWS_MAX_RETRY_SEC = 3600.0
#: Response-size cap for the default fetch: the FF this-week JSON
#: is tens of KB; an unbounded resp.read() let a hostile / broken
#: endpoint stream the order path out of memory.
NEWS_MAX_RESPONSE_BYTES = 1_000_000
#: Coverage bounds (feed4 lane): a covering calendar's events sit
#: inside the current week.
NEWS_COVER_PAST_DAYS = 8.0
NEWS_COVER_FUTURE_DAYS = 8.0
NEWS_COVER_LAST_EVENT_MAX_AGE_DAYS = 1.0
NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS = 2.0
#: A raw payload with at least this many rows is FF-shaped; its
#: raw span (all impacts/countries) is coverage evidence.
NEWS_FULL_PAYLOAD_ROWS = 20
#: Corrupt-payload ceilings (feed4 lane): real USD high-impact
#: density is a handful a day, extremes at most a few.  Beyond
#: these the payload is corrupt — fallback, never cap-and-serve
#: (the 12/day density cap still applies inside _clean_events
#: for payloads under the ceiling).
NEWS_MAX_HIGH_PER_DAY = 20
NEWS_MAX_EXTREME_PER_DAY = 6
NEWS_MAX_RAW_ROWS = 1000
#: Titles that make an event EXTREME.  ForexFactory's REAL
#: vocabulary (feed2 lane): the old list ("NFP", "Rate Decision")
#: never matched FF's "Non-Farm Employment Change" / "Federal
#: Funds Rate", so real NFP and every rate decision were never
#: extreme — pre-print securing and reaction never fired.
EXTREME_TITLES = ("NFP", "Non-Farm Employment Change", "CPI",
                  "FOMC", "Federal Funds Rate", "Rate Decision",
                  "Core CPI",
                  # intel8a: the same prints under their full /
                  # respelled names were merely HIGH, so the
                  # pre-print and reaction rules never fired.
                  "Non Farm Employment Change",
                  "Nonfarm Employment Change",
                  "Non-Farm Payrolls", "Nonfarm Payrolls",
                  "Consumer Price Index",
                  "Federal Open Market Committee")
#: Currencies whose high-impact prints pause gold entries.
#: FF rows carry ``country`` (the currency); it was dropped, so
#: every currency's prints paused gold (~15-25/wk) and a GBP CPI
#: read EXTREME and shadowed the USD print.  Foreign prints are
#: context, never a pause.
PAUSE_COUNTRIES = frozenset({"USD"})
#: Country vocabulary drift (feed4 lane): the same USD print
#: labelled US / USA / U.S. was dropped as foreign.
_COUNTRY_ALIASES = {
    "US": "USD", "USA": "USD", "USD": "USD", "840": "USD",
    "UNITEDSTATES": "USD", "UNITEDSTATESOFAMERICA": "USD",
    "USDOLLAR": "USD", "AMERICA": "USD",
}
#: Zero-width / BOM / soft-hyphen characters that vocabulary
#: drift hides inside "High" / "CPI" / "USD" (feed4 lane).
#: intel8a: bidi controls, word joiner and variation selectors
#: hid the same way ("HIGH\u200e" dropped the row).
_ZW_TABLE = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\ufeff\u00ad\u200e\u200f\u2060"
             "\u202a\u202b\u202c\u202d\u202e"
             "\u2066\u2067\u2068\u2069"), None)
_ZW_TABLE.update({cp: None for cp in range(0xFE00, 0xFE10)})
#: Cyrillic/Greek lookalikes + dotless-i (intel8a): "UЅD" /
#: "Hıgh" / "CΡI" are the same vocabulary, respelled.
_CONFUSABLES = str.maketrans({
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X", "Ѕ": "S",
    "І": "I", "Ј": "J", "а": "a", "е": "e", "о": "o", "р": "p",
    "с": "c", "х": "x", "ѕ": "s", "і": "i", "ј": "j",
    "Α": "A", "Β": "B", "Ε": "E", "Η": "H", "Ι": "I", "Κ": "K",
    "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T", "Χ": "X",
    "Ζ": "Z", "ο": "o", "ρ": "p", "ı": "i", "ſ": "s",
    "\u2212": "-", "\u2010": "-", "\u2011": "-",
})
#: Stored titles are rendered into journals / Telegram: cap the
#: length and strip control/markdown payload (intel8a).
NEWS_MAX_TITLE_CHARS = 160
_ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class NewsEvent:
    title: str
    time: datetime  # aware, UTC
    impact: str = "high"
    country: str = "USD"


@dataclass(frozen=True)
class NewsExecution:
    paused: bool
    # NORMAL | HIGH_VOL_NEWS | EXTREME_NEWS | UNKNOWN
    regime: str
    event_title: str | None = None
    #: True when the calendar behind this read is not a fresh
    #: covering fetch (UNKNOWN fallback or STALE last-known).
    degraded: bool = False
    #: OK | STALE | UNKNOWN — the calendar's own state.
    calendar_status: str = "OK"
    #: Why degraded (fetch_failed / zero_high_impact_rows /
    #: non_covering_* / corrupt_payload_flood / ...), "" when OK.
    detail: str = ""


#: Word-boundary extreme matching: bare substring fired EXTREME
#: on "CPIndex", "Scpi" and "Rate Decisionx" (feed3 lane).
#: Boundaries are alphanumeric edges, so "CPI m/m", "Core CPI",
#: "FOMC Statement" and "Interest Rate Decision" still match,
#: while "Core PCE ..." / "Non-Farm Payroll" stay HIGH.
def _plain_str(value) -> str | None:
    """Plain str from str/bytes, bypassing subclass overrides
    (a forged str whose translate() raises must read as its
    characters, never poison the calendar — intel8a)."""
    try:
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).decode("utf-8", "replace")
        if isinstance(value, str):
            return str.__str__(value)
    except Exception:  # noqa: BLE001 — forged object, absent
        return None
    return None


def _fold_text(value) -> str:
    """Vocabulary folding for MATCHING: NFKC (fullwidth ->
    ASCII), confusables, invisibles, combining marks."""
    text = _plain_str(value)
    if text is None:
        return ""
    # Encoded identities (intel9a): "&#72;igh" / "%43%50%49" are
    # the same vocabulary, encoded — decode before matching.
    if "&" in text:
        text = html.unescape(text)
    if "%" in text and len(text) <= 512:
        text = urllib.parse.unquote(text)
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_ZW_TABLE).translate(_CONFUSABLES)
    # Every format/invisible character (tag payloads U+E00xx,
    # arabic letter mark, ...) hides vocabulary the same way
    # the enumerated zero-widths did (intel9a).
    text = "".join(ch for ch in text
                   if unicodedata.category(ch) != "Cf")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text
                   if not unicodedata.category(ch).startswith("M"))
    return unicodedata.normalize("NFC", text)


_EXTREME_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    + "|".join(r"[\s\-_/]+".join(
        re.escape(part) for part in re.split(r"[\s\-]+", key))
        # Plural multiword prints are the same print ("Rate
        # Decisions"); acronym plurals stay out ("NFPS" is a
        # different token, feed3 boundary — intel9a).
        + ("s?" if re.search(r"[\s\-]", key) else "")
        for key in EXTREME_TITLES)
    + r")(?![A-Za-z0-9])",
    re.IGNORECASE)

_LEET = str.maketrans({"0": "O", "1": "I", "3": "E", "4": "A",
                       "5": "S", "7": "T", "@": "A", "$": "S",
                       "|": "I", "!": "I"})
_SECRET_RE = re.compile(
    r"(?i)\b(?:sk[-_][A-Za-z0-9_-]{6,}|ghp_[A-Za-z0-9]{6,}"
    r"|AKIA[A-Z0-9]{6,}|xox[baprs]-[A-Za-z0-9-]{6,}"
    r"|bearer\s+[A-Za-z0-9._-]{6,})")

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b.")


def _norm_text(value) -> str:
    """Stored title: plain, control/ANSI/bidi/markdown payload
    stripped, length capped (intel8a — a 100KB title with an
    escape sequence and a markdown link rode verbatim into
    journals and Telegram renders)."""
    text = _plain_str(value)
    if text is None:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = _ANSI_RE.sub(" ", text.translate(_ZW_TABLE))
    text = "".join(
        ch if unicodedata.category(ch) not in
        ("Cc", "Cf", "Zl", "Zp") else " "
        for ch in text)
    # A credential pasted into a title must not ride into
    # journals/Telegram renders (intel9a).
    text = _SECRET_RE.sub("[redacted]", text)
    text = re.sub(r"[\[\](){}<>`\\*_~#|]", " ", text)
    return " ".join(text.split())[:NEWS_MAX_TITLE_CHARS].strip()


def _is_extreme(title) -> bool:
    folded = _fold_text(title)
    if not folded:
        return False
    # Dash variants are word separators, not glue:
    # "Non–Farm" / "Rate-Decision" are the same print.
    folded = re.sub(r"[\u2010-\u2015]", "-", folded)
    if _EXTREME_RE.search(folded):
        return True
    # Leet / dotted-acronym respellings (intel9a): "CP1",
    # "CPl", "C.P.I." are the same print.  The leet fold is a
    # second matching pass only — stored titles stay honest.
    leet = folded.translate(_LEET)
    leet = re.sub(r"\b(?:[A-Za-z]\.){2,}[A-Za-z]?\b",
                  lambda m: m.group(0).replace(".", ""), leet)
    leet = re.sub(r"(?i)\bCPL\b", "CPI", leet)
    return bool(_EXTREME_RE.search(leet))


def _is_high_impact(value) -> bool:
    """Impact vocabulary: "High", "High Impact", "high-impact",
    zero-width/fullwidth drift, the red folder, numeric 3 — all
    the same print.  "Holiday" / "Medium" / "Low" never pause.
    intel9a: leet ("H1gh"), bracketed/emoji dress ("(High)",
    red circle, "red folder"), encoded forms, and Decimal /
    Fraction / numpy 3 are the same print too."""
    if isinstance(value, bool):
        return False
    if not isinstance(value, (str, bytes, bytearray)):
        return finite_or(value, -1.0) == 3.0
    text = _fold_text(value).strip().lower()
    if "🔴" in text:
        return True
    text = text.strip(" .!,()[]{}<>*_~#|")
    if any(ch.isalpha() for ch in text):
        text = text.translate(_LEET).lower()
    text = text.strip(" .!,()[]{}<>*_~#|")
    text = " ".join(re.split(r"[\s\-_/;:]+", text))
    return text in ("high", "high impact", "red", "red folder",
                    "3", "3.0", "iii")


def _norm_country(value) -> str | None:
    if isinstance(value, bool):
        return None
    if not isinstance(value, (str, bytes, bytearray)):
        num = finite_or(value, -1.0)
        return "USD" if num == 840.0 else None
    text = _fold_text(value).strip().upper()
    # Flag emoji are regional-indicator pairs: 🇺🇸 == "US".
    flags = "".join(
        chr(ord(ch) - 0x1F1E6 + ord("A")) for ch in text
        if 0x1F1E6 <= ord(ch) <= 0x1F1FF)
    if flags:
        text = flags
    text = re.sub(r"[.\s\-_$]+", "", text)
    text = re.sub(r"\.0$", "", text)
    if text == "8400":  # "840.0" with the dot stripped above
        text = "840"
    # Leet country ("U5D") folds only when it lands on a known
    # alias — never invent a country from digits (intel9a).
    leet = text.translate(_LEET)
    if leet in _COUNTRY_ALIASES:
        text = leet
    if not text:
        return None
    return _COUNTRY_ALIASES.get(text, text)


def preprint_action(*, style_family: str, stop_distance: float,
                    event_range: float) -> str:
    """S5 pre-print position rule, pure form.  Into an EXTREME
    print: intraday exposure gets secured ("secure" — stop to
    breakeven or a trim, runner's config chooses); a SWING
    position whose structural stop already sits beyond 2x the
    event's typical range is EXEMPT (the print's range is inside
    its stop's noise budget — securing it would be theatre).
    Every outcome is journaled by the runner, exempt included.
    """
    # Degenerate geometry secures: inf stop vs inf range compared
    # exempt on base, and a corrupt read must never waive the rule.
    stop = finite_or(stop_distance, -1.0)
    rng = finite_or(event_range, -1.0)
    family = _fold_text(style_family).strip().lower()
    if family == "swing" and rng > 0 and stop >= 2.0 * rng:
        return "exempt"
    return "secure"


#: Sane epoch-seconds band (2000-01-01 .. 2100-01-01 UTC).  A
#: millisecond epoch lands far outside it and is absent, never
#: guessed at by dividing.
_EPOCH_LO = 946684800.0
_EPOCH_HI = 4102444800.0
_TZ_ABBREV = {"EST": -5, "EDT": -4, "UTC": 0, "GMT": 0}
#: Fixed-offset zone labels other fetchers stamp (intel9a):
#: a CET/CEST/BST/JST row was dropped whole on base, hiding the
#: print.  US zone labels read as US zones (calendar context).
_TZ_OFFSETS = {"CET": 1, "CEST": 2, "BST": 1, "EET": 2,
               "EEST": 3, "JST": 9, "AEST": 10, "AEDT": 11,
               "PST": -8, "PDT": -7, "MST": -7, "MDT": -6,
               "CST": -6, "CDT": -5, "AST": -4, "ADT": -3,
               "AKST": -9, "AKDT": -8, "HST": -10}
_ET_LABELS = {"EST", "EDT", "ET", "EASTERN", "AMERICA/NEW_YORK"}


def _plain_datetime(raw) -> datetime | None:
    """Plain datetime from a (possibly forged) subclass, reading
    fields through the C descriptors so an overridden tzinfo /
    year property cannot raise or lie (intel8a)."""
    if not isinstance(raw, datetime):
        return None
    try:
        get = lambda name: getattr(datetime, name).__get__(raw)
        return datetime(get("year"), get("month"), get("day"),
                        get("hour"), get("minute"), get("second"),
                        get("microsecond"), tzinfo=get("tzinfo"),
                        fold=get("fold"))
    except Exception:  # noqa: BLE001 — forged object, absent
        return None


def _et_wall_instants(naive: datetime) -> list[datetime]:
    """ET wall clock -> UTC instant(s).  An ambiguous fall-back
    wall time (01:30 twice) and a nonexistent spring-forward
    one (02:30 never) both yield BOTH candidate instants, so
    the pause covers either occurrence (intel8a)."""
    out = []
    for fold in (0, 1):
        cand = naive.replace(tzinfo=_ET, fold=fold)
        utc = cand.astimezone(timezone.utc)
        if utc not in out:
            out.append(utc)
        if fold == 0 and cand.utcoffset() == naive.replace(
                tzinfo=_ET, fold=1).utcoffset():
            break
    return sorted(out)


def _sane_utc(dt: datetime) -> datetime | None:
    try:
        dt = dt.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 — lying tzinfo, absent
        return None
    # A calendar event outside a sane year band is corrupt data;
    # year-9999 arithmetic raised OverflowError in window math.
    return dt if 2000 <= dt.year <= 2100 else None


def _parse_times(raw) -> list[datetime]:
    """All instants a stamp can mean (usually one)."""
    if isinstance(raw, bool):
        return []
    if isinstance(raw, datetime):
        dt = _plain_datetime(raw)
        if dt is None:
            return []
        if dt.tzinfo is None:
            # Naive event stamps are FF wall clock — Eastern,
            # never UTC (feed4 lane).
            return [u for u in (_sane_utc(x) for x in
                                _et_wall_instants(dt)) if u]
        sane = _sane_utc(dt)
        return [sane] if sane else []
    if isinstance(raw, dict):
        # Mongo/JSON wrapper shapes (intel9a): {"$date": ...}.
        for key in ("$date", "iso", "value", "timestamp"):
            if key in dict.keys(raw):
                return _parse_times(dict.get(raw, key))
        return []
    if not isinstance(raw, (str, bytes, bytearray)):
        # Epoch seconds, sane band only (feed3 lane), any honest
        # numeric dress (Decimal/Fraction/numpy — intel9a).
        # finite_or reads stored values; a lying __float__ or a
        # huge int is absent, never a crash or a guess.
        epoch = finite_or(raw, -1.0)
        if not _EPOCH_LO <= epoch <= _EPOCH_HI:
            return []
        return [datetime.fromtimestamp(epoch, tz=timezone.utc)]
    text = _plain_str(raw)
    if text is None:
        return []
    text = _fold_text(text).strip()
    if len(text) > 128:
        return []
    if re.fullmatch(r"[+-]?\d{9,11}(\.\d+)?", text):
        return _parse_times(float(text))  # epoch as string
    if not re.search(r"\d{1,2}:\d{2}", text):
        # Date-only fabricated a midnight print; absent data.
        return []
    # Leap second: clamp to :59, never drop the print.
    text = re.sub(r":60(?=[.\s+Zz]|$)", ":59", text)
    text = re.sub(r"\s*[\[(](?:UTC|GMT)[\])]$", " UTC", text,
                  flags=re.IGNORECASE)
    abbrev = re.search(
        r"\s*(EST|EDT|ET|EASTERN|AMERICA/NEW_YORK|UTC|GMT"
        r"|[A-Z]{3,4}|(?:UTC|GMT)[+-]\d{1,2}(?::?\d{2})?)$",
        text, re.IGNORECASE)
    if abbrev:
        label = abbrev.group(1).upper()
        body = text[:abbrev.start()].strip()
        naive = _parse_naive_body(body)
        if naive is None or naive.tzinfo is not None:
            return []
        if label in _ET_LABELS:
            # The ET wall clock is truth; an EST label in July
            # (or EDT in January) must not shift the print 1h.
            return [u for u in (_sane_utc(x) for x in
                                _et_wall_instants(naive)) if u]
        offset = _TZ_OFFSETS.get(label)
        if offset is None and re.fullmatch(
                r"(?:UTC|GMT)[+-]\d{1,2}(?::?\d{2})?", label):
            sign = 1 if label[3] == "+" else -1
            digits = label[4:].replace(":", "")
            hours = int(digits[:2]) if len(digits) > 2 \
                else int(digits)
            mins = int(digits[2:]) if len(digits) > 2 else 0
            offset = sign * (hours + mins / 60.0)
        if offset is None and label not in ("UTC", "GMT"):
            return []
        sane = _sane_utc(naive.replace(
            tzinfo=timezone(timedelta(hours=offset or 0))))
        return [sane] if sane else []
    dt = None
    iso = text[:-1] + "+00:00" if text[-1:] in "Zz" else text
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        dt = _parse_naive_body(text)
        if dt is None:
            return []
    if dt.tzinfo is None:
        return [u for u in (_sane_utc(x) for x in
                            _et_wall_instants(dt)) if u]
    sane = _sane_utc(dt)
    return [sane] if sane else []


def _parse_naive_body(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    body = re.sub(r"(?i)(\d)\s*(am|pm)\b",
                  lambda m: f"{m.group(1)} {m.group(2).upper()}",
                  text)
    body = re.sub(r"(?i)\b(am|pm)\b",
                  lambda m: m.group(1).upper(), body)
    fmts = ["%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M",
            "%m-%d-%Y %I:%M %p", "%m-%d-%Y %H:%M",
            "%Y-%m-%d %I:%M %p", "%Y/%m/%d %H:%M",
            "%Y/%m/%d %I:%M %p",
            "%b %d, %Y %I:%M %p", "%b %d, %Y %H:%M",
            "%B %d, %Y %I:%M %p", "%d-%b-%Y %H:%M",
            "%a, %d %b %Y %H:%M:%S", "%a, %d %b %Y %H:%M",
            "%d %b %Y %H:%M"]
    # DMY only when unambiguous (first field > 12); an
    # ambiguous slash date keeps the MDY reading.
    first = re.match(r"(\d{1,2})/", body)
    if first and int(first.group(1)) > 12:
        fmts.insert(0, "%d/%m/%Y %H:%M")
        fmts.insert(1, "%d/%m/%Y %I:%M %p")
    for fmt in fmts:
        try:
            return datetime.strptime(body, fmt)
        except ValueError:
            continue
    return None


def _parse_time(raw) -> datetime | None:
    times = _parse_times(raw)
    return times[0] if times else None


def _coerce_now(raw) -> datetime:
    """Any clock reading -> aware UTC datetime, never raises.
    Naive reads as UTC (the tick-clock convention); garbage
    reads as the wall clock (news is a real-time gate)."""
    dt = _plain_datetime(raw)
    if dt is not None and 2000 <= dt.year <= 2100:
        try:
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:  # noqa: BLE001,S110 — lying tzinfo
            pass
    return datetime.now(timezone.utc)


_FIELD_ALIASES = {
    "title": "title", "name": "title", "event": "title",
    "headline": "title", "eventname": "title",
    "eventtitle": "title",
    "country": "country", "currency": "country",
    "currencycode": "country", "countrycode": "country",
    "ccy": "country",
    "impact": "impact", "importance": "impact",
    "impactlevel": "impact", "importancelevel": "impact",
    "severity": "impact",
    "date": "date", "datetime": "date", "timestamp": "date",
    "start": "date", "starttime": "date", "time": "time",
    "releasedate": "date", "releasetime": "date",
    "scheduledat": "date", "scheduledtime": "date",
    "eventdate": "date", "eventtime": "date",
    "startdate": "date", "startsat": "date",
    "dateutc": "date", "datetimeutc": "date",
}


def _row_fields(item) -> dict[str, list]:
    """Canonical fields from a row, collecting EVERY respelled
    duplicate (Title/impact/ｉｍｐａｃｔ/date_time/currency):
    on base only the exact FF spelling was read, so a respelled
    CPI row vanished inside a covering payload and the print
    read NORMAL/OK (intel8a).  Dict storage is read directly,
    bypassing a forged subclass's get()/items()."""
    fields: dict[str, list] = {}
    if isinstance(item, dict):
        pairs = list(dict.items(item))[:64]
    else:
        try:
            store = object.__getattribute__(item, "__dict__")
        except Exception:  # noqa: BLE001 — not a row object
            return fields
        if not isinstance(store, dict):
            return fields
        pairs = list(dict.items(store))[:64]
    for key, value in pairs:
        canon_key = re.sub(r"[^a-z0-9]", "",
                           _fold_text(key).lower())
        field = _FIELD_ALIASES.get(canon_key)
        if field is not None:
            # List-wrapped values ({"impact": ["High"]}) are
            # the same field, not absent data (intel9a).
            if isinstance(value, (list, tuple)) \
                    and field != "country":
                fields.setdefault(field, []).extend(
                    list(value)[:8])
            else:
                fields.setdefault(field, []).append(value)
    return fields


def _clean_events_diag(rows, now: datetime):
    """Validate raw calendar rows into high-impact events plus
    payload diagnostics (raw span / row counts / per-day density)
    — the coverage and corrupt-payload evidence ``_clean_events``
    alone throws away.  One bad row never poisons the rest;
    low-impact rows never pause; duplicates collapse; events
    outside a sane horizon around ``now`` are corrupt/stale."""
    diag = {"raw_rows": 0, "distinct_rows": 0,
            "total_rows": 0, "parseable_rows": 0,
            "usd_high_rows": 0, "raw_min": None, "raw_max": None,
            "max_high_per_day": 0, "max_extreme_per_day": 0}
    events: list[NewsEvent] = []
    seen: set = set()
    seen_rows: set = set()
    # Any iterable of rows, bounded; a stream that dies mid-way
    # keeps the rows already read.  str/bytes/dict are wrong
    # shapes here (wrapper shapes unwrap at the load level).
    if rows is None or isinstance(rows, (str, bytes, dict)):
        return events, diag
    try:
        # Bypass a forged list/tuple subclass's __iter__.
        if isinstance(rows, list):
            iterator = list.__iter__(rows)
        elif isinstance(rows, tuple):
            iterator = tuple.__iter__(rows)
        else:
            iterator = iter(rows)
    except Exception:  # noqa: BLE001 — uniterable is absent
        return events, diag
    lo = now - timedelta(days=14)
    hi = now + timedelta(days=21)
    for _ in range(5000):
        try:
            item = next(iterator)
        except StopIteration:
            break
        except Exception:  # noqa: BLE001 — dead stream, keep rows
            break
        diag["total_rows"] += 1
        try:
            fields = _row_fields(item)
        except Exception:  # noqa: BLE001,S112 — lying row, absent
            continue
        if not fields:
            continue
        # Coverage evidence counts DISTINCT rows (intel9a):
        # two low prints copied 10x aliased a full-week raw
        # span on base and minted covering/OK.  total_rows
        # above still counts every copy (flood ceiling).
        row_key = tuple(sorted(
            (k, tuple(_fold_text(v).lower()
                      if isinstance(v, (str, bytes)) else repr(v)
                      for v in vals))
            for k, vals in fields.items()))
        distinct = row_key not in seen_rows
        seen_rows.add(row_key)
        diag["raw_rows"] += 1
        if distinct:
            diag["distinct_rows"] += 1
        # Every stamp the row carries: a date+time pair that
        # disagrees pauses BOTH instants (the lying half must
        # not hide the print), as does a DST-ambiguous stamp.
        times: list[datetime] = []
        for value in fields.get("date", []) \
                + fields.get("time", []):
            for when in _parse_times(value):
                if lo <= when <= hi and when not in times:
                    times.append(when)
        if not times:
            continue
        diag["parseable_rows"] += 1
        for when in times:
            if diag["raw_min"] is None or when < diag["raw_min"]:
                diag["raw_min"] = when
            if diag["raw_max"] is None or when > diag["raw_max"]:
                diag["raw_max"] = when
        # Conflicting respelled duplicates fail closed: any
        # High among impact spellings, USD among countries.
        if not any(_is_high_impact(v)
                   for v in fields.get("impact", [])):
            continue
        countries = {_norm_country(v)
                     for v in fields.get("country", [])}
        countries.discard(None)
        if not countries & PAUSE_COUNTRIES:
            # Missing/garbage/foreign country is ABSENT, never
            # defaulted to USD (feed3 lane).
            continue
        titles = [_norm_text(v) for v in fields.get("title", [])]
        title = next((t for t in titles if _is_extreme(t)),
                     titles[0] if titles else "")
        for when in times:
            key = (title.lower(), when)
            if key in seen:
                continue
            seen.add(key)
            events.append(NewsEvent(title=title, time=when,
                                    impact="high", country="USD"))
    events.sort(key=lambda e: e.time)
    diag["usd_high_rows"] = len(events)
    per_day: dict = {}
    extreme_per_day: dict = {}
    for ev in events:
        per_day[ev.time.date()] = per_day.get(ev.time.date(), 0) + 1
        if _is_extreme(ev.title):
            extreme_per_day[ev.time.date()] = \
                extreme_per_day.get(ev.time.date(), 0) + 1
    diag["max_high_per_day"] = max(per_day.values(), default=0)
    diag["max_extreme_per_day"] = max(
        extreme_per_day.values(), default=0)
    # Density cap = the corrupt ceiling (intel8a): the old
    # 12/day cap evicted the 13th real non-extreme print inside
    # an accepted (<=20/day) payload and it read NORMAL.
    # Extremes are retained first; floods beyond the ceiling
    # are rejected whole at the calendar level (feed4 lane).
    by_day: dict = {}
    for ev in events:
        by_day.setdefault(ev.time.date(), []).append(ev)
    capped: list[NewsEvent] = []
    for day_events in by_day.values():
        extreme = [e for e in day_events if _is_extreme(e.title)]
        rest = [e for e in day_events if not _is_extreme(e.title)]
        capped.extend(extreme)
        capped.extend(rest[:max(
            0, NEWS_MAX_HIGH_PER_DAY - len(extreme))])
    capped.sort(key=lambda e: e.time)
    return capped, diag


def _clean_events(rows, now: datetime) -> list[NewsEvent]:
    return _clean_events_diag(rows, now)[0]


def _sanitize_events(events) -> list[NewsEvent]:
    """Repair a (possibly forged/mutated) cached event list:
    plain titles, aware sane UTC instants, USD high only.
    A naive cached stamp reads as UTC (cached events are UTC
    instants); garbage entries drop, never raise (intel8a —
    a forged naive event raised TypeError into the gate)."""
    if not isinstance(events, (list, tuple)):
        return []
    out: list[NewsEvent] = []
    seen: set = set()
    for ev in list(events)[:500]:
        try:
            title = object.__getattribute__(ev, "title")
            when = object.__getattribute__(ev, "time")
            country = object.__getattribute__(ev, "country")
        except Exception:  # noqa: BLE001,S112 — forged, absent
            continue
        if _norm_country(country) not in PAUSE_COUNTRIES:
            continue
        dt = _plain_datetime(when)
        if dt is None:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = _sane_utc(dt)
        if dt is None:
            continue
        clean_title = _norm_text(title)
        key = (clean_title.lower(), dt)
        if key in seen:
            continue
        seen.add(key)
        out.append(NewsEvent(title=clean_title, time=dt,
                             impact="high", country="USD"))
    out.sort(key=lambda e: e.time)
    return out


def _is_stale(events: list[NewsEvent], now: datetime) -> bool:
    """Every event fully past (pause window + reaction over):
    last week's calendar, however fresh its cache timestamp."""
    clean = _sanitize_events(events)
    if not clean:
        return True
    last_end = max(e.time for e in clean) + timedelta(
        minutes=NEWS_AFTER_MIN + 30.0)
    return last_end < now


def _is_corrupt(diag: dict) -> bool:
    return (diag.get("raw_rows", 0) > NEWS_MAX_RAW_ROWS
            or diag.get("total_rows", 0) > NEWS_MAX_RAW_ROWS
            or diag.get("max_high_per_day", 0) > NEWS_MAX_HIGH_PER_DAY
            or diag.get("max_extreme_per_day", 0)
            > NEWS_MAX_EXTREME_PER_DAY)


def _week_friday(now: datetime) -> datetime:
    """Friday 00:00 UTC of the FF week ``now`` belongs to (the
    coming week on a weekend, when FF rolls to next week)."""
    day = now.date()
    if day.weekday() >= 5:
        monday = day + timedelta(days=7 - day.weekday())
    else:
        monday = day - timedelta(days=day.weekday())
    friday = monday + timedelta(days=4)
    return datetime(friday.year, friday.month, friday.day,
                    tzinfo=timezone.utc)


def _raw_span_ok(diag: dict, now: datetime) -> bool:
    """Full-shaped payload span evidence (intel8a): raw rows
    must span THIS week — Monday-ish to Friday-ish.  A span
    from 10-days-ago junk to a future Friday proved nothing
    about this week yet read covering/OK on base."""
    if diag.get("distinct_rows",
                diag.get("raw_rows", 0)) < NEWS_FULL_PAYLOAD_ROWS:
        return False
    raw_min, raw_max = diag.get("raw_min"), diag.get("raw_max")
    if not isinstance(raw_min, datetime) \
            or not isinstance(raw_max, datetime):
        return False
    friday = _week_friday(now)
    monday = friday - timedelta(days=4)
    return (monday - timedelta(days=1) <= raw_min
            <= now + timedelta(
                days=NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS)
            and friday <= raw_max <= friday + timedelta(days=3))


def _covering(events: list[NewsEvent], diag: dict,
              now: datetime) -> tuple[bool, str]:
    """Does this payload cover the current week?  (feed4 lane)

    A partial slice, a future-only next-week slice, and a
    stale-events-plus-future-junk mix were all accepted, cached
    24h and disk-persisted on base — each hides this week's real
    prints behind a calendar that reads known.  Non-covering is
    a failed fetch: fallback + bounded retry, never cached."""
    if _is_corrupt(diag):
        return False, "corrupt_payload_flood"
    if diag.get("raw_rows", 0) >= NEWS_FULL_PAYLOAD_ROWS \
            and diag.get("parseable_rows", 0) * 2 \
            < diag.get("raw_rows", 0):
        # Mostly-unparseable full payload: vocabulary drift
        # hiding rows, never a known week (intel8a).
        return False, "non_covering_unparseable_drift"
    if not events:
        if diag.get("raw_rows", 0) > 0:
            return False, "zero_high_impact_rows"
        return False, "empty_calendar"
    first = min(e.time for e in events)
    last = max(e.time for e in events)
    if first < now - timedelta(days=NEWS_COVER_PAST_DAYS) \
            or last > now + timedelta(days=NEWS_COVER_FUTURE_DAYS):
        return False, "non_covering_mixed_stale_future"
    if last < now - timedelta(
            days=NEWS_COVER_LAST_EVENT_MAX_AGE_DAYS):
        return False, "non_covering_stale_slice"
    if first <= now + timedelta(
            days=NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS):
        if diag.get("raw_rows", 0) >= NEWS_FULL_PAYLOAD_ROWS \
                and not _raw_span_ok(diag, now):
            return False, "partial_week_slice"
        return True, "ok"
    # First USD print is days out: covering only when a
    # full-shaped raw payload spans the week (a genuinely quiet
    # Mon/Tue), never on a bare future-only slice.
    if _raw_span_ok(diag, now):
        return True, "ok"
    return False, "non_covering_future_only"


def _serveable(events: list[NewsEvent] | None, now: datetime,
               *, max_lead_days: float | None = None) -> bool:
    """A last-known calendar still inside the current-week
    bounds — servable degraded while revalidation runs / after
    a failed fetch.  Outside the bounds it is poison, not
    knowledge.  intel8a: a calendar whose last event ended
    days ago (or whose first is days out after a clock jump)
    is blindness (UNKNOWN), not NORMAL/STALE clear."""
    clean = _sanitize_events(events)
    if not clean:
        return False
    first = min(e.time for e in clean)
    last = max(e.time for e in clean)
    if first < now - timedelta(days=NEWS_COVER_PAST_DAYS):
        return False
    if last > now + timedelta(days=NEWS_COVER_FUTURE_DAYS):
        return False
    if last < now - timedelta(
            days=NEWS_COVER_LAST_EVENT_MAX_AGE_DAYS):
        return False
    lead = NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS \
        if max_lead_days is None else max_lead_days
    return first <= now + timedelta(days=lead)


def _loads_strict(text):
    """JSON with duplicate keys and NaN/Infinity constants
    REJECTED (intel8a): json.loads silently let a second
    "impact": "Low" override "High" and clear the print."""
    def no_dupes(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key {key!r}")
            obj[key] = value
        return obj

    def no_const(name):
        raise ValueError(f"non-JSON constant {name}")

    return json.loads(text, object_pairs_hook=no_dupes,
                      parse_constant=no_const)


def _unwrap_payload(data):
    """Fetcher shape drift (intel8a): JSON text/bytes or a
    wrapper dict ({"events": [...]}) is the same calendar,
    not blindness; a bare row dict is a one-row calendar."""
    if isinstance(data, (str, bytes, bytearray)):
        text = _plain_str(data)
        if text is None or len(text) > NEWS_MAX_RESPONSE_BYTES:
            return None
        try:
            data = _loads_strict(text)
        except Exception:  # noqa: BLE001 — bad JSON, absent
            return None
    if isinstance(data, dict):
        for key, value in list(dict.items(data))[:16]:
            canon = re.sub(r"[^a-z]", "", _fold_text(key).lower())
            if canon in ("events", "data", "calendar", "results",
                         "items") and value is not None \
                    and not isinstance(value, (str, bytes, dict)):
                return value
        if _row_fields(data):
            return [data]
        return None
    if isinstance(data, (list, tuple)) and data and all(
            isinstance(item, (list, tuple)) for item in data):
        # Nested-list payload [[row, ...]] (intel9a).
        return [row for group in data for row in group][:5000]
    return data


class NewsCalendar:
    """High-impact economic calendar with a news-regime view.

    ``fetcher`` is ``(url, timeout) -> parsed JSON`` (default: urllib)
    and ``clock`` is ``() -> aware datetime`` — both injectable so
    tests never touch the network or the wall clock.  Nothing here
    ever raises: a failed fetch / corrupt cache / bad row degrades
    to the NFP fallback, read as UNKNOWN (never NORMAL quiet).
    """

    def __init__(self, cache_path: str | Path | None = None, *,
                 cache_ttl_sec: float = NEWS_CACHE_TTL_SEC,
                 retry_sec: float = NEWS_RETRY_SEC,
                 fetcher=None, clock=None):
        self.cache_path = Path(cache_path) if cache_path else None
        # Degenerate TTL (nan/inf/negative/garbage) reads as the
        # default: nan made every age comparison False, so a stale
        # disk cache was served forever.  Tiny values floor up
        # (feed4 lane) and absurd values cap, so config can
        # neither hammer the network nor pin a calendar forever.
        ttl = finite_or(cache_ttl_sec, -1.0)
        if ttl <= 0:
            ttl = NEWS_CACHE_TTL_SEC
        self.cache_ttl_sec = min(
            max(ttl, NEWS_MIN_CACHE_TTL_SEC), NEWS_MAX_CACHE_TTL_SEC)
        retry = finite_or(retry_sec, -1.0)
        if retry < 0:
            retry = NEWS_RETRY_SEC
        self.retry_sec = min(
            max(retry, NEWS_MIN_RETRY_SEC), NEWS_MAX_RETRY_SEC)
        self._fetcher = fetcher or self._default_fetch
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._cached: list[NewsEvent] | None = None
        self._cached_mono: float = 0.0
        self._last_attempt_mono: float = -math.inf
        self._fetching = False
        self._fetch_thread: threading.Thread | None = None
        self._status = "UNKNOWN"
        self._detail = "not_fetched"
        self._lock = threading.RLock()

    def _now(self, now=None) -> datetime:
        if now is not None:
            return _coerce_now(now)
        try:
            return _coerce_now(self._clock())
        except Exception:  # noqa: BLE001 — a broken clock must
            # never raise into the order path; wall clock stands
            return datetime.now(timezone.utc)

    # ------------------------------------------------------------ serve
    def _serve(self, now: datetime):
        """(events, status, detail) for ``now``.

        The network/disk work happens OUTSIDE the lock (feed4
        lane): the lock only guards state, one fetch is ever in
        flight, concurrent reads serve last-known or fallback
        immediately, and an expired-but-usable calendar
        revalidates in the background."""
        with self._lock:
            mono = time.monotonic()
            # Forged/mutated state repair (intel8a): cached
            # events sanitized, monotonic stamps and TTL/retry
            # re-clamped — an inf _cached_mono pinned a calendar
            # OK forever, a NaN TTL made every age check False.
            self._cached = _sanitize_events(self._cached) or None
            cached_mono = self._cached_mono
            if not isinstance(cached_mono, (int, float)) \
                    or isinstance(cached_mono, bool) \
                    or not math.isfinite(cached_mono) \
                    or cached_mono > mono + 60.0:
                # Expired, never fresh: a 0 sentinel reads
                # fresh while monotonic uptime is under a TTL.
                self._cached_mono = mono - NEWS_MAX_CACHE_TTL_SEC
            last_attempt = self._last_attempt_mono
            if not isinstance(last_attempt, (int, float)) \
                    or isinstance(last_attempt, bool) \
                    or math.isnan(last_attempt) \
                    or last_attempt > mono + 60.0:
                self._last_attempt_mono = -math.inf
            ttl = finite_or(self.cache_ttl_sec, -1.0)
            self.cache_ttl_sec = min(max(
                ttl if ttl > 0 else NEWS_CACHE_TTL_SEC,
                NEWS_MIN_CACHE_TTL_SEC), NEWS_MAX_CACHE_TTL_SEC)
            retry = finite_or(self.retry_sec, -1.0)
            self.retry_sec = min(max(
                retry if retry >= 0 else NEWS_RETRY_SEC,
                NEWS_MIN_RETRY_SEC), NEWS_MAX_RETRY_SEC)
            usable = _serveable(self._cached, now)
            if usable and mono - self._cached_mono \
                    < self.cache_ttl_sec \
                    and not _is_stale(self._cached, now):
                self._status, self._detail = "OK", ""
                return list(self._cached), "OK", ""
            retry_due = mono - self._last_attempt_mono \
                >= self.retry_sec
            if usable:
                if not self._fetching and retry_due:
                    # Stale-while-revalidate: serve last-known
                    # now, refresh behind it.
                    self._fetching = True
                    self._last_attempt_mono = mono
                    self._fetch_thread = threading.Thread(
                        target=self._revalidate, args=(now,),
                        name="news-calendar-revalidate",
                        daemon=True)
                    try:
                        self._fetch_thread.start()
                    except BaseException:  # noqa: BLE001 — spawn
                        # Thread spawn refused: serve last-known,
                        # never raise into the order path.
                        self._fetching = False
                self._status = "STALE"
                self._detail = "revalidating" if self._fetching \
                    else "last_known"
                return list(self._cached), "STALE", self._detail
            if self._fetching or not retry_due:
                detail = "fetch_in_progress" if self._fetching \
                    else self._detail or "no_covering_calendar"
                self._status, self._detail = "UNKNOWN", detail
                return self._fallback_events(now), "UNKNOWN", detail
            self._fetching = True
            self._last_attempt_mono = mono
        # Synchronous fetch for this caller — outside the lock,
        # so concurrent reads are not blocked behind it.
        # win5b: a load/fetch raising (cache read, save, clean)
        # left _fetching=True for the process life — every later
        # read served fetch_in_progress blindness and no retry
        # ever ran.  Degrade to UNKNOWN, flag always cleared.
        try:
            events, status, detail, age = self._load_or_fetch(now)
        except Exception:  # noqa: BLE001 — outage is a state
            events, status, detail, age = [], "UNKNOWN", \
                "fetch_failed", 0.0
        except BaseException:
            with self._lock:
                self._fetching = False
            raise
        with self._lock:
            self._fetching = False
            if status in ("OK", "STALE") and events:
                self._cached = list(events)
                self._cached_mono = time.monotonic() - age
                self._status, self._detail = status, detail
                return list(events), status, detail
            if _serveable(self._cached, now):
                self._status, self._detail = "STALE", detail
                return list(self._cached), "STALE", detail
            self._cached = None
            self._status, self._detail = "UNKNOWN", detail
            return self._fallback_events(now), "UNKNOWN", detail

    def _revalidate(self, now: datetime) -> None:
        try:
            events, status, detail, age = self._load_or_fetch(now)
        except BaseException:  # noqa: BLE001 — background refresh
            # must never take the calendar (or a thread) down;
            # win5b: SystemExit in the fetcher wedged _fetching
            # True forever (only Exception was caught).
            events, status, detail, age = [], "UNKNOWN", \
                "fetch_failed", 0.0
        with self._lock:
            self._fetching = False
            if status in ("OK", "STALE") and events:
                self._cached = list(events)
                self._cached_mono = time.monotonic() - age
                self._status, self._detail = status, detail
            elif self._cached:
                # Keep last-known; the failure is the detail.
                self._status, self._detail = "STALE", detail

    def _load_or_fetch(self, now: datetime):
        """Disk-or-network load, run outside the lock.
        Returns (events, status, detail, cache_age_sec)."""
        loaded = self._load_cache(now)
        if loaded is not None:
            events, age, diag = loaded
            covering, _detail = _covering(events, diag, now)
            if covering:
                return events, "OK", "", age
        detail = "fetch_failed"
        try:
            data = self._fetcher(FF_CALENDAR_URL, 10)
        except Exception:  # noqa: BLE001 — outage is a state
            data = None
        if data is not None:
            events, diag = _clean_events_diag(
                _unwrap_payload(data), now)
            covering, detail = _covering(events, diag, now)
            if covering:
                # Only a covering calendar is ever disk-cached.
                self._save_cache(events, diag)
                return events, "OK", "", 0.0
        # Fetch failed / non-covering / corrupt: an expired disk
        # calendar inside the week bounds still beats blindness
        # (an outage on CPI morning discarded the known CPI
        # pause — feed2 lane) — but a poisoned cache (future-only
        # / stale-mixed / flood) is never served (feed4 lane).
        expired = self._load_cache(now, allow_expired=True)
        if expired is not None:
            events, age, diag = expired
            if age <= 3 * self.cache_ttl_sec \
                    and not _is_corrupt(diag) and _serveable(
                        events, now,
                        max_lead_days=(
                            NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS)):
                return events, "STALE", detail, \
                    self.cache_ttl_sec
        return [], "UNKNOWN", detail, 0.0

    def events(self, now: datetime | None = None) -> list[NewsEvent]:
        """High-impact events (cached 24h; NFP fallback on failure)."""
        try:
            return _sanitize_events(self._serve(self._now(now))[0])
        except Exception:  # noqa: BLE001 — never raise to caller
            return self._fallback_events(self._now(now))

    def calendar_status(self, now: datetime | None = None) -> dict:
        """The calendar's own state, distinct from the pause
        verdict: OK (fresh covering fetch) / STALE (last-known
        served degraded) / UNKNOWN (fallback — blindness, not a
        quiet week).  This is what makes a ``next_extreme_event``
        None honest."""
        try:
            events, status, detail = self._serve(self._now(now))
        except Exception:  # noqa: BLE001 — blindness, named
            return {"status": "UNKNOWN", "degraded": True,
                    "detail": "calendar_error", "event_count": 0}
        return {"status": status, "degraded": status != "OK",
                "detail": detail, "event_count": len(events)}

    def execution_state(
            self, now: datetime | None = None) -> NewsExecution:
        """Pause state for a new entry at ``now``.

        The pause is a GATE — news never sizes an order (the
        news size_mult and its cooldown blend are gone, survey
        finding 1.7).  Inside a high-impact window the answer is
        paused; outside a KNOWN calendar it is NORMAL; with no
        covering calendar known it is UNKNOWN/degraded — never
        NORMAL quiet (feed4 lane).  ``paused`` stays False for
        UNKNOWN: blindness is exposed, the caller decides.
        An internal explosion PAUSES (intel8a): the gate path
        must never raise into the runner (which reads an
        exception as no-news on some surfaces) nor clear."""
        try:
            return self._execution_state_inner(now)
        except Exception:  # noqa: BLE001 — fail closed
            return NewsExecution(
                paused=True, regime="UNKNOWN", degraded=True,
                calendar_status="UNKNOWN",
                detail="calendar_error")

    def _execution_state_inner(self, now=None) -> NewsExecution:
        now = self._now(now)
        events, status, detail = self._serve(now)
        events = _sanitize_events(events)
        in_window: NewsEvent | None = None
        for ev in events:
            start = ev.time - timedelta(minutes=NEWS_BEFORE_MIN)
            end = ev.time + timedelta(minutes=NEWS_AFTER_MIN)
            # An extreme print inside the window outranks a minor
            # event whose window opened first.
            if start <= now <= end and (in_window is None or (
                    _is_extreme(ev.title)
                    and not _is_extreme(in_window.title))):
                in_window = ev
        degraded = status != "OK"
        if in_window is not None:
            regime = ("EXTREME_NEWS" if _is_extreme(in_window.title)
                      else "HIGH_VOL_NEWS")
            return NewsExecution(
                paused=True, regime=regime,
                event_title=in_window.title, degraded=degraded,
                calendar_status=status, detail=detail)
        if status == "UNKNOWN":
            return NewsExecution(
                paused=False, regime="UNKNOWN", degraded=True,
                calendar_status=status, detail=detail)
        return NewsExecution(
            paused=False, regime="NORMAL", degraded=degraded,
            calendar_status=status, detail=detail)

    # ------------------------------------------------- P3 doctrine (S5)
    #: Minutes after a red print's window closes during which the
    #: market is in the REACTION state (the desk trades the
    #: reaction — first displacement + held retracement — not the
    #: clock).
    REACTION_MIN = 30.0
    #: Pre-print doctrine lead: an event whose window opens
    #: within this many minutes triggers the pre-print position
    #: rule on open intraday exposure.
    PREPRINT_LEAD_MIN = 30.0

    def next_event(self, now: datetime | None = None
                   ) -> tuple[NewsEvent, float] | None:
        """The next event whose PAUSE WINDOW has not yet opened,
        with minutes until that window opens (negative once it
        has).  None when the calendar holds nothing ahead —
        check ``calendar_status`` for known-quiet vs UNKNOWN."""
        now = self._now(now)
        best: tuple[NewsEvent, float] | None = None
        try:
            served = self._serve(now)[0]
        except Exception:  # noqa: BLE001 — blindness, named by
            return None  # calendar_status; never raise (intel9a)
        for ev in _sanitize_events(served):
            start = ev.time - timedelta(minutes=NEWS_BEFORE_MIN)
            mins = (start - now).total_seconds() / 60.0
            if ev.time + timedelta(minutes=NEWS_AFTER_MIN) < now:
                continue  # fully past
            if best is None or mins < best[1]:
                best = (ev, mins)
        return best

    def next_extreme_event(self, now: datetime | None = None
                           ) -> tuple[NewsEvent, float] | None:
        """Like next_event, extreme titles only — a minor event
        whose window opens first must not mask the CPI/FOMC print
        behind it from the pre-print rule.  On a degraded
        calendar this may be the synthetic NFP or None; either
        way ``calendar_status`` says degraded — None is never
        silently "no extreme coming" (feed4 lane)."""
        now = self._now(now)
        best: tuple[NewsEvent, float] | None = None
        try:
            served = self._serve(now)[0]
        except Exception:  # noqa: BLE001 — see next_event
            return None
        for ev in _sanitize_events(served):
            if not _is_extreme(ev.title):
                continue
            start = ev.time - timedelta(minutes=NEWS_BEFORE_MIN)
            mins = (start - now).total_seconds() / 60.0
            if ev.time + timedelta(minutes=NEWS_AFTER_MIN) < now:
                continue
            # An extreme whose window opened >45m ago must not
            # mask the next print's pre-print lead (CPI 13:30 +
            # FOMC 14:20: FOMC surfaced 4m before its print).
            if mins < -45.0:
                continue
            if best is None or mins < best[1]:
                best = (ev, mins)
        return best

    def reaction_state(self, now: datetime | None = None
                       ) -> NewsEvent | None:
        """The event whose post-print REACTION window contains
        ``now`` (window closed within the last REACTION_MIN
        minutes), else None.  Only EXTREME titles open a reaction
        state — a minor print's aftermath is ordinary tape."""
        now = self._now(now)
        found: NewsEvent | None = None
        found_end: datetime | None = None
        try:
            served = self._serve(now)[0]
        except Exception:  # noqa: BLE001 — see next_event
            return None
        for ev in _sanitize_events(served):
            if not _is_extreme(ev.title):
                continue
            end = ev.time + timedelta(minutes=NEWS_AFTER_MIN)
            reaction_min = min(max(finite_or(
                self.REACTION_MIN, 30.0), 0.0), 240.0)
            if end <= now <= end + timedelta(
                    minutes=reaction_min) and (
                    found_end is None or end > found_end):
                found, found_end = ev, end
        return found

    # ------------------------------------------------------------- fetch
    @staticmethod
    def _default_fetch(url: str, timeout: float):
        req = urllib.request.Request(url, headers={
            "User-Agent": "goldenswing-news/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            # Capped read (feed4 lane): one byte past the cap
            # proves oversize without streaming it all.
            body = resp.read(NEWS_MAX_RESPONSE_BYTES + 1)
            if len(body) > NEWS_MAX_RESPONSE_BYTES:
                raise ValueError(
                    f"news calendar response exceeds "
                    f"{NEWS_MAX_RESPONSE_BYTES} bytes")
            text = body if isinstance(body, str) else \
                body.decode("utf-8")
            return _loads_strict(text)

    def _fetch(self, now: datetime) -> list[NewsEvent]:
        try:
            data = self._fetcher(FF_CALENDAR_URL, 10)
        except Exception:
            return []
        return _clean_events(_unwrap_payload(data), now)

    def _fallback_events(self, now: datetime) -> list[NewsEvent]:
        """Synthetic NFP: first Friday, 08:30 ET (13:30 UTC winter,
        12:30 summer — fixed UTC paused an hour late all summer), next
        7 days (the owner's _generate_major fallback — CPI dates are
        not computable, so only NFP is synthesized)."""
        events: list[NewsEvent] = []
        from datetime import time as _time
        # Iterate ET dates, not UTC instants: adding days to a
        # UTC ``now`` and reading the weekday there minted NFP
        # on THURSDAY whenever now was Thu 00:00-05:00Z (the
        # ET date of that instant is still Wednesday, and
        # replace() landed on Thu 08:30 ET).
        first_et = now.astimezone(_ET).date()
        for i in range(9):
            day = first_et + timedelta(days=i)
            if day.weekday() == 4 and day.day <= 7:
                when = datetime.combine(day, _time(8, 30),
                                        tzinfo=_ET)
                events.append(NewsEvent(
                    title="NFP",
                    time=when.astimezone(timezone.utc),
                    impact="high"))
        return events

    # ------------------------------------------------------------- cache
    def _load_cache(self, now: datetime, *,
                    allow_expired: bool = False):
        """(events, age_sec, diag) from disk, or None.  Coverage
        is the caller's check — a fresh timestamp never makes a
        poisoned payload covering."""
        if self.cache_path is None:
            return None
        try:
            # Bounded read (intel8a): the network fetch was
            # capped at 1MB but the disk cache streamed whole.
            if self.cache_path.stat().st_size \
                    > NEWS_MAX_RESPONSE_BYTES:
                return None
            data = _loads_strict(
                self.cache_path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                return None
            ts = data.get("ts")
            # bool is an int subclass; nan/inf/future timestamps
            # made the age comparison False forever on base, so a
            # poisoned cache was served as eternally fresh.
            if isinstance(ts, bool) or not isinstance(ts, (int, float)) \
                    or not math.isfinite(ts):
                return None
            age = time.time() - float(ts)
            if age < -300.0 or (age >= self.cache_ttl_sec
                                and not allow_expired):
                return None
            events, diag = _clean_events_diag(data.get("events"), now)
            if not events:
                return None
            # Raw-span evidence saved with the cache keeps a
            # full-week payload's coverage proof across restarts.
            raw_rows = data.get("raw_rows")
            if isinstance(raw_rows, int) \
                    and not isinstance(raw_rows, bool) \
                    and diag["raw_rows"] < raw_rows \
                    <= NEWS_MAX_RAW_ROWS:
                raw_min = _parse_time(data.get("raw_min"))
                raw_max = _parse_time(data.get("raw_max"))
                # Claimed span must contain the events it
                # vouches for (intel9a): a forged Mon..Fri span
                # around a Sunday event minted covering/OK.
                if raw_min is not None and raw_max is not None \
                        and raw_min <= raw_max \
                        and all(raw_min <= e.time <= raw_max
                                for e in events):
                    diag["raw_rows"] = raw_rows
                    diag["distinct_rows"] = raw_rows
                    diag["total_rows"] = max(
                        diag["total_rows"], raw_rows)
                    # Span evidence was parseable when saved;
                    # the drift ratio must not reject the cache
                    # for holding only the USD-high subset.
                    diag["parseable_rows"] = max(
                        diag["parseable_rows"], raw_rows)
                    diag["raw_min"] = raw_min
                    diag["raw_max"] = raw_max
            return events, max(age, 0.0), diag
        except Exception:
            return None

    def _save_cache(self, events: list[NewsEvent],
                    diag: dict | None = None) -> None:
        if self.cache_path is None:
            return
        try:
            payload = {
                "ts": time.time(),
                "events": [{"title": e.title,
                            "time": e.time.isoformat(),
                            "impact": e.impact,
                            "country": e.country} for e in events],
            }
            if diag:
                payload["raw_rows"] = diag.get("raw_rows", 0)
                for key in ("raw_min", "raw_max"):
                    value = diag.get(key)
                    payload[key] = value.isoformat() \
                        if isinstance(value, datetime) else None
            atomic_write_json(self.cache_path, payload)
        except Exception:
            pass
