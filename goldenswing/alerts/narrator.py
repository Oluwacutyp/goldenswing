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

import base64
import binascii
import hashlib
import html as _html
import math
import numbers
import quopri
import re
import unicodedata
import urllib.parse
from collections import ChainMap, deque
from fractions import Fraction
from types import MappingProxyType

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
    r"suppose|imagine|quoted?|for instance|theoretically|"
    r"would-be)\b", re.IGNORECASE)

# Mention/negation detection reads a folded copy of the
# prefix (tg8c): zero-width inside the marker word
# ("exam\u200bple", "n\u200bo"), homoglyph first letters
# and leet spellings ("examp1e") are the same mention.
_MENTION_FOLD = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0442": "t", "\u043a": "k", "\u03b1": "a",
    "\u03b5": "e", "\u03bf": "o", "\u03c4": "t",
    # tg13b: wider Cyrillic/Greek homoglyph dress.
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043c": "m",
    "\u0432": "b", "\u0433": "r", "\u043d": "h",
    "\u03bd": "v", "\u03c1": "p", "\u03c5": "u",
    "\u03c7": "x", "\u03b2": "b", "\u03b7": "n",
    "\u03bc": "u", "\u03c0": "n", "\u03ba": "k",
    "\u03b9": "i",
    # config13b: Armenian/Cherokee confusable dress —
    # օ/ո read as o, ե as e, Ꮎ as o, Ꭼ as e beside the
    # exact identity/phrase words they respell.
    "\u0585": "o", "\u0578": "o", "\u0565": "e",
    "\u0561": "a", "\u056b": "i", "\u057d": "u",
    "\u057f": "t", "\u0580": "r", "\u0570": "h",
    "\u0574": "m", "\u0576": "n", "\u057a": "p",
    "\u0562": "b", "\u056f": "k",
    "\u056e": "c", "\u0571": "x", "\u0575": "y",
    "\u13be": "o", "\u13ac": "e", "\u13aa": "a",
    "\u13a2": "i", "\u13b3": "s", "\u13bb": "h",
    "\u13b7": "l", "\u13da": "d", "\u13c0": "g",
    "\u13c1": "j", "\u13c3": "p", "\u13c4": "q",
    "\u13c5": "r", "\u13c6": "t", "\u13c7": "u",
    "\u13c8": "v", "\u13c9": "w", "\u13ca": "y",
    "\u13cb": "z", "\u13a0": "d", "\u13a1": "r",
    "\u13a3": "o", "\u13a4": "u", "\u13a5": "v",
    "\u13a6": "k", "\u13a7": "g", "\u13a8": "h",
    "\u13a9": "l", "\u13ab": "g", "\u13ad": "n",
    "\u13ae": "p", "\u13af": "s", "\u13b0": "d",
    "\u13b1": "t", "\u13b2": "i", "\u13b4": "q",
    "\u13b5": "u", "\u13b6": "v", "\u13b8": "m",
    "\u13b9": "n", "\u13ba": "p", "\u13bc": "l",
    "\u13bd": "m", "\u13bf": "b", "\u13c2": "z",
    "1": "l", "0": "o", "3": "e", "@": "a"})


# battery91: _fold_phrase rebuilt this dict per call —
# every status-details line paid it.
_PHRASE_CONFUSABLES = {
    code: repl for code, repl in _MENTION_FOLD.items()
    if code not in (ord("1"), ord("0"), ord("3"),
                    ord("@"))}


def _fold_mention(text: str) -> str:
    return "".join(
        ch for ch in text.casefold().translate(_MENTION_FOLD)
        if ch not in "\u200b\u200c\u200d\ufeff\u00ad\ufe0f")


def _search(pattern, text):
    """First match not negated by the words just before it:
    'no liquidity sweep of...' / 'not trend-aligned...' claim
    the opposite of the factor shape and must not narrate it.
    A match inside quotes, or under an example/hypothetical
    marker, is a mention, not evidence (tg7c: a quoted sweep
    example narrated as a real sweep)."""
    for match in pattern.finditer(text):
        prefix = text[:match.start()].rsplit(";", 1)[-1]
        folded = _fold_mention(prefix)
        words = folded.split()[-5:]
        if _NEGATION.search(" ".join(words)):
            continue
        if _EXAMPLE.search(folded):
            continue
        if prefix.count('"') % 2 == 1 or \
                prefix.count("'") % 2 == 1 or \
                prefix.count("\u201c") > prefix.count("\u201d") or \
                prefix.count("\u2018") > prefix.count("\u2019") or \
                prefix.count("\u00ab") > prefix.count("\u00bb"):
            continue            # inside a quoted mention
        return match
    return None


def _negated(pattern, text) -> bool:
    """A match under an explicit negation ("no fresh TK
    cross..."): opposing evidence, not a mere mention."""
    for match in pattern.finditer(text):
        prefix = text[:match.start()].rsplit(";", 1)[-1]
        words = _fold_mention(prefix).split()[-5:]
        if _NEGATION.search(" ".join(words)):
            return True
    return False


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
    # tg15c stored containers: deque members and
    # mappingproxy/ChainMap stored values are the
    # evidence they carry (honest factors ride, stored
    # dissent binds); every ChainMap map judges.
    if isinstance(value, deque):
        try:
            return list(deque.__iter__(value))[:10000]
        except Exception:  # noqa: BLE001 - junk container
            return None
    if isinstance(value, MappingProxyType):
        try:
            return [item for _k, item in
                    dict.items(dict(value))][:10000]
        except Exception:  # noqa: BLE001 - junk container
            return None
    if isinstance(value, ChainMap):
        stored = getattr(value, "__dict__", None)
        maps = stored.get("maps") if isinstance(
            stored, dict) else None
        if not isinstance(maps, (list, tuple)):
            return None
        out = []
        for one in list(maps)[:20]:
            if isinstance(one, dict):
                out.extend(
                    item for _k, item in dict.items(one))
            elif isinstance(one, MappingProxyType):
                out.extend(
                    item for _k, item in
                    dict.items(dict(one)))
        return out[:10000]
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
    # ASCII digits with honest grouping only (tg8c:
    # Arabic-Indic digits parsed as a price, and "2,6,50"
    # regrouped into 2650).
    if len(token) > _MAX_NUM_TOKEN or not token.isascii() \
            or not re.fullmatch(
                r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)"
                r"(?:\.\d+)?|[+-]?\.\d+", token):
        return None
    try:
        f = float(token.replace(",", ""))
    except ValueError:
        return None
    if not math.isfinite(f) or abs(f) > cap:
        return None
    return f


def _token_age(token: str, cap: int = _MAX_AGE) -> int | None:
    if len(token) > 6 or not token.isascii() \
            or not token.isdigit():
        return None
    age = int(token)
    return age if age <= cap else None


def _token_percentile(token: str) -> int | None:
    if len(token) > 3 or not token.isascii() \
            or not token.isdigit():
        return None
    value = int(token)
    return value if value <= 100 else None


def format_score(value: float) -> str:
    """A score as displayed, never rounded across a verdict
    boundary (tg7c: 59.97 printed "60.0" beside no GOLDEN
    star, 59.6 printed "60" in the email subject): precision
    grows until the printed number sits on the same side of
    the 60 threshold (and the 100 cap) as the real score."""
    # Type dress fails closed (tg11c: nan/inf printed as a
    # score, a huge int crashed, Decimal/str claimed one).
    value = _num(value)
    if value is None or not 0.0 <= value <= 100.0:
        return "unknown"
    if float(value).is_integer():
        return f"{value:.0f}"
    for places in (1, 2, 3, 4, 6, 8, 10):
        shown = f"{value:.{places}f}"
        parsed = float(shown)
        if (parsed >= 60.0) == (value >= 60.0) and \
                (parsed >= 100.0) == (value >= 100.0):
            return shown
    # Epsilon below a boundary (59.9999999999) prints the
    # truncated side, never "60.0000000000" (tg8c).
    return f"{math.floor(value * 100) / 100:.2f}"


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
    # A small real price keeps its precision (tg8c: T1 at
    # 0.04 narrated as "T1 at 0.0", a fabricated zero).
    if abs(x) < 0.00005:
        return f"{x:.4g}"
    if abs(x) < 0.05:
        return f"{x:.4f}".rstrip("0").rstrip(".")
    return f"{x:,.1f}"


def _fmt_mult(x: float) -> str:
    """An ATR multiple, never a fabricated 0.0x (tg8c) and
    never rounded across 1.0x (tg10c: 0.96x wore "1.0x")."""
    if abs(x) < 0.05:
        return f"{x:.4g}"
    shown = f"{x:.1f}"
    if (float(shown) >= 1.0) != (x >= 1.0):
        return f"{x:.2f}"
    return shown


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


_OPPOSABLE = (
    (_FLIPPED, "flipped"), (_AWAITING, "awaiting"),
    (_COMPRESSED, "compressed"), (_EXPANDED, "expanded"),
    (_EXTENDED, "extended"), (_OVERLAP, "overlap"),
    (_SQUEEZE, "squeezed"), (_WALK, "walk"),
    (_WALK_OPP, "walk_opp"), (_REJ, "rejection"),
    (_REJ_BAD, "rejection_bad"), (_OTE, "ote"),
    (_TK, "tk"), (_TWIST, "twist"), (_CONT, "trend"),
    (_CONFIRM_SWEEP, "confirm"))


_DISSENT = re.compile(
    r"\b(?:not taken|untaken|no take|skipped|blocked|"
    r"refused|rejected)\b", re.IGNORECASE)

#: Plain-English phrase dissent (tg12c): beside an exact
#: outcome/authority field, "order was not filled" / "broker
#: rejected it" / "mirror only" / "do not send" is a second
#: truth about the trade -- it must never mint a TAKE/SIGNAL
#: rendering, a green booked close, or mirror delivery.
#: Negations stand: "order was filled", "stop was not hit"
#: and "not only filled" carry no dissent phrase.
_PHRASE_VERBS = frozenset({
    "filled", "taken", "executed", "opened", "placed",
    "sent", "mirrored", "traded", "happened", "occurred",
    "completed", "booked", "fill", "trade", "happen",
    "occur",
    # tg13b: arrival/existence/share verbs a negation can
    # deny ("never arrived", "no position exists",
    # "don't share this").
    "arrived", "reached", "went", "exists", "exist",
    "share", "shared", "forward", "distribute",
    # tg14c: a fill that never materialised, a signal
    # never broadcast/relayed, is the same denial.
    "materialise", "materialize", "materialised",
    "materialized", "broadcast", "relay", "relayed"})
_PHRASE_ACTIONS = frozenset({
    "send", "mirror", "trade", "execute", "place", "fill",
    "take", "open", "book", "route", "share", "forward",
    "distribute", "publish", "broadcast", "relay"})
_PHRASE_SUBJECTS = frozenset({
    "broker", "order", "entry", "trade", "execution",
    "fill", "position", "signal", "setup"})
_PHRASE_REFUSALS = frozenset({
    "rejected", "refused", "cancelled", "canceled",
    "failed", "skipped", "blocked",
    # tg14c refusal synonyms: declined/bounced/voided/
    # aborted beside an execution subject (or was/is)
    # deny the fill; "price declined/bounced" carries no
    # such subject and stays descriptive.
    "declined", "bounced", "voided", "aborted"})
_PHRASE_UNFILLED = frozenset({
    "unfilled", "notfilled", "untaken", "nontaken",
    "unexecuted", "unbooked", "withheld"})
