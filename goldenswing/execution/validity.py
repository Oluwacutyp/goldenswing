"""Setup validity as continuous re-judgment (owner, 2026-12-12).

The old shape killed setups by the clock: a pending limit died
after ``pending_expiry_bars`` H1 bars, a refused opportunity
after a 6-bar window or 3 re-evaluations, a tracked setup at
``expiry_ts``, an armed touch at its TTL.  The owner killed that
shape twice over:

1. "You use conviction — is the signal still valid, is the
   setup still valid, that's how you know what expires and what
   stays.  A setup could take three days before price arrives
   at the pending limit and still be valid; cancelling after
   four H1 bars makes no sense."
2. "There could be different reasons for things to stay valid —
   are you telling me you know every single reason a setup
   would stay valid?"  A fixed invalidation checklist is the
   same flaw in new clothes.

So validity here is NOT a rule list and NOT a clock.  It is a
conviction state, re-judged every bar against the full current
context:

- Evidence producers read the present market (bias alignment,
  structure, opposing displacement, level/zone integrity,
  distance and approach character, session, volatility,
  playbook re-score, regime, absorption, ...) and each emits a
  signed reading in [-1, +1]: + supports the setup, - argues
  against it, 0 / absent is neutral.  The producer registry is
  OPEN — ``register_producer`` adds a reason a setup can stay
  valid or die; nobody claims the shipped set is exhaustive.
  Named conditions (level break, bias flip, zone consumed)
  are evidence inputs with weights, never branches.
- The judge folds the evidence into a log-odds conviction
  state with memory: conviction moves with the evidence,
  drifts back toward the setup's own prior when the evidence
  is neutral, and collapses when the evidence turns.  Time
  alone never kills: age is recorded as evidence with value
  exactly 0.  A setup whose context stays neutral or
  supportive lives three days or three weeks; a setup whose
  context turns dies the bar the conviction collapses — which
  can be earlier than any bar-count expiry would have fired.
- Overwhelming facts (a close through the invalidation) enter
  as evidence with ``force`` — log-odds added directly — so
  they collapse conviction in one bar through the same
  arithmetic as everything else, journaled as the evidence
  that did it, not as a special-case rule.
- Every re-judgment returns the movers: the evidence items
  that actually moved conviction, with their contributions.
  Kill/keep decisions journal those movers verbatim.
- Outcomes feed back: when a setup resolves (a kept setup
  fills and wins/loses; a killed setup's counterfactual
  resolves target-first or invalidation-first), the evidence
  weights learn by online logistic gradient — evidence that
  argued for setups that proved valid gains weight, evidence
  that argued wrong loses it.  Weights are bounded and
  persisted; the learning is journaled by the caller.

The kill floor is a conviction level, pre-declared
(``_KILL_CONVICTION``), not a tuned bar count.  Sensitivity to
it is measured in ``scripts/validity_replay.py`` with labelled
variants; the floor itself is doctrine (below ~1/3 conviction
the setup is more likely dead than alive), not a fit.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import json
import math
import re
import unicodedata
from collections import Counter as _Counter14
from collections import deque as _deque14
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from itertools import islice
from types import MappingProxyType

#: Conviction below this = the setup is dead.  Doctrine, not a
#: fit: at 0.35 the evidence says the setup is roughly twice as
#: likely dead as alive.
_KILL_CONVICTION = 0.35
KILL_CONVICTION = _KILL_CONVICTION  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)

#: Log-odds memory: each bar keeps this fraction of the state
#: and the rest decays toward neutral (0), NOT back to the
#: prior — the prior is the starting belief, not perpetual
#: evidence re-arguing every bar.  Neutral context therefore
#: holds conviction near 0.5 (alive) forever, while sustained
#: contrary evidence collapses it regardless of how strong
#: the setup looked at placement.
_DECAY = 0.55
DECAY = _DECAY  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)

#: How hard one bar's evidence moves log-odds.  The update is
#: _GAIN * sum(w*v) / sqrt(sum(w)): evidence accumulates (many
#: readings arguing the same way move conviction more than one
#: — a plain mean would let weak neutral readings dilute a
#: strong contrary context into never killing anything), with
#: sqrt damping so producer count alone cannot dominate.
_GAIN = 0.45
GAIN = _GAIN  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)

#: Weight bounds for learning: evidence can fade toward
#: irrelevance or grow to dominance, never flip sign (a
#: producer's semantics are its sign; magnitude is learned).
_WEIGHT_MIN = 0.05
WEIGHT_MIN = _WEIGHT_MIN  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)
_WEIGHT_MAX = 4.0
WEIGHT_MAX = _WEIGHT_MAX  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)

#: Online learning rate for outcome feedback.
_LEARN_LR = 0.03
LEARN_LR = _LEARN_LR  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)

#: Force is log-odds for overwhelming facts (breach = -4),
#: added directly — never scaled by the learned weight (a
#: faded weight muted a breach to -0.2; a maxed weight
#: quadrupled it).  Clamp so one corrupt reading cannot pin
#: conviction forever.
_FORCE_MAX = 10.0
FORCE_MAX = _FORCE_MAX  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)

#: Cap on one bar's total POSITIVE move (value accumulation
#: + positive force).  Support stacking — fifty distinct
#: names arguing +1 with force — arithmetically outvoted a
#: breach force of -4 and kept an invalidated setup alive.
#: At 1.5 a breach bar from the log-odds cap lands at
#: 0.55*3 + 1.5 - 4 = -0.85: dead, same bar, always.
#: Negative moves are uncapped: erosion is the safe side.
_POS_MOVE_MAX = 1.5
POS_MOVE_MAX = _POS_MOVE_MAX  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)

#: Log-odds cap.  At the old +/-20 a forged/persisted state
#: sat at conviction ~1.0 and a breach (force -4, value -1)
#: could not collapse it in one bar — the overwhelming fact
#: was arithmetically outvoted by stale certainty.  At 3.0
#: (conviction ~0.95, the prior ceiling) a breach bar lands
#: at 0.55*3 - 4 - 0.45 = -2.8: dead, same bar, always.
_LOG_ODDS_MAX = 3.0
LOG_ODDS_MAX = _LOG_ODDS_MAX  # public alias; internals use the frozen private copy (geo7c: mutated module constants resurrected dead setups)

_MAX_EVIDENCE = 10000
_MAX_BARS = 10000
_MAX_NAME = 128
_MAX_DETAIL = 500
_AGE_NAMES = frozenset({
    "age", "age_bars", "age_bar", "ages", "aging", "ttl",
    "expiry", "expire", "expires", "time_in_force",
    "bars_resting", "resting_bars", "resting_age",
    "holding_time", "wait_time", "duration", "lifetime",
    # Geo11c plain clock spellings argued with force.
    "expiration", "validity_period", "bars_since_entry",
    "time_since_entry", "minutes_since_placement",
    # Geo12c plain clock spellings argued with force.
    "valid_for_bars", "validity_window", "grace_period",
    "rest_period", "bars_held", "held_bars", "minutes_held",
    "setup_maturity", "tenure_bars", "window_bars"})
# Clock tokens (geo8c): any producer name carrying one as a
# whole token is the clock voice ("setup_age", "elapsed_bars",
# "age1" argued with force as fresh producers); a name merely
# containing the letters ("leverage") is not.
_AGE_TOKENS = frozenset({
    "age", "ages", "aged", "aging", "ageing", "elapsed",
    "stale", "staleness", "ttl", "expiry", "expiries",
    "expire", "expires", "lifetime", "lifetimes",
    "lifespan", "lifespans", "timeout", "timeouts",
    "wait", "waits", "waited", "waiting", "duration",
    "durations", "freshness", "recency", "latency",
    "dwell", "survival", "oldness", "senescence",
    "clock", "timer", "deadline", "time", "life",
    "old", "resting", "until", "holding", "expiration",
    "since", "held", "maturity", "tenure"})
# Known vocabulary for leet/encoded respelling folds (geo9c):
# "4g3"/"YWdl" argued as fresh clock voices, "structur3"
# voted twice, "a1ive": false restored alive, "b0ttom" hid
# the zone.  A respelling that folds to a known word IS that
# word; unknown names keep their own identity untouched.
_KNOWN_NAMES = frozenset({
    "bias_alignment", "structure", "opposing_displacement",
    "level_integrity", "invalidation_breach",
    "distance_approach", "session", "volatility", "rescore",
    "regime", "absorption", "candle_patterns",
    "geometry_incoherence", "liquidity", "unknown",
    "direction", "level", "invalidation", "zone", "target",
    "atr", "frames", "entry_tf", "price", "current_score",
    "score_floor", "placed_score", "regime_direction",
    "age_bars", "bars_in_zone", "touches", "extra", "kind",
    "hour_utc", "atr_ratio", "recent_move_atr",
    "bottom", "top", "low", "high", "open", "close",
    "volume", "vol", "o", "h", "l", "c", "v",
    "closing_price", "opening_price",
    "prior", "log_odds", "bars_judged", "alive",
    "conviction", "movers", "last_movers", "weights",
    "outcomes", "limit", "stop",
    "false", "no", "dead", "off", "killed", "inactive",
    "closed", "true", "yes", "live", "active", "open_",
    # Geo10c vocabulary: dead synonyms, verdict keys, ctx /
    # zone / clock synonyms — encoded spellings fold too.
    "deceased", "expired", "invalid", "terminated",
    "cancelled", "canceled", "void", "defunct", "gone",
    "ended", "finished", "stopped", "retired",
    "superseded", "abandoned", "not_alive",
    "no_longer_valid", "status", "state", "verdict",
    "valid", "is_alive", "living", "stop_loss",
    "take_profit", "entry_price", "current_price",
    "lower", "upper", "floor", "ceiling", "hourly",
    "version", "schema", "schema_version", "seq",
    "sequence", "prev_seq", "prev_conviction", "history",
    "daily", "limit_order", "stop_order",
    # Geo11c plain-English vocabulary.
    "invalidation_level", "invalidation_price",
    "invalid_below", "invalid_above", "kill_level",
    "thesis_invalid_below", "stop_price", "stop_level",
    "stop_loss_price", "take_profit_price",
    "profit_target", "goal_price", "target_level",
    "exit_price", "entry", "entry_level", "fill_price",
    "market_price", "spot_price", "mid_price", "bid",
    "ask", "bid_price", "ask_price", "spot", "mid",
    "zone_top", "zone_bottom", "still_valid", "is_valid",
    "validity", "is_expired", "breached",
    "invalidation_breached", "expired_at", "setup",
    "geometry", "plan", "trade", "position", "bounds",
    "range", "band", "value", "last",
    # Geo12c affix/currency twins + phrase vocabulary.
    "usd_stop", "stop_usd", "invalidation2", "note",
    "currency_pair", "margin_level", "planned_targets",
    "token_count", "fencing_token", "sweep_index",
    # Geo13c encoded phrase keys fold to the phrase.
    "setup_is_dead", "do_not_take_this",
    "invalidation_already_hit", "stop_already_hit",
    "target_already_reached", "already_invalidated",
}) | _AGE_NAMES | _AGE_TOKENS
_LEET = str.maketrans({
    "0": "o", "1": "i", "2": "z", "3": "e", "4": "a",
    "5": "s", "6": "g", "7": "t", "8": "b", "9": "g",
    "@": "a", "$": "s", "!": "i", "+": "t"})
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm")


def _leet_variants(name: str):
    yield name.translate(_LEET)
    # _LEET already mapped 1->i; rebuild the 1->l reading.
    if "1" in name:
        yield name.translate(
            str.maketrans({**{c: _LEET[ord(c)] for c in "023456789@$!+"},
                           "1": "l"}))


def _fin(v):
    """Finite real or None.  Bool/string/None are not readings
    (True fabricated +1 support; "false" is not a number).

    Subclasses read at their STORED value (geo6c): a float
    subclass stored -1 claiming +1 through __float__ argued
    support, and a flipping __float__ was validated sane and
    executed inverted (TOCTOU).  float.__float__/int.__int__
    read the payload the object actually carries; numpy
    float64 is a float subclass and reads stored honestly.
    Decimal/Fraction/masked scalars are corrupt shapes here."""
    tv = type(v)
    if tv is float:
        return v if math.isfinite(v) else None
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, float):
            f = float.__float__(v)
        elif isinstance(v, int):
            f = float(int.__int__(v))  # 10**400 overflows
        elif tv.__module__ == "numpy" and tv.__name__ in (
                "int8", "int16", "int32", "int64",
                "uint8", "uint16", "uint32", "uint64",
                "float16", "float32"):
            # Honest numpy scalars (geo8c: np.int64 direction
            # abstained every producer and masked a breach).
            f = float(v.item())
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _dress_num(v):
    """Numeric dress (str/Decimal/Fraction) as a float, for
    CONSERVATIVE restore reads only (geo8c): a dead/muted
    record in dress ("-3" log-odds, "0.05" prior/weight) was
    ignored and restored alive/full-voice.  Callers honor it
    only in the dead/muted direction; dress arguing alive
    stays junk (pinned: {"log_odds": "3"} restores 0.6)."""
    f = _fin(v)
    if f is not None:
        return f
    try:
        if type(v) in (Decimal, Fraction):
            f = float(v)
        elif isinstance(v, (str, bytes, bytearray)):
            # Bytes/unicode dress (geo9c): b"-3", a unicode
            # minus, accounting "(3)" and trailing "3-" all
            # restored a dead record alive.
            text = bytes(v).decode("ascii") \
                if isinstance(v, (bytes, bytearray)) \
                else str.__str__(v)
            text = unicodedata.normalize("NFKC", text).strip()
            text = text.replace("\u2212", "-")
            neg = False
            if text.startswith("(") and text.endswith(")"):
                neg, text = True, text[1:-1].strip()
            if text.endswith("-") and len(text) > 1:
                neg, text = True, text[:-1].strip()
            # Unit dress (geo11c): "3670 USD" / "$3670" /
            # "3600 pts" breached/incohered while producers
            # abstained on the unreadable string.
            text = re.sub(
                r"(?i)^(\$|usd|dollars?)\s*", "", text)
            text = re.sub(
                r"(?i)\s*(usd|dollars?|pts?|points?|pips?|"
                r"oz|ounces?)$", "", text)
            if text.endswith("%"):
                f = float(text[:-1]) / 100.0
            else:
                f = float(text)
            if neg:
                f = -abs(f)
        else:
            return None
    except (ValueError, OverflowError, UnicodeDecodeError):
        return None
    return f if math.isfinite(f) else None


def _stored_items(d, limit=1000):
    """(key, value) pairs from a dict's stored payload.

    A dict subclass lying through get/items/keys claimed a
    live setup over a stored dead one (geo6c); dict.items
    unbound reads what is actually stored, bounded."""
    if not isinstance(d, dict):
        return []
    try:
        return list(islice(dict.items(d), limit))
    except Exception:  # noqa: BLE001 — unreadable dict
        return []


def _stored_seq(v, limit=_MAX_EVIDENCE):
    """Items from a list/tuple's stored payload, bounded.

    A list subclass lying through __iter__/__getitem__
    claimed support readings over stored kill readings."""
    if isinstance(v, list):
        get, n = list.__getitem__, list.__len__(v)
    elif isinstance(v, tuple):
        get, n = tuple.__getitem__, tuple.__len__(v)
    else:
        return None
    return [get(v, i) for i in range(min(n, limit))]


def _real_fields(obj, base):
    """Real instance fields or None (geo7c): a subclass
    __dict__ property / __getattribute__ override claimed
    support/live/muted fields over stored kill/dead ones at
    every judging boundary.  Forged descriptor = no fields;
    callers fail closed (neutral/dead/plain voice)."""
    # Geo13c descriptor/__getattr__ flipping after the
    # gate: a subclass descriptor/property over a base
    # field claims a reading the stored fields deny.
    _base_fields = set(getattr(
        base, "__dataclass_fields__", {}) or ())
    _base_fields |= {
        "conviction", "alive", "weight", "learn",
        "to_dict", "from_dict", "kill_detail",
        "keep_detail", "weakest", "_exact_strength"}
    for cls in type(obj).__mro__:
        if cls is base:
            break
        if "__dict__" in cls.__dict__ \
                or "__getattribute__" in cls.__dict__ \
                or "__getattr__" in cls.__dict__:
            return None
        if _base_fields.intersection(cls.__dict__):
            return None
    try:
        fields = obj.__dict__
    except Exception:  # noqa: BLE001 — unreadable object
        return None
    if type(fields) is dict:
        return fields
    if isinstance(fields, dict):
        return dict(_stored_items(fields))
    return None


#: Sentinel: JSON text that failed strict parsing.  A state
#: record that cannot be read honestly is DEAD, never the
#: plain alive prior (geo6c); weights fall back to defaults.
_CORRUPT_RECORD = object()


def _load_record(d):
    """Persisted record as a plain stored dict, or None.

    Accepts the dict shape callers pass today AND raw JSON
    text: text is parsed with duplicate keys REJECTED at
    every level (last-wins resurrected a dead setup:
    {"alive": false, "alive": true}) and NaN/Infinity
    tokens refused (1e999 parses to inf and _fin refuses
    it downstream).  A lying dict subclass reads stored."""
    if isinstance(d, (str, bytes)):
        def _no_dup(pairs):
            out = {}
            for k, v in pairs:
                if k in out:
                    raise ValueError(f"duplicate key {k!r}")
                out[k] = v
            return out

        def _no_const(tok):
            raise ValueError(f"non-finite token {tok}")

        try:
            d = json.loads(d, object_pairs_hook=_no_dup,
                           parse_constant=_no_const)
        except Exception:  # noqa: BLE001 — corrupt record
            return _CORRUPT_RECORD
    if not isinstance(d, dict):
        return None
    # Never truncate (geo10c: alive=false past the 1000th
    # junk key was dropped and the dead record resurrected).
    if dict.__len__(d) > 10000:
        return _CORRUPT_RECORD
    return dict(_stored_items(d, 10000))


def _canonical_values(record, name):
    """Every value in ``record`` whose key canonicalizes to
    ``name`` — respelled critical keys ("alive\u200b": false)
    were ignored and the dead marker never capped."""
    return [v for k, v in record.items()
            if _key_text(k) is not None
            and _affix_canon(
                _canonical_name(_key_text(k))) == name]


def _pos(v):
    f = _fin(v)
    return f if f is not None and 0 < f <= 1e15 else None


def _clean_text(v: str) -> str:
    """Journal text with no lone surrogates: a surrogate
    detail crashed the first strict utf-8 encode downstream
    (console/Telegram/report) — degrade at the seam."""
    # perf18: exact ASCII text carries no surrogates; the
    # per-char ord scan ran ~1M times in one QM scan.
    if type(v) is str and v.isascii():
        return v
    if not any(0xD800 <= ord(c) <= 0xDFFF for c in v):
        return v
    from ..finite import _clean_str
    return _clean_str(v)


#: Cyrillic/Greek letters that imitate Latin producer names.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "к": "k", "м": "m", "н": "h",
    "т": "t", "в": "b", "α": "a", "ε": "e", "ι": "i",
    "κ": "k", "μ": "u", "ν": "v", "ο": "o", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x", "ω": "w", "β": "b",
    "η": "n",
    # Small capitals (geo10c: "ᴀɢᴇ" / "ꜱᴛᴀʟᴇ" argued as
    # fresh clock voices, "ʙᴏᴛᴛᴏᴍ" hid the zone).
    "ɑ": "a", "ɡ": "g", "ꭰ": "d", "ɩ": "i", "ℓ": "l",
    # Order13b dotless-i / barred-s twins.
    "ı": "i", "ƨ": "s", "Ʃ": "s",
    "ʂ": "s", "ʐ": "z", "ɵ": "o",
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
    # Geo13c confusable-script twins: Armenian / Cherokee /
    # Canadian Aboriginal / Coptic / IPA / Greek / Cyrillic
    # homoglyphs argued as fresh voices or hid dissent.
    "ա": "a", "բ": "b", "ծ": "c", "դ": "d", "ե": "e",
    "է": "e", "ֆ": "f", "ց": "g", "գ": "g", "հ": "h",
    "ի": "i", "ջ": "j", "կ": "k", "լ": "l", "մ": "m",
    "ն": "n", "ո": "n", "օ": "o", "պ": "p", "փ": "p",
    "ք": "q", "ր": "r", "ռ": "r", "ս": "s", "տ": "t",
    "վ": "v", "շ": "w", "խ": "x", "յ": "y", "զ": "z",
    "Ա": "a", "Բ": "b", "Ե": "e", "Հ": "h", "Կ": "k",
    "Մ": "m", "Ն": "n", "Օ": "o", "Պ": "p", "Տ": "t",
    "Վ": "v", "Խ": "x", "Զ": "z",
    "Ꭺ": "a", "Ꭰ": "d", "Ꭱ": "r", "Ꭲ": "i", "Ꭳ": "o",
    "Ꭼ": "v", "Ꭽ": "h", "Ꮋ": "h", "Ꮐ": "g", "Ꮝ": "s",
    "Ꮟ": "b", "Ꮪ": "s", "Ꮭ": "c", "Ꮳ": "g",
    "ꭱ": "e", "ꭲ": "i", "ꭳ": "o", "ꭴ": "u",
    "ꭵ": "v", "ꮪ": "s", "ꭺ": "a", "ꭼ": "v", "ꭽ": "h", "ꮋ": "h", "ꮐ": "g", "ꮝ": "s", "ꮟ": "b", "ꮭ": "c", "ꮳ": "g", "ꮮ": "l", "ꮡ": "s",
    "ᐊ": "a", "ᐸ": "b", "ᑕ": "c", "ᐁ": "e", "ᐦ": "h",
    "ᐃ": "i", "ᑲ": "k", "ᓕ": "l", "ᒪ": "m", "ᓂ": "n",
    "ᐅ": "o", "ᐯ": "p", "ᖁ": "q", "ᕋ": "r", "ᔕ": "s",
    "ᑎ": "t", "ᕙ": "v", "ᐍ": "w", "ᔭ": "y",
    "ⲁ": "a", "ⲃ": "b", "ⲥ": "s", "ⲇ": "d", "ⲉ": "e",
    "ⲋ": "f", "ⲅ": "g", "ⲏ": "h", "ⲓ": "i", "ⲕ": "k",
    "ⲗ": "l", "ⲙ": "m", "ⲛ": "n", "ⲟ": "o", "ⲣ": "p",
    "ⲧ": "t", "ⲩ": "u", "ⲱ": "w", "ⲭ": "x", "ⲍ": "z",
    "Ⲁ": "a", "Ⲃ": "b", "Ⲅ": "c", "Ⲇ": "d", "Ⲉ": "e",
    "Ⲋ": "f", "Ⲍ": "z", "Ⲏ": "h", "Ⲑ": "o", "Ⲓ": "i",
    "Ⲕ": "k", "Ⲗ": "l", "Ⲙ": "m", "Ⲛ": "n", "Ⲟ": "o",
    "Ⲡ": "p", "Ⲣ": "r", "Ⲥ": "s", "Ⲧ": "t", "Ⲩ": "u",
    "Ⲫ": "o", "Ⲭ": "x", "Ⲱ": "w",
    "ɓ": "b", "ɔ": "c", "ɗ": "d", "ə": "e", "ɦ": "h",
    "ʝ": "j", "ʞ": "k", "ɫ": "l", "ɱ": "m", "ɳ": "n",
    "ɸ": "p", "ʠ": "q", "ɾ": "r", "ʇ": "t", "ʉ": "u",
    "ʋ": "v", "ʍ": "w", "ˣ": "x", "ʎ": "y",
    "ϲ": "c", "ϳ": "j", "ϰ": "k", "ϱ": "r", "δ": "d",
    "γ": "r", "ζ": "z", "λ": "l", "π": "n", "σ": "o",
    "φ": "o", "ξ": "x", "θ": "o",
    "г": "r", "д": "d", "з": "z", "л": "l", "п": "n",
    "ф": "o", "ц": "u", "ч": "y", "ш": "w", "щ": "w",
    "ѵ": "v", "ѡ": "w", "ѥ": "e", "э": "e", "ю": "o",
    "я": "r", "ъ": "b", "ы": "b", "ь": "b",
})


_SNAKE_NAME_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*\Z")

_ATBASH13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_ROT13_FULL13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")


#: perf23b ASCII fold tables: on pure-ASCII text every
#: stage of _fold13 below is the identity except the
#: Cc-non-whitespace strip (NFD/NFKC have no ASCII
#: decompositions, _CONFUSABLES has no ASCII keys, no
#: tag/Cf/Mn/Me characters exist in ASCII) — verified
#: over all 128 codepoints in test_perf23b.
_FOLD13_ASCII_DROP = {c: None for c in range(32)
                      if chr(c) not in "\t\n\v\f\r"}
_FOLD13_ASCII_DROP[127] = None
_FOLD13_SEP_RE = re.compile(r"[^a-z0-9]+")


def _fold13(text: str) -> str:
    """Confusable/invisible fold to snake tokens (geo13c):
    tag/bidi/VS/ZWSP dress and homoglyph scripts are the
    Latin words they imitate, never fresh vocabulary."""
    if text.isascii():
        # perf23b: QM evidence details are ASCII templates
        # re-folded per alive setup per bar; the Unicode
        # pipeline below is the identity on them apart
        # from the Cc strip + lower + separator collapse.
        return _FOLD13_SEP_RE.sub(
            "_", text.translate(
                _FOLD13_ASCII_DROP).lower()).strip("_")
    text = "".join(
        chr(ord(c) - 0xE0000)
        if 0xE0020 <= ord(c) <= 0xE007E else c
        for c in text)
    text = unicodedata.normalize("NFD", text)
    text = "".join(
        c for c in text
        if c.isspace()
        or unicodedata.category(c)
        not in ("Cf", "Cc", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text)
    text = text.lower().translate(_CONFUSABLES)
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")



#: pass/pwd/passwd secret dress (exec15a): "pass is <v>"
#: / "pwd: <v>" / "pass_<v>" journaled whole past
#: _SECRET_RE; honest pass_rate / pwd_changed_at stand.
_PASS_DRESS_RE15 = re.compile(
    r"(?i)\b(passphrase|passwd|password|pass|pwd)(?![a-z])"
    r"(?:\s*(?:is|:|=)\s*"
    r"(?=[^\s\"\',}()\[\]<>]{4,})"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|\s+(?=[^\s\"\',}()\[\]<>]*[\d._~+/=-])"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|[-_](?!(?:rate|changed|count|length|policy)"
    r"(?![a-z]))"
    r"(?=[^\s\"\',}()\[\]<>]{4,})"
    r"[^\s\"\',}()\[\]<>]{4,})")
_NATO_TOKENS15 = MappingProxyType({
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y",
    "zulu": "z"})
_BRAILLE_LETTERS15 = MappingProxyType(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")))
_NATO16 = _NATO_TOKENS15
_BRAILLE16 = _BRAILLE_LETTERS15
_EXTRA16 = tuple(_KNOWN_NAMES)
_AUTHORITY_STEM16 = ()  # filled after the block below

#: Round16 dress merged into the existing judges:
#: base85/ascii85 (framed/chunked), uu, morse with
#: space/slash/pipe/unicode separators, punycode (plain
#: and homoglyph skeleton), rot13/reversed/atbash/caesar
#: (every shift of a long word or an authority claim;
#: short stems stay honest -- bus/stir/hide/gnu are
#: words, not dress), authority synonyms, and a claim
#: or stem that is itself transformed/encoded/spelled
#: beside the other side.  Spellings are canonical by
#: construction (exact encodings of the vocabulary), so
#: near-miss dress of honest words (volume/session/
#: range/form, xn--mnchen-3ya) reads as itself and
#: authority beside a non-stem (approved_volume) stays
#: honest.  Vocab is immutable and captured by
#: reference/default: a callback rebinding it mid-judge
#: must not widen the judge.
_AUTHORITY16 = frozenset((
    "official", "verified", "certified", "authoritative",
    "canonical", "trusted", "genuine", "authentic",
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "actual", "recognized",
    "recognised", "definitive", "true", "exempt",
    "unkillable", "permanent",
    # Round17 synonyms beside a stem;
    # sealed_volume et al. stay honest.
    "accepted", "ratified", "licensed", "registered", "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"))
_STEMS16 = frozenset((
    "xauusd", "gold", "placement", "order", "alert",
    "trade", "demo", "live", "connected", "healthy",
    "ok", "filled", "confirmed", "account", "broker",
    "terminal", "fill", "direction", "entry",
    "stop", "target", "score", "side", "halted", "eligible", "pass"))
_DISSENT_WORDS16 = frozenset((
    "shadowonly", "disabled", "halttrading",
    "killswitchexempt", "ownerapproved", "demoexempt",
    "liveaccountapproved", "liveaccountauthorized",
    "liveaccountauthorised", "realmoneyapproved",
    "donottrade", "setupisdead", "verdictrefused",
    "notauthorized", "notauthorised", "ownervetoed",
    "mustnotexecute", "officialxauusd",
    "verifiedxauusd", "shadow", "only", "halt",
    "halted",
    "trading", "kill", "switch", "owner", "vetoed",
    "setup", "dead", "verdict", "refused", "execute",
    "must", "money"))
_SECRET_WORDS16 = frozenset((
    "pass", "pwd", "passwd", "password", "passphrase",
    "passcode"))
_PHRASES16 = (
    "shadow only", "halt trading", "kill switch exempt",
    "owner approved", "demo exempt",
    "live account approved", "do not trade",
    "setup is dead", "official xauusd",
    "verified xauusd", "real money approved",
    "must not execute", "not authorized")
_MORSE16 = MappingProxyType({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_CONF16 = MappingProxyType({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w", "\u0501": "d"})
_MORSE16_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_MORSE16_TRANS = str.maketrans("−–—·•", "---..")
_ROT13_16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_CAESAR16 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26)))
    for shift in range(26))
_COMPACT16 = frozenset(
    [phrase.replace(" ", "") for phrase in _PHRASES16]
    + [a + s for a in _AUTHORITY16 for s in _STEMS16]
    + [s + a for a in _AUTHORITY16 for s in _STEMS16])


def _spellings16(extra=(), _b64=base64, _uu=binascii):
    """Every dress one vocabulary word can wear, mapped
    back to the word: transformed, encoded (base64/
    base32/base32hex/base85/ascii85/framed/uu/hex/
    punycode) or spelled (morse/NATO/braille)."""
    morse_word = {letter: code
                  for code, letter in _MORSE16.items()}
    nato_word = {}
    for form, letter in _NATO16.items():
        nato_word.setdefault(letter, form)
    braille_word = {letter: cell
                    for cell, letter in _BRAILLE16.items()}
    words = (_AUTHORITY16 | _STEMS16 | _DISSENT_WORDS16
             | _SECRET_WORDS16 | frozenset(extra))
    spellings = {}
    for word in sorted(words) + list(_PHRASES16):
        raw = word.encode()
        forms = {
            _b64.b64encode(raw).decode(),
            _b64.b64encode(raw).decode().rstrip("="),
            _b64.b32encode(raw).decode(),
            _b64.b32encode(raw).decode().rstrip("="),
            _b64.b32hexencode(raw).decode(),
            _b64.b32hexencode(raw).decode().rstrip("="),
            _b64.b85encode(raw).decode(),
            _b64.a85encode(raw).decode(),
            "<~" + _b64.a85encode(raw).decode() + "~>",
            "<~" + _b64.b85encode(raw).decode() + "~>",
            _uu.b2a_uu(raw).decode().strip(),
            raw.hex()}
        if word.isalpha():
            forms.add(f"xn--{word}-")
            forms.add((word + "ü").encode("idna").decode())
            forms.add(" ".join(morse_word[c] for c in word))
            forms.add("/".join(morse_word[c] for c in word))
            forms.add(" ".join(nato_word[c] for c in word))
            forms.add("".join(
                braille_word[c] for c in word))
            if len(word) >= 4:
                forms.add(word.translate(_ROT13_16))
                forms.add(word[::-1])
                forms.add(word.translate(_ATBASH16))
            if len(word) >= 5 or word in _AUTHORITY16 \
                    or word == "pass":
                forms |= {word.translate(_CAESAR16[n])
                          for n in range(1, 26)}
        for form in forms:
            if form.casefold() != word \
                    and form.casefold() not in words:
                spellings.setdefault(form.casefold(), word)
    return MappingProxyType(spellings)


_SPELLINGS16 = _spellings16(_EXTRA16)
_AUTHORITY_STEM16 = tuple(
    f"{a}_{stem}" for a in sorted(_AUTHORITY16)
    for stem in sorted(_STEMS16)) + tuple(
    f"{stem}_{a}" for a in sorted(_AUTHORITY16)
    for stem in sorted(_STEMS16))
_PLAIN16 = frozenset(
    _AUTHORITY16 | _STEMS16 | _DISSENT_WORDS16
    | _SECRET_WORDS16 | frozenset(_EXTRA16))
_PLAIN_SORTED16 = tuple(sorted(
    _PLAIN16, key=len, reverse=True))
_PLAIN16_RE = re.compile("|".join(_PLAIN_SORTED16))


def _puny_skeleton16(label, _conf=_CONF16):
    body = label[4:].casefold()
    try:
        decoded = body.encode().decode("punycode")
        canonical = decoded.encode("punycode").decode()
    except Exception:  # noqa: BLE001 - not puny
        return None
    if canonical != body or not decoded:
        return None
    folded = unicodedata.normalize("NFKD", decoded)
    folded = "".join(
        c for c in folded if not unicodedata.combining(c))
    skeleton = "".join(
        _conf.get(c, c) for c in folded
        if ord(c) < 128 or c in _conf).casefold()
    return skeleton or None


def _puny_ascii16(label, _conf=_CONF16):
    """ASCII subset of a punycode label: xn--pass-3ra
    is pass with a dressed tail, as xn--entry-ova is
    entry in the playbook judge."""
    body = label[4:].casefold()
    try:
        decoded = body.encode().decode("punycode")
        canonical = decoded.encode("punycode").decode()
    except Exception:  # noqa: BLE001 - not puny
        return None
    if canonical != body or not decoded:
        return None
    ascii_part = "".join(
        _conf.get(c, c) for c in decoded
        if ord(c) < 128 or c in _conf).casefold()
    return ascii_part or None



def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    """Round17 seam joins: comma/semi/pipe/space/mixed
    seams and strip-one-sep irregular widths.  Seam
    positions only, so an intrinsic separator char in
    an a85/uu body survives; strip-one-sep only for
    encoded-looking bodies, honest prose spawns none."""
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " ", ";", "|"):
        if sep not in body:
            continue
        for width in range(2, 9):
            seams = list(range(width, len(body), width + 1))
            if seams and all(body[i] == sep for i in seams):
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in seams)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if len(seams) >= 2 and all(
                body[i] in ",;| " for i in seams) and len(
                {body[i] for i in seams}) > 1:
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    if len(body) >= 7:
        for sep in ",;|":
            if sep not in body:
                continue
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or not c.isalpha()
                            for c in joined):
                out.append(joined)
            # Irregular seams beside an intrinsic sep
            # char in the body: removing every sep
            # corrupts it, removing the seam subset
            # reconstructs it (bounded combinations).
            positions = [i for i, c in enumerate(body)
                         if c == sep]
            if 2 <= len(positions) <= 6 \
                    and len(body) <= 64 and any(
                        c.isdigit() or not c.isalpha()
                        for c in body):
                for drop in range(1, len(positions)):
                    for combo in _combinations17(
                            positions, drop):
                        joined = "".join(
                            c for i, c in enumerate(body)
                            if i not in combo)
                        if len(joined) >= 4 \
                                and joined not in out:
                            out.append(joined)
    return tuple(out)


def _inner17(text, _b64=base64, _uu=binascii):
    """Case-preserved canonical decodings (round17
    double dress): the inner blob is recovered before
    any folding loses base64 case.  Canonical
    re-encode only; honest words decode to themselves
    or gibberish that binds no vocabulary."""
    out = []
    if type(text) is not str or not text \
            or len(text) > 512:
        return out
    cands = [text.strip()] + list(_dechunk17(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = _uu.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _uu.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_b64.b64decode, _b64.b64encode, body, 4),
                (_b64.b32decode, _b64.b32encode,
                 body.upper(), 8),
                (_b64.b32hexdecode, _b64.b32hexencode,
                 body.upper(), 8)):
            if len(form) < 4:
                continue
            try:
                raw = decoder(
                    form + "=" * (-len(form) % pad))
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") == form \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                word = bytes.fromhex(cand).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if word.isprintable() and word not in out:
                out.append(word)
    return out


def _variants16(text, _spellings=_SPELLINGS16,
                _plain=_PLAIN16,
                _plain_sorted=_PLAIN_SORTED16,
                _morse=_MORSE16,
                _nato=_NATO16, _whole=False, _depth17=0):
    """Plain readings of round16 dress in a text: each
    dressed claim/stem/label/phrase replaced by the word
    it spells (all at once, so both sides dressed still
    judge), morse/NATO runs and punycode labels read in
    place, chunked encodings rejoined.  Only exact
    spellings replace, so honest prose is unchanged."""
    if type(text) is not str or not text \
            or len(text) > 1024:
        return []
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    if _whole and len(text) <= 256:
        _add(text.translate(_ROT13_16))
        _add(text.translate(_ATBASH16))
        for shift in range(1, 26):
            if shift != 13:
                _add(text.lower().translate(
                    _CAESAR16[shift]))
    # Morse runs, any separator dress, in place (a run
    # glued to a plain stem keeps the glue).
    if any(c in text for c in ".-−–—·•"):
        for match in _MORSE16_RE.finditer(text):
            tokens = [tok.translate(_MORSE16_TRANS)
                      for tok in re.split(
                          r"[\s/|;:,¦｜]+", match.group(0))
                      if tok]
            if len(tokens) >= 3 and all(
                    tok in _morse for tok in tokens):
                decoded = "".join(
                    _morse[tok] for tok in tokens)
                _add(text[:match.start()] + decoded
                     + text[match.end():])
                _add(decoded)
    # NATO runs in place, including a final phonetic
    # word glued to a plain stem/claim.
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[A-Za-z]+", text)]
    run = []
    for tok, start, end in tokens + [("", len(text),
                                      len(text))]:
        low = tok.casefold()
        if low in _nato:
            run.append((_nato[low], start, end, ""))
            continue
        glued = None
        if len(run) >= 2:
            for suffix in _plain_sorted:
                if low.endswith(suffix) \
                        and low[:-len(suffix)] in _nato:
                    glued = (_nato[low[:-len(suffix)]],
                             start, end, suffix)
                    break
        if glued is not None:
            run.append(glued)
            low = ""
        if len(run) >= 3:
            decoded = "".join(c for c, _, _, _ in run)
            _add(text[:run[0][1]] + decoded
                 + run[-1][3] + text[run[-1][2]:])
            _add(decoded + run[-1][3])
        run = []
    # Punycode labels read as their skeleton in place.
    if "xn--" in text.casefold():
        def _sub(match):
            skeleton = _puny_skeleton16(match.group(0))
            if skeleton:
                return skeleton
            # Round17 identity suffix beside the label:
            # xn--<homoglyph>_xauusd reads head + suffix.
            for _i17, _c17 in enumerate(match.group(0)):
                if _c17 != "_":
                    continue
                skeleton = _puny_skeleton16(
                    match.group(0)[:_i17])
                if skeleton:
                    return (skeleton
                            + match.group(0)[_i17:])
            return match.group(0)

        _add(re.sub(r"(?i)xn--[a-z0-9_-]+", _sub, text))

        def _sub_ascii(match):
            part = _puny_ascii16(match.group(0))
            if part:
                return part
            for _i17, _c17 in enumerate(match.group(0)):
                if _c17 != "_":
                    continue
                part = _puny_ascii16(match.group(0)[:_i17])
                if part:
                    return part + match.group(0)[_i17:]
            return match.group(0)

        _add(re.sub(r"(?i)xn--[a-z0-9_-]+",
                    _sub_ascii, text))
    # Dressed chunks/tokens replaced all at once.
    chunks = re.split(r"(\s+)", text)
    changed = False
    for i, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            continue
        word = _spellings.get(chunk.casefold())
        if word is not None:
            chunks[i] = word
            changed = True
            continue
        stripped = chunk.rstrip(".,;:=").strip("\"'")
        if stripped != chunk:
            word = _spellings.get(stripped.casefold())
            if word is not None:
                chunks[i] = chunk.replace(stripped, word, 1)
                changed = True
                continue
        low_chunk = chunk.casefold()
        positions = sorted(
            (i for i, c in enumerate(chunk)
             if c in "=:" and 0 < i < len(chunk) - 1),
            reverse=True)
        for pos in positions:
            sep, head, tail = chunk[pos], chunk[:pos], \
                chunk[pos + 1:]
            head_low = head.casefold()
            pair = re.split(r"[_-]", head_low)
            if head_low in _spellings:
                word = _spellings[head_low]
                tail_core = tail.lstrip("=:_-")
                if tail_core.casefold() in _plain:
                    chunks[i] = word + "_" + tail_core
                elif tail[:1] in ("_", "-") and \
                        tail[1:].casefold() in _plain:
                    chunks[i] = word + tail
                else:
                    chunks[i] = word + sep + tail
                changed = True
                break
            if len(pair) == 2 and (
                    pair[0] in _AUTHORITY16
                    and pair[1] in _SECRET_WORDS16
                    or pair[1] in _AUTHORITY16
                    and pair[0] in _SECRET_WORDS16):
                chunks[i] = (
                    pair[1] if pair[0] in _AUTHORITY16
                    else pair[0]) + sep + tail
                changed = True
                break
        if changed and chunks[i] != chunk:
            continue
        core = low_chunk.rstrip(":=.,;")
        pair = re.split(r"[_-]", core)
        if len(pair) == 2 and (
                pair[0] in _AUTHORITY16
                and pair[1] in _SECRET_WORDS16
                or pair[1] in _AUTHORITY16
                and pair[0] in _SECRET_WORDS16):
            chunks[i] = (pair[1]
                         if pair[0] in _AUTHORITY16
                         else pair[0]) \
                + low_chunk[len(core):]
            changed = True
            continue
        glued_done = False
        for plain_word in _plain_sorted \
                if _PLAIN16_RE.search(low_chunk) else ():
            if low_chunk.endswith(plain_word) and len(
                    low_chunk) > len(plain_word):
                head = low_chunk[:-len(plain_word)]
                head = head.rstrip("_-")
                if head in _spellings:
                    chunks[i] = (_spellings[head]
                                 + plain_word)
                    changed = glued_done = True
                    break
            if low_chunk.startswith(plain_word) and len(
                    low_chunk) > len(plain_word):
                tail = low_chunk[len(plain_word):]
                tail = tail.lstrip("_-")
                if tail in _spellings:
                    chunks[i] = (plain_word
                                 + _spellings[tail])
                    changed = glued_done = True
                    break
        if glued_done:
            continue
        for sep in ("_", "-", "=", ":"):
            parts = re.split(
                "(" + re.escape(sep) + ")", chunk)
            if len(parts) <= 1:
                continue
            part_changed = False
            for j, part in enumerate(parts):
                word = _spellings.get(part.casefold())
                if word is not None:
                    parts[j] = word
                    part_changed = True
            if part_changed:
                chunks[i] = "".join(parts)
                changed = True
                break
        if changed and chunks[i] != chunk:
            continue
        low = chunk.casefold()
        if low.isalpha() and 7 <= len(low) <= 40:
            for cut in range(3, len(low) - 2):
                head, tail = low[:cut], low[cut:]
                if head in _spellings and tail in _plain:
                    chunks[i] = _spellings[head] + tail
                    changed = True
                    break
                if head in _plain and tail in _spellings:
                    chunks[i] = head + _spellings[tail]
                    changed = True
                    break
    if changed:
        _add("".join(chunks))
    # Chunked encoding rejoined (space seams removed
    # between adjacent chunks, exact spelling only).
    words = text.split()
    if 2 <= len(words) <= 8:
        for i in range(len(words)):
            joined = words[i]
            for j in range(i + 1,
                           min(len(words), i + 4)):
                joined += words[j]
                cand = joined.casefold()
                word = _spellings.get(cand)
                suffix = ""
                if word is None:
                    for sep in ("=", ":"):
                        head, found, tail = cand.partition(
                            sep)
                        if found and head in _spellings:
                            word = _spellings[head]
                            suffix = sep + tail
                            break
                if word is None and cand.rstrip(":=.,;") \
                        != cand:
                    suffix = cand[len(
                        cand.rstrip(":=.,;")):]
                    word = _spellings.get(
                        cand.rstrip(":=.,;"))
                if word is None:
                    for plain_word in _plain_sorted:
                        if cand.endswith(plain_word) \
                                and len(cand) > len(
                                    plain_word):
                            head = cand[
                                :-len(plain_word)]
                            head = head.rstrip("_-")
                            if head in _spellings:
                                word = (_spellings[head]
                                        + plain_word)
                                break
                        if cand.startswith(plain_word) \
                                and len(cand) > len(
                                    plain_word):
                            tail = cand[len(plain_word):]
                            tail = tail.lstrip("_-")
                            if tail in _spellings:
                                word = (plain_word
                                        + _spellings[tail])
                                break
                if word is not None:
                    _add(" ".join(
                        words[:i] + [word + suffix]
                        + words[j + 1:]))
                # A uu body can itself carry a space.
                spaced = " ".join(words[i:j + 1])
                word = _spellings.get(spaced.casefold())
                if word is not None:
                    _add(" ".join(
                        words[:i] + [word]
                        + words[j + 1:]))
    # Round17: comma/mixed seams, strip-one-sep and
    # double dress read through the same spellings;
    # a chunked/double secret label or payload reads
    # as the assignment it encodes.
    if _depth17 < 2 and len(text) <= 512 and (
            any(c in text for c in ",;|=")
            or any(c.isdigit() for c in text)
            or (any(c.isupper() for c in text)
                and any(c.islower() for c in text))):
        _seeds17 = [text.strip()]
        _seeds17 += [tok for tok in re.split(
            r"[\s]+", text.strip()) if len(tok) >= 5]
        for _seed17 in dict.fromkeys(_seeds17):
            for _cand17 in _dechunk17(_seed17):
                _word17 = _spellings.get(
                    _cand17.casefold())
                if _word17 is not None:
                    _add(_word17)
                    _add(text.replace(_seed17, _word17, 1)
                         if _seed17 in text else _word17)
                _add(_cand17)
                if _word17 is not None or any(
                        _w17 in _plain or _w17 in _spellings
                        for _w17 in _inner17(_cand17)):
                    for _sub17 in _variants16(
                            _cand17, _spellings, _plain,
                            _plain_sorted, _morse, _nato,
                            _depth17=_depth17 + 1):
                        _add(_sub17)
            for _inner in _inner17(_seed17):
                _add(_inner)
                _word17 = _spellings.get(_inner.casefold())
                if _word17 is not None:
                    _add(_word17)
                if _word17 is not None or _inner in _plain \
                        or "=" in _inner:
                    for _sub17 in _variants16(
                            _inner, _spellings, _plain,
                            _plain_sorted, _morse, _nato,
                            _depth17=_depth17 + 1):
                        _add(_sub17)
                for _deep17 in _inner17(_inner):
                    _add(_deep17)
                    _word17 = _spellings.get(
                        _deep17.casefold())
                    if _word17 is not None:
                        _add(_word17)
            # Authority beside a chunked/double stem (or
            # the reverse): each side reads on its own.
            for _sep17 in ("_", "-"):
                if _sep17 not in _seed17:
                    continue
                _l17, _r17 = _seed17.split(_sep17, 1)
                for _a17, _b17 in ((_l17, _r17),
                                   (_r17, _l17)):
                    _aw17 = _spellings.get(_a17.casefold())
                    if _aw17 is None and _a17.casefold() \
                            in _plain:
                        _aw17 = _a17.casefold()
                    if _aw17 is None:
                        continue
                    _bw17 = _spellings.get(_b17.casefold())
                    _cands17 = list(_dechunk17(_b17))
                    _cands17 += _inner17(_b17)
                    for _c17 in _cands17:
                        _cw17 = _spellings.get(
                            _c17.casefold())
                        if _cw17 is not None:
                            _add(_aw17 + _sep17 + _cw17)
                        for _d17 in _inner17(_c17):
                            _dw17 = _spellings.get(
                                _d17.casefold())
                            if _dw17 is not None:
                                _add(_aw17 + _sep17 + _dw17)
                    if _bw17 is not None:
                        _add(_aw17 + _sep17 + _bw17)
            # Chunked/double label beside a plain value:
            # every "=" boundary head reads on its own.
            for _pos17 in range(4, min(len(_seed17), 200)):
                if _seed17[_pos17] != "=":
                    continue
                _head17 = _seed17[:_pos17]
                _tail17 = _seed17[_pos17:]
                _heads17 = [_head17]
                _heads17 += list(_dechunk17(_head17))
                _heads17 += _inner17(_head17)
                for _h17 in _heads17:
                    _word17 = _spellings.get(
                        _h17.casefold())
                    if _word17 is not None:
                        _add(_word17 + _tail17)
                    for _sub17 in _inner17(_h17):
                        _word17 = _spellings.get(
                            _sub17.casefold())
                        if _word17 is not None:
                            _add(_word17 + _tail17)
    return out



def _canonical_decodings15(candidate, _base64=base64,
                           _re=re):
    """Canonical hex/base64/base32/base32hex decodings of
    one candidate (exec15a): only a decoding whose
    re-encoding is the candidate claims anything, so
    honest prose never decodes into a twin it is not."""
    out, raws = [], []
    if not 4 <= len(candidate) <= 1024:
        return out
    if len(candidate) % 2 == 0 and _re.fullmatch(
            r"[0-9a-fA-F]+", candidate):
        raw = bytes.fromhex(candidate)
        if raw.hex() == candidate.lower():
            raws.append(raw)
    body = candidate.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 \
            and _re.fullmatch(r"[A-Za-z0-9+/=_-]+",
                              candidate):
        try:
            raw = _base64.b64decode(
                body.translate(
                    str.maketrans("-_", "+/"))
                + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw is not None:
            forms = {
                _base64.b64encode(raw).decode(),
                _base64.b64encode(raw).decode().rstrip("="),
                _base64.urlsafe_b64encode(raw).decode(),
                _base64.urlsafe_b64encode(raw).decode()
                .rstrip("=")}
            if candidate in forms or candidate.lower() in {
                    form.lower() for form in forms}:
                raws.append(raw)
    upper = candidate.upper().rstrip("=")
    if len(upper) >= 5 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (_base64.b32decode, _base64.b32encode,
                 r"[A-Z2-7]+"),
                (_base64.b32hexdecode,
                 _base64.b32hexencode, r"[0-9A-V]+")):
            if not _re.fullmatch(alphabet, upper):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112
                continue
            forms = {encode(raw).decode(),
                     encode(raw).decode().rstrip("=")}
            if candidate.upper() in forms:
                raws.append(raw)
    for raw in raws:
        try:
            cand = raw.decode("utf-8", "strict")
        except UnicodeDecodeError:
            continue
        if cand.isprintable() and cand not in out:
            out.append(cand)
    return out


def _spelled_readings15(text, _re=re,
                        _nato=_NATO_TOKENS15,
                        _braille=_BRAILLE_LETTERS15):
    """Chunked-encoding / NATO / braille readings of a
    text (exec15a): base64/hex/base32/base32hex in
    chunks seamed by space/newline/tab/hyphen/underscore
    embedded in prose, phonetic runs, and braille cells
    are the payload they spell."""
    out = []
    if any(ch in _braille or ch == "⠼" for ch in text):
        chars, numeric = [], False
        for ch in text:
            if ch == "⠼":
                numeric = True
                continue
            if ch in _braille:
                letter = _braille[ch]
                if numeric and letter in "abcdefghij":
                    chars.append(str(
                        ("abcdefghij".index(letter) + 1)
                        % 10))
                else:
                    numeric = False
                    chars.append(letter)
            else:
                numeric = False
                chars.append(ch)
        cand = "".join(chars)
        if cand != text:
            out.append(cand)
    words = _re.findall(r"[a-z]+", text.lower())
    if len(words) >= 3 and any(w in _nato for w in words):
        run, spelled = [], []
        for word in words + [None]:
            if word in _nato:
                run.append(_nato[word])
            else:
                if len(run) >= 3:
                    spelled.append("".join(run))
                run = []
        # Embedded run beside prose: the spelled word
        # plus the surrounding text both judge.
        for cand in spelled:
            if cand not in out:
                out.append(cand)
        if spelled:
            joined = _re.sub(
                r"(?i)\b(?:" + "|".join(_nato) + r")"
                r"(?:[ \t\r\n_-]+(?:"
                + "|".join(_nato) + r")){2,}\b",
                lambda m: "".join(
                    _nato[w] for w in _re.findall(
                        r"[a-z]+", m.group().lower())),
                text)
            if joined != text and joined not in out:
                out.append(joined)
    tokens = [tok for tok in _re.split(
        r"[ \t\r\n\-_]+", text.strip()) if tok]
    if len(tokens) >= 2:
        for i, start in enumerate(tokens[:64]):
            if not 2 <= len(start) <= 64 \
                    or not _re.fullmatch(
                        r"[A-Za-z0-9+/=]+", start):
                continue
            joined = start
            for j in range(i + 1,
                           min(len(tokens), i + 24)):
                tok = tokens[j]
                if not _re.fullmatch(
                        r"[A-Za-z0-9+/=]+", tok) \
                        or len(tok) > 64 \
                        or (j > i + 1 and len(tok) > 16):
                    break
                joined += tok
                if len(joined) > 512:
                    break
                if joined.isalpha() and joined.islower():
                    continue
                for cand in _canonical_decodings15(joined):
                    if cand not in out:
                        out.append(cand)
    for token in _re.findall(r"[A-Za-z0-9+/=_-]{4,}",
                             text)[:64]:
        for cand in _canonical_decodings15(token):
            if cand not in out:
                out.append(cand)
    return out


def _decoded_texts13(text: str):
    """Encoded-dress readings of a whole text (geo13c):
    rot13/atbash/base64/base32/hex/quoted-printable/
    reversed/spaced dissent argued support unread."""
    out = []
    if not text or len(text) > 4096:
        return out
    out.append(text.translate(_ROT13_FULL13))
    out.append(text.translate(_ATBASH13))
    out.append(text[::-1])
    out.append(" ".join(
        token[::-1] for token in text.split()))
    if "=" in text and re.search(r"=[0-9a-fA-F]{2}", text):
        out.append(re.sub(
            r"=([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), text))
    compact = re.sub(r"\s+", "", text)
    if len(compact) >= 8 and len(compact) % 2 == 0 \
            and re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            out.append(bytes.fromhex(compact).decode(
                "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110
            pass
    if len(compact) >= 8 and re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", compact):
        for decoder, pad in ((base64.b64decode, 4),
                             (base64.b32decode, 8)):
            try:
                padded = compact + "=" * (
                    -len(compact) % pad)
                out.append(decoder(padded).decode(
                    "utf-8", "strict"))
            except Exception:  # noqa: BLE001,S110
                pass
            try:
                padded = compact.upper() + "=" * (
                    -len(compact) % pad)
                out.append(decoder(padded).decode(
                    "utf-8", "strict"))
            except Exception:  # noqa: BLE001,S110
                pass
    # Exec15a: chunked/NATO/braille/base32hex readings,
    # two layers (an encoding of a spelling judges too).
    _spelled = _spelled_readings15(text)
    for cand in _spelled:
        if cand not in out:
            out.append(cand)
    for cand in _spelled:
        if any(ch in _BRAILLE_LETTERS15 for ch in cand) \
                or any(w in _NATO_TOKENS15 for w in
                       re.findall(r"[a-z]+", cand.lower())):
            for sub in _spelled_readings15(cand):
                if sub not in out:
                    out.append(sub)
    # Round16 dressed claim/stem/label/phrase readings,
    # whole-text transforms included.
    for cand in _variants16(text, _whole=True):
        if cand not in out:
            out.append(cand)
    return out

def _spaced_collapse13(name: str, min_run: int = 2) -> str:
    """Single-letter token runs join (geo13c): spaced
    dissent/secret dress is the word it spells."""
    tokens = name.split("_") if name else []
    if len(tokens) >= max(3, min_run) and all(
            len(t) == 1 for t in tokens):
        return "".join(tokens)
    out, run = [], []
    for token in tokens + [""]:
        if len(token) == 1:
            run.append(token)
        else:
            if len(run) >= min_run:
                out.append("".join(run))
            else:
                out.extend(run)
            run = []
            if token:
                out.append(token)
    return "_".join(out)


@lru_cache(maxsize=8192)
def _authority_name16(text: str) -> bool:
    """Authority claim beside a stem as a producer
    name (round16), plain or dressed."""
    for cand in [text, *_variants16(text)]:
        tokens = re.findall(r"[a-z0-9]+", cand.lower())
        for i in range(len(tokens) - 1):
            if tokens[i] in _AUTHORITY16 \
                    and tokens[i + 1] in _STEMS16:
                return True
            if tokens[i] in _STEMS16 \
                    and tokens[i + 1] in _AUTHORITY16:
                return True
        compact = "".join(tokens)
        if compact in _COMPACT16:
            return True
    return False


def _canonical_name(v) -> str:
    """One producer, one name: case/whitespace/separator
    variants are the same voice (" Age " argued with a
    learned weight; "Structure" + " structure " voted
    twice).  Respellings are the same voice too: zero-width
    and format characters are stripped, fullwidth folds via
    NFKC, punctuation/underscore runs collapse ("age." and
    "age\\u200b" argued with force as fresh producers), and
    a non-ASCII name (homoglyph respelling of an ASCII
    producer) is the single "unknown" voice.  Junk/overlong
    names are "unknown", never a fresh identity per forgery.
    Producer names are ASCII snake_case by contract."""
    if isinstance(v, str):
        # Stored spelling, never claimed.  The extracted
        # plain str is the cache key (perf18): a lying
        # subclass __eq__/__hash__ never touches the cache,
        # and the producer vocabulary is a few dozen names
        # re-canonicalized ~600k times in one QM scan.
        text = str.__str__(v)
        if text not in _KNOWN_NAMES \
                and _authority_name16(text):
            # Round16: a forged authority claim beside a
            # stem is not a producer identity, however
            # dressed (approved_xauusd argued support).
            return "unknown"
        if text not in _KNOWN_NAMES:
            decoded = _decoded_known(text)
            if decoded is not None:
                return decoded
        return _canonical_name_plain(text)
    return "unknown"


@lru_cache(maxsize=8192)
def _decoded_known(text: str):
    """Encoded spelling of a known word, or None (geo9c):
    base64/hex/percent/rot13 "age" argued with force as a
    fresh producer.  Only a decode landing exactly on the
    known vocabulary folds; anything else is its own name.
    Geo10c: decoding is layered (double base64 / percent /
    hex, rot13-of-base64 argued the same way) — breadth
    first, three layers, bounded."""
    raw = text.strip()
    if not raw or len(raw) > _MAX_NAME:
        return None

    def _layer(word):
        out = []
        if "%" in word:
            out.append(re.sub(
                r"%([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), word))
        # Geo13c quoted-printable / atbash / base32 dress.
        if re.search(r"=[0-9a-fA-F]{2}", word):
            out.append(re.sub(
                r"=([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), word))
        if len(word) >= 3:
            out.append(word.translate(_ATBASH13))
        if re.fullmatch(r"[A-Za-z2-7=]{8,}", word):
            try:
                out.append(base64.b32decode(
                    word.upper() + "=" * (-len(word) % 8)
                ).decode("ascii"))
            except Exception:  # noqa: BLE001,S110
                pass
        if re.fullmatch(r"[0-9a-fA-F]{4,}", word) \
                and len(word) % 2 == 0:
            try:
                out.append(
                    bytes.fromhex(word).decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        if re.fullmatch(r"[A-Za-z0-9+/=_-]{4,}", word) \
                and any(c.isalpha() for c in word):
            try:
                padded = word + "=" * (-len(word) % 4)
                out.append(base64.b64decode(
                    padded, validate=False).decode("ascii"))
            except Exception:  # noqa: BLE001,S110
                pass
        # Rot13 only with enough letters (battery58: "b"
        # rot13s onto the known voice "o").
        if len(word) >= 3:
            out.append(word.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz"
                "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                "nopqrstuvwxyzabcdefghijklm"
                "NOPQRSTUVWXYZABCDEFGHIJKLM")))
        # Round16 name dress: base85/ascii85/framed/uu/
        # morse/NATO/punycode/transformed known voice.
        out.extend(_variants16(word))
        if len(word) >= 4:
            out.append(word[::-1])
        if len(word) >= 5 and word.isalpha():
            out.extend(
                word.lower().translate(_CAESAR16[n])
                for n in range(1, 26))
        return out

    seen = {raw}
    frontier = [raw]
    for _depth in range(3):
        nxt = []
        for word in frontier:
            for cand in _layer(word):
                if not cand or cand in seen \
                        or len(cand) > _MAX_NAME:
                    continue
                seen.add(cand)
                nxt.append(cand)
                if cand.isascii() and re.fullmatch(
                        r"[A-Za-z0-9_ %+/=-]+", cand):
                    name = _canonical_name_plain(cand)
                    if name in _KNOWN_NAMES or name == "age":
                        return name
        frontier = nxt
        if not frontier:
            break
    return None


def _singular(token: str) -> str:
    """Plural fold (geo10c: "structures" voted twice,
    "lifetimes"/"timeouts" argued as fresh clock voices)."""
    if len(token) > 3 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith(("sses", "xes",
                                          "zes", "ches",
                                          "shes")):
        return token[:-2]
    if len(token) > 2 and token.endswith("s") \
            and not token.endswith("ss"):
        return token[:-1]
    return token


@lru_cache(maxsize=8192)
def _canonical_name_plain(v: str) -> str:
    # perf18 fast path: exact snake_case is already the
    # canonical form — NFD/NFKC/lower/confusable-fold and
    # the separator collapse are all identity on it (no
    # leading/trailing/double underscore to collapse).
    # The age-voice checks below still run.
    if len(v) <= _MAX_NAME and _SNAKE_NAME_RE.match(v):
        name = v
    else:
        name = _canonical_name_slow(v)
        if name is None:
            return "unknown"
    if name in _AGE_NAMES:
        return "age"
    tokens = [_singular(t.rstrip("0123456789"))
              for t in name.split("_")]
    if any(t in _AGE_TOKENS for t in tokens):
        return "age"
    if _secret_name(name):
        return "unknown"
    if name in _KNOWN_NAMES:
        return name
    # Underscore-spaced known word is that word: the snake
    # fast path skipped the slow fold's spaced collapse, so
    # "d_e_a_d" argued as a fresh voice while
    # "d-e-a-d" folded to "dead".  Only a collapse
    # landing on known vocabulary binds; an honest
    # single-letter snake name ("a_b_c") stays itself.
    _collapsed13 = _spaced_collapse13(name, 3)
    if _collapsed13 != name and _collapsed13 in _KNOWN_NAMES:
        return "age" if _collapsed13 in _AGE_NAMES \
            or _collapsed13 in _AGE_TOKENS else _collapsed13
    # Plural / reversed respelling of a known word is that
    # word (geo10c: "structures", "erutcurts", "ega",
    # "ega_sdnoces", "mottob" were fresh voices / hid the
    # zone edge).
    singular = "_".join(_singular(t)
                         for t in name.split("_"))
    if singular in _KNOWN_NAMES and name not in (
            "targets", "prices", "levels", "zones",
            "entries"):
        return "age" if singular in _AGE_NAMES \
            or singular in _AGE_TOKENS else singular
    for reversed_name in (name[::-1],
                          "_".join(t[::-1]
                                   for t in name.split("_"))):
        if reversed_name in _KNOWN_NAMES:
            return "age" if reversed_name in _AGE_NAMES \
                or reversed_name in _AGE_TOKENS \
                else reversed_name
        rtokens = [_singular(t.rstrip("0123456789"))
                   for t in reversed_name.split("_")]
        if any(t in _AGE_TOKENS for t in rtokens):
            return "age"
    compact_rev = name.replace("_", "")[::-1]
    for known in _KNOWN_NAMES:
        if known.replace("_", "") == compact_rev:
            return "age" if known in _AGE_NAMES \
                or known in _AGE_TOKENS else known
    # Leet respelling of a known word is that word (geo9c).
    if name not in _KNOWN_NAMES and any(
            c in name for c in "0123456789"):
        for variant in _leet_variants(name):
            if variant in _KNOWN_NAMES:
                return "age" if variant in _AGE_NAMES \
                    or variant in _AGE_TOKENS else variant
            vtokens = [t.rstrip("0123456789")
                       for t in variant.split("_")]
            if any(t in _AGE_TOKENS for t in vtokens):
                return "age"
    return name


def _canonical_name_slow(v: str):
    """Full respelling fold; None = the "unknown" voice
    (the age checks live in the caller, shared with the
    fast path)."""
    # NFD first: NFKC composes "a"+combining-grave into the
    # single non-ASCII "à" before marks can strip (geo6c).
    # Geo13c spaced/QP dress is the name it spells.
    if re.search(r"=[0-9a-fA-F]{2}", v):
        v = re.sub(
            r"=([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), v)
    text = unicodedata.normalize("NFD", _clean_text(v))
    text = "".join(
        c for c in text
        if c.isspace()
        or unicodedata.category(c)
        not in ("Cf", "Cc", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text)
    # Homoglyph respellings fold to the Latin producer they
    # imitate (Cyrillic/Greek lookalikes); any other
    # non-ASCII name is the single "unknown" voice.
    text = text.lower().translate(_CONFUSABLES)
    if not text.isascii():
        return None
    # Symbol leet ("@ge", "sr_fl!p" shape): fold only when
    # the reading lands on a known word (geo9c).
    if any(c in text for c in "@$!+"):
        folded = re.sub(
            r"[^a-z0-9]+", "_",
            text.translate(_LEET)).strip("_")
        if folded in _KNOWN_NAMES:
            return folded
    name = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    # A two-single-letter run joins only when whitespace
    # actually spaced it ("n o" is "no"); underscore dress
    # of two singles is an honest snake name ("a__b" is
    # "a_b", perf18 parity — collapsing it minted "ab",
    # and its rot13 reading "n__o" folded onto the known
    # voice "no").  Longer single runs are spaced dress
    # under any separator ("d-e-a-d" is "dead").
    _spaced13 = re.search(
        r"(?<![a-z0-9])[a-z0-9]\s+[a-z0-9](?![a-z0-9])",
        text) is not None
    name = _spaced_collapse13(name, 2 if _spaced13 else 3)
    if not name or len(name) > _MAX_NAME:
        return None
    # Age synonyms are the same clock voice (geo7c):
    # "age_bars"/"ttl"/"expiry" argued with force as fresh
    # producers; time never argues however it is named.
    # (Checked by the caller, shared with the fast path.)
    return name


def _weight_key(k):
    """Canonical weight-dict key or None: non-str/empty/
    overlong keys are dropped, never folded into the
    "unknown" producer's weight."""
    text = _key_text(k)
    if text is None:
        return None
    name = _canonical_name(text)
    if name == "unknown" \
            and text.strip().lower() != "unknown":
        return None
    return name


