"""Data-health gate: fail closed on stale or incomplete feed data.

The system is closed-bar-driven — intra-bar tick delays are irrelevant; only
missing CLOSED bars matter. This module answers one question per cycle: "is
the bar data fresh enough to trade on?" If not, the live loop must SKIP the
entire cycle: no tier evaluation, no monitor logging, no new entries. Open
positions are untouched (broker-held stops).

This is NOT a monitor Status (NOMINAL/WATCH/DEGRADED/HALT) — those describe
strategy health. Data health is a pipeline precondition. Conflating them
would corrupt recovery logic (e.g., a feed outage must not start the 7-day
HALT recovery clock).

Monitor interaction: skipped cycles write no lines to checks.jsonl, so
_sustained_degraded()'s window counter pauses naturally — neither advancing
(false HALT) nor resetting (amnesty for a degrading strategy).
"""
import base64
import binascii
import json
import math
import os
import re
import stat as _stat
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from zoneinfo import ZoneInfo

H4_SECONDS = 4 * 3600
H4_TOLERANCE = timedelta(minutes=30)   # normal broker feed delay after close
D1_TOLERANCE = timedelta(hours=6)      # daily bar must arrive within 6h of its 17:00 ET close


#: Reason phrase dissent (data13c): a verdict whose own words
#: say the feed is dead/gap/stale is not healthy, whatever the
#: boolean beside it claims.  Negated/resolved phrases
#: ("no gap", "gap recovered") are honest health.
_DISSENT_RE = re.compile(
    r"\b(?:dead|stale|gap|missing|outage|unhealthy|offline|"
    r"disconnected|unknown|overdue|incomplete|partial|frozen|"
    r"halted|failed|failure|error|down|no data|not healthy)\b")
_DISSENT_NEGATED_RE = re.compile(
    r"\b(?:no|not|never|zero)\s+(?:a\s+)?"
    r"(?:dead|stale|gap|missing|outage|unknown|overdue|"
    r"incomplete|partial|frozen|halted|error)\b"
    r"|\b(?:gap|outage|stale|missing)\s+"
    r"(?:ended|recovered|closed|resolved|cleared)\b"
    r"|\brecovered\s+(?:after|from)\b[^.]*")


def _reason_dissents(reason) -> bool:
    if not isinstance(reason, str):
        return True
    text = str.__str__(reason).strip().casefold()
    if not text:
        return True
    return bool(_DISSENT_RE.search(
        _DISSENT_NEGATED_RE.sub(" ", text)))


def _healthy_verdict(healthy, reason, gap, stale) -> bool:
    return healthy is True and _stored_number(gap) == 0 \
        and stale is False and not _reason_dissents(reason)


@dataclass
class DataHealth:
    healthy: bool
    reason: str
    h4_gap_bars: int = 0      # expected H4 closes missing
    d1_stale: bool = False

    def __bool__(self) -> bool:
        # Only a real True is healthy: "false"/1/junk shapes
        # are truthy and would end a gap on fabricated health.
        # A self-contradictory record (healthy with missing
        # bars / a stale D1) is forged or corrupt, never a
        # fresh verdict (data7b).
        return _healthy_verdict(
            self.healthy, self.reason, self.h4_gap_bars,
            self.d1_stale)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(
        tzinfo=timezone.utc)


# ASCII digits only: a respelled instant (fullwidth digits,
# zero-width, separator variants, date+tz or time-only guesses,
# +00:60 / +23:59 offsets) is not an instant (data7b).
_INSTANT_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
    r"(:[0-9]{2}(\.[0-9]{1,9})?)?"
    r"\s*(Z|(?P<off>[+-][0-9]{2}:?[0-9]{2}))?$")
_DT_FIELDS = ("year", "month", "day", "hour", "minute", "second",
              "microsecond", "fold")


def _canonical_dt(value) -> datetime | None:
    """``value`` as a plain aware UTC datetime, or None.

    Stored values only: a datetime subclass whose astimezone/
    tzinfo claims a fresh instant over ancient stored fields,
    and a str subclass whose replace/contains invent a fresh
    stamp, are read as what they ARE (data7b).  Naive is UTC
    (the feed convention).  Only exact timezone/ZoneInfo tzinfo
    is trusted — a lying tzinfo subclass can shift the instant
    it claims to merely label."""
    try:
        if isinstance(value, str):
            plain = str.__str__(value).strip()
            m = _INSTANT_RE.match(plain)
            if not m:
                return None
            off = m.group("off")
            if off:
                digits = off[1:].replace(":", "")
                oh, om = int(digits[:2]), int(digits[2:])
                if om > 59 or oh * 60 + om > 14 * 60:
                    return None
            value = datetime.fromisoformat(
                plain.replace("Z", "+00:00"))
        if not isinstance(value, datetime):
            return None
        # pandas NaT: stored fields are the minimum datetime and
        # it compares unequal to itself.
        if value != value:  # noqa: PLR0124 — NaT self-inequality
            return None
        fields = {name: getattr(datetime, name).__get__(value)
                  for name in _DT_FIELDS}
        tz = datetime.tzinfo.__get__(value)
        if tz is not None and type(tz) not in (timezone, ZoneInfo):
            return None
        plain_dt = datetime(**fields, tzinfo=tz or timezone.utc)
        return plain_dt.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 — degenerate stamp = absent
        return None


def _close_or_none(value, now: datetime,
                   max_future: timedelta) -> datetime | None:
    """Normalize a latest-close stamp; degenerate = missing.

    Naive is UTC (the feed convention), ISO strings parse.
    NaT/None/garbage/ancient stamps are missing bars, never
    fresh ones.  A close beyond a small clock skew in the
    future is a forming/corrupt bar, not a closed one
    (feed4c: +3h H4 / +12h D1 closes read fresh and masked a
    missing bar behind a poisoned cursor)."""
    if value is None:
        return None
    ts = _canonical_dt(value)
    if ts is None or ts.year < 2000 or ts - now > max_future:
        return None
    return ts