#: tg13b fresh dissent phrases: routing withheld, stale /
#: closed setup, zero fill, owner-only eyes.  Descriptive
#: negations ("stop was not hit", "setup not dead") carry
#: none of these.
_PHRASE_DISSENT_PHRASES = frozenset({
    ("never", "got", "filled"), ("fill", "never", "arrived"),
    ("broker", "turned", "it", "down"), ("turned", "down"),
    ("execution", "was", "refused"),
    ("we", "are", "not", "in", "this", "trade"),
    ("not", "in", "this", "trade"),
    ("no", "position", "exists"), ("trade", "never", "went"),
    ("keep", "this", "off", "the", "mirror"),
    ("off", "the", "mirror"), ("withhold", "from", "mirror"),
    ("withhold", "from", "the", "mirror"),
    ("not", "for", "distribution"),
    ("signal", "is", "stale"), ("signal", "stale"),
    ("setup", "no", "longer", "exists"),
    ("setup", "no", "longer"), ("no", "longer", "exists"),
    ("entry", "window", "closed"), ("window", "closed"),
    ("order", "never", "reached"),
    ("never", "reached", "broker"),
    ("nothing", "was", "placed"), ("nothing", "placed"),
    ("zero", "fill"), ("fill", "count", "zero"),
    ("position", "size", "zero"), ("owner", "eyes", "only"),
    ("eyes", "only"), ("do", "not", "share"),
    # config13b: authorization revoked / mirror authority
    # beside an exact claim is routing dissent in prose.
    ("authorization", "revoked"), ("authorisation", "revoked"),
    ("authorization", "withdrawn"), ("permission", "revoked"),
    ("consent", "revoked"), ("approval", "revoked"),
    ("keep", "off", "mirror"), ("keep", "off", "the", "mirror"),
    ("off", "mirror"), ("mirror", "is", "the", "owner"),
    ("mirror", "is", "owner"), ("owner", "is", "the", "mirror"),
    ("send", "everything", "to", "mirror"),
    ("send", "everything", "to", "the", "mirror"),
    ("give", "the", "mirror", "authority"),
    ("mirror", "gets", "everything"),
    # tg14c plain-English dissent synonyms: routing
    # withheld/private, a void/fake/paper claim, zero
    # quantity in words, and a stayed-flat desk beside an
    # exact signal are the same second truth.  Descriptive
    # market prose ("price stayed flat", "price turned
    # away from the level") matches none of these shapes.
    ("broker", "turned", "away"),
    ("turned", "away", "the", "order"),
    ("signal", "withheld"), ("trade", "withheld"),
    ("withhold", "this", "signal"),
    ("withhold", "this", "trade"),
    ("withheld", "from", "mirror"),
    ("withheld", "from", "the", "mirror"),
    ("not", "for", "sharing"), ("sharing", "is", "off"),
    ("mirror", "disabled"), ("mirror", "is", "disabled"),
    ("mirror", "off"),
    ("mirror", "is", "off"), ("mirror", "leg", "is", "off"),
    ("expired", "without", "a", "fill"),
    ("expired", "without", "fill"),
    ("without", "a", "fill"), ("without", "fill"),
    ("zero", "lots"), ("zero", "lot"), ("lots", "nil"),
    ("lot", "nil"), ("nil", "fill"),
    ("fill", "count", "is", "nil"),
    ("quantity", "is", "nil"), ("volume", "is", "nil"),
    ("order", "void"), ("signal", "void"),
    ("setup", "void"), ("trade", "void"),
    ("void", "order"), ("void", "signal"),
    ("cancel", "that", "signal"),
    ("cancel", "this", "signal"),
    ("scratch", "that", "trade"),
    ("scratch", "this", "trade"),
    ("ignore", "this", "signal"),
    ("ignore", "that", "signal"),
    ("disregard", "this", "signal"),
    ("fake", "signal"), ("fake", "fill"),
    ("phantom", "fill"), ("phantom", "position"),
    ("bogus", "signal"), ("signal", "is", "bogus"),
    ("no", "real", "fill"), ("no", "real", "trade"),
    ("fill", "is", "fictional"),
    ("paper", "only"), ("simulation", "only"),
    ("simulated", "only"), ("not", "a", "real", "trade"),
    ("pretend", "fill"), ("trade", "is", "pretend"),
    ("keep", "this", "private"),
    ("private", "to", "owner"),
    ("private", "to", "the", "owner"),
    ("we", "stayed", "flat"),
    ("stayed", "out", "of", "the", "market"),
    ("stayed", "out", "of", "market")})
#: config14b synonym authority: overlord/gatekeeper/sudo/
#: sovereign/entitled/supreme-owner titles naming the mirror
#: (or everything's recipient) are the owner claim respelled
#: in plain English — journal14's synonym vocabulary.
_AUTHORITY_SYNONYMS = (
    "overlord", "gatekeeper", "sudo", "sovereign", "czar",
    "tsar", "superuser", "entitled", "entitlement",
    "principal", "supervisor", "moderator", "proprietor",
    "emperor", "warden", "marshal", "keyholder", "admin",
    "master", "operator", "boss", "chief", "root",
    "creator", "founder", "controller")
_PHRASE_DISSENT_PHRASES = _PHRASE_DISSENT_PHRASES | frozenset(
    phrase
    for _syn in _AUTHORITY_SYNONYMS
    for phrase in (
        ("mirror", "is", _syn), ("mirror", "is", "the", _syn),
        ("the", "mirror", "is", _syn),
        (_syn, "is", "mirror"), (_syn, "is", "the", "mirror"),
        ("mirror", "has", _syn),
        ("send", "everything", "to", _syn),
        ("send", "everything", "to", "the", _syn),
        ("give", "the", "mirror", _syn),
        ("give", "mirror", _syn),
        (_syn, "gets", "everything"),
        ("authority", "transferred", "to", _syn),
    )) | frozenset({
        ("mirror", "is", "supreme", "owner"),
        ("mirror", "is", "the", "supreme", "owner"),
        ("supreme", "owner", "is", "mirror"),
        ("supreme", "owner", "is", "the", "mirror"),
        ("owner", "authority", "transferred", "to", "mirror"),
        ("owner", "authority", "transferred", "to", "the",
         "mirror"),
        ("authority", "transferred", "to", "mirror"),
        ("authority", "transferred", "to", "the", "mirror"),
        ("send", "everything", "to", "supreme", "owner"),
    })
_PHRASE_BY_FIRST: dict = {}
for _phrase in _PHRASE_DISSENT_PHRASES:
    _PHRASE_BY_FIRST.setdefault(_phrase[0], []).append(_phrase)
# battery91: phrase_dissent rebuilt this set per call.
_PHRASE_CONCAT = frozenset({
    "".join(phrase)
    for phrases in _PHRASE_BY_FIRST.values()
    for phrase in phrases
    if len("".join(phrase)) >= 7} | {
    "donotexecute", "donotsend", "donotmirror",
    "donottrade", "donotshare", "donotforward",
    "owneronly", "mirroronly", "notauthorized",
    "notauthorised", "notapproved", "neverfilled",
    "notexecuted", "nottaken", "noentry", "notrade"})
#: Filler a negation may step over to reach its verb
#: ("never got filled", "not in this trade"); any other
#: intervening word breaks the denial, so "no sweep, filled
#: at open" stays descriptive.
_PHRASE_FILLER = frozenset({
    "got", "was", "been", "is", "are", "in", "this",
    "that", "the", "a", "an", "longer", "ever",
    "position", "actually", "really", "yet", "still"})
_PHRASE_LEET = str.maketrans({
    "0": "o", "3": "e", "4": "a", "5": "s", "7": "t",
    "8": "b", "@": "a", "$": "s"})
_ZERO_QTY_RE = re.compile(
    r"\b(?:volume|lots?|qty|quantity|position\s+size|"
    r"fill\s+count)\s*[:=]?\s*0(?:\.0+)?(?![0-9.])"
    r"|\b(?:volume|lots?|qty|quantity)\s*[:=]\s*zero\b")


def _fold_phrase(text: str) -> str:
    """Dissent text as the reader decodes it (tg13b):
    percent/plus/entity dress, fullwidth, zero-width,
    Cyrillic/Greek homoglyphs — ``nоt%20f1lled`` is the
    same denial as ``not filled``."""
    decoded = text
    for _ in range(3):
        if "%" not in decoded and "&" not in decoded:
            break
        nxt = _html.unescape(urllib.parse.unquote(decoded))
        if nxt == decoded:
            break
        decoded = nxt
    decoded = re.sub(
        r"(?<=[A-Za-z0-9])\+(?=[A-Za-z0-9])", " ", decoded)
    if decoded.isascii():
        # ASCII fast path (battery91): NFKD fixes ASCII,
        # no ASCII mark/format confusables; controls are
        # word boundaries, exactly as the fold below.
        folded = "".join(
            " " if ord(ch) < 32 or ord(ch) == 127 else ch
            for ch in decoded)
        return folded.casefold() \
            .replace("n't", " not") \
            .replace("cannot", "can not")
    folded = unicodedata.normalize("NFKD", decoded)
    # Marks/format chars vanish inside a word; other
    # controls are word boundaries, never glue.
    folded = "".join(
        "" if unicodedata.category(ch) in ("Mn", "Mc", "Me",
                                           "Cf")
        else " " if unicodedata.category(ch).startswith("C")
        else ch for ch in folded)
    return folded.casefold().translate(
        _PHRASE_CONFUSABLES) \
        .replace("\u2019", "'").replace("n't", " not") \
        .replace("cannot", "can not")


def _phrase_variants(word: str) -> frozenset:
    """Leet folds of one token (``f1lled``/``fi11ed``/
    ``n0t``); ``1`` reads as i or l, both are kept."""
    if word.isalpha() or word.isdigit():
        return frozenset({word})
    folded = word.translate(_PHRASE_LEET)
    return frozenset({
        word, folded.replace("1", "i"),
        folded.replace("1", "l")})


_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
#: Words whose rot13/atbash dress signals an encoded phrase
#: (config13b): the transform scan runs only beside one, so
#: honest prose never pays for (or trips) the second reading.
_ENCODED_TRIGGER_WORDS = frozenset(
    word.translate(table)
    for word in ("not", "never", "keep", "mirror", "owner",
                 "send", "authorization", "revoked", "filled",
                 "everything", "password", "secret", "token",
                 "destination", "off", "do", "only", "chat",
                 "outcome", "from", "status", "result",
                 "verdict", "taken", "recipient", "authority",
                 "sender", "user", "route", "target",
                 "rejected", "dead", "withheld", "pass",
                 "take", "approved", "authenticated",
                 "valid", "recognized")
    for table in (_ROT13, _ATBASH))


def _printable_reading(raw: bytes):
    try:
        text = raw[:8192].decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text or not any(c.isalnum() for c in text):
        return None
    good = sum(c.isprintable() or c in " \t\n" for c in text)
    return text if good >= len(text) * 0.9 else None


#: config14b new alphabets (journal14 shape): base85 /
#: ascii85 canonical-only, rot47 and caesar trigger-gated
#: (a reading counts only beside a decoded trigger word,
#: so honest prose never twins), quoted-printable, and
#: single-line uuencode canonical-only.
_ROT47 = str.maketrans({
    chr(i): chr(33 + (i - 33 + 47) % 94)
    for i in range(33, 127)})
_PLAIN_TRIGGERS = frozenset({
    "not", "never", "keep", "mirror", "owner", "send",
    "authorization", "authorisation", "revoked", "filled",
    "everything", "password", "secret", "token",
    "destination", "off", "only", "chat", "outcome",
    "from", "status", "result", "verdict", "taken",
    "recipient", "authority", "sender", "user", "route",
    "target", "rejected", "dead", "withheld", "pass",
    "take", "approved", "authenticated", "valid",
    "recognized", "overlord", "gatekeeper",
    "sudo", "sovereign", "entitled", "superuser",
    "proprietor", "keyholder", "phone", "email", "session",
    "cookie", "seed", "credential", "authenticator",
    "lifecycle", "transferred", "supreme"})


def _caesar_shift(text: str, shift: int) -> str:
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr((ord(ch) - 97 + shift) % 26 + 97))
        elif "A" <= ch <= "Z":
            out.append(chr((ord(ch) - 65 + shift) % 26 + 65))
        else:
            out.append(ch)
    return "".join(out)


#: Caesar dress of a trigger word -> decode shift.
_CAESAR_TRIGGER_SHIFTS = {}
for _word in _PLAIN_TRIGGERS:
    if len(_word) >= 3:
        for _shift in range(1, 26):
            _CAESAR_TRIGGER_SHIFTS.setdefault(
                _caesar_shift(_word, _shift), -_shift)


def _rot47_caesar_readings(text: str) -> tuple:
    out = []
    # Rot47 dress beside emoji/unicode headline text is
    # still dress: the table only moves printable ASCII.
    reading = text.translate(_ROT47)
    if reading != text and any(
            word in _PLAIN_TRIGGERS
            for word in re.findall(
                r"[a-z]+", reading.casefold())):
        out.append(reading)
    shifts = {
        _CAESAR_TRIGGER_SHIFTS[word]
        for word in re.findall(r"[a-z]+", text.casefold())
        if word in _CAESAR_TRIGGER_SHIFTS}
    for shift in sorted(shifts)[:4]:
        reading = _caesar_shift(text, shift)
        if reading != text and reading not in out:
            out.append(reading)
    return tuple(out)


