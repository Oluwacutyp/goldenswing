"""Hierarchical decisive test for an AMBIGUOUS breakout
(footprint score 40-69).

HIERARCHY, NEVER DEMOCRACY.  The old-bot autopsy is the
warning: 5 strategies voted by weighted confidence and
cancelled by design, killing a +310% bot (17 trades, +0.3%).
This module contains NO voting: no majority, no counting
indicators, no weighted confidence.  The chain is sequential
— HTF Zone -> Sweep -> Displacement -> CHoCH+FVG -> Entry.
Each step is a GATE, not a vote.  If a step fails, invalidate
and go back to the previous state, never vote.

The next bar is a DECISIVE TEST, not a vote.  ONE decisive
condition decides:

- Close back INSIDE the zone band -> RETAIL
  (mean-reversion sweep).  The close is decisive; the
  reclaim evidence (wick reclaim, reclaim BOS, volume fade,
  FVG mitigation) is logged, never counted.
- Close BEYOND the edge (>= 0.25 ATR) + ALL hierarchical
  confirms hold (body-dominated, volume, BOS hold, FVG
  unmitigated) -> INSTITUTIONAL (breakout trend).
- Close beyond but a confirm fails -> MIXED: wait ONE more
  bar (max 2 bars total), then invalidate if still mixed.
- Doji / indecisive (no decisive close) -> wait ONE more
  bar, then invalidate.
- FVG mitigated during the wait (close beyond + close
  inside the FVG) -> INVALIDATE immediately: the entry
  level is gone.
- Missed move: close > 1.0 ATR from the FVG -> INVALIDATE
  "missed, price ran >1 ATR, no chase", back to STATE 1.
  Never chase, never enter late at a worse price.
- Time cap: max 2 bars total (M15 normal, M5 high-vol),
  then INVALIDATE.  Never extend indefinitely, never wait
  for a 3rd bar.

High-volatility fast path: ATR > 1.5x average ATR, or NY
open, or a news session -> M5 decisive test: the next 2
M5 bars decide, max wait 2 M5 bars (10 min), never 2 M15.
Log "high-volatility fast path, M5 decisive test, max
10 min".

Tick-level reclaim: tick close back inside the edge + tick
BOS reclaim = EARLY RETAIL WARNING.  Tick is early warning,
bar close is decisive, never trade on tick alone.

After the test: institutional -> BREAKOUT_TREND state
machine (retest hold / BOS + 2 closes, scale in); retail ->
SWEEP state machine (STATE 2 sweep confirmed, STATE 3
displacement check, etc.); never both, never trade
ambiguous.  A second-bar institutional confirm is a LATE
CONFIRM: 0.5x size, differentiated management
(``live/management.py``).

Score re-rating on the decisive test: institutional
min(100, score + 23) (55 -> 78), retail max(0, score - 23)
(55 -> 32).  The test re-rates the attempt; the 23-point
move is the documented size of it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

import numpy as np

# Next-bar thresholds (spec).
NEXT_CLOSE_BEYOND_ATR = 0.25
NEXT_BODY_WICK_MIN = 1.2
NEXT_VOLUME_MIN = 1.2
RETAIL_VOLUME_MAX = 0.8
DOJI_BODY_WICK_MAX = 0.5
DOJI_RANGE_ATR = 0.25
MISSED_FVG_ATR = 1.0
HIGH_VOL_ATR_MULT = 1.5
VOTE_ADJUST = 23.0


def _strict_num(value) -> float | None:
    """Stored-value finite number or None (geo6b): a float
    subclass stored ATR 10 claiming 1000 shrank the missed
    distance to nothing; base-class conversion judges the
    stored value, honest numpy/Decimal/Fraction measure the
    same, bool/string/junk never coerce."""
    if isinstance(value, (bool, np.bool_, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, np.floating):
            out = np.floating.__float__(value)
        elif isinstance(value, np.integer):
            out = float(np.integer.__int__(value))
        elif isinstance(value, Decimal):
            out = Decimal.__float__(value)
        elif isinstance(value, Fraction):
            # geo7b: __float__ reads numerator/denominator
            # property claims; judge the stored pair.
            pair = _fraction_pair(value)
            if pair is None:
                return None
            out = float(Fraction(pair[0], pair[1]))
        else:
            return None
    except Exception:  # noqa: BLE001 - unreadable stored value
        return None
    return out if math.isfinite(out) else None

def _fraction_pair(value):
    """Stored Fraction pair, exact ints only (geo8b): a
    mutated _numerator holding Fraction(3700)/True/Decimal
    was judged as the CLAIM by the pair constructor — the
    stored 3800 market-filled at 3700.  Type dress in the
    private pair is corrupt, never a value."""
    num = object.__getattribute__(value, "_numerator")
    den = object.__getattribute__(value, "_denominator")
    if isinstance(num, bool) or isinstance(den, bool) \
            or not isinstance(num, int) \
            or not isinstance(den, int):
        return None
    num, den = int.__int__(num), int.__int__(den)
    return (num, den) if den > 0 else None


def _decimal_exact(sign, digits, exponent):
    """Exact Decimal rational, bounded (geo8b): a compact
    Decimal('1e100000') amplified into a 332k-bit integer
    in the chase path.  Magnitude beyond 1e30 (far outside
    every price envelope) clamps to a sentinel preserving
    sign/order vs envelope values; in-envelope dress —
    however many digits — stays exact."""
    if not digits or all(d == 0 for d in digits):
        return Fraction(0)
    adjusted = exponent + len(digits) - 1
    if adjusted > 30:
        return Fraction(-(10 ** 31) if sign else 10 ** 31)
    if adjusted < -30:
        return Fraction(-1, 10 ** 31) if sign \
            else Fraction(1, 10 ** 31)
    num = 0
    for i in range(0, len(digits), 9):
        chunk = digits[i:i + 9]
        part = 0
        for digit in chunk:
            part = part * 10 + digit
        num = num * 10 ** len(chunk) + part
    if sign:
        num = -num
    if exponent >= 0:
        return Fraction(num * 10 ** exponent)
    return Fraction(num, 10 ** (-exponent))


def _exact_frac(value) -> Fraction | None:
    """Exact stored rational (geo7b): Decimal/Fraction/
    longdouble a hair beyond a chase boundary rounded onto
    it in float; boundaries judge the exact stored value.
    Fraction numerator/denominator PROPERTIES are claims —
    the stored _numerator/_denominator are the value."""
    if isinstance(value, (bool, np.bool_, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
            return Fraction(out) if math.isfinite(out) else None
        if isinstance(value, int):
            return Fraction(int.__int__(value))
        if isinstance(value, np.floating):
            if isinstance(value, np.longdouble):
                num, den = np.longdouble.as_integer_ratio(value)
                return Fraction(int(num), int(den))
            out = np.floating.__float__(value)
            return Fraction(out) if math.isfinite(out) else None
        if isinstance(value, np.integer):
            return Fraction(np.integer.__int__(value))
        if isinstance(value, Decimal):
            sign, digits, exponent = Decimal.as_tuple(value)
            if not isinstance(exponent, int):
                return None
            return _decimal_exact(sign, digits, exponent)
        if isinstance(value, Fraction):
            pair = _fraction_pair(value)
            return Fraction(pair[0], pair[1]) \
                if pair is not None else None
    except Exception:  # noqa: BLE001 - unreadable stored value
        return None
    return None



def _exact_int(value) -> int | None:
    """Exact stored int (geo6b): direction/waits subclasses
    stored 999/-5 claiming +1/0 via __int__/__eq__ flipped
    the breakout side and re-armed the wait forever."""
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, np.integer):
        return np.integer.__int__(value)
    return None


def _stored_dict(value) -> dict | None:
    """Snapshot of a dict's stored items, read once (geo6b):
    a bar dict whose .get claims a near close over a stored
    runaway close, or flips volume_ratio between reads, is
    judged on what it stores."""
    if not isinstance(value, dict):
        return None
    try:
        # geo7b: only exact plain-str keys are evidence — a
        # respelled key whose __eq__/__hash__ claim the exact
        # key overwrote it in the dict itself.
        return {k: dict.__getitem__(value, k)
                for k in dict.keys(value) if type(k) is str}
    except Exception:  # noqa: BLE001 - corrupt container
        return None



# Affix/currency twins + phrase dissent (geo12b):
# usd_entry / chase2 / xau_chase and "chasing the move"
# dissent like the plain keys/verdicts; honest telemetry
# names keep their full name.
_AFFIX_TOKENS = frozenset({
    "usd", "xau", "xag", "gold", "silver", "eur", "gbp",
    "jpy", "aud", "cad", "chf", "nzd"})
_HONEST_KEYS = frozenset({
    "session_open", "pin_bar", "token_count",
    "fencing_token", "sweep_index", "planned_targets",
    "stop_loss", "margin_free", "currency_usd"})
_DIRECTION_CORES = frozenset({
    "direction", "side", "bias", "trade_direction",
    "signal_direction", "order_side", "dir", "position",
    "long_short"})
_LEVEL_CORES = frozenset({
    "entry", "entry_price", "limit", "limit_price",
    "trigger", "trigger_price", "retest", "retest_level",
    "chase", "chase_level"})
_VERDICT_CORES = frozenset({
    "decision", "verdict", "status", "state", "confirmation"})
_NB_PINNED = (
    "_strict_num", "_exact_frac", "_exact_int", "_price",
    "_stored_dict", "_affix_core", "_phrase_dissent",
    "_cap_ceiling", "_cap_floor", "_cap_ceiling_exact",
    "_cap_floor_exact", "_body_wick", "_is_doji",
    "NEXT_CLOSE_BEYOND_ATR", "NEXT_BODY_WICK_MIN",
    "NEXT_VOLUME_MIN", "RETAIL_VOLUME_MAX",
    "DOJI_BODY_WICK_MAX", "DOJI_RANGE_ATR", "MISSED_FVG_ATR",
    "HIGH_VOL_ATR_MULT", "VOTE_ADJUST", "_TS_KEYS")
_NB_PINNED = _NB_PINNED + ("_fold13_plain_cached", "_fold13_candidates_cached", "_secret13_shaped_cached", 
    "_pin_snapshot", "_pin_restore", "_fold13_plain",
    "_fold13_candidates", "_embedded13_pairs", "_secret13_shaped",
    "_CONF13", "_CONF13_ALT", "_SMALL13", "_LEET13", "math",
    "unicodedata", "np", "pd", "NextBarDecision", "_ts_instant",
    "_snapshot_bar", "_snapshot_scalar", "_body_wick_exact",
    "_decide_next_bar_impl", "decide_next_bar", "decide_m5_pair",
    "_AFFIX_TOKENS", "_HONEST_KEYS", "_DIRECTION_CORES",
    "_LEVEL_CORES", "_VERDICT_CORES", "_fraction_pair",
    "_decimal_exact",
)


def _affix_core(key) -> str:
    if not isinstance(key, str):
        return ""
    folded = _fold13_plain(str.__str__(key))
    if folded in _HONEST_KEYS or folded.startswith(
            ("session_", "margin_", "currency_")):
        return folded

    def _core_of(form):
        tokens = []
        for tok in form.split("_"):
            core = tok.rstrip("0123456789")
            if len(core) >= 3:
                tok = core
            if tok and tok not in _AFFIX_TOKENS:
                tokens.append(tok)
        return "_".join(tokens)

    primary = _core_of(folded)
    known = (_DIRECTION_CORES | _LEVEL_CORES
             | _VERDICT_CORES | {
                 "confirmation_candle", "confirmed",
                 "extreme", "low", "high", "sweep",
                 "price", "level", "poc", "poc_price",
                 "point_of_control", "nodes",
                 "high_vol_nodes", "high_volume_nodes",
                 "volume_nodes", "close", "close_price"})
    if primary in known:
        return primary
    for cand in _fold13_candidates(str.__str__(key)):
        core = _core_of(cand)
        if core in known:
            return core
    return primary



# --- geo13b: confusable/encoded/invisible dress, JSON
# two-truths, descriptor flips, callback pin hardening ---
_CONF13 = {}
for _lat13, _chars13 in (
        ("a", "аαɑæӕⲁᐊա"),
        ("b", "вβɓʙⲃ"),
        ("c", "сϲⲥƈ"),
        ("d", "дδđðɖⲇᎠ"),
        ("e", "еεєэәɇəɛⲉեէᎬᐁ"),
        ("f", "ֆϥƒ"),
        ("g", "ɡɠγ"),
        ("h", "нһηհħɦʜⲏᎭ"),
        ("i", "іїɪɨıիⲓᎢᐃӏ"),
        ("j", "јϳʝ"),
        ("k", "кκƙĸկⲕʞ"),
        ("l", "łɫʟլⲗ"),
        ("m", "мմⲙɱᎷᕔ"),
        ("n", "նⲛŋɳ"),
        ("o", "оοօⲟøɔɵөӧᎣᐅո"),
        ("p", "рρպⲡ"),
        ("q", "գքϙ"),
        ("r", "гґяɹʀռրⲣᎡ"),
        ("s", "ѕսσςʃʂſⲥᏌ"),
        ("t", "тτտⲧʇ"),
        ("u", "υʊʉⲩᎤμ"),
        ("v", "νվʋᎥ"),
        ("w", "ωѡʍⲱᏔ"),
        ("x", "хχխⲭˣ"),
        ("y", "уўյʏɣ"),
        ("z", "ζʒʐ"),
):
    for _ch13 in _chars13:
        _CONF13[_ch13] = _lat13
        _CONF13[_ch13.lower()] = _lat13
_CONF13_ALT = {
    "μ": "m", "ν": "n", "η": "n", "π": "n", "σ": "o",
    "γ": "r", "υ": "y", "ո": "u", "ս": "u", "ա": "u",
    "в": "v", "у": "u", "ρ": "r", "τ": "r", "χ": "y",
}
_SMALL13 = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
})
_LEET13 = str.maketrans({"0": "o", "1": "i", "3": "e",
                         "4": "a", "5": "s", "7": "t",
                         "@": "a", "$": "s"})


def _fold13_plain(text):
    return _fold13_plain_cached(str.__str__(text)[:1024])


import functools as _functools13


@_functools13.lru_cache(maxsize=512)
def _fold13_plain_cached(text):
    """Folded underscore form (geo13b): tag characters
    decode to the ASCII they tag, confusable-script
    homoglyphs (Armenian/Cherokee/Canadian Aboriginal/
    IPA/Coptic/Greek/Cyrillic/accented) fold to the
    Latin they dress as, invisible bidi/VS/ZWSP/format
    dress drops, leet folds."""
    import unicodedata as _ud13

    raw = "".join(
        chr(ord(ch) - 0xE0000)
        if 0xE0001 <= ord(ch) <= 0xE007F else ch
        for ch in str.__str__(text)[:1024])
    folded = _ud13.normalize("NFKC", raw).lower()
    folded = folded.translate(_SMALL13)
    folded = "".join(_CONF13.get(ch, ch) for ch in folded)
    folded = _ud13.normalize("NFD", folded)
    folded = "".join(
        ch for ch in folded
        if _ud13.category(ch) not in ("Mn", "Me", "Cf"))
    folded = _ud13.normalize("NFC", folded)
    folded = folded.translate(_LEET13)
    out = "".join(ch if ch.isalnum() else "_" for ch in folded)
    return "_".join(part for part in out.split("_") if part)


def _embedded13_pairs(text):
    """(key, value) pairs from JSON text, duplicates kept
    (geo13b): duplicate-key JSON two-truths — the first
    truth never hides the second."""
    if not isinstance(text, str):
        return []
    raw = str.__str__(text).strip()[:4096]
    if not raw.startswith(("{", "[")):
        return []
    import json as _json13

    pairs = []

    def _hook(items):
        pairs.extend(items)
        return dict(items)

    try:
        _json13.loads(raw, object_pairs_hook=_hook)
    except Exception:  # noqa: BLE001 - not JSON evidence
        return []
    return pairs[:256]


def _fold13_candidates(text):
    if not isinstance(text, str):
        return set()
    return set(_fold13_candidates_cached(
        str.__str__(text)[:1024]))


@_functools13.lru_cache(maxsize=512)
def _fold13_candidates_cached(text):
    """Every folded reading of a dressed token (geo13b):
    plain, ambiguous-confusable alternatives, spaced
    letters, reversed, rot13/atbash, base64/base32/hex/
    quoted-printable decodings, and JSON pair texts.
    Callers bind only protective readings."""
    if not isinstance(text, str):
        return set()
    raw = str.__str__(text)[:1024]
    out = set()

    def _add(value):
        if isinstance(value, str) and value:
            folded = _fold13_plain(value)
            if folded:
                out.add(folded)

    _add(raw)
    lowered = raw.lower()
    alt_pos = [i for i, ch in enumerate(lowered)
               if ch in _CONF13_ALT][:6]
    for mask in range(1, 1 << len(alt_pos)):
        chars = list(lowered)
        for j, pos in enumerate(alt_pos):
            if mask & (1 << j):
                chars[pos] = _CONF13_ALT[lowered[pos]]
        _add("".join(chars))
    import re as _re13

    tokens = [t for t in _re13.split(r"[^A-Za-z0-9]+", raw)
              if t]
    if len(tokens) >= 3 and all(len(t) == 1 for t in tokens):
        _add("".join(tokens))
    _add(raw[::-1])
    if tokens:
        _add(" ".join(t[::-1] for t in tokens))
        _add(" ".join(tokens[::-1]))

    def _rot13(value):
        return "".join(
            chr((ord(ch) - base + 13) % 26 + base)
            if ch.isalpha() and ch.isascii() else ch
            for ch in value
            for base in (97 if ch.islower() else 65,))

    def _atbash(value):
        return "".join(
            chr(219 - ord(ch)) if "a" <= ch <= "z"
            else chr(155 - ord(ch)) if "A" <= ch <= "Z"
            else ch for ch in value)

    for _fn13 in (_rot13, _atbash):
        _add(_fn13(raw))
    if "=" in raw:
        try:
            import quopri as _qp13

            _add(_qp13.decodestring(
                raw.encode("utf-8", "ignore")).decode(
                    "utf-8", "ignore"))
        except Exception:  # noqa: BLE001,S110 - not QP dress
            pass
    def _decoded_layer13(value):
        out13 = []
        hex_raw = _re13.sub(r"[^0-9A-Fa-f]", "", value)
        if len(hex_raw) >= 6 and len(hex_raw) % 2 == 0 and \
                _re13.fullmatch(r"[0-9A-Fa-f\s:._-]+",
                                value.strip()):
            try:
                out13.append(bytes.fromhex(hex_raw).decode(
                    "utf-8"))
            except Exception:  # noqa: BLE001,S110 - not hex
                pass
        for token in _re13.findall(
                r"[A-Za-z0-9+/=_-]{4,}", value)[:8]:
            import base64 as _b6413

            stripped = token.rstrip("=")
            for _decoder13, _pad13 in (
                    (_b6413.b64decode, 4),
                    (_b6413.b32decode, 8)):
                try:
                    padded = stripped.upper() \
                        if _pad13 == 8 else stripped
                    padded += "=" * (-len(padded) % _pad13)
                    out13.append(_decoder13(
                        padded).decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
            try:
                out13.append(_b6413.urlsafe_b64decode(
                    stripped + "=" * (-len(stripped) % 4)
                ).decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        return out13

    # Layered encoding (geo10b): double-base64 dissent
    # decoded once to a second encoded statement nobody
    # judged and proceeded.  Decode bounded layers of a
    # single-token reading; callers bind only protective /
    # known readings, never permissive ones.
    decoded_texts = []
    _seen13 = set()
    _frontier13 = [raw]
    for _layer13 in range(3):
        _next13 = []
        for _item13 in _frontier13:
            for decoded in _decoded_layer13(_item13):
                if not decoded or decoded in _seen13 \
                        or len(decoded_texts) >= 64 \
                        or not all(
                            ch.isprintable() or ch.isspace()
                            for ch in decoded):
                    continue
                _seen13.add(decoded)
                decoded_texts.append(decoded)
                _token13 = decoded.strip()
                if " " not in _token13 and _re13.fullmatch(
                        r"[A-Za-z0-9+/=_:.-]{4,}", _token13):
                    _next13.append(decoded)
        _frontier13 = _next13
        if not _frontier13:
            break
    for decoded in decoded_texts:
        if decoded and all(ch.isprintable() or ch.isspace()
                           for ch in decoded):
            _add(decoded)
            _add(_rot13(decoded))
            _add(_atbash(decoded))
            _add(decoded[::-1])
    for key, value in _embedded13_pairs(raw):
        _add(key)
        if isinstance(value, (str, int, float, bool)):
            _add(str(value))
    return frozenset(out)


def _secret13_shaped(text):
    if not isinstance(text, str):
        return False
    return _secret13_shaped_cached(str.__str__(text)[:512])


@_functools13.lru_cache(maxsize=256)
def _secret13_shaped_cached(text):
    """Secret shape on normalized text (geo13b): invisible
    /confusable/leet dress and head/tail shapes
    (``hunter password``, ``my password hunter``,
    spaced IBAN) redact like the plain phrase; honest
    telemetry labels survive."""
    import re as _re13

    if not isinstance(text, str):
        return False
    raw = str.__str__(text)
    if _re13.fullmatch(
            r"(?i:\s*(session_(?:open|close|high|low|volume|"
            r"score|label|name|range)|margin_(?:free|used|"
            r"level|required)|currency_(?:usd|eur|gbp|jpy|"
            r"code|pair)|pin_bar\w*|token_count|"
            r"fencing_token|sweep_index|planned_targets|"
            r"stop_loss|<redacted>)\s*([:=]\s*[\w.+-]+)?\s*)",
            raw):
        return False
    import unicodedata as _ud13

    raw = _re13.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16)), raw)
    raw = _re13.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), raw)
    norm = "".join(
        chr(ord(ch) - 0xE0000)
        if 0xE0001 <= ord(ch) <= 0xE007F else ch
        for ch in raw[:512])
    norm = _ud13.normalize("NFKC", norm).lower()
    norm = "".join(_CONF13.get(ch, ch) for ch in norm)
    norm = _ud13.normalize("NFD", norm)
    norm = "".join(
        ch for ch in norm
        if _ud13.category(ch) not in ("Mn", "Me", "Cf"))
    norm = norm.translate(_LEET13)
    return bool(_re13.search(
        r"(sk-[a-z0-9]|ghp_[a-z0-9]|github_pat_|"
        r"akia[0-9a-z]{12}|xox[baprs]-|aiza[a-z0-9_-]{10}|"
        r"-----begin|\b\d{6,}:[a-z0-9_-]{20,}\b|"
        r"\b(basic|bearer)\s*[a-z0-9+/=_-]{8,}|"
        r"[\w-]*(password|passwd|pwd|token|secret|"
        r"api[_-]?key|private[_-]?key|session|cookie|"
        r"credential|authorization|passphrase|passcode|"
        r"otp|pin|mnemonic|ssh[_-]?key|login[_-]?code|"
        r"recovery[_-]?code|jwt)[\w-]*\s*[:=]|"
        r"\b(password|passwd|pwd|token|secret|api[_-]?key|"
        r"private[_-]?key|session|cookie|credential|"
        r"passphrase|passcode|seed\s+phrase|mnemonic)"
        r"\s+(is\s+)?\S+|"
        r"\S+\s+(is\s+(my\s+)?)?(password|passwd|passcode|"
        r"secret|token)\b|"
        r"\b(recovery|seed|secret|pass)\s*phrase\b\s*"
        r"(is\s+)?\S+|"
        r"\b(passcode|otp|cvv|cvc|iban|pin)\b\s*"
        r"(code\s+)?(is\s+|[:=]\s*)?\S+|"
        r"\b(private|api|secret|access)\s*key\s+(is\s+)?\S+|"
        r"\b[a-z]{2}\d{2}(?:\s?[a-z0-9]{4}){3,7}"
        r"(?:\s?[a-z0-9]{1,3})?\b)", norm))


def _pin_snapshot(names):
    """Module globals pinned at judgement entry (geo13b):
    a callback rebinding helpers/constants/vocabularies,
    helper __defaults__/__kwdefaults__/__code__, or class
    methods/defaults mid-judgement re-judges nothing;
    the snapshot restores all of it."""
    snap = {}
    for name in names:
        if name in globals():
            value = globals()[name]
            if isinstance(value, dict):
                copied = {
                    k: dict(v) if isinstance(v, dict)
                    else list(v) if isinstance(v, list)
                    else set(v) if isinstance(v, set) else v
                    for k, v in value.items()}
            elif isinstance(value, list):
                copied = [
                    dict(v) if isinstance(v, dict) else v
                    for v in value]
            elif isinstance(value, set):
                copied = set(value)
            else:
                copied = None
            extra = None
            try:
                if isinstance(value, type):
                    extra = ("class", dict(vars(value)), {
                        k: (getattr(v, "__defaults__", None),
                            dict(v.__kwdefaults__)
                            if getattr(v, "__kwdefaults__", None)
                            else None,
                            dict(getattr(v, "__dict__", {})))
                        for k, v in vars(value).items()
                        if callable(v)})
                elif callable(value):
                    extra = ("func",
                             getattr(value, "__defaults__", None),
                             dict(value.__kwdefaults__)
                             if getattr(value, "__kwdefaults__",
                                        None) else None,
                             dict(getattr(value, "__dict__", {})),
                             getattr(value, "__code__", None))
            except Exception:  # noqa: BLE001 - unpinnable dress
                extra = None
            snap[name] = (value, copied, extra)
    return snap


def _pin_restore(snap) -> None:

    for name, entry in snap.items():
        value, copied = entry[0], entry[1]
        extra = entry[2] if len(entry) > 2 else None
        if copied is not None:
            try:
                if isinstance(value, dict):
                    value.clear()
                    value.update({
                        k: dict(v) if isinstance(v, dict)
                        else list(v) if isinstance(v, list)
                        else set(v) if isinstance(v, set)
                        else v for k, v in copied.items()})
                elif isinstance(value, list):
                    value[:] = [
                        dict(v) if isinstance(v, dict) else v
                        for v in copied]
                else:
                    value.clear()
                    value.update(copied)
            except Exception:  # noqa: BLE001,S110 - rebind below
                pass
        if extra is not None:
            try:
                if extra[0] == "func":
                    _d, _kw, _attrs, _code = extra[1:]
                    if _code is not None:
                        value.__code__ = _code
                    value.__defaults__ = _d
                    value.__kwdefaults__ = _kw
                    value.__dict__.clear()
                    value.__dict__.update(_attrs)
                else:
                    _saved, _methods = extra[1], extra[2]
                    for _k in list(vars(value)):
                        if _k not in _saved:
                            try:
                                delattr(value, _k)
                            except Exception:  # noqa: BLE001,S110
                                pass
                    for _k, _v in _saved.items():
                        if vars(value).get(_k) is not _v:
                            try:
                                setattr(value, _k, _v)
                            except Exception:  # noqa: BLE001,S110
                                pass
                    for _k, (_d, _kw, _attrs) in \
                            _methods.items():
                        _fn = _saved.get(_k)
                        try:
                            _fn.__defaults__ = _d
                            _fn.__kwdefaults__ = _kw
                            _fn.__dict__.clear()
                            _fn.__dict__.update(_attrs)
                        except Exception:  # noqa: BLE001,S110
                            pass
            except Exception:  # noqa: BLE001,S110 - rebind below
                pass
        globals()[name] = value


def _phrase13_tokens(form):
    tokens = []
    for tok in form.split("_"):
        if not tok:
            continue
        tok = tok.rstrip("s") if len(tok) > 3 \
            and not tok.endswith("ss") else tok
        tokens.append({
            "waiting": "wait", "holding": "hold",
            "chasing": "chase", "chased": "chase",
            "needs": "need", "needed": "need",
            "don": "do"}.get(tok, tok))
    return [t for t in tokens if t != "t"]


def _phrase13_form_dissent(form) -> bool:
    tokens = _phrase13_tokens(form)
    ts = set(tokens)
    if form in ("chasingthemove", "entrytoofar",
                "toolatetoenter", "noconfirmation",
                "missingconfirmation", "waitingforretest",
                "standaside"):
        return True
    if any(tok in ("missed", "late", "stale", "invalid",
                   "gone") and any(
                prev in ("not", "no", "never")
                for prev in tokens[max(0, i - 2):i])
            for i, tok in enumerate(tokens)) and not (
            ts & {"chase", "enter", "confirmation",
                  "confirm", "confirmed", "candle"}):
        return False
    if ts & {"not", "no", "never"} and ts & {
            "missed", "late", "stale", "invalid", "gone"} \
            and not (ts & {"chase", "enter", "confirmation",
                           "confirm", "confirmed", "candle"}):
        return False
    if ts & {"missed", "mitigated", "stale", "invalid",
             "complex", "wait", "hold", "awaiting", "pending",
             "expired", "dead", "cancelled", "canceled",
             "filled", "runaway", "gone", "unconfirmed",
             "chase", "skip"}:
        return True
    if {"too", "late"} <= ts or {"too", "far"} <= ts:
        return True
    if "far" in ts and ts & {"entry", "enter", "price",
                             "move"}:
        return True
    if "left" in ts and ts & {"without", "behind", "us"}:
        return True
    if "already" in ts and ts & {"ran", "run", "running",
                                 "moved", "gone", "left"}:
        return True
    if ts & {"do", "never", "not", "no"} and ts & {
            "enter", "entry", "confirmation", "confirm",
            "confirmed", "candle", "trigger", "signal"}:
        return True
    if ts & {"missing", "lacking", "without"} and ts & {
            "confirmation", "confirm", "confirmed",
            "candle", "trigger", "signal"}:
        return True
    if ts & {"wait", "await", "hold", "need"} and ts & {
            "retest", "pullback", "confirmation", "candle",
            "confirm", "structure", "fvg", "retracement"}:
        return True
    if "retest" in ts and ts & {"need", "pending", "yet",
                                "no", "not"}:
        return True
    return {"stand", "aside"} <= ts or {"sit", "out"} <= ts \
        or {"stay", "out"} <= ts or {"no", "trade"} <= ts


def _phrase_dissent(raw) -> bool:
    """Protective phrase dissent (geo13b): confusable/
    invisible/encoded readings bind like the plain
    phrase; honest negations proceed."""
    if not isinstance(raw, str):
        return False
    return any(_phrase13_form_dissent(cand)
               for cand in _fold13_candidates(
                   str.__str__(raw)))


def _embedded13_dissent(text, direction) -> bool:
    """Duplicate-key JSON two-truths (geo13b)."""
    words = {"long": 1, "buy": 1, "bullish": 1, "bull": 1,
             "short": -1, "sell": -1, "bearish": -1,
             "bear": -1}
    for key, value in _embedded13_pairs(text):
        core = _affix_core(key)
        if core in _DIRECTION_CORES:
            word = _exact_int(value)
            if word is None and isinstance(value, str):
                word = words.get(_fold13_plain(value))
                if word is None and any(
                        words.get(cand) == -direction
                        for cand in _fold13_candidates(value)):
                    return True
            num = _strict_num(value)
            if value is not None and not (
                    num is not None and num == 0.0) and \
                    word != direction:
                return True
        if core in _VERDICT_CORES and \
                _phrase_dissent(value):
            return True
        if core in ("confirmation_candle", "confirmed") \
                and value is False:
            return True
    return False


def _price(value) -> float | None:
    out = _strict_num(value)
    return out if out is not None and 1e-4 <= out <= 1e7 else None


def _cap_ceiling(value, canonical: float) -> float:
    """Measured cap as a ceiling, re-judged at use (geo5b)."""
    out = _strict_num(value)
    return out if out is not None and 0.0 < out <= canonical \
        else canonical


def _cap_floor(value, canonical: float, hi: float) -> float:
    """Measured threshold as a floor, re-judged at use."""
    out = _strict_num(value)
    return out if out is not None and canonical <= out <= hi \
        else canonical


def _cap_ceiling_exact(value, canonical: float) -> Fraction:
    """Ceiling cap judged exact (geo9b): dress a hair under
    the canonical bound rounded onto it in float."""
    exact = _exact_frac(value)
    canon = Fraction(str(canonical))
    if exact is None or exact <= 0:
        return canon
    return min(exact, canon)


def _cap_floor_exact(value, canonical: float,
                     hi: float) -> Fraction:
    """Floor threshold judged exact (geo9b)."""
    exact = _exact_frac(value)
    canon = Fraction(str(canonical))
    if exact is None or not canon <= exact <= Fraction(
            str(hi)):
        return canon
    return exact


@dataclass
class NextBarDecision:
    """Result of the decisive next-bar test."""

    decision: str = "wait"  # institutional | retail | wait | invalidate
    reason: str = ""
    score_new: float | None = None
    evidence: list = field(default_factory=list)
    log: str = ""


def _body_wick(bar: dict) -> float:
    vals = [_strict_num(bar.get(k))
            for k in ("open", "high", "low", "close")]
    if any(v is None for v in vals):
        return 0.0
    o, h, l, c = vals
    body = abs(c - o)
    wick = (h - max(o, c)) + (min(o, c) - l)
    return body / wick if wick > 0 else float("inf")


def _body_wick_exact(raw_bar: dict):
    """Exact body/wick from the bar's stored dress (geo9b):
    at gold scale float wick arithmetic rounded a hair-
    under-1.2 bar onto the confirm floor.  None = no dress
    to judge (float verdict stands) or corrupt."""
    vals = {k: _exact_frac(raw_bar.get(k))
            for k in ("open", "high", "low", "close")}
    if any(v is None for v in vals.values()):
        return None
    o, h, lo, c = (vals["open"], vals["high"], vals["low"],
                   vals["close"])
    body = abs(c - o)
    wick = (h - max(o, c)) + (min(o, c) - lo)
    if wick <= 0:
        return None
    return body / wick


def _is_doji(bar: dict, atr: float) -> bool:
    bw = _body_wick(bar)
    hi, lo = _strict_num(bar.get("high")), \
        _strict_num(bar.get("low"))
    rng = (hi - lo) / atr if atr > 0 and hi is not None \
        and lo is not None else 0.0
    return bw < _cap_ceiling(DOJI_BODY_WICK_MAX, 0.5) \
        and rng < _cap_ceiling(DOJI_RANGE_ATR, 0.25)


def is_high_vol(atr: float, atr_avg: float, *,
                session_killzone: str | None = None,
                news: bool = False) -> bool:
    """High-volatility gate for the fast path: ATR > 1.5x its
    own average, or the NY open killzone, or a news session."""
    # Exact stored vocabulary (geo6b): news="false" read
    # truthy and a stored-junk session claiming
    # "ny_killzone" via __eq__ both forced the fast path;
    # respelled killzone text is not the killzone.
    # Numpy-bool dress (geo8b): news=np.True_ is news.
    if news is True or (isinstance(news, np.bool_)
                        and bool(np.bool_.__bool__(news))):
        return True
    # Exact killzone only (geo6 pin, kept geo9b): a
    # respelled killzone is not the killzone.
    if isinstance(session_killzone, str) \
            and str.__str__(session_killzone) == "ny_killzone":
        return True
    atr_v, avg_v = _strict_num(atr), _strict_num(atr_avg)
    atr_e, avg_e = _exact_frac(atr), _exact_frac(atr_avg)
    if atr_e is not None and avg_e is not None and avg_e > 0:
        # Exact boundary (geo9b): dress a hair over 1.5x
        # rounded onto it in float and skipped the fast
        # path; ==1.5x honest stays False.
        return atr_e > _cap_floor_exact(
            HIGH_VOL_ATR_MULT, 1.5, 10.0) * avg_e
    return atr_v is not None and avg_v is not None \
        and avg_v > 0 and atr_v > _cap_floor(
            HIGH_VOL_ATR_MULT, 1.5, 10.0) * avg_v


def _decide_next_bar_impl(attempt: dict, next_bar: dict, *, edge: float,
                    breakout_dir: int, atr: float,
                    zone_low: float | None = None,
                    zone_high: float | None = None,
                    swing_level: float | None = None,
                    fvg: dict | None = None,
                    waits_used: int = 0) -> NextBarDecision:
    """Decisive test from ONE next bar (hierarchical, no vote).

    ``attempt``: {"score": float} (the ambiguous footprint
    score, 40-69).  ``next_bar``: {"open","high","low","close",
    optional "volume_ratio" (vs the 20-bar mean)}.
    ``breakout_dir``: +1 up / -1 down.  ``waits_used``: how
    many extra bars have already been spent waiting (0 = this
    is the first next bar).  After 1 wait, a second
    indecisive / mixed bar INVALIDATES — max 2 bars total,
    never a 3rd.
    """
    _restore13 = _pin_restore
    _pin = _pin_snapshot(_NB_PINNED)
    out = NextBarDecision()
    # Degenerate inputs invalidate named (geo5b): inf/NaN ATR
    # read dist 0 and waited/institutionalised past a runaway,
    # corrupt FVG top bypassed the missed check entirely,
    # string shapes crashed, negative waits re-armed forever.
    # Snapshot read-once (geo6b): attempt/bar/FVG judged on
    # stored items; every scalar judged on its stored value.
    attempt_s = _stored_dict(attempt)
    bar_s = _stored_dict(next_bar)
    fvg_s = _stored_dict(fvg)
    score = _strict_num(attempt_s.get("score", 55.0)) \
        if attempt_s is not None else None
    # Protective dissent riding the attempt (geo10b): a
    # restored attempt already judged missed / mitigated /
    # stale / invalid / complex / waiting never
    # institutionalises over its own verdict, however the
    # verdict is spelled.
    # Synonym/nested dissent (geo11b): side=/bias= opposite
    # direction, nested/state verdicts, an unconfirmed
    # confirmation candle, and foreign entry/trigger/retest
    # or chase-distance evidence were ignored.
    def _dissent_out():
        out.decision, out.reason = \
            "invalidate", "attempt_dissent"
        out.log = ("attempt already judged protective — "
                   "invalidate, no chase")
        return out

    _dir0 = _exact_int(breakout_dir)
    _words = {"long": 1, "buy": 1, "bullish": 1, "bull": 1,
              "short": -1, "sell": -1, "bearish": -1,
              "bear": -1}
    def _side_dissents(snap):
        if not isinstance(snap, dict) or _dir0 not in (1, -1):
            return False
        for k in list(snap):
            if _embedded13_dissent(k, _dir0):
                return True
            if _affix_core(k) not in _DIRECTION_CORES:
                continue
            v = snap.get(k)
            if v is None:
                continue
            if isinstance(v, str) and \
                    _embedded13_dissent(v, _dir0):
                return True
            w = _exact_int(v)
            if w is None and isinstance(v, str):
                w = _words.get(_fold13_plain(v))
                if w is None and any(
                        _words.get(cand) == -_dir0
                        for cand in _fold13_candidates(v)):
                    return True
            n = _strict_num(v)
            if n is not None and n == 0.0:
                continue
            if w != _dir0:
                return True
        return False

    if attempt_s is not None:
        if _dir0 in (1, -1) and any(
                _embedded13_dissent(_k, _dir0)
                for _k in attempt_s):
            return _dissent_out()
        if _side_dissents(attempt_s) or _side_dissents(bar_s):
            return _dissent_out()
        if any(v is False for k, v in attempt_s.items()
               if _affix_core(k) in (
                   "confirmation_candle", "confirmed")):
            return _dissent_out()
        _edge0, _atr0 = _price(edge), _strict_num(atr)
        for _k, _v in attempt_s.items():
            if _affix_core(_k) in _LEVEL_CORES:
                _lv = _price(_v)
                # A bare chase/entry twin may carry a small
                # distance or a dissenting side, not a level:
                # anything not a same-scale level dissents.
                if _lv is None or _edge0 is None or not \
                        _edge0 * 0.5 <= _lv <= _edge0 * 2.0:
                    return _dissent_out()
            if _affix_core(_k) == "chase_distance":
                _cd = _strict_num(_v)
                if _cd is None or _atr0 is None or _cd > _atr0:
                    return _dissent_out()
        def _verdict_texts(v, depth=0):
            if depth > 4:
                return []
            if isinstance(v, str):
                return [str.__str__(v)]
            if isinstance(v, dict):
                snap = _stored_dict(v) or {}
                out_t = []
                for kk, vv in snap.items():
                    if _affix_core(kk) in _VERDICT_CORES:
                        out_t += _verdict_texts(vv, depth + 1)
                    elif isinstance(vv, str):
                        out_t.append(kk)
                        out_t += _verdict_texts(vv, depth + 1)
                return out_t
            if isinstance(v, (list, tuple, set, frozenset)):
                out_t = []
                for item in v:
                    out_t += _verdict_texts(item, depth + 1)
                return out_t
            if v is not None and not isinstance(
                    v, (bool, int, float, bytes)):
                out_t = []
                for _walk13 in range(2):
                    try:
                        iterator = iter(v)
                    except Exception:  # noqa: BLE001
                        return ["invalid"]
                    for _ in range(101):
                        try:
                            item = next(iterator)
                        except StopIteration:
                            break
                        except Exception:  # noqa: BLE001
                            out_t.append("invalid")
                            break
                        _restore13(_pin)
                        out_t += _verdict_texts(
                            item, depth + 1)
                return out_t
            return []

        for _key, _val in attempt_s.items():
            if _affix_core(_key) not in _VERDICT_CORES:
                continue
            for _raw in _verdict_texts(_val):
                _restore13(_pin)
                if _phrase_dissent(_raw) or (
                        _dir0 in (1, -1) and
                        _embedded13_dissent(_raw, _dir0)):
                    return _dissent_out()
    # Bar close spelled two ways dissenting (geo11b).
    if bar_s is not None:
        _close0 = _price(bar_s.get("close"))
        for _k in ("close_price", "c"):
            if _k in bar_s:
                _cv = _price(bar_s.get(_k))
                if _cv is None or _close0 is None \
                        or _cv != _close0:
                    return _dissent_out()
    bar = {}
    if bar_s is not None:
        bar = {k: _price(bar_s.get(k))
               for k in ("open", "high", "low", "close")}
    vol_raw = bar_s.get("volume_ratio") \
        if bar_s is not None else None
    vol_ratio = _strict_num(vol_raw) \
        if vol_raw is not None else None
    vol_e = _exact_frac(vol_raw) if vol_raw is not None else None
    edge_e = _exact_frac(edge)
    edge_v, atr_v = _price(edge), _strict_num(atr)
    dir_v = _exact_int(breakout_dir)
    dir_ok = dir_v in (1, -1)
    waits_v = _exact_int(waits_used)
    waits_ok = waits_v is not None and waits_v >= 0
    zone_low_v, zone_high_v = _price(zone_low), _price(zone_high)
    zone_ok = (zone_low is None and zone_high is None) or (
        zone_low_v is not None and zone_high_v is not None
        and zone_low_v <= zone_high_v)
    fvg_top = _price(fvg_s.get("top")) \
        if fvg_s is not None else None
    fvg_bottom = _price(fvg_s.get("bottom")) \
        if fvg_s is not None else None
    fvg_ok = fvg is None or (fvg_top is not None
                             and fvg_bottom is not None
                             and fvg_bottom <= fvg_top)
    swing_ok = swing_level is None or _price(swing_level) is not None
    _zone_low_e = _exact_frac(zone_low)
    _zone_high_e = _exact_frac(zone_high)
    # Foreign-scale references (geo9b): an edge a factor-100
    # off the bar's price scale read every close as beyond
    # it and minted institutional.  Edge/zone/FVG/swing must
    # sit on the bar's own scale.
    _close_v = bar.get("close")
    def _same_scale(v):
        return v is None or (_close_v is not None
                             and _close_v * 0.5 <= v
                             <= _close_v * 2.0)
    scale_ok = _same_scale(edge_v) and _same_scale(zone_low_v) \
        and _same_scale(zone_high_v) and _same_scale(fvg_top) \
        and _same_scale(fvg_bottom) \
        and _same_scale(_price(swing_level)
                        if swing_level is not None else None)
    if score is None or not 0.0 <= score <= 100.0 \
            or any(v is None for v in bar.values()) \
            or len(bar) < 4 \
            or bar["high"] < max(bar["open"], bar["close"]) \
            or bar["low"] > min(bar["open"], bar["close"]) \
            or (vol_raw is not None
                and (vol_ratio is None or vol_ratio < 0)) \
            or edge_v is None or atr_v is None \
            or not edge_v * 1e-5 < atr_v <= edge_v * 0.5 \
            or not dir_ok or not waits_ok or not zone_ok \
            or not fvg_ok or not swing_ok or not scale_ok:
        out.decision, out.reason = "invalidate", \
            "chase_unmeasurable"
        out.log = ("next-bar test unmeasurable: degenerate "
                   "ATR / edge / FVG / direction — invalidate, "
                   "no chase")
        return out
    close_e = _exact_frac(bar_s.get("close")) \
        if bar_s is not None else None
    atr_e = _exact_frac(atr)
    fvg_top_e = _exact_frac(fvg_s.get("top")) \
        if fvg_s is not None else None
    fvg_bottom_e = _exact_frac(fvg_s.get("bottom")) \
        if fvg_s is not None else None
    breakout_dir, edge, atr = dir_v, edge_v, atr_v
    waits_used = waits_v
    if zone_low is not None:
        zone_low, zone_high = zone_low_v, zone_high_v
    if swing_level is not None:
        swing_level = _price(swing_level)
    if fvg is not None:
        fvg = {"top": fvg_top, "bottom": fvg_bottom}
    next_bar = bar
    close = bar["close"]
    bw = _body_wick(next_bar)

    # Missed move FIRST (geo5b): a doji-shaped runaway bar
    # used to wait instead of invalidating.  Distance is past
    # the NEAR FVG edge (top long / bottom short) — measuring
    # shorts from the top inflated it by the FVG width.
    if fvg is not None:
        near_edge = fvg["top"] if breakout_dir > 0 \
            else fvg["bottom"]
        dist_fvg = (close - near_edge) * breakout_dir / atr
        near_e = fvg_top_e if breakout_dir > 0 else fvg_bottom_e
        missed_e = (
            close_e is not None and near_e is not None
            and atr_e is not None and atr_e > 0
            and (close_e - near_e) * breakout_dir
            > _cap_ceiling_exact(MISSED_FVG_ATR, 1.0) * atr_e)
        if missed_e or (close_e is None
                        and dist_fvg > _cap_ceiling(
                            MISSED_FVG_ATR, 1.0)):
            out.decision, out.reason = "invalidate", "missed"
            out.log = ("missed, price ran >1 ATR from FVG, no "
                       "chase — back to STATE 1")
            return out

    if _is_doji(next_bar, atr):
        if waits_used >= 1:
            out.decision, out.reason = "invalidate", \
                "indecisive_twice"
            out.log = ("ambiguous, 2 bars indecisive, "
                       "invalidated, next setup — back to "
                       "STATE 1")
        else:
            out.decision, out.reason = "wait", "doji_indecisive"
            out.log = ("next bar doji / indecisive, waiting one "
                       "more bar (max 2 total)")
        return out

    # Decisive condition 1: close back INSIDE the zone band ->
    # RETAIL.  The close decides; reclaim evidence is logged,
    # never counted.
    if zone_low is not None and zone_high is not None:
        band_lo = zone_low - 0.25 * atr
        band_hi = zone_high + 0.25 * atr
        inside_band = band_lo <= close <= band_hi
        _zl_e, _zh_e = _zone_low_e, _zone_high_e
        if close_e is not None and atr_e is not None \
                and _zl_e is not None and _zh_e is not None:
            # Exact band (geo9b): dress close a hair outside
            # the band rounded inside it into retail.
            _quarter = Fraction(1, 4) * atr_e
            inside_band = _zl_e - _quarter <= close_e \
                <= _zh_e + _quarter
        inside_opposite = inside_band and \
            (edge - close) * breakout_dir > 0
    else:
        inside_opposite = (edge - close) * breakout_dir > 0
    if inside_opposite:
        wick_beyond = (float(next_bar["high"]) - edge) \
            * breakout_dir if breakout_dir > 0 else \
            (edge - float(next_bar["low"])) * breakout_dir
        if inside_opposite and wick_beyond > 0 and bw < 1.0:
            out.evidence.append("wick_reclaim")
        if swing_level is not None and \
                (close - swing_level) * breakout_dir < 0:
            out.evidence.append("reclaim_bos")
        if vol_ratio is not None and vol_ratio < _cap_ceiling(
                RETAIL_VOLUME_MAX, 0.8):
            out.evidence.append("volume_fade")
        if fvg is not None and float(fvg["bottom"]) <= close \
                <= float(fvg["top"]):
            out.evidence.append("fvg_mitigated")
        out.decision = "retail"
        out.reason = "close_back_inside"
        out.score_new = max(0.0, score - _cap_ceiling(
            VOTE_ADJUST, 23.0))
        ev = (", " + ", ".join(out.evidence)) if out.evidence \
            else ""
        out.log = (f"ambiguous -> retail, next bar close back "
                   f"inside{ev}, score {score:.0f} -> "
                   f"{out.score_new:.0f}, sweep arms")
        return out

    # Decisive condition 2: close BEYOND the edge.  The
    # hierarchical confirms must ALL hold for INSTITUTIONAL;
    # any confirm failing makes it MIXED (wait one more bar).
    beyond = (close - edge) * breakout_dir / atr
    # Exact decisive boundary (geo8b): dress close a hair
    # under edge+0.25ATR rounded onto it into institutional.
    if close_e is not None and edge_e is not None \
            and atr_e is not None and atr_e > 0:
        close_beyond = (close_e - edge_e) * breakout_dir \
            >= _cap_floor_exact(
                NEXT_CLOSE_BEYOND_ATR, 0.25, 2.0) * atr_e
    else:
        close_beyond = beyond >= _cap_floor(
            NEXT_CLOSE_BEYOND_ATR, 0.25, 2.0)
    if close_beyond:
        _bw_e = _body_wick_exact(bar_s) \
            if bar_s is not None else None
        body_ok = ((_bw_e >= _cap_floor_exact(
                        NEXT_BODY_WICK_MIN, 1.2, 10.0)
                    if _bw_e is not None
                    else bw >= _cap_floor(
                        NEXT_BODY_WICK_MIN, 1.2, 10.0))
                   and (close - float(next_bar["open"]))
                   * breakout_dir > 0)
        bos_ok = swing_level is None or \
            (close - swing_level) * breakout_dir > 0
        # Exact volume floor (geo8b): dress a hair under
        # 1.2 rounded onto the confirm floor in float.
        vol_ok = vol_ratio is None or (
            vol_e >= _cap_floor_exact(
                NEXT_VOLUME_MIN, 1.2, 10.0)
            if vol_e is not None else vol_ratio >= _cap_floor(
                NEXT_VOLUME_MIN, 1.2, 10.0))
        fvg_ok = True
        fvg_mitigated = False
        if fvg is not None and float(fvg["bottom"]) <= close \
                <= float(fvg["top"]):
            fvg_ok = False
            fvg_mitigated = True
        if fvg_mitigated:
            # The entry level is gone during the wait ->
            # invalidate immediately, never wait on a dead FVG.
            out.decision, out.reason = "invalidate", \
                "fvg_mitigated_in_wait"
            out.log = ("FVG mitigated during wait, invalidate "
                       "— back to STATE 1")
            return out
        if body_ok:
            out.evidence.append("body_dominated")
        if bos_ok:
            out.evidence.append("bos_hold")
        if vol_ok and vol_ratio is not None:
            out.evidence.append("volume")
        if fvg_ok:
            out.evidence.append("fvg_unmitigated")
        if body_ok and bos_ok and vol_ok and fvg_ok:
            out.decision = "institutional"
            out.reason = "close_beyond_plus_confirms"
            out.score_new = min(100.0, score + _cap_ceiling(
                VOTE_ADJUST, 23.0))
            out.log = (f"ambiguous -> institutional, next bar "
                       f"close beyond + body + volume + BOS, "
                       f"score {score:.0f} -> {out.score_new:.0f}")
            return out
        # Mixed: close beyond, but a confirm failed — wait one
        # more bar, then invalidate if still mixed.
        if waits_used >= 1:
            out.decision, out.reason = "invalidate", "mixed_twice"
            out.log = ("ambiguous, 2 bars mixed, invalidated, "
                       "next setup — back to STATE 1")
        else:
            out.decision, out.reason = "wait", "mixed"
            out.log = ("next bar mixed (close beyond, confirm "
                       "failed), waiting one more bar (max 2 "
                       "total)")
        return out

    # Neither decisive condition: close between the edge and
    # edge + 0.25 ATR, or back inside without crossing — wait
    # one more bar, then invalidate.
    if waits_used >= 1:
        out.decision, out.reason = "invalidate", "still_ambiguous"
        out.log = ("ambiguous, 2 bars still undecided, "
                   "invalidated, next setup — back to STATE 1")
    else:
        out.decision, out.reason = "wait", "undecided"
        out.log = "next bar undecided, waiting one more bar " \
            "(max 2 total)"
    return out


def decide_next_bar(attempt: dict, next_bar: dict, *, edge: float,
                    breakout_dir: int, atr: float,
                    zone_low: float | None = None,
                    zone_high: float | None = None,
                    swing_level: float | None = None,
                    fvg: dict | None = None,
                    waits_used: int = 0) -> NextBarDecision:
    """Public decisive test: globals pinned (geo12b)
    against callback rebinding mid-judgement."""
    _restore13 = _pin_restore
    pin = _pin_snapshot(_NB_PINNED)
    try:
        return _decide_next_bar_impl(
            attempt, next_bar, edge=edge,
            breakout_dir=breakout_dir, atr=atr,
            zone_low=zone_low, zone_high=zone_high,
            swing_level=swing_level, fvg=fvg,
            waits_used=waits_used)
    finally:
        _restore13(pin)


_TS_KEYS = ("ts", "time", "timestamp", "bar_time",
            "open_time", "close_time", "datetime", "date",
            "ts_ms", "epoch", "bar_ts", "bar_index",
            "bar_pos", "index", "pos")


_TS_CORRUPT13 = object()


def _ts_instant(key, value):
    """Bar instant as an exact epoch Fraction (geo13b):
    the same instant in int/float/ISO-offset dress is one
    bar; an evil tzinfo (flipping offset, callback in
    utcoffset) is a corrupt stamp, never a distinct bar.
    None = unparseable stamp (identity/eq still judged)."""
    if isinstance(value, str):
        text = str.__str__(value).strip()
        try:
            from datetime import datetime, timezone

            parsed = datetime.fromisoformat(
                text.replace("Z", "+00:00")
                if text.endswith("Z") else text)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return Fraction(parsed.timestamp()).limit_denominator(
                10 ** 6)
        except Exception:  # noqa: BLE001 - unparseable stamp
            return None
    exact = _exact_frac(value)
    if exact is None:
        try:
            from datetime import datetime, timezone

            if isinstance(value, datetime):
                tz = value.tzinfo
                if tz is not None and type(tz).__module__ \
                        not in ("datetime", "zoneinfo", "pytz",
                                "dateutil.tz.tz",
                                "pandas._libs.tslibs.timezones"):
                    return _TS_CORRUPT13
                parsed = value
                if parsed.tzinfo is None:
                    parsed = parsed.replace(
                        tzinfo=timezone.utc)
                return Fraction(
                    parsed.timestamp()).limit_denominator(
                    10 ** 6)
        except Exception:  # noqa: BLE001 - unparseable stamp
            return _TS_CORRUPT13
        return None
    return exact / 1000 if key == "ts_ms" else exact


def _snapshot_scalar(value):
    exact = _exact_frac(value)
    return exact if exact is not None else _strict_num(value)


def _snapshot_bar(bar_s):
    if bar_s is None:
        return {}
    out = {}
    for key in ("open", "high", "low", "close",
                "volume_ratio", "side", "bias",
                "close_price", "c"):
        if key in bar_s:
            snap = _snapshot_scalar(bar_s[key])
            out[key] = snap if snap is not None else bar_s[key]
    return out


def decide_m5_pair(attempt: dict, m5_bar1: dict, m5_bar2: dict,
                   **kwargs) -> NextBarDecision:
    """High-volatility fast path: 2 M5 bars decide (max 10
    min).  Both must agree on the same decisive outcome.  If
    they disagree, the test waits — the caller maps that to
    INVALIDATE in the fast path (max 2 M5 bars, never a 3rd
    M5 bar and never an M15 wait)."""
    # One bar counted twice (geo9b): the same bar object
    # aliased into both slots, or two bars carrying the
    # same timestamp, is ONE bar — it cannot agree with
    # itself into a decisive pair.
    _restore13 = _pin_restore
    _pin13 = _pin_snapshot(_NB_PINNED)
    try:
        return _decide_m5_pair13(
            attempt, m5_bar1, m5_bar2, kwargs)
    finally:
        _restore13(_pin13)


def _decide_m5_pair13(attempt, m5_bar1, m5_bar2, kwargs):
    _restore13 = _pin_restore
    _pin13 = _pin_snapshot(_NB_PINNED)
    if m5_bar1 is m5_bar2:
        return NextBarDecision(
            decision="wait", reason="m5_duplicate_bar",
            log="M5 pair is one aliased bar counted twice, "
                "no decisive outcome")
    _b1_s, _b2_s = _stored_dict(m5_bar1), _stored_dict(m5_bar2)
    # Snapshot EVERYTHING judged BEFORE any timestamp
    # comparison runs (geo10b): a stamp __eq__ callback
    # mutating the second bar's close / the edge / ATR
    # Fractions minted agreement on the mutated claim.
    _attempt_s = _stored_dict(attempt) or {}
    attempt = dict(_attempt_s)
    if "score" in attempt:
        attempt["score"] = _snapshot_scalar(attempt["score"])
    m5_bar1 = _snapshot_bar(_b1_s)
    m5_bar2 = _snapshot_bar(_b2_s)
    kwargs = dict(kwargs)
    for _key in ("edge", "atr", "zone_low", "zone_high",
                 "swing_level"):
        if kwargs.get(_key) is not None:
            kwargs[_key] = _snapshot_scalar(kwargs[_key])
    if isinstance(kwargs.get("fvg"), dict):
        _fvg_s = _stored_dict(kwargs["fvg"]) or {}
        kwargs = dict(kwargs, fvg={
            k: _snapshot_scalar(v) for k, v in _fvg_s.items()})
    if _b1_s is not None and _b2_s is not None:
        # Same instant however the key/value is dressed
        # (geo10b): synonym keys, int-vs-float epoch and
        # ISO offsets all name one bar.
        _inst1 = {_ts_instant(k, _b1_s[k]) for k in _TS_KEYS
                  if _b1_s.get(k) is not None}
        _inst2 = {_ts_instant(k, _b2_s[k]) for k in _TS_KEYS
                  if _b2_s.get(k) is not None}
        _restore13(_pin13)
        if _TS_CORRUPT13 in _inst1 or _TS_CORRUPT13 in _inst2:
            return NextBarDecision(
                decision="wait", reason="m5_duplicate_bar",
                log="M5 pair bar stamp corrupt (evil tzinfo "
                    "dress), no decisive outcome")
        _inst1.discard(None)
        _inst2.discard(None)
        _duplicate = bool(_inst1 & _inst2)
        if not _duplicate:
            for _ts_key in _TS_KEYS:
                _t1 = _b1_s.get(_ts_key)
                _t2 = _b2_s.get(_ts_key)
                if _t1 is None or _t2 is None:
                    continue
                if _t1 is _t2:
                    _duplicate = True
                    break
                if type(_t1) is type(_t2):
                    try:
                        _eq = _t1 == _t2
                    except Exception:  # noqa: BLE001 - stamp
                        _eq = False
                    if _eq is True or (
                            isinstance(_eq, np.bool_)
                            and bool(_eq)):
                        _duplicate = True
                        break
        if _duplicate:
            return NextBarDecision(
                decision="wait", reason="m5_duplicate_bar",
                log="M5 pair bars share one timestamp, "
                    "no decisive outcome")
    _restore13(_pin13)
    v1 = decide_next_bar(attempt, m5_bar1, **kwargs)
    _restore13(_pin13)
    v2 = decide_next_bar(attempt, m5_bar2, **kwargs)
    if v1.decision == v2.decision and v1.decision in (
            "institutional", "retail"):
        out = v1
        out.log = f"M5 pair agrees: {v1.decision} ({v1.log})"
        return out
    out = NextBarDecision(decision="wait", reason="m5_disagreement")
    out.log = (f"M5 bars disagree ({v1.decision} vs "
               f"{v2.decision}), no decisive outcome")
    return out


def tick_reclaim(tick_price: float, *, edge: float,
                 breakout_dir: int,
                 swing_level: float | None = None) -> dict:
    """Tick-level reclaim: EARLY RETAIL WARNING, never a trade.

    Tick close back inside the edge + tick BOS reclaim =
    early retail signal.  Tick is early warning, bar close is
    decisive, never trade on tick alone.  The runner calls
    this on ticks while a breakout is pending; the bar-close
    decisive test still decides.
    """
    tick_v, edge_v = _price(tick_price), _price(edge)
    dir_v = _exact_int(breakout_dir)
    if tick_v is None or edge_v is None or dir_v not in (1, -1):
        return {"early_retail": False,
                "back_inside": False, "bos_reclaim": False,
                "log": "tick reclaim unmeasurable: degenerate "
                       "tick / edge / direction"}
    tick_price, edge = tick_v, edge_v
    breakout_dir = dir_v
    if swing_level is not None:
        swing_level = _price(swing_level)
    back_inside = (edge - tick_price) * breakout_dir > 0
    bos_reclaim = swing_level is not None and \
        (tick_price - swing_level) * breakout_dir < 0
    early = back_inside and bos_reclaim
    return {"early_retail": early, "back_inside": back_inside,
            "bos_reclaim": bos_reclaim,
            "log": ("tick reclaim, early retail, awaiting bar "
                    "confirm but flagging" if early else
                    ("tick back inside, watching" if back_inside
                     else "tick holds beyond"))}