def _parse_now(value) -> datetime | None:
    """A provided ``now`` as an aware UTC instant, or None when
    degenerate (garbage/NaT/numeric/ancient/far-future).  A
    year-9999 ``now`` with year-9999 closes read "feed fresh"
    with h4_gap_bars=0 fabricated; a live health reading's
    clock is never a year away from the wall."""
    if value is None or isinstance(value, bool):
        return None
    ts = _canonical_dt(value)
    if ts is None:
        return None
    wall = datetime.now(timezone.utc)
    # A reading's clock is never days ahead of the wall
    # (feed4c: wall+365d with matching closes read fresh).
    # Two weeks of slack keeps explicit near-future readings
    # (holiday rehearsals) honest without admitting a fake era.
    if ts.year < 2000 or ts > wall + timedelta(days=14):
        return None
    return ts


def _now_or_wall(value) -> datetime:
    """A reading's ``now``: degenerate falls back to the wall
    clock, never crashes (gap tracking must keep running)."""
    return _parse_now(value) or datetime.now(timezone.utc)


def _stamp_or_none(value) -> datetime | None:
    if value is None or isinstance(value, bool):
        return None
    ts = _canonical_dt(value)
    if ts is None:
        return None
    return ts if 2000 <= ts.year <= 2100 else None


def _floor_4h(ts: datetime) -> datetime:
    """Latest H4 close boundary at or before ``ts``.

    Broker H4 bars open on server time (00/04/.../20), which
    is 17:00/21:00/01:00/... ET all year — closes on the same
    ET grid.  The old UTC-epoch floor (00/04/08Z) coincides
    only in summer; in winter it invented a missing H4 bar
    every day from 30 minutes past each UTC boundary
    (dayroll lane 2026-12-13)."""
    from zoneinfo import ZoneInfo
    ny = ts.astimezone(ZoneInfo("America/New_York"))
    anchor = ny.replace(hour=17, minute=0, second=0,
                        microsecond=0)
    if anchor > ny:
        anchor -= timedelta(days=1)
    steps = int((ny - anchor).total_seconds()) // H4_SECONDS
    return (anchor + timedelta(seconds=steps * H4_SECONDS)
            ).astimezone(timezone.utc)


def check_data_health(latest_h4_close: datetime | None,
                      latest_d1_close: datetime | None,
                      now: datetime | None = None) -> DataHealth:
    """Validate bar freshness. All timestamps UTC.

    latest_h4_close: close time of the newest H4 bar we hold (None = none).
    latest_d1_close: close time of the newest D1 bar we hold (None = none).
    """
    if now is None:
        now = datetime.now(timezone.utc)
    else:
        parsed_now = _parse_now(now)
        if parsed_now is None:
            # Honest unknown, never a fabricated fresh/gap read
            # off a clock that cannot be the wall clock.
            return DataHealth(
                False,
                "data health unknown: now unreadable",
                h4_gap_bars=0, d1_stale=True)
        now = parsed_now
    # A close stamp more than the grid skew in the future
    # is a forming bar stamped at its future close, not a
    # closed bar (data11c: +25m off-grid and on-grid future
    # closes read fresh over a missing close).
    latest_h4_close = _close_or_none(
        latest_h4_close, now, timedelta(minutes=5))
    latest_d1_close = _close_or_none(
        latest_d1_close, now, timedelta(minutes=5))
    # A close stamp must sit on a real grid (data10c): a
    # forming bar stamped a minute ago, or a midday stamp
    # dressed as the D1 close, is not a closed bar — it read
    # "feed fresh" over a missing close.  Both honest caller
    # conventions stand: ET-grid closes (17:00 ET D1) and
    # UTC-stamped frames (00:00Z D1, 4h-UTC H4), each with
    # five minutes of clock skew around the grid point.
    def _skew(ts, step_s, anchor_s):
        pos = (ts.timestamp() - anchor_s) % step_s
        return min(pos, step_s - pos) <= 300
    # A future stamp inside the skew tolerance is a clock
    # ahead of ours only when it sits on the grid within
    # that skew; an off-grid stamp either side of now is
    # the forged/forming shape (data11c).
    if latest_h4_close is not None and not (
            _skew(latest_h4_close, H4_SECONDS,
                  _floor_4h(latest_h4_close).timestamp())
            or _skew(latest_h4_close, H4_SECONDS, 0)):
        latest_h4_close = None
    if latest_d1_close is not None:
        _ny = latest_d1_close.astimezone(
            ZoneInfo("America/New_York"))
        _et_close = _ny.replace(hour=17, minute=0, second=0,
                                microsecond=0)
        # Yesterday's 17:00 ET is the other neighbour.
        if abs((latest_d1_close - _et_close)
               .total_seconds()) > 300 and not _skew(
                latest_d1_close, 86400, 0) and abs(
                (latest_d1_close
                 - (_et_close - timedelta(days=1)))
                .total_seconds()) > 300:
            latest_d1_close = None
    # Calendar-closed is not a feed gap (2026-12-12 feed lane):
    # over the weekend / daily break no new H4/D1 bars exist, so
    # freshness is judged as of the last market close (17:00 ET),
    # not as of wall-clock now — otherwise every Saturday reads
    # as a multi-bar outage and escalation clocks run on air.
    from .market_hours import last_market_close, xauusd_market_open
    if not xauusd_market_open(now):
        # Last REAL close (Fri 17:00 ET weekend, Thu 17:00
        # before Good Friday, Dec 24 14:00 before Christmas).
        # The old same-day-17:00 walk stopped on phantom
        # holiday closes and invented multi-bar gaps.
        close = last_market_close(now)
        if close is not None:
            now = close
            # A bar stamped after the last market close (a
            # fabricated Saturday bar) is not a closed bar:
            # it masked a missing Friday all weekend (data8c).
            if latest_h4_close is not None and \
                    latest_h4_close - now > H4_TOLERANCE:
                latest_h4_close = None
            if latest_d1_close is not None and \
                    latest_d1_close - now > H4_TOLERANCE:
                latest_d1_close = None

    # --- H4: every completed 4h window must have its bar ---
    expected_h4 = _floor_4h(now)  # last completed window closed here
    # Judge the older expected bar ALWAYS (feed4c): inside the
    # tolerance window the newest bar may legitimately lag, but
    # the bar before it is long overdue — tolerance masked a
    # 30d gap 10 minutes past a boundary, and the weekend
    # rewind masked a missing Friday all weekend.
    overdue_h4 = (expected_h4 if now - expected_h4 >= H4_TOLERANCE
                  else expected_h4 - timedelta(hours=4))
    h4_gap = 0
    if latest_h4_close is None or latest_h4_close < overdue_h4:
        have = latest_h4_close or overdue_h4 - timedelta(hours=4)
        h4_gap = max(1, round(
            (overdue_h4 - have).total_seconds() / H4_SECONDS))

    # --- D1: the last session's bar must exist within
    # tolerance of its 17:00 ET close.  The old 00:00Z
    # expectation read stale every weekday daytime (the real
    # D1 close is 22:00Z winter / 21:00Z summer, so the newest
    # closed D1 always predates today's UTC midnight) and all
    # Monday (dayroll lane 2026-12-13).
    d1_stale = False
    expected_d1 = last_market_close(now - D1_TOLERANCE)
    if expected_d1 is not None and (
            latest_d1_close is None
            or latest_d1_close < expected_d1):
        d1_stale = True

    if h4_gap:
        return DataHealth(False, f"H4 feed gap: {h4_gap} expected bar(s) missing",
                          h4_gap_bars=h4_gap, d1_stale=d1_stale)
    if d1_stale:
        return DataHealth(False, "D1 feed stale: latest daily close overdue",
                          d1_stale=True)
    return DataHealth(True, "feed fresh")


