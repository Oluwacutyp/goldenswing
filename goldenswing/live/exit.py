"""STATE 7 Exit / Journal — pure functions.

Exit reasons (canonical): TP1 / TP2 / TP3 (a partial target took the
last of the position), SL (structural stop hit), SL_BREAKEVEN (the
stop hit after breakeven moved it to entry — risk-off, not a loss),
INVALIDATION (close back through the CHoCH extreme + confirm FVG
mitigated), TIME_STOP (the plan's H1 horizon elapsed), MANUAL
(owner / Telegram close), PANIC, SCALP_CAP.  Aliases from the
runner / TickManager (``timeout``, ``stop``, ``stop_hit``,
``breakeven``) normalize here — one canonical vocabulary, so the
journal never records the same exit two ways.

Realized R: partials bank R in fractions.  Total realized R is
the volume-weighted sum over every partial plus the final exit
on the remainder::

    total = sum(frac_i * R_i) + remaining_frac * R_final

``finalize_exit`` (in ``live/narrative.py``) is the canonical
runner path: it journals the full narrative chain and resets the
machine to STATE 0 IDLE.  The reset clears the setup (zone, sweep,
displacement, confirm, entry, management, opposing, TP
adjustment) but KEEPS the regime and the zone cache (the cache
lives in the ZoneStore, not in the narrative state — nothing to
clear).  SL discipline from STATE 5/6 carries over: the SL
locked at fill is never recalculated from a later ATR — the
exit R is measured against that locked SL, never a moved one.
"""

from __future__ import annotations

import base64
import math
import re
import unicodedata
from fractions import Fraction
from types import MappingProxyType

from ..finite import sanitize_finite

EXIT_REASONS = (
    "tp1", "tp2", "tp3", "sl", "sl_breakeven", "invalidation",
    "time_stop", "manual", "panic", "scalp_cap",
)

_ALIASES = {
    "timeout": "time_stop",
    "time-stop": "time_stop",
    "stop": "sl",
    "stop_hit": "sl",
    "stop-hit": "sl",
    "breakeven": "sl_breakeven",
    "breakeven_sl": "sl_breakeven",
    "tp": "tp3",
    "take_profit": "tp3",
    "invalid": "invalidation",
    # Synonyms are the same exit (geo8c: "stop-loss" /
    # "tp_hit" / "breakeven_stop" split the vocabulary, the
    # last into "unknown" via the composite rule).
    "stop_loss": "sl",
    "stoploss": "sl",
    "sl_hit": "sl",
    "tp_hit": "tp3",
    "target_hit": "tp3",
    "takeprofit": "tp3",
    "breakeven_stop": "sl_breakeven",
    "stop_breakeven": "sl_breakeven",
    "manual_close": "manual",
    "owner_close": "manual",
    "timeout_exit": "time_stop",
    "time_exit": "time_stop",
    "invalidation_hit": "invalidation",
    # Geo9c synonyms split the vocabulary the same way.
    "stop_loss_hit": "sl",
    "sl_triggered": "sl",
    "trailing_stop": "sl",
    "target": "tp3",
    "profit_target": "tp3",
    "tp1_hit": "tp1",
    "tp2_hit": "tp2",
    "tp3_hit": "tp3",
    "take_profit_1": "tp1",
    "take_profit_2": "tp2",
    "take_profit_3": "tp3",
    "thesis_invalidated": "invalidation",
    "invalidation_exit": "invalidation",
    "manual_exit": "manual",
    "panic_close": "panic",
    "scalp_cap_hit": "scalp_cap",
    "expired": "time_stop",
    "expiry": "time_stop",
    "time_expired": "time_stop",
    "breakeven_hit": "sl_breakeven",
    "be_stop": "sl_breakeven",
    # Geo10c synonyms split the vocabulary the same way.
    "time_out": "time_stop",
    "timed_out": "time_stop",
    "clock_expired": "time_stop",
    "horizon_elapsed": "time_stop",
    "stopped_out": "sl",
    "stop_out": "sl",
    "target_reached": "tp3",
    "profit_taken": "tp3",
    "owner_closed": "manual",
    "closed_manually": "manual",
    "manually_closed": "manual",
    "panic_exit": "panic",
    "emergency_close": "panic",
    "scalp_cap_reached": "scalp_cap",
    "breakeven_stop_hit": "sl_breakeven",
    "be_hit": "sl_breakeven",
    "invalidated": "invalidation",
    "thesis_dead": "invalidation",
    # Geo11c plain exit spellings split the vocabulary.
    "take_profit_hit": "tp3",
    "profit_target_hit": "tp3",
    "invalidation_level_hit": "invalidation",
    "breached_invalidation": "invalidation",
    "setup_invalidated": "invalidation",
    "closed_at_stop": "sl",
    "closed_at_target": "tp3",
    "expired_setup": "time_stop",
    "setup_expired": "time_stop",
    "validity_expired": "time_stop",
    "stop_loss_level_hit": "sl",
    "target_price_hit": "tp3",
}
# Frozen private copies (geo8c: mutating _ALIASES relabelled
# a stop as a take-profit in the journal).
_EXIT_REASONS = tuple(EXIT_REASONS)
_ALIASES_FROZEN = MappingProxyType(dict(_ALIASES))


