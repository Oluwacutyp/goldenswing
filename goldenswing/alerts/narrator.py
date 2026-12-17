"""Signal narrator — the alert text tells the story, not just the factors.

The caption keeps its ``Backing:`` bullet list (the evidence).  The
narrator is the lead paragraph above it: 2-4 sentences of plain trader
language, in event order, saying what actually happened to produce
this signal.

Rules:
- every claim comes from the parsed factors / alert fields — no
  invented numbers, no adjectives the score doesn't support;
- unknown or missing fields are SKIPPED, never hallucinated;
- ~60 words, readable on a phone.
"""
from __future__ import annotations

import math
import numbers
import re
from fractions import Fraction

# ---------------------------------------------------------------------------
# Factor-string parsing.
#
# The detector and playbooks emit factors as free-text strings (see
# golden/detector.py).  The narrator parses them with regexes rather than
# reaching into detector internals, so it works for every playbook whose
# signal carries a ``factors`` list.  Anything unparseable is ignored.
# ---------------------------------------------------------------------------

_SWEEP = re.compile(
    r"liquidity sweep of (sell-side|buy-side) pool @ ([\d.,]+), (\d+) bars? ago")
_CONFIRM_SWEEP = re.compile(r"(CHOCH|BOS) confirms the sweep reversal")
_FLIPPED = re.compile(r"trend already flipped with the sweep")
_AWAITING = re.compile(r"sweep reversal against structure \(awaiting CHoCH\)")
_CONT = re.compile(r"trend-aligned continuation \((up|down)\)")
_FRESH = re.compile(r"fresh (CHOCH|BOS) (\d+) bars? ago")
_MOM = re.compile(r"momentum aligned \(([+-][\d.]+) ATR\)")
_DISP = re.compile(r"(strong )?displacement ([\d.]+)x ATR")
_LEVEL = re.compile(r"price reacting at an (order block|fair value gap)")
_ROOM = re.compile(r"room to next liquidity pool: ([\d.]+)x ATR")
_COMPRESSED = re.compile(r"volatility compressed \(ATR p(\d+)\)")
_EXPANDED = re.compile(r"volatility expanded \(ATR p(\d+)\)")
_EXTENDED = re.compile(r"price is extended at the range extreme")
_PENALTY = re.compile(r"(buying in premium|selling in discount) — penalised")
_ZONE = re.compile(r"(long from discount|short from premium)")
_KZ = re.compile(r"(\w+) killzone")
_OVERLAP = re.compile(r"London/NY overlap")
_SQUEEZE = re.compile(r"Bollinger squeeze \(bandwidth p(\d+)\)")
_WALK = re.compile(r"walking the band with the move")
_WALK_OPP = re.compile(r"price walking the OPPOSITE band")
_REJ = re.compile(r"band-rejection wick supports the direction")
_REJ_BAD = re.compile(r"band rejected the move's direction")
_OTE = re.compile(r"entry inside the OTE zone")
_FIB = re.compile(r"price at Fib ([\d.]+)")
_FIB_CAP = re.compile(r"Fib ([\d.]+) caps the move just ahead")
_CLOUD_ABOVE = re.compile(r"above the Ichimoku cloud")
_CLOUD_BELOW = re.compile(r"below the Ichimoku cloud")
_CLOUD_IN = re.compile(r"inside the cloud — no-man's land")
_TK = re.compile(r"fresh TK cross in the direction")
_TWIST = re.compile(r"cloud twist in the direction")


_SESSION_NAMES = {
    "london": "London", "newyork": "New York",
    "new_york": "New York", "ny": "New York", "asia": "Asia",
    "asian": "Asia", "overlap": "London/NY overlap",
}

# A factor number with more digits than this is not a price or
# an ATR multiple — it is junk that float() would read as inf.
_MAX_NUM_TOKEN = 18
_MAX_AGE = 1000
_MAX_FRESH_AGE = 20
_MAX_ATR_MULT = 100.0
_MAX_PRICE = 1e12
_MAX_FACTORS = 50
_NEGATION = re.compile(
    r"\b(?:no|not|never|without|none|absent|failed|isn't|wasn't|"
    r"didn't|doesn't)\b", re.IGNORECASE)


_EXAMPLE = re.compile(
    r"\b(?:example|e\.g\.|hypothetical|illustrat\w*|"
    r"suppose|imagine|quoted?)\b", re.IGNORECASE)