# ---------------------------------------------------------------------------
# Staleness escalation policy.
#
# The maximum allowable stale duration is POSITION-AWARE, not a single number:
#
#   FLAT (no open positions): indefinite skipping is safe. Nothing is at
#     risk, so there is nothing to protect. Ops alert at 48h anyway — a gap
#     that long usually means feed misconfiguration (wrong symbols, changed
#     bar times, dead credentials), not a transient outage.
#
#   HOLDING POSITIONS: 24h maximum. Rationale: 24h = 6 H4 bars = 1 full D1
#     bar. Beyond 24h blind, an entire daily regime reassessment (the T1 gate
#     that authorized the position) has been missed. The broker-held stops
#     still bound the loss, but the trade thesis can no longer be monitored.
#
# The intervention is ALERTING + RECONCILIATION, never blind trading:
#   - Alert the operator (Telegram): gap duration, open heat, last bar times.
#   - Do NOT auto-flatten: liquidating without prices is panic, not
#     fail-closed. The stops already bound the risk.
#   - On recovery: backfill missing bars in order, re-run T1/T2 on fresh
#     data, reconcile journal against broker positions.
# Each threshold fires ONCE per gap (no alert spam every cycle).
# ---------------------------------------------------------------------------

MAX_STALE_WITH_POSITIONS = timedelta(hours=24)
MAX_STALE_FLAT = timedelta(hours=48)


@dataclass
class GapEvent:
    kind: str  # "started" | "escalated" | "ended"
    started_at: str
    ended_at: str | None
    duration: timedelta
    h4_gap_bars: int
    heat_at_start_pct: float
    reason: str


#: Cap for a reported missing-bar count: a forged 10**400 in
#: gap_state.json crashed GapTracker init (float overflow)
#: before quarantine could run.
MAX_GAP_BARS = 100000


def _stored_number(value) -> float | None:
    """``value`` as its stored float, or None.

    Lying subclasses are read as what they ARE: a float/int/
    Fraction subclass whose __float__ claims 0.0 over a stored
    5.0 (holding heat / a real gap) must not read flat/gapless
    (data7b).  Exact Fraction and real numpy scalars keep their
    honest value; bool/str/Decimal/masked are not measurements.
    """
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, float):
            return float.__float__(value)
        if isinstance(value, int):
            return float(int.__int__(value))
        if isinstance(value, Fraction):
            # Stored numerator/denominator via the base
            # descriptors: __float__/numerator claims ignored.
            num = Fraction.__dict__["numerator"].fget(value)
            den = Fraction.__dict__["denominator"].fget(value)
            return num / den
        if type(value).__module__.startswith("numpy"):
            import numpy as np
            if isinstance(value, (np.integer, np.floating)) \
                    and not isinstance(value, np.bool_):
                return float(np.asarray(value).item())
    except (OverflowError, ValueError):
        return None
    return None


def _heat_or_holding(value) -> float:
    """Heat at gap start.  Unknown/degenerate heat assumes
    HOLDING (1.0): NaN heat compared False against > 0 and
    silently stretched the escalation threshold 24h -> 48h.
    Stored numerics only — "0" string heat read flat, a lying
    float subclass claimed flat over stored holding heat, and
    float(10**400) raised OverflowError."""
    v = _stored_number(value)
    if v is None:
        return 1.0
    if not math.isfinite(v) or v < 0:
        return 1.0
    # Denormal/epsilon heat is degenerate, not a measured
    # flat book: assume holding (data8c).
    if 0 < v < 1e-9:
        return 1.0
    return min(v, 10000.0)


def _gap_bars(value) -> int:
    v = _stored_number(value)
    if v is None:
        # A huge stored int is a real, huge gap; other junk is 0.
        if isinstance(value, int) and not isinstance(value, bool) \
                and int.__int__(value) > 0:
            return MAX_GAP_BARS
        return 0
    # int(inf) raises OverflowError; NaN/inf bars are absent.
    if not math.isfinite(v):
        return 0
    return max(0, min(math.ceil(v), MAX_GAP_BARS))


