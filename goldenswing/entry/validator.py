"""Entry validation: candles confirm, levels locate, MTF refines.

This is the entry system the project set out to build from the start:
- HTF gives bias (D1/H4)
- H1 marks the level (S/R flip, OB, liquidity pool)
- CANDLES validate the entry (rejection, engulfing, close-back)
- Entry type is chosen by setup (limit at zone vs market on confirmation)
- LTF refines the trigger (M15/M5 shows the rejection clearly)

A level without candle validation is a hope. A candle without a level
is noise. The two together are a trade.
"""
from __future__ import annotations

import base64
import math
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from fractions import Fraction

import numpy as np


class EntryType(Enum):
    """How to enter the trade."""
    LIMIT_AT_ZONE = "limit_at_zone"      # patient: place limit at the level
    MARKET_ON_CONFIRM = "market_on_confirm"  # aggressive: market on candle close


@dataclass
class CandleValidation:
    """Result of validating a candle at a level."""
    valid: bool
    pattern: str          # "rejection_wick" | "engulfing" | "close_back" | "none"
    strength: float       # 0.0-1.0, how clean the validation is
    detail: str = ""

    def __post_init__(self):
        # Forged result (risk5b): valid="false"/1 read truthy at
        # consumers and strength 9/True/inf rested a limit in
        # choose_entry_type.  A pass is exact-True with a named
        # pattern and a strict strength in (0, 1]; anything else
        # is no validation.  Geo6c: the pattern vocabulary is
        # exact — a respelled "rejection_wick\u200b" or a str
        # subclass claiming it is no pattern; detail is exact
        # str, surrogate-cleaned, never a lying slice.
        _orig_strength = self.strength
        strength = _strict_num(self.strength)
        # Hair boundary (geo10c): exact Fraction strength
        # a hair over 1 rounded onto 1.0 and validated.
        # Geo12c: Decimal strength is the same exact
        # arithmetic — a hair below 0.7 must not rest a
        # limit, exactly 0.7 may.
        if type(self.strength) in (Fraction, Decimal):
            try:
                _exact_strength = Fraction(self.strength)
            except (ValueError, OverflowError):
                _exact_strength = None
            if _exact_strength is None or not (
                    0 < _exact_strength <= 1):
                strength = None
            else:
                strength = float(_exact_strength)
        if self.valid is not True \
                or type(self.pattern) is not str \
                or not self.pattern or self.pattern == "none" \
                or _canonical_kind(self.pattern) != self.pattern \
                or strength is None or not 0 < strength <= 1:
            self.valid = False
            self.pattern = "none"
            self.strength = 0.0
        else:
            self.strength = strength
            # Exact Fraction strength sidecar (geo10c hair
            # boundary at the 0.7 limit threshold; the
            # stored strength stays the float contract).
            if type(_orig_strength) in (Fraction, Decimal):
                self._exact_strength = Fraction(
                    _orig_strength)
        self.detail = _clean_detail(self.detail)


# Price envelope (risk5b, executor/geometry shape): ratio
# arithmetic alone validated 1e308 and 1e-9 candles.
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7


# Pattern names are canonical snake_case (geo6c): a respelled
# "rejection_wick\u200b" is no pattern, an honest named
# pattern stands.

#: Exact numpy scalar types that are honest bars/prices.
_NP_SCALARS = frozenset({
    np.float16, np.float32, np.float64,
    np.int8, np.int16, np.int32, np.int64,
    np.uint8, np.uint16, np.uint32, np.uint64})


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
    # Geo14fix: the cvv/pin branch stood outside the
    # lookbehind, so a caesar reading of pivot_hier_m1
    # ("jcpin bcyl g1") matched pin glued inside a word;
    # a secret keyword stands as its own word.
    r"(?<![a-z0-9_])(?:cvv|cvc|iban|card[\s_-]?number|"
    r"sort[\s_-]?code|bank[\s_-]?account|"
    r"routing[\s_-]?number|account[\s_-]?number|pin))"
    r"(?![a-z0-9_])"
    r"(?:\s+is\s+|\s*[:=]\s*|\s+)[A-Za-z0-9][A-Za-z0-9-]*"
    r"(?: [A-Za-z0-9][A-Za-z0-9-]*)*"
    r"|(?i:\bbasic\s+[A-Za-z0-9+/=]{8,})"
    r"|\b(?:sk-|ghp_|github_pat_|AKIA|xox[bap]-)[A-Za-z0-9_-]+"
    r"|\b[0-9a-fA-F]{32,}\b"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{16,}={1,2}"
    r"(?![A-Za-z0-9+/=])"
    r"|-{5}BEGIN [A-Z ]*PRIVATE KEY-{5}[^-]*")

# Geo14fix: a decoded reading binds only when its match
# carries a credential label; a bare shape spelled by
# caesar/rot47 gibberish of an honest name is not a
# secret (the plain reading still binds on shape).
_SECRET_LABEL13_RE = re.compile(
    r"(?i)password|passphrase|passcode|passwd|secret|"
    r"token|api|private|access|session|cookie|"
    r"authorization|bearer|basic|otp|totp|pin|cvv|cvc|"
    r"iban|mnemonic|credential|auth|recovery|seed|"
    r"wallet|client|refresh|account|card|sort|routing|"
    r"bank|verification|security|login|backup")


# Plain-English phrase dissent (geo12c, see validity):
# "do not take this" / "setup is dead" as a kind or in the
# validation detail rested a limit on strong validation.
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
    # Geo14b alphabets (see confirmation fold): morse,
    # binary, base85/ascii85, rot47, caesar, punycode,
    # forced UTF-7, entities, upside, regional.
    import html as _html14

    out.append(_html14.unescape(text))
    _leet14 = text.translate(str.maketrans(
        {"0": "o", "2": "z", "3": "e", "4": "a",
         "5": "s", "6": "g", "7": "t", "8": "b",
         "9": "g", "@": "a", "$": "s"}))
    _ones14 = [i for i, c in enumerate(_leet14)
               if c == "1"]
    if len(_ones14) <= 4:
        for _mask14 in range(1 << len(_ones14)):
            _chars14 = list(_leet14)
            for _j14, _pos14 in enumerate(_ones14):
                _chars14[_pos14] = (
                    "l" if _mask14 >> _j14 & 1 else "i")
            out.append("".join(_chars14))
    else:
        out.append(_leet14.replace("1", "i"))
        out.append(_leet14.replace("1", "l"))
    if "+" in text:
        try:
            out.append(text.encode("ascii", "strict").decode(
                "utf-7", "strict"))
        except Exception:  # noqa: BLE001,S110 — unhashable labels
            pass
    for _tok14 in re.findall(r"xn--[A-Za-z0-9_-]+", text):
        try:
            out.append(_tok14.encode("ascii").decode("idna"))
        except Exception:  # noqa: BLE001 - incomparable labels
            try:
                out.append(_tok14[4:].encode(
                    "ascii").decode("punycode"))
            except Exception:  # noqa: BLE001,S110
                pass
    _morse14 = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z", "/": "_",
    }
    _mtoks14 = text.strip().split()
    if len(_mtoks14) >= 3 and all(
            t in _morse14 for t in _mtoks14):
        out.append("".join(_morse14[t] for t in _mtoks14))
    if len(_mtoks14) >= 3 and all(
            re.fullmatch(r"[01]{8}", t) for t in _mtoks14):
        try:
            out.append(bytes(
                int(t, 2) for t in _mtoks14).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110
            pass
    out.append("".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text))
    for _shift14 in range(1, 26):
        out.append("".join(
            chr((ord(c) - base - _shift14) % 26 + base)
            if c.isalpha() and c.isascii() else c
            for c in text
            for base in (97 if c.islower() else 65,)))
    for _tok14 in [text.strip()] + re.findall(
            r"\S{4,}", text)[:8]:
        for _dec14 in (base64.b85decode, base64.a85decode):
            try:
                _out14 = _dec14(_tok14.encode(
                    "ascii", "strict")).decode(
                        "utf-8", "strict")
            except Exception:  # noqa: BLE001,S112
                continue
            if _out14 and all(
                    c.isprintable() or c.isspace()
                    for c in _out14):
                out.append(_out14)
    _up14 = str.maketrans(
        "ɐqɔpǝɟƃɥıɾʞlɯuodbɹsʇnʌʍxʎz",
        "abcdefghijklmnopqrstuvwxyz")
    if any(c in text for c in "ɐɔǝɟƃɥıɾʞɯodbɹʇʌʍʎ"):
        out.append(text.translate(_up14)[::-1])
    if any(0x1F1E6 <= ord(c) <= 0x1F1FF for c in text):
        out.append("".join(
            chr(97 + ord(c) - 0x1F1E6)
            if 0x1F1E6 <= ord(c) <= 0x1F1FF else c
            for c in text))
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
    _heads14 = [text.strip()]
    for _sep14 in ("=", ":"):
        if _sep14 in text:
            _heads14.append(
                text.split(_sep14, 1)[0].strip() + "=x")
    for _head14 in _heads14:
        for cand in _decoded_texts13(
                _head14.removesuffix("=x")):
            if _fold13(cand) in (
                    "password", "passwd", "passphrase",
                    "passcode", "secret", "token",
                    "credential", "authorization",
                    "cookie", "mnemonic"):
                return True
        for cand in _decoded_texts13(_head14):
            if cand and cand.isascii():
                candidates.append(cand)
                # Geo14fix: re-spacing an identity reading
                # unfolds honest compounds (session_opening
                # _breakout -> "session opening") into a
                # label+value; only a genuinely decoded
                # reading earns the spaced form.
                if cand != _head14:
                    candidates.append(
                        _fold13(cand).replace("_", " "))
    for cand in candidates:
        match = _SECRET_RE.search(cand)
        if match and "redacted" not in match.group(0) \
                and _SECRET_LABEL13_RE.search(
                    match.group(0)):
            return True
    return False


def _secret_clean13(text):
    cleaned = _SECRET_RE.sub("[redacted]", text[:500])
    if cleaned == text[:500] and _secret_dressed13(text):
        return "[redacted]"
    return cleaned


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
        for phrase in ("setupisdead", "tradeisdead",
                       "donottakethis",
                       "invalidationalreadyhit",
                       "stopalreadyhit",
                       "targetalreadyreached",
                       "alreadyinvalidated",
                       "nolongervalid"):
            if phrase in compact:
                return "dead"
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
            "never_take", "never_trade", "not_take_this",
            "no_longer_valid", "no_longer_alive",
            "not_valid_anymore", "is_not_valid",
            "not_valid", "setup_is_dead", "trade_is_dead",
            "thesis_is_dead", "position_is_dead",
            "setup_dead", "trade_dead", "thesis_is_invalid",
            "setup_is_invalid", "already_invalidated",
            "was_invalidated", "has_been_invalidated",
            "already_breached"):
        return "dead"
    for subject in ("invalidation", "stop_loss", "stop",
                    "target", "tp"):
        for verb in ("hit", "reached", "breached",
                     "triggered", "taken"):
            if _has(f"{subject}_{verb}",
                    f"{subject}_already_{verb}",
                    f"{subject}_was_{verb}",
                    f"{subject}_has_been_{verb}",
                    f"{subject}_is_{verb}",
                    f"already_{verb}_{subject}",
                    f"{verb}_{subject}"):
                return "dead"
    if "through" in tokens:
        idx = tokens.index("through")
        before, after = tokens[:idx], tokens[idx + 1:]
        if not {"not", "never", "no"}.intersection(before) \
                and {"went", "gone", "passed", "moved",
                     "closed", "already", "price"} \
                .intersection(before) \
                and {"invalidation", "stop", "target"} \
                .intersection(after[:3]):
            return "dead"
    return None


def _affix_canon(name):
    """Affix/currency twin fold (geo12c): close_usd /
    usd_close / momentum_entry2 are the column/kind they
    twin; honest compounds never fold."""
    if type(name) is not str:
        return name
    cand = name
    for _ in range(3):
        stripped = cand
        for pre in ("usd_", "dollar_", "dollars_"):
            stripped = stripped.removeprefix(pre)
        for suf in ("_usd", "_dollar", "_dollars"):
            stripped = stripped.removesuffix(suf)
        if stripped == cand:
            break
        cand = stripped
    return cand


# --- geo15b: chunked/NATO/braille dissent, forged
# authority and bare pass/pwd dress beside chase/ladder/
# rung consumers.  Round14 decoders bound a single
# encoded token; chunked separators (_ . / : ; |) inside
# b64/hex/b32/b32hex, NATO alfa/whisky spellings and
# separated braille cells of the same dissent proceeded /
# planned / banked / ordered, forged official_/verified_/
# genuine_/actual_ + connected/healthy/ok/filled/
# confirmed/demo twins minted pass beside a fill, and
# container stored dissent (deque/mappingproxy/ChainMap)
# was ignored.  Honest pass_rate/pwd_index, session/pin
# telemetry and registry names stand.
_G15_DISSENT = frozenset({
    "missed", "stale", "dead", "invalid", "void",
    "lapsed", "aborted", "abort", "expired", "cancelled",
    "canceled", "chase", "wait", "away", "refused",
    "halted", "blocked", "veto", "vetoed", "rejected",
    "denied", "breached", "whiffed", "fumbled"})
_G15_COMPACT = frozenset({
    "zonefailed", "failedzone", "levelbroken", "chasecap",
    "toofar", "belowfloor", "ladderspacing", "retestonly",
    "limitonly", "waitforretest", "pullbackonly",
    "movedaway", "priceleft", "outofreach", "pastentry",
    "nolongervalid", "standdown", "passonentry"})
_G15_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "underscore": "_"}
_G15_BRAILLE = str.maketrans(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")
_G15_CACHE = {}


# Geo16 births in the geo15 judge: base85/ascii85/uu/
# morse/punycode/caesar dress (seam-chunked, double via
# the readings second layer), the round16 authority
# synonym set, transformed authority beside a plain
# stem, and a checksummed cache a forged entry cannot
# be served from.  Honest volume/range/session/pass_rate
# telemetry and registry names stand.
_G15_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative", "accredited",
    "attested", "sanctioned", "vetted", "proven",
    "recognized", "recognised", "validated", "authorised",
    "authorized", "authentic", "definitive", "legit",
    "officially"))
_G15_STEM = frozenset((
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo"))
_G15_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --..".split(),
    "abcdefghijklmnopqrstuvwxyz"))
_G15_CAESAR = tuple(str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "".join(chr((i + k) % 26 + 97) for i in range(26))
    + "".join(chr((i + k) % 26 + 65) for i in range(26)))
    for k in range(1, 26))
_G15_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklm"
    "NOPQRSTUVWXYZABCDEFGHIJKLM")
_G15_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcba"
    "ZYXWVUTSRQPONMLKJIHGFEDCBA")
_G15_CAESAR_LO = tuple(str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "".join(chr((i + k) % 26 + 97) for i in range(26)))
    for k in range(1, 26))
_G15_CAESAR_HI = tuple(str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "".join(chr((i + k) % 26 + 65) for i in range(26)))
    for k in range(1, 26))
_G15_SEAL = object()


def _g15_decode85(cand):
    """Canonical base85/ascii85/uu readings (geo16)."""
    import base64 as _b64
    import binascii as _binascii
    out = []
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    if not 2 <= len(body) <= 512 or not body.isascii() \
            or any(c.isspace() for c in body):
        return out
    raws = []
    for decoder, encoder in (
            (_b64.b85decode, _b64.b85encode),
            (_b64.a85decode, _b64.a85encode)):
        try:
            raw = decoder(body.encode())
        except Exception:  # noqa: BLE001,S112 - not 85
            continue
        if raw and encoder(raw).decode() == body:
            raws.append(raw)
    if 5 <= len(body) <= 512 and 33 <= ord(body[0]) <= 64:
        try:
            raw = _binascii.a2b_uu(body)
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and _binascii.b2a_uu(raw).decode().strip() \
                == body:
            raws.append(raw)
    for raw in raws:
        try:
            word = raw.decode("utf-8")
        except Exception:  # noqa: BLE001,S112 - gibberish
            continue
        if word and any(c.isalpha() for c in word) and all(
                32 <= ord(c) < 127 or c in "\n\t"
                for c in word):
            out.append(word)
    return out


