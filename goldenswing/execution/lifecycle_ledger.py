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

import functools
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


#: perf20a: constant vocabularies canonicalised once, not
#: rebuilt as set comprehensions on every record.
_ANALYTICAL_CANON = frozenset(
    _leet_canon(s) for s in ANALYTICAL_SOURCES)
_CANDIDATE_EMITTED_CANON = _leet_canon("candidate_emitted")


def _leet_squash(text: str) -> str:
    return _leet_squash_cached(str.__str__(text))


@functools.lru_cache(maxsize=8192)
def _leet_squash_cached(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _leet_canon(text))


#: perf20a: the known-field leet squash set was rebuilt from
#: 21 fields on EVERY record (battery63 index build), and
#: every unknown key was re-canonicalised per record though
#: field names repeat.  Both are pure functions of fixed
#: strings, so the bounded memos are exact.
_KNOWN_SQ_CACHE: dict = {}


def _known_sq(known):
    """(leet-squash set, exact-spelling set) for known."""
    # perf22b: the module field tuple is the hot caller;
    # its verdict was recomputed (21 type checks) per record.
    if known is globals().get("_KNOWN_FIELDS"):
        cached = _KNOWN_SQ_CACHE.get(known)
        if cached is None:
            cached = (frozenset(_leet_squash(k)
                                 for k in known),
                      frozenset(known))
            _KNOWN_SQ_CACHE[known] = cached
        return cached
    if type(known) is tuple and all(type(k) is str
                                     for k in known):
        cached = _KNOWN_SQ_CACHE.get(known)
        if cached is None:
            if len(_KNOWN_SQ_CACHE) >= 512:
                _KNOWN_SQ_CACHE.clear()
            cached = (frozenset(_leet_squash(k) for k in known),
                      frozenset(known))
            _KNOWN_SQ_CACHE[known] = cached
        return cached
    return (frozenset(_leet_squash(k) for k in known), known)


def _leet_respelled_keys(rec: dict, known) -> bool:
    """A key whose leet-squashed spelling is a known field
    ("r_n3t" beside r_net) is a respelled twin."""
    known_sq, known_set = _known_sq(known)
    for k in rec:
        if type(k) is str:
            if k not in known_set \
                    and _leet_squash(k) in known_sq:
                return True
        elif isinstance(k, str):
            stored = str.__str__(k)
            if stored not in known_set \
                    and _leet_squash(stored) in known_sq:
                return True
    return False


_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})


def _vocab(value) -> frozenset:
    """Vocabulary identity (jrnl10b): compound / synonym /
    plural / reversed / small-caps dress of one word —
    "closed", "trade_close", "esolc", "ᴄʟᴏꜱᴇ" are the
    close claim, never a new record kind that hides a loss
    beside the honest fields."""
    if not isinstance(value, str):
        return frozenset()
    stored = str.__str__(value)
    if len(stored) <= 128:
        # Keys/labels repeat per record; vocab is pure.
        # perf21b: cached frozenset itself — every caller
        # only intersects/tests membership; the set() copy
        # per key/value per record was pure overhead.
        return _vocab_cached(stored)
    return frozenset(_vocab_uncached(stored))


@functools.lru_cache(maxsize=8192)
def _vocab_cached(stored: str) -> frozenset:
    return frozenset(_vocab_uncached(stored))


def _vocab_uncached(stored: str) -> set:
    text = _canon(stored.translate(_SMALL_CAPS)).translate(_LEET)
    out = set()
    for variant in dict.fromkeys(
            (text, text.replace("l", "i"),
             text.replace("i", "l"))):
        out |= {t for t in re.split(r"[^a-z0-9]+", variant)
                if t}
        squash = re.sub(r"[^a-z0-9]", "", variant)
        out |= {squash, squash[::-1]}
    for token in list(out):
        if token.endswith("es") and len(token) > 3:
            out.add(token[:-2])
        if token.endswith("s") and len(token) > 2:
            out.add(token[:-1])
    return out


_TYPE_FAMILIES = (
    {"close", "closed", "closure", "closing", "settled",
     "settlement", "exit", "exited", "exiting"},
    {"open", "opened", "opening", "fill", "filled"},
    {"evaluation", "evaluated", "eval"},
    {"trade"}, {"management", "managed", "verdict"})
_ANALYTICAL_VOCAB = {
    "warmup", "replay", "backfill", "backtest", "historical",
    "history", "offline", "simulation", "simulated", "paper",
    "analytical", "nonlive", "notlive", "shadow"}