_SECRET_RE = re.compile(
    r"(?i)([\"']?(?:api[._\- ]?key|private[._\- ]?key|"
    r"signing[._\- ]?key|access[._\- ]?key|ssh[._\- ]?key|"
    r"master[._\- ]?key|pass[._\- ]?word|passphrase|"
    r"access[._\- ]?token|auth[._\- ]?token|seed[._\- ]?phrase|"
    r"recovery[._\- ]?phrase|access[._\- ]?code|"
    r"backup[._\- ]?code|verification[._\- ]?code|"
    r"token|secret|password|passwd|pwd|otp|jwt|mnemonic|"
    r"hmac|passcode|private|signature|pin|auth|seed|"
    # Plain-English labels (data12c).
    r"login[._\- ]?code|one[._\- ]?time[._\- ]?code|"
    r"recovery[._\- ]?code|card[._\- ]?number|"
    r"account[._\- ]?number|social[._\- ]?security|"
    r"date[._\- ]?of[._\- ]?birth|passport|"
    r"security[._\- ]?answer|key[._\- ]?value|"
    r"authvalue|seedvalue|csrf|cvv|iban|ssn|login|"
    r"authorization|bearer|credential)[\"']?"
    r"(?:\s*[:=]\s*|\s+is\s+)|\bbearer\s+)\S+")
_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|passphrase|pwd|otp|"
    r"hmac|passcode|private|signature|auth|seed)"
    r"\s+(\S+)")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s",
                       "!": "i"})
_SECRET_WORDS = {"token", "secret", "password", "passwd",
                 "passphrase", "credential", "authorization",
                 "bearer", "key", "pwd", "otp", "jwt", "mnemonic",
                 "hmac", "passcode", "private", "signature",
                 "pin", "auth", "seed"}
_SECRET_SHAPE_RE = re.compile(
    r"(?i:-----BEGIN [A-Z ]*PRIVATE KEY-----)\s*\S+"
    r"|(?:sk-live-|sk-proj-)[A-Za-z0-9_-]{6,}"
    r"|\b(?:sk-|gh[pousr]_)[A-Za-z0-9_-]{8,}"
    r"|gh[pousr]_[A-Za-z0-9_-]{8,}"
    r"|github_pat_[A-Za-z0-9_]{8,}"
    r"|AKIA[0-9A-Z]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|\b[0-9]{6,}:[A-Za-z0-9_-]{25,}\b")


def _decode_encoded(text: str) -> str:
    """Percent/entity-encoded spellings are the same text:
    %74oken / &#116;oken / token%3D... (data9c)."""
    text = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF
        else m.group(0), text)
    text = re.sub(r"\\x([0-9a-fA-F]{2})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"%([0-9a-fA-F]{2})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"&#x([0-9a-fA-F]+);",
                  lambda m: chr(int(m.group(1), 16)), text)
    return re.sub(r"&#([0-9]+);",
                  lambda m: chr(int(m.group(1))), text)


def _fold_leet_tokens(text: str) -> str:
    """Leet/diacritic secret words fold to their plain name
    (t0ken/p@ssword/tökën); honest numbers/words untouched."""
    def _sub(m):
        token = m.group(0)
        folded = token.translate(_LEET).casefold()
        return folded if folded in _SECRET_WORDS else token
    return re.sub(r"[A-Za-z0-9@$!]+", _sub, text)



def _encoded_secret_token(token: str, depth: int = 0) -> bool:
    """A base64/hex token decoding (possibly twice, data11c)
    to a secret shape is that secret, never an innocent
    reason word."""
    if depth > 3:
        return False
    candidates = []
    if re.fullmatch(r"[0-9A-Fa-f]+", token) \
            and len(token) % 2 == 0 and len(token) >= 24:
        try:
            candidates.append(bytes.fromhex(token))
        except ValueError:
            pass
    padded = token.rstrip("=")
    padded += "=" * (-len(padded) % 4)
    try:
        candidates.append(base64.b64decode(
            padded, altchars=b"-_", validate=False))
    except (binascii.Error, ValueError):
        pass
    if re.fullmatch(r"[A-Z2-7]+={0,6}", token) \
            and len(token) >= 16:
        padded = token.rstrip("=")
        padded += "=" * (-len(padded) % 8)
        try:
            candidates.append(base64.b32decode(padded))
        except (binascii.Error, ValueError):
            pass
    for raw in candidates:
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if decoded.isprintable() and (
                _SECRET_SHAPE_RE.search(decoded)
                or re.search(
                    r"(?i)(?:token|secret|password|api[_-]?key|"
                    r"hmac|passcode|auth|seed)\s*[:=]", decoded)
                or _encoded_secret_token(
                    decoded.strip(), depth + 1)):
            return True
    return False