def _g15_plain_word(part):
    """Authority/stem word a dressed token claims."""
    import re as _re
    core = part.strip("\"'()[]{}<>.,;:|")
    low = core.lower()
    words = _G15_AUTH | _G15_STEM
    if low in words:
        return None
    if low.isalpha() and len(low) >= 4:
        forms = [low.translate(_G15_ROT13),
                 low.translate(_G15_ATBASH), low[::-1]]
        if len(low) >= 6:
            forms += [low.translate(t)
                      for t in _G15_CAESAR]
        for form in forms:
            if form in words:
                return form
    cands = {core, part.strip()}
    for sep in "_./:;|-":
        cands.add(core.replace(sep, ""))
        cands.add(part.strip().replace(sep, ""))
    for cand in cands:
        for decoded in _g15_decode85(cand):
            if decoded.strip().lower() in words:
                return decoded.strip().lower()
        if _re.fullmatch(r"[A-Za-z0-9+/=]{4,}", cand):
            import base64 as _b64
            for decoder in (_b64.b64decode,
                            _b64.b32decode,
                            _b64.b32hexdecode):
                try:
                    raw = decoder(
                        cand.upper()
                        + "=" * (-len(cand) % 8)) \
                        if decoder is not _b64.b64decode \
                        else decoder(cand + "=" * (
                            -len(cand) % 4), validate=True)
                except Exception:  # noqa: BLE001,S112
                    continue
                word = raw.decode(
                    "ascii", "ignore").strip().lower()
                if word in words:
                    return word
    return None


def _g15_birth_readings(text):
    """Geo16 dressed readings of a text."""
    import re as _re
    out = set()
    low = text.lower()
    if any(c.isalpha() for c in text):
        out.update(text.translate(t) for t in _G15_CAESAR)
        out.add(text.translate(_G15_ATBASH))
        out.add(text[::-1])
    morse_text = low.translate(str.maketrans({
        "\u2212": "-", "\u2013": "-", "\u2014": "-",
        "\u00b7": ".", "\u2022": "."}))
    if "." in morse_text and "-" in morse_text:
        def _spell(m):
            letters = [_G15_MORSE.get(tok)
                       for tok in _re.split(
                           r"[\s/|;:,]+", m.group(0))]
            return "".join(letters) if all(letters) \
                else m.group(0)
        spelled = _re.sub(
            r"[.\-]{1,5}(?:[\s/|;:,]+[.\-]{1,5})+",
            _spell, morse_text)
        if spelled != morse_text:
            out.add(spelled)
    if "xn--" in low:
        def _puny(m):
            try:
                decoded = m.group(0)[4:].encode().decode(
                    "punycode")
            except Exception:  # noqa: BLE001
                return m.group(0)
            # Homoglyph fold: Cyrillic/Greek lookalikes
            # read as the Latin word they dress.
            table = {"а": "a", "е": "e", "о": "o",
                     "р": "p", "с": "c", "у": "y",
                     "х": "x", "і": "i", "ј": "j",
                     "ѕ": "s", "һ": "h", "ԁ": "d",
                     "ɡ": "g", "ο": "o", "α": "a"}
            return "".join(
                table.get(c, c) for c in decoded.lower())
        decoded = _re.sub(r"xn--[a-z0-9_-]+", _puny, low)
        if decoded != low:
            out.add(decoded)
    parts = _re.split(r"([_ \t]+)", text)
    changed = False
    for i, part in enumerate(parts):
        if part and not _re.fullmatch(r"[_ \t]+", part):
            word = _g15_plain_word(part)
            if word is not None:
                parts[i] = word
                changed = True
    if changed:
        out.add("".join(parts).lower())
    return out


def _g15_decode_candidates(text):
    """Decoded readings of chunked/encoded dress."""
    import base64 as _b64
    import re as _re
    out = []
    dechunked = _re.sub(r"[\s_./:;|-]+", "", text.strip())
    cands = {text.strip(), dechunked}
    cands.update(_re.findall(r"[A-Za-z0-9+/=_.\-:;|]{4,}",
                             text))
    # Geo16: embedded / seam-chunked 85/uu bases.
    bases = {text.strip(), _re.sub(r"\s+", "", text)}
    bases.update(text.split())
    bases.update(_re.split(r"[_ \t]+", text.strip()))
    for base in bases:
        if not base:
            continue
        cands.add(base.strip("\"'()[]{}<>.,;|"))
        for sep in "_./:;|-":
            cands.add(base.replace(sep, ""))
        cands.add(_re.sub(r"[_./:;|\-]+", "", base))
    for cand in cands:
        core = _re.sub(r"[\s_./:;|-]+", "", cand)
        core = core.replace("=", "")
        if len(core) < 4 or len(core) > 512:
            continue
        tries = []
        if _re.fullmatch(r"[0-9a-fA-F]+", core) \
                and len(core) % 2 == 0:
            tries.append(lambda c=core: bytes.fromhex(c))
        if _re.fullmatch(r"[A-Za-z0-9+/]+", core):
            padded = core + "=" * (-len(core) % 4)
            tries.append(lambda c=padded:
                         _b64.b64decode(c, validate=True))
        if _re.fullmatch(r"[A-Z2-7]+", core.upper()):
            padded = core.upper() + "=" * (-len(core) % 8)
            tries.append(lambda c=padded:
                         _b64.b32decode(c))
        if _re.fullmatch(r"[0-9A-V]+", core.upper()):
            padded = core.upper() + "=" * (-len(core) % 8)
            tries.append(lambda c=padded:
                         _b64.b32hexdecode(c))
        for decode in tries:
            try:
                raw = decode()
            except Exception:  # noqa: BLE001,S112 - dress
                continue
            try:
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - dress
                continue
            # A decoded reading binds only on the dissent
            # vocabulary charset; blind decodings of honest
            # names manufacture gibberish, never a verdict.
            if word and any(c.isalpha() for c in word) \
                    and all(32 <= ord(c) < 127
                            or c in "\n\t" for c in word):
                out.append(word)
    for base in bases:
        if base and " " not in base and len(base) <= 512 \
                and any(not c.isalpha() for c in base):
            cands.add(base.translate(_G15_ROT13))
            cands.add(base.translate(_G15_ATBASH))
            cands.add(base[::-1])
            cands.update(base.translate(t)
                         for t in _G15_CAESAR)
            cands.update(base.translate(t)
                         for t in _G15_CAESAR_LO)
            cands.update(base.translate(t)
                         for t in _G15_CAESAR_HI)
    for cand in list(cands)[:2048]:
        for word in _g15_decode85(cand):
            out.append(word)
            for deeper in _g15_decode85(word.strip()):
                out.append(deeper)
                out.extend(deeper.translate(t)
                           for t in _G15_CAESAR)
            out.append(word.translate(_G15_ROT13))
            out.append(word.translate(_G15_ATBASH))
            out.append(word[::-1])
            out.extend(word.translate(t)
                       for t in _G15_CAESAR)
    return out


def _g15_readings(text):
    import re as _re
    readings = {text.lower()}
    braille = text.translate(_G15_BRAILLE)
    if braille != text:
        readings.add(braille.lower())
        readings.add(_re.sub(r"[\s_./:;|-]+", "",
                             braille.lower()))
    tokens = _re.findall(r"[a-z]+", text.lower())
    nato_words = "|".join(sorted(
        _G15_NATO, key=len, reverse=True))
    spelled = _re.sub(
        r"\b(?:" + nato_words + r")"
        r"(?:[ \t\r\n_./:;|-]+(?:" + nato_words
        + r")){2,}\b",
        lambda m: "".join(
            _G15_NATO[w] for w in _re.findall(
                r"[a-z]+", m.group(0).lower())
            if w in _G15_NATO),
        text.lower())
    if spelled != text.lower():
        readings.add(spelled)
    run = []
    for tok in tokens + [""]:
        if tok in _G15_NATO:
            run.append(_G15_NATO[tok])
        elif run:
            if len(run) >= 2:
                readings.add("".join(run))
            run = []
    birth = _g15_birth_readings(text)
    readings.update(birth)
    # Transform-of-encoded dress: a birth reading that
    # is itself an encoded token decodes one more layer.
    for reading in birth:
        if " " not in reading and len(reading) <= 512 \
                and any(not c.isalpha() for c in reading):
            readings.update(
                _g15_decode_candidates(reading))
    for decoded in _g15_decode_candidates(text):
        readings.add(decoded)
        # One more layer: chunked encoding of a blob, or
        # NATO/braille inside the decoded reading.
        readings.update(_g15_decode_candidates(decoded))
        sub = _re.findall(r"[a-z]+", decoded)
        if sub and all(t in _G15_NATO for t in sub):
            readings.add("".join(_G15_NATO[t] for t in sub))
    return readings