def _search(pattern, text):
    """First match not negated by the words just before it:
    'no liquidity sweep of...' / 'not trend-aligned...' claim
    the opposite of the factor shape and must not narrate it.
    A match inside quotes, or under an example/hypothetical
    marker, is a mention, not evidence (tg7c: a quoted sweep
    example narrated as a real sweep)."""
    for match in pattern.finditer(text):
        prefix = text[:match.start()].rsplit(";", 1)[-1]
        words = prefix.split()[-5:]
        if _NEGATION.search(" ".join(words)):
            continue
        if _EXAMPLE.search(prefix):
            continue
        if prefix.count('"') % 2 == 1 or \
                prefix.count("\u201c") > prefix.count("\u201d"):
            continue            # inside a quoted mention
        return match
    return None


def _exact_str(value):
    if type(value) is str:
        return value
    if isinstance(value, str):
        return str.__getitem__(value, slice(None))
    return None


def _exact_sequence(value):
    if isinstance(value, list):
        return list.__getitem__(value, slice(None))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None)))
    return None


def _num(v) -> float | None:
    """Finite float for an honest int/float, else None.  Bool
    is not a measurement, a string never parses, a huge int
    is unknown — never inf, never a crash.  Stored value wins
    (tg6a): a float subclass claiming score 88 over a stored
    5, and a custom Real with no stored value, never narrate."""
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, int):
            f = float(int.__int__(v))
        elif isinstance(v, float):
            f = float.__float__(v)
        elif isinstance(v, Fraction):
            f = (Fraction.numerator.fget(v)
                 / Fraction.denominator.fget(v))
        elif isinstance(v, numbers.Real) and \
                type(v).__module__ == "numpy":
            f = float(v)
        else:
            return None
    except Exception:  # noqa: BLE001 — evil dress unknown
        return None
    return f if math.isfinite(f) else None


def _token_num(token: str, cap: float = _MAX_PRICE) -> float | None:
    if len(token) > _MAX_NUM_TOKEN:
        return None
    try:
        f = float(token.replace(",", ""))
    except ValueError:
        return None
    if not math.isfinite(f) or abs(f) > cap:
        return None
    return f


def _token_age(token: str, cap: int = _MAX_AGE) -> int | None:
    if len(token) > 6:
        return None
    age = int(token)
    return age if age <= cap else None


def _token_percentile(token: str) -> int | None:
    if len(token) > 3:
        return None
    value = int(token)
    return value if value <= 100 else None


def format_score(value: float) -> str:
    """A score as displayed, never rounded across a verdict
    boundary (tg7c: 59.97 printed "60.0" beside no GOLDEN
    star, 59.6 printed "60" in the email subject): precision
    grows until the printed number sits on the same side of
    the 60 threshold (and the 100 cap) as the real score."""
    if float(value).is_integer():
        return f"{value:.0f}"
    for places in (1, 2, 3, 4):
        shown = f"{value:.{places}f}"
        parsed = float(shown)
        if (parsed >= 60.0) == (value >= 60.0) and \
                (parsed >= 100.0) == (value >= 100.0):
            return shown
    return f"{value:.4f}"


def _cap(s: str) -> str:
    """Uppercase the first letter only — str.capitalize() would mangle
    ATR, TK, OTE and other acronyms mid-sentence."""
    return s[:1].upper() + s[1:] if s else s


def _bars_ago(n: int) -> str:
    if n <= 0:
        return "just now"
    if n == 1:
        return "one bar ago"
    return f"{n} bars ago"


def _fmt_px(x: float) -> str:
    return f"{x:,.1f}"


class _Facts:
    """Structured facts pulled out of the factor strings."""

    def __init__(self) -> None:
        self.sweep_side: str | None = None      # "sell-side" | "buy-side"
        self.sweep_level: float | None = None
        self.sweep_age: int | None = None
        self.confirm: str | None = None         # "CHOCH" | "BOS" (sweep confirm)
        self.flipped = False
        self.awaiting = False
        self.trend: str | None = None           # "up" | "down" (continuation)
        self.fresh_kind: str | None = None      # "CHOCH" | "BOS"
        self.fresh_age: int | None = None
        self.momentum: float | None = None
        self.disp: float | None = None
        self.disp_strong = False
        self.level: str | None = None           # "order block" | "fair value gap"
        self.room_atr: float | None = None
        self.compressed = False
        self.expanded = False
        self.extended = False
        self.penalty: str | None = None
        self.zone: str | None = None
        self.killzone: str | None = None
        self.overlap = False
        self.squeezed = False
        self.walk = False
        self.walk_opp = False
        self.rejection = False
        self.rejection_bad = False
        self.ote = False
        self.fib: float | None = None
        self.fib_cap: float | None = None
        self.cloud: str | None = None           # "above" | "below" | "inside"
        self.tk = False
        self.twist = False
        self.conflict = False
        self._conflicted: set = set()