def _decoded_alias(text: str) -> str | None:
    """Whole-key encoded alias (data10c): base64/hex/
    quoted-printable ``b3Blbl9nYXA=`` is ``open_gap``."""
    token = text.strip()
    candidates = []
    if "=" in token and re.search(r"=[0-9A-Fa-f]{2}", token):
        candidates.append(re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), token))
    if re.fullmatch(r"[0-9A-Fa-f]+", token) \
            and len(token) % 2 == 0 and len(token) >= 4:
        try:
            candidates.append(
                bytes.fromhex(token).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", token) \
            and len(token) >= 4:
        padded = token.rstrip("=")
        padded += "=" * (-len(padded) % 4)
        try:
            candidates.append(base64.b64decode(
                padded, altchars=b"-_", validate=False,
            ).decode("utf-8"))
        except (binascii.Error, ValueError, UnicodeDecodeError):
            pass
    for decoded in candidates:
        if decoded and decoded != token \
                and decoded.isprintable() \
                and re.fullmatch(r"[A-Za-z0-9_ .\-]+", decoded):
            return decoded
    return None


def _clean_reason(value) -> str:
    """One bounded, secret-free line for alerts/logs.

    A reason carrying api_key=/Bearer credentials rode verbatim
    into the operator alert and gap log; zero-width/fullwidth
    respellings of the key name evaded naive redaction, so the
    text is NFKC-folded and format chars stripped first
    (data7b)."""
    # Stored text only: an evil str subclass's __str__ (or a
    # non-str object's) claims a different reason — secret-
    # bearing or huge — than the record holds (data8c).
    text = str.__str__(value) if isinstance(value, str) \
        and value else "health unknown"
    text = unicodedata.normalize(
        "NFKD", _decode_encoded(text[:10000]))
    text = "".join(
        c for c in text
        if unicodedata.category(c) not in ("Cf", "Cs")
        and not unicodedata.category(c).startswith("M"))
    text = _fold_leet_tokens(text.translate(_HOMOGLYPHS))
    # Spaced-letter secret key (data11c): "t o k e n = ..."
    # is the same assignment wearing spaces.
    text = re.sub(
        r"(?i)\b(?:t\s+o\s+k\s+e\s+n|s\s+e\s+c\s+r\s+e\s+t|"
        r"p\s+a\s+s\s+s\s+w\s+o\s+r\s+d|a\s+u\s+t\s+h|"
        r"s\s+e\s+e\s+d)(\s*[:=])",
        lambda m: m.group(0).replace(" ", ""), text)
    # Encoded/split secret parity with the export modules
    # (data10c): a base64/hex secret shape or "sk live ..."
    # rode the gap reason into the alert and log verbatim.
    # Grouped/wrapped base64 (data12c) is the same secret.
    text = re.sub(
        r"(?:[A-Za-z0-9+/=_-]{4,8}[ \n]){2,}"
        r"[A-Za-z0-9+/=_-]{2,}",
        lambda m: "<redacted>" if _encoded_secret_token(
            re.sub(r"[ \n]", "", m.group(0)))
        else m.group(0), text)
    text = re.sub(
        r"[A-Za-z0-9+/=_-]{12,}",
        lambda m: "<redacted>"
        if _encoded_secret_token(m.group(0)) else m.group(0),
        text)
    text = re.sub(
        r"(?i)\bsk[\s\-_.]*live[\s\-_.]*[A-Za-z0-9_-]{6,}",
        "<redacted>", text)
    text = _SECRET_SHAPE_RE.sub("<redacted>", text)
    text = _SECRET_SPACE_RE.sub(
        lambda m: f"{m.group(1)}=<redacted>"
        if len(m.group(2)) >= 8 and (
            any(c.isdigit() for c in m.group(2))
            or (any(c.islower() for c in m.group(2))
                and any(c.isupper() for c in m.group(2))))
        else m.group(0), text)
    text = _SECRET_RE.sub(
        lambda m: "Bearer <redacted>"
        if "=" not in m.group(0) and ":" not in m.group(0)
        else m.group(0).split("=")[0].split(":")[0]
        + "=<redacted>", text)
    return " ".join(text.split())[:300] or "health unknown"


def _stored_dict(value) -> dict | None:
    """Underlying dict with plain keys, or None.  A dict
    subclass whose get() invents content (no open gap over a
    stored one) reads as its storage; duplicate keys after
    plain canonicalization are corrupt, never last-wins."""
    if not isinstance(value, dict):
        return None
    out = {}
    for key, val in dict.items(value):
        if not isinstance(key, str):
            return None
        plain = str.__str__(key)
        if plain in out:
            return None
        out[plain] = val
    return out


_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "і": "i", "ј": "j", "ѕ": "s", "һ": "h",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "χ": "x",
})


def _canon_key(key: str) -> str:
    # Compact identity: opengap / 0pen_gap / open-gap are one
    # respelled key, never a second state beside the first
    # or a silently dropped gap (data9c).
    alias = _decoded_alias(str.__str__(key))
    if alias is not None:
        return _canon_key(alias)
    folded = unicodedata.normalize(
        "NFKD", _decode_encoded(str.__str__(key)))
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M")
        and unicodedata.category(ch) != "Cf")
    folded = folded.translate(_HOMOGLYPHS).casefold()
    folded = folded.translate(_LEET)
    return re.sub(r"[^a-z0-9]", "", folded)


def _respelled(section: dict, known) -> bool:
    known_canon = {_canon_key(k) for k in known}
    return any(k not in known
               and _canon_key(k.strip()) in known_canon
               for k in section)


def _valid_gap_state(raw) -> dict | None:
    """Total validation of the persisted gap state.  A partial
    open_gap is repaired field-by-field (the gap itself is
    real); a non-dict / unparseable-start shape is corrupt."""
    raw = _stored_dict(raw)
    if raw is None or set(raw) - {"open_gap"} \
            or _respelled(raw, ("open_gap",)):
        # Unknown keys are a second voice beside the state
        # (data10c): silently dropping a "gap"/"token" key
        # pretended the sidecar held only what we read.
        # A respelled duplicate ("open_gаp" beside open_gap)
        # is a second read of the gap state (modes7c).
        return None
    gap = raw.get("open_gap")
    if gap is None:
        return {"open_gap": None}
    gap = _stored_dict(gap)
    if gap is None or set(gap) - {
            "started_at", "h4_gap_bars", "heat_at_start_pct",
            "alerted"} or _respelled(gap, (
            "started_at", "h4_gap_bars", "heat_at_start_pct",
            "alerted")):
        return None
    started = _canonical_dt(gap.get("started_at"))
    if started is None or not 2000 <= started.year <= 2100:
        # Year-0001 start read as a 739963-day gap; quarantine.
        return None
    return {"open_gap": {
        "started_at": started.isoformat(),
        "h4_gap_bars": _gap_bars(gap.get("h4_gap_bars")),
        "heat_at_start_pct": _heat_or_holding(
            gap.get("heat_at_start_pct")),
        # Only a real True already alerted: "false" is
        # truthy and would silence the escalation forever.
        "alerted": gap.get("alerted") is True,
    }}