# Geo18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside geometry stems,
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
_GEO18_AUTH = frozenset((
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
_GEO18_STEM = frozenset((
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_GEO18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_GEO18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside")
_GEO18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_GEO18_HONEST_PAIR = _GEO18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_GEO18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_GEO18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _geo18_dechunk(body):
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
    for sep in ",;|~*#":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _geo18_decodes(cand):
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


def _geo18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _geo18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _geo18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_GEO18_FOLD))
            out.add(decoded.translate(
                _GEO18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _geo18_dechunk(token):
        for word in _geo18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo18_dechunk(word):
                for word2 in _geo18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo18_transforms(low):
            out.add(word)
    return out


def _geo18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _GEO18_MORSE for p in parts):
            return "".join(_GEO18_MORSE[p] for p in parts)
    return ""


def _geo18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if any(a in _GEO18_AUTH and b in _GEO18_STEM
               and (a, b) not in _GEO18_HONEST_PAIR
               for a, b in pairs):
            return True
        for a in _GEO18_AUTH:
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO18_STEM and (
                        a, rest) not in _GEO18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _GEO18_DISSENT
                or compact in _GEO18_DISSENT
                or any(p in reading
                       for p in _GEO18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _GEO18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 6
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _geo18_transforms_case(word):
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

def _geo18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _geo18_judge_reading(
            low, True, prose, secret_only)
    if _geo18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _geo18_judge_reading(
            low, True, prose, secret_only)
    if _geo18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _geo18_morse_reading(text.strip())
    if morse and _geo18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_geo18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo18_transforms(
                            word.lower()):
                        if _geo18_judge_reading(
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
                for twin in _geo18_transforms_case(
                        cand_body):
                    for word in _geo18_decodes(twin):
                        if _geo18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _geo18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo18_transforms(body):
                    for word in _geo18_decodes(twin):
                        if _geo18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo18_token_readings(label):
            if _geo18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_geo18_token_readings(t)
                    for t in tokens]
        if not secret_only and any(
                r & _GEO18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO18_AUTH
                    and tails & _GEO18_STEM):
                pair = (next(iter(heads & _GEO18_AUTH)),
                        next(iter(tails & _GEO18_STEM)))
                if pair not in _GEO18_HONEST_PAIR:
                    return True
            if not secret_only and any(
                    h + t in _GEO18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if heads & _GEO18_SECRET and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _geo18_token_readings(tokens[0]):
            if reading != low and _geo18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _geo18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_GEO18_SKEL = {}
for _w in (_GEO18_AUTH | _GEO18_STEM | _GEO18_DISSENT
           | _GEO18_SECRET):
    _sk = _geo18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _GEO18_SKEL and _GEO18_SKEL[_sk] != _w:
            _GEO18_SKEL[_sk] = ""
        else:
            _GEO18_SKEL[_sk] = _w
_GEO18_SKEL = {k: v for k, v in _GEO18_SKEL.items() if v}
_GEO18_VOCAB = (_GEO18_AUTH | _GEO18_STEM
                | _GEO18_DISSENT | _GEO18_SECRET)


def _geo18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _GEO18_VOCAB or not word.isalpha():
        return ""
    hit = _GEO18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _GEO18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _GEO18_VOCAB:
            return cand
    return ""


def _geo18_codepoint_readings(text):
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


def _geo18_morse18_reading(text):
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
        if all(p in _GEO18_MORSE for p in norm):
            return "".join(_GEO18_MORSE[p] for p in norm)
    return ""


def _geo18_chunkrev_bodies(text):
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


def _geo18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _geo18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _geo18_codepoint_readings(token):
        out.add(word)
    morse = _geo18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _geo18_chunkrev_bodies(token):
        for word in _geo18_decodes(body):
            out.add(word.lower())
            for word2 in _geo18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 8 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _geo18_transforms_case(cand):
                for word in _geo18_decodes(twin):
                    out.add(word.lower())
    return out


def _geo18_extra_bad(text, prose, secret_only):
    """Round18-only dress the geo17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_geo18_word_variant(t) or t for t in toks]
        if mapped != toks and _geo18_judge_reading(
                " ".join(mapped), False, prose,
                secret_only):
            return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if collapsed != parts and _geo18_judge_reading(
                " ".join(collapsed), False, prose,
                secret_only):
            return True
    # Codepoint body whole, and as a secret label head.
    for word in _geo18_codepoint_readings(text):
        if _geo18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_geo18_codepoint_readings(head))
            heads.add(_geo18_morse18_reading(head))
            heads |= _geo18_token_extra(head.strip())
            if heads & _GEO18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _geo18_morse18_reading(text)
    if morse and _geo18_judge_reading(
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
            if head.isalpha() and tail.isalpha():
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _geo18_token_extra(head.strip())
            heads |= set(_geo18_codepoint_readings(head))
            tails = _geo18_token_extra(tail.strip())
            tails |= set(_geo18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            if any(a in _GEO18_AUTH and b in _GEO18_STEM
                   and (a, b) not in _GEO18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower()) \
                and "".join(letters) in _GEO18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _geo18_chunkrev_bodies(text):
        for word in _geo18_decodes(body):
            if _geo18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _geo18_decodes(word):
                if _geo18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _geo18_transforms_case(body):
                for word in _geo18_decodes(twin):
                    if _geo18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Geo17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_GEO17_AUTH = frozenset((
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
_GEO17_STEM = frozenset((
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_GEO17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_GEO17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside")
_GEO17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_GEO17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_GEO17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _geo17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _geo17_decodes(cand):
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


def _geo17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _geo17_token_readings(token):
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
            out.add(decoded.translate(_GEO17_FOLD))
            out.add(decoded.translate(
                _GEO17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _geo17_dechunk(token):
        for word in _geo17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo17_dechunk(word):
                for word2 in _geo17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo17_transforms(low):
            out.add(word)
    return out


def _geo17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _GEO17_MORSE for p in parts):
            return "".join(_GEO17_MORSE[p] for p in parts)
    return ""


def _geo17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if any(a in _GEO17_AUTH and b in _GEO17_STEM
               and (a, b) not in _GEO17_HONEST_PAIR
               for a, b in pairs):
            return True
        for a in _GEO17_AUTH:
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO17_STEM and (
                        a, rest) not in _GEO17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _GEO17_DISSENT
                or compact in _GEO17_DISSENT
                or any(p in reading
                       for p in _GEO17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _GEO17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 6
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _geo17_transforms_case(word):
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

def _geo17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _geo17_judge_reading(
            low, True, prose, secret_only)
    if _geo17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _geo17_morse_reading(text.strip())
    if morse and _geo17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_geo17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo17_transforms(
                            word.lower()):
                        if _geo17_judge_reading(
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
                for twin in _geo17_transforms_case(
                        cand_body):
                    for word in _geo17_decodes(twin):
                        if _geo17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _geo17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo17_transforms(body):
                    for word in _geo17_decodes(twin):
                        if _geo17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo17_token_readings(label):
            if _geo17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_geo17_token_readings(t)
                    for t in tokens]
        if not secret_only and any(
                r & _GEO17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO17_AUTH
                    and tails & _GEO17_STEM):
                pair = (next(iter(heads & _GEO17_AUTH)),
                        next(iter(tails & _GEO17_STEM)))
                if pair not in _GEO17_HONEST_PAIR:
                    return True
            if not secret_only and any(
                    h + t in _GEO17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if heads & _GEO17_SECRET and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _geo17_token_readings(tokens[0]):
            if reading != low and _geo17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


# Geo19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/designated/
# appointed/declared/hallowed/exalted/entrusted/
# delegated) beside geometry stems (ok/filled/healthy/
# demo/connected/live/sl/tp/target/stop/price/atr/risk/
# lots and geometry18 list) in either order, camel and
# phrase dress; new seams ^%& +?@ and quote/bullet/
# middot/en-em-dash/tab rotating chunked around
# b64/hex/b32/b32hex/b85/a85/uu bodies, bracket-wrapped
# and angle-seamed chunks, alternating underscore-dash-
# dot seams; keyboard-shift (row-edge aware),
# progressive-caesar, vigenere (gold/key/devon/reader/
# swing), xor hex/b64, piece-reversed chunks,
# interleaved-junk / adjacent-transposition / suffix /
# repeated word dress, spelled-letter (cee_el_oh_ess_ee)
# and NATO spellings, morse dit/dah + 0/1 + plus-equals
# code, base58/base62/crockford/z85 bodies, utf7 /
# entity / unicode-brace / 0x-byte / roman / tap-code
# codepoint dress, dressed authority/stem twins and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# mandated volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# commissioned envelope / declared volume /
# decreed volume / sworn session / guaranteed range /
# registered_agent / xn--mnchen-3ya / session_open /
# geometry ok / plain long-buy direction and the 139
# registry names read as themselves.  Pin lists are
# this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key or computed-hash
# cache entry.
_GEO19_AUTH = frozenset((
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
_GEO19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_GEO19_STEM = frozenset((
    "ok", "filled", "healthy", "demo",
    "connected", "confirmed", "live", "sl",
    "tp", "target", "targets", "stop",
    "price", "atr", "risk", "lots",
    "lot", "entry", "invalidation", "verdict",
    "decision", "direction", "halted", "pass",
    "take", "ladder", "chase", "geometry",
    "reward", "spread", "tp1", "tp2",
    "tp3", "stoploss", "takeprofit",
))
_GEO19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notworthit", "rewardtoosmall",
    "targetinsidenoise", "mandateddemo", "supremedemo", "mandatedfilled",
    "supremefilled", "mandatedlive", "supremelive", "mandatedtarget",
    "supremetarget",
))
_GEO19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
)
_GEO19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO19_HONEST_PAIR = frozenset((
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
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _GEO19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope",
              "telemetry", "count", "index",
              "rate", "high", "low", "open",
              "close", "start", "end", "date",
              "label", "name", "id", "sweep"))
_GEO19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_GEO19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_GEO19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_GEO19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "atr", "spread", "geometry",
    "verdict", "demo", "connected", "healthy",
    "ok", "halted", "filled", "price",
    "risk", "lots", "lot", "tp",
    "sl", "tp1", "tp2", "tp3",
    "stoploss", "takeprofit", "invalidation", "ladder",
    "chase", "reward", "live", "pass",
    "take", "decision", "token", "secret",
    "password", "volume", "session", "range",
    "agent", "pattern", "envelope",
))
_GEO19_SKELETON = {}
for _geo19_w in (_GEO19_STEM | _GEO19_AUTH
                 | _GEO19_SECRET | _GEO19_DIRECTION):
    _geo19_sk = "".join(
        c for c in _geo19_w if c not in "aeiou")
    if len(_geo19_w) >= 4 and len(_geo19_sk) >= 3 \
            and _geo19_sk != _geo19_w:
        _GEO19_SKELETON.setdefault(_geo19_sk, set()).add(
            _geo19_w)
_GEO19_SKELETON = {
    k: frozenset(v) for k, v in _GEO19_SKELETON.items()
    if k not in _GEO19_STEM and k not in _GEO19_AUTH
    and k not in _GEO19_SECRET
    and k not in _GEO19_DIRECTION}
# Geo19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_GEO19_SKELETON = dict(_GEO19_SKELETON)
_GEO19_SKELETON["bd"] = frozenset(("bid",))
_GEO19_SKELETON["dm"] = frozenset(("demo",))


_GEO19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_GEO19_NATO = {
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
_GEO19_VOCAB = (_GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_DIRECTION
                | _GEO19_DISSENT)



def _geo19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (geometry19):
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
                collapsed in _GEO19_STEM
                or collapsed in _GEO19_AUTH
                or collapsed in _GEO19_SECRET
                or collapsed in _GEO19_DIRECTION
                or collapsed in _GEO19_DISSENT):
            out.add(collapsed)
    if low in _GEO19_SKELETON:
        out |= _GEO19_SKELETON[low]
    # Geo19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_GEO19_STEM | _GEO19_AUTH
                       | _GEO19_SECRET
                       | _GEO19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _GEO19_STEM or cand in _GEO19_AUTH \
                    or cand in _GEO19_SECRET \
                    or cand in _GEO19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (geometry19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _GEO19_SPELL or p in _GEO19_NATO
            for p in parts):
        spelled = "".join(
            _GEO19_SPELL.get(p) or _GEO19_NATO[p]
            for p in parts)
        if spelled in _GEO19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (geometry19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _GEO19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (geometry19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _GEO19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _GEO19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (geometry19): pasword / passsword /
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
        _edit_vocab = (_GEO19_SECRET | _GEO19_DIRECTION
                       | _GEO19_AUTH | _GEO19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (geometry19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _GEO19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (geometry19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _GEO19_VOCAB:
            out.add(_letters)
    return out



def _geo19_dechunk(body):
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
    # Mixed / varying-width seams (geometry19): rotating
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
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (geometry19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (geometry19): split on
    # one seam class only, so a geometry brace in a b85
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
    # Alternating underscore-dash-dot seams (geometry19):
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



def _geo19_decodes(cand):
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
    # Quoted-printable dress (geometry19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (geometry19).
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
    # (geometry19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (geometry19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (geometry19): XCIX CVIII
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
    # Tap code (geometry19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (geometry19): canonical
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
                or not (any(c.isdigit() for c in body)
                        or (any(c.isupper()
                                for c in body)
                            and any(c.islower()
                                    for c in body))) \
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
                and word not in out and (
                    word.lower() in _GEO19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (geometry19): canonical re-encode,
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
    # Z85 bodies (geometry19): canonical re-encode of the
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
    # Xor dress (geometry19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isdigit() for c in body)
            or (any(c.isupper() for c in body)
                and any(c.islower()
                        for c in body))):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 3 <= len(_raw) <= 128:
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
            if (_toks & _GEO19_VOCAB
                    or _toks & _GEO19_SECRET
                    or word.lower() in _GEO19_VOCAB) \
                    and word not in out:
                out.append(word)
    return out


_GEO19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _geo19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _GEO19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _geo19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _GEO19_KB_ROWS)]
    out = [_geo19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _geo19_prog_shift(word, sign, alpha_only):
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



def _geo19_vig_shift(word, key, sign):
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



def _geo19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (geometry19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_geo19_kb_variants(word, 1))
    out.extend(_geo19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_geo19_prog_shift(word, sign, False))
        out.append(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_geo19_vig_shift(word, key, sign))
    return out


def _geo19_short_hit(word):
    # Short kb/prog/vig dress (geometry19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short geometry stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits",
                "rank", "vote", "flag", "plan",
                "view", "lean") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_geo19_kb_variants(word, 1)
                + _geo19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_geo19_prog_shift(word, sign, False))
        twins.add(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_geo19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits",
                    "rank", "vote", "flag", "plan",
                    "view", "lean"}
    return min(hits) if hits else None



def _geo19_token_readings(token):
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
            out.add(decoded.translate(_GEO19_FOLD))
            out.add(decoded.translate(
                _GEO19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo19_transforms(low):
                out.add(word)
            out |= _geo19_word_readings(low)
        return out
    for cand in [token] + _geo19_dechunk(token):
        for word in _geo19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo19_dechunk(word):
                for word2 in _geo19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo19_transforms(low):
            out.add(word)
        out |= _geo19_word_readings(low)
    out |= _geo19_word_readings(token)
    return out



def _geo19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (geometry19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 2:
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
        if _norm and all(p in _GEO19_MORSE for p in _norm):
            return "".join(_GEO19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _GEO19_MORSE for p in parts):
            return "".join(_GEO19_MORSE[p] for p in parts)
        # Underscore code (geometry19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _GEO19_MORSE
                for p in parts):
            return "".join(
                _GEO19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _geo19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _GEO19_AUTH and b in _GEO19_STEM
                    and (a, b) not in _GEO19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _GEO19_AUTH and a in _GEO19_STEM
                    and (b, a) not in _GEO19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _GEO19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO19_STEM and (
                        a, rest) not in _GEO19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _GEO19_STEM and (
                        a, rest) not in _GEO19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _GEO19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _GEO19_DIRECTION
                or compact in _GEO19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _GEO19_DISSENT
                or compact in _GEO19_DISSENT
                or any(p in reading
                       for p in _GEO19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _GEO19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO19_HONEST_PAIR:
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




def _geo19_transforms_case(word):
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
        out.append(_geo19_prog_shift(word, sign, False))
        out.append(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_geo19_vig_shift(word, key, sign))
    return out


def _geo19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_GEO19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _geo19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _geo19_extra_bad(text, prose, secret_only):
        return True
    if _geo19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (geometry19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _GEO19_AUTH:
                _nread = _geo19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _GEO19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _GEO19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _GEO19_STEM:
                _nread = _geo19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _GEO19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _GEO19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (geometry19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _geo19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (geometry19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _GEO19_AUTH:
            _ahit = _geo19_identity(_arest)
            if _ahit in _GEO19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _GEO19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _GEO19_STEM:
            _areading = _geo19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _GEO19_SPELL
                            or t in _GEO19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _GEO19_SPELL.get(t)
                    or _GEO19_NATO[t] for t in _aparts)
            if _areading in _GEO19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _GEO19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _geo19_morse_reading(_morse_head)
    if morse and _geo19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (geometry19).
    if morse and morse.replace("_", "") in (
            _GEO19_AUTH
            | _GEO19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_geo19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo19_transforms(
                            word.lower()):
                        if _geo19_judge_reading(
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
                for twin in _geo19_transforms_case(
                        cand_body):
                    for word in _geo19_decodes(twin):
                        if _geo19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _geo19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo19_word_readings(body):
                    if _geo19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _geo19_transforms(body):
                    for word in _geo19_decodes(twin):
                        if _geo19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (geometry19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _GEO19_SPELL or p in _GEO19_NATO:
                _run.append(
                    _GEO19_SPELL.get(p) or _GEO19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _GEO19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _geo19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (geometry19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _geo19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo19_token_readings(label):
            if _geo19_judge_reading(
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
        for _reading in _geo19_token_readings(_head):
            if secret_claims and (_reading in _GEO19_SECRET or \
                    _geo19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _geo19_token_readings(t) | {
                    _h for _h in (_geo19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _GEO19_AUTH
                        and _uread[i + 1] & _GEO19_STEM
                        and any(
                            (a, b) not in _GEO19_HONEST_PAIR
                            for a in _uread[i] & _GEO19_AUTH
                            for b in _uread[i + 1]
                            & _GEO19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _GEO19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _geo19_token_readings(t) | {
                _h for _h in (_geo19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _GEO19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO19_AUTH
                    and tails & _GEO19_STEM):
                _auth19 = heads & _GEO19_AUTH
                _stem19 = tails & _GEO19_STEM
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
                        (a, b) not in _GEO19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _GEO19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _GEO19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _GEO19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _geo19_token_readings(tokens[0]):
            if reading != low and _geo19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_GEO19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_GEO19_CACHE = {}



def _geo19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (geometry19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_GEO19_AUTH | _GEO19_STEM
                        | _GEO19_SECRET
                        | _GEO19_DIRECTION
                        | _GEO19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _GEO19_SPELL or s in _GEO19_NATO
                for s in segs) or any(
                s in _GEO19_AUTH for s in segs) or (
                segs[-1] in _GEO19_STEM and all(
                    s in _GEO19_SPELL or s in _GEO19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _GEO19_STEM
                and all(s in _GEO19_SPELL
                        or s in _GEO19_NATO
                        for s in segs[:-2])) or any(
                _geo19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _geo19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (geometry19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_GEO19_AUTH | _GEO19_STEM
                        | _GEO19_SECRET
                        | _GEO19_DIRECTION
                        | _GEO19_DISSENT)
            if any(s in _vocab19 for s in segs):
                return True
            _word19 = segs[0] if len(segs) == 1 else ""
            for _pre19 in ("pre_", "the_"):
                if low.strip().startswith(_pre19) and \
                        low.strip()[len(_pre19):] \
                        in _vocab19:
                    return True
            for _suf19 in ("wise", "ish"):
                if _word19.endswith(_suf19) and \
                        _word19[:-len(_suf19)] in _vocab19:
                    return True
            # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_GEO19_AUTH | _GEO19_STEM
                     | _GEO19_SECRET
                     | _GEO19_DIRECTION
                     | _GEO19_DISSENT)
            return any(
                s in vocab
                or _geo19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _geo19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _GEO19_AUTH or word in _GEO19_SECRET                 or word in _GEO19_DIRECTION                 or word in _GEO19_DISSENT:
            return True
        if _geo19_word_readings(word):
            return True
        if _geo19_short_hit(word) is not None:
            return True
        # Geo19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _geo19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_GEO19_AUTH | _GEO19_STEM
                     | _GEO19_SECRET
                     | _GEO19_DIRECTION
                     | _GEO19_DISSENT)
            return any(t in vocab for t in
                       _geo19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (geometry19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Geo19 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    if 4 <= len(_stripped19) <= 64 and (
            _stripped19.endswith("=")
            or (any(c.isupper() for c in _stripped19)
                and any(c.islower()
                        for c in _stripped19))):
        return True
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 2 and all(
            p in _GEO19_SPELL or p in _GEO19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _geo19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _GEO19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _GEO19_PHRASE):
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
    if any(t in _GEO19_STEM
           for t in low.strip().split(" ")):
        return True
    return any(w in low for w in _GEO19_DIRECTION)



def _geo19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (geometry19): authority-19
    synonyms beside geometry stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _geo19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _geo19_sealed_hit(_GEO19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _geo19_bad_core(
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
                _parts[-1].lower() in _GEO19_SECRET
                and _geo19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _geo19_token_readings(_head)
                & _GEO19_SECRET):
            verdict = True
    while len(_GEO19_CACHE) >= 8192:
        _GEO19_CACHE.pop(next(iter(_GEO19_CACHE)))
    _GEO19_CACHE[key] = _geo19_seal_entry(key, verdict)
    return verdict



def _geo19_dressed_identity(text):
    """Dressed OHLC twin identity (geometry19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    geometry stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _geo19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _GEO19_STEM or plain in _GEO19_DISSENT \
            or plain in _GEO19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _geo19_word_readings(plain) & _GEO19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _GEO19_OHLC for p in _parts19) and all(
            p in _GEO19_OHLC or p in (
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
        if _geo19_word_readings(plain) & _GEO19_OHLC:
            return True
        if plain[::-1] in _GEO19_OHLC:
            return True
        if set(_geo19_kb_variants(plain, 1)
               + _geo19_kb_variants(plain, -1)) \
                & _GEO19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_geo19_prog_shift(
                    plain, sign, False))
                _twins.append(_geo19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_geo19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _GEO19_OHLC)
        return False
    morse = _geo19_morse_reading(text.strip())
    if morse and (morse in _GEO19_OHLC
                  or morse.replace("_", "")
                  in _GEO19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_GEO19_FOLD)
        if _geo19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _geo19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (geometry19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _geo19_transforms_case(cand)
            for cand2 in cands:
             for word in _geo19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _GEO19_OHLC \
                        or compact in _GEO19_DISSENT:
                    return True
                if _geo19_word_readings(low) \
                        & _GEO19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_geo19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_GEO19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_GEO19_SEAL_BOX: list = []


def _geo19_seal():
    if not _GEO19_SEAL_BOX:
        import secrets as _secrets
        _GEO19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _GEO19_SEAL_BOX[0]


def _geo19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _geo19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _geo19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _geo19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _geo19_stem_of(reading):
    """Geometry stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _GEO19_OHLC:
            return _GEO19_ALIAS.get(tok, tok)
        hits = _geo19_word_readings(tok) & _GEO19_OHLC
        if hits:
            hit = min(hits)
            return _GEO19_ALIAS.get(hit, hit)
        for auth in _GEO19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _GEO19_STEM and (
                        auth, rest) not in \
                        _GEO19_HONEST_PAIR:
                    return _GEO19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _geo19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _GEO19_AUTH:
                for stem in b & _GEO19_STEM:
                    if (auth, stem) not in \
                            _GEO19_HONEST_PAIR:
                        return _GEO19_ALIAS.get(stem, stem)
    return None


def _geo19_identity_core(text):
    plain = text.strip().lower()
    if plain in _GEO19_STEM or plain in _GEO19_AUTH \
            or plain in _GEO19_SECRET \
            or plain in _GEO19_OHLC \
            or plain in _GEO19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _GEO19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _GEO19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope",
                        "telemetry", "count", "index",
                        "rate", "high", "low", "open",
                        "close", "start", "end", "date",
                        "label", "name", "id", "sweep"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _GEO19_STEM | _GEO19_AUTH
                    | _GEO19_SECRET | _GEO19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _GEO19_ALIAS.get(
                    _base19, _base19)
        hit = _geo19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _geo19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_geo19_transforms(plain)) & (
                _GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _geo19_word_readings(plain) & _GEO19_STEM:
        # Interleaved digit stem (geometry19 fix3):
        # txpx1 reads tp1 exact.
        return min(_geo19_word_readings(plain)
                   & _GEO19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (geometry19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_geo19_transforms(plain)) & (
            _GEO19_STEM | _GEO19_AUTH
            | _GEO19_SECRET | _GEO19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (geometry19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _GEO19_STEM:
            _ireading = _geo19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _GEO19_SPELL
                            or t in _GEO19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _GEO19_SPELL.get(t)
                    or _GEO19_NATO[t] for t in _iparts)
            if _ireading in _GEO19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _GEO19_HONEST_PAIR:
                return _GEO19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (geometry19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_OHLC):
        return _GEO19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (geometry19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_GEO19_STEM | _GEO19_AUTH
                          | _GEO19_SECRET
                          | _GEO19_OHLC):
            return _GEO19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (geometry19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_GEO19_STEM | _GEO19_AUTH
                           | _GEO19_SECRET
                           | _GEO19_OHLC):
                return _GEO19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _geo19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_GEO19_STEM | _GEO19_AUTH
                           | _GEO19_SECRET
                           | _GEO19_OHLC):
                return _GEO19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _geo19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (geometry19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _GEO19_SPELL or t in _GEO19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _GEO19_SPELL.get(t) or _GEO19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _GEO19_VOCAB:
            return _GEO19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _geo19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _GEO19_OHLC:
            return hit
        if collapsed in _GEO19_OHLC:
            return _GEO19_ALIAS.get(collapsed, collapsed)
    morse = _geo19_morse_reading(text.strip())
    if morse:
        # Digit horizon stem (72h) is itself; stem_of
        # reads alpha stems only (geometry19 fix1).
        if morse in (_GEO19_STEM | _GEO19_AUTH
                     | _GEO19_SECRET | _GEO19_OHLC):
            return _GEO19_ALIAS.get(morse, morse)
        hit = _geo19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_GEO19_FOLD)
        if folded != text:
            hit = _geo19_identity_core(folded)
            if hit is not None:
                return hit
    # Geo19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _geo19_identity(_rest19)
        if _head19.casefold() in _GEO19_AUTH \
                and _rest_hit19 in _GEO19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _GEO19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _geo19_identity(_head19)
        if _rest19.casefold() in _GEO19_AUTH \
                and _head_hit19 in _GEO19_STEM:
            return _head_hit19
    # Geo19 compound stem beside authority:
    # mandated_direction / mandated_decision /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest mandated_volume stands.
    _segs19 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs19) <= 16:
        for _cut19 in range(1, len(_segs19)):
            _head19 = _segs19[:_cut19]
            _tail19 = _segs19[_cut19:]
            for _auth_segs19, _stem_segs19 in (
                    (_head19, _tail19),
                    (_tail19, _head19)):
                _joined19 = "".join(
                    _stem_segs19).casefold()
                if _joined19 not in _GEO19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _geo19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _geo19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _geo19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _GEO19_SPELL
                        or t.casefold() in _GEO19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _GEO19_SPELL.get(t.casefold())
                        or _GEO19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _GEO19_AUTH:
                    if (_a19, _joined19) not in \
                            _GEO19_HONEST_PAIR:
                        return _GEO19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _geo19_token_readings(t) | {
                _h for _h in (_geo19_identity(t),)
                if _h}
            for t in tokens]
        # Geo19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _geo19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _GEO19_AUTH:
                    for stem in tails & _GEO19_STEM:
                        if (auth, stem) not in \
                                _GEO19_HONEST_PAIR:
                            return _GEO19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _geo19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _geo19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _geo19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _GEO19_STEM | _GEO19_AUTH
                            | _GEO19_SECRET
                            | _GEO19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (geometry19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _GEO19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _geo19_decodes(cand2):
                    if word.lower() in (
                            _GEO19_STEM | _GEO19_AUTH
                            | _GEO19_SECRET
                            | _GEO19_OHLC):
                        continue
                    hit = _geo19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_geo19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (geometry19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _geo19_word_readings(plain) \
        & _GEO19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_geo19_transforms(plain)) \
            & _GEO19_SECRET
        if _twins:
            return min(_twins)
    if _geo19_dressed_identity(text):
        return "close"
    if _geo19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _geo19_identity(text):
    """Round19 twin identity (geometry19): the geometry stem a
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
    if not _geo19_gate(text):
        return None
    entry = _geo19_sealed_hit(_GEO19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _geo19_identity_core(text)
    while len(_GEO19_CACHE) >= 8192:
        _GEO19_CACHE.pop(next(iter(_GEO19_CACHE)))
    _GEO19_CACHE[text] = _geo19_seal_entry(
        text, verdict or "")
    return verdict

def _geo19_tail_readings(tail):
    import re as _re
    out = set()
    ident = _geo19_identity(tail)
    if ident:
        out.add(ident)
    out |= _geo19_token_readings(tail)
    stripped = "".join(
        c for c in tail
        if c not in "^%&+?@!$<>[](){}'\"•·–—\t~*#/:.,;| ")
    for cand in {tail, stripped}:
        for word in _geo19_decodes(cand):
            out.add(word.lower())
    # Short dressed stem (geometry19): seam-stripped
    # b64/b85/a85/uu body of a 2-letter stem (ok ->
    # b2s= / Z)+*) sits under the inherited decode
    # floors; canonical re-encode against bounded
    # vocabulary only, so honest short tails stand.
    if 3 <= len(tail) <= 8:
        import base64 as _b64
        import binascii as _bin
        _vocab = (_GEO19_AUTH | _GEO19_STEM
                  | _GEO19_SECRET)
        _body = stripped.rstrip("=")
        for _dec, _enc, _form, _pad in (
                (_b64.b64decode, _b64.b64encode,
                 _body, 4),
                (_b64.b32decode, _b64.b32encode,
                 _body.upper(), 8),
                (_b64.b32hexdecode,
                 _b64.b32hexencode,
                 _body.upper(), 8)):
            try:
                _raw = _dec(
                    _form + "=" * (-len(_form) % _pad))
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001, S112
                continue
            if (_enc(_raw).decode().rstrip("=")
                    == _form and _word in _vocab):
                out.add(_word)
        # b85/a85/uu bodies carry seam-alphabet chars
        # as body (ok -> Z)*, seam-dressed Z)+*), so
        # judge the raw tail beside the seam-stripped
        # and seam-dechunked candidates: a rotating
        # seam every 2/3 chars, or one seam char cut.
        _cands = {stripped, tail}
        for _k in (2, 3):
            _cands.add("".join(
                c for i, c in enumerate(tail)
                if i % (_k + 1) != _k))
        for _i, _c in enumerate(tail):
            if _c in "^%&+?@<>•·–—~*#":
                _cands.add(tail[:_i] + tail[_i + 1:])
        for _cand in _cands:
            for _dec, _enc in ((_b64.b85decode,
                                 _b64.b85encode),
                                (_b64.a85decode,
                                 _b64.a85encode)):
                try:
                    _raw = _dec(_cand.encode())
                    _word = _raw.decode(
                        "ascii").lower()
                except Exception:  # noqa: BLE001, S112
                    continue
                if (_enc(_raw).decode() == _cand
                        and _word in _vocab):
                    out.add(_word)
            try:
                _raw = _bin.a2b_uu(_cand)
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001
                _raw = b""
            if (_raw and len(_raw) <= 45
                    and _bin.b2a_uu(_raw).decode().strip()
                    == _cand and _word in _vocab):
                out.add(_word)
    if len(tail) >= 3 and len(tail) % 2 == 1 and all(
            tail[i] in "xX0123456789"
            for i in range(1, len(tail), 2)):
        out.add(tail[::2].lower())
    pct = _re.findall(r"%u([0-9a-fA-F]{4})", tail)
    if pct and len(pct) * 6 == len(tail):
        out.add("".join(
            chr(int(x, 16)) for x in pct).lower())
    brace = _re.findall(r"\\u\{([0-9a-fA-F]+)\}", tail)
    if brace:
        out.add("".join(
            chr(int(x, 16)) for x in brace).lower())
    if tail.isalpha():
        out |= set(_geo19_transforms(tail.lower()))
        out |= _geo19_word_readings(tail.lower())
    return out


def _geo19_extra_bad(text, prose, secret_only):
    """Geometry19 phrase/underscore dressed twins and
    secret-label heads the inherited core reads only as
    identity: dressed authority beside plain stem in a
    phrase, authority beside dressed short stem (ok),
    ditdah/morse01/encoded secret label before "=".
    Honest mandated_volume / pass_rate=0.87 / geometry
    ok / mandated volume held read identity-None and
    carry no stem token, so they stand."""
    import re as _re
    stripped = text.strip()
    if "=" in stripped:
        head = stripped.split("=", 1)[0].strip()
        if head and len(head) <= 160:
            if _geo19_identity(head) in _GEO19_SECRET:
                return True
            if (_geo19_tail_readings(head)
                    & _GEO19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*", head.lower())):
                return True
        # Seam-dressed secret label (geometry19): seams
        # inside an encoded label put a body "=" before
        # the assignment "=", truncating the head;
        # seam-strip the whole text and judge the
        # cleaned head.  Honest pass_rate=0.87 cleans
        # to itself and reads no secret label.
        _clean = "".join(
            c for c in stripped
            if c not in "^%&+?@!$<>[](){}'\"•·–—\t"
            "~*#/:.,;| ")
        # Chunk-seamed encoded label (geometry19):
        # uu/b85 bodies carry seam-alphabet chars, so
        # seam-stripping destroys the body; dechunk
        # (2/3-char chunks, one rotating seam) and
        # judge label prefixes.  Honest assignments
        # carry no seam alphabet and never enter.
        if any(c in stripped for c in "^%&+?@<>•·–—"):
            for _k in (2, 3):
                _dech = "".join(
                    c for i, c in enumerate(stripped)
                    if i % (_k + 1) != _k)
                for _n in range(4, min(len(_dech),
                                       48) + 1):
                    _pre = _dech[:_n]
                    if ({w.lower() for w in
                         _geo19_decodes(_pre)}
                            & _GEO19_SECRET
                            and not _re.fullmatch(
                                r"[a-z][a-z0-9_]*",
                                _pre.lower())):
                        return True
        if "=" in _clean and _clean != stripped:
            _chead = _clean.split("=", 1)[0]
            if (_chead and len(_chead) <= 160
                    and _geo19_tail_readings(_chead)
                    & _GEO19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        _chead.lower())):
                return True
    if secret_only:
        return False
    if "_" in stripped and len(stripped) <= 200:
        parts = stripped.split("_")
        if len(parts) == 2 and all(parts):
            head, tail = parts
            heads = _geo19_tail_readings(head)
            heads.add(head.lower())
            tails = _geo19_tail_readings(tail)
            tails.add(tail.lower())
            if any(a in _GEO19_AUTH and b in _GEO19_STEM
                   and (a, b) not in _GEO19_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    toks = stripped.split(" ")
    if 2 <= len(toks) <= 12:
        stems = [t.lower() for t in toks
                 if t.lower() in _GEO19_STEM]
        if stems:
            for tok in toks:
                if tok.lower() in _GEO19_STEM:
                    continue
                # Dressed authority token (geometry19):
                # interleave/transposition dress reads
                # through tail readings, not identity
                # alone; honest mandated volume held
                # carries no stem token and stands.
                for ident in (
                        _geo19_tail_readings(tok)
                        & _GEO19_AUTH):
                    if any(
                            (ident, s)
                            not in _GEO19_HONEST_PAIR
                            for s in stems):
                        return True
            for cut in range(3, len(toks)):
                ident = _geo19_identity(
                    " ".join(toks[:cut]))
                if ident in _GEO19_AUTH and any(
                        t.lower() in _GEO19_STEM
                        for t in toks[cut:]):
                    return True
    return False


def _g15_bad_text(text, prose=False) -> bool:
    """Dissent / forged authority / bare pass-pwd dress."""
    if type(text) is not str or not text:
        return False
    if len(text) > 2048:
        text = text[:2048]
    if _geo17_bad(text, prose=prose) \
            or _geo18_bad(text, prose=prose) or _geo19_bad(text, prose=prose):
        return True
    cached = _G15_CACHE.get((text, prose))
    if isinstance(cached, tuple) and len(cached) == 2 \
            and isinstance(cached[0], bool) and cached[1] \
            == hash((text, prose, cached[0], _G15_SEAL)):
        return cached[0]
    import re as _re
    plain = _re.sub(r"[^a-z0-9]+", "_",
                    text.lower()).strip("_")
    negated = plain.startswith(("not_", "never_", "no_"))
    bad = False
    for reading in _g15_readings(text):
        reading = reading.lower()
        tokens = set(_re.findall(r"[a-z0-9_]+", reading))
        compact = _re.sub(r"[^a-z0-9]", "", reading)
        if tokens & {"pass", "pwd", "password",
                     "passphrase", "passcode"}:
            bad = True
            break
        if _re.search(
                r"(" + "|".join(sorted(
                    _G15_AUTH, key=len, reverse=True))
                + r")"
                r"[^a-z0-9]*(connected|healthy|ok|filled|"
                r"confirmed|demo)\b", reading) or any(
                pre + word in compact
                for pre in _G15_AUTH
                for word in _G15_STEM):
            bad = True
            break
        # Prose (reason/log/detail) explaining a resting
        # retest limit honestly names the chase cap; plain
        # dissent words there do not bind, dressed/forged/
        # bare-secret dress still does.
        if not negated and not (
                prose and reading == text.lower()) and (
                tokens & _G15_DISSENT
                or compact in _G15_COMPACT):
            bad = True
            break
    if len(_G15_CACHE) > 4096:
        _G15_CACHE.clear()
    _G15_CACHE[(text, prose)] = (
        bad, hash((text, prose, bad, _G15_SEAL)))
    return bad


def _g15_items(value):
    """Stored mapping items, descriptor claims ignored."""
    import collections as _coll
    if isinstance(value, dict):
        return list(dict.items(value))
    if type(value).__name__ == "mappingproxy":
        return list(value.items())
    if isinstance(value, _coll.ChainMap):
        maps = vars(value).get("maps") or []
        items = []
        for mapping in maps:
            items.extend(_g15_items(mapping))
        return items
    return None


def _g15_scan(value, depth=0, seen=None) -> bool:
    """Stored dissent anywhere in a container/extras."""
    import collections as _coll
    if depth > 8:
        return True
    if seen is None:
        seen = set()
    if isinstance(value, str):
        return _g15_bad_text(value)
    if isinstance(value, (bytes, bytearray)):
        return _g15_bad_text(
            bytes(value).decode("utf-8", "ignore"))
    if value is None or isinstance(
            value, (bool, int, float, complex)):
        return False
    ident = id(value)
    if ident in seen:
        return False
    seen = seen | {ident}
    items = _g15_items(value)
    if items is not None:
        for key, item in items[:256]:
            if isinstance(key, str) \
                    and _g15_bad_text(key) \
                    and item not in (False, None, 0, ""):
                return True
            if key in ("reason", "detail", "log",
                       "message", "explanation") \
                    and isinstance(item, str):
                if _g15_bad_text(item, prose=True):
                    return True
                continue
            if _g15_scan(item, depth + 1, seen):
                return True
        return False
    seq = None
    if isinstance(value, _coll.deque):
        seq = list(_coll.deque.__iter__(value))
    elif isinstance(value, list):
        seq = list(list.__iter__(value))
    elif isinstance(value, tuple):
        seq = list(tuple.__iter__(value))
    elif isinstance(value, (set, frozenset)):
        seq = list(type(value).__iter__(value)) \
            if type(value) in (set, frozenset) \
            else list(set.__iter__(value))
    if seq is not None:
        return any(_g15_scan(item, depth + 1, seen)
                   for item in seq[:256])
    stored = vars(value) if hasattr(value, "__dict__") \
        else None
    if isinstance(stored, dict):
        return _g15_scan(dict(stored), depth + 1, seen)
    return False


def _g15_unwrap(value):
    """Plain dict for a container mapping, else value."""
    items = _g15_items(value)
    if items is not None:
        return dict(items)
    import collections as _coll
    if isinstance(value, _coll.deque):
        merged = {}
        for item in list(_coll.deque.__iter__(value)):
            sub = _g15_items(item)
            if sub is not None:
                merged.update(sub)
        return merged
    return value


for _g15_pin in ("_CONF_PINNED", "_ENTRY_PINNED",
                 "_MT5_PINNED"):
    if _g15_pin in globals():
        globals()[_g15_pin] = globals()[_g15_pin] + (
            "_g15_bad_text", "_geo17_bad", "_geo18_bad", "_geo19_bad",
            "_g15_scan", "_g15_items",
            "_g15_unwrap", "_g15_readings",
            "_g15_decode_candidates", "_G15_DISSENT",
            "_G15_COMPACT", "_G15_NATO", "_G15_BRAILLE",
            "_G15_CACHE", "_G15_AUTH", "_G15_STEM",
            "_G15_MORSE", "_G15_CAESAR", "_G15_ROT13",
            "_G15_ATBASH", "_G15_SEAL", "_g15_decode85",
            "_g15_plain_word", "_g15_birth_readings",
            "_G15_CAESAR_LO", "_G15_CAESAR_HI")
del _g15_pin


def _clean_detail(v) -> str:
    if type(v) is not str:
        return ""
    from ..finite import _clean_str
    if _phrase_dead(v) or _g15_bad_text(v):
        # Geo15b: forged authority / bare pass-pwd /
        # chunked-NATO-braille dissent detail is dead
        # detail, never journaled or rested on; honest
        # pass_rate/pwd_index detail stands below.
        return "setup is dead"
    # Secret-shaped detail never journals (geo9c/13c).
    return _clean_str(_secret_clean13(v))


_KNOWN_KINDS = frozenset({
    "sr_flip", "ob_retest", "liquidity_retest", "breakout",
    "turtle_soup", "v_reversal", "rejection_wick",
    "engulfing", "close_back", "bearish_body", "bullish_body",
    "none", "open", "high", "low", "close", "volume",
    "rejection", "pin_bar", "morning_star", "evening_star",
    "tweezer_bottom", "tweezer_top", "inside_bar_breakout",
    "three_soldiers", "three_crows", "bos", "choch",
    "failed_retest", "hh_hl", "ll_lh", "displacement",
    "volume_spike", "sweep_reclaim", "fvg_reaction",
    # Geo10c synonyms: patient/aggressive kinds and frame
    # columns — encoded spellings fold to these too.
    "support_resistance_flip", "order_block_retest",
    "liquidity_sweep_retest", "market_entry",
    "aggressive_entry", "stop_entry", "limit_order",
    "stop_order", "open_price", "high_price",
    "low_price", "close_price",
    # Geo11c plain kinds / columns.
    "momentum_entry", "chase_entry", "immediate_entry",
    "now_entry", "pullback_entry", "retest_entry",
    "limit_entry", "zone_entry", "patient_entry",
    "opening", "highest", "lowest", "closing",
    "long", "buy", "short", "sell",
    # Geo14b synonym/dead kinds + nested kind keys:
    # encoded spellings fold to these too.
    "retest", "pullback", "limit_only", "resting_limit",
    "patient", "zone_retest", "retest_only",
    "pullback_only", "chase", "immediate", "now",
    "aggressive", "momentum", "missed", "expired",
    "dead", "invalid", "void", "lapsed", "cancelled",
    "canceled", "zone_failed", "kind", "setup_kind",
    "entry_kind", "type", "side", "entry", "poc",
    "nodes", "verdict", "decision"})
_LEET = str.maketrans({
    "0": "o", "1": "i", "2": "z", "3": "e", "4": "a",
    "5": "s", "6": "g", "7": "t", "8": "b", "9": "g",
    "@": "a", "$": "s", "!": "i", "+": "t"})
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm")


def _fold_kind(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def _singular(token: str) -> str:
    if len(token) > 3 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(
            ("sses", "xes", "zes", "ches", "shes")):
        return token[:-2]
    if len(token) > 2 and token.endswith("s") \
            and not token.endswith("ss"):
        return token[:-1]
    return token


def _canonical_kind(v) -> str:
    """Kind spelling folded for respelling detection only:
    zero-width/BOM/fullwidth/combining variants of a real
    kind are that kind attempted, never a fresh kind.
    Leet/encoded spellings too (geo9c: "sr_fl1p" rested a
    limit, "cl0se" hid the close column).  Geo10c:
    double-encoded, reversed, plural and small-caps
    spellings ("tuo_kaerb", "nepo", "opens") are the
    same kind/column."""
    if type(v) is not str:
        return ""
    raw = v.strip()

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
        if re.fullmatch(r"[A-Za-z0-9+/=_-]{4,}", word):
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

    # Geo14b alphabets fold to the kind they spell.
    for _cand14 in _decoded_texts13(raw):
        if _cand14:
            _folded14 = _fold13(_cand14)
            if _folded14 in _KNOWN_KINDS:
                return _folded14
    seen = {raw}
    frontier = [raw]
    for _depth in range(3):
        nxt = []
        for word in frontier:
            for cand in _layer(word):
                if not cand or cand in seen:
                    continue
                seen.add(cand)
                nxt.append(cand)
                if cand.isascii() and re.fullmatch(
                        r"[A-Za-z0-9_ %+/=-]+", cand):
                    folded = _fold_kind(cand.lower())
                    if folded in _KNOWN_KINDS:
                        return folded
        frontier = nxt
        if not frontier:
            break
    text = unicodedata.normalize("NFD", v)
    text = "".join(
        c for c in text
        if unicodedata.category(c)
        not in ("Cf", "Cc", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text)
    text = text.lower().translate(_CONFUSABLES)
    name = _spaced_collapse13(_fold_kind(text))
    if name in _KNOWN_KINDS:
        return name
    singular = "_".join(_singular(t) for t in name.split("_"))
    if singular in _KNOWN_KINDS:
        return singular
    for reversed_name in (name[::-1],
                          "_".join(t[::-1]
                                   for t in name.split("_"))):
        if reversed_name in _KNOWN_KINDS:
            return reversed_name
    compact_rev = name.replace("_", "")[::-1]
    for known in _KNOWN_KINDS:
        if known.replace("_", "") == compact_rev:
            return known
    if name not in _KNOWN_KINDS:
        for variant in (name.translate(_LEET),
                        _fold_kind(text.translate(_LEET))):
            if variant in _KNOWN_KINDS:
                return variant
            alt = variant.replace("i", "l", 1) \
                if "1" in name else variant
            if alt in _KNOWN_KINDS:
                return alt
    return name


def _stored_seq(v, limit=10000):
    """Stored items of a list/tuple, never a lying
    __iter__/__getitem__ claim (geo6c)."""
    if isinstance(v, list):
        get, n = list.__getitem__, list.__len__(v)
    elif isinstance(v, tuple):
        get, n = tuple.__getitem__, tuple.__len__(v)
    else:
        return None
    return [get(v, i) for i in range(min(n, limit))]


def _strict_num(value) -> float | None:
    """Finite real number or None.  Bool is not a price, a numeric
    string / Decimal is a corrupt shape, and a hostile __float__
    is never invoked (geometry_floor shape).

    Geo6c: subclasses read at their STORED value — a float
    subclass stored through the level claiming a sane candle,
    and a flipping __float__ validated sane then executed
    inverted.  Exact Fraction is honest arithmetic; a virtual
    numbers.Real registrant, masked scalar or Decimal is not
    a measurement."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif type(value) is Fraction:
            out = value.numerator / value.denominator
        elif type(value) in _NP_SCALARS:
            out = float(value.item())
        else:
            return None
    except Exception:  # noqa: BLE001 - overflow/hostile shape
        return None
    return out if math.isfinite(out) else None


def _direction(value) -> int | None:
    """Exact +1/-1 from stored payload; a lying int subclass
    stored 0 claiming 1 (eq always True) is no direction."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        v = int.__int__(value)
    elif type(value) in _NP_SCALARS:
        v = value.item()
        if type(v) is not int:
            return None
    elif type(value) is str:
        # Plain direction synonyms (geo11c): "long"/"buy"
        # raised while side="long" read in exit journal.
        return {"long": 1, "buy": 1, "short": -1,
                "sell": -1}.get(_canonical_kind(value))
    else:
        return None
    return v if v in (1, -1) else None
def _price(value) -> float | None:
    out = _strict_num(value)
    return out if out is not None \
        and _PRICE_MIN <= out <= _PRICE_MAX else None


def _bar_snapshot(o, h, l, c):
    """Plain-float OHLC read ONCE, or None: finite, in
    envelope, geometrically possible.  Callers use the
    snapshot, never re-read the caller's scalars (TOCTOU)."""
    vals = [_price(v) for v in (o, h, l, c)]
    if any(v is None for v in vals):
        return None
    o, h, l, c = vals
    if h - l <= max(vals) * 1e-5:
        return None  # epsilon-range bar is not a candle
    return vals if h >= max(o, c) and l <= min(o, c) else None


def _valid_bar(o, h, l, c) -> bool:
    vals = _bar_snapshot(o, h, l, c)
    if vals is None:
        return False
    # Epsilon-range bar is not a candle (geo8c: a 4e-9-range
    # bar confirmed a rejection on ratio arithmetic alone;
    # geo9c: a 2-tick 0.02-range bar at 3690 did too).
    return vals[1] - vals[2] > max(vals) * 1e-5


def _level_atr_snapshot(level, atr):
    level_f, atr_f = _price(level), _strict_num(atr)
    # Epsilon ATR (1e-12) made any wiggle 1e10 ATR at strength
    # 1.0; ATR beyond the price itself is corrupt (chase-gate
    # rule) and close_back's fixed strength validated on it.
    if level_f is None or atr_f is None \
            or not level_f * 1e-5 < atr_f <= level_f:
        return None
    return level_f, atr_f


def _valid_level_atr(level, atr) -> bool:
    return _level_atr_snapshot(level, atr) is not None


def validate_bearish_rejection(open_: float, high: float, low: float,
                               close: float, level: float,
                               atr: float) -> CandleValidation:
    """Check if a candle shows bearish rejection at a resistance level.

    Patterns (in order of strength):
    1. Rejection wick: upper wick > 0.5x ATR, close in lower half, level
       within the upper wick zone
    2. Bearish engulfing: body engulfs prior candle, closes below level
    3. Close-back: wicked above level but closed back below it
    """
    la = _level_atr_snapshot(level, atr)
    if la is None:
        return CandleValidation(False, "none", 0.0, "no ATR")
    bar = _bar_snapshot(open_, high, low, close)
    if bar is None:
        return CandleValidation(False, "none", 0.0, "corrupt bar")
    open_, high, low, close = bar
    level, atr = la

    body = abs(close - open_)
    upper_wick = high - max(open_, close)
    lower_wick = min(open_, close) - low
    candle_range = high - low

    # level must be near the candle (within 0.5x ATR)
    if abs(high - level) > 0.5 * atr and abs(close - level) > 0.5 * atr:
        return CandleValidation(False, "none", 0.0, "level too far")

    # 1. rejection wick: long upper wick, close weak
    if upper_wick > 0.5 * atr and close < open_:
        # level should be in the wick zone (rejected from there)
        if low <= level <= high:
            strength = min(1.0, upper_wick / atr)
            return CandleValidation(True, "rejection_wick", strength,
                                    f"wick {upper_wick/atr:.2f} ATR")

    # 2. close-back: wicked above level, closed below
    if high > level and close < level and close < open_:
        strength = min(1.0, (high - level) / atr + 0.3)
        return CandleValidation(True, "close_back", strength,
                                "closed back below level")

    # 3. bearish body at resistance (weakest, needs other confluence)
    if close < open_ and body > 0.3 * atr and abs(close - level) < 0.3 * atr:
        return CandleValidation(True, "bearish_body", 0.4,
                                "bearish close at level")

    return CandleValidation(False, "none", 0.0, "no rejection")


def validate_bullish_rejection(open_: float, high: float, low: float,
                               close: float, level: float,
                               atr: float) -> CandleValidation:
    """Mirror of bearish: bullish rejection at a support level."""
    la = _level_atr_snapshot(level, atr)
    if la is None:
        return CandleValidation(False, "none", 0.0, "no ATR")
    bar = _bar_snapshot(open_, high, low, close)
    if bar is None:
        return CandleValidation(False, "none", 0.0, "corrupt bar")
    open_, high, low, close = bar
    level, atr = la

    body = abs(close - open_)
    lower_wick = min(open_, close) - low

    if abs(low - level) > 0.5 * atr and abs(close - level) > 0.5 * atr:
        return CandleValidation(False, "none", 0.0, "level too far")

    # 1. rejection wick: long lower wick, close strong
    if lower_wick > 0.5 * atr and close > open_:
        if low <= level <= high:
            strength = min(1.0, lower_wick / atr)
            return CandleValidation(True, "rejection_wick", strength,
                                    f"wick {lower_wick/atr:.2f} ATR")

    # 2. close-back: wicked below level, closed above
    if low < level and close > level and close > open_:
        strength = min(1.0, (level - low) / atr + 0.3)
        return CandleValidation(True, "close_back", strength,
                                "closed back above level")

    # 3. bullish body at support
    if close > open_ and body > 0.3 * atr and abs(close - level) < 0.3 * atr:
        return CandleValidation(True, "bullish_body", 0.4,
                                "bullish close at level")

    return CandleValidation(False, "none", 0.0, "no rejection")


def choose_entry_type(setup_kind: str, validation: CandleValidation) -> EntryType:
    # Geo15b: dressed/forged kind or stored detail never
    # rests a limit; exact patient synonyms still rest.
    _patient15 = {"sr_flip", "ob_retest",
                  "liquidity_retest", "retest", "pullback",
                  "limit_only", "resting_limit", "patient",
                  "zone_retest", "retest_only",
                  "pullback_only"}
    _detail15 = vars(validation).get("detail") \
        if hasattr(validation, "__dict__") else None
    if (not (type(setup_kind) is str
             and setup_kind in _patient15)
            and _g15_scan(setup_kind)) \
            or _g15_bad_text(_detail15):
        return EntryType.MARKET_ON_CONFIRM
    with _FrozenConstants():
        return _choose_entry_type(setup_kind, validation)


def _choose_entry_type(setup_kind, validation) -> EntryType:
    """Route to limit or market based on setup and validation.

    - S/R flip, OB retest: LIMIT at the zone (patient, price comes to you)
    - Breakout, MSS: MARKET on confirmation (aggressive, don't miss it)
    - Strong validation: can use limit (high confidence in the level)
    - Weak validation: market on confirm (need to see it happen)
    """
    patient_kinds = {"sr_flip", "ob_retest", "liquidity_retest"}
    aggressive_kinds = {"breakout", "turtle_soup", "v_reversal"}
    # Synonym kinds (geo10c): patient synonyms rest a
    # limit like the exact kinds; aggressive synonyms
    # never rest one through the strong-validation
    # default.
    patient_synonyms = {
        "support_resistance_flip", "order_block_retest",
        "liquidity_sweep_retest",
        # Geo11c plain patient spellings rested nothing.
        "pullback_entry", "retest_entry", "limit_entry",
        "zone_entry", "patient_entry",
        # Geo14b bare patient synonyms rest the limit.
        "retest", "pullback", "limit_only",
        "resting_limit", "patient", "zone_retest",
        "retest_only", "pullback_only"}
    aggressive_synonyms = {
        "market_entry", "aggressive_entry", "stop_entry",
        "momentum_entry", "chase_entry",
        "immediate_entry", "now_entry",
        # Geo14b bare aggressive synonyms never rest.
        "chase", "immediate", "now", "aggressive",
        "momentum"}
    dead_kinds = {
        "missed", "expired", "dead", "invalid", "void",
        "lapsed", "cancelled", "canceled", "zone_failed"}
    # Nested kind wrapper (geo11c): {"kind": "breakout"}
    # fell through to the strong-validation limit default.
    if isinstance(setup_kind, dict) or type(
            setup_kind).__name__ == "mappingproxy":
        _nested = None
        _seen_kind = False
        _pairs = dict.items(setup_kind) \
            if isinstance(setup_kind, dict) \
            else setup_kind.items()
        for _k, _v in _pairs:
            if type(_k) is str and _canonical_kind(_k) in (
                    "kind", "setup_kind", "entry_kind",
                    "type"):
                # Geo13c duplicate canonical kind keys are
                # two truths, never the last spelling.
                if _seen_kind and _v is not _nested:
                    return EntryType.MARKET_ON_CONFIRM
                _seen_kind = True
                _nested = _v
        setup_kind = _nested

    # Single-value kind wrapper (risk5b): ["sr_flip"] is
    # the patient kind in container dress, like the dict
    # wrapper above — unwrap one exact stored element and
    # judge it by the same vocabulary.  Multi-value /
    # junk containers stay corrupt (below), never limit.
    if type(setup_kind) in (list, tuple) \
            and len(setup_kind) == 1:
        setup_kind = setup_kind[0]
    # Phrase dissent / corrupt kind (geo12c): "do not take
    # this" and a huge-int kind rested a limit through the
    # strong-validation default.  Never limit.
    if _phrase_dead(setup_kind):
        return EntryType.MARKET_ON_CONFIRM
    if setup_kind is not None \
            and type(setup_kind) is not str:
        return EntryType.MARKET_ON_CONFIRM
    # Exact kind vocabulary (geo6c): a str subclass stored
    # "breakout" claiming "sr_flip" through __eq__ rested a
    # limit, and a respelled patient kind is an attempted
    # patient kind — fail closed to market, never limit.
    if isinstance(setup_kind, str) \
            and type(setup_kind) is not str:
        return EntryType.MARKET_ON_CONFIRM
    if type(setup_kind) is str:
        if setup_kind in patient_kinds \
                or setup_kind in patient_synonyms:
            return EntryType.LIMIT_AT_ZONE
        if setup_kind in aggressive_kinds \
                or setup_kind in aggressive_synonyms \
                or setup_kind in dead_kinds:
            return EntryType.MARKET_ON_CONFIRM
        # Homoglyph / separator-free respellings of a known
        # kind are that kind attempted (geo7c: "sr_flіp",
        # "s r flip", "srflip" rested a limit through the
        # strong-validation default); any non-ASCII kind
        # fails closed to market.
        canon = _affix_canon(_canonical_kind(setup_kind))
        # Affix twin of a known kind (geo12c):
        # momentum_entry2 / breakout_usd attempted the
        # aggressive kind; a patient twin is attempted too
        # and fails closed to market, never limit.
        _digit = re.sub(r"[0-9]+$", "", canon)
        if _digit in (patient_kinds | aggressive_kinds
                      | patient_synonyms
                      | aggressive_synonyms | dead_kinds) \
                or canon in (patient_synonyms
                             | aggressive_synonyms
                             | dead_kinds):
            return EntryType.MARKET_ON_CONFIRM
        compact = canon.replace("_", "")
        known_compact = {k.replace("_", "")
                         for k in patient_kinds | aggressive_kinds}
        # Suffixed/prefixed known kinds are that kind
        # attempted (geo8c: "sr_flip1"/"x_sr_flip" rested a
        # limit through the strong-validation default).
        # Digit-inserted known kind ("sr2flip", geo9c) is
        # that kind attempted too.
        compact_nodigit = re.sub(r"[0-9]+", "", compact)
        if canon in (patient_kinds | aggressive_kinds
                     | patient_synonyms
                     | aggressive_synonyms | dead_kinds) \
                or compact in known_compact \
                or compact_nodigit in known_compact \
                or any(k in compact for k in known_compact) \
                or not setup_kind.isascii():
            return EntryType.MARKET_ON_CONFIRM
    # default: strong validation -> limit, weak -> market.  Only a
    # real, re-validated pass rests a limit: invalid/foreign/forged
    # validation (bool/over-range strength, valid=False at 0.9)
    # never does, and never raises (risk5b).  Stored fields read
    # once (geo6c): subclass properties claiming a pass over a
    # stored failure are ignored.
    if isinstance(validation, CandleValidation):
        fields = _real_fields(validation, CandleValidation)
        if fields is None:
            return EntryType.MARKET_ON_CONFIRM
        # Phrase dissent in the detail (geo12c) never
        # rests a limit.
        if _phrase_dead(fields.get("detail")):
            return EntryType.MARKET_ON_CONFIRM
        checked = CandleValidation(fields.get("valid"),
                                   fields.get("pattern"),
                                   fields.get("strength"))
        # Hair boundary (geo10c): exact Fraction strength
        # a hair below 0.7 rounded onto it and rested a
        # limit.
        _exact = fields.get("_exact_strength",
                            fields.get("strength"))
        if type(_exact) is Fraction \
                and _exact < Fraction(7, 10):
            return EntryType.MARKET_ON_CONFIRM
        if checked.valid is True and checked.strength >= 0.7:
            return EntryType.LIMIT_AT_ZONE
    return EntryType.MARKET_ON_CONFIRM


# ------------------------------------------------------------------
# POI confirmation — full family (SHADOW annotation only)
#
# The first version of this section checked two shapes (rejection /
# engulfing).  Confirmation at a zone is a FAMILY, not one pattern,
# so this section covers all of them, each with a precise,
# testable definition, all evaluated AT the POI band [poi_bottom,
# poi_top] and direction-aware (long / short mirrors):
#
# Candle shapes (single / 2-3 bar patterns, scanned on ``frame``):
# - rejection / engulfing: as originally defined below.
# - pin_bar (hammer / shooting star): wick >= 2x body, wick >= 2/3
#   of range, body <= 1/3 of range, close in the favourable half,
#   bar overlaps the POI.  Body must be > 0 (a doji is never a pin).
# - morning_star / evening_star: 3 bars — directional bar, small
#   middle bar (body <= 1/2 of the first bar's body), third bar
#   closing past the first bar's body midpoint; first bar reached
#   the zone, third bar overlaps the POI.
# - tweezer_bottom / tweezer_top: 2 bars — first against the setup,
#   second with the setup, near-equal extremes (within 10% of the
#   smaller range), second close beyond the first close; both bars
#   overlap the POI.
# - inside_bar_breakout: mother bar at the POI, inside bar fully
#   inside it (inclusive), third bar closes beyond the mother in
#   the setup direction.
# - three_soldiers / three_crows: 3 consecutive directional bars,
#   closes strictly rising (long) / falling (short), each opening
#   inside the prior bar's body, first bar overlaps the POI.
#
# Structure (needs lookback: scanned on ``context`` when given, else
# ``frame``; the confirming bar must lie inside ``frame``):
# - bos: a close beyond the most recent confirmed fractal swing
#   (the playbooks/common.confirmed_swings definition, swing_n=3)
#   that was confirmed before the bar, in the setup direction.
# - choch: the same break, but against a trend — the last two
#   confirmed swing highs AND lows descend (long) / ascend
#   (short).  BOS and CHoCH are exclusive: a counter-trend break
#   is CHoCH, a with-trend break is BOS.
# - failed_retest: touch the band, leave it (a close outside on the
#   setup side), return into it and hold (close on/above the
#   defended edge).  A close through the far edge kills the
#   pattern; a later touch re-arms it.  Touch + leave may happen
#   on one bar; the retest itself needs a later bar.
# - hh_hl / ll_lh: after the first touch, a confirmed swing high
#   exceeds the previous one and the following confirmed swing low
#   stays above the previous one (long); mirror for short.  The
#   pattern completes on the bar the final swing confirms.
#
# Momentum (same lookback rule):
# - displacement: a bar overlapping the POI, closing beyond the far
#   edge in the setup direction, body >= 1.0x ATR(14) — the repo's
#   QM displacement rule (qm_m5 DISPLACEMENT_BODY_ATR).
# - volume_spike: a bar overlapping the POI whose volume is >= 2x
#   the mean of the prior 20 bars (needs >= 5 prior bars).
#
# Zone-based (same lookback rule):
# - sweep_reclaim: a bar sweeps past the POI edge (low < bottom /
#   high > top) and a bar within the next 5 closes back on the
#   setup side, in the setup direction.
# - fvg_reaction: a 3-bar fair-value gap (the v2_confluence/fvg
#   _detect rule: low[2] > high[0] bullish / high[2] < low[0]
#   bearish) overlapping the POI, formed within the last 100 bars,
#   then a bar taps into the gap and closes back in the setup
#   direction without closing through it, while overlapping the
#   POI.
#
# ``confirm_at_poi`` returns ALL confirmed shapes (``shapes``) plus
# the first one (``shape``: earliest confirming bar, ties broken by
# SHAPE_PRIORITY).  ``context`` is the longer entry-TF frame the
# composing bars come from; when omitted, ``frame`` is its own
# context.  Causal by construction: every detector only uses bars
# at or before its confirming bar.  Since the 2026-10-15 trigger
# redesign, the live path branches on this result: it IS the
# trigger (zone touch + a confirming shape here).  The trigger
# additionally requires the confirming bar to overlap the POI
# band — the family itself does not require that for bos / choch /
# sweep_reclaim / hh_hl, so the trigger enforces it.
# ------------------------------------------------------------------

_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ѕ": "s", "һ": "h",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ο": "o",
    "ρ": "p", "τ": "t", "χ": "x",
    # Small capitals (geo10c: "ᴏᴘᴇɴ" hid the column,
    # "ʙʀᴇᴀᴋᴏᴜᴛ" was a fresh kind).
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
    # Geo13c confusable-script twins (see validity).
    "ա": "a", "բ": "b", "ծ": "c", "դ": "d", "ե": "e",
    "է": "e", "ֆ": "f", "ց": "g", "գ": "g", "հ": "h",
    "ի": "i", "ջ": "j", "կ": "k", "լ": "l", "մ": "m",
    "ն": "n", "ո": "n", "օ": "o", "պ": "p", "փ": "p",
    "ք": "q", "ր": "r", "ռ": "r", "ս": "s", "տ": "t",
    "վ": "v", "շ": "w", "խ": "x", "յ": "y", "զ": "z",
    "Ꭺ": "a", "Ꭰ": "d", "Ꭱ": "r", "Ꭲ": "i", "Ꭳ": "o",
    "Ꭼ": "v", "Ꭽ": "h", "Ꮋ": "h", "Ꮐ": "g", "Ꮝ": "s",
    "Ꮟ": "b", "Ꮪ": "s", "Ꮭ": "c", "Ꮳ": "g", "ꮪ": "s", "ꭰ": "a", "ꭱ": "e", "ꭲ": "i", "ꭳ": "o", "ꭴ": "u", "ꭵ": "v", "ꭺ": "a", "ꭼ": "v", "ꭽ": "h", "ꮋ": "h", "ꮐ": "g", "ꮝ": "s", "ꮟ": "b", "ꮭ": "c", "ꮳ": "g",
    "ꮮ": "l", "ᐊ": "a", "ᐸ": "b", "ᑕ": "c", "ᐁ": "e",
    "ᐦ": "h", "ᐃ": "i", "ᑲ": "k", "ᓕ": "l", "ᒪ": "m",
    "ᓂ": "n", "ᐅ": "o", "ᐯ": "p", "ᖁ": "q", "ᕋ": "r",
    "ᔕ": "s", "ᑎ": "t", "ᕙ": "v", "ᐍ": "w", "ᔭ": "y",
    "ⲁ": "a", "ⲃ": "b", "ⲥ": "s", "ⲇ": "d", "ⲉ": "e",
    "ⲋ": "f", "ⲅ": "g", "ⲏ": "h", "ⲓ": "i", "ⲕ": "k",
    "ⲗ": "l", "ⲙ": "m", "ⲛ": "n", "ⲟ": "o", "ⲣ": "p",
    "ⲧ": "t", "ⲩ": "u", "ⲱ": "w", "ⲭ": "x", "ⲍ": "z",
    "ɑ": "a", "ɓ": "b", "ɔ": "c", "ɗ": "d", "ə": "e",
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
    "ј": "j", "ԁ": "d"})


def _real_fields(obj, base):
    """Real instance fields or None (geo7c): a subclass
    __dict__ property claimed a strong validation over a
    stored failure and rested a limit."""
    _base_fields = set(getattr(
        base, "__dataclass_fields__", {}) or ())
    _base_fields.add("_exact_strength")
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
    except Exception:  # noqa: BLE001
        return None
    if type(fields) is dict:
        return fields
    if isinstance(fields, dict):
        return dict(dict.items(fields))
    return None


#: Canonical shape order: listing order for ``shapes`` and the
#: tie-break when several shapes confirm on the same bar.
SHAPE_PRIORITY = (
    "rejection", "engulfing", "pin_bar",
    "morning_star", "evening_star",
    "tweezer_bottom", "tweezer_top",
    "inside_bar_breakout",
    "three_soldiers", "three_crows",
    "bos", "choch", "failed_retest",
    "hh_hl", "ll_lh",
    "displacement", "volume_spike",
    "sweep_reclaim", "fvg_reaction",
)
_SHAPE_PRIORITY = tuple(SHAPE_PRIORITY)  # frozen (geo7c)
#: Break-bar body >= 1.0x ATR counts as displacement — the QM rule
#: (playbooks/qm_m5 DISPLACEMENT_BODY_ATR), mirrored here so this
#: module does not import the playbook package.
DISPLACEMENT_BODY_ATR = 1.0
#: Volume-spike rule: >= this multiple of the prior-20-bar mean.
VOLUME_SPIKE_MULT = 2.0
VOLUME_LOOKBACK = 20
VOLUME_MIN_PRIOR = 5
#: Sweep -> reclaim must complete within this many bars.
SWEEP_RECLAIM_WINDOW = 5
#: Fractal swing size for BOS / CHoCH / HH-HL (repo swing_n).
SWING_N = 3
#: ATR window for displacement (repo ATR_N).
ATR_N = 14
#: FVG staleness cap (FVGTracker max_age_bars).
FVG_MAX_AGE_BARS = 100
# Frozen private copies (geo8c: mutated module constants
# minted volume_spike/displacement confirmations).
_DISPLACEMENT_BODY_ATR = DISPLACEMENT_BODY_ATR
_VOLUME_SPIKE_MULT = VOLUME_SPIKE_MULT
_VOLUME_LOOKBACK = VOLUME_LOOKBACK
_VOLUME_MIN_PRIOR = VOLUME_MIN_PRIOR
_SWEEP_RECLAIM_WINDOW = SWEEP_RECLAIM_WINDOW
_SWING_N = SWING_N
_FVG_MAX_AGE_BARS = FVG_MAX_AGE_BARS


_FROZEN_GLOBALS = (
    "_PRICE_MIN", "_PRICE_MAX", "_NP_SCALARS",
    "_SECRET_RE", "_PHRASE_TRIGGERS", "_KNOWN_KINDS",
    "_LEET", "_ROT13", "_CONFUSABLES", "SHAPE_PRIORITY",
    "_SHAPE_PRIORITY", "DISPLACEMENT_BODY_ATR",
    "_DISPLACEMENT_BODY_ATR", "VOLUME_SPIKE_MULT",
    "_VOLUME_SPIKE_MULT", "VOLUME_LOOKBACK",
    "_VOLUME_LOOKBACK", "VOLUME_MIN_PRIOR",
    "_VOLUME_MIN_PRIOR", "SWEEP_RECLAIM_WINDOW",
    "_SWEEP_RECLAIM_WINDOW", "SWING_N", "_SWING_N",
    "ATR_N", "FVG_MAX_AGE_BARS", "_FVG_MAX_AGE_BARS",
    # Helpers/classes/modules a frame callback rebinding
    # mid-judgement minted/broke confirmations (geo12c).
    "EntryType", "CandleValidation", "POIConfirmation",
    "_clean_detail", "_phrase_dead", "_affix_canon",
    "_fold_kind", "_singular", "_canonical_kind",
    "_stored_seq", "_strict_num", "_direction", "_price",
    "_bar_snapshot", "_valid_bar", "_level_atr_snapshot",
    "_valid_level_atr", "validate_bearish_rejection",
    "validate_bullish_rejection", "choose_entry_type",
    "_choose_entry_type", "_real_fields",
    "_sound_bar_label", "_atr14", "_confirmed_swings",
    "_is_rejection", "_is_engulfing", "_is_pin_bar",
    "_star_shape", "_tweezer_shape",
    "_is_inside_bar_breakout", "_soldiers_shape",
    "_finite", "_sound_label", "_candle_hits",
    "_lookback_hits", "_extract_arrays", "confirm_at_poi",
    "_confirm_at_poi", "_fold13", "_decoded_texts13",
    "_spaced_collapse13", "_secret_dressed13",
    "_secret_clean13", "_phrase_dead_plain",
    "_ATBASH13", "_ROT13_FULL13", "_sound_tz_label13",
    "base64", "math", "re",
    "unicodedata", "dataclass", "field", "Enum",
    "Fraction", "Decimal", "np")


class _FrozenConstants:
    """Module constants restored after a frame callback
    runs (geo10c: a DataFrame subclass flipping
    _SHAPE_PRIORITY in __getitem__ broke the verdict and
    the flip persisted).  Geo13c: __defaults__/
    __kwdefaults__/__code__/class-method rebinding too."""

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
        for name in ("EntryType", "CandleValidation",
                     "POIConfirmation"):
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


def _sound_tz_label13(v) -> bool:
    """Exact datetime/date/Timestamp with a sane tz
    (geo13c: evil tzinfo minting fresh validity / a fake
    class named datetime journaled as a bar label)."""
    tv = type(v)
    if tv.__name__ not in ("Timestamp", "datetime", "date"):
        return False
    if tv.__module__ not in ("datetime", "pandas",
                             "pandas._libs.tslibs.timestamps"):
        return False
    tz = getattr(v, "tzinfo", None)
    if tz is None:
        return True
    try:
        offset = tz.utcoffset(v)
    except Exception:  # noqa: BLE001
        return False
    if offset is None:
        return True
    try:
        seconds = offset.total_seconds()
    except Exception:  # noqa: BLE001
        return False
    return -86400 < seconds < 86400


def _sound_bar_label(v) -> bool:
    """Journalable bar label (geo8c: list/bool labels
    confirmed and crashed label consumers downstream)."""
    if type(v) is str:
        # Secret-shaped / unbounded labels never journal
        # (geo9c).
        return len(v) <= 128 and not _SECRET_RE.search(v)
    # Huge-int label (geo12c) crashes strict encoders
    # downstream (int->str digit limit); bounded or none.
    return (type(v) is int and abs(v) <= 10 ** 18) or (
        type(v) is float and math.isfinite(v)) or \
        _sound_tz_label13(v)


@dataclass
class POIConfirmation:
    """Result of the POI confirmation check."""

    confirmed: bool
    shape: str  # first confirmed shape, or "none"
    bar_index: object = None  # index label of the first confirming bar
    detail: str = ""
    shapes: list = field(default_factory=list)  # ALL confirmed shapes
    bar_indices: dict = field(default_factory=dict)  # shape -> bar label

    def __post_init__(self):
        # Forged result (risk5b): confirmed="false" read truthy at
        # the trigger, junk shapes rode the record, and the
        # caller's list/dict aliased into the verdict (later
        # mutation rewrote it).  A pass is exact-True with a
        # canonical shape; containers are copied and whitelisted.
        # Geo6c: shape is exact str (a str subclass claiming
        # "rejection" over stored "banana" confirmed), the
        # shape must be IN shapes with a bar label, and lying
        # list/dict containers read stored.
        self.detail = _clean_detail(self.detail)
        if isinstance(self.shapes, (list, tuple)) and (
                list.__len__(self.shapes)
                if isinstance(self.shapes, list)
                else tuple.__len__(self.shapes)) > 10000:
            # Never truncate (geo10c): an overflowing
            # shapes list is a corrupt verdict.
            self.confirmed = False
            self.shape = "none"
            self.bar_index = None
            self.shapes = []
            self.bar_indices = {}
            return
        stored_shapes = _stored_seq(self.shapes)
        if stored_shapes is None and type(
                self.shapes).__name__ == "mappingproxy":
            stored_shapes = list(self.shapes.values())[:10000]
        if stored_shapes is None and isinstance(
                self.shapes, (set, frozenset)):
            get = set.__iter__ if isinstance(
                self.shapes, set) else frozenset.__iter__
            stored_shapes = list(get(self.shapes))[:10000]
        if stored_shapes is None and hasattr(
                self.shapes, "__next__"):
            # Generator shapes (geo12c) read bounded.
            stored_shapes = []
            try:
                for _shape in self.shapes:
                    stored_shapes.append(_shape)
                    if len(stored_shapes) > 10000:
                        break
            except Exception:  # noqa: BLE001,S110
                pass
        seen: list = []
        if stored_shapes is not None:
            for shape in stored_shapes:
                if type(shape) is str \
                        and shape in _SHAPE_PRIORITY \
                        and shape not in seen:
                    seen.append(shape)
        stored_idx = {}
        _idx_pairs = dict.items(self.bar_indices) \
            if isinstance(self.bar_indices, dict) else \
            self.bar_indices.items() \
            if type(self.bar_indices).__name__ == \
            "mappingproxy" else []
        if True:
            for k, v in _idx_pairs:
                if type(k) is str and k in _SHAPE_PRIORITY \
                        and _sound_bar_label(v):
                    stored_idx[k] = v
        if self.confirmed is True \
                and type(self.shape) is str \
                and self.shape in _SHAPE_PRIORITY \
                and _sound_bar_label(self.bar_index) \
                and stored_shapes == []:
            # Bare construction (shape + label, no shapes list)
            # is the same assertion: record it consistently.
            seen = [self.shape]
            stored_idx.setdefault(self.shape, self.bar_index)
        if self.confirmed is not True \
                or type(self.shape) is not str \
                or self.shape not in _SHAPE_PRIORITY \
                or self.shape not in seen \
                or not _sound_bar_label(self.bar_index) \
                or any(shape not in stored_idx
                       for shape in seen):
            self.confirmed = False
            self.shape = "none"
            self.bar_index = None
            self.shapes = []
            self.bar_indices = {}
            return
        self.shapes = seen
        self.bar_indices = stored_idx


def _atr14(high, low, close, i: int, n: int = ATR_N) -> float:
    """Wilder ATR(n) at closed bar ``i`` (0.0 when ``i < n - 1``).

    Canonical: ``goldenswing.live.atr.atr_at``.  Kept here (not
    importing the playbook package) so this module stays independent.
    """
    from ..live.atr import atr_at as _atr_canonical
    return _atr_canonical(high, low, close, i, n)


def _confirmed_swings(high, low, up_to: int, n: int = SWING_N,
                      lookback: int = 200):
    """Confirmed fractal swings with index <= ``up_to``.

    Mirrors playbooks/common.confirmed_swings exactly: bar ``i`` is
    a swing high iff ``high[i]`` is strictly greater than every
    other bar in ``[i-n, i+n]`` (mirror for lows).  Returns
    ``(highs, lows)`` as ``(position, price)`` pairs.
    """
    h = np.asarray(high, dtype=float)
    l = np.asarray(low, dtype=float)
    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    if len(h) != len(l) or n < 1 or lookback < 0:
        return highs, lows
    lo = max(n, up_to - lookback)
    hi = min(up_to, len(h) - n - 1)
    for i in range(lo, hi + 1):
        hw = h[i - n:i + n + 1]
        if np.all(np.isfinite(hw)) and np.all(hw > 0) \
                and float(h[i]) > float(np.max(h[i - n:i])) \
                and float(h[i]) > float(np.max(h[i + 1:i + n + 1])):
            highs.append((i, float(h[i])))
        lw = l[i - n:i + n + 1]
        if np.all(np.isfinite(lw)) and np.all(lw > 0) \
                and float(l[i]) < float(np.min(l[i - n:i])) \
                and float(l[i]) < float(np.min(l[i + 1:i + n + 1])):
            lows.append((i, float(l[i])))
    return highs, lows


def _is_rejection(o: float, h: float, low: float, c: float,
                  direction: int, poi_bottom: float,
                  poi_top: float) -> bool:
    body = abs(c - o)
    if direction > 0:
        lower_wick = min(o, c) - low
        return (low <= poi_bottom and c > poi_bottom
                and c > o and lower_wick >= body)
    upper_wick = h - max(o, c)
    return (h >= poi_top and c < poi_top
            and c < o and upper_wick >= body)


def _is_engulfing(o: float, h: float, low: float, c: float,
                  po: float, pc: float, direction: int,
                  poi_bottom: float, poi_top: float) -> bool:
    # The engulfing bar itself must overlap the POI band.
    if not (low <= poi_top and h >= poi_bottom):
        return False
    if direction > 0:
        # Prior bearish with a real body; current body covers it.
        return po > pc and o <= pc and c >= po
    return po < pc and o >= pc and c <= po


def _is_pin_bar(o: float, h: float, low: float, c: float,
                direction: int, poi_bottom: float,
                poi_top: float) -> bool:
    body = abs(c - o)
    rng = h - low
    if body <= 0 or rng <= 0:
        return False
    if not (low <= poi_top and h >= poi_bottom):
        return False
    mid = (h + low) / 2.0
    if direction > 0:
        wick = min(o, c) - low
        return (wick >= 2.0 * body and wick >= (2.0 / 3.0) * rng
                and body <= rng / 3.0 and c >= mid)
    wick = h - max(o, c)
    return (wick >= 2.0 * body and wick >= (2.0 / 3.0) * rng
            and body <= rng / 3.0 and c <= mid)


def _star_shape(o, h, l, c, pos: int, direction: int,
                poi_bottom: float, poi_top: float) -> str | None:
    """Morning star (long) / evening star (short) completing at pos."""
    o1, c1 = o[pos - 2], c[pos - 2]
    o2, c2 = o[pos - 1], c[pos - 1]
    o3, c3 = o[pos], c[pos]
    if not (l[pos] <= poi_top and h[pos] >= poi_bottom):
        return None
    if direction > 0:
        if not (c1 < o1):  # first bar bearish, real body
            return None
        if abs(c2 - o2) > 0.5 * abs(c1 - o1):  # small middle bar
            return None
        if not (c3 > o3 and c3 > (o1 + c1) / 2.0):
            return None
        if not (l[pos - 2] <= poi_top):  # first bar reached the zone
            return None
        return "morning_star"
    if not (c1 > o1):
        return None
    if abs(c2 - o2) > 0.5 * abs(c1 - o1):
        return None
    if not (c3 < o3 and c3 < (o1 + c1) / 2.0):
        return None
    if not (h[pos - 2] >= poi_bottom):
        return None
    return "evening_star"


def _tweezer_shape(o, h, l, c, pos: int, direction: int,
                   poi_bottom: float, poi_top: float) -> str | None:
    """Tweezer bottom (long) / top (short) completing at pos."""
    if not (l[pos - 1] <= poi_top and h[pos - 1] >= poi_bottom):
        return None
    if not (l[pos] <= poi_top and h[pos] >= poi_bottom):
        return None
    tol = 0.1 * min(h[pos - 1] - l[pos - 1], h[pos] - l[pos])
    if direction > 0:
        if not (c[pos - 1] < o[pos - 1] and c[pos] > o[pos]):
            return None
        if abs(l[pos - 1] - l[pos]) > tol:
            return None
        if not (c[pos] > c[pos - 1]):
            return None
        return "tweezer_bottom"
    if not (c[pos - 1] > o[pos - 1] and c[pos] < o[pos]):
        return None
    if abs(h[pos - 1] - h[pos]) > tol:
        return None
    if not (c[pos] < c[pos - 1]):
        return None
    return "tweezer_top"


def _is_inside_bar_breakout(o, h, l, c, pos: int, direction: int,
                            poi_bottom: float, poi_top: float) -> bool:
    """Mother (pos-2) at the POI, inside bar (pos-1), breakout (pos)."""
    if not (l[pos - 2] <= poi_top and h[pos - 2] >= poi_bottom):
        return False
    if not (h[pos - 1] <= h[pos - 2] and l[pos - 1] >= l[pos - 2]):
        return False
    if direction > 0:
        return c[pos] > h[pos - 2]
    return c[pos] < l[pos - 2]


def _soldiers_shape(o, h, l, c, pos: int, direction: int,
                    poi_bottom: float, poi_top: float) -> str | None:
    """Three soldiers (long) / three crows (short) completing at pos."""
    if not (l[pos - 2] <= poi_top and h[pos - 2] >= poi_bottom):
        return None
    if direction > 0:
        for k in (pos - 2, pos - 1, pos):
            if not (c[k] > o[k]):
                return None
        if not (c[pos - 1] > c[pos - 2] and c[pos] > c[pos - 1]):
            return None
        # Each opens inside the prior bar's body: bullish body is
        # [open, close] (low to high), so open in [o_prev, c_prev].
        if not (o[pos - 2] <= o[pos - 1] <= c[pos - 2]):
            return None
        if not (o[pos - 1] <= o[pos] <= c[pos - 1]):
            return None
        return "three_soldiers"
    for k in (pos - 2, pos - 1, pos):
        if not (c[k] < o[k]):
            return None
    if not (c[pos - 1] < c[pos - 2] and c[pos] < c[pos - 1]):
        return None
    # Bearish body is [close, open] (low to high).
    if not (c[pos - 2] <= o[pos - 1] <= o[pos - 2]):
        return None
    if not (c[pos - 1] <= o[pos] <= o[pos - 1]):
        return None
    return "three_crows"


def _finite(*vals: float) -> bool:
    return all(np.isfinite(v) for v in vals)


def _sound_label(labels, pos):
    """Bar label or the position (geo7c: unhashable /
    mixed-type / NaN labels crashed the live trigger in
    set/min comparisons)."""
    try:
        lab = labels[pos]
    except Exception:  # noqa: BLE001
        return pos
    if type(lab) is int or (type(lab) is str
                            and len(lab) <= 128
                            and not _SECRET_RE.search(lab)):
        return lab
    if type(lab) is float and math.isfinite(lab):
        return lab
    if _sound_tz_label13(lab):
        return lab
    return pos


def _candle_hits(o, h, l, c, labels, direction: int,
                 poi_bottom: float, poi_top: float) -> dict:
    """Single / 2-3 bar candle shapes on the frame arrays.

    Returns ``{shape: index label}`` for the FIRST occurrence of
    each shape.  A bar can confirm via several shapes.
    """
    hits: dict[str, object] = {}

    def _record(shape: str, pos: int) -> None:
        if shape not in hits:
            hits[shape] = (pos, _sound_label(labels, pos))

    m = len(o)
    for pos in range(m):
        if not _valid_bar(o[pos], h[pos], l[pos], c[pos]):
            continue
        if _is_rejection(o[pos], h[pos], l[pos], c[pos], direction,
                         poi_bottom, poi_top):
            _record("rejection", pos)
        if _is_pin_bar(o[pos], h[pos], l[pos], c[pos], direction,
                       poi_bottom, poi_top):
            _record("pin_bar", pos)
        if pos > 0:
            if not _valid_bar(o[pos - 1], h[pos - 1], l[pos - 1],
                              c[pos - 1]):
                continue
            if _is_engulfing(o[pos], h[pos], l[pos], c[pos],
                             o[pos - 1], c[pos - 1], direction,
                             poi_bottom, poi_top):
                _record("engulfing", pos)
            tw = _tweezer_shape(o, h, l, c, pos, direction,
                                poi_bottom, poi_top)
            if tw is not None:
                _record(tw, pos)
        if pos > 1:
            if not _valid_bar(o[pos - 2], h[pos - 2], l[pos - 2],
                              c[pos - 2]):
                continue
            star = _star_shape(o, h, l, c, pos, direction,
                               poi_bottom, poi_top)
            if star is not None:
                _record(star, pos)
            if _is_inside_bar_breakout(o, h, l, c, pos, direction,
                                       poi_bottom, poi_top):
                _record("inside_bar_breakout", pos)
            sol = _soldiers_shape(o, h, l, c, pos, direction,
                                  poi_bottom, poi_top)
            if sol is not None:
                _record(sol, pos)
    return hits


def _lookback_hits(o, h, l, c, v, labels, frame_positions,
                   direction: int, poi_bottom: float,
                   poi_top: float) -> dict:
    """Structure / momentum / zone shapes on the context arrays.

    ``frame_positions`` are the context positions whose bars belong
    to ``frame``: only those may be the confirming bar.  Every
    detector uses only bars at or before its confirming bar.
    Returns ``{shape: index label}`` for the FIRST occurrence of
    each shape.
    """
    hits: dict[str, object] = {}

    def _record(shape: str, pos: int) -> None:
        if shape not in hits:
            hits[shape] = (pos, _sound_label(labels, pos))

    n = len(o)
    frame_set = set(frame_positions)
    valid = [_valid_bar(o[p], h[p], l[p], c[p]) for p in range(n)]
    overlap = [valid[p] and l[p] <= poi_top and h[p] >= poi_bottom
               for p in range(n)]

    def _holds(p: int) -> bool:
        # Close stayed on the setup side of the defended edge.
        return c[p] >= poi_bottom if direction > 0 \
            else c[p] <= poi_top

    def _through(p: int) -> bool:
        # Close went through the far edge: the setup is dead.
        return c[p] < poi_bottom if direction > 0 \
            else c[p] > poi_top

    def _left(p: int) -> bool:
        # Close left the band on the setup side.
        return c[p] > poi_top if direction > 0 \
            else c[p] < poi_bottom

    # --- BOS / CHoCH via confirmed fractal swings ----------------
    highs_sw, lows_sw = _confirmed_swings(h, l, up_to=n - 1, n=_SWING_N)
    for j in sorted(frame_set):
        if not valid[j]:
            continue
        # Reference = latest swing confirmed strictly before bar j.
        ref_h = [s for s in highs_sw if s[0] + _SWING_N <= j - 1]
        ref_l = [s for s in lows_sw if s[0] + _SWING_N <= j - 1]
        if direction > 0:
            if ref_h and c[j] > ref_h[-1][1]:
                downtrend = (len(ref_h) >= 2 and len(ref_l) >= 2
                             and ref_h[-1][1] < ref_h[-2][1]
                             and ref_l[-1][1] < ref_l[-2][1])
                _record("choch" if downtrend else "bos", j)
        else:
            if ref_l and c[j] < ref_l[-1][1]:
                uptrend = (len(ref_h) >= 2 and len(ref_l) >= 2
                           and ref_h[-1][1] > ref_h[-2][1]
                           and ref_l[-1][1] > ref_l[-2][1])
                _record("choch" if uptrend else "bos", j)

    # --- failed retest: touch -> leave -> return + hold ----------
    # A bar is never its own retest: the leave bar arms the
    # pattern, the retest needs a LATER bar.  A touch bar that
    # also closes outside arms on the same bar.
    last_touch: int | None = None
    left = False
    for p in range(n):
        if not valid[p]:
            continue
        if _through(p):
            last_touch, left = None, False
            continue
        if last_touch is None:
            if overlap[p]:
                last_touch = p
                if _left(p):
                    left = True
            continue
        if _left(p):
            left = True
            continue
        if left and p > last_touch and overlap[p] and _holds(p):
            if p in frame_set:
                _record("failed_retest", p)
            last_touch = p
            left = _left(p)  # retest bar may itself leave

    # --- HH+HL / LL+LH via confirmed swings after the touch ------
    first_touch = next((p for p in range(n) if overlap[p]), None)
    if first_touch is not None:
        highs_after = [s for s in highs_sw if s[0] > first_touch]
        lows_after = [s for s in lows_sw if s[0] > first_touch]
        if direction > 0:
            for a in range(len(highs_after) - 1):
                h1, h2 = highs_after[a], highs_after[a + 1]
                if h2[1] <= h1[1]:
                    continue
                lb_before = [s for s in lows_after if s[0] < h2[0]]
                lb_after = [s for s in lows_after if s[0] > h2[0]]
                if not lb_before or not lb_after:
                    continue
                if lb_after[0][1] > lb_before[-1][1]:
                    confirm_pos = lb_after[0][0] + _SWING_N
                    if confirm_pos in frame_set:
                        _record("hh_hl", confirm_pos)
                    break
        else:
            for a in range(len(lows_after) - 1):
                l1, l2 = lows_after[a], lows_after[a + 1]
                if l2[1] >= l1[1]:
                    continue
                hb_before = [s for s in highs_after if s[0] < l2[0]]
                hb_after = [s for s in highs_after if s[0] > l2[0]]
                if not hb_before or not hb_after:
                    continue
                if hb_after[0][1] < hb_before[-1][1]:
                    confirm_pos = hb_after[0][0] + _SWING_N
                    if confirm_pos in frame_set:
                        _record("ll_lh", confirm_pos)
                    break

    # --- displacement: impulsive body away from the zone ---------
    for j in sorted(frame_set):
        if not valid[j] or not overlap[j]:
            continue
        if direction > 0:
            if not (c[j] > o[j] and c[j] > poi_top):
                continue
        else:
            if not (c[j] < o[j] and c[j] < poi_bottom):
                continue
        atr_v = _atr14(h, l, c, j)
        if atr_v > 0 and abs(c[j] - o[j]) >= \
                _DISPLACEMENT_BODY_ATR * atr_v:
            _record("displacement", j)

    # --- volume spike on a bar at the POI -------------------------
    if v is not None:
        for j in sorted(frame_set):
            if not valid[j] or not overlap[j]:
                continue
            if not np.isfinite(v[j]) or v[j] < 0:
                continue
            # Prior mean from possible bars only (geo8c:
            # impossible bars with tiny volume minted a
            # spike against honest volume).
            prior = np.asarray(
                [v[p] for p in range(
                    max(0, j - _VOLUME_LOOKBACK), j)
                 if valid[p]], dtype=float)
            prior = prior[np.isfinite(prior) & (prior >= 0)]
            if len(prior) < _VOLUME_MIN_PRIOR:
                continue
            mean = float(prior.mean())
            if math.isfinite(mean) and mean > 1e-9 \
                    and v[j] >= _VOLUME_SPIKE_MULT * mean:
                _record("volume_spike", j)

    # --- sweep of the POI edge + reclaim --------------------------
    for j in sorted(frame_set):
        if not valid[j]:
            continue
        for i in range(max(0, j - _SWEEP_RECLAIM_WINDOW), j):
            if not valid[i]:
                continue
            if direction > 0:
                if l[i] < poi_bottom and c[j] > poi_bottom \
                        and c[j] > o[j]:
                    _record("sweep_reclaim", j)
                    break
            else:
                if h[i] > poi_top and c[j] < poi_top \
                        and c[j] < o[j]:
                    _record("sweep_reclaim", j)
                    break

    # --- FVG tap + reaction ---------------------------------------
    for k in range(1, n - 1):
        if not (valid[k - 1] and valid[k] and valid[k + 1]):
            continue
        if direction > 0:
            if not (l[k + 1] > h[k - 1]):  # bullish gap
                continue
            z_bottom, z_top = h[k - 1], l[k + 1]
        else:
            if not (h[k + 1] < l[k - 1]):  # bearish gap
                continue
            z_bottom, z_top = h[k + 1], l[k - 1]
        if not (z_top >= poi_bottom and z_bottom <= poi_top):
            continue  # gap must overlap the POI
        for j in sorted(frame_set):
            if j <= k + 1 or j - (k + 1) > _FVG_MAX_AGE_BARS:
                continue
            if not valid[j] or not overlap[j]:
                continue
            if direction > 0:
                if l[j] <= z_top and c[j] > z_bottom \
                        and c[j] > o[j]:
                    _record("fvg_reaction", j)
                    break
            else:
                if h[j] >= z_bottom and c[j] < z_top \
                        and c[j] < o[j]:
                    _record("fvg_reaction", j)
                    break
    return hits


def _extract_arrays(df):
    """(open, high, low, close, volume|None, labels) or None."""
    _canon_fn = _canonical_kind
    _affix_fn = _affix_canon
    try:
        cols = df.columns
        # Numeric-string / bool columns coerce silently through
        # to_numpy(dtype=float) — a corrupt shape, not producer
        # bars (risk5b).  Only real int/float dtypes are bars.
        # Each column is read ONCE (geo6c TOCTOU: dtype checked
        # on one object, values taken from a flipped second),
        # volume takes the same dtype gate (string volume
        # minted volume_spike), and arrays are copies so later
        # frame mutation cannot rewrite bars mid-scan.
        # Respelled column is that column; duplicate
        # canonical columns are ambiguous (geo7c).
        actual: dict = {}
        for col in list(cols):
            text = col
            if isinstance(col, (bytes, bytearray)):
                try:
                    text = bytes(col).decode("ascii")
                except (ValueError, UnicodeDecodeError):
                    text = None
            if isinstance(text, str):
                canon = _affix_fn(_canon_fn(text))
                canon = {"o": "open", "h": "high", "l": "low",
                         "c": "close", "vol": "volume",
                         "v": "volume",
                         "open_price": "open",
                         "high_price": "high",
                         "low_price": "low",
                         "close_price": "close",
                         "opening": "open",
                         "highest": "high",
                         "lowest": "low",
                         "closing": "close"}.get(
                             canon, canon)
                if canon in ("open", "high", "low", "close",
                             "volume"):
                    if canon in actual:
                        return None
                    actual[canon] = col
        if not all(col in actual
                   for col in ("open", "high", "low", "close")):
            return None
        series = {}
        for col in ("open", "high", "low", "close", "volume"):
            if col in actual:
                series[col] = df[actual[col]]
        if any(getattr(series[col].dtype, "kind", "") not in "fiu"
               for col in ("open", "high", "low", "close")):
            return None
        o = series["open"].to_numpy(dtype=float).copy()
        h = series["high"].to_numpy(dtype=float).copy()
        l = series["low"].to_numpy(dtype=float).copy()
        c = series["close"].to_numpy(dtype=float).copy()
        v = None
        if "volume" in series and getattr(
                series["volume"].dtype, "kind", "") in "fiu":
            try:
                v = series["volume"].to_numpy(dtype=float).copy()
            except Exception:  # noqa: BLE001 - corrupt volume
                v = None
        return o, h, l, c, v, list(df.index)
    except Exception:  # noqa: BLE001 - hostile frame
        return None


def confirm_at_poi(frame, direction: int, poi_bottom: float,
                   poi_top: float, context=None) -> POIConfirmation:
    with _FrozenConstants():
        return _confirm_at_poi(
            frame, direction, poi_bottom, poi_top, context)


def _confirm_at_poi(frame, direction, poi_bottom, poi_top,
                    context=None) -> POIConfirmation:
    """Scan for POI confirmation across the full shape family.

    ``frame`` is the composing window (entry-TF bars at the POI);
    ``context`` is the longer entry-TF frame those bars come from
    (lookback for structure / momentum / zone shapes).  When
    ``context`` is omitted or unusable, ``frame`` is its own
    context.  The confirming bar of every shape must lie inside
    ``frame``.  Never raises on data (NaN / empty) — only on a bad
    contract (bad direction, inverted band).
    """
    snapped = _direction(direction)
    if snapped is None:
        # Bounded message (geo11c): a huge-int direction
        # repr'd 400 digits into the live trigger log.
        raise ValueError(
            "direction must be +1/-1, got "
            f"{type(direction).__name__}")
    direction = snapped
    poi_bottom, poi_top = _price(poi_bottom), _price(poi_top)
    if poi_bottom is None or poi_top is None:
        # A corrupt zone never confirms — and never crashes the
        # live trigger that handed it over.  Bool/huge/epsilon
        # bands are corrupt, not a zone (risk5b).
        return POIConfirmation(False, "none", None,
                               "degenerate POI band",
                               shapes=[], bar_indices={})
    if poi_bottom > poi_top:
        raise ValueError(
            f"inverted POI band: bottom {poi_bottom} > top {poi_top}")
    if poi_top - poi_bottom <= max(1e-9, poi_bottom * 1e-5) \
            or poi_top > poi_bottom * 1.25:
        # Zero/epsilon-width band is not a zone (geo7c), and
        # neither is an absurdly wide band (geo8c: 100-1e7
        # confirmed on trivial overlap; geo9c tightens the
        # width cap to 25% of the band bottom).
        return POIConfirmation(False, "none", None,
                               "degenerate POI band",
                               shapes=[], bar_indices={})
    try:
        frame_len = len(frame) if frame is not None else 0
    except Exception:  # noqa: BLE001 - hostile frame
        frame_len = 0
    if frame_len == 0:
        return POIConfirmation(False, "none", None, "no bars")
    with _FrozenConstants():
        f_arrays = _extract_arrays(frame)
    if f_arrays is None:
        return POIConfirmation(False, "none", None, "no OHLC columns")
    # Foreign-scale band (geo10c): a cents-scale POI
    # against 3690 bars is a corrupt splice, never a
    # confirmation zone.
    _closes = f_arrays[3]
    if len(_closes) and (
            poi_top < float(_closes.min()) / 2.0
            or poi_bottom > float(_closes.max()) * 2.0):
        return POIConfirmation(False, "none", None,
                               "degenerate POI band",
                               shapes=[], bar_indices={})
    ctx_arrays = f_arrays
    try:
        context_len = len(context) if context is not None else 0
    except Exception:  # noqa: BLE001 - hostile context
        context_len = 0
    if context_len:
        with _FrozenConstants():
            extracted = _extract_arrays(context)
        if extracted is not None:
            ctx_arrays = extracted
    o, h, l, c, v, labels = f_arrays
    candle = _candle_hits(o, h, l, c, labels, direction,
                          poi_bottom, poi_top)
    co, ch, cl, cc, cv, clabels = ctx_arrays
    # Duplicate index labels make "the confirming bar is in
    # frame" ambiguous: a context bar sharing a frame label
    # confirmed from outside the window (geo6c).  With
    # duplicates, lookback shapes abstain unless context IS
    # the frame (same extracted arrays, positions exact).
    def _unique_labels(vals):
        try:
            return len(set(vals)) == len(vals)
        except Exception:  # noqa: BLE001 — unhashable labels
            return False
    if ctx_arrays is f_arrays:
        frame_positions = list(range(len(clabels)))
    elif _unique_labels(labels) and _unique_labels(clabels):
        frame_labels = set(labels)
        frame_positions = [p for p, lab in enumerate(clabels)
                           if lab in frame_labels]
    else:
        frame_positions = []
    if not frame_positions and ctx_arrays is not f_arrays \
            and _unique_labels(labels) \
            and _unique_labels(clabels) \
            and len(labels) and len(clabels):
        # Fall back to time-range overlap when labels do not align.
        # Incomparable label types are corrupt data, not a crash
        # in the live trigger (risk5b).
        try:
            frame_positions = [p for p, lab in enumerate(clabels)
                               if labels[0] <= lab <= labels[-1]]
        except Exception:  # noqa: BLE001 - incomparable labels
            frame_positions = []
    lookback = _lookback_hits(co, ch, cl, cc, cv, clabels,
                              frame_positions, direction,
                              poi_bottom, poi_top)
    hits = {**candle, **lookback}
    if not hits:
        return POIConfirmation(False, "none", None,
                               "no confirming candle at POI",
                               shapes=[], bar_indices={})
    prio = {s: i for i, s in enumerate(_SHAPE_PRIORITY)}
    # Earliest confirming POSITION wins (geo7c: comparing
    # mixed-type labels crashed); labels are journal data.
    best_shape, (_pos, best_label) = min(
        hits.items(),
        key=lambda kv: (kv[1][0], prio.get(kv[0], 99)))
    shapes = sorted(hits, key=lambda s: prio.get(s, 99))
    return POIConfirmation(
        True, best_shape, best_label,
        f"confirmed via {', '.join(shapes)}",
        shapes=shapes,
        bar_indices={k: v[1] for k, v in hits.items()})