#: Cyrillic/Greek lookalikes that imitate Latin reason text.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ѕ": "s", "һ": "h",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ο": "o",
    "ρ": "p", "τ": "t", "χ": "x",
    "ʟ": "l", "օ": "o", "ս": "s", "ɑ": "a", "ɪ": "i",
    "ꮪ": "s", "ꭰ": "a", "ꭱ": "e", "ꭲ": "i", "ꭳ": "o", "ꭴ": "u", "ꭵ": "v", "ꭺ": "a", "ꭼ": "v", "ꭽ": "h", "ꮋ": "h", "ꮐ": "g", "ꮝ": "s", "ꮟ": "b", "ꮭ": "c", "ꮳ": "g", "ꮮ": "l",
    # Small capitals (geo10c: "ꜱʟ" split the vocabulary).
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ᴊ": "j",
    "ᴋ": "k", "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p",
    "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u",
    "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
    # Geo13c confusable-script twins (see validity).
    "ա": "a", "բ": "b", "ծ": "c", "դ": "d", "ե": "e",
    "է": "e", "ֆ": "f", "ց": "g", "գ": "g", "հ": "h",
    "ի": "i", "ջ": "j", "կ": "k", "լ": "l", "մ": "m",
    "ն": "n", "ո": "n", "պ": "p", "փ": "p",
    "ք": "q", "ր": "r", "ռ": "r", "տ": "t",
    "վ": "v", "շ": "w", "խ": "x", "յ": "y", "զ": "z",
    "Ꭺ": "a", "Ꭰ": "d", "Ꭱ": "r", "Ꭲ": "i", "Ꭳ": "o",
    "Ꭼ": "v", "Ꭽ": "h", "Ꮋ": "h", "Ꮐ": "g", "Ꮝ": "s",
    "Ꮟ": "b", "Ꮪ": "s", "Ꮭ": "c", "Ꮳ": "g",
    "ᐊ": "a", "ᐸ": "b", "ᑕ": "c", "ᐁ": "e", "ᐦ": "h",
    "ᐃ": "i", "ᑲ": "k", "ᓕ": "l", "ᒪ": "m", "ᓂ": "n",
    "ᐅ": "o", "ᐯ": "p", "ᖁ": "q", "ᕋ": "r", "ᔕ": "s",
    "ᑎ": "t", "ᕙ": "v", "ᐍ": "w", "ᔭ": "y",
    "ⲁ": "a", "ⲃ": "b", "ⲥ": "s", "ⲇ": "d", "ⲉ": "e",
    "ⲋ": "f", "ⲅ": "g", "ⲏ": "h", "ⲓ": "i", "ⲕ": "k",
    "ⲗ": "l", "ⲙ": "m", "ⲛ": "n", "ⲟ": "o", "ⲣ": "p",
    "ⲧ": "t", "ⲩ": "u", "ⲱ": "w", "ⲭ": "x", "ⲍ": "z",
    "ɓ": "b", "ɔ": "c", "ɗ": "d", "ə": "e",
    "ɦ": "h", "ʝ": "j", "ʞ": "k", "ɫ": "l", "ɱ": "m",
    "ɳ": "n", "ɸ": "p", "ʠ": "q", "ɾ": "r", "ʂ": "s",
    "ʇ": "t", "ʉ": "u", "ʋ": "v", "ʍ": "w", "ʎ": "y",
    "ϲ": "c", "ϳ": "j", "ϰ": "k", "ϱ": "r", "δ": "d",
    "γ": "r", "ζ": "z", "λ": "l", "π": "n", "σ": "o",
    "φ": "o", "ξ": "x", "θ": "o", "г": "r", "д": "d",
    "з": "z", "л": "l", "п": "n", "ф": "o", "ц": "u",
    "ч": "y", "ш": "w", "щ": "w", "ѵ": "v", "ѡ": "w",
    "ѥ": "e", "э": "e", "ю": "o", "я": "r",
    "к": "k", "м": "m", "н": "h", "т": "t", "в": "b",
    "μ": "u", "ν": "v", "ω": "w", "β": "b", "η": "n",
    "ј": "j", "ԁ": "d",
})


def _canonical_reason(v) -> str:
    """One exit, one spelling (geo6c): zero-width/BOM/
    fullwidth/combining/homoglyph respellings of "sl" split
    the journal vocabulary; they fold to the canonical word.
    A str subclass reads stored, never its claimed __str__."""
    if isinstance(v, str):
        v = str.__str__(v)
    elif v is None:
        return ""
    else:
        return ""
    text = unicodedata.normalize("NFD", v)
    text = "".join(
        c for c in text
        if c.isspace() or unicodedata.category(c)
        not in ("Cf", "Cc", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text)
    text = text.lower().translate(_CONFUSABLES)
    if not text.isascii():
        return "unknown"
    name = _spaced_collapse13(
        re.sub(r"[^a-z0-9]+", "_", text).strip("_")) \
        if "_spaced_collapse13" in globals() else \
        re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    # Leet/encoded known word is that word (geo9c: "s1" /
    # "st0p" / base64 "sl" split the journal vocabulary, and
    # leet journal keys hid wrong-side geometry).
    if name not in _KNOWN_WORDS:
        # Plural / reversed / permuted compound (geo10c:
        # "stop_losses", "loss_stop", "hit_stop_loss",
        # "ʟꜱ" were fresh vocabulary).
        def _singular(token):
            if len(token) > 3 and token.endswith("ies"):
                return token[:-3] + "y"
            if len(token) > 4 and token.endswith(
                    ("sses", "xes", "zes", "ches", "shes")):
                return token[:-2]
            if len(token) > 2 and token.endswith("s") \
                    and not token.endswith("ss"):
                return token[:-1]
            return token

        singular = "_".join(_singular(t)
                            for t in name.split("_"))
        # Honest plural fields are distinct ("targets"
        # list is not the target price).
        if singular in _KNOWN_WORDS and name not in (
                "targets", "prices", "levels", "zones",
                "entries", "partials"):
            return singular
        if name[::-1] in _KNOWN_WORDS:
            return name[::-1]
        tokens = name.split("_")
        if 1 < len(tokens) <= 4:
            from itertools import permutations
            for perm in permutations(tokens):
                joined = "_".join(perm)
                if joined in _KNOWN_WORDS:
                    return joined
        decoded = _decoded_known(v.strip())
        if decoded is not None:
            return decoded
        for variant in (name.translate(_LEET),
                        re.sub(r"[^a-z0-9]+", "_",
                               text.translate(_LEET)).strip("_")):
            if variant in _KNOWN_WORDS:
                return variant
            alt = variant.replace("i", "l", 1) \
                if "1" in name else variant
            if alt in _KNOWN_WORDS:
                return alt
    # Affix/currency twin (geo12c): usd_stop_hit /
    # stop_usd / alive2 are the known word they twin.
    variant = _affix_variant(name)
    if variant is not None and variant in _KNOWN_WORDS:
        return variant
    return name


_KNOWN_WORDS = frozenset(_EXIT_REASONS) | frozenset(_ALIASES) \
    | frozenset({
        "direction", "regime", "entry", "zone", "sweep",
        "displacement", "confirm", "management", "opposing",
        "entry_tier", "tp_adjustment", "atr_regime",
        "atr_ratio", "late_confirm", "high_vol",
        "complex_pullback", "narrative", "price",
        "entry_price", "stop_loss", "invalidation",
        "target", "tp", "take_profit", "fraction", "r",
        "bottom", "top", "low", "high", "side", "long",
        "short", "partials", "exit_reason", "realized_r",
        "still_valid", "is_valid", "validity", "setup",
        "geometry", "plan", "trade", "breached",
        "invalidation_breached", "is_expired", "alive",
        "valid", "expired", "note", "status", "verdict",
        "false", "true", "dead", "setup_is_dead",
        "do_not_take_this"})
_LEET = str.maketrans({
    "0": "o", "1": "i", "2": "z", "3": "e", "4": "a",
    "5": "s", "6": "g", "7": "t", "8": "b", "9": "g",
    "@": "a", "$": "s", "!": "i", "+": "t"})
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm")
_SECRET_RE = re.compile(
    # Geo13c secret dress/tails (see validity).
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
    # Geo12c plain-phrase secrets journaled whole, honest
    # compounds (token_count / fencing_token /
    # session_london / api_key_count) redacted: a secret
    # keyword must stand as its own word (see validity).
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
    r"|-{5}BEGIN [A-Z ]*PRIVATE KEY-{5}[^-]*"
    r"|^[A-Za-z0-9-]{40,}$")


# Plain-English phrase dissent (geo12c, see validity).
_PHRASE_TRIGGERS = frozenset({
    "dead", "invalid", "invalidated", "hit", "reached",
    "through", "take", "longer", "breached", "gone",
    "valid"})


_ATBASH13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_ROT13_FULL13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")


def _fold13(text):
    # Invisible tag dress spells ASCII (U+E0020..E007E).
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


def _decoded_texts13(text):
    out = []
    if not text or len(text) > 4096:
        return out
    out.append(text.translate(_ROT13_FULL13))
    out.append(text.translate(_ATBASH13))
    out.append(text[::-1])
    out.append(" ".join(t[::-1] for t in text.split()))
    if re.search(r"=[0-9a-fA-F]{2}", text):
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
            for cand in (compact, compact.upper()):
                try:
                    out.append(decoder(
                        cand + "=" * (-len(cand) % pad)
                    ).decode("utf-8", "strict"))
                except Exception:  # noqa: BLE001,S110
                    pass
    return out


def _spaced_collapse13(name):
    tokens = name.split("_") if name else []
    if len(tokens) >= 3 and all(
            len(t) == 1 for t in tokens):
        return "".join(tokens)
    out, run = [], []
    for token in tokens + [""]:
        if len(token) == 1:
            run.append(token)
        else:
            if len(run) >= 2:
                out.append("".join(run))
            else:
                out.extend(run)
            run = []
            if token:
                out.append(token)
    return "_".join(out)


def _secret_dressed13(text):
    if type(text) is not str or not text:
        return False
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
    for cand in _decoded_texts13(text.strip()):
        if cand and cand.isascii():
            candidates.append(cand)
            candidates.append(_fold13(cand).replace("_", " "))
    for cand in candidates:
        match = _SECRET_RE.search(cand)
        if match and "redacted" not in match.group(0):
            return True
    return False


def _secret_clean13(text):
    cleaned = _SECRET_RE.sub("[redacted]", text[:500])
    if cleaned == text[:500] and _secret_dressed13(text):
        return "[redacted]"
    return cleaned


def _items13(v, limit=10000):
    if isinstance(v, dict):
        return list(dict.items(v))[:limit]
    if isinstance(v, MappingProxyType):
        try:
            return list(v.items())[:limit]
        except Exception:  # noqa: BLE001
            return []
    return None


def _is_mapping13(v):
    return isinstance(v, (dict, MappingProxyType))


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
            ("nolongervalid", "dead")):
        if phrase in compact:
            return category
    return None