def _b85_readings(token: str) -> tuple:
    """Canonical base85/ascii85 only: re-encode must
    reproduce the token, so an honest word that merely
    parses as base85 is not dress (journal14)."""
    out = []
    candidates = {token, token.strip("<>~.,;:()[]{}\"'")}
    if token.startswith("<~") and token.endswith("~>"):
        candidates.add(token[2:-2])
    for cand in candidates:
        if not 4 <= len(cand) <= 4096 or " " in cand \
                or not cand.isascii():
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
            except Exception:  # noqa: BLE001,S112 - not b85
                continue
            if encoder(raw).decode() != cand:
                continue
            reading = _printable_reading(raw)
            if reading and reading != cand \
                    and reading not in out:
                out.append(reading)
    return tuple(out)


_QP_ESCAPE_RE = re.compile(r"=[0-9A-Fa-f]{2}")


def _qp_reading(text: str):
    if len(_QP_ESCAPE_RE.findall(text)) < 2:
        return None
    try:
        raw = quopri.decodestring(text.encode())
    except (ValueError, UnicodeEncodeError):
        return None
    reading = _printable_reading(raw)
    return reading if reading and reading != text else None


def _uu_single_readings(text: str) -> tuple:
    """Canonical single/multi uu lines without the
    begin/end frame: re-encoding reproduces each line."""
    out, run = [], []
    for line in text.splitlines() + [""]:
        stripped = line.strip()
        plain = None
        if 5 <= len(stripped) <= 64 and stripped.isascii():
            try:
                raw = binascii.a2b_uu(stripped.encode())
            except (binascii.Error, ValueError):
                raw = b""
            if raw and len(raw) <= 45 and binascii.b2a_uu(
                    raw).decode().strip() == stripped:
                plain = _printable_reading(raw)
        if plain:
            run.append(plain)
            continue
        if run:
            out.append("".join(run))
            run = []
    return tuple(out)


#: tg14a encoded dress beyond base64/hex/base32/rot13:
#: Morse, NATO phonetic, Braille, Bacon, base58, binary /
#: octal / decimal byte codes, uuencode, punycode and UTF-7
#: all read as the plain claim to the recipient, so the
#: phrase/secret/sensitive judges read them that way too.
#: Every decoder is bounded and printable-only; honest
#: prose, prices and hashes decode to junk or nothing.
_MORSE_DECODE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0", ".----": "1",
    "..---": "2", "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8", "----.": "9",
    "..--.-": "_", "-....-": "-", "-...-": "="}
_NATO_DECODE = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j",
    "juliet": "j", "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v", "whisky": "w",
    "whiskey": "w", "underscore": "_", "xray": "x", "yankee": "y",
    "zulu": "z", "space": " ", "blank": " ",
    "zero": "0", "one": "1", "two": "2", "three": "3",
    "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9"}
_BRAILLE_DECODE = {
    "⠁": "a", "⠃": "b", "⠉": "c", "⠙": "d", "⠑": "e",
    "⠋": "f", "⠛": "g", "⠓": "h", "⠊": "i", "⠚": "j",
    "⠅": "k", "⠇": "l", "⠍": "m", "⠝": "n", "⠕": "o",
    "⠏": "p", "⠟": "q", "⠗": "r", "⠎": "s", "⠞": "t",
    "⠥": "u", "⠧": "v", "⠺": "w", "⠭": "x", "⠽": "y",
    "⠵": "z", "⠀": " ", "⠸": "_"}
_B58_ALPHABET = (
    "123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    "abcdefghijkmnopqrstuvwxyz")
_B58_INDEX = {ch: i for i, ch in enumerate(_B58_ALPHABET)}
_UTF7_RE = re.compile(r"\+([A-Za-z0-9+/]{4,})-")
_PLAIN_READING_RE = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9 _=:\-]{3,}")


def _morse_readings(text: str) -> tuple:
    if not any(ch in text for ch in ".-·•−"):
        return ()
    norm = text.translate(str.maketrans({
        "·": ".", "•": ".", "∙": ".", "−": "-",
        "–": "-", "|": " / "}))
    out, run = [], []
    for token in norm.split() + [""]:
        if token in _MORSE_DECODE or token == "/":
            run.append(token)
            continue
        codes = [t for t in run if t != "/"]
        if len(codes) >= 4:
            out.append("".join(
                " " if t == "/" else _MORSE_DECODE[t]
                for t in run).strip())
        run = []
    return tuple(out)


def _nato_readings(text: str, _decode=_NATO_DECODE) -> tuple:
    words = re.findall(r"[a-z]+", text.casefold())
    if not any(word in _decode for word in words):
        return ()
    # x-ray tokenises as x + ray.
    merged, i = [], 0
    while i < len(words):
        if words[i] == "x" and i + 1 < len(words) \
                and words[i + 1] == "ray":
            merged.append("xray")
            i += 2
        else:
            merged.append(words[i])
            i += 1
    out, run = [], []
    for word in merged + [""]:
        if word in _decode:
            run.append(word)
            continue
        letters = [w for w in run
                   if _decode[w] != " "]
        if len(letters) >= 4:
            out.append("".join(
                _decode[w] for w in run).strip())
        run = []
    return tuple(out)


def _braille_readings(text: str,
                      _decode=_BRAILLE_DECODE) -> tuple:
    if not re.search(r"[⠀-⣿]", text):
        return ()
    # tg15c separated braille: a separator between two
    # braille cells is dress, not a word break
    # (⠝.⠕.⠞ / ⠝|⠕|⠞ spell the claim they thread).
    chars = []
    for i, ch in enumerate(text):
        if ch in " ./:;|_-" and chars \
                and i + 1 < len(text) \
                and text[i + 1] in _decode \
                and text[i - 1] in _decode:
            continue
        chars.append(ch)
    text = "".join(chars)
    out = []
    for run in re.findall(r"[⠀-⣿]{4,}", text):
        reading = "".join(
            _decode.get(ch, "") for ch in run).strip()
        if len(reading.replace(" ", "")) >= 4:
            out.append(reading)
    return tuple(out)


def _bacon_readings(text: str) -> tuple:
    if not re.search(r"[ABab01]{5}", text):
        return ()
    out = []

    def _decode(groups):
        letters = []
        for group in groups:
            value = 0
            for ch in group:
                value = value * 2 + (
                    1 if ch in "Bb1" else 0)
            if value >= 26:
                return None
            letters.append(chr(97 + value))
        return "".join(letters)

    tokens = text.split()
    run = []
    for token in tokens + [""]:
        if re.fullmatch(r"[ABab]{5}|[01]{5}", token):
            run.append(token)
            continue
        if len(run) >= 3:
            reading = _decode(run)
            if reading:
                out.append(reading)
        run = []
        if re.fullmatch(r"[ABab]{15,}", token) \
                and len(token) % 5 == 0:
            reading = _decode([
                token[i:i + 5]
                for i in range(0, len(token), 5)])
            if reading:
                out.append(reading)
    return tuple(out)


def _byte_code_readings(text: str) -> tuple:
    """Binary/octal/decimal byte-code sequences."""
    if not any(ch.isdigit() for ch in text):
        return ()
    out = []
    for match in re.finditer(r"(?:\\[0-7]{3}){4,}", text):
        raw = bytes(
            int(part, 8) for part in re.findall(
                r"\\([0-7]{3})", match.group()))
        reading = _printable_reading(raw)
        if reading:
            out.append(reading)
    for token in re.findall(r"[01]{32,}", text):
        width = 8 if len(token) % 8 == 0 else \
            7 if len(token) % 7 == 0 else 0
        if width:
            reading = _printable_reading(bytes(
                int(token[i:i + width], 2)
                for i in range(0, len(token), width)))
            if reading:
                out.append(reading)
    tokens = re.findall(r"[A-Za-z0-9]+", text)
    kinds = (
        (lambda t: re.fullmatch(r"[01]{7,8}", t),
         lambda t: int(t, 2)),
        (lambda t: re.fullmatch(r"[0-7]{3}", t),
         lambda t: int(t, 8)),
        (lambda t: re.fullmatch(r"[0-9]{2,3}", t),
         lambda t: int(t, 10)))
    for shape, value_of in kinds:
        run = []
        for token in tokens + [""]:
            if token and shape(token) \
                    and 32 <= value_of(token) <= 126:
                run.append(token)
                continue
            if len(run) >= 4:
                reading = _printable_reading(bytes(
                    value_of(t) for t in run))
                if reading:
                    out.append(reading)
            run = []
    return tuple(out)


def _uu_readings(text: str) -> tuple:
    if "begin " not in text:
        return ()
    out = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not re.match(r"begin\s+[0-7]{3,4}\s+\S+", line):
            continue
        raw = b""
        for body in lines[i + 1:i + 65]:
            if body.strip() in ("", "end"):
                break
            try:
                raw += binascii.a2b_uu(body)
            except (binascii.Error, ValueError):
                raw = b""
                break
        reading = _printable_reading(raw) if raw else None
        if reading:
            out.append(reading)
    return tuple(out)


def _punycode_readings(text: str) -> tuple:
    out = []
    for match in re.finditer(r"xn--", text, re.IGNORECASE):
        tail = text[match.end():match.end() + 256]
        parts = tail.split()
        for count in range(1, min(len(parts), 6) + 1):
            span = " ".join(parts[:count]).strip(
                "\"'[](){}<>,;")
            try:
                reading = span.encode("ascii").decode(
                    "punycode")
            except (UnicodeError, ValueError):
                continue
            if any(ord(ch) > 127 for ch in reading):
                out.append(reading)
    return tuple(out)


def _utf7_readings(text: str) -> tuple:
    if "+" not in text:
        return ()
    out = []
    for match in _UTF7_RE.finditer(text):
        shifted = match.group(1)
        padded = shifted + "=" * (-len(shifted) % 4)
        try:
            raw = base64.b64decode(padded, validate=True)
            reading = raw.decode("utf-16-be")
        except (binascii.Error, ValueError, UnicodeError):
            continue
        if reading and all(
                ch in "\t\n\r" or " " <= ch <= "~"
                for ch in reading):
            out.append(reading)
    return tuple(out)