def _set_fact(f: _Facts, name: str, value) -> bool:
    """First value wins; a DIFFERENT later value is a contradiction
    (fact dropped + flagged), never silent last-wins — duplicate
    opposing factors once narrated whichever came last as truth.
    Returns True only when this call newly set the fact."""
    if name in f._conflicted:
        return False
    current = getattr(f, name)
    if current is not None and current != value:
        f.conflict = True
        f._conflicted.add(name)
        setattr(f, name, None)
        return False
    setattr(f, name, value)
    return current is None


def _set_group(f: _Facts, key: str, pairs) -> None:
    if key in f._conflicted:
        return
    current = tuple(getattr(f, name) for name, _ in pairs)
    values = tuple(value for _, value in pairs)
    if any(v is not None for v in current) and current != values:
        f.conflict = True
        f._conflicted.add(key)
        for name, _ in pairs:
            setattr(f, name, None)
        return
    for name, value in pairs:
        setattr(f, name, value)


def _parse(factors) -> _Facts:
    f = _Facts()
    factors = _exact_sequence(factors)
    if factors is None:
        return f
    for s in factors[:_MAX_FACTORS]:
        # Stored factor wins (tg6a): a str subclass whose
        # slicing hides its stored negation ("no liquidity
        # sweep...") once narrated the sweep as fact.
        s = _exact_str(s)
        if s is None or len(s) > 500 or "\n" in s \
                or "\r" in s or "\x00" in s:
            continue
        m = _search(_SWEEP, s)
        if m:
            level = _token_num(m.group(2))
            age = _token_age(m.group(3))
            if level is None or level <= 0 or age is None:
                continue
            _set_group(f, "sweep", (("sweep_side", m.group(1)),
                                    ("sweep_level", level),
                                    ("sweep_age", age)))
            continue
        m = _search(_CONFIRM_SWEEP, s)
        if m:
            _set_fact(f, "confirm", m.group(1))
            continue
        if _search(_FLIPPED, s):
            f.flipped = True
            continue
        if _search(_AWAITING, s):
            f.awaiting = True
            continue
        m = _search(_CONT, s)
        if m:
            _set_fact(f, "trend", m.group(1))
            continue
        m = _search(_FRESH, s)
        if m:
            age = _token_age(m.group(2), _MAX_FRESH_AGE)
            if age is None:
                continue
            _set_group(f, "fresh", (("fresh_kind", m.group(1)),
                                    ("fresh_age", age)))
            continue
        m = _search(_MOM, s)
        if m:
            value = _token_num(m.group(1), _MAX_ATR_MULT)
            if value:
                _set_fact(f, "momentum", value)
            continue
        m = _search(_DISP, s)
        if m:
            value = _token_num(m.group(2), _MAX_ATR_MULT)
            # 0.0x ATR displacement is no claim; strength is
            # part of the first claim (tg7c: a later duplicate
            # respelled "strong" upgraded a plain displacement).
            if value and _set_fact(f, "disp", value):
                f.disp_strong = bool(m.group(1))
            continue
        m = _search(_LEVEL, s)
        if m:
            _set_fact(f, "level", m.group(1))
            continue
        m = _search(_ROOM, s)
        if m:
            value = _token_num(m.group(1), _MAX_ATR_MULT)
            if value:       # 0.0x ATR of room is no room claim
                _set_fact(f, "room_atr", value)
            continue
        m = _search(_COMPRESSED, s)
        if m:
            if _token_percentile(m.group(1)) is not None:
                f.compressed = True
            continue
        m = _search(_EXPANDED, s)
        if m:
            if _token_percentile(m.group(1)) is not None:
                f.expanded = True
            continue
        if _search(_EXTENDED, s):
            f.extended = True
            continue
        m = _search(_PENALTY, s)
        if m:
            _set_fact(f, "penalty", m.group(1))
            continue
        m = _search(_ZONE, s)
        if m:
            _set_fact(f, "zone", m.group(1))
            continue
        m = _search(_KZ, s)
        if m:
            # Session whitelist: "banana killzone" is not a
            # session claim the narrator may repeat.
            if m.group(1).lower() in _SESSION_NAMES:
                _set_fact(f, "killzone", m.group(1))
            continue
        if _search(_OVERLAP, s):
            f.overlap = True
            continue
        m = _search(_SQUEEZE, s)
        if m:
            if _token_percentile(m.group(1)) is not None:
                f.squeezed = True
            continue
        if _search(_WALK_OPP, s):
            f.walk_opp = True
            continue
        if _search(_WALK, s):
            f.walk = True
            continue
        if _search(_REJ_BAD, s):
            f.rejection_bad = True
            continue
        if _search(_REJ, s):
            f.rejection = True
            continue
        if _search(_OTE, s):
            f.ote = True
            continue
        m = _search(_FIB_CAP, s)
        if m:
            value = _token_num(m.group(1), 5.0)
            if value:
                _set_fact(f, "fib_cap", value)
            continue
        m = _search(_FIB, s)
        if m:
            value = _token_num(m.group(1), 5.0)
            if value:
                _set_fact(f, "fib", value)
            continue
        if _search(_CLOUD_IN, s):
            f.cloud = "inside" if f.cloud in (None, "inside") \
                else "conflict"
            continue
        if _search(_CLOUD_ABOVE, s):
            f.cloud = "above" if f.cloud in (None, "above") \
                else "conflict"
            continue
        if _search(_CLOUD_BELOW, s):
            f.cloud = "below" if f.cloud in (None, "below") \
                else "conflict"
            continue
        if _search(_TK, s):
            f.tk = True
            continue
        if _search(_TWIST, s):
            f.twist = True
            continue
    return f