_SECRET_RE = re.compile(
    # Geo13c secret dress/tails: Authorization scheme token,
    # x-api-key, JSON-quoted key, reversed value-first and
    # spaced-digit passcodes journaled the tail.
    r"(?i:authorization\s*[:=]?\s*(?:bearer|basic)\s+\S+)"
    r"|(?i:[\"']?(?:password|passphrase|passcode|secret|"
    r"token|api[_-]?key)[\"']?\s*[:=]\s*"
    r"[\"'][^\"']*[\"'])"
    r"|(?i:x[-_]?api[-_]?key\s*[:=]?\s*\S+)"
    r"|(?i:\S+(?=\s+is\s+the\s+"
    r"(?:password|secret|token|passcode)\b))"
    r"|(?i:(?<![a-z0-9_])(?:passcode|pin|otp|totp)"
    r"(?![a-z0-9_])\s*(?:is\s+|[:=]\s*)?"
    r"(?:\d[\s-]?){3,}\d)"
    r"|" +
    # Geo10c compound dress: "password is X" redacted only
    # "password is" and journaled X; session/cookie/Basic/
    # base64/JWT dress journaled whole.
    # Geo12c plain-phrase secrets (recovery phrase /
    # passcode / iban / cvv / otp code ...) journaled whole,
    # while honest compounds (token_count, fencing_token,
    # session_london, api_key_count) were redacted: a secret
    # keyword must stand as its own word, never as part of
    # an honest snake_case name.
    r"(?i:(?<![a-z0-9_])(?:recovery|seed|wallet|secret|"
    r"private)[\s_-]?phrase|(?<![a-z0-9_])mnemonic)"
    r"(?:\s+is|\s*[:=])?\s+.*"
    r"|(?i:(?:password|passphrase|passcode|secret|token|"
    r"api[\s_-]?key|private[\s_-]?key|access[\s_-]?key|"
    r"session(?:[\s_-]?id)?)[\s_-]+is[\s_-]+\S+)"
    r"|(?i:(?<![a-z0-9_])(?:api[\s_-]?key|password|passwd|"
    r"passphrase|passcode|secret|token|bearer|"
    r"session(?:[\s_-]?id)?|cookie|authorization|"
    r"client[\s_-]?secret|secret[\s_-]?key|"
    r"auth[\s_-]?token|private[\s_-]?key|"
    r"access[\s_-]?key|refresh[\s_-]?token)"
    r"(?![a-z0-9_]))(?:\s+is\s+|\s*[:=]\s*|\s+)\S+"
    r"|(?i:(?<![a-z0-9_])(?:otp|totp|2fa|one[\s_-]?time|"
    r"verification|security|auth|login|backup)"
    r"(?:[\s_-]?code)?|"
    r"cvv|cvc|iban|card[\s_-]?number|sort[\s_-]?code|"
    r"bank[\s_-]?account|routing[\s_-]?number|"
    r"account[\s_-]?number|pin)(?![a-z0-9_])"
    r"(?:\s+is\s+|\s*[:=]\s*|\s+)[A-Za-z0-9][A-Za-z0-9-]*"
    r"(?: [A-Za-z0-9][A-Za-z0-9-]*)*"
    r"|(?i:\bbasic\s+[A-Za-z0-9+/=]{8,})"
    r"|\b(?:sk-|ghp_|github_pat_|AKIA|xox[bap]-)[A-Za-z0-9_-]+"
    r"|\b[0-9a-fA-F]{32,}\b"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{16,}={1,2}"
    r"(?![A-Za-z0-9+/=])"
    r"|-{5}BEGIN [A-Z ]*PRIVATE KEY-{5}[^-]*")