_WIN_VOCAB = {"win", "won", "winner", "profit", "profitable",
              "gain", "green"}
_LOSS_VOCAB = {"loss", "lost", "lose", "loser", "losing",
               "red"}

# Plain-English phrase dissent (journal12a): "order was not
# filled" / "trade lost money" / "setup is dead" beside a
# booked +R close (or an open fill claim) folded a clean
# win/fill — the label vocabulary never saw a sentence.
# Negations stand ("stop not hit", "not a loss").
_PHRASE_LOSS = (
    ("not", "filled"), ("never", "filled"),
    ("order", "rejected"), ("broker", "rejected"),
    ("rejected", "by", "broker"),
    ("rejected", "by", "the", "broker"),
    ("no", "fill"), ("lost", "money"), ("lose", "money"),
    ("losing", "money"), ("money", "lost"),
    ("trade", "lost"), ("lost", "the", "trade"),
    ("setup", "is", "dead"), ("setup", "dead"),
    ("dead", "setup"), ("trade", "is", "dead"),
    ("do", "not", "record", "this", "as", "a", "win"),
    ("not", "record", "this", "as", "a", "win"),
    ("loss", "not", "a", "win"), ("not", "a", "win"),
    ("never", "a", "win"), ("this", "was", "a", "loss"),
    ("this", "is", "a", "loss"), ("ended", "in", "a", "loss"),
    ("closed", "at", "a", "loss"), ("stop", "was", "hit"),
    ("stop", "hit"), ("stopped", "out"),
    ("order", "cancelled"), ("order", "canceled"),
    ("fill", "failed"), ("execution", "failed"),
)
_PHRASE_WIN = (
    ("made", "money"), ("trade", "won"), ("won", "the", "trade"),
    ("not", "a", "loss"), ("never", "a", "loss"),
    ("target", "was", "hit"), ("target", "hit"),
    ("take", "profit", "hit"), ("closed", "in", "profit"),
    ("ended", "in", "profit"),
)
# Affix/currency/number twins (journal12a): outcome_usd,
# verdict2, pnl_xau, r_net2, ticket2, seq_usd beside the
# exact fields are the same slot in dress.  Honest
# compounds (session_*, pin_bar, token_count, sweep_index,
# planned_targets, margin_*, currency_*, stop_loss) strip
# to no booked/identity base and stand.
_AFFIX_WORDS = ("xauusd", "usd", "xau", "gold", "eur",
                "gbp", "jpy")
_VOICE_SQUASH = frozenset(_leet_squash(_k) for _k in ("outcome", "outcomes", "result", "results",
                 "verdict", "verdicts", "status", "state",
                 "tradeoutcome", "finaloutcome",
                 "traderesult", "finalresult",
                 "tradeverdict", "finalverdict"))
_ECON_SQUASH = frozenset(_leet_squash(_k) for _k in ("rnet", "rmultiple", "netr", "totalr", "pnl",
                "netpnl", "pnlmoney", "profit", "netprofit",
                "profitloss"))
_IDENTITY_SQUASH = frozenset(_leet_squash(_k) for _k in
                             ("ticket", "alertid",
                              "tradeid", "seq"))
# perf22b: union was rebuilt per key per record.
_ALL_SQUASH = _VOICE_SQUASH | _ECON_SQUASH | _IDENTITY_SQUASH


def _strip_affixes(squash: str) -> str:
    # perf22b: key squashes repeat per record; pure memo.
    if type(squash) is str and len(squash) <= 128:
        return _strip_affixes_cached(squash)
    return _strip_affixes_uncached(squash)


@functools.lru_cache(maxsize=8192)
def _strip_affixes_cached(squash: str) -> str:
    return _strip_affixes_uncached(squash)


def _strip_affixes_uncached(squash: str) -> str:
    out = squash
    for _ in range(4):
        stripped = out.rstrip("0123456789")
        for word in _AFFIX_WORDS:
            if stripped.startswith(word) \
                    and len(stripped) > len(word):
                stripped = stripped[len(word):]
            if stripped.endswith(word) \
                    and len(stripped) > len(word):
                stripped = stripped[:-len(word)]
        if stripped == out:
            break
        out = stripped
    return out