def _phrase_dead(text):
    """Category or None: invalidation / sl / tp / dead /
    veto.  Negations stand; expiry phrases are clock.
    Geo13c confusable/invisible/encoded dress included."""
    if type(text) is not str:
        return None
    raw = text.lower().replace("n't", " not")
    name = _spaced_collapse13(_fold13(raw))
    compact = name.replace("_", "")
    if compact and "_" not in name:
        for neg in ("invalidationnothit",
                    "setupisstillvalid", "setupisnotdead",
                    "targetnotreached", "stopnothit"):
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
                ("nolongervalid", "dead")):
            if phrase in compact:
                return category
    hit = _phrase_dead_plain(name)
    if hit is not None:
        return hit
    for cand in _decoded_texts13(text.strip()):
        if not cand or not cand.isascii():
            continue
        cand_name = _spaced_collapse13(_fold13(
            cand.lower().replace("n't", " not")))
        hit = _phrase_dead_plain(cand_name)
        if hit is not None:
            return hit
        if "_" not in cand_name and cand_name:
            hit = _compact_phrase13(cand_name)
            if hit is not None:
                return hit
    return None


def _phrase_dead_plain(name):
    tokens = name.split("_")
    if not _PHRASE_TRIGGERS.intersection(tokens):
        return None
    joined = "_" + name + "_"

    def _has(*phrases):
        return any(f"_{phrase}_" in joined
                   for phrase in phrases)

    if _has("do_not_take", "do_not_trade", "do_not_enter",
            "never_take", "never_trade", "not_take_this"):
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
    if "through" in tokens:
        idx = tokens.index("through")
        before, after = tokens[:idx], tokens[idx + 1:]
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
    """Secret-shaped journal key (geo12c): honest
    compounds (token_count, session_london) stand."""
    tokens = name.split("_")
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
    if "is" in tokens:
        before = tokens[:tokens.index("is")]
        if {"password", "passphrase", "passcode", "iban",
            "cvv", "otp", "totp", "mnemonic", "cookie",
            "bearer", "token", "secret", "pin"} \
                .intersection(before):
            return True
    return False


def _affix_variant(name: str):
    """Affix/currency twin variant (geo12c): usd_stop_hit /
    stop_usd / alive2 fold to the word they twin, only
    when the result is known vocabulary."""
    cand = name
    for _ in range(3):
        stripped = cand
        tokens = [t for t in stripped.split("_")
                  if t not in ("usd", "dollar", "dollars")]
        stripped = "_".join(tokens)
        m = re.fullmatch(r"(.+?)([0-9]+)", stripped)
        if m and m.group(1) in (
                "invalidation", "stop_loss", "stop",
                "target", "price", "level", "entry",
                "alive", "valid", "still_valid",
                "is_valid", "bottom", "top", "close",
                "open", "high", "low", "entry_price",
                "target_price", "stop_price",
                "take_profit"):
            stripped = m.group(1)
        if stripped == cand:
            break
        cand = stripped
    return cand if cand != name else None


