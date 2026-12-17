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
        healthy, gap, stale = (self.healthy, self.h4_gap_bars,
                               self.d1_stale)
        return healthy is True \
            and _stored_number(gap) == 0 \
            and stale is False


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
    latest_h4_close = _close_or_none(
        latest_h4_close, now, timedelta(minutes=30))
    latest_d1_close = _close_or_none(
        latest_d1_close, now, timedelta(minutes=30))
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
    r"token|secret|password|passwd|pwd|otp|jwt|mnemonic|"
    r"authorization|bearer|credential)[\"']?"
    r"(?:\s*[:=]\s*|\s+is\s+)|\bbearer\s+)\S+")
_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|passphrase|pwd|otp)"
    r"\s+(\S+)")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s",
                       "!": "i"})
_SECRET_WORDS = {"token", "secret", "password", "passwd",
                 "passphrase", "credential", "authorization",
                 "bearer", "key", "pwd", "otp", "jwt", "mnemonic"}
_SECRET_SHAPE_RE = re.compile(
    r"(?i:-----BEGIN [A-Z ]*PRIVATE KEY-----)\s*\S+"
    r"|\b(?:sk-|gh[pousr]_)[A-Za-z0-9_-]{8,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{8,}"
    r"|\bAKIA[0-9A-Z]{12,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{8,}"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|\b[0-9]{6,}:[A-Za-z0-9_-]{25,}\b")


def _decode_encoded(text: str) -> str:
    """Percent/entity-encoded spellings are the same text:
    %74oken / &#116;oken / token%3D... (data9c)."""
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
    if raw is None or _respelled(raw, ("open_gap",)):
        # A respelled duplicate ("open_gаp" beside open_gap)
        # is a second read of the gap state (modes7c).
        return None
    gap = raw.get("open_gap")
    if gap is None:
        return {"open_gap": None}
    gap = _stored_dict(gap)
    if gap is None or _respelled(gap, (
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

    def _load(self) -> dict:
        if os.path.exists(self.state_path):
            try:
                # One nonblocking fd, fstat on the opened file
                # (modes7c TOCTOU): stat-then-open let a FIFO
                # swapped in between block the cycle forever.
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
                        os.path.getsize(self.state_path) <= 1_000_000:
                    from ..state_io import quarantine
                    quarantine(self.state_path)
                else:
                    # Never move a directory / huge file that
                    # happens to sit at the sidecar path.
                    self.state_error = (
                        "gap state path is not a sane file — "
                        "left in place, tracking in memory")
            except Exception as exc:  # noqa: BLE001
                self.state_error = f"quarantine failed: {exc}"
        return {"open_gap": None}

    def _save(self):
        if self.disabled:
            return
        if os.path.islink(self.state_path):
            self.state_error = "gap state file is a symlink"
            return
        try:
            from ..state_io import atomic_write_json
            atomic_write_json(self.state_path, self._state)
        except Exception as exc:  # noqa: BLE001 — never crash cycle
            self.state_error = f"gap state save failed: {exc}"

    def _log(self, event: GapEvent):
        if self.disabled:
            return
        if os.path.islink(self.gap_path):
            self.state_error = "gap log file is a symlink"
            return
        try:
            self._log_inner(event)
        except Exception as exc:  # noqa: BLE001 — never crash cycle
            self.state_error = f"gap log failed: {exc}"

    def _log_inner(self, event: GapEvent):
        from ..state_io import append_jsonl
        append_jsonl(self.gap_path, {
            "kind": event.kind, "started_at": event.started_at,
            "ended_at": event.ended_at,
            "duration_s": event.duration.total_seconds(),
            "h4_gap_bars": event.h4_gap_bars,
            "heat_at_start_pct": event.heat_at_start_pct,
            "reason": event.reason,
        }, fsync=True)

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
            healthy = _healthy is True \
                and _stored_number(_gap) == 0 \
                and _stale is False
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