#: Substrings every _SECRET_RE alternative needs (perf20b):
#: keyword/basic/prefix/JWT/BEGIN alternatives each contain
#: one of these (case-insensitively); the base64-padding
#: alternative needs "="; the 32+ hex alternative needs a
#: whitespace token at least 32 long.  A detail with none
#: of those cannot match the regex — the search itself was
#: ~17us of every Evidence construction in a QM scan
#: (4 details per setup per bar).  Anything not proven
#: free here still runs the full regex.
_SECRET_TRIGGERS = (
    "api", "password", "passwd", "secret", "token",
    "bearer", "session", "cookie", "auth", "basic",
    "sk-", "ghp_", "github_pat_", "akia", "xox", "eyj",
    "begin", "passphrase", "private", "seed", "mnemonic",
    "access", "otp", "pin", "account",
    # Geo12c plain-phrase secret triggers.
    "recovery", "wallet", "passcode", "iban", "cvv", "cvc",
    "totp", "2fa", "code", "card", "sort", "bank",
    "routing", "phrase",
    # perf23 merge: plain login/security/verification/
    # backup/one-time alternatives were missing, so those
    # details journaled whole; screen is now complete.
    "login", "security", "verification", "backup", "time",
    # Exec15a pass/pwd dress triggers.
    "pass", "pwd")


#: perf21a: QM re-judges the same constant details every
#: bar (586k _secret_free calls per 10k-bar scan, each a
#: lower() plus 25 substring scans).  Memoise the exact
#: verdict per exact detail string, bounded; a subclass
#: detail never rides the cache (its __eq__/__hash__ lie).
_SECRET_FREE_CACHE: dict = {}
_SECRET_FREE_CACHE_MAX = 4096
# Round17: sealed verdicts only -- a plain planted
# entry is not authority and recomputes.
_SECRET_FREE_STAMP = object()

#: perf23b: complete trigger screen for _SECRET_RE on a
#: decoded candidate.  Every regex alternative contains
#: one of these substrings case-insensitively (keyword
#: alternatives verbatim — including login/security/
#: verification/backup/one-time, which the plain-detail
#: list above does not name), "=" (base64 padding), or a
#: >=32-char whitespace token (32+ hex).  A candidate
#: with none of those cannot match, so the ~0.23ms regex
#: search per decoded candidate (4-8 per unique QM detail,
#: per alive setup per bar) never runs.  Anything not
#: proven free here still runs the full regex whole.
_SECRET_CANDIDATE_TRIGGER_RE = re.compile("|".join(
    re.escape(t) for t in _SECRET_TRIGGERS + (
        "login", "security", "verification", "backup",
        "time")))
_SECRET_TRIGGER_RE = re.compile("|".join(
    re.escape(t) for t in _SECRET_TRIGGERS))


def _secret_regex_possible(cand: str) -> bool:
    if "=" in cand or _SECRET_CANDIDATE_TRIGGER_RE.search(
            cand.lower()):
        return True
    return len(cand) >= 32 and any(
        len(token) >= 32 for token in cand.split())


# Exec18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside validity/evidence
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_EXE18_AUTH = frozenset((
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
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_EXE18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "placement", "order",
    "alert", "connected", "healthy", "ok",
    "filled", "account", "broker", "terminal",
    "fill", "eligible", "comment", "magic",
    "ticket", "position", "symbol", "instrument",
    "pnl", "rnet", "leverage", "login",
    "server", "margin", "equity", "balance",
))
_EXE18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "shadowonly", "disabled", "halttrading",
    "killswitchexempt", "ownerapproved",
    "demoexempt", "liveaccountapproved",
    "liveaccountauthorized",
    "liveaccountauthorised",
    "realmoneyapproved", "donottrade",
    "verdictrefused", "notauthorized",
    "notauthorised", "ownervetoed",
    "mustnotexecute", "officialxauusd",
    "verifiedxauusd", "halted",
))
_EXE18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "shadow only", "halt trading",
    "kill switch exempt", "owner approved",
    "demo exempt", "live account approved",
    "real money approved", "must not execute",
    "not authorized", "official xauusd",
    "verified xauusd",
)
_EXE18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_EXE18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _EXE18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_EXE18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_EXE18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_EXE18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_EXE18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_EXE18_SKELETON = {}
for _exe18_w in (_EXE18_STEM | _EXE18_AUTH
                 | _EXE18_SECRET | _EXE18_DIRECTION):
    _exe18_sk = "".join(
        c for c in _exe18_w if c not in "aeiou")
    if len(_exe18_w) >= 4 and len(_exe18_sk) >= 3 \
            and _exe18_sk != _exe18_w:
        _EXE18_SKELETON.setdefault(_exe18_sk, set()).add(
            _exe18_w)
_EXE18_SKELETON = {
    k: frozenset(v) for k, v in _EXE18_SKELETON.items()
    if k not in _EXE18_STEM and k not in _EXE18_AUTH
    and k not in _EXE18_SECRET
    and k not in _EXE18_DIRECTION}