def _get(ctx, *names, default=None):
    """Duck-typed field access: Alert, GoldenSignal, or plain
    dict.  Dict ctx is snapshotted to stored items first
    (tg6a lying get/__contains__); duplicate exact keys read
    as absent."""
    if isinstance(ctx, dict):
        exact = {}
        for key, item in dict.items(ctx):
            exact_key = _exact_str(key) \
                if isinstance(key, str) else key
            if exact_key in exact:
                return default
            exact[exact_key] = item
        for n in names:
            if n in exact:
                return exact[n]
        return default
    for n in names:
        v = getattr(ctx, n, None)
        if v is not None:
            return v
    return default


def narrate(signal_ctx) -> str:
    """Event-ordered narration of what happened to produce this signal.

    Accepts an Alert, a GoldenSignal, or a dict with ``factors`` /
    ``direction`` / ``targets`` / ``score`` keys.  Never raises on
    missing fields — it narrates what it can and skips the rest.
    """
    score = None
    has_evidence = False
    try:
        factors = _get(signal_ctx, "factors", default=[])
        direction = _get(signal_ctx, "direction", default=None)
        targets = _get(signal_ctx, "targets", default=[])
        score = _get(signal_ctx, "score", default=None)
        # A dict's keys or a string's characters are not
        # factors; anything but a list/tuple narrates nothing.
        f = _parse(factors)
        # Exactly +/-1 as an exact int (bool, np.bool_, 1.0 and
        # "1" are not directions): anything else has no side
        # to claim — the floor narrates, never a fabricated
        # buyers/sellers-in-control story.
        if score is not None:
            has_evidence = True
        _factor_list = _exact_sequence(factors) or []
        if any(_exact_str(x) is not None and _exact_str(x).strip()
               for x in _factor_list):
            has_evidence = True
        if type(direction) is not int or direction not in (1, -1):
            raise ValueError("direction unknown")
        has_evidence = True
        long = direction == 1
        in_control = "buyers" if long else "sellers"
        # Contradictory side facts are dropped and flagged, never
        # narrated as backing for this direction.
        contradiction = f.conflict
        if f.flipped and f.awaiting:
            f.flipped = f.awaiting = False
            contradiction = True
        if f.confirm and f.awaiting:
            f.awaiting = False
            contradiction = True
        if f.sweep_side is not None and f.sweep_side != (
                "sell-side" if long else "buy-side"):
            f.sweep_side = f.sweep_level = f.sweep_age = None
            f.confirm = None
            contradiction = True
        if f.trend is not None and f.trend != (
                "up" if long else "down"):
            f.trend = None
            contradiction = True
        if f.zone is not None and f.zone != (
                "long from discount" if long
                else "short from premium"):
            f.zone = None
            contradiction = True
        if f.penalty is not None and f.penalty != (
                "buying in premium" if long
                else "selling in discount"):
            f.penalty = None
            contradiction = True
        if f.momentum is not None and (
                f.momentum == 0
                or (f.momentum > 0) != long):
            f.momentum = None
            contradiction = True
        if f.cloud == "conflict" or (
                f.cloud == "above" and not long) or (
                f.cloud == "below" and long):
            f.cloud = None
            contradiction = True
        if f.compressed and f.expanded:
            f.compressed = f.expanded = False
            contradiction = True
        if f.walk and f.walk_opp:
            f.walk = f.walk_opp = False
            contradiction = True
        if f.rejection and f.rejection_bad:
            f.rejection = f.rejection_bad = False
            contradiction = True
        sentences: list[str] = []

        # 1 — the trigger story: sweep, then what structure did.
        if f.sweep_side is not None:
            stops = "sell stops" if f.sweep_side == "sell-side" else "buy stops"
            when = _bars_ago(f.sweep_age or 0)
            lvl = _fmt_px(f.sweep_level) if f.sweep_level is not None else "the pool"
            sentences.append(
                f"Swept the {f.sweep_side} pool at {lvl} {when}, "
                f"taking the {stops}.")
        if f.confirm:
            sentences.append(
                f"{f.confirm} confirms it — {in_control} in control.")
        elif f.fresh_kind:
            when = "just printed" if (f.fresh_age or 0) <= 0 \
                else _bars_ago(f.fresh_age or 0)
            sentences.append(
                f"Fresh {f.fresh_kind} {when} — {in_control} in control.")
        elif f.flipped:
            sentences.append("Trend already flipped with the sweep.")
        elif f.trend:
            sentences.append(f"Trend-aligned continuation — trend's {f.trend}.")
        elif f.awaiting:
            sentences.append(
                "Still waiting on the CHoCH — structure unconfirmed.")

        # 2 — the confirmation: displacement, momentum, level.
        s2: list[str] = []
        if f.disp is not None:
            adj = "Strong displacement" if f.disp_strong else "Displacement"
            s2.append(f"{adj.lower()} ran {f.disp:.1f}x ATR")
        if f.momentum is not None:
            s2.append(f"momentum aligned ({f.momentum:+.1f} ATR)")
        if f.level:
            s2.append(f"reacting at an {f.level}")
        if f.walk:
            s2.append("price walking the band with the move")
        if f.rejection:
            s2.append("band-rejection wick backs the direction")
        if f.ote:
            s2.append("entry sits inside the OTE zone")
        if f.tk:
            s2.append("fresh TK cross in the direction")
        if s2:
            sentences.append(_cap(", ".join(s2)) + ".")

        # 3 — the context: session, zone, regime.
        s3: list[str] = []
        if f.killzone and f.killzone.lower() in _SESSION_NAMES:
            kz = _SESSION_NAMES[f.killzone.lower()]
            s3.append(f"in the {kz} killzone")
        elif f.overlap:
            s3.append("London/NY overlap — peak liquidity")
        if f.zone:
            s3.append(f.zone)
        if f.compressed:
            s3.append("volatility's coiled")
        elif f.expanded:
            s3.append("volatility's expanded")
        if f.squeezed:
            s3.append("Bollinger squeeze underneath")
        if f.cloud == "above" and long:
            s3.append("above the cloud")
        elif f.cloud == "below" and not long:
            s3.append("below the cloud")
        if f.twist:
            s3.append("cloud twist in the direction")
        if s3:
            sentences.append(_cap(", ".join(s3)) + ".")

        # 4 — the trade math: room and the first target.  The
        # first leg only, honest finite number only: a string's
        # first character is not T1, and a junk T1 is never
        # promoted from T2.
        _targets = _exact_sequence(targets) or []
        t1 = _num(_targets[0]) if _targets else None
        if t1 is not None and not 0 < t1 <= _MAX_PRICE:
            t1 = None
        if f.room_atr is not None and t1 is not None:
            sentences.append(
                f"{f.room_atr:.1f}x ATR of room to T1 at "
                f"{_fmt_px(t1)}.")

        # honest caveats, kept short — one at most
        caveat = None
        if contradiction:
            caveat = ("Weak spot: backing contradicts the "
                      "direction — treat with care")
        elif f.penalty:
            caveat = f"Weak spot: {f.penalty}"
        elif f.extended:
            caveat = "Weak spot: price is extended at the range extreme"
        elif f.walk_opp:
            caveat = "Weak spot: price walking the opposite band"
        elif f.rejection_bad:
            caveat = "Weak spot: the band rejected the move's direction"
        elif f.cloud == "inside":
            caveat = "Weak spot: inside the cloud — no-man's land"
        if caveat:
            sentences.append(caveat + ".")

        text = " ".join(sentences).strip()
        if text:
            return text
    except Exception:
        pass
    # Graceful floor: never crash the caption, never invent a
    # story.  The score is exact and on its 0-100 scale, or
    # unknown (never clamped into a fabricated 100).
    value = _num(score)
    if value is not None and 0.0 <= value <= 100.0:
        shown = format_score(value)
        return (f"Signal fired with score {shown} — "
                f"see the backing below.")
    if has_evidence:
        return "Signal fired — see the backing below."
    # No direction, no factors, no score: nothing fired that this
    # narrator can claim — empty is unknown, not a signal.
    return "Signal unknown — no backing recorded."