def _decoded_known(name: str):
    """Encoded known word or None (geo9c; geo10c layered:
    double base64/percent argued as fresh vocabulary)."""
    def _layer(word):
        out = []
        if "%" in word:
            out.append(re.sub(
                r"%([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), word))
        if re.search(r"=[0-9a-fA-F]{2}", word):
            out.append(re.sub(
                r"=([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), word))
        if len(word) >= 3 and "_ATBASH13" in globals():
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
        if re.fullmatch(r"[A-Za-z0-9+/=_-]{3,}", word):
            try:
                out.append(base64.b64decode(
                    word + "=" * (-len(word) % 4)
                ).decode("ascii"))
            except Exception:  # noqa: BLE001,S110
                pass
        if len(word) >= 3:
            out.append(word.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz"
                "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                "nopqrstuvwxyzabcdefghijklm"
                "NOPQRSTUVWXYZABCDEFGHIJKLM")))
        return out

    seen = {name}
    frontier = [name]
    for _depth in range(3):
        nxt = []
        for word in frontier:
            for cand in _layer(word):
                if not cand or cand in seen:
                    continue
                seen.add(cand)
                nxt.append(cand)
                folded = re.sub(
                    r"[^a-z0-9]+", "_",
                    cand.lower()).strip("_")
                if folded in _KNOWN_WORDS:
                    return folded
        frontier = nxt
        if not frontier:
            break
    return None


_FROZEN_GLOBALS = (
    "EXIT_REASONS", "_EXIT_REASONS", "_ALIASES",
    "_ALIASES_FROZEN", "_CONFUSABLES", "_KNOWN_WORDS",
    "_LEET", "_ROT13", "_SECRET_RE", "_PHRASE_TRIGGERS",
    # Helpers/classes/modules a payload/generator callback
    # rebinding mid-journal relabelled exits (geo12c).
    "_canonical_reason", "_phrase_dead", "_secret_name",
    "_affix_variant", "_decoded_known", "_num",
    "_direction", "_stored_seq", "_stored_items",
    "normalize_exit_reason", "partial_r", "realized_r",
    "_realized_r", "_clean_narrative",
    "build_journal_entry", "_build_journal_entry",
    "_flatten_partials", "_fold13", "_decoded_texts13",
    "_spaced_collapse13", "_secret_dressed13",
    "_secret_clean13", "_items13", "_is_mapping13",
    "_phrase_dead_plain", "_ATBASH13", "_ROT13_FULL13",
    "_namespace13", "sanitize_finite",
    "base64", "math", "re", "unicodedata", "Fraction",
    "MappingProxyType")


class _FrozenConstants:
    """Module constants restored after a callback runs
    (geo10c: payload() flipping _SECRET_RE/_ALIASES_FROZEN
    journaled a secret and relabelled later exits).
    Geo13c: __defaults__/__kwdefaults__/__code__ too."""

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
        cls._orig13 = funcs
        return cls._orig13

    @classmethod
    def _restore13(cls):
        for fn, defaults, kwdefaults, code in \
                cls._capture13():
            try:
                fn.__defaults__ = defaults
                fn.__kwdefaults__ = kwdefaults
                fn.__code__ = code
            except Exception:  # noqa: BLE001,S110
                pass

    def __enter__(self):
        self._capture13()
        self._restore13()
        g = globals()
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
        globals().update(self._saved)
        self._restore13()
        return False

def _namespace13(v):
    """Class-attr/descriptor payload fields (geo13c):
    a class-attr or descriptor entry hid wrong-side
    geometry and journaled a claimed win."""
    if _is_mapping13(v) or v is None:
        return None
    try:
        fields = object.__getattribute__(v, "__dict__")
    except Exception:  # noqa: BLE001
        fields = None
    out = dict(dict.items(fields)) \
        if isinstance(fields, dict) else {}
    corrupt = False
    known = {"direction", "entry", "zone", "side",
             "alive", "valid", "still_valid", "is_valid",
             "note", "status", "verdict", "regime",
             "narrative"}
    for cls in reversed(type(v).__mro__):
        if cls is object:
            continue
        for attr, member in list(cls.__dict__.items()):
            if attr.startswith("_"):
                continue
            if hasattr(member, "__get__"):
                if attr in known and attr not in out:
                    corrupt = True
                continue
            if callable(member):
                continue
            out.setdefault(attr, member)
    if any("__getattr__" in cls.__dict__
           for cls in type(v).__mro__):
        for attr in known:
            if attr in out:
                continue
            try:
                first = getattr(v, attr)
                second = getattr(v, attr)
            except Exception:  # noqa: BLE001,S112
                continue
            if type(first) is not type(second):
                corrupt = True
                continue
            out[attr] = first
    if corrupt:
        out["__descriptor_corrupt13__"] = True
    return out or None


def _num(v):
    """Strict finite number or None (geo6c): bool/string/
    Decimal/masked are corrupt shapes, subclasses read at
    their STORED value (a stop stored 3690 claiming 3699
    minted 15R from a 1.5R exit), exact Fraction is honest
    arithmetic, numpy scalars read their item."""
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, float):
            out = float.__float__(v)
        elif isinstance(v, int):
            out = float(int.__int__(v))
        elif type(v) is Fraction:
            out = v.numerator / v.denominator
        elif type(v).__module__ == "numpy" \
                and type(v).__name__ in (
                    "float16", "float32", "float64",
                    "int8", "int16", "int32", "int64",
                    "uint8", "uint16", "uint32", "uint64"):
            out = float(v.item())
        else:
            return None
    except Exception:  # noqa: BLE001 — overflow/hostile shape
        return None
    return out if math.isfinite(out) else None


def _direction(v):
    """Exact +1/-1 stored; True and a lying int subclass
    stored 0 claiming 1 are no direction."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        v = int.__int__(v)
    elif type(v).__module__ == "numpy" and type(v).__name__ in (
            "int8", "int16", "int32", "int64"):
        v = v.item()
    else:
        return None
    return v if v in (1, -1) else None


def _stored_seq(v, limit=10000):
    if isinstance(v, list):
        get, n = list.__getitem__, list.__len__(v)
    elif isinstance(v, tuple):
        get, n = tuple.__getitem__, tuple.__len__(v)
    else:
        return None
    return [get(v, i) for i in range(min(n, limit))]


def _stored_items(d, limit=1000):
    if not isinstance(d, dict):
        return []
    return list(dict.items(d))[:limit]


def normalize_exit_reason(reason: str) -> str:
    """Canonical exit reason.  Unknown reasons pass through
    lower-cased (never silently re-labelled as something else)."""
    # Encoded phrase exit before secret dress: base64/hex
    # phrase is the exit it spells, not a secret token.
    _phrase13 = _phrase_dead(reason) \
        if isinstance(reason, str) else None
    if _phrase13 is not None and _canonical_reason(
            reason) not in _EXIT_REASONS and \
            _canonical_reason(reason) not in _ALIASES_FROZEN:
        return {"invalidation": "invalidation",
                "sl": "sl", "tp": "tp3",
                "dead": "invalidation",
                "veto": "unknown"}[_phrase13]
    # Secret-shaped reason never journals verbatim (geo9c).
    if isinstance(reason, str) and (
            _SECRET_RE.search(str.__str__(reason).strip())
            or _secret_dressed13(str.__str__(reason))):
        return "unknown"
    if isinstance(reason, str) and "%" in reason:
        decoded = re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)),
            str.__str__(reason))
        if _canonical_reason(decoded) in _KNOWN_WORDS:
            reason = decoded
    r = _canonical_reason(reason)
    if not r:
        return "unknown"
    if r in _EXIT_REASONS:
        return r
    if r in _ALIASES_FROZEN:
        return _ALIASES_FROZEN[r]
    # Phrase exit (geo12c): "price already went through
    # the stop" split the journal vocabulary whole.  Exact
    # aliases win first (breakeven_stop_hit is not sl).
    phrase = _phrase_dead(reason)
    if phrase is not None:
        return {"invalidation": "invalidation",
                "sl": "sl", "tp": "tp3",
                "dead": "invalidation",
                "veto": "unknown"}[phrase]
    # Digit-dressed target/stop (geo9c: "tp_1", "tp01",
    # "sl1" were fresh vocabulary).
    m = re.fullmatch(r"tp0*([123])", r.replace("_", ""))
    if m:
        return f"tp{m.group(1)}"
    if re.fullmatch(r"sl[0-9]*", r):
        return "sl"
    # Composite of known reasons ("sl/tp1", "sl sl") is
    # ambiguous, never a fresh journal vocabulary word.
    parts = r.split("_")
    known = set(_EXIT_REASONS) | set(_ALIASES_FROZEN)
    if len(parts) > 1 and sum(
            part in known for part in parts) >= 2:
        return "unknown"
    # Contradicting compound (geo10c:
    # "stop_loss_take_profit" / "manual_panic" passed
    # through as fresh vocabulary).
    families = set()
    token_set = set(parts)
    if token_set & {"sl", "stoploss"} \
            or "stop_loss" in r:
        families.add("sl")
    if token_set & {"tp", "tp1", "tp2", "tp3",
                    "takeprofit"} or "take_profit" in r:
        families.add("tp")
    if token_set & {"manual", "owner"}:
        families.add("manual")
    if token_set & {"panic", "emergency"}:
        families.add("panic")
    if token_set & {"timeout", "expired", "expiry"} \
            or "time_stop" in r:
        families.add("time")
    if token_set & {"invalidation", "invalidated"}:
        families.add("invalidation")
    if token_set & {"breakeven"}:
        families.add("breakeven")
    if len(families) >= 2:
        return "unknown"
    return r


def partial_r(*, entry_price: float, stop: float, direction: int,
              exit_price: float) -> float:
    """R of one exit price against the locked entry/stop.

    Fail-closed geometry (geo6c): strict stored numbers, the
    stop must sit on the LOSS side (a long stop above entry
    is widened/inverted geometry, not risk — abs() graded it
    as risk), and epsilon risk / absurd prices mint no R."""
    _exact = [Fraction(v) if type(v) is Fraction
              else Fraction(_num(v)) if _num(v) is not None
              else None
              for v in (entry_price, stop, exit_price)]
    entry_price = _num(entry_price)
    stop = _num(stop)
    exit_price = _num(exit_price)
    direction = _direction(direction)
    # Hair boundary (geo10c): exact Fraction exit a hair
    # below half the entry rounded onto the ratio floor
    # and minted -184R.
    if direction is not None and all(
            v is not None for v in _exact) and _exact[0] > 0 \
            and (not Fraction(1, 2)
                 <= _exact[2] / _exact[0] <= 2
                 or not Fraction(1, 2)
                 <= _exact[1] / _exact[0] <= 2):
        return 0.0
    if entry_price is None or stop is None or exit_price is None \
            or direction is None:
        return 0.0
    if not all(1e-4 <= v <= 1e7
               for v in (entry_price, stop, exit_price)):
        return 0.0
    # Foreign-scale prices (geo9c): an exit at 369 against a
    # 3690 entry (cents dress) minted -332R of fiction.
    if not 0.5 <= exit_price / entry_price <= 2.0 \
            or not 0.5 <= stop / entry_price <= 2.0:
        return 0.0
    risk = (entry_price - stop) * direction
    if risk <= max(1e-9, abs(entry_price) * 1e-5):
        return 0.0
    out = (exit_price - entry_price) * direction / risk
    # Absurd R is corrupt geometry, not expectancy (geo7c:
    # risk a hair above the epsilon floor minted 1.57M R;
    # realized_r already refuses |R| beyond 1e6).
    if not math.isfinite(out) or abs(out) > 1e6:
        return 0.0
    # Exact hair (geo12c): Fraction geometry a hair below
    # 1.50R rounded onto it in float and minted the TP1
    # floor.  Conservative: never report R past exact.
    if all(v is not None for v in _exact):
        exact_risk = (_exact[0] - _exact[1]) * direction
        if exact_risk > 0:
            exact_out = (_exact[2] - _exact[0]) \
                * direction / exact_risk
            while out > 0 and Fraction(out) > exact_out:
                out = math.nextafter(out, -math.inf)
            # Geo13c dressed loss: exact exit a hair below
            # entry rounded to 0.0 and read as breakeven.
            if exact_out < 0 and out >= 0:
                out = -5e-324
            elif exact_out > 0 and out <= 0:
                out = 5e-324
    return out


def _flatten_partials(partials):
    """Partial dicts from nested containers (geo12c): a
    generator/set of partials beside list partials hid
    over-banking.  (items, corrupt?) bounded."""
    items = []
    corrupt = False
    stack = [partials]
    steps = 0
    while stack:
        steps += 1
        if steps > 200000:
            return items, True
        item = stack.pop()
        if _is_mapping13(item):
            items.append(dict(_items13(item, 10000) or []))
        elif isinstance(item, (list, tuple)):
            stored = _stored_seq(item, 10001)
            if stored is None:
                corrupt = True
                continue
            if len(stored) > 10000:
                corrupt = True
            stack.extend(reversed(stored[:10000]))
        elif isinstance(item, (set, frozenset)):
            get = set.__iter__ if isinstance(item, set) \
                else frozenset.__iter__
            stack.extend(list(get(item))[:10000])
        elif isinstance(item, (str, bytes)) or item is None:
            corrupt = True
        elif hasattr(item, "__next__") or \
                hasattr(item, "__iter__"):
            yielded = []
            try:
                for sub in item:
                    yielded.append(sub)
                    if len(yielded) > 10000:
                        corrupt = True
                        break
            except Exception:  # noqa: BLE001
                corrupt = True
            stack.extend(reversed(yielded))
        else:
            items.append(item)
        if len(items) > 10000:
            return items, True
    return items, corrupt


def realized_r(partials, final_r: float) -> float:
    with _FrozenConstants():
        return _realized_r(partials, final_r)


def _realized_r(partials, final_r: float) -> float:
    """Volume-weighted realized R.

    ``partials`` is a list of ``{"fraction": f, "r": r}`` (fraction
    of the original position banked at R ``r``).  ``final_r`` is
    the R of the final exit on the remainder.  Fractions must sum
    to <= 1.0 — over-banking is a bug, never silently clipped.

    Geo6c: containers read stored (a lying list/dict claimed
    small fractions over stored full banking), numbers are
    strict stored values (string/bool/Decimal refuse), a
    respelled duplicate key is corrupt, and |R| beyond 1e6
    is corrupt, never expectancy."""
    if partials is None:
        items = []
    elif isinstance(partials, (str, bytes, dict)):
        raise TypeError(
            f"partials is not a list: {partials!r}")
    else:
        # Nested generator/set partials (geo12c) flatten
        # bounded under frozen constants; overflow or a
        # broken stream is corrupt, never truncated.
        with _FrozenConstants():
            items, _corrupt = _flatten_partials(partials)
        if _corrupt or len(items) > 10000:
            raise ValueError("too many partials")
    total_frac = 0.0
    exact_frac = Fraction(0)
    exact_claimed = False
    total = 0.0
    for p in items:
        if not _is_mapping13(p):
            raise TypeError(f"partial is not a dict: {p!r}")
        if len(_items13(p, 10001) or []) > 10000:
            raise ValueError("partial dict too large")
        fields = {}
        for k, v in _items13(p, 10000) or []:
            canon = _canonical_reason(k) \
                if isinstance(k, str) else None
            if canon in ("fraction", "r"):
                if canon in fields:
                    raise ValueError(
                        f"partial duplicate key: {p!r}")
                fields[canon] = v
        frac = _num(fields.get("fraction", 0.0))
        r = _num(fields.get("r", 0.0))
        if frac is None or r is None or abs(r) > 1e6:
            raise ValueError("partial not finite")
        # Hair boundaries (geo10c): exact Fraction
        # fraction/r a hair past the bound rounded onto
        # it in float and banked.
        for _raw in (fields.get("fraction"),
                     fields.get("r")):
            if type(_raw) is Fraction and (
                    _raw > 1 or _raw < 0
                    if _raw is fields.get("fraction")
                    else abs(_raw) > 10 ** 6):
                raise ValueError("partial not finite")
        if frac < 0.0 or frac > 1.0:
            raise ValueError(f"partial fraction out of range: {frac}")
        if type(fields.get("fraction")) is Fraction:
            exact_claimed = True
            exact_frac += fields["fraction"]
        else:
            exact_frac += Fraction(frac).limit_denominator(
                10 ** 12)
        total_frac += frac
        total += frac * r
    if total_frac > 1.0 + 1e-12 or (
            exact_claimed and exact_frac > 1):
        raise ValueError(
            f"partial fractions sum to {total_frac:.3f} > 1.0")
    if type(final_r) is Fraction \
            and abs(final_r) > 10 ** 6:
        raise ValueError(f"final_r not finite: {final_r!r}")
    final_r = _num(final_r)
    if final_r is None or abs(final_r) > 1e6:
        raise ValueError(f"final_r not finite: {final_r!r}")
    out = total + max(0.0, 1.0 - total_frac) * final_r
    if not math.isfinite(out):
        raise ValueError("realized R not finite")
    return out


def _clean_narrative(narrative) -> list:
    """Narrative items bounded/cleaned (geo8c: a 10000-char
    string and 1e308 journaled verbatim).  Nested
    generator/set/list narrative (geo12c) flattens bounded;
    secret dress never journals."""
    from ..finite import _clean_str
    flat = []
    stack = [narrative]
    steps = 0
    while stack and len(flat) < 200:
        steps += 1
        if steps > 100000:
            break
        item = stack.pop()
        if _is_mapping13(item):
            stack.extend(
                v for _k, v in reversed(
                    _items13(item, 64) or []))
        elif isinstance(item, (list, tuple)):
            stored = _stored_seq(item, 200)
            if stored is not None:
                stack.extend(reversed(stored))
        elif isinstance(item, (set, frozenset)):
            get = set.__iter__ if isinstance(item, set) \
                else frozenset.__iter__
            stack.extend(list(get(item))[:200])
        elif isinstance(item, (str, bytes)) \
                or item is None or type(item) is bool \
                or isinstance(item, (int, float)) \
                or type(item) is Fraction:
            if item is not narrative:
                flat.append(item)
        elif hasattr(item, "__next__") or \
                hasattr(item, "__iter__"):
            yielded = []
            try:
                with _FrozenConstants():
                    for sub in item:
                        yielded.append(sub)
                        if len(yielded) >= 200:
                            break
            except Exception:  # noqa: BLE001,S110
                pass
            stack.extend(reversed(yielded))
    # Geo13c split secret: keyword in one narrative item,
    # value in the next, journaled the value whole.
    _joined = " ".join(
        str.__str__(x) for x in flat[:200]
        if isinstance(x, str))
    _split_secret = bool(_joined) and (
        _SECRET_RE.search(_joined)
        or _secret_dressed13(_joined))
    _seen_keyword = False
    out = []
    for x in flat[:200]:
        if x is None or type(x) is bool:
            out.append(x)
        elif isinstance(x, str):
            text = str.__str__(x)
            if _split_secret and _seen_keyword:
                out.append("[redacted]")
                continue
            if _split_secret and (
                    _SECRET_RE.search(text)
                    or _secret_dressed13(text)
                    or any(word in _fold13(text).split("_")
                           for word in (
                               "password", "passcode",
                               "secret", "token", "api",
                               "bearer", "cookie"))):
                _seen_keyword = True
            out.append(_clean_str(_secret_clean13(text)))
        elif isinstance(x, (int, float)) \
                or type(x) is Fraction:
            num = _num(x)
            if num is not None and abs(num) <= 1e12:
                out.append(num)
    return out


def build_journal_entry(state_payload: dict, *, reason: str,
                        realized: float,
                        pnl_dollars: float | None = None,
                        exit_price: float | None = None,
                        partials: list | None = None) -> dict:
    with _FrozenConstants():
        return _build_journal_entry(
            state_payload, reason=reason, realized=realized,
            pnl_dollars=pnl_dollars, exit_price=exit_price,
            partials=partials)


def _build_journal_entry(state_payload, *, reason, realized,
                         pnl_dollars=None, exit_price=None,
                         partials=None) -> dict:
    """Journal entry for one exited setup.

    ``state_payload`` is ``NarrativeState.payload()`` (duck-typed:
    anything with a ``payload()`` method or a plain dict works —
    this module must not import ``live/narrative.py``).
    Carries the FULL narrative chain (zone -> sweep ->
    displacement -> confirm -> entry -> management), footprint
    inputs (late_confirm / high_vol / ATR regime), tier +
    opposing + TP adjustment, and the exit.  JSON-safe: the
    payload is already JSON-safe, so the entry is too.
    """
    # Snapshot stored payload once (geo6c): a lying dict
    # subclass claimed direction/regime/flags over stored
    # values, "false" journaled late_confirm=True, string
    # numbers rode through, and partials/narrative aliased
    # the caller's containers for later mutation.
    # Snapshot exit scalars/partials BEFORE payload()
    # (geo7c reentrancy: payload() appended a forged
    # partial to the caller's list and it journaled).
    reason_snap = normalize_exit_reason(reason)
    realized_snap = _num(realized)
    if realized_snap is not None and abs(realized_snap) > 1e6:
        realized_snap = None  # absurd R never journals
    pnl_snap = _num(pnl_dollars) \
        if pnl_dollars is not None else None
    if pnl_snap is not None and abs(pnl_snap) > 1e12:
        pnl_snap = None
    exit_snap = _num(exit_price) \
        if exit_price is not None else None
    _exit_unreadable = exit_price is not None and (
        exit_snap is None
        or not 1e-4 <= exit_snap <= 1e7)
    if exit_snap is not None \
            and not 1e-4 <= exit_snap <= 1e7:
        exit_snap = None
    if _exit_unreadable:
        # Supplied-but-unreadable exit (geo11c: huge-int /
        # unit / nested exit_price) journaled claimed R
        # against no exit fact.
        realized_snap = None
    partials_snap = []
    partials_corrupt = False
    if partials is not None:
        if isinstance(partials, (str, bytes, dict)):
            partials_corrupt = True
            stored_parts = []
        else:
            with _FrozenConstants():
                stored_parts, _corrupt = \
                    _flatten_partials(partials)
            partials_corrupt = _corrupt
        for part in stored_parts:
            if _is_mapping13(part):
                if len(_items13(part, 10001) or []) > 10000:
                    partials_corrupt = True
                partials_snap.append(
                    dict(_items13(part, 10000) or []))
            else:
                partials_corrupt = True
    _payload_corrupt13 = False
    if isinstance(state_payload, (str, bytes)):
        # Geo13c duplicate-key JSON payload two-truths
        # journaled a claimed win; honest JSON reads.
        import json as _json13

        def _no_dup13(pairs):
            out = {}
            for _k, _v in pairs:
                if _k in out:
                    raise ValueError("duplicate key")
                out[_k] = _v
            return out

        try:
            raw_payload = _json13.loads(
                state_payload, object_pairs_hook=_no_dup13)
            if not isinstance(raw_payload, dict):
                _payload_corrupt13 = True
                raw_payload = {}
        except Exception:  # noqa: BLE001
            _payload_corrupt13 = True
            raw_payload = {}
    elif hasattr(state_payload, "payload"):
        with _FrozenConstants():
            raw_payload = state_payload.payload()
    elif _is_mapping13(state_payload):
        raw_payload = state_payload
    else:
        # Geo13c class-attr/descriptor payload fields.
        raw_payload = _namespace13(state_payload) or {}
        if raw_payload.get(
                "__descriptor_corrupt13__") is True:
            _payload_corrupt13 = True
    # Canonical payload keys (geo8c: a respelled "entry" key
    # hid incoherent geometry; a respelled duplicate entry
    # outvoted the coherent one).  Duplicate canonical known
    # keys with differing values are a corrupt record.
    _known_keys = {
        "direction", "regime", "entry", "zone", "sweep",
        "displacement", "confirm", "management", "opposing",
        "entry_tier", "tp_adjustment", "atr_regime",
        "atr_ratio", "late_confirm", "high_vol",
        "complex_pullback", "narrative", "side",
        "still_valid", "is_valid", "validity", "setup",
        "geometry", "plan", "trade", "breached",
        "invalidation_breached", "is_expired", "alive",
        "valid", "expired", "note", "status", "verdict"}
    payload: dict = {}
    payload_corrupt = _payload_corrupt13
    if _is_mapping13(raw_payload):
        if len(_items13(raw_payload, 10001) or []) > 10000:
            payload_corrupt = True
        if isinstance(raw_payload, dict) and raw_payload.get(
                "__descriptor_corrupt13__") is True:
            payload_corrupt = True
        for k, v in _items13(raw_payload, 10000) or []:
            canon = _canonical_reason(k) \
                if isinstance(k, str) else None
            key = canon if canon in _known_keys else k
            if key in payload:
                _old = payload[key]
                same = _old is v or (
                    type(_old) is type(v)
                    and type(_old) in (int, float, str, bool)
                    and _old == v)
                if not same and canon in _known_keys:
                    payload_corrupt = True
                continue
            payload[key] = v

    # Nested setup wrapper (geo11c): incoherent geometry
    # under setup/geometry/plan/trade journaled claimed R
    # while the flat entry read absent.  Fill absent flat
    # fields from the wrapper; differing duplicates corrupt.
    for _wrap in ("setup", "geometry", "plan", "trade"):
        _wv = payload.get(_wrap)
        if _is_mapping13(_wv):
            for _k, _v in _items13(_wv, 10000) or []:
                _canon = _canonical_reason(_k) \
                    if isinstance(_k, str) else None
                if _canon in ("direction", "entry", "zone",
                              "side", "still_valid",
                              "is_valid", "alive", "valid"):
                    if _canon in payload and \
                            payload[_canon] is not _v:
                        try:
                            if payload[_canon] != _v:
                                payload_corrupt = True
                        except Exception:  # noqa: BLE001
                            payload_corrupt = True
                    else:
                        payload.setdefault(_canon, _v)
    # Verdict dissent (geo11c): still_valid=false with a
    # claimed take-profit win journaled the win.
    for _vk in ("still_valid", "is_valid", "alive",
                "valid"):
        _vv = payload.get(_vk)
        if _vv is False or (
                isinstance(_vv, (int, float))
                and not isinstance(_vv, bool)
                and _num(_vv) == 0) or (
                isinstance(_vv, str)
                and _canonical_reason(_vv) in (
                    "false", "no", "dead", "invalid")):
            payload_corrupt = True
    for _vk in ("breached", "invalidation_breached",
                "is_expired", "expired"):
        _bv = payload.get(_vk)
        if _bv is True or (
                isinstance(_bv, (int, float))
                and not isinstance(_bv, bool)
                and _num(_bv) == 1):
            payload_corrupt = True
    if isinstance(payload.get("validity"), str) and \
            _canonical_reason(payload["validity"]) in (
                "dead", "invalid", "expired", "false"):
        payload_corrupt = True
    # Phrase dissent (geo12c): "setup is dead" / "do not
    # take this" in note/status journaled a claimed win.
    for _pk in ("note", "status", "verdict", "validity"):
        if _phrase_dead(payload.get(_pk)) in (
                "dead", "veto", "invalidation", "sl"):
            payload_corrupt = True
        # Geo13c duplicate-key JSON note two-truths.
        _nv = payload.get(_pk)
        if isinstance(_nv, str) and _nv.strip().startswith(
                "{"):
            import json as _json13

            def _no_dup13(pairs):
                out = {}
                for _k, _v in pairs:
                    if _k in out:
                        raise ValueError("duplicate key")
                    out[_k] = _v
                return out

            try:
                _parsed = _json13.loads(
                    _nv, object_pairs_hook=_no_dup13)
            except Exception:  # noqa: BLE001
                payload_corrupt = True
            else:
                if isinstance(_parsed, dict) and any(
                        _canonical_reason(_k) in (
                            "alive", "valid", "still_valid",
                            "is_valid")
                        and (_v is False or _num(_v) == 0)
                        for _k, _v in _parsed.items()):
                    payload_corrupt = True

    def _clean_value(v, depth=0):
        # Stored scalars only: sanitize_finite would journal a
        # lying float subclass at its claimed finiteness.
        if depth > 4:
            return None
        if v is None or type(v) is bool:
            return v
        if isinstance(v, str):
            from ..finite import _clean_str
            # Secret dress never journals (geo10c).
            return _clean_str(_secret_clean13(
                str.__str__(v)))
        if isinstance(v, (int, float)) or type(v) is Fraction:
            out = _num(v)
            return out if out is not None \
                and abs(out) <= 1e12 else None
        if _is_mapping13(v):
            out = {}
            for k, val in _items13(v, 64) or []:
                if isinstance(k, str):
                    canon_key = _canonical_reason(k) \
                        or str.__str__(k)
                    # Secret-shaped key (geo12c) never
                    # journals; honest compounds stand.
                    if _secret_name(canon_key) or \
                            _SECRET_RE.search(
                                str.__str__(k)):
                        continue
                    out.setdefault(
                        canon_key,
                        _clean_value(val, depth + 1))
            return out
        seq = _stored_seq(v, 200)
        if seq is not None:
            return [_clean_value(x, depth + 1) for x in seq]
        return None

    def _section(name):
        v = payload.get(name)
        return _clean_value(v) if _is_mapping13(v) else {}

    def _text(name, default):
        v = payload.get(name, default)
        if type(v) is not str:
            return default
        from ..finite import _clean_str
        return _clean_str(_secret_clean13(v))

    def _flag(name):
        return payload.get(name) is True

    clean_partials = []
    for fields in partials_snap:
        canon_fields: dict = {}
        for k, v in fields.items():
            canon = _canonical_reason(k) \
                if isinstance(k, str) else None
            if canon in ("fraction", "r"):
                if canon in canon_fields:
                    partials_corrupt = True
                canon_fields[canon] = v
        frac = _num(canon_fields.get("fraction"))
        r = _num(canon_fields.get("r"))
        if frac is None or r is None \
                or not 0.0 <= frac <= 1.0 or abs(r) > 1e6:
            partials_corrupt = True
        else:
            clean_partials.append({"fraction": frac, "r": r})
    if sum(part["fraction"] for part in clean_partials) \
            > 1.0 + 1e-12:
        partials_corrupt = True  # over-banked journal
    if partials_corrupt:
        clean_partials = []
        realized_snap = None
    if payload_corrupt:
        realized_snap = None
    narrative = payload.get("narrative")
    atr_ratio = _num(payload["atr_ratio"]) \
        if "atr_ratio" in payload else 0.0
    if atr_ratio is not None \
            and not 0.0 <= atr_ratio <= 1e6:
        atr_ratio = None
    direction = _direction(payload.get("direction"))
    # Side synonym contradicting direction (geo10c:
    # direction=-1 with side="long" journaled a win
    # against the wrong geometry).
    _side = payload.get("side")
    if isinstance(_side, str):
        _side_dir = {"long": 1, "short": -1}.get(
            _canonical_reason(_side))
        if _side_dir is not None:
            if direction is not None \
                    and _side_dir != direction:
                payload_corrupt = True
                realized_snap = None
            elif direction is None:
                direction = _side_dir
    # Incoherent entry geometry never journals a claimed
    # win (geo7c: stop/target on the wrong side of entry
    # with realized +2.5R).
    entry_section = _section("entry")
    raw_entry = payload.get("entry")
    if _is_mapping13(raw_entry):
        # Canonical entry fields (geo8c: respelled "stop"
        # hid wrong-side geometry; string price / float
        # direction skipped the check entirely).
        _field_aliases = {
            "price": "price", "entry_price": "price",
            "entry": "price", "stop": "stop",
            "stop_loss": "stop", "sl": "stop",
            "invalidation": "stop", "target": "target",
            "tp": "target", "tp1": "target",
            "take_profit": "target"}
        fields: dict = {}
        geometry_corrupt = len(
            _items13(raw_entry, 10001) or []) > 10000
        for k, v in _items13(raw_entry, 10000) or []:
            canon = _field_aliases.get(
                _canonical_reason(k)
                if isinstance(k, str) else "")
            if canon is None:
                continue
            if canon in fields and fields[canon] is not v:
                _old = fields[canon]
                if not (type(_old) is type(v)
                        and type(_old) in (
                            int, float, str, bool)
                        and _old == v):
                    geometry_corrupt = True
                continue
            fields[canon] = v
        entry_px = _num(fields.get("price"))
        stop_px = _num(fields.get("stop"))
        target_px = _num(fields.get("target"))
        if any(name in fields and _num(fields[name]) is None
               for name in fields):
            geometry_corrupt = True
        if "direction" in payload and direction is None:
            geometry_corrupt = True
        # Foreign-scale geometry (geo10c): stop/target/
        # exit/zone an order of magnitude from entry
        # journaled claimed R against fiction.
        if entry_px is not None and entry_px > 0:
            for _val in (stop_px, target_px, exit_snap):
                if _val is not None and not (
                        0.5 <= _val / entry_px <= 2.0):
                    geometry_corrupt = True
            _zone = payload.get("zone")
            if _is_mapping13(_zone):
                for _zk, _zv in _items13(_zone, 10000) or []:
                    if isinstance(_zk, str) and \
                            _canonical_reason(_zk) in (
                                "bottom", "top", "low",
                                "high"):
                        _znum = _num(_zv)
                        if _znum is not None and not (
                                0.5 <= _znum / entry_px
                                <= 2.0):
                            geometry_corrupt = True
        if geometry_corrupt:
            realized_snap = None
        elif direction is not None and entry_px is not None:
            if (stop_px is not None
                    and (entry_px - stop_px) * direction <= 0) \
                    or (target_px is not None
                        and (target_px - entry_px)
                        * direction <= 0):
                realized_snap = None
            elif not clean_partials \
                    and exit_snap is not None \
                    and realized_snap is not None:
                # Exit-move sign vs claimed R (geo8c: exit
                # below a long entry journaled +2.5R; banked
                # partials exempt — they can carry the total).
                move = (exit_snap - entry_px) * direction
                # Geo13c exact hair: Fraction exit a hair
                # below entry rounded onto it and a dressed
                # loss journaled as a win.
                _exact_move = None
                try:
                    _exact_move = (
                        Fraction(exit_price)
                        - Fraction(fields.get("price"))
                    ) * direction
                except Exception:  # noqa: BLE001
                    _exact_move = None
                if _exact_move is not None:
                    if (_exact_move > 0
                            and realized_snap < 0) or (
                            _exact_move < 0
                            and realized_snap > 0):
                        realized_snap = None
                elif (move > 0 and realized_snap < 0) or \
                        (move < 0 and realized_snap > 0):
                    realized_snap = None
    return sanitize_finite({
        "kind": "narrative_exit",
        "exit_reason": reason_snap,
        "realized_r": realized_snap,
        "pnl_dollars": pnl_snap,
        "exit_price": exit_snap,
        "partials": clean_partials,
        "direction": direction if direction is not None else 0,
        "regime": _text("regime", "unknown"),
        "entry": entry_section,
        "zone": _section("zone"),
        "sweep": _section("sweep"),
        "displacement": _section("displacement"),
        "confirm": _section("confirm"),
        "management": _section("management"),
        "opposing": _section("opposing"),
        "entry_tier": _text("entry_tier", ""),
        "tp_adjustment": _section("tp_adjustment"),
        "atr_regime": _text("atr_regime", "NORMAL"),
        "atr_ratio": atr_ratio,
        "late_confirm": _flag("late_confirm"),
        "high_vol": _flag("high_vol"),
        "complex_pullback": _flag("complex_pullback"),
        "narrative": _clean_narrative(narrative),
    })