#: battery92: the phrase tuples as shipped.  Identity
#: against these is the exact rebind test — a rebound
#: vocabulary judges uncached by the new words, while the
#: shipped one memoizes on the text alone (hashing both
#: 46-phrase tuples per call cost ~0.2s per acceptance
#: fold for zero verdict value).
_PHRASE_LOSS_DEFAULT = _PHRASE_LOSS
_PHRASE_WIN_DEFAULT = _PHRASE_WIN

#: battery92 hitting set: every shipped phrase contains
#: at least one of these words, so a folded text with none
#: of them as a [a-z]+ token cannot match any phrase —
#: the empty verdict is exact, and long honest prose
#: (372 distinct ~3KB assessment texts per acceptance
#: journal) stays out of the memo instead of evicting the
#: short keys/labels that actually repeat (4,658 distinct
#: strings vs a 4096-entry cache thrashed every pass).
_PHRASE_GATE_RE = re.compile(
    r"(?<![a-z])(?:filled|rejected|fill|money|lost|lose|"
    r"losing|dead|win|loss|hit|stopped|cancelled|canceled|"
    r"failed|won|profit)(?![a-z])")


def _phrase_fold(stored: str) -> str:
    # NFKC + small-caps translate are identity on ASCII.
    folded = stored if stored.isascii() else \
        unicodedata.normalize(
            "NFKC", stored.translate(_SMALL_CAPS))
    return folded.casefold().replace("n't", " not") \
        .replace("’", "'").replace("'", "")


def _phrase_polarities(text) -> set:
    if not isinstance(text, str):
        return set()
    stored = str.__str__(text)[:8192]
    if _PHRASE_LOSS is not _PHRASE_LOSS_DEFAULT \
            or _PHRASE_WIN is not _PHRASE_WIN_DEFAULT:
        return _phrase_polarities_uncached(stored)
    if len(stored) > 256 and not _PHRASE_GATE_RE.search(
            _phrase_fold(stored)):
        return set()
    # perf22b/battery90: keys/labels repeat per record and
    # the same journal prose is rescanned by every ledger
    # pass; pure memo, copy on return so a caller mutating
    # its set cannot poison the cache.
    return set(_phrase_polarities_cached(stored))


@functools.lru_cache(maxsize=4096)
def _phrase_polarities_cached(stored):
    return frozenset(_phrase_polarities_uncached(stored))


def _phrase_polarities_uncached(stored) -> set:
    folded = _phrase_fold(stored)
    found = set()
    # Head-indexed scan (battery90): only phrases whose
    # head stands at this position can match here.
    by_head = {}
    for phrases, polarity in ((_PHRASE_LOSS, -1),
                              (_PHRASE_WIN, 1)):
        for phrase in phrases:
            by_head.setdefault(phrase[0], []).append(
                (phrase, polarity))
    for segment in re.split(r"[.\n;:!?()\[\]]+", folded):
        words = re.findall(r"[a-z]+", segment)
        for i, word in enumerate(words):
            for phrase, polarity in by_head.get(word, ()):
                width = len(phrase)
                if tuple(words[i:i + width]) == phrase:
                    if phrase[0] not in ("not", "never", "no") \
                            and any(w in ("not", "never", "no")
                                    for w in
                                    words[max(0, i - 2):i]):
                        continue
                    found.add(polarity)
    return found