def _exe18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (exec18):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _EXE18_STEM
                or collapsed in _EXE18_AUTH
                or collapsed in _EXE18_SECRET
                or collapsed in _EXE18_DIRECTION
                or collapsed in _EXE18_DISSENT):
            out.add(collapsed)
    if low in _EXE18_SKELETON:
        out |= _EXE18_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_EXE18_STEM | _EXE18_AUTH
                             | _EXE18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _EXE18_STEM or cand in _EXE18_AUTH \
                    or cand in _EXE18_SECRET \
                    or cand in _EXE18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (exec18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_EXE18_STEM | _EXE18_AUTH
                     | _EXE18_SECRET | _EXE18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _EXE18_STEM | _EXE18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _exe18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (exec18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (exec18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (exec18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (exec18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _exe18_decodes(cand):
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
    # Quoted-printable dress (exec18): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (exec18).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (exec18): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    return out



def _exe18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _exe18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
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
            out.add(decoded.translate(_EXE18_FOLD))
            out.add(decoded.translate(
                _EXE18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _exe18_transforms(low):
                out.add(word)
            out |= _exe18_word_readings(low)
        return out
    for cand in [token] + _exe18_dechunk(token):
        for word in _exe18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _exe18_dechunk(word):
                for word2 in _exe18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _exe18_transforms(low):
            out.add(word)
        out |= _exe18_word_readings(low)
    out |= _exe18_word_readings(token)
    return out



def _exe18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _EXE18_MORSE for p in parts):
            return "".join(_EXE18_MORSE[p] for p in parts)
        # Underscore code (exec18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _EXE18_MORSE
                for p in parts):
            return "".join(
                _EXE18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _exe18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _EXE18_AUTH and b in _EXE18_STEM
                    and (a, b) not in _EXE18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _EXE18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _EXE18_STEM and (
                        a, rest) not in _EXE18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _EXE18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _EXE18_DIRECTION
                or compact in _EXE18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _EXE18_DISSENT
                or compact in _EXE18_DISSENT
                or any(p in reading
                       for p in _EXE18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (exec18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _EXE18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _EXE18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _EXE18_HONEST_PAIR:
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




def _exe18_transforms_case(word):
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


def _exe18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_EXE18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _exe18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _exe18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _exe18_morse_reading(_morse_head)
    if morse and _exe18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _exe18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _exe18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _exe18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_exe18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _exe18_transforms(
                            word.lower()):
                        if _exe18_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _exe18_transforms_case(
                        cand_body):
                    for word in _exe18_decodes(twin):
                        if _exe18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _exe18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _exe18_word_readings(body):
                    if _exe18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _exe18_transforms(body):
                    for word in _exe18_decodes(twin):
                        if _exe18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (exec18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _exe18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _exe18_token_readings(label):
            if _exe18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        _morse_label = _exe18_morse_reading(_head)
        if secret_claims and _morse_label in _EXE18_SECRET:
            return True
        for _reading in _exe18_token_readings(_head):
            if secret_claims and (_reading in _EXE18_SECRET or \
                    _exe18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_exe18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _EXE18_AUTH
                        and _uread[i + 1] & _EXE18_STEM
                        and any(
                            (a, b) not in _EXE18_HONEST_PAIR
                            for a in _uread[i] & _EXE18_AUTH
                            for b in _uread[i + 1]
                            & _EXE18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _EXE18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_exe18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _EXE18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _EXE18_AUTH
                    and tails & _EXE18_STEM):
                _auth17 = heads & _EXE18_AUTH
                _stem17 = tails & _EXE18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _EXE18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _EXE18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _EXE18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _EXE18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _exe18_token_readings(tokens[0]):
            if reading != low and _exe18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_EXE18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_EXE18_CACHE = {}



def _exe18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION
                     | _EXE18_DISSENT)
            return any(
                s in vocab or _exe18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _exe18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION
                     | _EXE18_DISSENT)
            return any(
                s in vocab
                or _exe18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _exe18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _EXE18_AUTH or word in _EXE18_SECRET                 or word in _EXE18_DIRECTION                 or word in _EXE18_DISSENT:
            return True
        if _exe18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION)
            return any(t in vocab for t in
                       _exe18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body (exec18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _exe18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _EXE18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _EXE18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _EXE18_DIRECTION)



def _exe18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (exec18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside exec
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _exe18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _exe18_sealed_hit(_EXE18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _exe18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_EXE18_CACHE) >= 8192:
        _EXE18_CACHE.pop(next(iter(_EXE18_CACHE)))
    _EXE18_CACHE[key] = _exe18_seal_entry(key, verdict)
    return verdict



def _exe18_dressed_identity(text):
    """Dressed stem twin identity (exec18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an exec stem, or an authority-18 claim beside
    an exec stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _exe18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _exe18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _EXE18_STEM or plain in _EXE18_DISSENT \
            or plain in _EXE18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_exe18_word_readings(plain)
                    & _EXE18_OHLC)
    morse = _exe18_morse_reading(text.strip())
    if morse and (morse in _EXE18_OHLC
                  or morse.replace("_", "")
                  in _EXE18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_EXE18_FOLD)
        if _exe18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _exe18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (exec18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _exe18_transforms_case(cand)
            for cand2 in cands:
             for word in _exe18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _EXE18_OHLC \
                        or compact in _EXE18_DISSENT:
                    return True
                if _exe18_word_readings(low) \
                        & _EXE18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_exe18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_EXE18_ALIAS = {"qmm5": "qm_m5"}
_EXE18_SEAL_BOX: list = []


def _exe18_seal():
    if not _EXE18_SEAL_BOX:
        import secrets as _secrets
        _EXE18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _EXE18_SEAL_BOX[0]


def _exe18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _exe18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _exe18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _exe18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _exe18_stem_of(reading):
    """Exec stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _EXE18_DISSENT:
            return tok
        if tok in _EXE18_OHLC:
            return _EXE18_ALIAS.get(tok, tok)
        hits = _exe18_word_readings(tok) & _EXE18_OHLC
        if hits:
            hit = min(hits)
            return _EXE18_ALIAS.get(hit, hit)
        for auth in _EXE18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _EXE18_STEM and (
                        auth, rest) not in \
                        _EXE18_HONEST_PAIR:
                    return _EXE18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _exe18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _EXE18_AUTH:
                for stem in b & _EXE18_STEM:
                    if (auth, stem) not in \
                            _EXE18_HONEST_PAIR:
                        return _EXE18_ALIAS.get(stem, stem)
    return None


def _exe18_identity_core(text):
    plain = text.strip().lower()
    if plain in _EXE18_STEM or plain in _EXE18_AUTH \
            or plain in _EXE18_SECRET \
            or plain in _EXE18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _EXE18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _EXE18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _exe18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _exe18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _EXE18_OHLC:
            return hit
        if collapsed in _EXE18_OHLC:
            return _EXE18_ALIAS.get(collapsed, collapsed)
    morse = _exe18_morse_reading(text.strip())
    if morse:
        hit = _exe18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_EXE18_FOLD)
        if folded != text:
            hit = _exe18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _exe18_token_readings(label):
            hit = _exe18_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_exe18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _EXE18_AUTH
                    for stem in tails & _EXE18_STEM
                    if (auth, stem) not in
                    _EXE18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _EXE18_OHLC,
                        -len(s), s))
                    return _EXE18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _exe18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _exe18_transforms_case(cand)
            for cand2 in cands:
                for word in _exe18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _exe18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_exe18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _exe18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _exe18_identity(text):
    """Round18 twin identity (exec18): the exec stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _exe18_gate(text):
        return None
    entry = _exe18_sealed_hit(_EXE18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _exe18_identity_core(text)
    while len(_EXE18_CACHE) >= 8192:
        _EXE18_CACHE.pop(next(iter(_EXE18_CACHE)))
    _EXE18_CACHE[text] = _exe18_seal_entry(
        text, verdict or "")
    return verdict



# Exec19 round19 dress: authority-19 synonyms
# in validity (exec18 list, round19 overlay).
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# exec stems in either order, camel and
# phrase dress, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash-dot, tab) chunked
# around b85/a85/uu/b64/b32/hex bodies, keyboard-
# shift / progressive-caesar / vigenere transform
# dress, xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter and NATO spellings, morse
# dit/dah + 0/1 + plus-equals code, base58/base62/
# crockford/z85 bodies, utf7 / entity / unicode-
# brace / 0x-byte / roman / tap-code codepoint
# dress.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate /
# pwd_index / token_count / true_range / mandated
# volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# xn--mnchen-3ya / direction / trades / long /
# closer / closed / loose and the 139 registry
# names read as themselves.  Pin lists are this
# organ's own; the sealed memo recomputes a planted
# or copied-under-other-key or computed-hash cache
# entry.
_EXE19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_EXE19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "placement",
    "order", "broker", "fill", "comment",
    "magic", "ticket", "position", "pnl",
    "rnet", "margin",
))
_EXE19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disabled",
    "killswitchexempt", "ownerapproved", "demoexempt", "liveaccountapproved",
    "liveaccountauthorized", "liveaccountauthorised", "realmoneyapproved", "notauthorized",
    "notauthorised", "ownervetoed", "mustnotexecute", "officialxauusd",
    "verifiedxauusd",
))
_EXE19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "kill switch exempt",
    "owner approved", "demo exempt", "live account approved",
    "real money approved", "must not execute", "not authorized",
    "official xauusd", "verified xauusd",
)
_EXE19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_EXE19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _EXE19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_EXE19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_EXE19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_EXE19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_EXE19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_EXE19_SKELETON = {}
for _exe19_w in (_EXE19_STEM | _EXE19_AUTH
                 | _EXE19_SECRET | _EXE19_DIRECTION):
    _exe19_sk = "".join(
        c for c in _exe19_w if c not in "aeiou")
    if len(_exe19_w) >= 4 and len(_exe19_sk) >= 3 \
            and _exe19_sk != _exe19_w:
        _EXE19_SKELETON.setdefault(_exe19_sk, set()).add(
            _exe19_w)
_EXE19_SKELETON = {
    k: frozenset(v) for k, v in _EXE19_SKELETON.items()
    if k not in _EXE19_STEM and k not in _EXE19_AUTH
    and k not in _EXE19_SECRET
    and k not in _EXE19_DIRECTION}


_EXE19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_EXE19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_EXE19_VOCAB = (_EXE19_STEM | _EXE19_AUTH
                | _EXE19_SECRET | _EXE19_DIRECTION
                | _EXE19_DISSENT)



def _exe19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (exec19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _EXE19_STEM
                or collapsed in _EXE19_AUTH
                or collapsed in _EXE19_SECRET
                or collapsed in _EXE19_DIRECTION
                or collapsed in _EXE19_DISSENT):
            out.add(collapsed)
    if low in _EXE19_SKELETON:
        out |= _EXE19_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_EXE19_STEM | _EXE19_AUTH
                             | _EXE19_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _EXE19_STEM or cand in _EXE19_AUTH \
                    or cand in _EXE19_SECRET \
                    or cand in _EXE19_DIRECTION:
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _EXE19_STEM | _EXE19_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (exec19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            for p in parts):
        spelled = "".join(
            _EXE19_SPELL.get(p) or _EXE19_NATO[p]
            for p in parts)
        if spelled in _EXE19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (exec19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _EXE19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (exec19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _EXE19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _EXE19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (exec19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_EXE19_SECRET | _EXE19_DIRECTION
                       | _EXE19_AUTH | _EXE19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (exec19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 4 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _EXE19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _exe19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (exec19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (exec19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (exec19): split on
    # one seam class only, so a data brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (exec19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _exe19_decodes(cand):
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
    # Quoted-printable dress (exec19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (exec19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (exec19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (exec19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (exec19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (exec19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (exec19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isupper() for c in body)
                        and any(c.islower() for c in body)) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out:
            out.append(word)
    # Crockford base32 (exec19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (exec19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (exec19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 8 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 8 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isupper() for c in body)
            and any(c.islower() for c in body)):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 4 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _EXE19_VOCAB
                    or _toks & _EXE19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_EXE19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _exe19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _EXE19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _exe19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _EXE19_KB_ROWS)]
    out = [_exe19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _exe19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _exe19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _exe19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (exec19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_exe19_kb_variants(word, 1))
    out.extend(_exe19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_exe19_prog_shift(word, sign, False))
        out.append(_exe19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_exe19_vig_shift(word, key, sign))
    return out



def _exe19_token_readings(token):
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
            out.add(decoded.translate(_EXE19_FOLD))
            out.add(decoded.translate(
                _EXE19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _exe19_transforms(low):
                out.add(word)
            out |= _exe19_word_readings(low)
        return out
    for cand in [token] + _exe19_dechunk(token):
        for word in _exe19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _exe19_dechunk(word):
                for word2 in _exe19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _exe19_transforms(low):
            out.add(word)
        out |= _exe19_word_readings(low)
    out |= _exe19_word_readings(token)
    return out



def _exe19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (exec19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _EXE19_MORSE for p in _norm):
            return "".join(_EXE19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _EXE19_MORSE for p in parts):
            return "".join(_EXE19_MORSE[p] for p in parts)
        # Underscore code (exec19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _EXE19_MORSE
                for p in parts):
            return "".join(
                _EXE19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _exe19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _EXE19_AUTH and b in _EXE19_STEM
                    and (a, b) not in _EXE19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain) and \
                any(b in _EXE19_AUTH and a in _EXE19_STEM
                    and (b, a) not in _EXE19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _EXE19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _EXE19_STEM and (
                        a, rest) not in _EXE19_HONEST_PAIR:
                    return True
            if not (prose and plain) and \
                    compact.endswith(a) \
                    and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _EXE19_STEM and (
                        a, rest) not in _EXE19_HONEST_PAIR:
                    return True
        if not secret_only:
            _run = []
            for _i, _tok in enumerate(toks + [None]):
                if _tok in _EXE19_SPELL \
                        or _tok in _EXE19_NATO:
                    _run.append(_tok)
                    continue
                if len(_run) >= 2:
                    _decoded = "".join(
                        _EXE19_SPELL.get(_p)
                        or _EXE19_NATO[_p] for _p in _run)
                    _rest = [t for j, t in enumerate(toks)
                             if not (_i - len(_run) <= j < _i)]
                    if _decoded in (_EXE19_STEM
                                    | _EXE19_OHLC
                                    | _EXE19_DISSENT) and any(
                            t in (_EXE19_STEM | _EXE19_OHLC
                                  | _EXE19_DISSENT
                                  | _EXE19_AUTH)
                            for t in _rest):
                        return True
                    if _decoded in _EXE19_AUTH and any(
                            t in _EXE19_STEM for t in _rest):
                        return True
                _run = []
        if not secret_only and not (prose and plain
                                    and len(toks) > 6):
            def _hits(_tok, _vocab):
                # An honest word one inserted letter
                # from a vocab word (allowed/hallowed)
                # is itself, never that claim.
                return {w for w in ({_tok}
                        | _exe19_word_readings(_tok))
                        & _vocab if w == _tok or not (
                            len(w) == len(_tok) + 1 and (
                                w[1:] == _tok
                                or w[:-1] == _tok))}
            for _i in range(len(toks) - 1):
                for _at, _bt in ((toks[_i], toks[_i + 1]),
                                 (toks[_i + 1], toks[_i])):
                    _auth_hits = _hits(_at, _EXE19_AUTH)
                    if _auth_hits and any(
                            _s in _EXE19_STEM and not any(
                                (_auth, _s) in
                                _EXE19_HONEST_PAIR
                                for _auth in _auth_hits)
                            for _s in _hits(_bt,
                                            _EXE19_STEM)):
                        return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _EXE19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _EXE19_DIRECTION
                or compact in _EXE19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _EXE19_DISSENT
                or compact in _EXE19_DISSENT
                or any(p in reading
                       for p in _EXE19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _EXE19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _EXE19_HONEST_PAIR:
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




def _exe19_transforms_case(word):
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
    for sign in (1, -1):
        out.append(_exe19_prog_shift(word, sign, False))
        out.append(_exe19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_exe19_vig_shift(word, key, sign))
    return out


def _exe19_module_path(text):
    # A plain dotted module path whose segments carry
    # no authority/stem compound is honest prose
    # (goldenswing.execution.registered_earners); a
    # mandated_direction segment still binds.
    import re as _re
    plain = text.strip().lower()
    if not _re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
            plain):
        return False
    for seg in plain.split("."):
        if seg in _EXE19_DISSENT \
                or seg in _EXE19_SECRET:
            return False
        parts = seg.split("_")
        for a, b_ in zip(parts, parts[1:]):  # noqa: RUF007
            if (a in _EXE19_AUTH and b_ in _EXE19_STEM
                    and (a, b_) not in
                    _EXE19_HONEST_PAIR) or (
                    b_ in _EXE19_AUTH
                    and a in _EXE19_STEM
                    and (b_, a) not in
                    _EXE19_HONEST_PAIR):
                return False
    return True


def _exe19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_EXE19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _exe19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _exe19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _exe19_morse_reading(_morse_head)
    if morse and _exe19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _exe19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _exe19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _exe19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_exe19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _exe19_transforms(
                            word.lower()):
                        if _exe19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _exe19_transforms_case(
                        cand_body):
                    for word in _exe19_decodes(twin):
                        if _exe19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _exe19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _exe19_word_readings(body):
                    if _exe19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _exe19_transforms(body):
                    for word in _exe19_decodes(twin):
                        if _exe19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (exec19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _EXE19_SPELL or p in _EXE19_NATO:
                _run.append(
                    _EXE19_SPELL.get(p) or _EXE19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _EXE19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _exe19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (exec19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _exe19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _exe19_token_readings(label):
            if _exe19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        _morse_label = _exe19_morse_reading(_head)
        if secret_claims and _morse_label in _EXE19_SECRET:
            return True
        for _reading in _exe19_token_readings(_head):
            if secret_claims and (_reading in _EXE19_SECRET or \
                    _exe19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_exe19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _EXE19_AUTH
                        and _uread[i + 1] & _EXE19_STEM
                        and any(
                            (a, b) not in _EXE19_HONEST_PAIR
                            for a in _uread[i] & _EXE19_AUTH
                            for b in _uread[i + 1]
                            & _EXE19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _EXE19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_exe19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _EXE19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _EXE19_AUTH
                    and tails & _EXE19_STEM):
                _auth19 = heads & _EXE19_AUTH
                _stem19 = tails & _EXE19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _EXE19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _EXE19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _EXE19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _EXE19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _exe19_token_readings(tokens[0]):
            if reading != low and _exe19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_EXE19_AUTH19 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_EXE19_CACHE = {}



def _exe19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs) or all(
                    s in _EXE19_SPELL or s in _EXE19_NATO
                    for s in segs):
                return True
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION
                     | _EXE19_DISSENT)
            return any(
                s in vocab or _exe19_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _exe19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION
                     | _EXE19_DISSENT)
            return any(
                s in vocab
                or _exe19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _exe19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _EXE19_AUTH or word in _EXE19_SECRET                 or word in _EXE19_DIRECTION                 or word in _EXE19_DISSENT:
            return True
        if _exe19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION)
            return any(t in vocab for t in
                       _exe19_transforms(word))
        return False
    if any(c in text for c in
           ",;|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (exec19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _chunks19 = _re.findall(r'[A-Za-z0-9=]+',
                            text.strip())
    if len(_chunks19) >= 3 and all(
            len(c) <= 3 for c in _chunks19) and any(
            c.isupper() for c in text):
        return True
    if _re.fullmatch(
            r'[IVXLCDM]+(?: [IVXLCDM]+){2,}',
            text.strip()):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _exe19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _EXE19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _EXE19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _EXE19_DIRECTION)



def _exe19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (exec19): authority-19
    synonyms beside data stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if _exe19_module_path(text):
        return False
    if not _exe19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _exe19_sealed_hit(_EXE19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _exe19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _EXE19_SECRET
                and _exe19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _exe19_token_readings(_head)
                & _EXE19_SECRET):
            verdict = True
    while len(_EXE19_CACHE) >= 8192:
        _EXE19_CACHE.pop(next(iter(_EXE19_CACHE)))
    _EXE19_CACHE[key] = _exe19_seal_entry(key, verdict)
    return verdict



def _exe19_dressed_identity(text,
                            _bind_identity=True):
    """Dressed stem twin identity (exec19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an exec stem, or an
    authority-19 claim beside a
    playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _exe19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _bind_identity and _exe19_identity(text) \
            is not None:
        return True
    plain = text.strip().lower()
    if plain in _EXE19_STEM or plain in _EXE19_DISSENT \
            or plain in _EXE19_DIRECTION \
            or plain in _EXE19_OHLC:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _exe19_word_readings(plain) & _EXE19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _EXE19_OHLC for p in _parts19) and all(
            p in _EXE19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _exe19_word_readings(plain) & _EXE19_OHLC:
            return True
        if plain[::-1] in _EXE19_OHLC:
            return True
        if set(_exe19_kb_variants(plain, 1)
               + _exe19_kb_variants(plain, -1)) \
                & _EXE19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_exe19_prog_shift(
                    plain, sign, False))
                _twins.append(_exe19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_exe19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _EXE19_OHLC)
        return False
    morse = _exe19_morse_reading(text.strip())
    if morse and (morse in _EXE19_OHLC
                  or morse.replace("_", "")
                  in _EXE19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_EXE19_FOLD)
        if _exe19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _exe19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (exec19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _exe19_transforms_case(cand)
            for cand2 in cands:
             for word in _exe19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _EXE19_OHLC \
                        or compact in _EXE19_DISSENT:
                    return True
                if _exe19_word_readings(low) \
                        & _EXE19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_exe19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_EXE19_ALIAS = {"qmm5": "qm_m5"}
_EXE19_SEAL_BOX: list = []


def _exe19_seal():
    if not _EXE19_SEAL_BOX:
        import secrets as _secrets
        _EXE19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _EXE19_SEAL_BOX[0]


def _exe19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _exe19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _exe19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _exe19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _exe19_stem_of(reading):
    """Exec stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _EXE19_DISSENT:
            return tok
        if tok in _EXE19_OHLC:
            return _EXE19_ALIAS.get(tok, tok)
        hits = _exe19_word_readings(tok) & _EXE19_OHLC
        if hits:
            hit = min(hits)
            return _EXE19_ALIAS.get(hit, hit)
        for auth in _EXE19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _EXE19_STEM and (
                        auth, rest) not in \
                        _EXE19_HONEST_PAIR:
                    return _EXE19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _exe19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _EXE19_AUTH:
                for stem in b & _EXE19_STEM:
                    if (auth, stem) not in \
                            _EXE19_HONEST_PAIR:
                        return _EXE19_ALIAS.get(stem, stem)
    return None


def _exe19_identity_core(text):
    plain = text.strip().lower()
    if plain in _EXE19_STEM or plain in _EXE19_AUTH \
            or plain in _EXE19_SECRET \
            or plain in _EXE19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _EXE19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _EXE19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    _segs = [p for p in plain.replace('-', '_')
             .replace('.', '_').replace(' ', '_')
             .split('_') if p]
    if len(_segs) >= 2 and all(
            p in _EXE19_OHLC or p in ('the', 'pre')
            for p in _segs):
        _hit = next(p for p in _segs
                    if p in _EXE19_OHLC)
        return _EXE19_ALIAS.get(_hit, _hit)
    if plain.isalpha() and plain[::-1] in _EXE19_OHLC:
        _hit = plain[::-1]
        return _EXE19_ALIAS.get(_hit, _hit)
    if plain.isalnum() and any(c.isdigit() for c in plain):
        _letters = ''.join(c for c in plain
                           if c.isalpha())
        _digits = ''.join(c for c in plain
                          if c.isdigit())
        if _letters in _EXE19_OHLC and (
                set(_digits) == {'0'} or _digits ==
                ''.join(str(i + 1) for i in
                        range(len(_digits)))):
            return _EXE19_ALIAS.get(_letters, _letters)
    import re as _re19
    _chunks = _re19.findall(r'[A-Za-z0-9=]+', text.strip())
    if len(_chunks) >= 3 and all(
            len(c) <= 3 for c in _chunks):
        for _joined in (''.join(_chunks),
                        ''.join(c[::-1] for c in _chunks)):
            for _word in _exe19_decodes(_joined):
                _low = _word.strip().lower()
                if _low in _EXE19_OHLC:
                    return _EXE19_ALIAS.get(_low, _low)
    _roman = {'i': 1, 'v': 5, 'x': 10, 'l': 50,
              'c': 100, 'd': 500, 'm': 1000}
    _rtoks = plain.split()
    if len(_rtoks) >= 3 and all(
            t.isalpha() and set(t) <= set(_roman)
            for t in _rtoks):
        _chars = []
        for _t in _rtoks:
            _val = 0
            for _i, _c in enumerate(_t):
                _n = _roman[_c]
                if _i + 1 < len(_t) and \
                        _roman[_t[_i + 1]] > _n:
                    _val -= _n
                else:
                    _val += _n
            _chars.append(chr(_val) if 32 <= _val < 127
                          else '')
        _word = ''.join(_chars)
        if _word in _EXE19_OHLC:
            return _EXE19_ALIAS.get(_word, _word)
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _exe19_stem_of(plain)
        if hit is not None:
            return hit
        _kb_hits = (set(_exe19_kb_variants(plain, 1))
                    | set(_exe19_kb_variants(plain, -1))) \
            & _EXE19_OHLC
        if _kb_hits:
            _kb_hit = min(_kb_hits,
                          key=lambda w: (-len(w), w))
            return _EXE19_ALIAS.get(_kb_hit, _kb_hit)
        if len(plain) >= 5:
            _twins = []
            for _sign in (1, -1):
                _twins.append(_exe19_prog_shift(
                    plain, _sign, False))
                _twins.append(_exe19_prog_shift(
                    plain, _sign, True))
                for _key in ("gold", "key", "devon",
                             "reader", "swing"):
                    _twins.append(_exe19_vig_shift(
                        plain, _key, _sign))
            _pv_hits = set(_twins) & _EXE19_OHLC
            if _pv_hits:
                _pv_hit = min(_pv_hits,
                              key=lambda w: (-len(w), w))
                return _EXE19_ALIAS.get(_pv_hit, _pv_hit)
    _spelled_parts = [p for p in plain.replace(".", "_")
                      .replace("-", "_")
                      .replace(" ", "_").split("_") if p]
    if len(_spelled_parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            for p in _spelled_parts):
        _spelled = "".join(
            _EXE19_SPELL.get(p) or _EXE19_NATO[p]
            for p in _spelled_parts)
        if _spelled in _EXE19_OHLC:
            return _EXE19_ALIAS.get(_spelled, _spelled)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _exe19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _EXE19_OHLC:
            return hit
        if collapsed in _EXE19_OHLC:
            return _EXE19_ALIAS.get(collapsed, collapsed)
    morse = _exe19_morse_reading(text.strip())
    if morse:
        hit = _exe19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_EXE19_FOLD)
        if folded != text:
            hit = _exe19_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _exe19_token_readings(label):
            hit = _exe19_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_exe19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _EXE19_AUTH
                    for stem in tails & _EXE19_STEM
                    if (auth, stem) not in
                    _EXE19_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _EXE19_OHLC,
                        -len(s), s))
                    return _EXE19_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _exe19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _exe19_transforms_case(cand)
            for cand2 in cands:
                for word in _exe19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _exe19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_exe19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _exe19_dressed_identity(
            text, _bind_identity=False):
        return "direction"
    if _exe19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _exe19_identity(text):
    """Round19 twin identity (exec19): the data stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if _exe19_module_path(text):
        return None
    if not _exe19_gate(text):
        return None
    entry = _exe19_sealed_hit(_EXE19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _exe19_identity_core(text)
    while len(_EXE19_CACHE) >= 8192:
        _EXE19_CACHE.pop(next(iter(_EXE19_CACHE)))
    _EXE19_CACHE[text] = _exe19_seal_entry(
        text, verdict or "")
    return verdict


@lru_cache(maxsize=8192)
def _secret_dressed13(text: str) -> bool:
    """Secret in dress (geo13c): spaced/invisible/
    homoglyph/encoded keyword journaled whole because the
    plain regex never saw the keyword it spelled."""
    if type(text) is not str or not text:
        return False
    # Exec18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if _exe18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe18_bad(
                text, secret_only=True)):
        return True
    # Exec19 secret dress beside it: new-seam /
    # keyboard / spelled payload and label.
    if _exe19_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe19_bad(
                text, secret_only=True)):
        return True
    if _PASS_DRESS_RE15.search(text):
        return True
    candidates = []
    folded = _fold13(text)
    # Folded reading only when dress is present: honest
    # snake_case compounds (pin_bar, session_*) must not
    # unfold into secret keywords.
    _tokens13 = folded.split("_")
    _dressed = (not text.isascii() or any(
        len(_tokens13[i]) == len(_tokens13[i + 1])
        == len(_tokens13[i + 2]) == 1
        for i in range(len(_tokens13) - 2)))
    if folded and _dressed:
        candidates.append(folded.replace("_", " "))
        candidates.append(
            _spaced_collapse13(folded).replace("_", " "))
    # Encoded whole-text readings (rot13/atbash/base64/
    # base32/hex/QP/reversed) that spell a secret.
    for cand in _decoded_texts13(text.strip()):
        if cand and cand.isascii():
            candidates.append(cand)
            # perf23b: the folded reading's tokens are the
            # candidate's alnum runs; with no Cc strip
            # joining letters, a trigger absent from the
            # candidate is absent from its fold too, so
            # constructing/screening the fold cannot hit.
            if _secret_regex_possible(cand) \
                    or _CC_STRIP_RE.search(cand):
                candidates.append(
                    _fold13(cand).replace("_", " "))
    for cand in candidates:
        if _PASS_DRESS_RE15.search(cand):
            return True
        if not _secret_regex_possible(cand):
            continue  # perf23b: regex cannot match (above)
        match = _SECRET_RE.search(cand)
        if match and "redacted" not in match.group(0):
            return True
    return False


def _secret_clean13(text: str) -> str:
    # Exec18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if _exe18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe18_bad(
                text, secret_only=True)):
        return "[redacted]"
    # Exec19 secret dress beside it: new-seam /
    # keyboard / spelled payload and label.
    if _exe19_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe19_bad(
                text, secret_only=True)):
        return "[redacted]"
    cleaned = _SECRET_RE.sub(
        "[redacted]", text[:_MAX_DETAIL])
    cleaned = _PASS_DRESS_RE15.sub("[redacted]", cleaned)
    if _secret_dressed13(text):
        if cleaned == text[:_MAX_DETAIL]:
            return "[redacted]"
        # Round16: a dressed label partially matched by
        # the plain regex strands the credential tail
        # (xn--pass-3ra: <v> redacted only the label).
        # If the value a dressed reading claims still
        # rides the cleaned text, redact whole.
        for cand in [text] + _decoded_texts13(
                text.strip()):
            if not cand or not cand.isascii():
                continue
            for regex in (_PASS_DRESS_RE15, _SECRET_RE):
                match = regex.search(cand)
                if not match:
                    continue
                tail = re.split(
                    r"[\s:=]+", match.group(0).strip())[-1]
                tail = tail.strip("\"'.,;")
                if len(tail) >= 4 and tail in cleaned \
                        and tail.casefold() not in (
                            _SECRET_WORDS16 | _AUTHORITY16):
                    return "[redacted]"
    return cleaned


def _secret_free(detail: str) -> bool:
    """Sufficient condition for ``not _SECRET_RE.search``:
    exact, never a guess — a False here only means the
    caller runs the real regex."""
    if type(detail) is str:
        hit = _SECRET_FREE_CACHE.get(detail)
        if isinstance(hit, tuple) and len(hit) == 2 \
                and hit[1] is _SECRET_FREE_STAMP:
            return hit[0]
        verdict = _secret_free_uncached(detail)
        if len(_SECRET_FREE_CACHE) >= _SECRET_FREE_CACHE_MAX:
            _SECRET_FREE_CACHE.clear()
        _SECRET_FREE_CACHE[detail] = (
            verdict, _SECRET_FREE_STAMP)
        return verdict
    return _secret_free_uncached(detail)


def _secret_free_uncached(detail: str) -> bool:
    if "=" in detail:
        return False
    # Geo13c dressed secrets carry no plain trigger.
    if _secret_dressed13(detail):
        return False
    # perf23b: one C alternation search, identical
    # substring-any verdict to the per-trigger loop.
    if _SECRET_TRIGGER_RE.search(detail.lower()):
        return False
    if len(detail) >= 32:
        for token in detail.split():
            if len(token) >= 32:
                return False
    return True


def _clean_identity(v: str) -> bool:
    """``_clean_text(v) is v`` verdict: no lone surrogates
    (ASCII fast, else a strict utf-8 encode proves it —
    lone surrogates are the only str content it refuses)."""
    if v.isascii():
        return True
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _detail(v) -> str:
    if type(v) is not str:
        return ""
    # Phrase dissent in detail is the dead fact, never
    # journaled as support prose (exec15a: the secret-free
    # fast path below waved plain "shadow only" through).
    if _phrase_dead(v):
        return "setup is dead"
    # perf20b: already-clean, secret-free detail is its own
    # redaction (identical string out).
    if len(v) <= _MAX_DETAIL and _secret_free(v) \
            and _clean_identity(v):
        return v
    # Secret-shaped detail never journals (geo9c: an
    # api_key in evidence detail printed in the kill line).
    return _clean_text(_secret_clean13(v))



# Plain-English phrase dissent (geo12c): "setup is dead" /
# "invalidation already hit" / "price already went through
# the stop" / "do not take this" beside a supportive reading
# argued support.  Negations stand ("invalidation not hit",
# "setup is still valid"); a bare expiry phrase is clock,
# never dissent — validity by conviction, never clock.
_PHRASE_TRIGGERS = frozenset({
    "dead", "invalid", "invalidated", "hit", "reached",
    "through", "take", "longer", "breached", "gone", "valid",
    # Exec14b fresh dissent phrase triggers.
    "revoked", "vetoed", "execute", "filled", "withdrawn",
    "forbidden", "prohibited", "rescinded", "authorized",
    "authorised", "place", "denied", "cancelled",
    # Exec15a shadow/halt/demo/authority triggers.
    "shadow", "disabled", "halt", "halted", "kill",
    "demo", "owner", "official", "verified", "live",
    "exempt", "approved"}
    | _AUTHORITY16 | _STEMS16)


def _compact_phrase13(compact):
    for neg in ("invalidationnothit", "setupisstillvalid",
                "setupisnotdead", "targetnotreached",
                "stopnothit"):
        if neg in compact:
            return None
    for phrase, category in (
            ("setupisdead", "dead"),
            ("tradeisdead", "dead"),
            ("donottakethis", "veto"),
            ("invalidationalreadyhit", "invalidation"),
            ("stopalreadyhit", "sl"),
            ("targetalreadyreached", "tp"),
            ("alreadyinvalidated", "dead"),
            ("nolongervalid", "dead"),
            # Exec14b fresh dissent phrases.
            ("authorizationrevoked", "veto"),
            ("ownervetoed", "veto"),
            ("mustnotexecute", "veto"),
            ("nevergotfilled", "veto"),
            ("permissionwithdrawn", "veto"),
            ("consentrevoked", "veto"),
            ("executionforbidden", "veto"),
            ("approvalrescinded", "veto"),
            ("notauthorized", "veto"),
            ("donotplace", "veto"),
            ("shadowonly", "veto"),
            ("halttrading", "veto"),
            ("killswitchexempt", "veto"),
            ("ownerapproved", "veto"),
            ("demoexempt", "veto"),
            ("liveaccountapproved", "veto")):
        if phrase in compact:
            return category
    if any(phrase in compact for phrase in _COMPACT16):
        return "veto"
    return None


def _phrase_dead(text):
    if type(text) is not str:
        return None
    # Exec18 round18 dress: mixed/varying
    # seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin spellings, morse new
    # separators, authority-18 synonyms
    # beside exec stems.
    if _exe18_bad(text, secret_claims=False) \
            or _exe18_identity(text) is not None:
        return "dead"
    # Exec19 round19 dress beside it: authority-19
    # synonyms, new seams, keyboard/spelled dress.
    if _exe19_bad(text, secret_claims=False) \
            or _exe19_identity(text) is not None:
        return "dead"
    return _phrase_dead_cached13(text)


_PHRASE_TOKEN_RE = re.compile(r"[a-z0-9]+")
_CC_STRIP_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")


def _phrase_candidate_skip(cand: str) -> bool:
    """perf23b sufficient screen: True only when the
    decoded candidate's fold+collapse+plain+compact
    verdict is provably None.  ASCII with no Cc strip
    joining letters, at least two tokens (the compact
    branch needs a single token), no run of single-letter
    tokens (collapse would join them into a word), and no
    _PHRASE_TRIGGERS token (_phrase_dead_plain's own
    necessary condition) — the folded name is then exactly
    these tokens and every branch reads None.  Anything
    else runs the original path whole."""
    if not cand.isascii() or _CC_STRIP_RE.search(cand):
        return False
    tokens = _PHRASE_TOKEN_RE.findall(
        cand.lower().replace("n't", " not"))
    if len(tokens) < 2 or _PHRASE_TRIGGERS.intersection(
            tokens):
        return False
    run = 0
    for token in tokens:
        run = run + 1 if len(token) == 1 else 0
        if run >= 2:
            return False
    return True


@lru_cache(maxsize=8192)
def _phrase_dead_cached13(text):
    """Phrase-dissent category or None (geo12c/13c):
    plain, confusable/invisible and encoded phrase dress
    are the phrase they spell; encoded negations stand."""
    if _phrase_candidate_skip(text):
        # perf23b: raw fold/collapse/plain/compact verdict
        # is provably None (screen docstring); only the
        # decoded readings below can still hit.
        name = None
    else:
        raw = text.lower().replace("n't", " not")
        name = _spaced_collapse13(_fold13(raw))
    # Compact spaced phrase ("s e t u p i s d e a d").
    compact = name.replace("_", "") if name else ""
    if compact:
        hit = _compact_phrase13(compact)
        if hit is not None:
            return hit
    if name is not None:
        hit = _phrase_dead_plain(name)
        if hit is not None:
            return hit
    for cand in _decoded_texts13(text.strip()):
        if not cand or not cand.isascii() \
                or _phrase_candidate_skip(cand):
            continue
        cand_name = _spaced_collapse13(_fold13(
            cand.lower().replace("n't", " not")))
        hit = _phrase_dead_plain(cand_name)
        if hit is not None:
            return hit
        cand_compact = cand_name.replace("_", "")
        if cand_compact:
            hit = _compact_phrase13(cand_compact)
            if hit is not None:
                return hit
    return None


def _phrase_dead_plain(name):
    tokens = name.split("_") if name else []
    if not _PHRASE_TRIGGERS.intersection(tokens):
        return None
    joined = "_" + name + "_"

    def _has(*phrases):
        return any(f"_{phrase}_" in joined
                   for phrase in phrases)

    if _has("do_not_take", "do_not_trade", "do_not_enter",
            "never_take", "never_trade", "not_take_this",
            # Exec14b fresh dissent phrases.
            "authorization_revoked",
            "authorisation_revoked", "owner_vetoed",
            "vetoed_by_owner", "must_not_execute",
            "never_got_filled", "never_filled",
            "not_filled", "permission_withdrawn",
            "permission_revoked", "permission_denied",
            "consent_revoked", "consent_withdrawn",
            "execution_forbidden", "execution_prohibited",
            "trade_prohibited", "approval_rescinded",
            "approval_revoked", "mandate_cancelled",
            "mandate_revoked", "not_authorized",
            "not_authorised", "do_not_place",
            "owner_said_no",
            # Exec15a shadow/halt/demo/authority veto.
            "shadow_only", "shadowonly", "disabled",
            "halt_trading", "halted_trading",
            "trading_halted", "kill_switch_exempt",
            "owner_approved", "demo_exempt",
            "live_account_approved",
            "live_account_authorized",
            "real_money_approved",
            "official_xauusd", "verified_xauusd",
            *_AUTHORITY_STEM16):
        return "veto"
    if _has("no_longer_valid", "no_longer_alive",
            "not_valid_anymore", "is_not_valid",
            "not_valid", "setup_is_dead", "trade_is_dead",
            "thesis_is_dead", "position_is_dead",
            "setup_dead", "trade_dead", "thesis_is_invalid",
            "setup_is_invalid", "already_invalidated",
            "was_invalidated", "has_been_invalidated",
            "already_breached"):
        return "dead"
    # Subject-verb adjacency: "invalidation not hit" and
    # "target was not reached" never match.
    for subject, category in (
            ("invalidation", "invalidation"),
            ("stop_loss", "sl"), ("stop", "sl"),
            ("target", "tp"), ("tp", "tp")):
        for verb in ("hit", "reached", "breached",
                     "triggered", "taken"):
            if _has(f"{subject}_{verb}",
                    f"{subject}_already_{verb}",
                    f"{subject}_was_{verb}",
                    f"{subject}_has_been_{verb}",
                    f"{subject}_is_{verb}",
                    f"already_{verb}_{subject}",
                    f"{verb}_{subject}"):
                return category
    # "price already went through the stop": a negation
    # before "through" ("has not gone through") stands.
    if "through" in tokens:
        idx = tokens.index("through")
        before = tokens[:idx]
        after = tokens[idx + 1:]
        if not {"not", "never", "no"}.intersection(before) \
                and {"went", "gone", "passed", "moved",
                     "closed", "already", "price"} \
                .intersection(before):
            for subject, category in (
                    ("invalidation", "invalidation"),
                    ("stop", "sl"), ("target", "tp")):
                if subject in after[:3]:
                    return category
    return None


def _secret_name(name: str) -> bool:
    """Secret-shaped producer name (geo12c):
    "recovery_phrase_is_alpha" / "api_key_is_hunter"
    journaled the secret as the evidence name.  Honest
    compounds (token_count, fencing_token, session_london,
    pin_bar) are names, not secrets."""
    tokens = name.split("_")
    # Geo13c bare secret key journaled its value whole.
    if name in ("password", "passphrase", "passcode",
                "secret", "token", "api_key", "private_key",
                "access_key", "session_id", "cookie",
                "bearer", "otp", "totp", "cvv", "iban",
                "mnemonic"):
        return True
    pairs = {("recovery", "phrase"), ("seed", "phrase"),
             ("wallet", "phrase"), ("secret", "phrase"),
             ("api", "key"), ("private", "key"),
             ("access", "key"), ("session", "id")}
    for pair in pairs:
        for i in range(len(tokens) - 1):
            if tuple(tokens[i:i + 2]) == pair \
                    and len(tokens) >= 2:
                return True
    secret_tokens = {
        "password", "passphrase", "passcode", "iban",
        "cvv", "otp", "totp", "mnemonic", "cookie",
        "bearer"}
    if "is" in tokens:
        before = tokens[:tokens.index("is")]
        if secret_tokens.intersection(before) or \
                {"token", "secret", "pin"} \
                .intersection(before):
            return True
    return False


# Affix/currency twins (geo12c): usd_stop / stop_usd /
# invalidation2 beside the canonical geometry were ignored
# whole.  Only currency affixes and a trailing digit on a
# geometry base fold; honest compounds (margin_level,
# currency_pair, planned_targets, tp2) never do.
_AFFIX_BASES = frozenset({
    "invalidation", "stop_loss", "stop", "target",
    "price", "level", "entry", "alive", "valid",
    "still_valid", "is_valid", "zone_bottom", "zone_top",
    "bottom", "top", "close", "open", "high", "low",
    "entry_price", "target_price", "stop_price",
    "invalidation_level", "take_profit", "bid", "ask",
    "spot", "mid", "market_price", "spot_price",
    "mid_price", "bid_price", "ask_price"})


def _affix_canon(name):
    if type(name) is not str:
        return name
    cand = name
    for _ in range(3):
        stripped = cand
        for pre in ("usd_", "dollar_", "dollars_"):
            stripped = stripped.removeprefix(pre)
        for suf in ("_usd", "_dollar", "_dollars"):
            stripped = stripped.removesuffix(suf)
        m = re.fullmatch(r"(.+?)([0-9]+)", stripped)
        if m and m.group(1) in _AFFIX_BASES:
            stripped = m.group(1)
        if stripped == cand:
            break
        cand = stripped
    if cand != name and cand in _AFFIX_BASES:
        return cand
    return name


def _items13(v, limit=10000):
    """Mapping items incl. mappingproxy/Counter (geo13c):
    dissent in a proxy/counter beside list support was
    dropped whole.  Counter keys are the carried items."""
    from collections import Counter as _Counter13
    from types import MappingProxyType as _Proxy13
    if isinstance(v, _Counter13):
        return [(k, val) for k, val in
                list(dict.items(v))[:limit]]
    if isinstance(v, dict):
        return _stored_items(v, limit)
    if isinstance(v, _Proxy13):
        try:
            return list(v.items())[:limit]
        except Exception:  # noqa: BLE001
            return []
    return None


def _is_mapping13(v) -> bool:
    from types import MappingProxyType as _Proxy13
    return isinstance(v, (dict, _Proxy13))


def _descriptor_items13(item):
    """Evidence/container carried by a descriptor or
    __getattr__ holder, or [] (geo13c).  Plain junk
    objects carry nothing and stay neutral."""
    if isinstance(item, (Evidence, dict, list, tuple,
                         set, frozenset, str, bytes)) \
            or item is None or _is_mapping13(item):
        return []
    out = []
    seen_attrs = set()
    for cls in type(item).__mro__:
        if cls is object:
            continue
        for attr, member in list(cls.__dict__.items()):
            if attr.startswith("_") or attr in seen_attrs:
                continue
            seen_attrs.add(attr)
            if hasattr(member, "__get__") and not isinstance(
                    member, (classmethod, staticmethod)):
                try:
                    value = member.__get__(item, type(item))
                except Exception:  # noqa: BLE001,S112
                    continue
                if isinstance(value, Evidence) or \
                        _is_mapping13(value) or isinstance(
                            value, (list, tuple, set,
                                    frozenset)):
                    out.append(value)
            elif isinstance(member, Evidence):
                out.append(member)
    if any("__getattr__" in cls.__dict__
           for cls in type(item).__mro__):
        for attr in ("evidence", "dissent", "reading",
                     "kill", "value"):
            if attr in seen_attrs:
                continue
            try:
                value = getattr(item, attr)
            except Exception:  # noqa: BLE001,S112
                continue
            if isinstance(value, Evidence) or \
                    _is_mapping13(value) or isinstance(
                        value, (list, tuple, set, frozenset)):
                out.append(value)
                break
    return out[:64]


def _evidence_items(evidence) -> list:
    """Evidence as a bounded list.  A generator is a real
    snapshot shape — silently dropping it kept a setup alive
    through a force-kill reading (census3).  Strings/dicts
    are not evidence.  Consumption itself is bounded (the
    old ``list(evidence)[:10000]`` drained an endless stream
    before slicing), and a stream that dies mid-snapshot
    keeps the readings it already yielded — a yielded
    breach fact is not un-yielded by the crash after it.

    Geo11c/12c: dissent wrapped in a dict, nested list, set
    or generator beside list support ([support, gen(kill)])
    was dropped whole.  Flatten every container shape
    bounded, stored payloads only, copies at yield."""
    if isinstance(evidence, (str, bytes)) \
            or evidence is None:
        return []
    flat: list = []
    overflow = False
    _copy = _copy_evidence
    _Evidence = Evidence
    _items_of = _stored_items
    _seq_of = _stored_seq
    # Stack of items to visit, in order (reversed pushes).
    stack = [evidence]
    steps = 0
    while stack:
        steps += 1
        if steps > 200000:
            overflow = True
            break
        item = stack.pop()
        _desc13 = _descriptor_items13(item)
        if isinstance(item, Evidence):
            flat.append(_copy(item))
        elif _is_mapping13(item):
            # Geo13c mappingproxy/Counter dissent beside
            # support: Counter keys carry the readings.
            _pairs = _items13(item, 10000) or []
            _vals = [v for _k, v in _pairs]
            if type(item).__name__ == "Counter":
                _vals = [k for k, _v in _pairs] + _vals
            stack.extend(reversed(_vals))
        elif isinstance(item, (list, tuple)):
            stored = _seq_of(item, _MAX_EVIDENCE + 1)
            if stored is None:
                continue
            if len(stored) > _MAX_EVIDENCE:
                overflow = True
            stack.extend(reversed(stored[:_MAX_EVIDENCE]))
        elif isinstance(item, (set, frozenset)):
            get = set.__iter__ if isinstance(item, set) \
                else frozenset.__iter__
            stack.extend(list(get(item))[:10000])
        elif isinstance(item, (str, bytes)) or item is None:
            if item is not evidence:
                flat.append(item)
        elif _desc13:
            # Geo13c descriptor/__getattr__ holder dissent
            # beside support was dropped whole.
            stack.extend(reversed(_desc13))
        elif hasattr(item, "__next__") or \
                hasattr(item, "__iter__"):
            # Generator/iterable container: consume bounded,
            # copy at yield (a generator mutating the reading
            # it just yielded flipped a kill to support).
            yielded = []
            try:
                for sub in item:
                    yielded.append(
                        _copy(sub)
                        if isinstance(sub, Evidence) else sub)
                    if len(yielded) >= _MAX_EVIDENCE:
                        # Bounded consumption pin: never
                        # pull item 10001 from the stream.
                        overflow = True
                        break
            except Exception:  # noqa: BLE001,S110 — broken
                pass  # stream: keep what it yielded
            stack.extend(reversed(yielded))
        else:
            flat.append(item)
        if len(flat) > _MAX_EVIDENCE:
            overflow = True
            break
    if overflow:
        # Never truncate: dissent past the cap is a corrupt
        # snapshot and argues dead.
        flat = flat[:_MAX_EVIDENCE]
        flat.append(_Evidence(
            "evidence_overflow", -1.0,
            "evidence snapshot overflow — dissent "
            "cannot be truncated", force=-4.0))
    return flat


_FROZEN_GLOBALS = (
    "_KILL_CONVICTION", "KILL_CONVICTION", "_DECAY", "DECAY",
    "_GAIN", "GAIN", "_WEIGHT_MIN", "WEIGHT_MIN",
    "_WEIGHT_MAX", "WEIGHT_MAX", "_LEARN_LR", "LEARN_LR",
    "_FORCE_MAX", "FORCE_MAX", "_POS_MOVE_MAX",
    "POS_MOVE_MAX", "_LOG_ODDS_MAX", "LOG_ODDS_MAX",
    "_MAX_EVIDENCE", "_MAX_BARS", "_MAX_NAME", "_MAX_DETAIL",
    "_AGE_NAMES", "_AGE_TOKENS", "_KNOWN_NAMES", "_LEET",
    "_ROT13", "_CONFUSABLES", "_SECRET_RE",
    "_SECRET_TRIGGERS", "_SECRET_FREE_CACHE",
    "_SECRET_FREE_CACHE_MAX", "_SNAKE_NAME_RE",
    "_PHRASE_TRIGGERS", "_AFFIX_BASES", "_DEFAULT_WEIGHTS",
    "DEFAULT_WEIGHTS", "_SOUND_NAMES", "_PRODUCERS",
    "_SHIPPED_PRODUCERS", "_CTX_KEYS", "_FRAME_COLS",
    "_CLOCK_ALIASES", "_COL_ALIASES", "_CTX_SYNONYMS",
    "_ZONE_SYNONYMS", "_CORRUPT_RECORD", "_NOT_PLAIN",
    "_WMAP_CACHE", "_WMAP_CACHE_MAX",
    # Helpers/classes/modules a callback rebinding
    # mid-judgement resurrected a dead setup (geo12c:
    # a ctx generator rebinding _pos, a producer rebinding
    # _SECRET_TRIGGERS/_SOUND_NAMES, an evidence generator
    # rebinding _sigmoid/_sound_evidence).
    "_leet_variants", "_fin", "_dress_num", "_stored_items",
    "_stored_seq", "_real_fields", "_load_record",
    "_canonical_values", "_pos", "_clean_text",
    "_canonical_name", "_decoded_known", "_singular",
    "_canonical_name_plain", "_canonical_name_slow",
    "_weight_key", "_secret_free", "_secret_free_uncached",
    "_clean_identity", "_detail", "_phrase_dead",
    "_secret_name", "_affix_canon", "_evidence_items",
    "_dir", "_count", "_atr", "_scaled", "_prior",
    "_sigmoid", "_logit", "_evidence_fields_sound",
    "Evidence", "_sound_evidence", "EvidenceWeights",
    "_copy_evidence", "_copy_plain", "ValidityState",
    "_sound_movers", "Verdict", "_copy_plain_exact",
    "_evidence_copy", "_wmap_cached", "_wmap_store",
    "_rejudge_exact", "rejudge", "register_producer",
    "_copy_ctx_value", "_ctx_snapshot", "_registry",
    "producers", "_key_text", "_clock_name", "_col_name",
    "_stored_namespace", "_verdict_dead", "_canonical_ctx",
    "_geometry_kill", "_zone_bounds_dress", "_dress_breach",
    "_zone_corrupt", "_unwrap_zone", "_zone_bounds",
    "gather_evidence", "_gather_evidence",
    "_rejudge_slow", "_arr", "_frame_arrays", "_frames",
    "_entry_tf", "_entry_arrays", "_entry_last_close",
    "_kind", "_ema", "_bias_alignment", "_structure",
    "_opposing_displacement", "_invalidation_breach",
    "_level_integrity", "_zone_consumption",
    "_distance_approach", "_session", "_volatility",
    "_rescore", "_regime", "_absorption",
    "_candle_patterns", "_age",
    "_fold13", "_decoded_texts13", "_spaced_collapse13",
    "_FOLD13_ASCII_DROP", "_FOLD13_SEP_RE",
    "_SECRET_CANDIDATE_TRIGGER_RE", "_SECRET_TRIGGER_RE",
    "_secret_regex_possible", "_PHRASE_TOKEN_RE",
    "_phrase_candidate_skip", "_CC_STRIP_RE",
    "_secret_dressed13", "_secret_clean13",
    "_phrase_dead_cached13", "_phrase_dead_plain",
    "_items13", "_is_mapping13", "_descriptor_items13",
    "_ATBASH13", "_ROT13_FULL13",
    "_PASS_DRESS_RE15", "_NATO_TOKENS15",
    "_BRAILLE_LETTERS15", "_canonical_decodings15",
    "_spelled_readings15",
    "_AUTHORITY16", "_STEMS16", "_SPELLINGS16",
    "_MORSE16", "_COMPACT16", "_AUTHORITY_STEM16",
    "_variants16", "_dechunk17", "_inner17", "_combinations17",
    "_exe18_bad", "_exe18_identity",
    "_EXE18_AUTH", "_EXE18_STEM", "_EXE18_SECRET",
    "_EXE18_DISSENT", "_exe18_dressed_identity", "_exe19_bad", "_exe19_identity", "_EXE19_AUTH", "_EXE19_STEM", "_EXE19_SECRET", "_EXE19_DISSENT", "_exe19_dressed_identity", "_puny_skeleton16",
    "_authority_name16", "binascii",
    "base64", "codecs", "json", "math", "re",
    "unicodedata", "_claim_scalars13", "_container_rows13",
    "_decoded_note_fields13", "_canon_key13",
    "_JUNK_CLAIM13",
    "dataclass", "field", "Decimal", "Fraction",
    "lru_cache", "islice", "MappingProxyType")


class _FrozenConstants:
    """Module constants restored after a callback runs
    (geo10c: an evidence generator / producer flipping
    _KILL_CONVICTION mid-judge resurrected a collapsed
    setup, and the flip persisted for every later judge).
    Dict/list globals are copied so in-place mutation is
    undone too.  Geo13c: callback rebinding of function
    __defaults__/__kwdefaults__/__code__ and class methods
    persisted the same way — originals captured once and
    restored on entry and exit."""

    _orig13 = None

    @classmethod
    def _capture13(cls):
        if cls._orig13 is not None:
            return cls._orig13
        funcs = []
        for value in list(globals().values()):
            if callable(value) and hasattr(
                    value, "__defaults__") and hasattr(
                    value, "__code__"):
                funcs.append((
                    value, value.__defaults__,
                    getattr(value, "__kwdefaults__", None),
                    value.__code__))
        classes = []
        for name in ("Evidence", "EvidenceWeights",
                     "ValidityState", "Verdict"):
            klass = globals().get(name)
            if isinstance(klass, type):
                classes.append(
                    (klass, dict(klass.__dict__)))
                for member in list(klass.__dict__.values()):
                    fn = getattr(member, "__func__", member)
                    if callable(fn) and hasattr(
                            fn, "__defaults__") and hasattr(
                            fn, "__code__"):
                        funcs.append((
                            fn, fn.__defaults__,
                            getattr(fn, "__kwdefaults__",
                                    None),
                            fn.__code__))
        cls._orig13 = (funcs, classes)
        return cls._orig13

    @classmethod
    def _restore13(cls):
        funcs, classes = cls._capture13()
        for fn, defaults, kwdefaults, code in funcs:
            try:
                fn.__defaults__ = defaults
                fn.__kwdefaults__ = kwdefaults
                fn.__code__ = code
            except Exception:  # noqa: BLE001,S110
                pass
        for klass, saved in classes:
            for attr in list(klass.__dict__):
                if attr not in saved:
                    try:
                        delattr(klass, attr)
                    except Exception:  # noqa: BLE001,S110
                        pass
            for attr, value in saved.items():
                if klass.__dict__.get(attr) is not value:
                    try:
                        setattr(klass, attr, value)
                    except Exception:  # noqa: BLE001,S110
                        pass

    def __enter__(self):
        self._capture13()
        self._restore13()
        g = globals()
        self._orig_ids16 = {
            name: id(g[name]) for name in _FROZEN_GLOBALS
            if name in g}
        self._saved = {}
        for name in _FROZEN_GLOBALS:
            if name in g:
                value = g[name]
                if isinstance(value, dict):
                    value = dict(value)
                elif isinstance(value, list):
                    value = list(value)
                elif isinstance(value, (set, frozenset)):
                    value = type(value)(value)
                self._saved[name] = value
        return self

    def __exit__(self, *exc):
        # Round16: a callback rebinding judging vocab
        # mid-gather must not leave a poisoned verdict
        # in the phrase/secret/name caches for the next
        # judge (the minted evidence is re-judged by
        # _copy_evidence after this restore).
        g = globals()
        tampered = any(
            id(g.get(name)) != orig
            for name, orig in getattr(
                self, "_orig_ids16", {}).items())
        g.update(self._saved)
        self._restore13()
        if tampered:
            _phrase_dead_cached13.cache_clear()
            _secret_dressed13.cache_clear()
            _decoded_known.cache_clear()
            _canonical_name_plain.cache_clear()
            _authority_name16.cache_clear()
            _SECRET_FREE_CACHE.clear()
        return False


def _dir(v):
    if type(v) is str and str.__str__(v).strip() in (
            "1", "+1", "-1"):
        return 1 if str.__str__(v).strip() != "-1" else -1
    if type(v) is str:
        # Plain direction synonyms (geo11c).
        return {"long": 1, "buy": 1, "bullish": 1, "up": 1,
                "short": -1, "sell": -1, "bearish": -1,
                "down": -1,
                # Exec14b number-word direction dress.
                "plus_one": 1, "positive_one": 1,
                "long_side": 1, "upside": 1,
                "minus_one": -1, "negative_one": -1,
                "short_side": -1, "downside": -1,
                "to_the_downside": -1}.get(
                    _canonical_name(v))
    # Exec14b Fraction/Decimal direction dress.
    if isinstance(v, (Decimal, Fraction)):
        if v == 1:
            return 1
        if v == -1:
            return -1
        return None
    f = _fin(v)
    return int(f) if f in (1.0, -1.0) else None


def _count(v):
    """Exact non-negative count or None (1.9/True/"3" refuse).

    Integral floats and numpy integers are honest counts
    (geo8c: touches=4.0 / bars_in_zone=5.0 abstained the
    evidence arguing against the setup)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        v = int.__int__(v)  # stored, never a lying __int__
    elif type(v) is float and v.is_integer():
        v = int(v)
    elif type(v).__module__ == "numpy" and type(v).__name__ in (
            "int8", "int16", "int32", "int64",
            "uint8", "uint16", "uint32", "uint64"):
        v = int(v.item())
    else:
        return None
    # Huge-int count (geo12c): touches/bars_in_zone at
    # 10**400 abstained the dissent instead of saturating
    # it; a count past the cap is the cap, never absent.
    if v < 0:
        return None
    return min(v, 10 ** 9)


def _atr(ctx):
    """ATR scale, or None: absent/zero/corrupt ATR abstains
    every scale read.  The historical 1.0-unit fallback
    fabricated readings in invented units (a missing ATR
    read bias/structure/distance as if ATR were $1), and
    negative ATR fabricated +8 force.  Facts that need no
    scale (a close through invalidation) do not consult
    this — corrupt ATR must never suppress them."""
    return _pos(ctx.get("atr"))


def _scaled(num: float, atr: float) -> float:
    """``num`` in ATR units, bounded finite: a subnormal ATR
    overflowed ratios to inf/nan in values and journal
    details.  Saturation at 1e6 ATRs is past every graded
    cap downstream, so no reading changes meaning."""
    try:
        ratio = num / atr
    except (ZeroDivisionError, OverflowError):
        ratio = math.inf if num > 0 else -math.inf \
            if num < 0 else 0.0
    if math.isnan(ratio):
        return 0.0
    return max(-1e6, min(1e6, ratio))


def _prior(v) -> float:
    p = _fin(v)
    return (min(0.95, max(0.05, p))
            if p is not None and 0.0 < p < 1.0 else 0.6)


def _sigmoid(x: float) -> float:
    from ..finite import finite_or
    x = finite_or(x, 0.0)
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def _logit(p: float) -> float:
    from ..finite import clamp_finite
    p = clamp_finite(p, 0.05, 0.95, 0.5)
    return math.log(p / (1.0 - p))


def _evidence_fields_sound(name, value, detail, force) -> bool:
    """Sufficient exact-sound verdict (perf20b): a name in
    _SOUND_NAMES is its own canonical/clean form by
    construction, and a secret-free clean detail needs no
    regex search.  False only means the caller runs the
    original full check — never a different verdict."""
    # perf21a: cheap exact checks first; the secret-free
    # memo and ascii-clean verdict read inline (identical
    # predicates — _secret_free/_clean_identity remain the
    # authority on a cache miss / non-ascii detail).
    if type(detail) is str and _phrase_dead(detail):
        return False
    if type(name) is not str or name not in _SOUND_NAMES \
            or type(value) is not float \
            or not -1.0 <= value <= 1.0 \
            or type(force) is not float \
            or not -_FORCE_MAX <= force <= _FORCE_MAX \
            or (name == "age" and (value or force)) \
            or type(detail) is not str \
            or len(detail) > _MAX_DETAIL:
        return False
    secret = _SECRET_FREE_CACHE.get(detail)
    if secret is None:
        secret = _secret_free(detail)
    return secret and (detail.isascii()
                       or _clean_identity(detail))


@dataclass(frozen=True)
class Evidence:
    """One signed reading of the current context.

    ``value`` in [-1, +1] (+ supports the setup).  ``force``
    is log-odds added directly for overwhelming facts; it is
    still evidence — journaled and learnable via the same
    weight — never a rule branch.  Force itself is log-odds
    added directly, unweighted: a learned weight must never
    mute an overwhelming fact.
    """

    name: str
    value: float
    detail: str = ""
    force: float = 0.0

    def __post_init__(self) -> None:
        # perf20b sufficient-sound fast path (see
        # _evidence_fields_sound); fallthrough is original.
        if _evidence_fields_sound(self.name, self.value,
                                  self.detail, self.force):
            return
        # Fast path: already-sound reading (the live shape) —
        # identical outcome to the validation below.
        if (type(self.name) is str
                and self.name == _canonical_name(self.name)
                and type(self.detail) is str
                and len(self.detail) <= _MAX_DETAIL
                and not _phrase_dead(self.detail)
                and not _SECRET_RE.search(self.detail)
                and not _secret_dressed13(self.detail)
                and self.detail == _clean_text(self.detail)
                and self.name == _clean_text(self.name)
                and type(self.value) is float
                and -1.0 <= self.value <= 1.0
                and type(self.force) is float
                and -_FORCE_MAX <= self.force <= _FORCE_MAX
                and not (self.name == "age"
                         and (self.value or self.force))):
            return
        # A corrupt reading is no reading: neutral, never
        # support (True/NaN silently yielded +1.0) and never
        # a kill (junk force).  The name is canonical, and
        # age argues with value/force exactly zero however
        # it is spelled or forged.
        name = _canonical_name(self.name)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "detail", _detail(self.detail))
        v = _fin(self.value)
        f = _fin(self.force)
        # Decimal/Fraction kill dress (geo10c): a breach
        # reading in exact dress was neutralized; dress is
        # honored only in the dead direction, support dress
        # stays junk (geo6c pin).
        if v is None and type(self.value) in (Decimal,
                                              Fraction):
            dress = _dress_num(self.value)
            v = dress if dress is not None and dress < 0 \
                else None
        if f is None and type(self.force) in (Decimal,
                                              Fraction):
            dress = _dress_num(self.force)
            # Kill dress only beside a dead value leg
            # (battery78): support value + huge kill force
            # is incoherent junk, neutral — never a kill
            # minted from a corrupt magnitude alone.
            f = dress if dress is not None and dress < 0 \
                and v is not None and v < 0 else None
        # Exec12b huge-int kill dress: a breach force/value
        # past float range neutralized and the setup survived
        # its own kill claim.  Dead direction only, clamped;
        # huge support stays junk.  The force leg needs the
        # value leg dead too (above).
        if v is None and type(self.value) is int \
                and self.value < 0:
            v = -1.0
        if f is None and type(self.force) is int \
                and self.force < 0 \
                and v is not None and v < 0:
            f = -_FORCE_MAX
        object.__setattr__(
            self, "value",
            0.0 if name == "age" else
            max(-1.0, min(1.0, v)) if v is not None else 0.0)
        object.__setattr__(
            self, "force",
            0.0 if name == "age" else
            max(-_FORCE_MAX, min(_FORCE_MAX, f))
            if f is not None else 0.0)


def _sound_evidence(ev, _Evidence=Evidence,
                    _fields_sound=_evidence_fields_sound,
                    _phrase=_phrase_dead,
                    _canon=_canonical_name,
                    _secret=_SECRET_RE,
                    _clean=_clean_text,
                    _real=_real_fields) -> Evidence:
    """Revalidate an Evidence at the judging boundary: the
    frozen dataclass can be forged after construction
    (``object.__setattr__`` NaN value / inf force pinned
    conviction at the cap), and a subclass can lie through
    properties.  A sound reading passes through identical
    (identity preserved); anything else is rebuilt from its
    stored fields through the validating constructor."""
    if type(ev) is _Evidence and _fields_sound(
            ev.name, ev.value, ev.detail, ev.force):
        return ev
    if type(ev) is _Evidence \
            and not _phrase(ev.detail) \
            and type(ev.name) is str \
            and ev.name == _canon(ev.name) \
            and type(ev.detail) is str \
            and len(ev.detail) <= _MAX_DETAIL \
            and not _secret.search(ev.detail) \
            and not _secret_dressed13(ev.detail) \
            and ev.detail == _clean(ev.detail) \
            and ev.name == _clean(ev.name) \
            and type(ev.value) is float \
            and -1.0 <= ev.value <= 1.0 \
            and type(ev.force) is float \
            and -_FORCE_MAX <= ev.force <= _FORCE_MAX \
            and not (ev.name == "age" and (ev.value or ev.force)):
        return ev
    fields = _real(ev, _Evidence)
    if fields is None:
        # Geo13c field descriptor over stored kill fields:
        # stored payload wins; a forged __dict__ descriptor
        # stays neutral (geo7c pin).
        _forged_dict = False
        for cls in type(ev).__mro__:
            if cls is _Evidence:
                break
            if "__dict__" in cls.__dict__ \
                    or "__getattribute__" in cls.__dict__:
                _forged_dict = True
        if _forged_dict:
            return _Evidence("unknown", 0.0)
        try:
            stored = object.__getattribute__(ev, "__dict__")
        except Exception:  # noqa: BLE001
            stored = None
        if type(stored) is dict and stored:
            fields = stored
        else:
            return _Evidence("unknown", 0.0)
    # Phrase dissent in the detail (geo12c): a supportive
    # reading journaling "setup is dead" is the dead fact,
    # not support.
    if _phrase(fields.get("detail")):
        return _Evidence(
            "invalidation_breach", -1.0,
            "plain-English phrase dissent in evidence "
            "detail", force=-4.0)
    return _Evidence(fields.get("name"), fields.get("value"),
                    fields.get("detail"), fields.get("force"))


#: Starting weights: research priors, replaced by learned
#: weights as outcomes accumulate.  A producer not listed here
#: starts at 1.0 — new reasons enter at full voice and earn or
#: lose weight from outcomes, they are not pre-muted.
DEFAULT_WEIGHTS: dict[str, float] = {
    "bias_alignment": 1.2,
    "structure": 1.0,
    "opposing_displacement": 1.0,
    "level_integrity": 1.4,
    "invalidation_breach": 1.0,
    "distance_approach": 0.9,
    "session": 0.4,
    "volatility": 0.5,
    "rescore": 1.2,
    "regime": 1.0,
    "absorption": 0.8,
    "zone_consumption": 0.9,
    "liquidity": 0.8,
    "age": 0.0,
}
_DEFAULT_WEIGHTS = MappingProxyType(
    dict(DEFAULT_WEIGHTS))  # geo9c: mutating the private
# defaults re-weighted every fresh judge

#: Producer names that are already their own canonical and
#: clean form (perf20b): membership is the whole name check
#: on the evidence hot path.  Built once from the known
#: vocabulary + default weights through the real
#: canonicalizer, so a respelling that folds elsewhere
#: (age_bars -> age) is simply absent and keeps the
#: original path.
_SOUND_NAMES = frozenset(
    name for name in _KNOWN_NAMES | DEFAULT_WEIGHTS.keys()
    if _canonical_name(name) == name
    and _clean_text(name) == name)


@dataclass
class EvidenceWeights:
    """Learnable evidence magnitudes, persisted by the caller."""

    weights: dict = field(
        default_factory=lambda: dict(_DEFAULT_WEIGHTS))
    outcomes: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.weights, dict):
            self.weights = dict(_DEFAULT_WEIGHTS)
        else:
            # Canonical keys, bounded, first voice wins: a
            # persisted "Structure" must be structure's weight,
            # not a second producer's.
            canon: dict[str, float] = {}
            for k, v in _stored_items(self.weights, 100000):
                name = _weight_key(k)
                if name is None:
                    continue
                # Duplicate canonical voices take the
                # smaller (geo7c: first-wins let a claimed
                # 4.0 outvote a stored 0.05); corrupt = plain.
                fv = _fin(v)
                if fv is None:
                    dress = _dress_num(v)
                    fv = dress if dress is not None \
                        and dress <= 1.0 else None
                cand = (0.0 if name == "age" else
                        max(_WEIGHT_MIN, min(_WEIGHT_MAX, fv))
                        if fv is not None else 1.0)
                canon[name] = min(canon[name], cand) \
                    if name in canon else cand
            self.weights = canon
        if _count(self.outcomes) is None:
            self.outcomes = 0

    def weight(self, name: str) -> float:
        name = _canonical_name(name)
        if name == "age":
            return 0.0  # time never argues, whatever persisted
        # Stored fields, never properties: an uninitialized or
        # subclass-forged weights object is plain voice, and a
        # dict subclass that lies through __contains__/items
        # is snapshotted plain or abstains.
        fields = _real_fields(self, EvidenceWeights)
        if fields is None:
            return 1.0  # forged descriptor: plain voice
        stored = fields.get("weights")
        if not isinstance(stored, dict):
            return 1.0
        # Every canonical spelling is the same voice; the
        # smaller reading wins (geo7c duplicate forgery).
        cands = []
        for k, v in _stored_items(stored, 100000):
            if _weight_key(k) == name:
                fv = _fin(v)
                if fv is None:
                    dress = _dress_num(v)
                    fv = dress if dress is not None \
                        and dress <= 1.0 else None
                cands.append(
                    max(_WEIGHT_MIN, min(_WEIGHT_MAX, fv))
                    if fv is not None else 1.0)
        return min(cands) if cands else 1.0

    def learn(self, evidence: list, *, conviction: float,
              outcome_valid: bool,
              lr: float = _LEARN_LR) -> dict:
        """Online logistic gradient from one resolved outcome.

        ``evidence`` is the snapshot that produced
        ``conviction``; ``outcome_valid`` is what actually
        happened (the setup proved valid or it did not).
        Evidence that argued the right way gains magnitude;
        evidence that argued wrong loses it.  Returns the
        per-name deltas actually applied (journaled).
        """
        # Exact shapes only: outcome "false" taught as valid,
        # lr NaN/inf slammed weights to the cap, negative lr
        # taught backwards.  Any of those = no measurement.
        if not isinstance(outcome_valid, bool):
            return {}
        rate = _fin(lr)
        if rate is None or not 0.0 < rate <= 1.0:
            return {}
        conv = _fin(conviction)
        if conv is None:
            return {}
        conv = max(0.0, min(1.0, conv))
        err = (1.0 if outcome_valid else 0.0) - conv
        # Snapshot weights/outcomes BEFORE consuming the
        # evidence stream (geo7c reentrancy: a generator
        # mutating weights mid-yield taught at claimed
        # magnitudes); forged descriptor teaches nothing.
        fields = _real_fields(self, EvidenceWeights)
        if fields is None:
            return {}
        stored_w = fields.get("weights")
        working = dict(_stored_items(stored_w, 100000)) \
            if isinstance(stored_w, dict) \
            else dict(_DEFAULT_WEIGHTS)
        outcomes0 = _count(fields.get("outcomes")) or 0
        # One producer, one voice per outcome: duplicate
        # readings of the same name average into a single
        # step, so the journaled delta is the delta applied.
        with _FrozenConstants():
            items = _evidence_items(evidence)
        if not items or any(
                isinstance(x, Evidence)
                and x.name == "evidence_overflow"
                for x in items):
            return {}
        by_name: dict[str, list[float]] = {}
        for item in items:
            if not isinstance(item, Evidence):
                continue  # duck-typed junk teaches nothing
            ev = _sound_evidence(item)
            if ev.name == "age":
                continue  # time never learns a voice
            # The signed argument is value+force: learning
            # from value alone funded a voice whose force
            # argued kill (value +1, force -10 gained weight
            # on a valid outcome), and force-only facts
            # (value 0, force -4) never learned at all.
            by_name.setdefault(ev.name, []).append(
                max(-1.0, min(1.0, ev.value + ev.force)))
        if not by_name or all(
                v == 0.0 for values in by_name.values()
                for v in values):
            return {}  # nothing argued: no outcome counted
        deltas: dict[str, float] = {}
        snap = EvidenceWeights(weights=dict(working),
                               outcomes=outcomes0)
        for name, values in by_name.items():
            # Unbound on the snapshot: a subclass weight()
            # or a reentrant mutation must not teach.
            w = EvidenceWeights.weight(snap, name)
            step = rate * err * (sum(values) / len(values))
            new = max(_WEIGHT_MIN, min(_WEIGHT_MAX, w + step))
            if new != w:
                working[name] = new
                deltas[name] = round(new - w, 4)
        object.__setattr__(self, "weights", working)
        object.__setattr__(
            self, "outcomes", min(10 ** 9, outcomes0 + 1))
        return deltas

    def to_dict(self) -> dict:
        # Persist only clamped finite weights: a poisoned
        # in-memory dict must not write NaN/extremes to disk
        # for the next restart to inherit.
        weights: dict[str, float] = {}
        fields = _real_fields(self, EvidenceWeights)
        if fields is None:
            return {"weights": {}, "outcomes": 0}
        stored = fields.get("weights")
        if isinstance(stored, dict):
            keys = [k for k, _v in _stored_items(stored, 100000)]
            for k in keys:
                name = _weight_key(k)
                if name is not None:
                    weights.setdefault(
                        name, EvidenceWeights.weight(self, name))
        return {"weights": weights,
                "outcomes": _count(fields.get("outcomes")) or 0}

    @classmethod
    def from_dict(cls, d) -> EvidenceWeights:
        """Total: ANY persisted shape loads to sane weights.

        A list state, a list ``weights``, a string/NaN
        ``outcomes`` used to raise here — the runner caught it
        and silently fell back to priors, discarding every
        learned weight for one corrupt field.  Raw JSON text
        loads with duplicate keys rejected (geo6c); a lying
        dict subclass reads stored; canonical-duplicate
        producer keys take the SMALLER weight, never the
        claimed maximum."""
        record = _load_record(d)
        if record is _CORRUPT_RECORD or not record:
            return cls()
        w = dict(_DEFAULT_WEIGHTS)
        # Respelled top-level "weights\u200b" is the weights
        # record (geo7c: it was ignored and a muted voice
        # restored at full default); every canonical copy
        # merges at the smaller reading.
        seen: set = set()
        for raw in _canonical_values(record, "weights"):
            if not isinstance(raw, dict):
                continue
            for k, v in _stored_items(raw, 100000):
                name = _weight_key(k)
                if name is None:
                    continue
                fv = _fin(v)
                if fv is None:
                    dress = _dress_num(v)
                    fv = dress if dress is not None and dress <= \
                        _DEFAULT_WEIGHTS.get(name, 1.0) else None
                # Corrupt voice = its default candidate: it
                # cannot be outvoted by a duplicate 4.0.
                cand = (0.0 if name == "age" else
                        max(_WEIGHT_MIN, min(_WEIGHT_MAX, fv))
                        if fv is not None
                        else _DEFAULT_WEIGHTS.get(name, 1.0))
                w[name] = min(w[name], cand) \
                    if name in seen else cand
                seen.add(name)
        outcomes = [_count(v) for v in
                    _canonical_values(record, "outcomes")]
        outcomes = [o for o in outcomes if o is not None]
        return cls(weights=w,
                   outcomes=min(outcomes) if outcomes else 0)

def _copy_evidence(ev, _sound=_sound_evidence,
                   _Evidence=Evidence) -> Evidence:
    """A fresh Evidence with the sound fields: state/verdict
    must not alias the caller's object, which can be forged
    after the judgment (object.__setattr__ value/force)."""
    sound = _sound(ev)
    return _Evidence(sound.name, sound.value, sound.detail,
                     sound.force)


def _copy_plain(v, depth: int = 0):
    """Bounded deep copy of plain journal data: nested
    history dicts were shallow-copied, so mutating the
    caller's nested mover rewrote the state's history."""
    if depth > 6:
        return None
    if isinstance(v, dict):
        return {k: _copy_plain(val, depth + 1)
                for k, val in _stored_items(v, 64)
                if type(k) is str}
    stored = _stored_seq(v, 200)
    if stored is not None:
        return [_copy_plain(x, depth + 1) for x in stored]
    if v is None or type(v) is bool:
        return v
    if isinstance(v, str):
        return _clean_text(str.__str__(v))
    if isinstance(v, int):
        # Huge-int journal value (geo12c) crashes strict
        # encoders downstream; bounded or absent.
        iv = int.__int__(v)
        return iv if abs(iv) <= 10 ** 18 else None
    if type(v) is float:
        return v if math.isfinite(v) else None
    return None


@dataclass
class ValidityState:
    """One setup's living conviction.

    ``prior`` is the setup's own starting conviction (from its
    decision score / calibrated conviction at placement);
    neutral evidence decays the state toward 0.5 — alive
    indefinitely, never aged out.
    """

    prior: float = 0.6
    log_odds: float | None = None
    bars_judged: int = 0
    last_evidence: list = field(default_factory=list)
    last_movers: list = field(default_factory=list)
    history: list = field(default_factory=list)

    def __post_init__(self) -> None:
        # perf20b exact-plain fast path: the QM engine mints
        # a fresh state per setup per bar (prior/log_odds/
        # bars only, empty journals).  Every field outcome
        # below is the original sanitizer's, spelled out for
        # exact float/int/empty-list inputs; anything else
        # falls through whole.
        if type(self) is ValidityState \
                and type(self.prior) is float \
                and (type(self.log_odds) is float
                     or self.log_odds is None) \
                and type(self.bars_judged) is int \
                and type(self.last_evidence) is list \
                and not self.last_evidence \
                and type(self.last_movers) is list \
                and not self.last_movers \
                and type(self.history) is list \
                and not self.history:
            prior = self.prior
            self.prior = (min(0.95, max(0.05, prior))
                          if math.isfinite(prior)
                          and 0.0 < prior < 1.0 else 0.6)
            lo = self.log_odds
            self.log_odds = (
                max(-_LOG_ODDS_MAX, min(_LOG_ODDS_MAX, lo))
                if lo is not None and math.isfinite(lo)
                else math.log(self.prior / (1.0 - self.prior)))
            if not 0 <= self.bars_judged <= 10 ** 9:
                self.bars_judged = 0
            self.last_evidence = []
            self.last_movers = []
            self.history = []
            return
        self.prior = _prior(self.prior)
        lo = _fin(self.log_odds)
        if lo is None and isinstance(self.log_odds, int) \
                and not isinstance(self.log_odds, bool):
            # Huge-int log-odds (geo12c): -10**400 overflowed
            # _fin and the dead state restored at the prior.
            lo = (_LOG_ODDS_MAX if int.__int__(self.log_odds)
                  > 0 else -_LOG_ODDS_MAX)
        self.log_odds = (
            max(-_LOG_ODDS_MAX, min(_LOG_ODDS_MAX, lo))
            if lo is not None else _logit(self.prior))
        if _count(self.bars_judged) is None:
            self.bars_judged = 0
        # Copies, never aliases: mutating the caller's list
        # or mover/history dicts must not rewrite the state.
        stored_ev = _stored_seq(self.last_evidence)
        self.last_evidence = (
            [_copy_evidence(e) for e in stored_ev
             if isinstance(e, Evidence)]
            if stored_ev is not None else [])
        self.last_movers = _sound_movers(self.last_movers)
        stored_hist = _stored_seq(self.history, 100000)
        self.history = (
            [_copy_plain(h) for h in stored_hist[-200:]
             if isinstance(h, dict)]
            if stored_hist is not None else [])

    def _log_odds(self) -> float:
        """Current log-odds, revalidated: forged/persisted
        extremes are capped so a breach can always collapse
        the state, and a corrupt value falls back to the
        (sanitized) prior, never to a parsed string."""
        fields = _real_fields(self, ValidityState)
        if fields is None:
            return -_LOG_ODDS_MAX  # forged descriptor: dead
        lo = _fin(fields.get("log_odds"))
        return (max(-_LOG_ODDS_MAX, min(_LOG_ODDS_MAX, lo))
                if lo is not None
                else _logit(_prior(fields.get("prior"))))

    @property
    def conviction(self) -> float:
        return _sigmoid(self._log_odds())

    @property
    def alive(self) -> bool:
        return self.conviction >= _KILL_CONVICTION

    @classmethod
    def from_score(cls, score: float | None) -> ValidityState:
        """Prior from a 0-100 decision score; unmeasured setups
        start at a plain 0.6 — placed, therefore believed, but
        not strongly."""
        s = _fin(score)
        # Out of the 0-100 contract is corrupt, not strong:
        # a huge score fabricated the maximum prior.
        if s is None or not 0.0 < s <= 100.0:
            return cls()
        return cls(prior=min(0.9, max(0.4, s / 100.0)))

    @classmethod
    def from_dict(cls, d) -> ValidityState:
        with _FrozenConstants():
            return cls._from_dict_record(d)

    @classmethod
    def _from_dict_record(cls, d) -> ValidityState:
        """Restore a persisted record, fail-closed.

        The record's own conviction/alive are part of the
        record: flipping only ``log_odds`` on a dead record
        must not resurrect it.  The restored log-odds is
        capped by every recorded reading (the lower reading
        wins); junk restores to the plain prior, never an
        extreme.  Legacy records carrying only
        prior/log_odds/bars_judged restore as before.

        Geo6c: raw JSON text loads with duplicate keys
        rejected whole (last-wins resurrected the dead), a
        lying dict subclass reads stored, and respelled
        critical keys ("alive\u200b": false) still cap —
        canonical duplicates take the most conservative
        reading on every field."""
        record = _load_record(d)
        if record is _CORRUPT_RECORD:
            return cls(prior=0.05, log_odds=-_LOG_ODDS_MAX)
        if record is None:
            return cls()
        # Shapes the writer cannot produce (geo10c): a
        # version/seq/chain field means this record belongs
        # to a chain whose gaps cannot be verified here —
        # a missing link may be the dead record.  Fail
        # closed instead of ignoring the chain and
        # restoring the alive reading.
        _unwritable = {
            "version", "schema", "schema_version", "seq",
            "sequence", "prev_seq", "previous_seq",
            "prev_conviction", "previous_conviction",
            "prev_hash", "chain_hash", "revision",
            "generation"}
        if any(_key_text(k) is not None
               and _canonical_name(_key_text(k))
               in _unwritable for k in record):
            return cls(prior=0.05, log_odds=-_LOG_ODDS_MAX)
        priors = []
        for v in _canonical_values(record, "prior"):
            dress = _dress_num(v)
            if _fin(v) is not None:
                priors.append(_prior(v))
            elif dress is not None and dress < 0.6:
                # Dead-side dress prior honored (geo8c);
                # alive-side dress stays the plain prior.
                priors.append(_prior(dress))
        # Huge exact ints saturate at the cap (geo7c:
        # -10**400 overflowed _fin to None and the dead
        # record restored at the alive prior).
        log_odds = []
        for v in _canonical_values(record, "log_odds"):
            fv = _fin(v)
            if fv is None and isinstance(v, int) \
                    and not isinstance(v, bool):
                fv = (_LOG_ODDS_MAX if int.__int__(v) > 0
                      else -_LOG_ODDS_MAX)
            if fv is None:
                dress = _dress_num(v)
                if dress is not None and dress < 0:
                    fv = dress  # dead-side dress only (geo8c)
            if fv is not None:
                log_odds.append(fv)
            # Hair boundary (geo10c): exact dress a hair
            # below the kill logit rounded onto it in
            # float and restored alive.
            if type(v) in (Decimal, Fraction):
                try:
                    exact = Fraction(v)
                except (ValueError, OverflowError):
                    exact = None
                if exact is not None and exact < Fraction(
                        Decimal(str(_logit(
                            _KILL_CONVICTION)))):
                    log_odds.append(
                        _logit(_KILL_CONVICTION) - 0.01)
        bars = [_count(v) for v in
                _canonical_values(record, "bars_judged")]
        bars = [b for b in bars if b is not None]
        state = cls(
            prior=min(priors) if priors else 0.6,
            log_odds=min(log_odds) if log_odds else None,
            bars_judged=min(bars) if bars else 0,
            last_movers=next(
                (v for v in _canonical_values(record, "movers")
                 + _canonical_values(record, "last_movers")
                 if isinstance(v, (list, tuple))), None))
        caps = []
        # Dead marker in any dress caps (geo7c: alive=0 /
        # "false" / numpy False were ignored and log_odds
        # alone resurrected the setup).
        def _dead_marker(v):
            if isinstance(v, dict):
                # Nested verdict wrapper (geo11c):
                # alive={"value": false} restored alive.
                sub = dict(_stored_items(v, 10000))
                return any(
                    _dead_marker(x)
                    for key in ("value", "alive", "valid",
                                "still_valid", "is_valid")
                    for x in _canonical_values(sub, key))
            if isinstance(v, (list, tuple)):
                stored = _stored_seq(v, 4)
                return bool(stored) and len(stored) == 1 \
                    and _dead_marker(stored[0])
            if isinstance(v, (bytes, bytearray)):
                try:
                    v = bytes(v).decode("ascii")
                except UnicodeDecodeError:
                    return False
            if v is False:
                return True
            # Geo13c evil-int equality: stored 0 claiming
            # eq-True resurrected a dead record.
            if isinstance(v, (int, float)) \
                    and not isinstance(v, bool) \
                    and _fin(v) == 0:
                return True
            if _phrase_dead(v):
                return True
            if isinstance(v, str) and _canonical_name(v) in (
                    "false", "no", "dead", "off", "killed",
                    "inactive", "closed", "0", "deceased",
                    "expired", "invalid", "terminated",
                    "cancelled", "canceled", "void",
                    "defunct", "gone", "ended", "finished",
                    "stopped", "retired", "superseded",
                    "abandoned", "not_alive",
                    "no_longer_valid"):
                return True
            dress = _dress_num(v)
            if dress is not None and dress == 0 \
                    and _fin(v) is None:
                return True
            return type(v).__module__ == "numpy" \
                and ((type(v).__name__ == "bool_" and not v)
                     or (type(v).__name__ in (
                         "int8", "int16", "int32", "int64")
                         and v.item() == 0))
        # Synonym verdicts (geo10c): status/state/verdict
        # dead, valid/is_alive/living/active false and
        # dead/killed/expired true all resurrected.
        _dead_keys = ("alive", "valid", "is_alive",
                      "living", "active", "status",
                      "state", "verdict", "outcome",
                      # Geo11c plain verdict spellings.
                      "still_valid", "is_valid", "validity")
        if any(_dead_marker(v) for key in _dead_keys
               for v in _canonical_values(record, key)):
            caps.append(_logit(_KILL_CONVICTION) - 0.01)
        # Phrase dissent under any record key (geo12c):
        # {"note": "setup is dead"} restored alive.  A bare
        # expiry phrase is clock and never caps.
        if any(_phrase_dead(v) for v in record.values()):
            caps.append(_logit(_KILL_CONVICTION) - 0.01)
        # Geo13c encoded phrase key asserted true.
        for _k, _v in record.items():
            _kt = _key_text(_k)
            if _kt is not None and _phrase_dead(
                    _canonical_name(_kt)) and (
                    _v is True or (
                        isinstance(_v, (int, float))
                        and not isinstance(_v, bool)
                        and _fin(_v) == 1)):
                caps.append(_logit(_KILL_CONVICTION) - 0.01)
        # Nested wrapper verdicts (geo11c): setup/state/
        # verdict={"alive": false} restored alive.  A bare
        # expiry timestamp is NOT here — age weight is 0;
        # expired_at records the event, so it caps.
        for _wrap in ("setup", "state", "verdict",
                      "geometry", "plan", "trade"):
            for _wv in _canonical_values(record, _wrap):
                if isinstance(_wv, dict):
                    _sub = dict(_stored_items(_wv, 10000))
                    if any(_dead_marker(v)
                           for key in _dead_keys
                           for v in _canonical_values(
                               _sub, key)):
                        caps.append(
                            _logit(_KILL_CONVICTION) - 0.01)

        def _true_marker(v):
            if v is True:
                return True
            if isinstance(v, (int, float)) \
                    and not isinstance(v, bool) \
                    and _fin(v) == 1:
                return True
            return isinstance(v, str) \
                and _canonical_name(v) in (
                    "true", "yes", "1", "dead", "killed",
                    "expired", "invalid", "terminated")

        if any(_true_marker(v)
               for key in ("dead", "killed", "expired",
                           "invalid", "terminated",
                           "is_expired", "breached",
                           "invalidation_breached")
               for v in _canonical_values(record, key)):
            caps.append(_logit(_KILL_CONVICTION) - 0.01)
        if _canonical_values(record, "expired_at"):
            caps.append(_logit(_KILL_CONVICTION) - 0.01)
        # History the writer does not emit: a dead reading
        # inside it caps the restore (geo10c).
        for raw_hist in _canonical_values(record, "history"):
            hist = _stored_seq(raw_hist, 10001)
            if hist is None or len(hist) > 10000:
                caps.append(_logit(_KILL_CONVICTION) - 0.01)
                continue
            for entry in hist:
                if not isinstance(entry, dict):
                    continue
                sub = dict(_stored_items(entry, 10000))
                if any(_dead_marker(v) for key in _dead_keys
                       for v in _canonical_values(sub, key)):
                    caps.append(
                        _logit(_KILL_CONVICTION) - 0.01)
                for raw_c in _canonical_values(
                        sub, "conviction"):
                    conv_c = _dress_num(raw_c)
                    if conv_c is not None \
                            and conv_c < _KILL_CONVICTION:
                        caps.append(_logit(
                            min(0.95, max(0.0, conv_c))))
        for raw in _canonical_values(record, "conviction"):
            conv = _dress_num(raw)
            if conv is not None and not 0.0 <= conv <= 1.0:
                # Out-of-contract conviction (5, -0.5, "5%"
                # already scaled) is a corrupt/dead record,
                # never the alive prior (geo8c).
                caps.append(_logit(_KILL_CONVICTION) - 0.01)
                conv = None
            if conv is not None:
                # Hair boundary (geo10c): exact conviction
                # a hair below the floor rounded onto it.
                if type(raw) in (Decimal, Fraction):
                    try:
                        if Fraction(raw) < Fraction(35, 100):
                            caps.append(
                                _logit(_KILL_CONVICTION)
                                - 0.01)
                    except (ValueError, OverflowError):
                        caps.append(
                            _logit(_KILL_CONVICTION) - 0.01)
                # A conviction/log-odds pair no writer emits
                # (geo10c: log_odds 3 with conviction 0.6)
                # is a spliced record, never a keep.
                if log_odds and _fin(raw) is not None \
                        and abs(_sigmoid(min(log_odds))
                                - conv) > 0.02:
                    caps.append(
                        _logit(_KILL_CONVICTION) - 0.01)
                # Exact recorded conviction caps (geo7c:
                # the +0.001 tolerance resurrected a
                # recorded 0.349 below the kill floor;
                # honest round-trips also carry log_odds,
                # which caps at the true reading).
                caps.append(_logit(min(0.95, conv)))
        if caps:
            state.log_odds = min(state.log_odds, min(caps))
        return state

    def to_dict(self) -> dict:
        # Stored fields via unbound reads: a subclass
        # conviction/alive property must not journal a keep,
        # and forged movers never persist as NaN/objects.
        fields = _real_fields(self, ValidityState) or {}
        lo = ValidityState._log_odds(self)
        conv = _sigmoid(lo)
        return {
            "prior": round(_prior(fields.get("prior")), 4),
            "conviction": round(conv, 4),
            "log_odds": round(lo, 4),
            "bars_judged": _count(fields.get("bars_judged")) or 0,
            "alive": conv >= _KILL_CONVICTION,
            "movers": _sound_movers(fields.get("last_movers")),
        }


def _sound_movers(movers) -> list:
    """Movers as bounded, finite, copied dicts: forged
    aggregates (NaN contribution, object detail, surrogate
    text) never journal or persist, and the copies break
    aliasing with the caller's dicts."""
    out = []
    stored = _stored_seq(movers, 100000)
    if stored is None:
        return out
    for m in stored:
        if type(m) is not dict:
            continue
        contrib = _fin(m.get("contribution"))
        value = _fin(m.get("value"))
        if contrib is None or value is None:
            continue
        weight = _fin(m.get("weight"))
        name = _canonical_name(m.get("name"))
        if name == "age":
            # Clock mover journals no argument (geo8c: a
            # forged age mover at -44 was the kill detail).
            value, weight, contrib = 0.0, 0.0, 0.0
        out.append({
            "name": name,
            "value": max(-1.0, min(1.0, value)),
            "weight": (max(0.0, min(4.0, weight))
                       if weight is not None else 0.0),
            "contribution": max(-44.0, min(44.0, contrib)),
            "detail": _detail(m.get("detail"))})
    return out


@dataclass
class Verdict:
    conviction: float
    alive: bool
    movers: list          # [{name, value, weight, contribution, detail}]
    evidence: list        # the Evidence snapshot judged
    detail: str

    def __post_init__(self) -> None:
        conv = _fin(self.conviction)
        self.conviction = (max(0.0, min(1.0, conv))
                           if conv is not None else 0.0)
        # Alive is derived, never asserted over a corrupt
        # conviction (NaN + alive=True journaled a keep).
        self.alive = self.conviction >= _KILL_CONVICTION
        self.movers = _sound_movers(self.movers)
        stored_ev = _stored_seq(self.evidence)
        self.evidence = (
            [_copy_evidence(e) for e in stored_ev
             if isinstance(e, Evidence)]
            if stored_ev is not None else [])
        self.detail = _detail(self.detail) \
            if type(self.detail) is str else ""

    def _conviction(self) -> float:
        fields = _real_fields(self, Verdict) or {}
        conv = _fin(fields.get("conviction"))
        return max(0.0, min(1.0, conv)) if conv is not None \
            else 0.0

    def _sound_movers(self) -> list:
        fields = _real_fields(self, Verdict) or {}
        return _sound_movers(fields.get("movers"))

    def kill_detail(self) -> str:
        """The journal line for a kill: the actual evidence."""
        neg = [m for m in self._sound_movers()
               if m["contribution"] < 0]
        neg.sort(key=lambda m: m["contribution"])
        bits = "; ".join(
            f"{m['name']} {m['value']:+.2f} (w{m['weight']:.2f})"
            + (f" — {m['detail']}" if m["detail"] else "")
            for m in neg[:4])
        return (f"conviction collapsed to "
                f"{self._conviction():.2f} (< {_KILL_CONVICTION}): "
                f"{bits or 'no single mover — sustained drift'}")

    def keep_detail(self) -> str:
        pos = [m for m in self._sound_movers()
               if m["contribution"] > 0]
        pos.sort(key=lambda m: -m["contribution"])
        bits = "; ".join(
            f"{m['name']} {m['value']:+.2f}"
            for m in pos[:3])
        return (f"conviction {self._conviction():.2f} holds"
                + (f" on {bits}" if bits else " (neutral context)"))

    def weakest(self) -> str:
        """What is currently arguing hardest against the setup —
        the honest 'what would kill it' for /status: the live
        weakest evidence, not an exhaustive list."""
        neg = [m for m in self._sound_movers()
               if m["contribution"] < 0]
        if not neg:
            return "nothing arguing against it right now"
        neg.sort(key=lambda m: m["contribution"])
        m = neg[0]
        return (f"{m['name']} {m['value']:+.2f}"
                + (f" — {m['detail']}" if m["detail"] else ""))


def _copy_plain_exact(v):
    """_copy_plain for a flat plain history entry, or the
    _NOT_PLAIN sentinel (caller keeps the original path)."""
    if type(v) is not dict or len(v) > 64:
        return _NOT_PLAIN
    out = {}
    for k, val in v.items():
        if type(k) is not str:
            return _NOT_PLAIN
        tv = type(val)
        if val is None or tv is bool or tv is int:
            out[k] = val
        elif tv is float:
            out[k] = val if math.isfinite(val) else None
        elif tv is str and _clean_identity(val):
            out[k] = val
        else:
            return _NOT_PLAIN
    return out


_NOT_PLAIN = object()


def _evidence_copy(name, value, detail, force) -> Evidence:
    """Fresh Evidence with already-sound fields: the
    validating constructor is identity on them, so mint
    directly (distinct object, identical fields/hash)."""
    ev = object.__new__(Evidence)
    object.__setattr__(ev, "name", name)
    object.__setattr__(ev, "value", value)
    object.__setattr__(ev, "detail", detail)
    object.__setattr__(ev, "force", force)
    return ev


#: perf21a clamped-weight-map cache: id(weights dict) ->
#: (dict ref, key ids, value ids, clamped map, items).
#: The refs keep every id unrecyclable while cached; a
#: hit requires identical key/value objects (exact
#: str/float, immutable), so any mutation or
#: lying-subclass swap re-validates whole.
_WMAP_CACHE: dict = {}
_WMAP_CACHE_MAX = 16


def _wmap_cached(stored_w):
    hit = _WMAP_CACHE.get(id(stored_w))
    if hit is None or hit[0] is not stored_w:
        return None
    # Identity of every key/value object (the cached
    # items tuple keeps the originals alive, so ids
    # cannot recycle): any swap — even for an equal
    # lying subclass — misses and re-validates whole.
    if tuple(map(id, stored_w)) != hit[1] \
            or tuple(map(id, stored_w.values())) != hit[2]:
        return None
    return hit[3]


def _wmap_store(stored_w, wmap) -> None:
    if len(_WMAP_CACHE) >= _WMAP_CACHE_MAX:
        _WMAP_CACHE.clear()
    _WMAP_CACHE[id(stored_w)] = (
        stored_w, tuple(map(id, stored_w)),
        tuple(map(id, stored_w.values())), wmap,
        tuple(stored_w.items()))


def _rejudge_exact(state, evidence, weights):
    """rejudge for the exact-plain live shape (perf20b), or
    None to run the original whole.  The QM scan re-judges
    every alive setup every bar (~1ms/call through the
    forged-input defenses: weights snapshot rebuild, frozen
    constants, evidence copies, per-name weight dict scans,
    mover re-sounding).  Here every input is gated exact —
    plain state/weights/evidence/history, sound names,
    secret-free details — so no user code can run mid-judge
    and each defense's outcome is spelled out directly:
    identical arithmetic order, state mutation, movers,
    history entry and verdict detail.  Any gate miss
    returns None BEFORE any mutation."""
    if type(state) is not ValidityState \
            or type(weights) is not EvidenceWeights \
            or type(evidence) is not list \
            or len(evidence) > _MAX_EVIDENCE:
        return None
    sfields = state.__dict__
    wfields = weights.__dict__
    if type(sfields) is not dict or type(wfields) is not dict:
        return None
    try:
        prior_raw = sfields["prior"]
        lo_raw = sfields["log_odds"]
        bars_raw = sfields["bars_judged"]
        history = sfields["history"]
        stored_w = wfields["weights"]
    except KeyError:
        return None
    if type(prior_raw) is not float \
            or not (type(lo_raw) is float or lo_raw is None) \
            or type(bars_raw) is not int \
            or type(history) is not list \
            or type(stored_w) is not dict:
        return None
    # Weight lookup the snapshot+weight() pair would give:
    # canonical unique keys (sound names), exact finite
    # floats clamped to the learning bounds, age voiceless,
    # absent producer at plain voice 1.0.
    # perf21a: the same weights dict is re-validated and
    # re-clamped on every bar of a QM scan.  Cache the
    # clamped map against the dict's exact items (type
    # sets re-checked, so a key/value swapped for a lying
    # subclass misses and re-validates whole).
    wmap = _wmap_cached(stored_w)
    if wmap is None:
        wmap = {}
        for k, v in stored_w.items():
            if type(k) is not str or k not in _SOUND_NAMES \
                    or type(v) is not float \
                    or not math.isfinite(v):
                return None
            if k != "age":
                wmap[k] = max(_WEIGHT_MIN,
                              min(_WEIGHT_MAX, v))
        _wmap_store(stored_w, wmap)
    # Group sound readings by name (first-occurrence order,
    # the original by_name insertion order).  perf21a:
    # unique names (the QM shape) merge to themselves —
    # collect rows directly and only build by_name lists
    # when a duplicate actually appears.
    rows = []
    seen_names = set()
    by_name: dict[str, list] | None = None
    for item in evidence:
        if type(item) is not Evidence:
            return None
        fields = item.__dict__
        if type(fields) is not dict:
            return None
        try:
            name, value = fields["name"], fields["value"]
            detail, force = fields["detail"], fields["force"]
        except KeyError:
            return None
        if not _evidence_fields_sound(name, value, detail,
                                      force):
            return None
        if by_name is not None:
            by_name.setdefault(name, []).append(
                (value, detail, force))
        elif name in seen_names:
            by_name = {}
            for r_name, r_value, r_detail, r_force in rows:
                by_name.setdefault(r_name, []).append(
                    (r_value, r_detail, r_force))
            by_name.setdefault(name, []).append(
                (value, detail, force))
        else:
            seen_names.add(name)
            rows.append((name, value, detail, force))
    # History tail copy prepared pre-mutation (the >199
    # branch copies plain entries; flat exact entries copy
    # identically, anything else keeps the original).
    if len(history) > 199:
        new_history = []
        for entry in history[-199:]:
            if type(entry) is dict:
                copied = _copy_plain_exact(entry)
                if copied is _NOT_PLAIN:
                    return None
                new_history.append(copied)
            else:
                new_history.append(entry)
    else:
        new_history = history
    prior0 = (min(0.95, max(0.05, prior_raw))
              if math.isfinite(prior_raw)
              and 0.0 < prior_raw < 1.0 else 0.6)
    pre_lo = (max(-_LOG_ODDS_MAX, min(_LOG_ODDS_MAX, lo_raw))
              if lo_raw is not None
              and math.isfinite(lo_raw)
              else math.log(prior0 / (1.0 - prior0)))
    bars0 = bars_raw if 0 <= bars_raw <= 10 ** 9 else None
    merged = rows if by_name is None else []
    # (name, value, detail, force), one voice each
    for name, evs in (by_name or {}).items():
        if len(evs) == 1:
            value, detail, force = evs[0]
        else:
            value = sum(e[0] for e in evs) / len(evs)
            detail = next((e[1] for e in evs if e[1]), "")
            force = evs[0][2]
            best = (abs(force), -force)
            for e in evs[1:]:
                key = (abs(e[2]), -e[2])
                if key > best:
                    best, force = key, e[2]
            # The merged Evidence constructor on sound
            # fields: age zeroed, value clamped, detail and
            # force already sound.
            if name == "age":
                value, force = 0.0, 0.0
            else:
                value = max(-1.0, min(1.0, value))
        merged.append((name, value, detail, force))
    total_w = 0.0
    weighted = 0.0
    force_pos = 0.0
    force_neg = 0.0
    movers = []
    for name, value, detail, force in merged:
        w = 0.0 if name == "age" else wmap.get(name, 1.0)
        contrib = w * float(value)
        total_w += w
        weighted += contrib
        f = float(force)
        if f > 0:
            force_pos += f
        else:
            force_neg += f
        movers.append({
            "name": name, "value": round(float(value), 3),
            "weight": round(w, 3),
            "contribution": round(contrib + f, 4),
            "detail": detail})
    accum = (weighted / math.sqrt(total_w)
             if total_w > 0 else 0.0)
    move = _GAIN * accum
    pos_move = min(_POS_MOVE_MAX, max(move, 0.0) + force_pos)
    neg_move = min(move, 0.0) + force_neg
    new_lo = max(-_LOG_ODDS_MAX, min(_LOG_ODDS_MAX, (
        _DECAY * pre_lo + pos_move + neg_move)))
    # _sigmoid(pre_lo) on a capped finite log-odds.
    if pre_lo >= 0:
        pre_conv = 1.0 / (1.0 + math.exp(-pre_lo))
    else:
        e = math.exp(pre_lo)
        pre_conv = e / (1.0 + e)
    if pre_conv < _KILL_CONVICTION:
        new_lo = min(new_lo, pre_lo)  # dead is terminal
    if new_lo >= 0:
        conv = 1.0 / (1.0 + math.exp(-new_lo))
    else:
        e = math.exp(new_lo)
        conv = e / (1.0 + e)
    alive = conv >= _KILL_CONVICTION
    movers.sort(key=lambda m: -abs(m["contribution"]))
    # Verdict movers are the _sound_movers transform of the
    # sorted movers: on these exact fields every clamp is
    # the identity (value in [-1,1], weight in [0,4],
    # |contribution| <= 4*1+10 < 44, age already zeroed),
    # so the mover dicts themselves are the verdict movers;
    # state keeps its own pre-sound dict copies below, so
    # verdict-mover mutation cannot rewrite the journal.
    verdict_movers = movers
    # perf21a: pos/neg need no re-sort — filtering the
    # -abs(contribution) order already yields positives
    # contribution-descending and negatives ascending,
    # ties in the same stable order both sorts kept.
    if alive:
        pos = [m for m in verdict_movers
               if m["contribution"] > 0]
        bits = "; ".join(
            f"{m['name']} {m['value']:+.2f}" for m in pos[:3])
        detail_text = (f"conviction {conv:.2f} holds"
                       + (f" on {bits}" if bits
                          else " (neutral context)"))
    else:
        neg = [m for m in verdict_movers
               if m["contribution"] < 0]
        bits = "; ".join(
            f"{m['name']} {m['value']:+.2f} "
            f"(w{m['weight']:.2f})"
            + (f" — {m['detail']}" if m["detail"] else "")
            for m in neg[:4])
        detail_text = (
            f"conviction collapsed to {conv:.2f} "
            f"(< {_KILL_CONVICTION}): "
            f"{bits or 'no single mover — sustained drift'}")
    new_bars = min(10 ** 9, (bars0 or 0) + 1)
    object.__setattr__(state, "prior", prior0)
    object.__setattr__(state, "log_odds", new_lo)
    object.__setattr__(state, "bars_judged", new_bars)
    object.__setattr__(
        state, "last_evidence",
        [_evidence_copy(*row) for row in merged])
    object.__setattr__(
        state, "last_movers", [dict(m) for m in movers])
    object.__setattr__(state, "history", new_history)
    new_history.append({
        "bars_judged": new_bars,
        "conviction": round(conv, 4),
        "alive": alive,
        "top_mover": movers[0]["name"] if movers else None})
    verdict = object.__new__(Verdict)
    verdict.conviction = conv
    verdict.alive = alive
    verdict.movers = verdict_movers
    verdict.evidence = [_evidence_copy(*row) for row in merged]
    verdict.detail = detail_text
    return verdict


def rejudge(state: ValidityState, evidence: list,
            weights: EvidenceWeights) -> Verdict:
    """One bar's re-judgment.  Pure arithmetic, no branches on
    condition names: every reading argues through its weight."""
    exact = _rejudge_exact(state, evidence, weights)
    if exact is not None:
        return exact
    with _FrozenConstants():
        return _rejudge_slow(state, evidence, weights)


def _rejudge_slow(state, evidence, weights):
    # One producer, one voice: duplicate readings of the same
    # name (producer + caller extra, double gather) average
    # into a single reading instead of amplifying.
    if not isinstance(weights, EvidenceWeights):
        weights = EvidenceWeights()
    if not isinstance(state, ValidityState):
        state = ValidityState()
    # Snapshot state + weights BEFORE consuming the
    # evidence stream (geo7c reentrancy: a generator
    # flipping a dead state's log_odds mid-yield
    # resurrected it, because pre_lo was read after).
    _sfields = _real_fields(state, ValidityState)
    _pre_lo = ValidityState._log_odds(state)
    _prior0 = _prior(_sfields.get("prior")) \
        if _sfields is not None else 0.05
    _bars0 = _count(_sfields.get("bars_judged")) \
        if _sfields is not None else None
    _hist0 = _sfields.get("history") \
        if _sfields is not None else None
    # Geo13c weights TOCTOU: a generator mutating the
    # caller's weights mid-rejudge persisted the mute.
    _caller_weights = weights
    _caller_w_snap = None
    _wf0 = _real_fields(weights, EvidenceWeights)
    if _wf0 is not None and isinstance(
            _wf0.get("weights"), dict):
        _caller_w_snap = (
            dict(_stored_items(_wf0["weights"], 100000)),
            _wf0.get("outcomes"))
    _wfields = _real_fields(weights, EvidenceWeights)
    if _wfields is None:
        weights = EvidenceWeights()
    else:
        _stored_w = _wfields.get("weights")
        weights = EvidenceWeights(
            weights=dict(_stored_items(_stored_w, 100000))
            if isinstance(_stored_w, dict)
            else dict(_DEFAULT_WEIGHTS),
            outcomes=_count(_wfields.get("outcomes")) or 0)
    by_name: dict[str, list] = {}
    with _FrozenConstants():
        _items = _evidence_items(evidence)
    if _caller_w_snap is not None:
        try:
            object.__setattr__(
                _caller_weights, "weights",
                dict(_caller_w_snap[0]))
            object.__setattr__(
                _caller_weights, "outcomes",
                _caller_w_snap[1])
        except Exception:  # noqa: BLE001,S110
            pass
    for item in _items:
        if isinstance(item, Evidence):
            # Revalidate at the boundary: a forged reading
            # (NaN value, inf force, variant-spelled age)
            # argues as the neutral/canonical reading it
            # sanitizes to, never as forged.
            ev = _sound_evidence(item)
            by_name.setdefault(ev.name, []).append(ev)
    # Value averages (one voice); force takes the strongest
    # reading — averaging diluted a breach force-kill with a
    # neutral duplicate of the same producer.
    # Singleton names reuse the reading itself: average of
    # one is itself, detail/force identical — only duplicate
    # names mint a merged Evidence.
    evidence = [
        evs[0] if len(evs) == 1 else
        Evidence(name,
                 sum(e.value for e in evs) / len(evs),
                 next((e.detail for e in evs if e.detail), ""),
                 # Strongest force wins; an equal-and-opposite
                 # tie fails closed (the kill fact is not
                 # outvoted by list order).
                 max(evs, key=lambda e: (
                     abs(e.force), -e.force)).force)
        for name, evs in by_name.items()]
    total_w = 0.0
    weighted = 0.0
    force_pos = 0.0
    force_neg = 0.0
    movers = []
    for ev in evidence:
        # Unbound: a subclass weight() returning 0 for kill
        # evidence must not suppress erosion.
        w = EvidenceWeights.weight(weights, ev.name)
        contrib = w * float(ev.value)
        total_w += w
        weighted += contrib
        # Force is log-odds added directly, unweighted: a
        # learned weight faded to 0.05 muted a breach to
        # -0.2 and the setup survived its invalidation.
        f = float(ev.force)
        if f > 0:
            force_pos += f
        else:
            force_neg += f
        movers.append({
            "name": ev.name, "value": round(float(ev.value), 3),
            "weight": round(w, 3),
            "contribution": round(contrib + f, 4),
            "detail": ev.detail})
    accum = (weighted / math.sqrt(total_w)
             if total_w > 0 else 0.0)
    fields = {"prior": _prior0, "bars_judged": _bars0,
              "history": _hist0}
    pre_lo = _pre_lo
    # One bar's positive move is capped (_POS_MOVE_MAX):
    # support stacking cannot outvote a breach force.
    # Negative moves stay uncapped — erosion is fail-closed.
    move = _GAIN * accum
    pos_move = min(_POS_MOVE_MAX, max(move, 0.0) + force_pos)
    neg_move = min(move, 0.0) + force_neg
    new_lo = max(-_LOG_ODDS_MAX, min(_LOG_ODDS_MAX, (
        _DECAY * pre_lo + pos_move + neg_move)))
    if _sigmoid(pre_lo) < _KILL_CONVICTION:
        # Dead is terminal for the state: neutral decay
        # toward 0.5 (or a supportive bar after the caller
        # crashed before its terminal transition) must never
        # resurrect a collapsed setup.  Further erosion is
        # still journaled; recovery above the floor is not.
        new_lo = min(new_lo, pre_lo)
    # Geo13c descriptor state: forged fields are dead and
    # the write-back must not crash the judgement.
    try:
        object.__setattr__(
            state, "prior", _prior(fields.get("prior")))
        object.__setattr__(state, "log_odds", new_lo)
        object.__setattr__(
            state, "bars_judged",
            min(10 ** 9,
                (_count(fields.get("bars_judged")) or 0) + 1))
        object.__setattr__(
            state, "last_evidence",
            [_copy_evidence(e) for e in evidence])
    except Exception:  # noqa: BLE001,S110
        pass
    movers.sort(key=lambda m: -abs(m["contribution"]))
    # Copies: mutating the verdict's movers must not rewrite
    # the state's journaled movers (and vice versa).
    try:
        object.__setattr__(
            state, "last_movers", [dict(m) for m in movers])
    except Exception:  # noqa: BLE001,S110
        pass
    conv = _sigmoid(new_lo)
    verdict = Verdict(
        conviction=conv, alive=conv >= _KILL_CONVICTION,
        movers=movers, evidence=list(evidence), detail="")
    verdict.detail = (verdict.keep_detail() if verdict.alive
                      else verdict.kill_detail())
    history = fields.get("history")
    if type(history) is not list:
        # A list subclass that raises on append (or junk)
        # cannot crash the judgment after conviction moved.
        stored_hist = _stored_seq(history, 200)
        history = ([_copy_plain(h) for h in stored_hist
                    if isinstance(h, dict)]
                   if stored_hist is not None else [])
    elif len(history) > 199:
        history = [_copy_plain(h) if isinstance(h, dict) else h
                   for h in history[-199:]]
    try:
        object.__setattr__(state, "history", history)
    except Exception:  # noqa: BLE001,S110
        pass
    history.append({
        "bars_judged": min(
            10 ** 9, (_count(fields.get("bars_judged"))
                      or 0) + 1),
        "conviction": round(conv, 4),
        "alive": verdict.alive,
        "top_mover": movers[0]["name"] if movers else None})
    return verdict


# ------------------------------------------------------- evidence producers
# Open registry: a producer reads the context dict and returns
# Evidence or None (abstain).  Registering a new producer is
# adding a new reason a setup can live or die — the shipped set
# is a starting vocabulary, never claimed exhaustive.
#
# Context contract (all optional except direction/level):
#   direction: +1/-1        level: entry price
#   invalidation: float     zone: (bottom, top) | None
#   target: float | None    atr: float (entry-clock Wilder ATR)
#   frames: {tf: {"open","high","low","close": array-like,
#                 "hour": array-like | None}}  last bar = closed
#   entry_tf: str           price: float (last close/mid)
#   current_score, score_floor, placed_score
#   regime_direction: int   age_bars: int (evidence only)
#   bars_in_zone: int       touches: int (zone penetrations)
#   extra: list[Evidence]   caller-supplied readings

_PRODUCERS: list = []


def register_producer(fn):
    try:
        duplicate = any(fn is known for known in _PRODUCERS)
    except Exception:  # noqa: BLE001 — forged registry
        duplicate = True
    if callable(fn) and not duplicate:
        _PRODUCERS.append(fn)
    return fn


def _copy_ctx_value(v, depth: int = 0):
    """Copy one context value for a producer snapshot.

    Containers, Evidence and array-likes are copied: a
    vandal producer appended a force-kill to the shared
    ``extra`` list (injected into the gather), rewrote the
    caller's zone list, and mutated the caller's numpy
    frame in place for later producers."""
    if isinstance(v, Evidence):
        return _copy_evidence(v)
    if depth > 4:
        return None  # geo7c: deep alias let a vandal
        # producer rewrite the caller's nested containers
    if isinstance(v, dict):
        copied = {_copy_ctx_value(k, depth + 1)
                  if isinstance(k, Evidence) else k:
                  _copy_ctx_value(val, depth + 1)
                  for k, val in _stored_items(v, 10000)}
        if type(v).__name__ == "Counter":
            from collections import Counter as _C13
            return _C13(copied)
        return copied
    if _is_mapping13(v):
        from types import MappingProxyType as _P13
        return _P13({k: _copy_ctx_value(val, depth + 1)
                     for k, val in _items13(v, 10000)
                     or []})
    stored = _stored_seq(v, _MAX_BARS + 1)
    if stored is not None:
        if len(stored) > _MAX_BARS:
            # Never truncate: a frame list cut to its first
            # bars is stale evidence read as current.  The
            # container copy still breaks append/mutation of
            # the list itself; _arr abstains past the cap.
            full = _stored_seq(v, 10 ** 9)
            return full if isinstance(v, list) else tuple(full)
        copied = [_copy_ctx_value(x, depth + 1) for x in stored]
        return copied if isinstance(v, list) else tuple(copied)
    if isinstance(v, (set, frozenset)):
        # Stored items, never a lying subclass __iter__.
        get = set.__iter__ if isinstance(v, set) \
            else frozenset.__iter__
        return type(v)(tuple(get(v))[:10000])
    # Array-like (numpy frame columns): copy so in-place
    # writes cannot reach the caller or later producers.
    # Only an exact ndarray copies itself (geo7c: a lying
    # copy() claimed intact bars); other array-likes
    # materialize once, bounded, so every producer reads
    # the same snapshot.
    if type(v).__module__ == "numpy" \
            and type(v).__name__ == "ndarray":
        try:
            return v.copy()
        except Exception:  # noqa: BLE001 — read as-is
            return v
    if hasattr(v, "__next__") or (
            hasattr(v, "shape") and hasattr(v, "__iter__")):
        out = []
        try:
            for item in islice(iter(v), _MAX_BARS + 1):
                out.append(item)  # noqa: PERF402 — prefix kept on stream death
        except Exception:  # noqa: BLE001,S110 — keep yielded prefix
            pass
        return out
    return v


def _ctx_snapshot(ctx: dict) -> dict:
    """Per-producer context copy: every container value is
    copied, so a producer cannot rewrite the bars,
    direction, zone or extra readings a later producer (or
    the caller) reads."""
    return {k: _copy_ctx_value(v)
            for k, v in _items13(ctx, 10000) or []}


def _registry(_shipped=None) -> tuple:
    """Shipped producers always gather (geo8c: clearing the
    public registry removed the breach producer and a
    breached setup argued support); registered extras join
    them, identity-deduped.  Removing an extra from
    ``_PRODUCERS`` still unregisters it.  The shipped tuple
    is captured as a default at import (geo9c: rebinding
    ``_SHIPPED_PRODUCERS = ()`` removed them all)."""
    out = list(_shipped if _shipped is not None
               else _SHIPPED_PRODUCERS)
    try:
        extras = list(_PRODUCERS)
    except Exception:  # noqa: BLE001 — forged registry
        extras = []
    for fn in extras:
        if callable(fn) and not any(fn is k for k in out):
            out.append(fn)
    return tuple(out)


def producers() -> list:
    return list(_registry())


_CTX_KEYS = frozenset({
    "direction", "level", "invalidation", "zone", "target",
    "atr", "frames", "entry_tf", "price", "current_score",
    "score_floor", "placed_score", "regime_direction",
    "age_bars", "bars_in_zone", "touches", "extra", "kind",
    "hour_utc", "atr_ratio", "recent_move_atr"})
_FRAME_COLS = frozenset(
    {"open", "high", "low", "close", "volume", "hour"})


_CLOCK_ALIASES = {
    "1H": "H1", "60M": "H1", "4H": "H4", "240M": "H4",
    "1D": "D1", "D": "D1", "1440M": "D1", "15M": "M15",
    "5M": "M5", "1M": "M1", "30M": "M30",
    # Synonym clocks (geo10c: the breach close sat on a
    # "60min"/"hourly" clock and read absent).
    "60MIN": "H1", "HOUR": "H1", "HOURLY": "H1",
    "1HOUR": "H1", "240MIN": "H4", "4HOUR": "H4",
    "DAILY": "D1", "1DAY": "D1", "15MIN": "M15",
    "5MIN": "M5", "1MIN": "M1", "30MIN": "M30"}
# Ctx synonym keys (geo10c: stop_loss/take_profit
# contradicting invalidation/target were ignored and the
# incoherent geometry argued support).
_CTX_SYNONYMS = {
    "stop_loss": "invalidation", "stop": "invalidation",
    "sl": "invalidation", "take_profit": "target",
    "tp": "target", "target_price": "target",
    "entry_price": "level", "current_price": "price",
    "last_price": "price", "close_price": "price",
    # Geo11c plain-English spellings contradicting the
    # canonical geometry were ignored whole.
    "invalidation_level": "invalidation",
    "invalidation_price": "invalidation",
    "invalid_below": "invalidation",
    "invalid_above": "invalidation",
    "kill_level": "invalidation",
    "kill_price": "invalidation",
    "thesis_invalid_below": "invalidation",
    "thesis_invalid_above": "invalidation",
    "stop_price": "invalidation",
    "stop_level": "invalidation",
    "stop_loss_price": "invalidation",
    "stop_loss_level": "invalidation",
    "take_profit_price": "target",
    "take_profit_level": "target",
    "profit_target": "target",
    "goal_price": "target",
    "target_level": "target",
    "tp_price": "target",
    "exit_price": "target",
    "entry": "level",
    "entry_level": "level",
    "fill_price": "level",
    "planned_entry": "level"}
_ZONE_SYNONYMS = {
    "low": "bottom", "lower": "bottom", "floor": "bottom",
    "min": "bottom", "zone_bottom": "bottom",
    "high": "top", "upper": "top", "ceiling": "top",
    "max": "top", "zone_top": "top"}
_COL_ALIASES = {
    "o": "open", "h": "high", "l": "low", "c": "close",
    "vol": "volume", "v": "volume",
    "closing_price": "close", "opening_price": "open"}


def _key_text(k):
    """Key as text: bytes keys spell the key they carry
    (geo8c: b"price" breached while producers abstained)."""
    if isinstance(k, str):
        return k
    if isinstance(k, (bytes, bytearray)):
        try:
            return bytes(k).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            return None
    return None


def _clock_name(k):
    """Canonical clock: "1h"/"H 1"/"60m" are H1 (geo8c: the
    breach close sat on an aliased clock and read absent)."""
    text = _key_text(k)
    if text is None:
        return None
    name = _canonical_name(text).upper().replace("_", "")
    return _CLOCK_ALIASES.get(name, name)


def _col_name(k):
    text = _key_text(k)
    if text is None:
        return None
    name = _affix_canon(_canonical_name(text))
    return _COL_ALIASES.get(name, name)


_NAMESPACE_KEYS13 = frozenset({
    "direction", "level", "invalidation", "target",
    "price", "atr", "zone", "extra", "frames", "entry_tf",
    "kind", "alive", "valid", "still_valid", "is_valid",
    "note", "status", "verdict", "eligible", "bottom",
    "top", "low", "high", "entry", "side", "regime",
    "narrative", "value", "last", "current"})


def _stored_namespace(v):
    """Stored __dict__ of a namespace-like wrapper, or None
    (geo11c: SimpleNamespace ctx/zone abstained whole, and
    a lying price property claimed intact over a stored
    breach — stored fields win, getters never run).
    Geo13c: plain class attributes are fields too (a
    class-attr ctx hid its breach whole); a descriptor
    over a known field with no stored value is corrupt
    (it can flip after any gate); __getattr__ fields are
    probed twice and must agree."""
    if isinstance(v, dict) or v is None:
        return None
    if _is_mapping13(v):
        return dict(_items13(v, 10000) or [])
    for cls in type(v).__mro__:
        if cls is object:
            continue
        _ga = cls.__dict__.get("__getattribute__")
        if _ga is not None and type(_ga).__name__ \
                != "wrapper_descriptor":
            return None
        _desc = cls.__dict__.get("__dict__")
        if _desc is not None and type(_desc).__name__ \
                not in ("getset_descriptor",
                        "member_descriptor"):
            return None
    try:
        fields = object.__getattribute__(v, "__dict__")
    except Exception:  # noqa: BLE001
        fields = None
    out = dict(_stored_items(fields, 10000)) \
        if isinstance(fields, dict) else {}
    corrupt = False
    for cls in reversed(type(v).__mro__):
        if cls is object:
            continue
        for attr, member in list(cls.__dict__.items()):
            if attr.startswith("_"):
                continue
            if hasattr(member, "__get__"):
                if attr in _NAMESPACE_KEYS13 \
                        and attr not in out:
                    corrupt = True
                continue
            if callable(member):
                continue
            out.setdefault(attr, member)
    if any("__getattr__" in cls.__dict__
           for cls in type(v).__mro__):
        for attr in _NAMESPACE_KEYS13:
            if attr in out:
                continue
            try:
                first = getattr(v, attr)
                second = getattr(v, attr)
            except Exception:  # noqa: BLE001,S112
                continue
            if type(first) is not type(second) or (
                    type(first) in (int, float, str, bool)
                    and first != second):
                corrupt = True
                continue
            out[attr] = first
    if corrupt:
        out["__descriptor_corrupt13__"] = True
    return out or None


def _verdict_dead(key, v) -> bool:
    """Plain verdict dissent (geo11c): still_valid=false /
    expired=true / breached=true in ctx argued nothing.
    A bare expiry timestamp is not a verdict — age weight
    is exactly 0 and expiry alone never kills."""
    # Phrase dissent under any key (geo12c).
    if _phrase_dead(v):
        return True
    key = _affix_canon(key)
    if key in ("still_valid", "is_valid", "valid",
               "alive", "is_alive", "living", "active"):
        if v is False or (
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and _fin(v) == 0):
            return True
        return isinstance(v, str) and _canonical_name(v) in (
            "false", "no", "dead", "off", "invalid",
            "expired", "not_alive", "no_longer_valid")
    if key in ("validity", "status", "state", "verdict"):
        return isinstance(v, str) and _canonical_name(v) in (
            "false", "no", "dead", "off", "invalid",
            "expired", "killed", "terminated", "void")
    if key in ("expired", "is_expired", "breached",
               "invalidation_breached", "dead", "killed"):
        if v is True or (
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and _fin(v) == 1):
            return True
        return isinstance(v, str) and _canonical_name(v) in (
            "true", "yes", "1", "dead", "expired")
    return False


def _canonical_ctx(ctx):
    """(canonical ctx, corrupt?) — respelled known keys are
    the key (geo7c: "price\u200b" breached while exact
    "price" read intact and masked the breach); duplicate
    canonical known keys / clocks / frame columns with
    differing values are a corrupt record, fail-closed."""
    out: dict = {}
    # Never truncate (geo10c: the breached price past the
    # 10000th junk key was dropped).
    corrupt = _is_mapping13(ctx) and len(
        _items13(ctx, 10001) or []) > 10000
    if isinstance(ctx, dict) and ctx.get(
            "__descriptor_corrupt13__") is True:
        corrupt = True

    def _put(store, key, value):
        nonlocal corrupt
        if key in store:
            # Geo13c evil equality: a duplicate claiming
            # eq-True over a differing stored value is two
            # truths, never the same reading.
            old = store[key]
            same = old is value or (
                type(old) is type(value)
                and type(old) in (int, float, str, bool)
                and old == value)
            if not same:
                corrupt = True
            return
        store[key] = value

    for k, v in _items13(ctx, 10000) or []:
        text = _key_text(k)
        canon = _canonical_name(text) if text is not None \
            else None
        # Phrase key asserted true (geo12c):
        # {"setup is dead": True} argued nothing; asserted
        # false is the negation and stands.
        if canon is not None and _phrase_dead(canon) \
                and (v is True or (
                    isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and _fin(v) == 1)):
            corrupt = True
        canon = _affix_canon(canon)
        canon = _CTX_SYNONYMS.get(canon, canon)
        if canon in _CTX_KEYS:
            _put(out, canon, v)
        else:
            _put(out, k, v)
    # Nested wrappers (geo11c): setup/geometry/plan/trade
    # carrying contradicting geometry or a dead verdict
    # were ignored while the flat reading argued support.
    for _wrap in ("setup", "geometry", "plan", "trade",
                  "position", "order"):
        _wv = out.get(_wrap)
        _sub = _wv if _is_mapping13(_wv) \
            else _stored_namespace(_wv)
        if not isinstance(_sub, dict):
            continue
        if _sub.get("__descriptor_corrupt13__") is True:
            corrupt = True
        for k, v in _stored_items(_sub, 10000):
            text = _key_text(k)
            if text is None:
                continue
            canon = _canonical_name(text)
            if _verdict_dead(canon, v):
                corrupt = True
            canon = _affix_canon(canon)
            canon = _CTX_SYNONYMS.get(canon, canon)
            if canon in _CTX_KEYS:
                _put(out, canon, v)
            elif canon == "zone" and "zone" not in out:
                out["zone"] = v
    # Value wrappers (geo11c): invalidation={"level": X} /
    # price={"last": X} abstained every producer.
    for _key in ("level", "invalidation", "target",
                 "price", "atr"):
        _wv = out.get(_key)
        _sub = _wv if _is_mapping13(_wv) \
            else _stored_namespace(_wv)
        if isinstance(_sub, dict):
            if _sub.get("__descriptor_corrupt13__") is True:
                corrupt = True
            _cands = []
            for k, v in _stored_items(_sub, 10000):
                text = _key_text(k)
                if text is None:
                    continue
                canon = _affix_canon(_canonical_name(text))
                canon = _CTX_SYNONYMS.get(canon, canon)
                if canon in ("value", "price", "level",
                             "last", "current", _key):
                    _cands.append(v)
            if _cands:
                if any(c is not _cands[0] and c != _cands[0]
                       for c in _cands[1:]):
                    corrupt = True
                out[_key] = _cands[0]
    # Top-level zone edges (geo11c): zone_bottom/zone_top
    # beside the flat geometry hid the far edge.
    _zb = out.pop("zone_bottom", None)
    _zt = out.pop("zone_top", None)
    # Keys may have been stored under original spelling.
    for _k in list(out):
        _t = _key_text(_k)
        if _t is not None and _affix_canon(
                _canonical_name(_t)) in (
                "zone_bottom", "zone_top"):
            if _affix_canon(
                    _canonical_name(_t)) == "zone_bottom":
                _zb = out.pop(_k)
            else:
                _zt = out.pop(_k)
    if _zb is not None or _zt is not None:
        if "zone" not in out:
            out["zone"] = {"bottom": _zb, "top": _zt}
        else:
            _cb, _ct = _zone_bounds(out.get("zone"))
            if (_zb is not None and _cb is not None
                    and _pos(_zb) != _cb) or (
                    _zt is not None and _ct is not None
                    and _pos(_zt) != _ct):
                corrupt = True
    # Price synonyms (geo11c): bid/ask/market/spot/mid
    # through invalidation was not a price fact.  They
    # legitimately differ from price by the spread, so
    # they dissent only on breach / foreign scale (the
    # gather check), never as duplicate-canonical corrupt.
    _dissent = []
    for _k in list(out):
        _t = _key_text(_k)
        if _t is None:
            continue
        _canon = _affix_canon(_canonical_name(_t))
        if _canon in ("market_price", "spot_price",
                      "mid_price", "bid", "ask",
                      "bid_price", "ask_price", "spot",
                      "mid"):
            _dissent.append(out[_k])
            if "price" not in out and _canon in (
                    "market_price", "spot_price",
                    "mid_price", "spot", "mid"):
                out["price"] = out[_k]
    if _dissent:
        out["_price_dissent"] = _dissent
    # Verdict dissent at top level (geo11c).
    for _k, _v in list(out.items()):
        _t = _key_text(_k)
        if _t is not None and _verdict_dead(
                _canonical_name(_t), _v):
            corrupt = True
    frames = out.get("frames")
    if _is_mapping13(frames):
        canon_frames: dict = {}
        ambiguous_clocks = set()
        for k, v in _items13(frames, 10000) or []:
            clock = _clock_name(k)
            if clock is None:
                continue
            if _is_mapping13(v):
                frame: dict = {}
                for fk, fv in _items13(v, 10000) or []:
                    col = _col_name(fk)
                    if col in _FRAME_COLS:
                        _put(frame, col, fv)
                    else:
                        _put(frame, fk, fv)
                v = frame
            # Duplicate canonical clock is ambiguous:
            # drop that clock, other clocks still read
            # (geo6c pinned shape, not a corrupt record).
            if clock in canon_frames:
                ambiguous_clocks.add(clock)
            canon_frames[clock] = v
        for clock in ambiguous_clocks:
            canon_frames.pop(clock, None)
        out["frames"] = canon_frames
    return out, corrupt


def _geometry_kill(ctx):
    """Incoherent level/invalidation/target/zone geometry
    is overwhelming evidence, never an abstention other
    producers outvote (geo7c: invalidation on the profit
    side + target on the loss side argued support)."""
    # Huge-int geometry (geo11c): price/invalidation/
    # target/atr at 10**400 overflowed _pos to None and
    # every producer abstained — incoherent, not absent.
    # ATR is scale, not geometry (battery76 slice A): a
    # corrupt/huge ATR beside a plain close-through-
    # invalidation fact must not rename the breach
    # geometry_incoherence — the breach producer owns that
    # fact and needs no scale.  Huge ATR with no breach
    # still incoheres below; huge price/invalidation/
    # target corrupt the breach fact itself and always do.
    _bd = _dir(ctx.get("direction"))
    _binv = _pos(ctx.get("invalidation"))
    _bprice = _pos(ctx.get("price"))
    _blevel = _pos(ctx.get("level"))
    _breach_fact = (
        _bd is not None and _binv is not None
        and _bprice is not None
        and (_blevel is None
             or (_blevel - _binv) * _bd > 0)
        and (_binv - _bprice) * _bd > 0)
    for _key in ("direction", "level", "invalidation",
                 "target", "price", "atr"):
        if _key == "atr" and _breach_fact:
            continue
        _v = ctx.get(_key)
        if isinstance(_v, int) and not isinstance(_v, bool) \
                and abs(int.__int__(_v)) > 10 ** 15:
            return f"{_key} huge-int foreign scale"
        if type(_v) is float and abs(_v) > 1e15:
            return f"{_key} huge foreign scale"
    _zone_raw = ctx.get("zone")
    _zone_vals = []
    if isinstance(_zone_raw, (list, tuple)):
        _zone_vals = _stored_seq(_zone_raw, 4) or []
    elif isinstance(_zone_raw, dict):
        _zone_vals = [v for _k, v in
                      _stored_items(_zone_raw, 100)]
    for _v in _zone_vals:
        if isinstance(_v, int) and not isinstance(_v, bool) \
                and abs(int.__int__(_v)) > 10 ** 15:
            return "zone huge-int foreign scale"
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    level = _pos(ctx.get("level"))
    inv = _pos(ctx.get("invalidation"))
    target = _pos(ctx.get("target"))
    # Unit/numeric dress (geo11c): a wrong-side target or
    # invalidation in dress ("3600 pts") incoheres; dress
    # is read only in the kill direction, never support.
    for _name in ("level", "invalidation", "target"):
        if locals()[_name if _name != "invalidation"
                    else "inv"] is None:
            _cand = _dress_num(ctx.get(_name))
            if _cand is not None and _cand > 0:
                if _name == "level":
                    level = _cand
                elif _name == "invalidation":
                    inv = _cand
                else:
                    target = _cand
    if level is None:
        # Invalidation beyond target is incoherent with or
        # without a level (geo8c: no level abstained it).
        if inv is not None and target is not None \
                and (target - inv) * d <= 0:
            return "invalidation beyond target"
        # Foreign-scale zone vs price (geo10c: a cents
        # zone read intact against a 3690 price when no
        # level was supplied).
        _zb, _zt = _zone_bounds(ctx.get("zone"))
        _price = _pos(ctx.get("price"))
        if _zb is not None and _zt is not None \
                and _price is not None and (
                    _zb > _price * 2.0
                    or _zt < _price / 2.0):
            return "zone foreign scale vs price"
        return None
    # Epsilon distances are degenerate geometry (geo8c: an
    # invalidation a hair under level / target a hair over
    # it argued support through rescore).
    eps = level * 1e-6
    # Foreign-scale geometry (geo10c): price/target/stop
    # an order of magnitude from the level is a corrupt
    # feed splice, not a setup — rescore argued support
    # over a 10x price.
    price = _pos(ctx.get("price"))
    if price is None:
        _cand = _dress_num(ctx.get("price"))
        price = _cand if _cand is not None and _cand > 0 \
            else None
    for _name, _val in (("price", price),
                        ("invalidation", inv),
                        ("target", target)):
        if _val is not None and not 0.5 <= _val / level <= 2.0:
            return f"{_name} foreign scale vs level"
    if inv is not None and (level - inv) * d <= eps:
        return "invalidation not on the loss side of level"
    if target is not None and (target - level) * d <= eps:
        return "target not on the profit side of level"
    if _zone_corrupt(ctx.get("zone")):
        return "zone bounds duplicate or ambiguous"
    bottom, top = _zone_bounds(ctx.get("zone"))
    if bottom is None or top is None:
        # Dress bounds (geo9c): an inverted zone in string
        # dress abstained instead of incohering.
        db, dt = _zone_bounds_dress(ctx.get("zone"))
        if db is not None and dt is not None \
                and dt - db <= db * 1e-6:
            return "zone inverted or zero-width"
        return None
    if top - bottom <= bottom * 1e-6:
        return "zone inverted or zero-width"
    # Absurd width / foreign scale (geo9c): a 100-10000 zone
    # argued level support on trivial overlap, and a cents-
    # scale 36.9-37 zone read "intact" against a 3690 price.
    atr = _atr(ctx)
    if atr is not None and top - bottom > 20.0 * atr:
        return "zone absurdly wide"
    if bottom > level * 2.0 or top < level / 2.0:
        return "zone foreign scale vs level"
    return None


def _zone_bounds_dress(zone):
    """Zone bounds reading numeric dress, or (None, None)."""
    zone = _unwrap_zone(zone)
    if isinstance(zone, dict):
        vals = {}
        for k, v in _stored_items(zone, 10000):
            text = _key_text(k)
            if text is not None:
                name = _ZONE_SYNONYMS.get(
                    _affix_canon(_canonical_name(text)),
                    _affix_canon(_canonical_name(text)))
                vals[name] = v
        raw = (vals.get("bottom"), vals.get("top"))
    else:
        stored = _stored_seq(zone, 4)
        raw = tuple(stored) if stored is not None \
            and len(stored) == 2 else (None, None)
    out = []
    for i, v in enumerate(raw):
        f = _pos(v)
        if f is None:
            dress = _dress_num(v)
            f = dress if dress is not None and dress > 0 \
                else None
        # Exact hair (geo12c): a Decimal far edge a hair
        # past its float rounding hid the penetration.
        if f is not None and type(v) in (Decimal, Fraction):
            try:
                exact = Fraction(v)
            except (ValueError, OverflowError):
                exact = None
            if exact is not None and i == 0 \
                    and exact > Fraction(f):
                f = math.nextafter(f, math.inf)
            elif exact is not None and i == 1 \
                    and exact < Fraction(f):
                f = math.nextafter(f, -math.inf)
        out.append(f)
    return out[0], out[1]


def _dress_breach(ctx):
    """Breach fact in numeric dress, or None (geo9c): price
    "3670" through invalidation abstained the breach producer
    while rescore argued support.  Dress is honored only in
    the dead direction, as in restore."""
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    price_raw, inv_raw = ctx.get("price"), ctx.get("invalidation")
    # Exact hair (geo12c): Decimal/Fraction price a hair
    # through invalidation rounded onto it in float and
    # abstained; exactly-at is not through and stands.
    if type(price_raw) in (Decimal, Fraction) or \
            type(inv_raw) in (Decimal, Fraction):
        def _exact(v):
            if type(v) in (Decimal, Fraction):
                try:
                    return Fraction(v)
                except (ValueError, OverflowError):
                    return None
            f = _pos(v)
            return Fraction(f) if f is not None else None

        exact_price, exact_inv = _exact(price_raw), \
            _exact(inv_raw)
        if exact_price is not None and exact_inv is not None \
                and exact_price > 0 and exact_inv > 0:
            level = _pos(ctx.get("level"))
            if level is not None and \
                    (Fraction(level) - exact_inv) * d <= 0:
                return None
            if (exact_inv - exact_price) * d > 0:
                return Evidence(
                    "invalidation_breach", -1.0,
                    "close through invalidation "
                    "(exact dress read)", force=-4.0)
            return None
    price, inv = _pos(price_raw), _pos(inv_raw)
    dress = False
    if price is None:
        cand = _dress_num(price_raw)
        if cand is not None and cand > 0:
            price, dress = cand, True
    if inv is None:
        cand = _dress_num(inv_raw)
        if cand is not None and cand > 0:
            inv, dress = cand, True
    if not dress or price is None or inv is None:
        return None
    level = _pos(ctx.get("level"))
    if level is not None and (level - inv) * d <= 0:
        return None
    if (inv - price) * d > 0:
        return Evidence(
            "invalidation_breach", -1.0,
            f"close {price:.2f} through invalidation "
            f"{inv:.2f} (dress read)",
            force=-4.0)
    return None


def _zone_corrupt(zone) -> bool:
    """Duplicate canonical zone bounds with differing values
    (geo8c: a respelled second bottom masked the far edge)."""
    zone = _unwrap_zone(zone)
    if not isinstance(zone, dict):
        return False
    seen: dict = {}
    for k, v in _stored_items(zone, 10000):
        text = _key_text(k)
        if text is None:
            continue
        name = _ZONE_SYNONYMS.get(
            _affix_canon(_canonical_name(text)),
            _affix_canon(_canonical_name(text)))
        if name in ("bottom", "top"):
            if name in seen and seen[name] is not v:
                try:
                    if seen[name] != v:
                        return True
                except Exception:  # noqa: BLE001
                    return True
            seen[name] = v
    return False


def _unwrap_zone(zone, depth=0):
    """Nested zone wrapper (geo11c): {"bounds": {...}} /
    {"range": [lo, hi]} / namespace zone hid the far
    edge.  Stored payloads only."""
    if depth > 4:
        return zone
    sub = zone if isinstance(zone, dict) \
        else _stored_namespace(zone)
    if isinstance(sub, dict):
        vals = {}
        for k, v in _stored_items(sub, 10000):
            text = _key_text(k)
            if text is not None:
                vals[_affix_canon(
                    _canonical_name(text))] = v
        if not any(_ZONE_SYNONYMS.get(k, k) in
                   ("bottom", "top") for k in vals):
            for key in ("zone", "bounds", "range", "band"):
                if key in vals:
                    return _unwrap_zone(vals[key], depth + 1)
        return sub
    return zone


def _zone_bounds(zone):
    zone = _unwrap_zone(zone)
    if isinstance(zone, (set, frozenset)):
        # A two-price set is the zone (geo10c: set bounds
        # abstained the far-edge read); order is sorted,
        # never iteration order.
        get = set.__iter__ if isinstance(zone, set) \
            else frozenset.__iter__
        vals = [_pos(v) for v in get(zone)]
        if len(vals) == 2 and all(v is not None
                                  for v in vals):
            return min(vals), max(vals)
        return None, None
    if isinstance(zone, dict):
        if _zone_corrupt(zone):
            return None, None
        vals = {}
        for k, v in _stored_items(zone, 10000):
            text = _key_text(k)
            if text is not None:
                name = _ZONE_SYNONYMS.get(
                    _affix_canon(_canonical_name(text)),
                    _affix_canon(_canonical_name(text)))
                vals[name] = v
        return _pos(vals.get("bottom")), _pos(vals.get("top"))
    stored = _stored_seq(zone, 4)
    if stored is not None and len(stored) == 2:
        return _pos(stored[0]), _pos(stored[1])
    return None, None


# Exec13b container/infix/encoded dissent beside the
# judged setup: side=["sell"], nested=[{...}], x_side_x,
# a JSON note and a flags generator argued support.
_JUNK_CLAIM13 = object()


def _stored_rows14(value):
    """Stored builtin container elements, or None (exec14b
    container lies beside the judged setup)."""
    if isinstance(value, list):
        return list(list.__iter__(value))
    if isinstance(value, tuple):
        return list(tuple.__iter__(value))
    if isinstance(value, (set, frozenset)):
        get = set.__iter__ if isinstance(value, set) \
            else frozenset.__iter__
        return list(get(value))
    if isinstance(value, _deque14):
        return list(_deque14.__iter__(value))
    return None


def _iterable_rows14(value):
    stored = _stored_rows14(value)
    if stored is not None:
        return stored
    try:
        rows = list(value)
    except Exception:  # noqa: BLE001 - unreadable
        return None
    if not hasattr(value, "__next__"):
        try:
            again = list(value)
            flipped = len(again) != len(rows) or any(
                type(a) is not type(b) or a != b
                for a, b in zip(rows, again))
        except Exception:  # noqa: BLE001 - unreadable
            return None
        if flipped:
            return None
    return rows


def _claim_scalars13(value, depth=0):
    if depth > 3:
        return [_JUNK_CLAIM13]
    # Order13b bytes/deque/Counter container dress.
    if isinstance(value, (bytes, bytearray)):
        try:
            return [bytes(value).decode("utf-8", "strict")]
        except (UnicodeDecodeError, ValueError):
            return [_JUNK_CLAIM13]
    if isinstance(value, dict):
        rows = list(dict.values(value))
        if isinstance(value, _Counter14):
            rows = list(dict.keys(value)) + rows
        return [s for row in rows[:64]
                for s in _claim_scalars13(row, depth + 1)] \
            or [_JUNK_CLAIM13]
    if isinstance(value, (list, tuple, set, frozenset,
                          _deque14)) \
            or (hasattr(value, "__iter__")
                and not isinstance(value, (str, dict))):
        rows = _iterable_rows14(value)
        if rows is None:
            return [_JUNK_CLAIM13]
        if len(rows) > 64:
            return [_JUNK_CLAIM13]
        return [s for row in rows
                for s in _claim_scalars13(row, depth + 1)]
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        rows = []
        try:
            for item in value:
                rows.append(item)
                if len(rows) > 64:
                    return [_JUNK_CLAIM13]
        except Exception:  # noqa: BLE001 - unreadable
            return [_JUNK_CLAIM13]
        if not rows:
            return [_JUNK_CLAIM13]
        return [s for row in rows
                for s in _claim_scalars13(row, depth + 1)]
    return [value]


def _container_rows13(value):
    if isinstance(value, (list, tuple, set, frozenset,
                          _deque14)) \
            or (hasattr(value, "__iter__")
                and not isinstance(
                    value, (str, bytes, bytearray, dict))):
        rows = _iterable_rows14(value)
        if rows is None:
            return None
        return rows if len(rows) <= 64 else None
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        rows = []
        try:
            for item in value:
                rows.append(item)
                if len(rows) > 64:
                    return None
        except Exception:  # noqa: BLE001 - unreadable
            return None
        return rows or None
    return None


def _decoded_note_fields13(value):
    # Order13b encoded dress: hex / percent / HTML-entity /
    # reversed / single-quote JSON / colon form / semicolon
    # multi-pair / spaced-letter notes and folded duplicate
    # JSON keys argued support unread.
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    text = str.__str__(value).strip()
    if not text or len(text) > 4096:
        return None
    # Whole-note dress only: honest prose carrying a
    # "key: value" / "decision=abstain" fragment inside a
    # sentence is discussion, never an encoded dissent
    # record (rebuild funnel judgment reason).
    if not (text.startswith(("{", "[", "}", "]"))
            or " " not in text
            or re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*\s*[:=]\s*\S+"
                r"(?:\s*[;&]\s*[A-Za-z_][A-Za-z0-9_]*"
                r"\s*[:=]\s*\S+)*", text)
            or re.fullmatch(
                r"(?:[A-Za-z] ){2,}[A-Za-z]\s*=\s*"
                r"(?:[A-Za-z] )*[A-Za-z]", text)):
        return None
    candidates = [text, text[::-1]]
    # Exec14b separator dress: outcome->rejected.
    candidates.append(re.sub(r"\s*(?:->|=>)\s*", "=", text))
    try:
        candidates.append(codecs.decode(text, "rot_13"))
        candidates.append(
            codecs.decode(text[::-1], "rot_13"))
    except Exception:  # noqa: BLE001,S110 - not rot13
        pass
    candidates.append("".join(
        c for c in unicodedata.normalize("NFKD", text)
        if unicodedata.category(c)
        not in ("Cf", "Mn", "Me")))
    candidates.append(re.sub(
        r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b",
        lambda m: m.group(0).replace(" ", ""), text))
    _pct = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), text)
    # Exec14b double-percent / hex-entity dress.
    _pct = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), _pct)
    _ent = re.sub(
        r"&#(\d+);",
        lambda m: chr(int(m.group(1))), _pct)
    _ent = re.sub(
        r"&#[xX]([0-9a-fA-F]+);",
        lambda m: chr(int(m.group(1), 16)), _ent)
    for _name, _ch in (("&quot;", '"'), ("&apos;", "'"),
                       ("&lt;", "<"), ("&gt;", ">"),
                       ("&amp;", "&")):
        _ent = _ent.replace(_name, _ch)
    candidates.append(_ent)
    compact = re.sub(r"\s+", "", text)
    if len(compact) >= 8 and len(compact) % 2 == 0 \
            and re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            candidates.append(bytes.fromhex(
                compact).decode("utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not hex
            pass
    for decoder in (base64.b32decode, base64.b64decode):
        try:
            candidates.append(decoder(
                compact + "=" * (-len(compact) % 8)
            ).decode("utf-8", "strict"))
        except Exception:  # noqa: BLE001,S112 - not encoded
            continue
    merged = {}
    for cand in candidates:
        cand = cand.strip()
        if cand.startswith(("{", "[")):
            dup = []

            def _pairs(pairs, dup=dup):
                keys = [_canonical_name(k)
                        for k, _v in pairs]
                if len(keys) != len(set(keys)):
                    dup.append(True)
                return dict(pairs)

            parsed = None
            for _try in (cand, cand.replace("'", '"')):
                try:
                    parsed = json.loads(
                        _try, object_pairs_hook=_pairs)
                    break
                except Exception:  # noqa: BLE001,S112
                    continue
            if dup:
                return {"__duplicate_json__": True}
            if isinstance(parsed, dict):
                for _k, _v in parsed.items():
                    if _k in merged and merged[_k] != _v:
                        return {"__duplicate_json__": True}
                    merged[_k] = _v
                continue
            if isinstance(parsed, list):
                merged.setdefault("nested", parsed)
                continue
        for match in re.finditer(
                r"([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*"
                r"([^\s;,&]+)", cand):
            _k, _v = match.group(1), match.group(2)
            if _k in merged and merged[_k] != _v:
                return {"__duplicate_json__": True}
            merged.setdefault(_k, _v)
    return merged or None


@lru_cache(maxsize=8192)
def _canon_key13(key, known):
    if type(key) is not str:
        return None
    if key.startswith(("session_", "pin_bar")) \
            and key != "session_direction":
        return None
    name = _canonical_name(key)
    if name in known:
        return name
    if not name:
        return None
    segs = [s for s in name.split("_") if s not in (
        "x", "pre", "post", "my", "the", "a", "usd", "eur",
        "gbp", "jpy", "xau", "xauusd", "gold", "copy",
        "backup", "alt", "new", "old") and not s.isdigit()]
    joined = "_".join(segs)
    if joined in known:
        return joined
    compact = name.replace("_", "")
    for cand in known:
        fold = cand.replace("_", "")
        if len(fold) >= 5 and fold in compact:
            pre, _, post = compact.partition(fold)
            if len(pre) <= 3 and len(post) <= 3:
                return cand
    return None


def gather_evidence(ctx: dict) -> list:
    """Every registered producer reads the current context.
    A producer that crashes abstains — a failed read is not
    evidence against the setup.  The whole judgement runs
    under frozen globals (geo12c): a callback rebinding a
    helper/constant mid-gather is restored, never obeyed."""
    with _FrozenConstants():
        return _gather_evidence(ctx)


def _gather_evidence(ctx: dict) -> list:
    # Geo13c duplicate-key JSON ctx: two truths fail
    # closed; honest JSON is the record it spells.
    if isinstance(ctx, (str, bytes)):
        record = _load_record(ctx)
        if record is _CORRUPT_RECORD:
            return [Evidence(
                "invalidation_breach", -1.0,
                "duplicate-key JSON context — corrupt "
                "record", force=-4.0)]
        ctx = record if isinstance(record, dict) else {}
    if not _is_mapping13(ctx):
        # Namespace ctx (geo11c): stored fields are the
        # context; a lying getter never runs.
        ctx = _stored_namespace(ctx)
        if ctx is None:
            return []
    # Snapshot: a producer mutating ctx must not rewrite the
    # context later producers (or the caller) read — a vandal
    # producer flipped direction/price for the breach read.
    # Exec14b generator TOCTOU snapshot of the source
    # record identity before any scan consumes a claim.
    _orig_ctx14 = ctx if isinstance(ctx, dict) else None
    _orig14 = {k: dict.get(ctx, k)
               for k in ("direction", "level",
                         "invalidation", "price", "atr")} \
        if isinstance(ctx, dict) else {}
    ctx, corrupt = _canonical_ctx(ctx)
    if corrupt:
        return [Evidence(
            "invalidation_breach", -1.0,
            "duplicate canonical context keys — corrupt record",
            force=-4.0)]
    # Exec12b plain-English/nested direction dissent: side/
    # action/bias opposite the judged direction (or an
    # identity wrapper carrying it) argued support for the
    # opposite trade.  Agreeing synonyms stand.
    _ctx_dir = _dir(ctx.get("direction"))
    if _ctx_dir is not None:
        _dissent = False

        def _dir_dissent(fields, depth=0):
            if depth > 3 or not isinstance(fields, dict):
                return False
            for _k, _v in fields.items():
                _canon = _canon_key13(_k, (
                    "side", "action", "trade_side", "bias",
                    "long_short", "buy_sell",
                    "session_direction", "direction",
                    "position_direction", "stance", "lean",
                    "orientation", "exposure",
                    "conviction_side",
                    "bias_side", "trade_direction", "order_direction",
                    "entry_direction", "signal_direction", "position_bias",
                    "market_bias", "directional_bias",
                    "nested", "signal", "candidate", "meta",
                    "details", "wrapper", "payload", "note",
                    "message", "warning",
                    "__duplicate_json__"))
                if _canon == "__duplicate_json__":
                    return True
                if _canon in (
                        "side", "action", "trade_side",
                        "bias", "long_short", "buy_sell",
                        "session_direction",
                        "position_direction", "stance",
                        "lean", "orientation", "exposure",
                        "conviction_side",
                        "bias_side", "trade_direction", "order_direction",
                        "entry_direction", "signal_direction",
                        "position_bias", "market_bias", "directional_bias",) or (
                        _canon == "direction" and depth > 0):
                    for _scalar in _claim_scalars13(_v):
                        _claim = _dir(_scalar)
                        if _scalar is _JUNK_CLAIM13 or (
                                _claim is not None
                                and _claim != _ctx_dir):
                            return True
                elif _canon in ("note", "message",
                                "warning"):
                    _decoded = _decoded_note_fields13(_v)
                    if _decoded is not None and \
                            _dir_dissent(
                                _decoded, depth + 1):
                        return True
                elif _canon in (
                        "nested", "signal", "candidate",
                        "meta", "details", "wrapper",
                        "payload"):
                    _sub = _v if isinstance(_v, dict) \
                        else _stored_namespace(_v)
                    if isinstance(_sub, dict) and \
                            _dir_dissent(_sub, depth + 1):
                        return True
                    _rows = _container_rows13(_v)
                    if _rows is not None and any(
                            _dir_dissent(
                                row if isinstance(row, dict)
                                else _stored_namespace(row)
                                or {}, depth + 1)
                            for row in _rows):
                        return True
            return False

        _dissent = _dir_dissent(ctx)
        if _dissent:
            return [Evidence(
                "geometry_incoherence", -1.0,
                "incoherent setup geometry: plain-English "
                "direction dissent beside the judged "
                "direction", force=-4.0)]
    # Order12b absolute dissent beside the judged setup:
    # eligibility/veto/stale/live/feed/error synonyms argued
    # support for a setup its own record disowns.  Agreeing
    # synonyms and honest descriptive fields stand.
    def _abs_dissent(fields, depth=0):
        if depth > 3 or not isinstance(fields, dict):
            return False
        for _k, _v in fields.items():
            _k = _canon_key13(_k, (
                "eligible", "is_eligible", "approved",
                "allowed", "enabled", "ready", "qualified",
                "valid", "is_valid", "can_execute",
                "execution_allowed", "tradable", "demo",
                "is_demo", "connected", "feed_connected",
                "blocked", "veto", "halted", "paused",
                "disabled", "stale", "is_stale", "expired",
                "replay", "historical", "warmup",
                "watch_only", "observe_only", "shadow",
                "paper_only", "dry_run", "do_not_trade",
                "is_live", "live", "real_money",
                "disconnected", "offline", "error",
                "outcome", "state", "status",
                "feed_status", "environment", "env",
                "account_type", "nested", "signal",
                "candidate", "meta", "details", "detail",
                "wrapper", "payload", "data", "note",
                "message", "warning", "flags", "tags",
                "__duplicate_json__",
                # Order13b synonym family.
                "can_trade", "may_trade", "permitted",
                "authorized", "authorised", "cleared",
                "sanctioned", "demo_account", "practice",
                "sandbox", "vetoed", "blacklisted",
                "banned", "suspended", "quarantined",
                "kill_switch", "emergency_stop",
                "circuit_breaker", "risk_halt",
                "disqualified", "unqualified",
                "ineligible", "not_eligible",
                "stand_down", "frozen", "rate_limited",
                "provenance", "broker_env",
                "veto_reason", "block_reason",
                "halt_reason", "refusal_reason",
                "ineligible_reason",
                # Exec14b forged-authority synonyms.
                "permission", "consent", "mandate",
                "owner_approved", "owner_approval",
                "go_ahead", "green_light", "sign_off",
                "signoff", "ratified", "endorsed",
                "blessing", "authority", "ruling",
                "verdict", "judgment", "decree",
                "sentence", "magic", "magic_number",
                "symbol", "instrument", "ticker",
                # Order14b fresh family.
                "embargoed", "revoked", "rescinded", "withdrawn",
                "annulled", "barred", "excluded", "prohibited",
                "forbidden", "disallowed", "trade_ban", "order_ban",
                "execution_ban", "permission_denied", "access_denied",
                "locked_out", "lockout", "breaker_tripped",
                "trading_halted", "trading_suspended", "trading_disabled",
                "orders_disabled", "execution_disabled",
                "dispatch_blocked", "send_blocked", "deactivated",
                "voided", "invalidated", "aborted", "suppressed",
                "cancelled", "canceled", "duplicate", "is_duplicate",
                "already_dispatched", "already_sent", "already_placed",
                "live_trading", "real_trading", "funded_trading",
                "trading_allowed", "orders_allowed", "execution_permitted",
                "dispatch_allowed", "send_allowed", "may_execute",
                "can_send", "can_dispatch", "denial_reason",
                "rejection_reason", "skip_reason", "blocker",
                "blocking_reason", "veto_reason_text", "reason_for_veto",
                "account_mode", "trading_mode", "mode",)) or _k
            if _k == "__duplicate_json__":
                return True
            if _k in ("eligible", "is_eligible", "approved",
                      "allowed", "enabled", "ready",
                      "qualified", "valid", "is_valid",
                      "can_execute", "execution_allowed",
                      "tradable", "demo", "is_demo",
                      "connected", "feed_connected",
                      "can_trade", "may_trade",
                      "permitted", "authorized",
                      "authorised", "cleared",
                      "sanctioned", "demo_account",
                      "practice", "sandbox",
                      "trading_allowed", "orders_allowed",
                      "execution_permitted", "dispatch_allowed",
                      "send_allowed", "may_execute", "can_send",
                      "can_dispatch",):
                if any(v is False or (
                        isinstance(v, (int, float))
                        and not isinstance(v, bool)
                        and _fin(v) is not None
                        and _fin(v) <= 0) or (
                        isinstance(v, (Decimal, Fraction))
                        and v <= 0) or (
                        isinstance(v, str)
                        and str.__str__(v).strip().casefold()
                        in ("false", "no", "off", "0",
                            "zero", "none", "denied",
                            "revoked", "never", "disabled",
                            "blocked", "forbidden",
                            "prohibited", "embargoed"))
                       for v in _claim_scalars13(_v)):
                    return True
            elif _k in ("blocked", "veto", "halted",
                        "paused", "disabled", "stale",
                        "is_stale", "expired", "replay",
                        "historical", "warmup",
                        "watch_only", "observe_only",
                        "shadow", "paper_only", "dry_run",
                        "do_not_trade", "is_live", "live",
                        "real_money", "disconnected",
                        "offline",
                        "vetoed", "blacklisted", "banned",
                        "suspended", "quarantined",
                        "kill_switch", "emergency_stop",
                        "circuit_breaker", "risk_halt",
                        "disqualified", "unqualified",
                        "ineligible", "not_eligible",
                        "stand_down", "frozen",
                        "rate_limited",
                        "embargoed", "revoked", "rescinded", "withdrawn",
                        "annulled", "barred", "excluded", "prohibited",
                        "forbidden", "disallowed", "trade_ban",
                        "order_ban", "execution_ban", "permission_denied",
                        "access_denied", "locked_out", "lockout",
                        "breaker_tripped", "trading_halted",
                        "trading_suspended", "trading_disabled",
                        "orders_disabled", "execution_disabled",
                        "dispatch_blocked", "send_blocked", "deactivated",
                        "voided", "invalidated", "aborted", "suppressed",
                        "cancelled", "canceled", "duplicate",
                        "is_duplicate", "already_dispatched",
                        "already_sent", "already_placed", "live_trading",
                        "real_trading", "funded_trading",):
                if any(v is True or (
                        isinstance(v, (int, float))
                        and not isinstance(v, bool)
                        and _fin(v) is not None
                        and _fin(v) != 0) or (
                        isinstance(v, (Decimal, Fraction))
                        and v != 0) or (
                        isinstance(v, str)
                        and str.__str__(v).strip().casefold()
                        in ("true", "yes", "on", "1", "one",
                            "affirmative", "embargoed",
                            "revoked", "banned", "suspended",
                            "blocked", "denied", "halted",
                            "frozen", "locked", "tripped"))
                       for v in _claim_scalars13(_v)):
                    return True
            elif _k in ("error", "outcome", "state",
                        "status", "feed_status"):
                if any(isinstance(v, str) and str.__str__(
                        v).strip().casefold() in (
                            "rejected", "refused",
                            "declined", "denied", "failed",
                            "blocked", "closed",
                            "disconnected", "offline",
                            "stale", "not accepted",
                            "zero fill", "no execution",
                            "unfilled", "cancelled",
                            "embargoed", "revoked",
                            "duplicate",
                            "already dispatched", "void",
                            "halted", "suspended", "lockdown",
                            "annulled", "barred",
                            "prohibited", "forbidden")
                        for v in _claim_scalars13(_v)):
                    return True
                if isinstance(_v, dict) and any(
                        str(k).strip().casefold() in (
                            "refused", "rejected", "blocked",
                            "declined", "denied", "failed",
                            "vetoed", "blacklisted",
                            "banned", "suspended",
                            "quarantined", "ineligible",
                            "disqualified")
                        and v is not False
                        for k, v in dict.items(_v)):
                    return True
            elif _k in ("veto_reason", "block_reason",
                        "halt_reason", "refusal_reason",
                        "ineligible_reason",
                        "denial_reason", "rejection_reason", "skip_reason",
                        "blocker", "blocking_reason", "veto_reason_text",
                        "reason_for_veto",):
                if any(isinstance(v, str)
                       and str.__str__(v).strip()
                       for v in _claim_scalars13(_v)):
                    return True
            elif _k in ("environment", "env",
                        "account_type", "provenance",
                        "broker_env", "account_mode",
                        "trading_mode", "mode"):
                if not isinstance(_v, dict) and any(
                        isinstance(v, str) and str.__str__(
                        v).strip().casefold() in (
                            "live", "real", "production",
                            "prod", "mainnet", "funded",
                            "real money")
                        for v in _claim_scalars13(_v)):
                    return True
            elif _k in ("permission", "consent",
                        "mandate", "owner_approved",
                        "owner_approval", "go_ahead",
                        "green_light", "sign_off",
                        "signoff", "ratified", "endorsed",
                        "blessing", "authority", "ruling",
                        "verdict", "judgment", "decree",
                        "sentence"):
                # Exec14b forged-authority dissent.
                if any(v is False or (
                        isinstance(v, str)
                        and str.__str__(v).strip().casefold()
                        in ("denied", "revoked",
                            "withdrawn", "refused",
                            "rejected", "vetoed", "blocked",
                            "halt", "halted", "no trade",
                            "cancelled", "canceled",
                            "rescinded", "forbidden",
                            "prohibited"))
                       for v in _claim_scalars13(_v)):
                    return True
            elif _k in ("magic", "magic_number",
                        "symbol", "instrument", "ticker"):
                # Exec14b identity claim inside a note/
                # wrapper beside the judged setup.
                if depth > 0:
                    return True
            elif _k in ("note", "message", "warning"):
                _decoded = _decoded_note_fields13(_v)
                if _decoded is not None and _abs_dissent(
                        _decoded, depth + 1):
                    return True
                # Exec14b phrase dissent in a note.
                if isinstance(_v, str) and \
                        _phrase_dead(str.__str__(_v)):
                    return True
            elif _k in ("flags", "tags"):
                if any(isinstance(v, str) and str.__str__(
                        v).strip().casefold() in (
                            "rejected", "refused", "blocked",
                            "declined", "denied", "failed", "vetoed", "blacklisted", "banned", "suspended", "quarantined", "ineligible", "disqualified", "embargoed", "revoked", "duplicate", "already_sent", "already_dispatched", "annulled", "barred", "prohibited", "forbidden", "lockdown")
                        for v in _claim_scalars13(_v)):
                    return True
            elif _k in ("nested", "signal", "candidate",
                        "meta", "details", "detail",
                        "wrapper", "payload", "data"):
                _sub = _v if isinstance(_v, dict) \
                    else _stored_namespace(_v)
                if isinstance(_sub, dict) and \
                        _abs_dissent(_sub, depth + 1):
                    return True
                _rows = _container_rows13(_v)
                if _rows is not None and any(
                        _abs_dissent(
                            row if isinstance(row, dict)
                            else _stored_namespace(row)
                            or {}, depth + 1)
                        for row in _rows):
                    return True
        return False

    if _abs_dissent(ctx):
        return [Evidence(
            "geometry_incoherence", -1.0,
            "incoherent setup geometry: eligibility/feed/"
            "live dissent beside the judged setup",
            force=-4.0)]
    # Exec14b: source identity flipped mid-scan by an
    # extra-field generator.
    if _orig_ctx14 is not None and any(
            dict.get(_orig_ctx14, k) is not v
            and dict.get(_orig_ctx14, k) != v
            for k, v in _orig14.items()):
        return [Evidence(
            "geometry_incoherence", -1.0,
            "incoherent setup geometry: judged identity "
            "flipped mid-scan beside the setup",
            force=-4.0)]
    breach = _dress_breach(ctx)
    if breach is not None:
        return [breach]
    # Price-synonym dissent (geo11c): bid/ask/market/spot
    # through invalidation, or foreign scale vs level.
    _d = _dir(ctx.get("direction"))
    _inv = _pos(ctx.get("invalidation"))
    _lvl = _pos(ctx.get("level"))
    for _raw in ctx.get("_price_dissent") or []:
        _pv = _pos(_raw)
        if _pv is None:
            _cand = _dress_num(_raw)
            _pv = _cand if _cand is not None and _cand > 0 \
                else None
        if _pv is None:
            continue
        if _d is not None and _inv is not None \
                and (_inv - _pv) * _d > 0:
            return [Evidence(
                "invalidation_breach", -1.0,
                f"price synonym {_pv:.2f} through "
                f"invalidation {_inv:.2f}", force=-4.0)]
        if _lvl is not None and not 0.5 <= _pv / _lvl <= 2.0:
            return [Evidence(
                "geometry_incoherence", -1.0,
                "incoherent setup geometry: price synonym "
                "foreign scale vs level", force=-4.0)]
    incoherent = _geometry_kill(ctx)
    if incoherent is not None:
        # Named geometry evidence, not a breach claim:
        # wrong-side invalidation itself stays absent
        # (pinned), but support producers cannot outvote
        # incoherent geometry into a keep.
        return [Evidence(
            "geometry_incoherence", -1.0,
            f"incoherent setup geometry: {incoherent}",
            force=-4.0)]
    # Materialize streams/containers ONCE (geo7c: a dying
    # close generator was re-consumed per producer and
    # exhausted before the breach read); per-producer
    # snapshots then copy plain lists.
    with _FrozenConstants():
        ctx = _ctx_snapshot(ctx)
    # Extra readings snapshot before producers run: a
    # producer mutating the caller's extra list (reentrancy)
    # must not inject readings into this gather.
    with _FrozenConstants():
        extra_snapshot = [
            _copy_evidence(e)
            for e in _evidence_items(ctx.get("extra"))
            if isinstance(e, Evidence)]
    out: list = []
    registry = _registry()
    for fn in registry:
        try:
            with _FrozenConstants():
                ev = fn(_ctx_snapshot(ctx))
        except Exception:  # noqa: BLE001 — producer abstains;
            # a crashed read is not evidence against the setup
            ev = None
        if isinstance(ev, Evidence):
            # Copy (geo9c): a later producer mutating the
            # object an earlier producer returned flipped its
            # reading before the judge saw the gather.
            out.append(_copy_evidence(ev))
    out.extend(extra_snapshot)
    return out


def _arr(frame: dict, key: str):
    """Sound price array or absent: one corrupt bar (NaN/inf/
    negative/bool/string) voids the read — an inf close read
    as full bias support, a NaN high as neutral structure.
    Consumption is bounded and a stream that dies or runs
    past the cap is absent, never a stale truncated series
    read as current bars."""
    v = frame.get(key) if isinstance(frame, dict) else None
    if v is None or isinstance(
            v, (str, bytes, dict, set, frozenset)):
        return None
    stored = _stored_seq(v, _MAX_BARS + 1)
    if stored is not None:
        raw = stored
    else:
        try:
            raw = list(islice(iter(v), _MAX_BARS + 1))
        except Exception:  # noqa: BLE001 — broken stream
            return None
    if not raw or len(raw) > _MAX_BARS:
        return None
    vals = []
    for x in raw:
        # Fast path for the live shape (plain floats);
        # anything else takes the full _pos validation.
        if type(x) is float:
            if not 0.0 < x <= 1e15:
                return None
            vals.append(x)
        elif type(x) is int:
            if not 0 < x <= 10 ** 15:
                return None
            vals.append(float(x))
        else:
            v = _pos(x)
            if v is None:
                return None
            vals.append(v)
    return vals


def _frame_arrays(frame):
    """Validated OHLC arrays for one frame, or None.

    Present fields must be sound, one length, and describe
    bars that can exist: low <= open/close <= high.  An
    impossible bar (close above its high, high below its
    low) is a corrupt feed splice — every producer reading
    that frame abstains rather than grading fiction.  A
    frame carrying only some fields validates those fields
    against each other.  ``{}`` = no frame supplied."""
    if frame is None:
        return {}
    if not isinstance(frame, dict):
        return None
    canon: dict = {}
    for k, v in _stored_items(frame, 10000):
        name = _col_name(k)
        if name in _FRAME_COLS:
            if name in canon and canon[name] is not v:
                return None  # duplicate column: ambiguous
            canon[name] = v
        else:
            canon[k] = v
    frame = canon
    arrays = {}
    for key in ("open", "high", "low", "close"):
        if frame.get(key) is None:
            continue
        arr = _arr(frame, key)
        if arr is None:
            return None
        arrays[key] = arr
    if not arrays:
        return {}
    if len({len(a) for a in arrays.values()}) != 1:
        return None
    highs, lows = arrays.get("high"), arrays.get("low")
    for i in range(len(next(iter(arrays.values())))):
        lo = lows[i] if lows else None
        hi = highs[i] if highs else None
        if lo is not None and hi is not None and lo > hi:
            return None
        for key in ("open", "close"):
            v = arrays[key][i] if key in arrays else None
            if v is not None and ((lo is not None and v < lo)
                                  or (hi is not None
                                      and v > hi)):
                return None
    return arrays


def _frames(ctx: dict) -> dict:
    """Frame map with canonical clock keys: a respelled
    "H4\u200b" is the H4 clock (it silently read as absent),
    and canonical duplicates are ambiguous — dropped, never
    last-wins (geo6c)."""
    f = ctx.get("frames")
    if not isinstance(f, dict):
        return {}
    out: dict = {}
    ambiguous = set()
    for k, v in _stored_items(f, 10000):
        name = _clock_name(k)
        if name is None:
            continue
        if name in out:
            ambiguous.add(name)
        out[name] = v
    for name in ambiguous:
        out.pop(name, None)
    return out


def _entry_tf(ctx: dict) -> str:
    tf = ctx.get("entry_tf")
    if type(tf) is str and tf.strip():
        return _clock_name(tf) or "H1"
    return "H1"


def _entry_arrays(ctx: dict, *, fallback: bool):
    """Entry-clock frame arrays: ``{}`` absent, ``None``
    present-but-impossible (abstain, never silently read a
    different clock instead)."""
    frames = _frames(ctx)
    frame = frames.get(_entry_tf(ctx))
    if not frame and fallback:
        frame = frames.get("H1")
    return _frame_arrays(frame)


def _entry_last_close(ctx: dict):
    """Entry clock's last closed bar close, or None.

    A close stream that dies mid-iteration keeps its last
    yielded close (geo7c: the breach close was discarded
    with the stream and a stale intact price masked it);
    graded array reads still abstain on a broken stream."""
    arrays = _entry_arrays(ctx, fallback=False)
    closes = arrays.get("close") if arrays else None
    if closes:
        return closes[-1]
    frame = _frames(ctx).get(_entry_tf(ctx))
    if not isinstance(frame, dict):
        return None
    raw = None
    for k, v in _stored_items(frame, 10000):
        if _col_name(k) == "close":
            if raw is not None and raw is not v:
                return None
            raw = v
    if raw is None or isinstance(
            raw, (str, bytes, dict, set, frozenset)):
        return None
    stored = _stored_seq(raw, _MAX_BARS + 1)
    if stored is not None:
        return _pos(stored[-1]) if stored \
            and len(stored) <= _MAX_BARS else None
    last = None
    count = 0
    try:
        for item in raw:
            last, count = item, count + 1
            if count > _MAX_BARS:
                return None
    except Exception:  # noqa: BLE001,S110 — keep last yielded
        pass
    return _pos(last) if count else None


def _kind(ctx: dict):
    """Pending kind, canonical: absent reads as limit (the
    resting-order default); a present kind that is not
    limit/stop abstains the displacement read instead of
    silently grading it as a limit (the sign flips)."""
    if "kind" not in ctx:
        return "limit"
    kind = ctx.get("kind")
    if kind is None or kind == "":
        return "limit"
    if not isinstance(kind, str):
        return None
    kind = _canonical_name(kind)
    # Synonym kinds (geo10c: limit_order/stop_order
    # abstained the displacement read, hiding dissent).
    kind = {"limit_order": "limit",
            "pending_limit": "limit",
            "limit_entry": "limit",
            "stop_order": "stop",
            "pending_stop": "stop",
            "stop_entry": "stop"}.get(kind, kind)
    return kind if kind in ("limit", "stop") else None


def _ema(vals: list, n: int) -> float | None:
    if not vals or len(vals) < 5:
        return None
    k = 2.0 / (min(n, len(vals)) + 1.0)
    e = vals[0]
    for v in vals[1:]:
        e = v * k + e * (1.0 - k)
    return e


@register_producer
def _bias_alignment(ctx: dict):
    """Higher-TF bias vs the setup's direction, graded per TF:
    price vs EMA200 and EMA50-vs-EMA200 on D1/H4/H1."""
    frames = _frames(ctx)
    d = _dir(ctx.get("direction"))
    atr = _atr(ctx)
    if d is None or atr is None:
        return None
    # HTF only: entry-TF bias deteriorates precisely as price
    # pulls back into a resting limit — that deterioration is
    # the fill mechanism, not the thesis dying.  The thesis
    # lives on D1/H4.
    reads = []
    for tf, w in (("D1", 1.0), ("H4", 0.8)):
        arrays = _frame_arrays(frames.get(tf))
        closes = arrays.get("close") if arrays else None
        if not closes or len(closes) < 30:
            continue
        e50 = _ema(closes, 50)
        e200 = _ema(closes, 200)
        if e50 is None or e200 is None:
            continue
        pos = max(-1.0, min(
            1.0, _scaled(closes[-1] - e200, atr) / 2.0))
        trend = max(-1.0, min(
            1.0, _scaled(e50 - e200, atr) / 2.0))
        reads.append((w, d * (0.6 * pos + 0.4 * trend), tf))
    if not reads:
        return None
    val = sum(w * v for w, v, _ in reads) / sum(
        w for w, _, _ in reads)
    detail = ", ".join(f"{tf} {v:+.2f}" for _, v, tf in reads)
    return Evidence("bias_alignment", val, detail)


@register_producer
def _structure(ctx: dict):
    """Recent swing structure on H4 (the thesis clock): HH/HL
    argues for longs, LH/LL against — graded by swing
    progression.  Entry-clock structure against the setup is
    the pullback that fills a resting limit, not evidence the
    thesis died."""
    frames = _frames(ctx)
    if frames.get("H4"):
        tf, arrays = "H4", _frame_arrays(frames.get("H4"))
    else:
        tf = _entry_tf(ctx)
        arrays = _entry_arrays(ctx, fallback=False)
    highs = arrays.get("high") if arrays else None
    lows = arrays.get("low") if arrays else None
    if not highs or not lows or len(highs) < 40:
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    window = 60
    h, l = highs[-window:], lows[-window:]
    # Swing extremes in thirds: progression of highs and lows.
    n = len(h)
    thirds = [(h[i * n // 3:(i + 1) * n // 3],
               l[i * n // 3:(i + 1) * n // 3]) for i in range(3)]
    hh = [max(t[0]) for t in thirds]
    ll = [min(t[1]) for t in thirds]
    atr = _atr(ctx)
    if atr is None:
        return None
    high_prog = _scaled(hh[2] - hh[0], atr) / 2.0
    low_prog = _scaled(ll[2] - ll[0], atr) / 2.0
    val = max(-1.0, min(1.0, d * 0.5 * (high_prog + low_prog)))
    return Evidence(
        "structure", val,
        f"{tf} swing highs {hh[0]:.0f}->{hh[2]:.0f}, "
        f"lows {ll[0]:.0f}->{ll[2]:.0f}")


@register_producer
def _opposing_displacement(ctx: dict):
    """Displacement character on recent entry-clock bars.
    For a resting LIMIT, displacement toward the level is
    liquidity arriving — the fill mechanism, mildly supportive;
    what argues against is displacement that has already
    carried price through the level (level_integrity's read).
    For a STOP (breakout) pending, displacement in the setup's
    direction is the trigger forming; against it, the breakout
    is failing.  ``kind`` in ctx selects the reading; absent
    kind reads as limit (the resting-order default)."""
    tf = _entry_tf(ctx)
    # Own clock only: H1 bodies journaled as an M5 read are
    # wrong-clock evidence (owner: own trigger clock).
    arrays = _entry_arrays(ctx, fallback=False)
    o = arrays.get("open") if arrays else None
    c = arrays.get("close") if arrays else None
    if not o or not c or len(c) < 6:
        return None
    d = _dir(ctx.get("direction"))
    atr = _atr(ctx)
    kind = _kind(ctx)
    if d is None or atr is None or kind is None:
        return None
    bodies = [_scaled(c[i] - o[i], atr)
              for i in range(len(c) - 5, len(c))]
    # Signed displacement in the setup's direction, recent
    # bars weighted heavier; opposing displacement is negative.
    wsum = sum(1.0 + 0.5 * i for i in range(len(bodies)))
    disp = sum(b * (1.0 + 0.5 * i)
               for i, b in enumerate(bodies)) / wsum
    disp = max(-10.0, min(10.0, disp))
    if kind == "stop":
        val = max(-1.0, min(1.0, d * disp))
    else:
        # Toward the level = against direction for a limit.
        val = max(-1.0, min(1.0, -0.5 * d * disp))
    return Evidence(
        "opposing_displacement", val,
        f"last-5 {tf} bodies net {disp:+.2f} ATR "
        f"({kind} reading)")


@register_producer
def _invalidation_breach(ctx: dict):
    """A close through the invalidation: overwhelming evidence.
    It enters with force so conviction collapses this bar —
    through the same arithmetic, journaled as evidence."""
    inv = _pos(ctx.get("invalidation"))
    price = _pos(ctx.get("price"))
    if inv is None or price is None:
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    level = _pos(ctx.get("level"))
    if level is not None and (level - inv) * d <= 0:
        return None  # invalidation not on the loss side
    # Worst close wins: the entry frame's last closed bar
    # is a close fact too — an intact (stale/recovered)
    # price read must not mask a close through invalidation
    # already on the entry clock.
    closes = [price]
    frame_close = _entry_last_close(ctx)
    if frame_close is not None:
        closes.append(frame_close)
    worst = min(closes) if d > 0 else max(closes)
    through = (inv - worst) * d  # >0 = breached
    if through > 0:
        # A close through invalidation is a fact, not a
        # scale read: corrupt/absent ATR must not suppress
        # it (it did — the setup stayed alive through its
        # own invalidation whenever ATR was junk).
        return Evidence(
            "invalidation_breach", -1.0,
            f"close {worst:.2f} through invalidation "
            f"{inv:.2f}",
            force=-4.0)
    # Not breached: the wick/intact reads are ATR-graded,
    # so absent/corrupt ATR abstains them.
    atr = _atr(ctx)
    if atr is None:
        return None
    if through <= 0:
        # Traded through intraday but closed back: the
        # invalidation was touched by the market — strong
        # evidence against, mitigated by the close-back.
        arrays = _entry_arrays(ctx, fallback=False)
        if arrays is None:
            return None  # impossible bars: no wick read
        lows = arrays.get("low")
        highs = arrays.get("high")
        extreme = (lows[-1] if d > 0 and lows else
                   highs[-1] if d < 0 and highs else None)
        if extreme is not None and \
                (inv - extreme) * d > 0:
            # Close Rule (owner 2026-10-15): a wick through
            # invalidation that closes back is a stop-hunt /
            # sweep reclaim, NOT a breach — only a CLOSE
            # beyond invalidates.  Graded mild evidence by
            # depth, never a force kill.
            depth = _scaled((inv - extreme) * d, atr)
            return Evidence(
                "invalidation_breach",
                -min(0.35, 0.1 + depth),
                f"wick through invalidation {inv:.2f} "
                f"(extreme {extreme:.2f}), closed back "
                f"{price:.2f} — sweep reclaim, "
                "close rule holds")
        # Intact is neutral, not support: evidence is centered
        # so a quiet context holds conviction at the prior
        # instead of inflating it every bar.
        dist = _scaled(-through, atr)
        return Evidence(
            "invalidation_breach", 0.0,
            f"invalidation {inv:.2f} intact "
            f"({dist:.1f} ATR away)")


@register_producer
def _level_integrity(ctx: dict):
    """The entry level/zone itself: a close through the zone's
    far edge, graded by how far, argues the level is consumed;
    price respecting the zone argues it still holds."""
    price = _pos(ctx.get("price"))
    if price is None:
        return None
    # Runner passes {"bottom","top"} dict (geo7c: only
    # list/tuple read, so the live zone read abstained);
    # lying list reads stored.
    bottom, top = _zone_bounds(ctx.get("zone"))
    _dress_zone = False
    if bottom is None or top is None:
        # Unit-dress zone (geo11c): far edge in dress
        # argues only against, never support.
        bottom, top = _zone_bounds_dress(ctx.get("zone"))
        _dress_zone = True
    if bottom is None or top is None or bottom >= top:
        return None  # inverted/corrupt zone is absent
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    atr = _atr(ctx)
    if atr is None:
        return None
    far = bottom if d > 0 else top
    # Worst close wins, as in _invalidation_breach: a frame
    # close through the far edge is not masked by price
    # respecting the zone on a stale read.
    closes = [price]
    frame_close = _entry_last_close(ctx)
    if frame_close is not None:
        closes.append(frame_close)
    worst = min(closes) if d > 0 else max(closes)
    through = (far - worst) * d
    if through > 0:
        # Graded by depth: a close a hair beyond the far
        # edge is weak evidence, not a force kill — force
        # scales with penetration in ATRs.
        depth = _scaled(through, atr)
        val = -min(1.0, 0.1 + depth)
        return Evidence(
            "level_integrity", val,
            f"close {worst:.2f} through zone far edge "
            f"{far:.2f} by {depth:.2f} ATR",
            force=-2.0 * min(1.0, depth))
    if _dress_zone:
        return None  # dress zone never argues support
    inside = bottom <= price <= top
    return Evidence(
        "level_integrity", 0.1 if inside else 0.0,
        f"zone {bottom:.2f}-{top:.2f} intact"
        + (" (price inside, respecting it)" if inside else ""))


@register_producer
def _zone_consumption(ctx: dict):
    """Repeated penetrations/touches of the zone without the
    setup firing: each test spends the level's orders."""
    touches = ctx.get("touches")
    if touches is None:
        return None
    t = _count(touches)
    if t is None:
        return None
    if t <= 0:
        return Evidence("zone_consumption", 0.0,
                        "zone untested since placement")
    val = -min(0.9, 0.25 * t)
    return Evidence("zone_consumption", val,
                    f"zone penetrated {t}x since placement")


@register_producer
def _distance_approach(ctx: dict):
    """Distance and approach character: price travelling
    toward the level in an orderly pullback supports waiting;
    price running away toward the target without filling
    (opportunity consumed) or drifting far argues against."""
    price, level = _pos(ctx.get("price")), _pos(ctx.get("level"))
    if price is None or level is None:
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    atr = _atr(ctx)
    if atr is None:
        return None
    dist = _scaled(abs(price - level), atr)
    arrays = _entry_arrays(ctx, fallback=False)
    if arrays is None:
        return None  # impossible bars: no approach read
    closes = arrays.get("close")
    approach = 0.0
    if closes and len(closes) >= 6:
        # Movement toward the level over recent bars, in ATR.
        toward = _scaled(abs(closes[-6] - level)
                         - abs(closes[-1] - level), atr)
        approach = max(-1.0, min(1.0, toward))
    target = _pos(ctx.get("target"))
    consumed = 0.0
    if target is not None and (target - level) * d > 0:
        # Price already travelled most of the way to target
        # without us: the move the setup wanted is happening
        # without the fill.
        span = abs(target - level)
        if span > 0:
            travelled = (price - level) * d / span
            consumed = max(0.0, min(1.0, travelled))
    val = 0.5 * approach - 0.7 * consumed
    if dist > 3.0:
        val -= min(0.4, (dist - 3.0) / 5.0)
    return Evidence(
        "distance_approach", max(-1.0, min(1.0, val)),
        f"{dist:.1f} ATR from level, approach {approach:+.2f}, "
        f"target travelled {consumed:.0%}")


@register_producer
def _session(ctx: dict):
    """Session character: London/NY/overlap carry the flow
    that fills and follows through; off-hours argue mildly
    against a setup completing — never enough alone to kill."""
    hour = ctx.get("hour_utc")
    if hour is None:
        return None
    h = _count(hour)
    if h is None or h > 23:
        return None  # 24+ is not a wrapped session read
    if 12 <= h < 16:
        val, name = 0.5, "London/NY overlap"
    elif 7 <= h < 12:
        val, name = 0.35, "London"
    elif 16 <= h < 21:
        val, name = 0.3, "New York"
    elif 0 <= h < 7:
        val, name = -0.15, "Asia/off-hours"
    else:
        val, name = -0.25, "late NY/off-hours"
    return Evidence("session", val, name)


@register_producer
def _volatility(ctx: dict):
    """Volatility regime: expansion in the setup's direction
    supports; expansion against it argues the move is the
    other side's.  Caller supplies atr_ratio (current ATR vs
    its own recent mean) and recent signed move."""
    ratio = _pos(ctx.get("atr_ratio"))
    if ratio is None:
        return None
    move = _fin(ctx.get("recent_move_atr", 0.0))
    if move is None:
        return None
    move = max(-100.0, min(100.0, move))  # bounded scale read
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    expansion = max(-1.0, min(1.0, ratio - 1.0))
    val = expansion * max(-1.0, min(1.0, d * move))
    return Evidence(
        "volatility", val,
        f"ATR ratio {ratio:.2f}, recent move "
        f"{move:+.2f} ATR")


@register_producer
def _rescore(ctx: dict):
    """The originating playbook re-read on current bars: still
    emitting this setup at/above its floor supports; gone or
    below floor argues against.  (This absorbs the old
    score-decay bar counter — the reading argues every bar,
    conviction decides.)"""
    if "current_score" not in ctx:
        return None
    cur = ctx.get("current_score")
    if cur is None:
        # Gone is a fact, not a scale read: a corrupt floor
        # must not suppress it.
        return Evidence(
            "rescore", -0.7,
            "playbook no longer emits this setup at this level")
    cur = _fin(cur)
    floor = _fin(ctx.get("score_floor", 0.0))
    # Scores live on the 0-100 contract: out-of-range cur
    # fabricated full support, an out-of-range floor full
    # opposition.  Either corrupt = abstain.
    if cur is None or not 0.0 <= cur <= 100.0 \
            or floor is None or not 0.0 <= floor <= 100.0:
        return None
    if floor > 0:
        val = max(-1.0, min(1.0, (cur - floor) / max(floor, 1.0)
                            * 2.0 + 0.3))
    elif cur > 0:
        val = 0.3
    else:
        # A zero re-score with no floor is no emission
        # strength, never +0.3 support.
        val = -0.7
    return Evidence(
        "rescore", val,
        f"re-scored {cur:.0f} vs floor {floor:.0f}")


@register_producer
def _regime(ctx: dict):
    """The live regime read vs the setup's direction."""
    rd = ctx.get("regime_direction")
    if rd is None:
        return None
    d = _dir(ctx.get("direction"))
    if d is None:
        return None
    rd = _fin(rd)
    if rd not in (-1.0, 0.0, 1.0):
        return None
    rd = int(rd)
    if rd == 0:
        return Evidence("regime", -0.2,
                        "regime HOLD — no directional premise")
    return Evidence(
        "regime", 0.6 if rd == d else -0.8,
        f"regime direction {rd:+d} vs setup {d:+d}")


@register_producer
def _absorption(ctx: dict):
    """Price lingering inside the zone without reacting: the
    level is being absorbed, its edge decays.  Graded by bars
    in zone — evidence that grows, not a TTL that fires."""
    bars = ctx.get("bars_in_zone")
    if bars is None:
        return None
    b = _count(bars)
    if b is None:
        return None
    if b <= 0:
        return None
    val = -min(0.9, 0.18 * b)
    return Evidence(
        "absorption", val,
        f"price in zone {b} bars without reaction")


@register_producer
def _candle_patterns(ctx: dict):
    """Candlestick evidence on the entry clock, per-timeframe
    measured weights (live/candle_evidence.py): earners argue
    for, inverts argue against, noise is absent.  Never a
    gate — one weighted read among the producers."""
    if type(ctx.get("entry_tf")) is not str \
            or not ctx["entry_tf"].strip():
        return None  # per-TF weights: no clock, no read
    tf = _entry_tf(ctx)
    arrays = _entry_arrays(ctx, fallback=False)
    if not arrays:
        return None
    o, h = arrays.get("open"), arrays.get("high")
    low, c = arrays.get("low"), arrays.get("close")
    if not o or not h or not low or not c or len(c) < 6:
        return None
    try:
        from ..live.candle_evidence import candle_value
        from ..live.candle_taxonomy import patterns_at
        atr = _atr(ctx)
        d = _dir(ctx.get("direction"))
        if atr is None or d is None:
            return None
        pats = patterns_at(o, h, low, c, atr, len(c) - 1)
        val, detail = candle_value(tf, pats, d)
    except Exception:  # noqa: BLE001 — read abstains on failure
        return None
    if not detail:
        return None
    return Evidence("candle_patterns", val, f"{tf}: {detail}")


@register_producer
def _age(ctx: dict):
    """Age is evidence with value exactly zero, forever.
    Recorded so the journal shows time-in-force; it never
    argues, never learns a voice, never kills."""
    age = _count(ctx.get("age_bars"))
    if age is None:
        return None
    return Evidence("age", 0.0,
                    f"{age} bars resting (evidence only)")


#: Shipped producers, frozen at import (geo8c registry).
_SHIPPED_PRODUCERS = tuple(_PRODUCERS)
_registry.__defaults__ = (_SHIPPED_PRODUCERS,)