class GapTracker:
    """Tracks feed gaps across cycles; fires position-aware escalations."""

    def __init__(self, state_dir: str):
        # A state_dir that is a file (or junk) raised
        # FileExistsError/TypeError and killed the cycle.
        # Degrade to in-memory tracking, named on the tracker:
        # escalation still fires this process, persistence is
        # honestly absent rather than pretended.
        self.disabled = False
        self.state_error: str | None = None
        self._save_blocked = False
        # Stored path only: a str subclass claiming another
        # directory, and a Path subclass whose __fspath__ lies
        # (its stored path is not honestly readable), must not
        # redirect gap state (data7b).  Junk is named without
        # echoing its repr (secret leakage).
        if isinstance(state_dir, str):
            state_dir = str.__str__(state_dir)
        elif type(state_dir) is Path:
            state_dir = os.fspath(state_dir)
        else:
            state_dir = ""
        if not state_dir or "\x00" in state_dir:
            self.disabled = True
            self.state_error = "state_dir unreadable"
            state_dir = "."
        self.state_dir = state_dir
        self.gap_path = os.path.join(self.state_dir,
                                     "data_gaps.jsonl")
        self.state_path = os.path.join(self.state_dir,
                                       "gap_state.json")
        if not self.disabled and os.path.islink(self.state_dir):
            # Gap state must land where named, not where a
            # planted link points (data8c).
            self.disabled = True
            self.state_error = "state_dir is a symlink"
        if not self.disabled:
            _abs = Path(self.state_dir)
            if not _abs.is_absolute():
                _abs = Path.cwd() / _abs
            if any(p.is_symlink() for p in _abs.parents):
                self.disabled = True
                self.state_error = \
                    "state_dir ancestor is a symlink"
        if not self.disabled:
            try:
                if os.name == "posix":
                    # Create by dir fd (data10c): makedirs by
                    # path followed an ancestor swapped for a
                    # symlink after the checks above.
                    os.close(self._open_state_dir(create=True))
                else:
                    os.makedirs(self.state_dir, exist_ok=True)
                    if os.path.islink(self.state_dir) \
                            or not os.path.isdir(self.state_dir):
                        raise NotADirectoryError(self.state_dir)
            except OSError as exc:
                self.disabled = True
                self.state_error = f"state_dir unusable: {exc}"
        if not self.disabled and (
                os.path.islink(self.state_path)
                or os.path.islink(self.gap_path)):
            self.disabled = True
            self.state_error = "gap state file is a symlink"
        self._state = {"open_gap": None} if self.disabled \
            else self._load()
        if not self.disabled and not os.path.exists(self.state_path):
            # Persist the initial state: the sidecar's presence is
            # the record that gap tracking is armed — a healthy
            # first run must not leave "no file" ambiguous with
            # "tracking never ran".
            self._save()

    def _open_state_dir(self, create: bool = False) -> int:
        """State dir pinned by fd, every ancestor O_NOFOLLOW
        (data10c): an ancestor swapped for a symlink after
        init cannot redirect gap state where the link points.
        POSIX only; callers fall back to revalidation +
        state_io where dir_fd is unavailable."""
        absolute = Path(self.state_dir)
        if not absolute.is_absolute():
            absolute = Path.cwd() / absolute
        dir_fd = os.open("/", os.O_RDONLY
                         | getattr(os, "O_DIRECTORY", 0))
        try:
            for part in absolute.parts[1:]:
                try:
                    nxt = os.open(
                        part, os.O_RDONLY
                        | getattr(os, "O_DIRECTORY", 0)
                        | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=dir_fd)
                except FileNotFoundError:
                    if not create:
                        raise
                    os.mkdir(part, 0o700, dir_fd=dir_fd)
                    nxt = os.open(
                        part, os.O_RDONLY
                        | getattr(os, "O_DIRECTORY", 0)
                        | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=dir_fd)
                os.close(dir_fd)
                dir_fd = nxt
        except BaseException:
            os.close(dir_fd)
            raise
        return dir_fd

    def _revalidate(self) -> bool:
        """Ancestor/file symlink re-check before every write:
        the init-time check alone let a post-init swap write
        through the link (data10c)."""
        absolute = Path(self.state_dir)
        if not absolute.is_absolute():
            absolute = Path.cwd() / absolute
        if os.path.islink(self.state_dir) or any(
                p.is_symlink() for p in absolute.parents) or \
                os.path.islink(self.state_path) or \
                os.path.islink(self.gap_path):
            self.state_error = \
                "gap state path is a symlink — not writing"
            return False
        return True

    def _load(self) -> dict:
        if os.path.exists(self.state_path):
            try:
                # One nonblocking fd, fstat on the opened file
                # (modes7c TOCTOU): stat-then-open let a FIFO
                # swapped in between block the cycle forever.
                if os.name == "posix":
                    _dir_fd = self._open_state_dir()
                    try:
                        fd = os.open(
                            "gap_state.json", os.O_RDONLY
                            | getattr(os, "O_NOFOLLOW", 0)
                            | getattr(os, "O_NONBLOCK", 0),
                            dir_fd=_dir_fd)
                    finally:
                        os.close(_dir_fd)
                else:
                    fd = os.open(self.state_path,
                                 os.O_RDONLY
                                 | getattr(os, "O_NOFOLLOW", 0)
                                 | getattr(os, "O_NONBLOCK", 0))
                try:
                    _st = os.fstat(fd)
                    if not _stat.S_ISREG(_st.st_mode) \
                            or _st.st_size > 1_000_000:
                        raise OSError("gap state not a sane file")
                    chunks = []
                    remaining = _st.st_size
                    while remaining > 0:
                        chunk = os.read(
                            fd, min(remaining, 65536))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        remaining -= len(chunk)
                    text = b"".join(chunks).decode(
                        "utf-8-sig")
                finally:
                    os.close(fd)
                _dup = []

                def _pairs(pairs):
                    keys = [k for k, _v in pairs]
                    canon = [_canon_key(k) for k in keys]
                    if len(keys) != len(set(keys)) \
                            or len(canon) != len(set(canon)):
                        _dup.append(True)
                    return dict(pairs)

                raw = json.loads(text, object_pairs_hook=_pairs)
                if _dup:
                    # Duplicate keys parsed last-wins: an
                    # open_gap shadowed by a trailing null
                    # vanished (modes7c).  Corrupt, quarantine.
                    raw = None
            except (json.JSONDecodeError, ValueError, OSError,
                    UnicodeDecodeError):
                raw = None
            state = _valid_gap_state(raw)
            if state is not None:
                return state
            # Corrupt/type-poisoned sidecar: quarantine the
            # evidence, start clean — never crash the cycle,
            # never silently trust nonsense shapes.
            try:
                if os.path.isfile(self.state_path) and \
                        not os.path.islink(self.state_path) and \
                        os.path.getsize(self.state_path) <= 1_000_000:
                    if os.name == "posix":
                        _dir_fd = self._open_state_dir()
                        try:
                            for _n in range(100):
                                _dst = "gap_state.corrupt" \
                                    if _n == 0 else \
                                    f"gap_state.corrupt.{_n}"
                                try:
                                    os.stat(_dst, dir_fd=_dir_fd,
                                            follow_symlinks=False)
                                except FileNotFoundError:
                                    os.rename(
                                        "gap_state.json", _dst,
                                        src_dir_fd=_dir_fd,
                                        dst_dir_fd=_dir_fd)
                                    break
                        finally:
                            os.close(_dir_fd)
                    else:
                        from ..state_io import quarantine
                        quarantine(self.state_path)
                else:
                    # Never move/overwrite a directory or huge
                    # file at the sidecar path (data10c): the
                    # next save truncated the evidence whole.
                    self._save_blocked = True
                    self.state_error = (
                        "gap state path is not a sane file — "
                        "left in place, tracking in memory")
            except Exception as exc:  # noqa: BLE001
                self._save_blocked = True
                self.state_error = f"quarantine failed: {exc}"
        return {"open_gap": None}

    def _save(self):
        if self.disabled or self._save_blocked:
            return
        if not self._revalidate():
            return
        try:
            if os.name != "posix":
                from ..state_io import atomic_write_json
                atomic_write_json(self.state_path, self._state)
                return
            text = json.dumps(self._state, allow_nan=False)
            dir_fd = self._open_state_dir()
            tmp = None
            tmp_id = None
            try:
                try:
                    st = os.stat("gap_state.json", dir_fd=dir_fd,
                                 follow_symlinks=False)
                    if not _stat.S_ISREG(st.st_mode) \
                            or st.st_nlink > 1:
                        raise OSError(
                            "gap state not a regular file")
                except FileNotFoundError:
                    pass
                for _attempt in range(100):
                    tmp = f".gap_state.{os.urandom(8).hex()}.tmp"
                    try:
                        fd = os.open(
                            tmp, os.O_WRONLY | os.O_CREAT
                            | os.O_EXCL
                            | getattr(os, "O_NOFOLLOW", 0),
                            0o600, dir_fd=dir_fd)
                        break
                    except FileExistsError:
                        continue
                else:
                    raise OSError("cannot create gap state temp")
                _tmp_st = os.fstat(fd)
                tmp_id = (_tmp_st.st_dev, _tmp_st.st_ino)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(text)
                    fh.flush()
                    os.fsync(fh.fileno())
                _now = os.stat(tmp, dir_fd=dir_fd,
                               follow_symlinks=False)
                if not _stat.S_ISREG(_now.st_mode) \
                        or _now.st_nlink != 1 \
                        or (_now.st_dev, _now.st_ino) != tmp_id:
                    raise OSError(
                        "gap state temp was swapped; "
                        "refusing to publish through it")
                os.replace(tmp, "gap_state.json",
                           src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                tmp = None
                os.fsync(dir_fd)
            finally:
                if tmp is not None:
                    try:
                        _now = os.stat(
                            tmp, dir_fd=dir_fd,
                            follow_symlinks=False)
                        if (_now.st_dev, _now.st_ino) == tmp_id:
                            os.unlink(tmp, dir_fd=dir_fd)
                    except OSError:
                        pass
                os.close(dir_fd)
        except Exception as exc:  # noqa: BLE001 — never crash cycle
            self.state_error = f"gap state save failed: {exc}"

    def _log(self, event: GapEvent):
        if self.disabled:
            return
        if not self._revalidate():
            return
        try:
            self._log_inner(event)
        except Exception as exc:  # noqa: BLE001 — never crash cycle
            self.state_error = f"gap log failed: {exc}"

    def _log_inner(self, event: GapEvent):
        record = {
            "kind": event.kind, "started_at": event.started_at,
            "ended_at": event.ended_at,
            "duration_s": event.duration.total_seconds(),
            "h4_gap_bars": event.h4_gap_bars,
            "heat_at_start_pct": event.heat_at_start_pct,
            "reason": event.reason,
        }
        if os.name != "posix":
            from ..state_io import append_jsonl
            append_jsonl(self.gap_path, record, fsync=True)
            return
        line = json.dumps(record, allow_nan=False) + "\n"
        dir_fd = self._open_state_dir()
        try:
            fd = os.open(
                "data_gaps.jsonl",
                os.O_RDWR | os.O_CREAT | os.O_APPEND
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0),
                0o600, dir_fd=dir_fd)
            try:
                st = os.fstat(fd)
                if not _stat.S_ISREG(st.st_mode) \
                        or st.st_nlink > 1:
                    raise OSError("gap log not a regular file")
                prefix = ""
                if st.st_size > 0:
                    # Torn final line stays one countable bad
                    # line; the new record survives it.
                    with os.fdopen(os.dup(fd), "rb") as fh:
                        fh.seek(-1, os.SEEK_END)
                        if fh.read(1) != b"\n":
                            prefix = "\n"
                os.write(fd, (prefix + line).encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            os.close(dir_fd)

    def update(self, health: DataHealth, now: datetime,
               current_heat_pct: float,
               started_at: datetime | None = None) -> GapEvent | None:
        """Call once per cycle with the freshness result.

        Returns a GapEvent when something noteworthy happens (gap started,
        escalation threshold crossed, gap ended), else None. Thresholds fire
        once per gap.

        started_at: backdate a newly-opened gap (startup path only). When the
        sidecars were lost during downtime, the feed's own staleness
        (health.h4_gap_bars) is the honest start estimate — better than
        pretending the gap began at restart, which would delay escalation.
        If the backdated start already exceeds the threshold, escalation
        fires on the first update, which is the correct fail-safe.
        """
        now = _now_or_wall(now)
        heat = _heat_or_holding(current_heat_pct)
        now_iso = now.isoformat()
        # Revalidate in-memory state (data4b audit): a corrupt
        # open_gap shape crashed update() on fromisoformat.
        validated = _valid_gap_state(
            self._state if isinstance(self._state, dict) else None)
        self._state = validated or {"open_gap": None}
        open_gap = self._state["open_gap"]
        # Only an exact, self-consistent DataHealth record is
        # a verdict: a duck-typed/flipping-property claim, or
        # healthy=True beside missing bars / a stale D1, is a
        # forged record self-certifying health — unhealthy
        # unknown, never a fabricated recovery (data7b).
        if type(health) is DataHealth:
            # Snapshot once: fields flipping between the
            # verdict read and the gap/reason read must not
            # split the record (data8c aliasing).
            _healthy, _reason, _gap, _stale = (
                health.healthy, health.reason,
                health.h4_gap_bars, health.d1_stale)
            healthy = _healthy_verdict(
                _healthy, _reason, _gap, _stale)
            reason = _clean_reason(_reason)
            gap_bars = _gap_bars(_gap)
        else:
            healthy = False
            reason = "health unknown"
            gap_bars = 0
        # Impossible arithmetic bound: no gap duration is
        # reported beyond a year (an ancient forged/backdated
        # start minted a 9847-day escalation); clamping keeps
        # the escalation itself firing.
        earliest = now - timedelta(days=366)

        if open_gap is not None:
            _started = _aware(datetime.fromisoformat(
                open_gap["started_at"]))
            if now < _started and _started - now \
                    <= timedelta(days=30):
                # Clock went backwards: a verdict stamped
                # before the gap began cannot end it, and the
                # start never moves forward to meet the clock
                # (that delayed escalation on every flip).
                # A start >30d in the future is a corrupt
                # sidecar and keeps the clamp below (data8c).
                return None
        if healthy:
            if open_gap is None:
                return None
            # Gap ended: close it out.
            started = min(max(_aware(datetime.fromisoformat(
                open_gap["started_at"])), earliest), now)
            duration = max(timedelta(0), now - started)
            event = GapEvent(
                kind="ended",
                # A corrupt future/ancient start never rides
                # the recovery record as fact (data9c).
                started_at=started.isoformat(),
                ended_at=now_iso, duration=duration,
                h4_gap_bars=open_gap["h4_gap_bars"],
                heat_at_start_pct=open_gap["heat_at_start_pct"],
                reason=(f"feed recovered after {duration}; "
                        f"backfill + reconcile before resuming entries"),
            )
            self._state["open_gap"] = None
            self._save()
            self._log(event)
            return event

        # Unhealthy: open or extend the gap.
        if open_gap is None:
            start = _stamp_or_none(started_at) or now
            # Future start = corrupt; ancient start is clamped
            # to the duration bound, never a millennia gap.
            start = min(max(start, earliest), now)
            start_iso = start.isoformat()
            open_gap = {
                "started_at": start_iso,
                "h4_gap_bars": gap_bars,
                "heat_at_start_pct": heat,
                "alerted": False,
            }
            self._state["open_gap"] = open_gap
            self._save()
            event = GapEvent(
                kind="started", started_at=start_iso, ended_at=None,
                duration=now - start,
                h4_gap_bars=gap_bars,
                heat_at_start_pct=heat, reason=reason,
            )
            self._log(event)
            return event

        # Gap ongoing: check escalation (once per gap).
        started = _aware(datetime.fromisoformat(
            open_gap["started_at"]))
        if started < earliest:
            started = earliest
            open_gap["started_at"] = started.isoformat()
        if started > now + timedelta(days=30):
            # Persisted far-future start (corrupt sidecar):
            # clamp + persist, else duration reads 0 and
            # escalation never fires.  A near-future start is
            # a backwards clock, handled above (data8c).
            started = now
            open_gap["started_at"] = now_iso
        duration = max(timedelta(0), now - started)
        if open_gap["alerted"] and duration \
                < MAX_STALE_WITH_POSITIONS:
            # No legitimate escalation fires before the 24h
            # holding threshold; a persisted alerted=True on a
            # young gap is forged/corrupt and would silence
            # the escalation forever (config4b).
            open_gap["alerted"] = False
        # CURRENT heat decides: a position opened during the
        # gap engages the 24h holding threshold (heat frozen
        # at gap start never did, and the +49h alert claimed
        # "while flat" with positions open).  Unknown current
        # heat reads holding via _heat_or_holding.
        holding = heat > 0
        threshold = MAX_STALE_WITH_POSITIONS if holding else MAX_STALE_FLAT
        if not open_gap["alerted"] and duration >= threshold:
            open_gap["alerted"] = True
            self._save()
            why = ("24h blind with open positions: full D1 regime cycle missed"
                   if holding else
                   "48h stale while flat: likely feed misconfiguration")
            event = GapEvent(
                kind="escalated", started_at=open_gap["started_at"],
                ended_at=None, duration=duration,
                h4_gap_bars=gap_bars,
                heat_at_start_pct=open_gap["heat_at_start_pct"],
                reason=f"OPERATOR ALERT — {why}; "
                       f"do not auto-flatten (no prices = no trading)",
            )
            self._log(event)
            return event

        # Update the running gap bar count (informational).
        open_gap["h4_gap_bars"] = max(
            _gap_bars(open_gap["h4_gap_bars"]), gap_bars)
        self._save()
        return None

# ---------------------------------------------------------------------------
# Live-loop contract (for the paper/broker loop — the loop owns this sequence):
#
#   1. Fetch latest closed H4 + D1 bars WITH their close timestamps.
#   2. health = check_data_health(h4_ts, d1_ts, now)
#      event = gap_tracker.update(health, now, current_heat_pct)
#      if not health: SKIP cycle entirely (no tiers, no monitor.check(),
#                     no entries). If event and event.kind == "escalated":
#                     page operator. If event.kind == "ended": backfill missing
#                     bars from broker history, feed them through on_bar() IN
#                     ORDER, reconcile journal vs broker positions, then resume.
#   3. Normal path: run T1->T2->T3->T4, monitor, journal.
#
# Open positions are never touched by this gate. Their stops live at the
# broker; a feed gap does not cancel risk controls already in place.
# ---------------------------------------------------------------------------