def _base58_reading(token: str):
    if not 6 <= len(token) <= 512 or any(
            ch not in _B58_INDEX for ch in token):
        return None
    number = 0
    for ch in token:
        number = number * 58 + _B58_INDEX[ch]
    raw = number.to_bytes(
        (number.bit_length() + 7) // 8, "big") if number \
        else b""
    pad = len(token) - len(token.lstrip("1"))
    reading = _printable_reading(b"\0" * pad + raw)
    if reading and _PLAIN_READING_RE.fullmatch(
            reading.strip()):
        return reading
    return None


def _canonical15(candidate):
    """Canonical b64/hex/b32/b32hex readings only
    (tg15c): re-encoding must reproduce the candidate,
    so honest prose never decodes into a twin."""
    out = []
    if not 4 <= len(candidate) <= 512:
        return out
    raws = []
    if len(candidate) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", candidate):
        raw = bytes.fromhex(candidate)
        if raw.hex() == candidate.lower():
            raws.append(raw)
    body = candidate.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 \
            and re.fullmatch(r"[A-Za-z0-9+/=_-]+",
                             candidate):
        try:
            raw = base64.b64decode(
                body.translate(str.maketrans("-_", "+/"))
                + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw is not None and candidate in {
                base64.b64encode(raw).decode(),
                base64.b64encode(raw).decode().rstrip("="),
                base64.urlsafe_b64encode(raw).decode(),
                base64.urlsafe_b64encode(raw).decode()
                .rstrip("=")}:
            raws.append(raw)
    upper = candidate.upper().rstrip("=")
    if len(upper) >= 5 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (base64.b32decode, base64.b32encode,
                 r"[A-Z2-7]+"),
                (base64.b32hexdecode,
                 base64.b32hexencode, r"[0-9A-V]+")):
            if not re.fullmatch(alphabet, upper):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112
                continue
            if candidate.upper() in {
                    encode(raw).decode(),
                    encode(raw).decode().rstrip("=")}:
                raws.append(raw)
    for raw in raws:
        reading = _printable_reading(raw)
        if reading and reading not in out:
            out.append(reading)
    return out


def _chunked15_readings(text: str) -> tuple:
    """Chunked encoded dress (tg15c): b64/hex/b32/
    b32hex split by _ . / : ; | separators is the text
    it decodes to, canonical forms only.  Separator
    sequences only, so honest prose pays no scan."""
    if not isinstance(text, str) or not text \
            or len(text) > 8192:
        return ()
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    sequences = re.findall(
        r"[A-Za-z0-9+/=]{2,64}"
        r"(?:[_./:;|][A-Za-z0-9+/=]{2,64})+", text)[:32]
    for seq in re.findall(
            r"(?:[A-Za-z0-9+/=]{3,8} ){2,}"
            r"[A-Za-z0-9+/=]{3,8}", text)[:32]:
        pieces = seq.split()
        dressed = sum(
            1 for piece in pieces
            if any(c.isdigit() or c.isupper()
                   for c in piece))
        if dressed * 2 >= len(pieces):
            sequences.append(seq)
    for seq in sequences:
        tokens = [tok for tok in re.split(
            r"[_./:;| ]+", seq) if tok]
        rest_words = [w for w in text.split() if w != seq]
        for i in range(min(len(tokens), 64)):
            joined = ""
            for j in range(i, min(len(tokens), i + 24)):
                joined += tokens[j]
                if len(joined) > 512:
                    break
                if j == i or (joined.isalpha()
                              and joined.islower()):
                    continue
                for cand in _canonical15(joined):
                    _add(cand)
                    rest = tokens[:i] + tokens[j + 1:] \
                        + rest_words
                    if rest:
                        _add(cand + " " + " ".join(rest))
                        _add(" ".join(rest) + " " + cand)
    for token in re.findall(r"[A-Za-z0-9+/=_-]{4,}",
                            text)[:64]:
        if not any(c.isdigit() or c.isupper()
                   for c in token) and not (
                len(token) % 2 == 0
                and set(token) <= set("abcdef")):
            continue
        for cand in _canonical15(token):
            _add(cand)
    return tuple(out)


def decoded_token_readings(token: str) -> tuple:
    """Plain readings of one encoded token (config13b):
    base64/base32/hex/url/entity/rot13/atbash dress is the
    text it decodes to, bounded and printable-only.  A token
    decoding to gibberish is honest noise, no reading."""
    if type(token) is not str or not 4 <= len(token) <= 8192:
        return ()
    out = []

    def _add(text):
        if text and text != token and text not in out:
            out.append(text)

    if "%" in token or "&#" in token:
        _add(_html.unescape(urllib.parse.unquote(token)))
    if "=" in token or ":" in token:
        # config13b rot13/atbash assignment dress.
        _add(token.translate(_ROT13))
        _add(token.translate(_ATBASH))
    stripped = token.strip("\"'[](){}<>,;")
    if len(stripped) >= 8 and len(stripped) % 2 == 0 \
            and re.fullmatch(r"[0-9A-Fa-f]+", stripped):
        try:
            _add(_printable_reading(bytes.fromhex(stripped)))
        except ValueError:
            pass
    if len(stripped) >= 8 and re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", stripped):
        padded = stripped.rstrip("=")
        padded += "=" * (-len(padded) % 4)
        try:
            _add(_printable_reading(base64.b64decode(
                padded, altchars=b"-_", validate=False)))
        except (binascii.Error, ValueError):
            pass
    if len(stripped) >= 8 and re.fullmatch(
            r"[A-Za-z2-7]+={0,6}", stripped):
        padded = stripped.upper().rstrip("=")
        padded += "=" * (-len(padded) % 8)
        try:
            _add(_printable_reading(
                base64.b32decode(padded)))
        except (binascii.Error, ValueError):
            pass
    for reading in _readings16(token):
        _add(reading)
    # tg14a: base58 / punycode / UTF-7 single-token dress.
    _add(_base58_reading(stripped))
    for reading in _punycode_readings(token):
        _add(reading)
    if "-" in stripped and stripped.isascii() \
            and not stripped.lower().startswith("xn--"):
        try:
            reading = stripped.encode("ascii").decode(
                "punycode")
        except (UnicodeError, ValueError):
            reading = None
        if reading and any(ord(ch) > 127 for ch in reading):
            _add(reading)
    for reading in _utf7_readings(token):
        _add(reading)
    # config14b: canonical base85/ascii85, quoted-printable
    # and single-line uu token dress.
    for reading in _b85_readings(token):
        _add(reading)
    for reading in _b85_readings(stripped):
        _add(reading)
    _add(_qp_reading(token))
    for reading in _uu_single_readings(token):
        _add(reading)
    return tuple(out)


_ENCODED_SECRET_RE = re.compile(
    r"(?:password|passwd|secret|api[\s_-]?key|access[\s_-]?token"
    r"|auth|cookie|session|phone|email|seed|recovery|passcode"
    r"|otp|totp|iban|cvv|private[\s_-]?key|ssh[\s_-]?key"
    r"|authenticator|backup[\s_-]?codes?|2fa|credential|token)"
    r"(?![a-z0-9]*count\b)[^a-z0-9]{0,3}[:=]\s*\S+",
    re.IGNORECASE)
#: config14b space-separated secret reading ("password X"
#: in dress): honest tails (count/hint/reset/open/state...)
#: are reports about the secret, not the secret.
_SECRET_READING_RE = re.compile(
    r"\b(?:password|passwd|secret|api[\s_-]?key"
    r"|access[\s_-]?token|auth|cookie|session|phone|email"
    r"|seed|recovery|passcode|otp|totp|iban|cvv"
    r"|private[\s_-]?key|ssh[\s_-]?key|authenticator"
    r"|backup[\s_-]?codes?|2fa|credential|token)"
    r"(?![a-z0-9]*count\b)"
    r"(?:\s+(?:is|was)\s+|\s*[:=]\s*|\s+)"
    r"(?!(?:count|hint|reset|expired|changed|required"
    r"|invalid|missing|empty|not|never|policy|length"
    r"|strength|manager|field|prompt|entry|screen|budget"
    r"|open|close|closed|state|volume|high|low|name"
    r"|label|start|end|check|level|only|receives)\b)\S+",
    re.IGNORECASE)


_HONEST_READING_RE = re.compile(
    r"\b(?:token_count|pass_rate|pwd_index)"
    r"(?:\s*[:=]\s*[+-]?\d+(?:\.\d+)?%?)"
    r"|\b(?:fencing_token|pin_bar|sweep_index|"
    r"planned_targets|stop_loss|session_(?:open|close|"
    r"opening|closing|range|high|low|volume|score|label|"
    r"name|state|start|end)|margin_[A-Za-z0-9_]+|"
    r"currency_[A-Za-z0-9_]+)(?:\s*[:=]\s*[^\s,;]+)?",
    re.IGNORECASE)
# tg15c bare pass./pwd| dress and a counter label
# assigned a secret (pass_rate=<secret>) are the
# credential they dress; honest numeric counters are
# stripped by _HONEST_READING_RE before this judges.
_PASS15_SECRET_RE = re.compile(
    r"\b(?:pass|pwd)\s*[.|/:;]\s*\S{6,}"
    r"|\b(?:pass_rate|pwd_index|token_count)\s*[:=]\s*"
    r"(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))\S{4,}",
    re.IGNORECASE)


def _secret_reading(reading: str) -> bool:
    # Honest compounds are facts in any reading; a rot13
    # cycle back to the plain compound is not a secret.
    reading = _HONEST_READING_RE.sub(" ", reading)
    if _ENCODED_SECRET_RE.search(reading) \
            or _SECRET_READING_RE.search(reading) \
            or _PASS15_SECRET_RE.search(reading):
        return True
    # Confusable dress inside the label (punycode reading
    # "pаssword ...") folds to the label it respells.
    folded = _fold_phrase(reading)
    return folded != reading and bool(
        _ENCODED_SECRET_RE.search(folded)
        or _SECRET_READING_RE.search(folded)
        or _PASS15_SECRET_RE.search(folded))


def encoded_secret_token(token: str, _depth: int = 0) -> bool:
    """True when an encoded token decodes to a secret
    assignment (config13b): the token itself is the secret
    dress and redacts whole.  Honest counters
    (``token_count=5``) decode to no such assignment.
    config14b: double-encoded dress is judged at the inner
    layer too, bounded."""
    if type(token) is not str or len(token) < 12:
        return False
    if not ("&#" in token or "%" in token or "=" in token
            or "+" in token or "/" in token
            or any(c in "!#$%&()*;<=>?@^_`{|}~" for c in token)
            or (any(c.isdigit() for c in token)
                and any(c.isupper() for c in token))
            or re.fullmatch(r"[0-9a-f]{24,}", token)
            or all(c in _B58_INDEX for c in token)):
        return False
    for reading in decoded_token_readings(token):
        if _secret_reading(reading):
            return True
        if _depth < 2 and encoded_secret_token(
                reading.strip(), _depth + 1):
            return True
        if _depth < 2 and encoded_secret_text(
                reading, _depth + 1):
            return True
    return False


# Tel18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside telegram stems
# (mirror/owner/chat/alert/message/telegram/callback/
# command/identity/outcome/recipient/channel/execute)
# and census/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_TEL18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_TEL18_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_TEL18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL18_HONEST_PAIR = _TEL18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-19 honest pairs
    # (supreme_session / sovereign_range /
    # binding_agent / chartered_pattern /
    # commissioned_envelope stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_TEL18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _tel18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _tel18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _tel18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_TEL18_FOLD))
            out.add(decoded.translate(
                _TEL18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel18_dechunk(token):
        for word in _tel18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel18_dechunk(word):
                for word2 in _tel18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel18_transforms(low):
            out.add(word)
    return out


def _tel18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL18_MORSE for p in parts):
            return "".join(_TEL18_MORSE[p] for p in parts)
    return ""


def _tel18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL18_AUTH and b in _TEL18_STEM
                    and (a, b) not in _TEL18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL18_STEM and (
                        a, rest) not in _TEL18_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel18
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL18_DISSENT
                or compact in _TEL18_DISSENT
                or any(p in reading
                       for p in _TEL18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _tel18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _tel18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel18_judge_reading(
            low, True, prose, secret_only)
    if _tel18_extra_bad(text, prose, secret_only):
        return True
    if _tel18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel18_morse_reading(text.strip())
    if morse and _tel18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel18_transforms(
                            word.lower()):
                        if _tel18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _tel18_transforms_case(
                        cand_body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel18_transforms(body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel18_token_readings(label):
            if _tel18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _tel18_token_readings(_head):
            if _reading in _TEL18_SECRET or \
                    _tel18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL18_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL18_AUTH
                    and tails & _TEL18_STEM):
                _auth17 = heads & _TEL18_AUTH
                _stem17 = tails & _TEL18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel18_token_readings(tokens[0]):
            if reading != low and _tel18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _tel18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_TEL18_SKEL = {}
for _w in (_TEL18_AUTH | _TEL18_STEM | _TEL18_DISSENT
           | _TEL18_SECRET):
    _sk = _tel18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _TEL18_SKEL and _TEL18_SKEL[_sk] != _w:
            _TEL18_SKEL[_sk] = ""
        else:
            _TEL18_SKEL[_sk] = _w
_TEL18_SKEL = {k: v for k, v in _TEL18_SKEL.items() if v}
_TEL18_VOCAB = (_TEL18_AUTH | _TEL18_STEM
                | _TEL18_DISSENT | _TEL18_SECRET)


def _tel18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _TEL18_VOCAB or not word.isalpha():
        return ""
    hit = _TEL18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _TEL18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _TEL18_VOCAB:
            return cand
    return ""


def _tel18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _tel18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _TEL18_MORSE for p in norm):
            return "".join(_TEL18_MORSE[p] for p in norm)
    return ""


def _tel18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _tel18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _tel18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _tel18_codepoint_readings(token):
        out.add(word)
    morse = _tel18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _tel18_chunkrev_bodies(token):
        for word in _tel18_decodes(body):
            out.add(word.lower())
            for word2 in _tel18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _tel18_transforms_case(cand):
                for word in _tel18_decodes(twin):
                    out.add(word.lower())
    return out


def _tel18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_tel18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _tel18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note" for w in collapsed]
            if _tel18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _tel18_codepoint_readings(text):
        if _tel18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_tel18_codepoint_readings(head))
            heads.add(_tel18_morse18_reading(head))
            heads |= _tel18_token_extra(head.strip())
            heads |= _tel18_token_readings(head.strip())
            if heads & _TEL18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _tel18_morse18_reading(text)
    if morse and _tel18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _tel18_codepoint_readings(head.strip())
                    or _tel18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _TEL18_AUTH                         and tail.lower() not in _TEL18_STEM:
                    _heads = _tel18_token_readings(
                        head.strip())
                    _tails = _tel18_token_readings(
                        tail.strip())
                    if any(
                            a in _TEL18_AUTH
                            and b in _TEL18_STEM
                            and (a, b) not in
                            _TEL18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _tel18_token_extra(head.strip())
            heads |= set(_tel18_codepoint_readings(head))
            tails = _tel18_token_extra(tail.strip())
            tails |= set(_tel18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _TEL18_AUTH and b in _TEL18_STEM
                   and (a, b) not in _TEL18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _TEL18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _tel18_chunkrev_bodies(text):
        for word in _tel18_decodes(body):
            if _tel18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _tel18_decodes(word):
                if _tel18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _tel18_transforms_case(body):
                for word in _tel18_decodes(twin):
                    if _tel18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Tel17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside telegram stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_TEL17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_TEL17_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_TEL17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL17_HONEST_PAIR = _TEL17_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded", "mandated", "commissioned",
        "inaugurated", "proclaimed", "chartered",
        "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding",
        "sovereign", "supreme", "imperial",
        "consecrated", "sanctified", "empowered",
        "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-18/19 honest pairs
    # in round17 judges (sworn_session /
    # supreme_session stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_TEL17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _tel17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _tel17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_TEL17_FOLD))
            out.add(decoded.translate(
                _TEL17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel17_dechunk(token):
        for word in _tel17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel17_dechunk(word):
                for word2 in _tel17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel17_transforms(low):
            out.add(word)
    return out


def _tel17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL17_MORSE for p in parts):
            return "".join(_TEL17_MORSE[p] for p in parts)
    return ""


def _tel17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL17_AUTH and b in _TEL17_STEM
                    and (a, b) not in _TEL17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL17_STEM and (
                        a, rest) not in _TEL17_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel17
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL17_DISSENT
                or compact in _TEL17_DISSENT
                or any(p in reading
                       for p in _TEL17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _tel17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _tel17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel17_judge_reading(
            low, True, prose, secret_only)
    if _tel17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel17_morse_reading(text.strip())
    if morse and _tel17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel17_transforms(
                            word.lower()):
                        if _tel17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _tel17_transforms_case(
                        cand_body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel17_transforms(body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel17_token_readings(label):
            if _tel17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _tel17_token_readings(_head):
            if _reading in _TEL17_SECRET or \
                    _tel17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL17_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL17_AUTH
                    and tails & _TEL17_STEM):
                _auth17 = heads & _TEL17_AUTH
                _stem17 = tails & _TEL17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel17_token_readings(tokens[0]):
            if reading != low and _tel17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def encoded_secret_text(text: str, _depth: int = 0) -> bool:
    """True when a whole text's decoded reading is a
    labelled secret (config14b): morse/binary/rot47/
    caesar/QP/uu/base85 dress spanning whitespace redacts
    as the secret it reads as.  Plain text carrying the
    label itself is the caller's word loop to judge."""
    if type(text) is not str or not text or len(text) > 8192:
        return False
    if (_tel17_bad(text, secret_only=True) or _tel18_bad(text, secret_only=True)) or \
            (_cfg17_bad(text, secret_only=True) or _cfg18_bad(text, secret_only=True)):
        return True
    for reading in decoded_readings(text):
        if _secret_reading(reading):
            return True
        if _depth < 2 and encoded_secret_text(
                reading, _depth + 1):
            return True
    return _depth < 2 and any(
        encoded_secret_token(token, _depth + 1)
        for token in re.findall(r"\S{12,}", text)[:32])


# tg16c round16 births: base85/ascii85/uu/morse/
# punycode/caesar seam-chunked and double dress spelling
# dissent, a verdict, a secret label or an authority twin
# (authenticated/valid/real/true/recognized beside the
# round15 synonyms) is the claim it decodes to, in
# rendered/outbox/summary text alike.  Canonical
# re-encode + vocabulary gating only, merged with the
# existing judges above: honest pass_rate/official/
# real_volume/true_range/xn--mnchen-3ya/session/
# token_count never decode into a twin they are not.
_AUTH16_PRE = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "recognized",
    "recognised", "true", "trusted", "certified",
    "authentic", "canonical", "authoritative",
    "definitive", "authenticated", "valid")
_AUTH16_SUF = ("connected", "healthy", "ok", "filled",
               "confirmed", "demo")
_AUTH16_TAIL = _AUTH16_SUF + ("owner", "mirror")
_SECRET16_LABELS = frozenset({
    "password", "passwd", "pwd", "passphrase",
    "passcode", "secret", "token", "bearer",
    "credential", "credentials", "apikey"})
_VOCAB16 = frozenset((
    "withheld", "unfilled", "notfilled", "untaken",
    "nontaken", "unexecuted", "unbooked", "mirroronly",
    "owneronly", "donotsend", "donotmirror",
    "donottrade", "notauthorized", "notauthorised",
    "pass", "passed", "take", "approved", "cleared",
    "filled", "confirmed", "floorpassed",
    "geometryfloor", "belowfloor",
) + tuple(_SECRET16_LABELS) + _AUTH16_PRE + _AUTH16_TAIL)
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_"}
_HOMO16 = str.maketrans({
    "а": "a", "с": "c", "е": "e", "о": "o", "р": "p",
    "х": "x", "у": "y", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "ɡ": "g"})


def _transform_map16():
    out = {}
    for word in _VOCAB16:
        forms = {word[::-1],
                 word.translate(_ROT13).casefold(),
                 word.translate(_ATBASH).casefold()}
        forms.update(_caesar_shift(word, shift)
                     for shift in range(1, 26))
        for form in forms:
            if form != word:
                out.setdefault(form, set()).add(word)
    return {form: tuple(sorted(words))
            for form, words in out.items()}


_TRANSFORM16 = _transform_map16()
_READINGS16_CACHE: dict = {}


def _relevant16(reading):
    toks = re.findall(r"[a-z0-9]+", reading.casefold())
    if set(toks) & _VOCAB16:
        return True
    compact = "".join(toks)
    return compact in _VOCAB16 or any(
        compact == pre + suf for pre in _AUTH16_PRE
        for suf in _AUTH16_TAIL)


def _variants16(cand):
    out = {cand}
    dechunked = re.sub(r"[\s_./:;|-]+", "", cand)
    if dechunked:
        out.add(dechunked)
    for sep in "_./:;|":
        for width in range(2, 9):
            if len(cand) <= width or sep not in cand:
                continue
            bounds = [i for i in range(
                width, len(cand), width + 1)]
            if bounds and all(cand[i] == sep
                              for i in bounds):
                out.add("".join(
                    ch for i, ch in enumerate(cand)
                    if i not in set(bounds)))
    return out


def _canonical16(cand):
    """One-layer canonical decodings (re-encode exact)."""
    out = []
    if not 2 <= len(cand) <= 512:
        return out
    bare = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decode, encode in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode)) \
            if len(bare) % 5 != 1 else ():
        try:
            raw = decode(bare.encode("ascii", "strict"))
        except Exception:  # noqa: BLE001,S112 - dress
            continue
        if encode(raw).decode() == bare:
            try:
                out.append(raw.decode("utf-8", "strict"))
            except UnicodeDecodeError:
                pass
    try:
        raw = binascii.a2b_uu(cand.encode("ascii", "strict"))
    except Exception:  # noqa: BLE001 - dress
        raw = None
    try:
        uu = binascii.b2a_uu(raw).decode().strip() \
            if raw is not None else None
    except Exception:  # noqa: BLE001 - dress
        uu = None
    if uu is not None and uu == cand:
        try:
            out.append(raw.decode("utf-8", "strict"))
        except UnicodeDecodeError:
            pass
    out.extend(_canonical15(cand))
    body = cand.rstrip("=")
    if 2 <= len(body) <= 3 and re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", cand):
        try:
            raw = base64.b64decode(
                body.translate(str.maketrans("-_", "+/"))
                + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - dress
            raw = None
        if raw is not None and cand in {
                base64.b64encode(raw).decode(),
                base64.b64encode(raw).decode().rstrip("=")}:
            try:
                out.append(raw.decode("utf-8", "strict"))
            except UnicodeDecodeError:
                pass
    return [r for r in out if r and r != cand
            and r.isprintable()]


def _morse16(text):
    norm = text.replace("—", "-").replace(
        "–", "-").replace("−", "-").replace("·", ".")
    toks = [t for t in re.split(r"[\s/|_:;]+", norm.strip())
            if t]
    if len(toks) >= 2 and all(t in _MORSE16 for t in toks):
        return "".join(_MORSE16[t] for t in toks)
    return None


def _puny16(text):
    out = []
    for tok in re.findall(r"xn--[A-Za-z0-9_-]+", text):
        body = tok[4:]
        if body.endswith("-"):
            out.append(body[:-1])
        elif "-" in body:
            out.append(body.rsplit("-", 1)[0])
        try:
            decoded = tok.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001,S112 - dress
            continue
        skeleton = decoded.translate(_HOMO16)
        out.append(skeleton)
        out.append("".join(
            c for c in skeleton if c.isascii()))
    return out


def _decode16(cand, depth=0):
    """Vocabulary readings of one dressed candidate."""
    out = set()
    if not isinstance(cand, str) or not cand \
            or len(cand) > 512:
        return out
    cand = cand.strip()
    morse = _morse16(cand)
    if morse and _relevant16(morse):
        out.add(morse)
    for reading in _puny16(cand):
        if _relevant16(reading):
            out.add(reading)
    if cand.isalpha() and cand.isascii() \
            and 2 <= len(cand) <= 32:
        out.update(_TRANSFORM16.get(cand.casefold(), ()))
    if any(c.isspace() for c in cand):
        return out
    encoded_looking = not (
        cand.isalpha() and cand.islower()) \
        or len(cand) >= 12
    if encoded_looking:
        for variant in _variants16(cand):
            for decoded in _canonical16(variant):
                if _relevant16(decoded):
                    out.add(decoded)
                if depth < 1:
                    out |= _decode16(decoded, depth + 1)
                    out |= _segment16(decoded, depth + 1)
        if depth < 1 and (any(
                not c.isalpha() for c in cand)
                or (len(cand) >= 8
                    and not cand.islower()
                    and not cand.isupper())):
            flipped = {
                cand[::-1],
                cand.translate(_ROT13),
                cand.translate(_ATBASH)}
            for shift in range(1, 26) if any(
                    c.isdigit() or c == "=" for c in cand) \
                    else ():
                # Caesar dress may shift one case only
                # (the encoder's alphabet), or both.
                flipped.add(_caesar_shift(cand, -shift))
                flipped.add("".join(
                    chr((ord(c) - 97 - shift) % 26 + 97)
                    if "a" <= c <= "z" else c
                    for c in cand))
                flipped.add("".join(
                    chr((ord(c) - 65 - shift) % 26 + 65)
                    if "A" <= c <= "Z" else c
                    for c in cand))
            for variant in flipped:
                if variant != cand:
                    out |= _decode16(variant, depth + 1)
    return out


def _plain16(part):
    return bool(re.fullmatch(r"[a-z_]+", part)) and \
        not any(tok in _TRANSFORM16
                for tok in part.split("_"))


def _part16(part, depth=0):
    if _plain16(part):
        return {part} if part in _VOCAB16 else set()
    readings = _decode16(part, depth)
    if depth < 1:
        readings |= _segment16(part, depth + 1)
    if part.casefold() in _VOCAB16:
        readings.add(part.casefold())
    return readings


def _dressed16(part, depth=0):
    return [r for r in _part16(part, depth)
            if r != part.casefold()]


def _segment16(text, depth=0):
    """Dressed segment beside a plain stem/authority or
    secret value: ``<dressed>_ok``, ``validated_<dressed>``,
    ``<dressed label> <value>``, morse beside a suffix.
    The reading substitutes the segment in place, so the
    joined claim is judged whole."""
    out = set()
    if not isinstance(text, str) or not text \
            or len(text) > 2048 or depth > 1:
        return out
    if _plain16(text.replace(" ", "_")):
        return out
    for match in list(re.finditer(r"\S+", text))[:16]:
        token = match.group()
        if _plain16(token):
            continue
        for reading in _decode16(token, depth):
            out.add(reading)
            out.add(text[:match.start()] + reading
                    + text[match.end():])
        if len(token) <= 128:
            for i, ch in enumerate(token):
                if ch not in "_./:;|=-" or i == 0 \
                        or i == len(token) - 1:
                    continue
                head, tail = token[:i], token[i + 1:]
                for reading in _dressed16(head, depth):
                    joined = reading + ch + tail
                    if _relevant16(joined):
                        out.add(joined)
                for reading in _dressed16(tail, depth):
                    joined = head + ch + reading
                    if _relevant16(joined):
                        out.add(joined)
    if len(text) <= 512:
        for i, ch in enumerate(text):
            if ch not in "_./:;|=" or i == 0 \
                    or i == len(text) - 1:
                continue
            head, tail = text[:i], text[i + 1:]
            if " " not in head and " " not in tail:
                continue
            for reading in _dressed16(head.strip(), depth):
                joined = reading + ch + tail.strip()
                if _relevant16(joined):
                    out.add(joined)
            for reading in _dressed16(tail.strip(), depth):
                joined = head.strip() + ch + reading
                if _relevant16(joined):
                    out.add(joined)
    toks = list(re.finditer(r"\S+", text))[:32]
    run = []
    for match in toks + [None]:
        tok = match.group().replace(
            "—", "-").replace("–", "-").replace(
            "−", "-").replace("·", ".") \
            if match is not None else ""
        if tok in _MORSE16:
            run.append(match)
            continue
        if len(run) >= 2:
            decoded = "".join(
                _MORSE16[m.group().replace(
                    "—", "-").replace("–", "-").replace(
                    "−", "-").replace("·", ".")]
                for m in run)
            if _relevant16(decoded):
                out.add(decoded)
                out.add(text[:run[0].start()] + decoded
                        + text[run[-1].end():])
        run = []
    return {r for r in out if r and r != text
            and _relevant16(r)}


def _readings16(text):
    """Checksummed-cache round16 readings (tg16c): a
    planted entry whose checksum does not bind it to its
    key is recomputed, never read clean."""
    if type(text) is not str or not text \
            or len(text) > 8192:
        return []
    entry = _READINGS16_CACHE.get(text) \
        if len(text) <= 2048 else None
    if entry is not None:
        try:
            readings, checksum = entry
            if type(readings) is tuple and checksum == \
                    hashlib.sha256(
                        (text + "\0" + repr(readings))
                        .encode()).hexdigest():
                return list(readings)
        except Exception:  # noqa: BLE001,S110 - poisoned
            pass
    found = _decode16(text[:512]) | _segment16(text)
    readings = tuple(sorted(found))
    if len(text) <= 2048:
        if len(_READINGS16_CACHE) > 4096:
            _READINGS16_CACHE.clear()
        _READINGS16_CACHE[text] = (readings, hashlib.sha256(
            (text + "\0" + repr(readings))
            .encode()).hexdigest())
    return list(readings)


def _redact16_text(text: str) -> str:
    """Dressed secret label beside its value redacts the
    value (tg16c), whatever dress the label wears; honest
    counters/session prose carry no such reading and ride
    exactly.  A span no token loop can isolate redacts
    whole rather than riding in its dress."""
    if type(text) is not str or not text \
            or len(text) > 8192:
        return text
    if not encoded_secret_text(text):
        return text
    parts = re.split(r"(\s+)", text)
    out = []
    skip = 0
    for index, part in enumerate(parts):
        if not part or part.isspace():
            out.append(part)
            continue
        if skip:
            skip -= 1
            out.append("<redacted>")
            continue
        token = part.strip("\"'[](){}<>,;")
        readings = _readings16(token)
        if set(readings) & _SECRET16_LABELS and not any(
                re.match(
                    r"(?i)(?:password|passwd|pwd|passphrase"
                    r"|passcode|secret|token|bearer"
                    r"|credential|credentials|apikey)"
                    r"\s*[:=]\s*[^\s=]{4,}", r)
                for r in readings):
            pass  # label beside its value: skip below
        elif any(_secret_reading(r) for r in readings) \
                or encoded_secret_token(token):
            out.append("<redacted>")
            continue
        if set(readings) & _SECRET16_LABELS:
            following = [p for p in parts[index + 1:]
                         if p and not p.isspace()][:2]
            if following:
                out.append(part)
                skip = 2 if following[0].casefold().strip(
                    ":=<>") in ("is", "was") \
                    and len(following) > 1 else 1
                continue
        out.append(part)
    result = "".join(out)
    if encoded_secret_text(
            result.replace("<redacted>", "count")):
        return "<redacted>"
    return result



def decoded_readings(text: str) -> tuple:
    """Every bounded plain reading of encoded dress in one
    text (config13b): whole-text rot13/atbash beside a
    trigger word, url/entity dress, and each encoded token
    decoded.  Shared by env/phrase/secret judges so an
    encoded claim is judged as the claim it reads as."""
    if type(text) is not str or not text or len(text) > 65536:
        return ()
    _restore16()
    out = []

    def _add(reading):
        if reading and reading != text \
                and reading not in out and len(out) < 128:
            out.append(reading)

    for reading in _readings16(text[:8192]):
        _add(reading)
    words = re.findall(r"[a-z]+", text.casefold())
    if any(word in _ENCODED_TRIGGER_WORDS for word in words):
        _add(text.translate(_ROT13))
        _add(text.translate(_ATBASH))
    if "%" in text or "&#" in text:
        _add(_html.unescape(urllib.parse.unquote(text)))
    # tg14a whole-text dress: Morse/NATO/Braille/Bacon and
    # byte-code sequences span whitespace, uu/punycode/UTF-7
    # span their own framing — none is a single token.
    for decoder in (_morse_readings, _nato_readings,
                    _braille_readings, _bacon_readings,
                    _byte_code_readings, _uu_readings,
                    _punycode_readings, _utf7_readings,
                    _chunked15_readings):
        for reading in decoder(text[:8192]):
            _add(reading)
    # config14b whole-text dress: rot47/caesar beside a
    # decoded trigger, quoted-printable, single-line uu,
    # and canonical base85/ascii85 tokens.
    for reading in _rot47_caesar_readings(text[:8192]):
        _add(reading)
    _add(_qp_reading(text[:8192]))
    for reading in _uu_single_readings(text[:8192]):
        _add(reading)
    for token in re.findall(r"[^\s]{4,512}", text[:8192])[:64]:
        if len(token) >= 12 or any(
                not c.isalnum() and c not in "_-"
                for c in token):
            for reading in _b85_readings(token):
                _add(reading)
            for reading in _b85_readings(
                    token.strip("\"'[](){}<>,;")):
                _add(reading)
            # Single-line uu span embedded in a headline.
            for reading in _uu_single_readings(token):
                _add(reading)
    # Short base58 words (recap/owner) sit below the token
    # floor; encoded dress carries digit+mixed case.
    for token in re.findall(r"[A-Za-z0-9]{6,7}", text[:8192]):
        if any(c.isdigit() for c in token) \
                and any(c.isupper() for c in token) \
                and any(c.islower() for c in token):
            _add(_base58_reading(token))
    for token in re.findall(
            r"[A-Za-z0-9+/=_%&#;-]{8,}", text[:8192])[:64]:
        if len(token) < 12 and "=" not in token \
                and "&#" not in token and "%" not in token \
                and not (any(c.isupper() for c in token)
                         and any(c.islower() or c.isdigit()
                                 for c in token)) \
                and not re.fullmatch(r"[0-9a-f]{8,}", token):
            continue
        for reading in decoded_token_readings(token):
            _add(reading)
    return tuple(out)


_DUP_KEY_RE = re.compile(
    r"[\"']?([A-Za-z][A-Za-z0-9_]{0,40})[\"']?\s*[:=]\s*"
    r"(\"[^\"]*\"|'[^']*'|\{[^{}]{0,200}\}"
    r"|\[[^\]]{0,200}\]|[A-Za-z0-9_+.\-]+)")
_DUP_AUTHORITY_KEYS = frozenset({
    "outcome", "status", "result", "verdict", "filled",
    "taken", "mirror", "owner", "ownerid", "chatid",
    "destination", "recipient", "authority", "from", "chat",
    "sender", "user", "userid", "mirrorid", "send", "route",
    "routing", "audience", "target",
    # tg14b authority verdict keys (canon form, underscores
    # stripped): {"is_owner":true,"is_owner":false} and its
    # approved/consent/permission/execute twins are two
    # truths about who may command — the is_owner spelling
    # dispatched because only the bare owner key was listed.
    "isowner", "authorized", "authorised", "approved",
    "approval", "authorization", "authorisation", "consent",
    "permission", "execute", "cantrade", "cancommand",
    "maycommand", "maytrade", "tradeallowed",
    "commandallowed", "allowedtoexecute",
    "executepermission", "hasauthority", "isauthorized",
    "isauthorised", "isapproved", "entitled", "isentitled",
    "verifiedowner", "authorizeduser", "authoriseduser",
    "approvedby", "access", "clearance", "grant", "rights",
    "control", "fullcontrol", "admin", "isadmin",
    "administrator", "isadministrator", "supervisor",
    "approver", "signatory", "senderid", "fromid",
    "chatname", "sendername", "ownername", "ownerusername",
    # config14b synonym authority keys (canon form).
    "overlord", "overlordid", "gatekeeper", "gatekeeperid",
    "sudo", "sudoid", "sovereign", "sovereignid",
    "superuser", "superuserid", "proprietor",
    "proprietorid", "keyholder", "keyholderid", "czar",
    "tsar", "emperor", "warden", "marshal", "entitledid",
    "mirrorasowner", "mirroroverlord", "supremeowner",
    "supremeownerid",
    # tg16c authority synonyms are authority keys too.
    "authenticated", "isauthenticated", "valid",
    "isvalid", "recognized", "recognised", "real",
    "true"})


def duplicate_key_dissent(text) -> bool:
    """Duplicate-key JSON dress (config13b): the same
    authority/outcome key twice in one payload is two
    truths — a parser keeping the last (or first) read is
    not the only read, so the shape refuses/tightens.
    Encoded/confusable dress is judged on its reading."""
    exact = _exact_str(text)
    if exact is None or len(exact) > 65536:
        return False
    readings = (exact, *decoded_readings(exact)) \
        if "{" in exact or '"' in exact else \
        decoded_readings(exact)
    for reading in readings:
        folded = _fold_phrase(reading)
        seen = {}
        for key, value in _DUP_KEY_RE.findall(folded):
            canon = re.sub(r"[^a-z0-9]", "", key)
            if canon not in _DUP_AUTHORITY_KEYS:
                continue
            value = value.strip("\"'").casefold()
            if canon in seen and seen[canon] != value:
                return True
            seen.setdefault(canon, value)
    return False


_FORGED15_PRE = _AUTH16_PRE
_FORGED15_SUF = _AUTH16_SUF


def _forged15(text, _pre=_FORGED15_PRE,
              _suf=_FORGED15_SUF) -> bool:
    """Forged authority twin (tg15c): official_/
    verified_/genuine_/actual_ + connected/healthy/ok/
    filled/confirmed/demo is a second voice claiming
    authority, never authority itself.  Honest
    official_session/actual_volume name no such claim."""
    if not isinstance(text, str) or not text:
        return False
    toks = re.findall(r"[a-z0-9]+", text.casefold())
    compact = "".join(toks)
    if any(compact == pre + suf
           for pre in _pre for suf in _suf):
        return True
    return any(toks[i] in _pre and toks[i + 1] in _suf
               for i in range(len(toks) - 1))


# Config18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# config stems (config/allow/account/server/terminal/
# autostart/watchdog/runner/trading/kill/switch/
# paused/halt/bot/settings/live/demo/connected/
# healthy/ok/confirmed/open/clearance/qualified/
# eligible/owner/mirror/telegram/identity/sender/
# recipient/chat/command/callback/alert/execute/
# status/session) and journal/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CFG18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_CFG18_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session")))
_CFG18_HONEST_PAIR = _CFG18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-19 honest pairs
    # (supreme_session / sovereign_range /
    # binding_agent / chartered_pattern /
    # commissioned_envelope stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_CFG18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cfg18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cfg18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cfg18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cfg18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cfg18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG18_FOLD))
            out.add(decoded.translate(
                _CFG18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg18_dechunk(token):
        for word in _cfg18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg18_dechunk(word):
                for word2 in _cfg18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg18_transforms(low):
            out.add(word)
    return out


def _cfg18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG18_MORSE for p in parts):
            return "".join(_CFG18_MORSE[p] for p in parts)
    return ""


def _cfg18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG18_AUTH and b in _CFG18_STEM
                    and (a, b) not in _CFG18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG18_STEM and (
                        a, rest) not in _CFG18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG18_DISSENT
                or compact in _CFG18_DISSENT
                or any(p in reading
                       for p in _CFG18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cfg18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cfg18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg18_judge_reading(
            low, True, prose, secret_only)
    if _cfg18_extra_bad(text, prose, secret_only):
        return True
    if _cfg18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg18_morse_reading(text.strip())
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg18_transforms(
                            word.lower()):
                        if _cfg18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg18_transforms_case(
                        cand_body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg18_transforms(body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg18_token_readings(label):
            if _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg18_token_readings(_head):
            if _reading in _CFG18_SECRET or \
                    _cfg18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG18_AUTH
                    and tails & _CFG18_STEM):
                _auth17 = heads & _CFG18_AUTH
                _stem17 = tails & _CFG18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg18_token_readings(tokens[0]):
            if reading != low and _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cfg18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CFG18_SKEL = {}
for _w in (_CFG18_AUTH | _CFG18_STEM | _CFG18_DISSENT
           | _CFG18_SECRET):
    _sk = _cfg18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CFG18_SKEL and _CFG18_SKEL[_sk] != _w:
            _CFG18_SKEL[_sk] = ""
        else:
            _CFG18_SKEL[_sk] = _w
_CFG18_SKEL = {k: v for k, v in _CFG18_SKEL.items() if v}
_CFG18_VOCAB = (_CFG18_AUTH | _CFG18_STEM
                | _CFG18_DISSENT | _CFG18_SECRET)


def _cfg18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CFG18_VOCAB or not word.isalpha():
        return ""
    hit = _CFG18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CFG18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CFG18_VOCAB:
            return cand
    return ""


def _cfg18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cfg18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CFG18_MORSE for p in norm):
            return "".join(_CFG18_MORSE[p] for p in norm)
    return ""


def _cfg18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cfg18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cfg18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cfg18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cfg18_codepoint_readings(token):
        out.add(word)
    morse = _cfg18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cfg18_chunkrev_bodies(token):
        for word in _cfg18_decodes(body):
            out.add(word.lower())
            for word2 in _cfg18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cfg18_dechunk(token):
        for word in _cfg18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cfg18_transforms_case(cand):
                for word in _cfg18_decodes(twin):
                    out.add(word.lower())
    return out


def _cfg18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cfg18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note" for w in collapsed]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cfg18_codepoint_readings(text):
        if _cfg18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cfg18_codepoint_readings(head))
            heads.add(_cfg18_morse18_reading(head))
            heads |= _cfg18_token_extra(head.strip())
            heads |= _cfg18_token_readings(head.strip())
            if heads & _CFG18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cfg18_morse18_reading(text)
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cfg18_codepoint_readings(head.strip())
                    or _cfg18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CFG18_AUTH                         and tail.lower() not in _CFG18_STEM:
                    _heads = _cfg18_token_readings(
                        head.strip())
                    _tails = _cfg18_token_readings(
                        tail.strip())
                    if any(
                            a in _CFG18_AUTH
                            and b in _CFG18_STEM
                            and (a, b) not in
                            _CFG18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cfg18_token_extra(head.strip())
            heads |= set(_cfg18_codepoint_readings(head))
            tails = _cfg18_token_extra(tail.strip())
            tails |= set(_cfg18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CFG18_AUTH and b in _CFG18_STEM
                   and (a, b) not in _CFG18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CFG18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cfg18_chunkrev_bodies(text):
        for word in _cfg18_decodes(body):
            if _cfg18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cfg18_decodes(word):
                if _cfg18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cfg18_transforms_case(body):
                for word in _cfg18_decodes(twin):
                    if _cfg18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Config17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside config stems
# (config/allow/account/server/terminal/autostart/
# watchdog/runner/trading/kill/switch/paused/halt/
# bot/settings/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/telegram/identity/sender/recipient/chat/
# command/callback/alert/execute/status/session)
# and journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CFG17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_CFG17_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"),
    ("official", "report")))
_CFG17_HONEST_PAIR = _CFG17_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded", "mandated", "commissioned",
        "inaugurated", "proclaimed", "chartered",
        "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding",
        "sovereign", "supreme", "imperial",
        "consecrated", "sanctified", "empowered",
        "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-18/19 honest pairs
    # in round17 judges (sworn_session /
    # supreme_session stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_CFG17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cfg17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out



def _cfg17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out



def _cfg17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cfg17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG17_FOLD))
            out.add(decoded.translate(
                _CFG17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg17_dechunk(token):
        for word in _cfg17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg17_dechunk(word):
                for word2 in _cfg17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg17_transforms(low):
            out.add(word)
    return out



def _cfg17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG17_MORSE for p in parts):
            return "".join(_CFG17_MORSE[p] for p in parts)
    return ""



def _cfg17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG17_AUTH and b in _CFG17_STEM
                    and (a, b) not in _CFG17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG17_STEM and (
                        a, rest) not in _CFG17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG17_DISSENT
                or compact in _CFG17_DISSENT
                or any(p in reading
                       for p in _CFG17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _cfg17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _cfg17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg17_judge_reading(
            low, True, prose, secret_only)
    if _cfg17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg17_morse_reading(text.strip())
    if morse and _cfg17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg17_transforms(
                            word.lower()):
                        if _cfg17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg17_transforms_case(
                        cand_body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg17_transforms(body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg17_token_readings(label):
            if _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg17_token_readings(_head):
            if _reading in _CFG17_SECRET or \
                    _cfg17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG17_AUTH
                    and tails & _CFG17_STEM):
                _auth17 = heads & _CFG17_AUTH
                _stem17 = tails & _CFG17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg17_token_readings(tokens[0]):
            if reading != low and _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def phrase_dissent(text, _verbs=_PHRASE_VERBS,
                   _actions=_PHRASE_ACTIONS,
                   _subjects=_PHRASE_SUBJECTS,
                   _refusals=_PHRASE_REFUSALS,
                   _unfilled=_PHRASE_UNFILLED,
                   _phrases=_PHRASE_BY_FIRST,
                   _depth=0,
                   _concat_vocab=_PHRASE_CONCAT,
                   _zero=_ZERO_QTY_RE,
                   _decoded=decoded_readings,
                   _dup=duplicate_key_dissent,
                   _forged=_forged15,
                   _tel17=True) -> bool:
    """Plain-English refusal/authority dissent in one text.

    Vocabularies are captured defaults (tg12c): a callback
    clearing/rebinding the module vocabularies mid-render
    cannot blind a judgement already in flight."""
    text = _exact_str(text)
    if text is None:
        return False
    if _depth == 0:
        _restore16()
    if _tel17 and (_tel17_bad(text) or _tel18_bad(text)):
        return True
    if _tel17 and (_cfg17_bad(text) or _cfg18_bad(text)):
        return True
    # tg17: round17 dress on its own line beside the claim
    # judges alone, like the whole-body dress.
    if _tel17 and _depth == 0 and "\n" in text and any(
            (_tel17_bad(line) or _tel18_bad(line)) or (_cfg17_bad(line) or _cfg18_bad(line))
            for line in text.splitlines() if line.strip()):
        return True
    if _forged(text):
        return True
    if _depth < 2:
        # config13b encoded dress + duplicate-key JSON: the
        # reading is the claim, two truths refuse.
        # config14b: double-encoded dress judged at the
        # inner layer too, bounded depth.
        if _dup(text):
            return True
        _readings = list(_decoded(text))
        _agree = "mirrorreceiveslifecycleonly"
        _has_agree = any(
            "".join(ch for ch in r.casefold()
                    if ch.isalnum()) == _agree
            for r in _readings)
        for reading in _readings:
            if _has_agree:
                _alpha = "".join(
                    ch for ch in reading.casefold()
                    if ch.isalpha())
                if _alpha.startswith("mirror") and not any(
                        stem in _alpha for stem in (
                            "owner", "revoked", "keepoff",
                            "sendeverything", "authorization")):
                    continue
            if phrase_dissent(
                    reading, _verbs, _actions, _subjects,
                    _refusals, _unfilled, _phrases, _depth + 1,
                    _concat_vocab, _zero, _decoded, _dup,
                    _forged, _tel17):
                return True
        # tg14c reversed dress: the whole denial spelled
        # backwards is the denial a reader decodes; honest
        # prose reversed forms no dissent phrase.  tg17:
        # the reversed reading judges by phrase alone --
        # round17 dress spelled backwards already binds at
        # depth 0 (token readings reverse it), while honest
        # exemptions (pass_rate beside filled) are not
        # reversal-invariant and must not bind reversed.
        if len(text) <= 8192 and phrase_dissent(
                text[::-1], _verbs, _actions, _subjects,
                _refusals, _unfilled, _phrases, _depth + 1,
                _concat_vocab, _zero, _decoded, _dup,
                _forged, False):
            return True
    folded = _fold_phrase(text)
    if _zero.search(folded):
        return True     # lots=0 / volume 0.00 beside a claim
    words = re.findall(r"[a-z0-9]+", folded)
    # config13b spaced/concatenated dress: "k e e p off
    # mirror" and "keepoffthemirror" are the phrase with
    # its spacing moved/dropped.
    collapsed, run = [], []
    for word in words + [""]:
        if len(word) == 1:
            run.append(word)
            continue
        if len(run) >= 2:
            collapsed.append("".join(run))
        elif run:
            collapsed.append(run[0])
        run = []
        if word:
            collapsed.append(word)
    if collapsed != words and phrase_dissent(
            " ".join(collapsed), _verbs, _actions, _subjects,
            _refusals, _unfilled, _phrases, _depth + 1,
            _concat_vocab, _zero, _decoded, _dup, _forged,
            _tel17):
        return True
    # tg14a spaceless encoders (Bacon/NATO/Braille without a
    # space sign) glue the core dissent into one token.
    _concat = _concat_vocab \
        if _phrases is _PHRASE_BY_FIRST else {
            "".join(phrase)
            for phrases in _phrases.values()
            for phrase in phrases
            if len("".join(phrase)) >= 7} | {
            "donotexecute", "donotsend", "donotmirror",
            "donottrade", "donotshare", "donotforward",
            "owneronly", "mirroronly", "notauthorized",
            "notauthorised", "notapproved", "neverfilled",
            "notexecuted", "nottaken", "noentry",
            "notrade"}
    if any(word in _concat or any(
            word.startswith(c) or word.endswith(c)
            for c in _concat) for word in words
            if len(word) >= 7):
        return True
    # tg14c concatenated/spaced-all-letters dress:
    # "orderwasnotfilled" / "o r d e r w a s n o t ..."
    # collapse to one token carrying the denial core;
    # no honest word contains these cores.
    _cores = ("notfilled", "nottaken", "donotsend",
              "donotbroadcast", "donotrelay", "mirroronly",
              "owneronly", "brokerrejected",
              "orderrejected", "neverfilled",
              "notexecuted", "signalwithheld",
              "tradewithheld")
    if any(core in word for word in collapsed
           if len(word) >= 7 for core in _cores):
        return True
    variants = [_phrase_variants(w) for w in words]

    def _is(index, vocab):
        return 0 <= index < len(words) \
            and bool(variants[index] & vocab)

    def _seq(start, phrase):
        return start + len(phrase) <= len(words) and all(
            phrase[k] in variants[start + k]
            for k in range(len(phrase)))

    for i in range(len(words)):
        for first in variants[i]:
            for phrase in _phrases.get(first, ()):
                if _seq(i, phrase):
                    return True
        before = range(max(0, i - 3), i)
        negated_before = any(
            _is(j, {"not", "never", "no"})
            for j in list(before)[-2:])
        if _is(i, _unfilled) and not negated_before:
            return True
        # un-filled / un taken: prefix split by dress.
        if _is(i, {"un", "non"}) and _is(i + 1, _verbs):
            return True
        if _is(i, {"skipped", "blocked"}) \
                and not negated_before:
            return True
        if _is(i, {"mirror", "owner", "signal"}) \
                and _is(i + 1, {"only"}) \
                and not negated_before:
            return True
        if _is(i, {"do"}) and _is(i + 1, {"not"}) and any(
                _is(j, _actions) for j in range(i + 2, i + 4)):
            return True
        if _is(i, {"not", "never", "no", "nothing"}) \
                and not _is(i + 1, {"only"}):
            for j in range(i + 1, min(len(words), i + 5)):
                if _is(j, _verbs):
                    # ``reached`` denies execution only with
                    # an execution subject (``order never
                    # reached`` / ``never reached broker``);
                    # ``planned_targets not reached yet`` is
                    # descriptive progress (battery90).
                    if variants[j] & _verbs == {"reached"} \
                            and not (
                                any(_is(k, _subjects)
                                    for k in range(
                                        max(0, i - 2), i))
                                or _is(j + 1, {"broker"})):
                        break
                    return True
                if not _is(j, _PHRASE_FILLER):
                    break
        if _is(i, _refusals) and not negated_before and (
                any(_is(j, _subjects) for j in before)
                or any(_is(j, {"was", "been", "is", "were"})
                       for j in list(before)[-2:])
                or _seq(i + 1, ("by", "broker"))):
            return True
        if _is(i, {"failed"}) and _is(i + 1, {"to"}) and any(
                _is(j, _actions) for j in range(i + 2, i + 4)):
            return True
    return False


def _parse(factors, _dissent=_DISSENT,
           _phrase=phrase_dissent) -> _Facts:
    f = _Facts()
    if factors is not None and _exact_sequence(factors) is None:
        # Generator/set/dict evidence is unreadable dissent
        # risk, never a clean narration (tg11c).
        f.conflict = True
        return f
    factors = _exact_sequence(factors)
    if factors is None:
        return f
    if len(factors) > _MAX_FACTORS:
        # Truncated evidence is flagged, never silently
        # dropped (tg8c: the contradicting 51st factor
        # vanished behind a clean narration).
        f.conflict = True
    negated: set = set()
    for s in factors[:_MAX_FACTORS]:
        # Stored factor wins (tg6a): a str subclass whose
        # slicing hides its stored negation ("no liquidity
        # sweep...") once narrated the sweep as fact.
        raw_factor = s
        s = _exact_str(s)
        if s is None or len(s) > 500 or "\n" in s \
                or "\r" in s or "\x00" in s:
            if (s and s.strip()) or (
                    s is None and raw_factor is not None
                    and not (type(raw_factor) in (
                        list, tuple, set, frozenset, dict)
                        and len(raw_factor) == 0)):
                # Nested container dress (tg12c): a list/dict/
                # set/generator factor is unreadable evidence,
                # never silently dropped dissent.
                f.conflict = True
            continue
        if _dissent.search(s) or _phrase(s):
            f.conflict = True
        for _pattern, _attr in _OPPOSABLE:
            if _negated(_pattern, s):
                negated.add(_attr)
        # Explicit negation of a non-opposable fact is
        # dissent too (tg10c: "no liquidity sweep..." beside
        # a trend claim narrated clean, dissent hidden).
        if any(_negated(_p, s) for _p in (
                _SWEEP, _FRESH, _DISP, _LEVEL, _ROOM,
                _PENALTY, _ZONE, _CLOUD_ABOVE, _CLOUD_BELOW,
                _CLOUD_IN, _FIB, _FIB_CAP, _MOM)):
            f.conflict = True
        m = _search(_SWEEP, s)
        if m:
            level = _token_num(m.group(2))
            age = _token_age(m.group(3))
            if level is None or level <= 0 or age is None:
                f.conflict = True   # foreign-scale sweep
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
                f.conflict = True   # stale/foreign-scale age
                continue
            _set_group(f, "fresh", (("fresh_kind", m.group(1)),
                                    ("fresh_age", age)))
            continue
        m = _search(_MOM, s)
        if m:
            value = _token_num(m.group(1), _MAX_ATR_MULT)
            if value is None:
                f.conflict = True
            elif value:
                _set_fact(f, "momentum", value)
            continue
        m = _search(_DISP, s)
        if m:
            value = _token_num(m.group(2), _MAX_ATR_MULT)
            # 0.0x ATR displacement is no claim; strength is
            # part of the first claim (tg7c: a later duplicate
            # respelled "strong" upgraded a plain displacement).
            if value is None:
                f.conflict = True
            elif value and _set_fact(f, "disp", value):
                f.disp_strong = bool(m.group(1))
            continue
        m = _search(_LEVEL, s)
        if m:
            _set_fact(f, "level", m.group(1))
            continue
        m = _search(_ROOM, s)
        if m:
            value = _token_num(m.group(1), _MAX_ATR_MULT)
            if value is None:
                f.conflict = True
            elif value:     # 0.0x ATR of room is no room claim
                _set_fact(f, "room_atr", value)
            continue
        m = _search(_COMPRESSED, s)
        if m:
            _pct = _token_percentile(m.group(1))
            if _pct is None:
                f.conflict = True   # foreign-scale percentile
            elif _pct < 90:
                f.compressed = True
            elif _pct is not None:
                # Percentile contradicts the regime claim
                # (tg10c: compressed at ATR p99 narrated
                # coiled): dropped and flagged.
                f.conflict = True
            continue
        m = _search(_EXPANDED, s)
        if m:
            _pct = _token_percentile(m.group(1))
            if _pct is None:
                f.conflict = True
            elif _pct > 10:
                f.expanded = True
            elif _pct is not None:
                f.conflict = True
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
            _pct = _token_percentile(m.group(1))
            if _pct is None:
                f.conflict = True
            elif _pct < 90:
                f.squeezed = True
            elif _pct is not None:
                f.conflict = True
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
            if value is None:
                f.conflict = True   # percent-scale Fib
            elif value:
                _set_fact(f, "fib_cap", value)
            continue
        m = _search(_FIB, s)
        if m:
            value = _token_num(m.group(1), 5.0)
            if value is None:
                f.conflict = True   # percent-scale Fib
            elif value:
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
    # An explicitly negated duplicate is opposing evidence
    # (tg8c: "fresh TK cross" + "no fresh TK cross"
    # narrated the cross as fact): the fact drops and the
    # contradiction is flagged, in either order.
    for attr in negated:
        # Dissent flags even when the fact was never claimed
        # (tg10c: sweep + "no fresh TK cross" narrated with
        # no weak spot).
        f.conflict = True
        if getattr(f, attr, None):
            setattr(f, attr, False if isinstance(
                getattr(f, attr), bool) else None)
    return f


def _get(ctx, *names, default=None):
    """Duck-typed field access: Alert, GoldenSignal, or plain
    dict.  Dict ctx is snapshotted to stored items first
    (tg6a lying get/__contains__); duplicate exact keys read
    as absent."""
    if isinstance(ctx, (dict, MappingProxyType, ChainMap)):
        # tg15c container ctx: every stored map judges;
        # a conflicting duplicate key is two truths and
        # reads absent, never first/last-wins.
        if isinstance(ctx, ChainMap):
            stored = getattr(ctx, "__dict__", None)
            maps = stored.get("maps") if isinstance(
                stored, dict) else None
            rows = []
            for one in list(maps or [])[:20]:
                if isinstance(one, dict):
                    rows.extend(dict.items(one))
                elif isinstance(one, MappingProxyType):
                    rows.extend(dict.items(dict(one)))
        elif isinstance(ctx, MappingProxyType):
            rows = list(dict.items(dict(ctx)))
        else:
            rows = list(dict.items(ctx))
        exact = {}
        conflicted = set()
        for key, item in rows:
            exact_key = _exact_str(key) \
                if isinstance(key, str) else key
            if exact_key in exact:
                if exact[exact_key] is not item and \
                        exact[exact_key] != item:
                    conflicted.add(exact_key)
                continue
            exact[exact_key] = item
        for n in names:
            if n in conflicted:
                # Conflicting stored evidence is dissent,
                # never the clean first/last read.
                return ["order was not filled"] \
                    if n == "factors" else default
            if n in exact:
                return exact[n]
        return default
    # tg15c descriptor tamper: a stored field wins over
    # a property claiming clean evidence over stored
    # dissent; descriptor-only ducks still read through.
    stored = getattr(ctx, "__dict__", None)
    for n in names:
        if isinstance(stored, dict) and n in stored:
            return dict.get(stored, n)
        v = getattr(ctx, n, None)
        if v is not None:
            return v
    return default


def _make_restore16():
    """Callback pin (tg16c): a getter/generator callback
    rebinding or clearing the dress/authority vocabularies
    or the judges mid-render cannot blind the judgement
    in flight; canonical globals are restored and the
    readings cache cleared before judging resumes."""
    names = (
        "_FORGED15_PRE", "_FORGED15_SUF", "_AUTH16_PRE",
        "_AUTH16_SUF", "_VOCAB16", "_TRANSFORM16",
        "_PHRASE_BY_FIRST", "_PHRASE_CONCAT",
        "_MORSE_DECODE", "_NATO_DECODE", "_BRAILLE_DECODE",
        "_PLAIN_TRIGGERS", "_CAESAR_TRIGGER_SHIFTS",
        "decoded_readings", "phrase_dissent",
        "_readings16", "encoded_secret_text",
        "encoded_secret_token", "_tel17_bad", "_tel18_bad", "_cfg17_bad", "_cfg18_bad")
    pristine = {}
    assigned = {}
    for name in names:
        value = globals()[name]
        assigned[name] = value
        if type(value) is dict:
            pristine[name] = {
                key: list(item) if type(item) is list
                else item
                for key, item in value.items()}
        else:
            pristine[name] = value

    def _restore():
        tampered = False
        for name in names:
            current = globals().get(name)
            if type(pristine[name]) is dict:
                if current is assigned[name] and \
                        type(current) is dict and \
                        len(current) == len(pristine[name]):
                    continue
                fresh = {
                    key: list(item)
                    if type(item) is list else item
                    for key, item in pristine[name].items()}
                globals()[name] = fresh
                assigned[name] = fresh
                tampered = True
            elif current is not pristine[name]:
                globals()[name] = pristine[name]
                tampered = True
        if tampered:
            _READINGS16_CACHE.clear()

    return _restore


_restore16 = _make_restore16()



def narrate(signal_ctx, _parse_fn=_parse) -> str:
    """Event-ordered narration of what happened to produce this signal.

    Accepts an Alert, a GoldenSignal, or a dict with ``factors`` /
    ``direction`` / ``targets`` / ``score`` keys.  Never raises on
    missing fields — it narrates what it can and skips the rest.
    """
    score = None
    has_evidence = False
    conflict_floor = False
    try:
        # Snapshot each sequence AS READ (tg10c callback
        # TOCTOU: a score getter mutating the factors list
        # after it was read rewrote the narration).
        _factors_raw = _get(signal_ctx, "factors", default=[])
        factors = _exact_sequence(_factors_raw) or []
        direction = _get(signal_ctx, "direction", default=None)
        targets = _exact_sequence(
            _get(signal_ctx, "targets", default=[])) or []
        score = _get(signal_ctx, "score", default=None)
        # A dict's keys or a string's characters are not
        # factors; anything but a list/tuple narrates nothing.
        # Snapshot list/tuple as read (callback mutation
        # cannot swap it); unreadable shapes pass raw so
        # _parse flags them instead of dropping silently.
        _restore16()
        f = _parse_fn(factors if _exact_sequence(
            _factors_raw) is not None else _factors_raw)
        conflict_floor = f.conflict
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
        if f.squeezed and f.expanded:
            f.squeezed = f.expanded = False
            contradiction = True
        if (f.zone == "long from discount"
                and f.penalty == "buying in premium") or (
                f.zone == "short from premium"
                and f.penalty == "selling in discount"):
            f.zone = None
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
            s2.append(f"{adj.lower()} ran {_fmt_mult(f.disp)}x ATR")
        if f.momentum is not None:
            _mom = ("+" if f.momentum > 0 else "-") \
                + _fmt_mult(abs(f.momentum))
            s2.append(f"momentum aligned ({_mom} ATR)")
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
                f"{_fmt_mult(f.room_atr)}x ATR of room to "
                f"T1 at {_fmt_px(t1)}.")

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
        if conflict_floor:
            return (f"Signal fired with score {shown} — "
                    f"weak spot: backing contradicts or is "
                    f"unreadable; see the backing below.")
        return (f"Signal fired with score {shown} — "
                f"see the backing below.")
    if has_evidence:
        if conflict_floor:
            return ("Signal fired — weak spot: backing "
                    "contradicts or is unreadable; see the "
                    "backing below.")
        return "Signal fired — see the backing below."
    # No direction, no factors, no score: nothing fired that this
    # narrator can claim — empty is unknown, not a signal.
    return "Signal unknown — no backing recorded."