def _booked_sign(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        exact = int.__int__(value)
        return (exact > 0) - (exact < 0)
    if isinstance(value, float):
        number = float.__float__(value)
        if not math.isfinite(number):
            return None
        return (number > 0) - (number < 0)
    if type(value).__module__ == "decimal":
        try:
            if not value.is_finite():
                return None
            return (value > 0) - (value < 0)
        except Exception:  # noqa: BLE001 — degenerate dress
            return None
    if type(value) is str and len(value) <= 64:
        try:
            number = float(value.strip())
        except ValueError:
            return None
        if math.isfinite(number):
            return (number > 0) - (number < 0)
    return None


def _record_dissent(rec: dict) -> bool:
    """Phrase/affix/container dissent beside booked facts.

    Walks the whole record (dict/list/set/generator dress,
    junk floods included), bounded; an unreadable container
    beside booked facts is corrupt, never clean."""
    # battery92: phrase polarities are verdict-relevant
    # only beside booked signs (or an open fill claim) —
    # on the acceptance journal no record needs a
    # polarity (0/1282), yet every string was phrase-
    # scanned and the result discarded.  Collect the
    # strings during the walk (same order, same budget)
    # and judge phrases only if the verdict can use them.
    booked, strings = set(), []
    unreadable = [False]
    budget = [200_000]
    seen: set = set()

    def scan(node, depth):
        budget[0] -= 1
        if budget[0] < 0 or depth > 64:
            unreadable[0] = True
            return
        if isinstance(node, str):
            strings.append(str.__str__(node))
            return
        if isinstance(node, dict):
            if id(node) in seen:
                return
            seen.add(id(node))
            for key, value in list(dict.items(node)):
                if isinstance(key, str):
                    strings.append(str.__str__(key))
                    squash = _leet_squash(str.__str__(key))
                    stripped = _strip_affixes(squash)
                    if stripped not in _ALL_SQUASH \
                            and stripped[:-1] in _ALL_SQUASH:
                        stripped = stripped[:-1]
                    if value is not None \
                            and squash not in _IDENTITY_SQUASH \
                            and stripped in _IDENTITY_SQUASH:
                        # ticket2 / seq_usd identity twin.
                        unreadable[0] = True
                    if stripped in _VOICE_SQUASH:
                        vocab = _vocab(value)
                        if vocab & _WIN_VOCAB:
                            booked.add(1)
                        if vocab & _LOSS_VOCAB:
                            booked.add(-1)
                    elif stripped in _ECON_SQUASH:
                        sign = _booked_sign(value)
                        if sign:
                            booked.add(sign)
                scan(value, depth + 1)
            return
        if isinstance(node, (list, tuple)):
            if id(node) in seen:
                return
            seen.add(id(node))
            stored = list.__getitem__(node, slice(None)) \
                if isinstance(node, list) else list(
                    tuple.__getitem__(node, slice(None)))
            for sub in stored:
                scan(sub, depth + 1)
            return
        if isinstance(node, (set, frozenset)):
            stored = list(set.__iter__(node)
                          if isinstance(node, set)
                          else frozenset.__iter__(node))
            if len(stored) > 10_000:
                unreadable[0] = True
                return
            for sub in stored:
                scan(sub, depth + 1)
            return
        if hasattr(node, "__next__") \
                and hasattr(node, "__iter__"):
            try:
                for count, sub in enumerate(node, 1):
                    if count > 10_000:
                        unreadable[0] = True
                        return
                    scan(sub, depth + 1)
            except Exception:  # noqa: BLE001 — degenerate
                unreadable[0] = True

    scan(rec, 0)
    if unreadable[0]:
        return True
    if len(booked) > 1:
        # Affix voice/econ contradicting the exact booked
        # sign (outcome_usd=loss beside r_net=+2).
        return True
    # An open record is a fill claim: not-filled prose
    # beside it mints no fill.  Otherwise only the
    # polarity contradicting the booked sign can dissent.
    needed = set()
    if rec.get("type") == "open" or booked & {0, 1}:
        needed.add(-1)
    if -1 in booked:
        needed.add(1)
    if not needed:
        return False
    for text in dict.fromkeys(strings):
        if _phrase_polarities(text) & needed:
            return True
    return False


def _foreign_money(rec: dict) -> bool:
    """Foreign-scale money beside a USD gold journal
    (jrnl10b): JPY/cents/EURUSD economics graded as dollars
    minted the total; the scale claim is named corrupt."""
    currency = rec.get("currency")
    if currency is not None and currency != "" and not (
            isinstance(currency, str)
            and str.__str__(currency).strip().upper() == "USD"):
        return True
    for key in ("pnl_unit", "money_unit", "unit", "scale",
                "money_scale", "pnl_scale"):
        value = rec.get(key)
        if value is not None and value != "" \
                and _vocab(value) & {
                    "cent", "cents", "jpy", "eur", "gbp",
                    "ngn", "micro", "mini"}:
            return True
        if key.endswith("scale") and value is not None \
                and value not in (1, 1.0):
            return True
    symbol = rec.get("symbol") or rec.get("instrument")
    if symbol is not None and symbol != "":
        squash = re.sub(r"[^A-Z0-9=]", "",
                        _canon(str(symbol)).upper()) \
            if isinstance(symbol, str) else ""
        if squash not in {"XAUUSD", "XAUUSDM", "GOLD",
                          "GC=F", "XAU"}:
            return True
    return False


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
    if type(src) is str and len(src) <= 128:
        return _source_class_cached(src)
    return _source_class_uncached(src)


@functools.lru_cache(maxsize=4096)
def _source_class_cached(src: str) -> str:
    return _source_class_uncached(src)


def _source_class_uncached(src: str) -> str:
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
    if canon in _ANALYTICAL_CANON:
        return "analytical"
    # Analytical synonyms (jrnl10b): "backtest"/"historical"/
    # "warmups" ordered beside the broker hid the isolation
    # breach behind "unknown".  Live synonyms still never
    # mint live.
    if _vocab(src) & _ANALYTICAL_VOCAB:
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
_ZERO_DRESS_RE = re.compile(r"([a-z])0+([0-9])")


def _integral_dress(value):
    """Exact integral identity in Decimal/Fraction/numpy dress
    (jrnl9b: a Decimal/numpy ticket orphaned its close as
    unattributed while the route reconciled clean).  Economics
    in such dress stay ungraded; identity is exact or absent."""
    if isinstance(value, bool):
        return None
    module = type(value).__module__
    if module in ("decimal", "fractions", "numpy"):
        # Huge dress (journal12a): int(Decimal("1e100000"))
        # materialized a 100k-digit int and wedged the fold.
        try:
            if module == "decimal" and (
                    not value.is_finite()
                    or value.adjusted() > 18):
                return None
            if module == "fractions" and (
                    value.numerator.bit_length() > 63
                    or value.denominator.bit_length() > 63):
                return None
        except Exception:  # noqa: BLE001 - evil dress
            return None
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
    if type(value) is str and value.isascii() \
            and value.isalnum():
        # perf20a: plain ASCII alnum identity — NFKC/format/
        # separator/canon folds are identity-or-lower here;
        # only the numeric and zero-dress rules below bite.
        if value.isdigit():
            return str(int(value)) if len(value) <= 19 \
                else value
        return _ZERO_DRESS_RE.sub(r"\1\2", value.lower())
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
        # Separator dress (jrnl10b): "a-1"/"a_1"/"a.1" is
        # alert a1 respelled — it orphaned the close and
        # minted a second sample.  Trailing-zero dress
        # ("a01") is the same identity too.
        text = re.sub(r"[-_./\\]+", "",
                      "".join(_canon(text).split()))
        text = re.sub(r"([a-z])0+([0-9])", r"\1\2", text)
        return text or None
    if isinstance(value, int) and not isinstance(value, bool):
        exact = int.__int__(value)
        # Huge-int identity (journal12a): str() past the
        # digit cap crashed the fold untyped.
        return str(exact) if abs(exact) <= 10 ** 18 else None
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
            and 0 < int.__int__(value) <= 10 ** 18:
        return int.__int__(value)
    if isinstance(value, float) and math.isfinite(value) \
            and float.__float__(value).is_integer() \
            and 0 < value <= 10 ** 18:
        return int(float.__float__(value))
    if type(value) is str and value.isascii() \
            and value.isdigit():
        if len(value) > 19:
            return None
        number = int(value)
        return number if number > 0 else None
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
        # Scientific/hex dress (jrnl10b): "9e0"/"0x9" is
        # ticket 9 respelled, never a second identity.
        sci = re.fullmatch(
            r"([0-9]{1,19})(?:\.0*)?[eE]\+?0+", text)
        if sci:
            number = int(sci.group(1))
            return number if number > 0 else None
        hexed = re.fullmatch(r"0[xX]([0-9a-fA-F]{1,16})", text)
        if hexed:
            number = int(hexed.group(1), 16)
            return number if 0 < number <= 10 ** 18 else None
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
    stored = str.__str__(value)
    if len(stored) <= 256:
        # Playbook/route labels repeat per record; pure.
        return _label_cached(stored, cap)
    return _label_uncached(stored, cap)


@functools.lru_cache(maxsize=4096)
def _label_cached(stored: str, cap: int) -> str:
    return _label_uncached(stored, cap)


def _label_uncached(stored: str, cap: int) -> str:
    text = "".join(ch if ch.isprintable() else " "
                   for ch in stored)
    joined = " ".join(text.split())
    # Registry names stand byte-identical (journal12a):
    # session_* routes redacted as session secrets.
    if joined in ALL_ROUTES:
        return joined[:cap]
    return _redact_label(joined)[:cap] or "?"


_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(api[ _-]?key|access[ _-]?token|bot[ _-]?token|"
    r"auth[ _-]?token|token|secret|password|passwd|cookie|"
    r"session(?:[ _-]?id)?|chat[ _-]?id|account[ _-]?id|"
    r"owner[ _-]?id|mirror[ _-]?id|dG9rZW4=|c2VjcmV0|"
    r"cGFzc3dvcmQ=)\s+\S+")


_SECRET_VOCAB = {
    "token", "secret", "password", "passwd", "apikey",
    "accesstoken", "bottoken", "authtoken", "auth", "bearer",
    "cookie", "session", "sessionid", "chatid", "accountid",
    "ownerid", "mirrorid", "credential", "privatekey",
    "authorization", "cvv", "cvc", "iban", "otp",
    "passcode", "passphrase", "mnemonic"}

# Plain-phrase secrets (journal12a) in labels/reasons; the
# <redacted> placeholder stands honest.
_PLAIN_SECRET_RE = re.compile(
    r"(?i)\b(?:recovery|seed|backup|restore|mnemonic)"
    r"(?:[ _-]?phrase|[ _-]?words)(?:[ _-]?tail)?"
    r"\s*(?:[:=]|is)\s*(?!<redacted>|\[redacted\])\S+"
    r"|\b(?:recovery|seed|backup|restore|mnemonic)"
    r"[ _-]phrase(?:[ _-]tail)?\s+"
    r"(?!<redacted>|\[redacted\])[a-z]+\s+[a-z]+"
    r"|\bpassphrase\b\s*(?:[:=]|is)\s*"
    r"(?!<redacted>|\[redacted\])\S+"
    r"|\bpasscode\b\s*(?:[:=]|is)?\s*"
    r"(?!<redacted>|\[redacted\])[A-Za-z0-9]*\d[A-Za-z0-9]*"
    r"|\b(?:cvv|cvc)\b\s*(?:[:=]|is)?\s*\d{3,4}\b"
    r"|\biban\b\s*(?:[:=]|is)?\s*[A-Za-z]{2}\d{2}"
    r"(?:[ ]?[A-Za-z0-9]{4}){2,}(?:[ ]?[A-Za-z0-9]{1,3})?\b"
    r"|\b[A-Z]{2}\d{2}(?: [A-Z0-9]{4}){3,}"
    r"(?: [A-Z0-9]{1,3})?\b"
    r"|\b(?:otp|one[ _-]?time(?:[ _-]?code)?)"
    r"(?:[ _-]?code)?\b\s*(?:[:=]|is)?\s*\d{4,8}\b")


_PCT_SEP_RE = re.compile(r"%(?:20|09|0a|0d)", re.IGNORECASE)
_PCT_EQ_RE = re.compile(r"%(?:3d|3a)", re.IGNORECASE)


@functools.lru_cache(maxsize=8192)
def _pair_squash(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "",
                  _canon(word).translate(_LEET))


def _redact_label(text: str) -> str:
    text = _PLAIN_SECRET_RE.sub("<redacted>", text)
    # Percent-encoded separator dress ("token%20X", jrnl9b)
    # is a space to every downstream decoder; scan it as one.
    if "%" in text:
        text = _PCT_SEP_RE.sub(" ", text)
        text = _PCT_EQ_RE.sub("=", text)
    text = _SECRET_SPACE_RE.sub(r"\1=<redacted>", _redact(text))
    # Plural/reversed/compound/em-dash dress (jrnl10b):
    # "tokens X" / "nekot X" / "token—X" / "api keys X"
    # rode labels verbatim.
    words = text.split(" ")
    out, i = [], 0
    while i < len(words):
        _parts = re.split(r"[—–/|]+", words[i])
        if len(_parts) > 1 and _parts[0] and _parts[1] \
                and _vocab(_parts[0].rstrip(":=_")) & \
                _SECRET_VOCAB:
            out.append(_parts[0] + "=<redacted>")
            i += 1
            continue
        vocab = _vocab(words[i].rstrip(":=_"))
        pair = ""
        if i + 1 < len(words):
            pair = _pair_squash(words[i]) + _pair_squash(
                words[i + 1])
            pair = pair.rstrip("s")
        hit = bool(vocab & _SECRET_VOCAB)
        if hit or pair in _SECRET_VOCAB:
            step = 2 if pair in _SECRET_VOCAB and not hit else 1
            out.extend(words[i:i + step])
            j = i + step
            if j < len(words) and words[j]:
                out.append("<redacted>")
                j += 1
            i = j
        else:
            out.append(words[i])
            i += 1
    return " ".join(out)


_PLAIN_SCALAR_SET = frozenset(
    (str, int, float, bool, type(None)))


def _plain_snapshot(value, depth=0):
    """Stored-items snapshot: a dict subclass whose get lies
    (stored open, get claims close +5R) folds as stored;
    str/int/float subclasses read as their stored value."""
    if isinstance(value, dict):
        if depth > 4:
            return {}
        # perf20a: exact str keys + exact scalar values are
        # already plain — a stored-items copy is the whole
        # snapshot (nested containers/subclasses take the
        # recursive path below, unchanged).
        if set(map(type, dict.keys(value))) <= {str} \
                and set(map(type, dict.values(value))) \
                <= _PLAIN_SCALAR_SET:
            return dict(dict.items(value))
        return {(str.__str__(k) if isinstance(k, str) else k):
                _plain_snapshot(v, depth + 1)
                for k, v in dict.items(value)}
    if isinstance(value, (list, tuple)):
        if depth > 4:
            return []
        # Stored members win (jrnl10b): a lying list subclass
        # whose __iter__ hid stored reconciliation gaps wore
        # reconciles=yes in render.
        stored = list.__getitem__(value, slice(None)) \
            if isinstance(value, list) else list(
                tuple.__getitem__(value, slice(None)))
        return [_plain_snapshot(v, depth + 1)
                for v in stored[:1000]]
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
_KNOWN_TYPE_CANONS = frozenset(
    _leet_canon(t) for t in _KNOWN_TYPES)
_TYPE_VOCAB = frozenset().union(*_TYPE_FAMILIES)


def _fingerprint(rec: dict):
    """Exact-record identity for identityless records: a
    byte-identical re-emit is a replay, not a second trade."""
    try:
        # perf21b: the sorted tuple itself is the identity
        # key — repr() of it only built a big string to
        # hash; tuple equality partitions identically.
        return tuple(sorted(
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
        if _record_dissent(rec):
            # Phrase/affix/container dissent beside booked
            # facts (journal12a): corrupt, never a clean
            # win/fill, never silently dropped.
            self._corrupt_records += 1
            return
        rtype = rec.get("type")
        if isinstance(rtype, str) and rtype not in _KNOWN_TYPES \
                and _leet_canon(rtype).strip().replace("-", "_") \
                .replace(" ", "_") in _KNOWN_TYPE_CANONS:
            # Respelled type ("Close") hid the loss entirely
            # behind reconciles=yes (jrnl7b).
            self._corrupt_records += 1
            return
        if rtype not in _KNOWN_TYPES and (
                _vocab(rtype) & _TYPE_VOCAB
                # Economics under an unknown/absent type is a
                # close claim in other dress, never a note
                # that hides its loss (jrnl10b).  Honest
                # non-lifecycle notes carry no economics.
                or any(rec.get(k) is not None for k in (
                    "r_net", "r_multiple", "pnl_money"))):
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
            if isinstance(outcome, str) and (
                    _leet_canon(outcome).strip()
                    .replace("-", "_").replace(" ", "_")
                    == _CANDIDATE_EMITTED_CANON
                    # Plural/reversed compound (jrnl10b):
                    # "candidates_emitted" hid the candidate
                    # and its isolation breach.
                    or {"candidate", "emitted"}
                    <= _vocab(outcome)):
                self._corrupt_records += 1
            return
        # Decision synonyms (jrnl10b): order_result=
        # "executed" beside an analytical source hid the
        # isolation breach — submitted counts exact results
        # only, so a synonym execution claim is corrupt.
        _dec = rec.get("decision")
        if isinstance(_dec, dict):
            for _field in ("result", "order_result"):
                _value = _dec.get(_field)
                if isinstance(_value, str) and _value not in (
                        "accepted", "ordered", "layered",
                        "refused", "ineligible", "no_order",
                        "unresolved", "shelf",
                        *_funnel.ORDERED_RESULTS) \
                        and _vocab(_value) & {
                            "executed", "submitted", "filled",
                            "placed", "accepted", "ordered"}:
                    self._corrupt_records += 1
                    return
        if rec.get("evaluation_source") is not None \
                and rec.get("source") is not None \
                and cls != source_class(
                    {"evaluation_source": rec.get("source")}):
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
        # Submitted counts what the journal says happened
        # (battery76 slice A): terminal_decision nullifies
        # result/order_result when dissent rides beside a
        # fill (execution_eligible=False + filled — the
        # analytical-isolation breach itself), so reading
        # submitted off the normalized block erased the
        # very order the ledger must count and flag.  The
        # raw exact order_result (synonym claims already
        # refused as corrupt above) is the submission fact;
        # bucket/accepted stay terminal-normalized.
        _raw_dec = rec.get("decision")
        ores = _raw_dec.get("order_result") \
            if isinstance(_raw_dec, dict) else None
        if type(ores) is str \
                and ores in _funnel.ORDERED_RESULTS:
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
        # Verdict synonyms (jrnl10b): verdict="stall" /
        # stall_flag=True beside the exact flags is a second
        # management claim the exact read never counted.
        _flags = {"stall", "validity_expired",
                  "structure_break", "preserve"}
        if any(isinstance(k, str) and k not in _flags
               and v is not None and (
                   _vocab(k) & {"stall", "stalled", "verdict",
                                "preserved"}
                   or {"structure", "break"} <= _vocab(k)
                   or {"validity", "expired"} <= _vocab(k))
               for k, v in rec.items()):
            self._corrupt_records += 1
            return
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
        # Synonym economics twins (jrnl10b): net_r/total_r/
        # net_pnl beside r_net=+2 is a second read of the
        # close; foreign-scale money is ungraded; a declared
        # loss beside a graded win contradicts itself.
        _syn_r, _syn_pnl = [], []
        for _key, _value in rec.items():
            if not isinstance(_key, str) or _value is None \
                    or _key in ("r_net", "r_multiple",
                                "pnl_money", "pnl", "profit"):
                continue
            _voc = _vocab(_key)
            if "r" in _voc and _voc & {
                    "net", "total", "multiple", "realized",
                    "closed", "final", "return"}:
                _syn_r.append(_key)
            elif _voc & {"pnl", "profit"}:
                _syn_pnl.append(_key)
        if _foreign_money(rec):
            self._corrupt_records += 1
            return None
        if r_value is None:
            if twins or pnl_keys or _syn_r or _syn_pnl:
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
        for key in _syn_r:
            twin = _exact(rec.get(key))
            if twin is None or abs(twin - r_float) > 0.011:
                self._corrupt_records += 1
                return None
        for key in _syn_pnl:
            pnl = _exact(rec.get(key))
            if pnl is None or (
                    abs(pnl) >= 0.005 and abs(r_float) >= 0.005
                    and (pnl > 0) != (r_float > 0)):
                self._corrupt_records += 1
                return None
        for key in ("outcome", "result", "status", "state"):
            declared = _vocab(rec.get(key))
            if abs(r_float) >= 0.005 and (
                    declared & _WIN_VOCAB and r_float < 0
                    or declared & _LOSS_VOCAB
                    and r_float > 0):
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
            # Reason is rendered (journal12a): a plain-phrase
            # secret in it leaked through closed_by_reason.
            key = _redact_label(str(reason))[:128]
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
    if isinstance(records, (str, bytes, dict, set, frozenset)) \
            or records is None \
            or not hasattr(records, "__iter__"):
        # A single record / unordered set is not an empty
        # journal (jrnl10b): corrupt named, totals partial —
        # set order would orphan closes from their opens.
        fold._corrupt_records += 1
        return fold.result()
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
        for _seen, rec in enumerate(records, 1):
            if _seen > 1_000_000:
                # Cap names its cut (jrnl10b): a late loss
                # past the cap is named truncation, never a
                # clean fold over the first million.
                fold._corrupt_records += 1
                break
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
    # Dissent in set/generator dress (jrnl10b): gaps carried
    # as a set or generator snapshot to nothing and wore
    # reconciles=yes — shape itself is named dissent.
    _shape_dissent = any(
        dict.get(ledger, _k) is not None
        and not isinstance(dict.get(ledger, _k),
                           (list, tuple))
        for _k in ("reconciliation_gaps",
                   "isolation_violations", "not_called"))
    # Stored items win: an evil ledger whose get claims
    # reconciles=True over stored gaps wore the green verdict.
    ledger = _plain_snapshot(ledger)
    if _shape_dissent:
        ledger["reconciliation_gaps"] = [
            *(ledger.get("reconciliation_gaps")
              if isinstance(ledger.get("reconciliation_gaps"),
                            list) else []),
            ("dissent carried in a non-list container — "
             "withheld, never reconciled")]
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
