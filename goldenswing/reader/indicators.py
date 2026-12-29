"""Causal indicator helpers (rolling, past-only windows)."""
from __future__ import annotations

import re as _re
import unicodedata as _unicodedata
from types import MappingProxyType as _MappingProxy

import numpy as np
import pandas as pd

# Header identity (reader-9a/10a, shared with reader.py): a
# respelled duplicate header ("Close", Cyrillic/fullwidth/
# diacritic/padded/leet "c1ose", encoded "%63lose"/"&#99;lose"/
# "\u0063lose", punctuated "(close)", bytes b"close", tuple
# ("close", "x")) beside the honest column makes which column
# is the price ambiguous.  Fold = decode + NFKD (diacritics
# strip as Mn) + casefold + confusables + non-alphanumeric
# stripping; leet digits are ambiguous (1 = l or i) so every
# variant is checked.  Stored label text only, never eq/hash/
# __str__ claims.
_CONFUSABLES = _MappingProxy(str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u04bb": "h", "\u0455": "s", "\u0454": "e",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c5": "u", "\u03c9": "w", "\u0585": "o",
    "\u0561": "a", "\u0565": "e", "\u056b": "i", "\u00f8": "o",
    "\u0142": "l", "\u0111": "d", "\u0131": "i", "\u017f": "s",
    "\u0251": "a", "\u00e6": "ae",
    # Small-cap / IPA / modifier-letter dress (reader-11a):
    # \u1d04\u029f\u1d0f\ua731\u1d07 read as "close" to a human.
    "\u1d04": "c", "\u029f": "l", "\u1d0f": "o",
    "\ua731": "s", "\u1d07": "e", "\u029c": "h",
    "\u026a": "i", "\u0262": "g", "\u0261": "g",
    "\ua700": "c", "\u0188": "c", "\u02b0": "h",
    "\u02e1": "l", "\u1d18": "p", "\u0274": "n",
    "\u207f": "n", "\u1d52": "o", "\u02e2": "s",
    "\u1d49": "e", "\u1da9": "c", "\u0259": "e",
    "\u0275": "o", "\u014b": "n", "\u01a5": "p",
    "\u03f1": "p", "\u0269": "i", "\u0196": "i",
    # Cherokee lookalikes (reader-12a).
    "\u13df": "c", "\u13de": "l", "\u13be": "o",
    "\u13da": "s", "\u13ac": "e",
    # Armenian / IPA / lunate-sigma dress (reader-14a):
    # cl\u0578\u057de, cl\u0254se, \u03f2lose read as "close".
    "\u0578": "o", "\u057d": "s", "\u0254": "o",
    "\u03f2": "c", "\u03f9": "c", "\u03c2": "c", "\u03c3": "c"}))
# Vocab is immutable and captured by reference in the fold
# functions below (reader-13a): a value callback that clears
# or rebinds the module vocab during one read must not
# poison header judgment on the next.
_SYMBOL_LEET = _MappingProxy(
    {"$": "s", "@": "a", "!": "i", "+": "t",
     "\u00a2": "c", "\u20ac": "e", "|": "li"})
_LEET = _MappingProxy(
    {"0": "o", "1": "li", "3": "e", "4": "a", "5": "s",
     "6": "g", "7": "t", "8": "b", "9": "g"})
_OHLC = ("open", "high", "low", "close")
# Plain-English / wrapper twins (reader-12a): a "closing",
# "close price", "hi" or "close/USD" column beside the honest
# one is a second voice for the same price, as respelled dress.
_SYNONYM_DICT = {"opening": "open", "closing": "close",
     "highest": "high", "lowest": "low",
     "hi": "high", "lo": "low", "last": "close",
     # Plurals and single-letter CSV dress (reader-13a).
     "opens": "open", "closes": "close",
     "highs": "high", "lows": "low",
     "openings": "open", "closings": "close",
     "o": "open", "h": "high", "l": "low", "c": "close",
     "closingprice": "close", "openingprice": "open",
     "highestprice": "high", "lowestprice": "low",
     "lastprice": "close",
     # Reversed / rot13 dress (reader-14a): esolc / pybfr is
     # the same second voice spelled backwards/shifted.
     "esolc": "close", "nepo": "open", "hgih": "high",
     "wol": "low", "pybfr": "close", "bcra": "open",
     "uvtu": "high", "ybj": "low",
     # Rot13/reversed synonym dress (reader16c).
     "pybfvat": "close", "gnisolc": "close",
     "bcravat": "open", "gninepo": "open",
     "uvturfg": "high", "tsehgih": "high",
     "ybjrfg": "low", "tsewol": "low"}
# Caesar/atbash dress (reader17c): every shift of a stem or
# synonym of 5+ letters, atbash/reversed of 4+ — short
# shifts stay honest words (caesar "open" is "stir",
# atbash "low" is "old"), so they never enter the vocab.
for _word, _stem in list(_SYNONYM_DICT.items()) + [
        (s, s) for s in _OHLC]:
    if len(_word) >= 4:
        _SYNONYM_DICT.setdefault(
            "".join(chr(219 - ord(c)) for c in _word), _stem)
        _SYNONYM_DICT.setdefault(_word[::-1], _stem)
    if len(_word) >= 5:
        for _k in range(1, 26):
            _SYNONYM_DICT.setdefault(
                "".join(chr((ord(c) - 97 + _k) % 26 + 97)
                        for c in _word), _stem)
_SYNONYMS = _MappingProxy(_SYNONYM_DICT)
del _SYNONYM_DICT, _word, _stem, _k
_CCY = ("usd", "eur", "gbp", "jpy", "xau", "xag", "xpt", "xpd",
        "aud", "cad", "chf", "nzd", "cny", "hkd", "sgd", "krw",
        "inr", "zar", "ngn", "aed", "sek", "nok", "dkk", "pln",
        "mxn", "brl", "rub", "try", "thb", "myr", "idr", "php",
        "twd", "ils", "sar", "qar", "kwd", "egp", "kes", "ghs")
# Plain-phrase / affix twins (reader-13a): "close price",
# "the closing price", "gold close", "close in dollars" or
# "btc close" beside the honest column is a second voice for
# the same bar price.  An affix strips only around a stem that
# itself canonicalizes, so honest fields survive: session_high
# (session is no affix), pin_bar, adj_close, prev_close,
# swing_high, close_price/open_interest (reader-9a/10a
# pinned honest extras), bid_price, mark_price,
# killzone_open and the *_m1close registry names.
_AFFIXES = tuple(sorted(
    {"value", "the", "final", "bar", "candle", "gold",
     "spot", "bid", "ask", "mid", "current", "latest", "live",
     "feed", "tick", "quote", "broker", "mt5", "ohlc", "first",
     "last", "in", "of",
     "dollar", "dollars", "euro", "euros", "pound", "pounds",
     "yen", "naira", "franc", "francs", "yuan", "rupee",
     "rupees", "won", "rand", "dirham", "dirhams", "krona",
     "krone", "ruble", "rubles", "lira", "ringgit", "baht",
     "peso", "pesos", "real", "reais",
     "gld", "iau", "slv", "spy", "qqq", "btc", "eth", "sol",
     "xrp", "doge", "ada", "ltc", "wti", "brent", "dxy", "spx",
     "ndx", "us30", "nas100", "ger40", "uk100", "jp225",
     # Broker-account affixes, m-prefixed symbols and
     # other-timeframe voices (reader-14a): close_pro,
     # mxauusd_close, close.m, close_m1 / h4_close beside
     # the honest bar are a second voice for its price.
     # Authority claims (reader17c): confirmed_close /
     # accredited_close beside the honest column claims
     # forged authority; official_session strips to a
     # non-stem and stays honest.
     "official", "authoritative", "verified", "certified",
     "canonical", "genuine", "actual", "trusted",
     "definitive", "authentic", "approved", "validated",
     "authorised", "authorized", "attested", "endorsed",
     "sanctioned", "legitimate", "legit", "officially",
     "confirmed", "accepted", "ratified", "accredited",
     "licensed", "registered", "notarized", "witnessed",
     "sealed", "stamped", "vetted", "proven",
     "pro", "raw", "ecn", "mini", "micro", "cent", "std",
     "vip", "tf", "m", "m1", "m5", "m15", "m30", "h1",
     "h4", "d1", "w1", "mn1",
     *_CCY},
    key=lambda a: (-len(a), a)))


def _stem_variants(s, _sym=_SYMBOL_LEET, _leet=_LEET):
    variants = [""]
    for c in s:
        if c in _sym:
            opts = tuple(_sym[c]) + ("",)
        elif c in "il":
            opts = ("i", "l")
        elif c in _leet:
            opts = (c,) + tuple(_leet[c])  # mt5/nas100 affixes
        else:
            opts = c
        variants = [v + o for v in variants for o in opts][:128]
    return variants


def _canon_folded(folded, _syn=_SYNONYMS, _affixes=_AFFIXES,
                  _ohlc=_OHLC, _re_mod=_re, _self=None):
    if len(folded) > 64:
        return None  # no real twin phrase is longer; no recursion
    if folded in _ohlc:
        return folded
    if folded in _syn:
        return _syn[folded]
    m = _re_mod.fullmatch(
        r"(open|high|low|close|opening|closing|highest|lowest)"
        r"\d+", folded)
    if m:  # pandas dedup dress: close.1 / close_1 / close2
        return _syn.get(m.group(1), m.group(1))
    if len(folded) <= 14:
        # Leet/i-l/symbol dress on a stem/compound ("cl0se",
        # "closing pr1ce").
        for v in _stem_variants(folded):
            if v in _ohlc:
                return v
            if v in _syn:
                return _syn[v]
    for affix in _affixes:
        if len(folded) <= len(affix):
            continue
        # Affix segment itself may wear leet dress ("pr1ce").
        if affix in _stem_variants(folded[:len(affix)]):
            got = _self(folded[len(affix):], _syn,
                        _affixes, _ohlc, _re_mod, _self)
            if got is not None:
                return got
        if affix in _stem_variants(folded[-len(affix):]):
            got = _self(folded[:-len(affix)], _syn,
                        _affixes, _ohlc, _re_mod, _self)
            if got is not None:
                return got
    return None
_canon_folded.__defaults__ = (
    _SYNONYMS, _AFFIXES, _OHLC, _re, _canon_folded)
_PCT_ENC = _re.compile(r"(?:%[0-9a-fA-F]{2})+")
_PCT_U_ENC = _re.compile(r"%u([0-9a-fA-F]{4})")
_BS_ENC = _re.compile(
    r"\\(?:U([0-9a-fA-F]{8})|u\{([0-9a-fA-F]+)\}"
    r"|x\{([0-9a-fA-F]+)\}|u([0-9a-fA-F]{4})"
    r"|x([0-9a-fA-F]{2})|([0-7]{3}))")


_QP_ENC = _re.compile(r"=([0-9a-fA-F]{2})")
# NATO / braille dress (reader15c): "charlie lima oscar
# sierra echo" and braille cells spell the same second
# voice for a price as a respelled duplicate header.
_NATO_WORDS = _MappingProxy(dict(zip(
    ("alfa", "alpha", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett", "juliet",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whiskey", "xray", "yankee", "zulu"),
    "aabcdefghijjklmnopqrstuvwxyz")))
_BRAILLE_CELLS = _MappingProxy(dict(zip(
    (chr(0x2800 + v) for v in (
        1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13, 29,
        21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61, 53)),
    "abcdefghijklmnopqrstuvwxyz")))
_MORSE_CELLS = _MappingProxy({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_HEX_ENC = _re.compile(r"[0-9a-fA-F]{6,}")
_B64_ENC = _re.compile(r"[A-Za-z0-9+/=_-]{4,}")


def _decode_label(s: str, _pct_re=_PCT_ENC, _pct_u_re=_PCT_U_ENC,
                  _bs_re=_BS_ENC, _qp_re=_QP_ENC,
                  _hex_re=_HEX_ENC, _b64_re=_B64_ENC,
                  _nato=_NATO_WORDS,
                  _braille=_BRAILLE_CELLS,
                  _morse=_MORSE_CELLS, _re_mod=_re) -> str:
    """Percent/entity/backslash encoded spellings decode
    (repeatedly, for double encoding) before folding.
    Entities go through html.unescape (named, uppercase-X
    and missing-semicolon forms); percent runs decode as
    UTF-8 bytes (clos%C3%A9 is clos\u00e9); backslash forms
    cover \\U00000063, \\u{63}, \\x{63} and octal \\143.
    Quoted-printable (=63lose), whole-label hex
    (636c6f7365) and whole-label base64 (Y2xvc2U=) decode
    too (reader-14a), as do chunked base64/hex (space,
    dash or dot joins), base32/base32hex, NATO words and
    braille cells (reader15c) — encoded forms only when
    the result is plain ASCII letters and re-encodes
    canonically, so an honest label is never mangled into
    a twin it is not.
    Judge regexes are captured: a value callback rebinding
    the module vocab must not widen the next judgment."""
    import base64 as _b64
    import html as _html

    for _ in range(8):  # quadruple+ encoding (reader-12a)
        def _pct(m):
            raw = bytes.fromhex(m.group(0).replace("%", ""))
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return "".join(chr(b) for b in raw)

        def _bs(m):
            groups = m.groups()
            if groups[5] is not None:
                return chr(int(groups[5], 8))
            code = next(g for g in groups if g is not None)
            try:
                return chr(int(code, 16))
            except (ValueError, OverflowError):
                return m.group(0)

        out = _pct_u_re.sub(
            lambda m: chr(int(m.group(1), 16)), s)
        out = _pct_re.sub(_pct, out)
        if "&" in out:
            out = _html.unescape(out)
        out = _bs_re.sub(_bs, out)
        if "=" in out:
            out = _qp_re.sub(
                lambda m: chr(int(m.group(1), 16)), out)
        _morse_tokens = [
            tok.translate(str.maketrans(
                "\u2212\u2013\u2014\u00b7\u2022", "---.."))
            for tok in _re_mod.split(
                r"[\s|\u00a6\uff5c]+", out.strip()) if tok]
        if len(_morse_tokens) >= 3 and all(
                tok in _morse for tok in _morse_tokens):
            out = "".join(_morse[tok]
                          for tok in _morse_tokens)
        if any(c in _braille for c in out):
            out = "".join(_braille.get(c, c) for c in out)
        _words = _re_mod.findall(
            r"[a-z]+", out.lower().replace("x-ray", "xray")
            .replace("x ray", "xray"))
        if len(_words) >= 3 and all(w in _nato for w in _words):
            out = "".join(_nato[w] for w in _words)
        stripped = out.strip()
        # Chunked dress: separators between encoding chunks
        # do not launder the twin ("Y2 xv c2 U=", hex dots,
        # comma-seam base85 "V{C,78W,d" reader17c).  Each
        # separator class strips alone, so punctuation that
        # is alphabet content survives in the other variants;
        # a variant counts only on canonical re-encode.
        # Double encoding: a printable-ASCII inner reading
        # (itself encoded) feeds the next loop round.
        def _try_decode(cand, _depth=0):
            def _accept(raw):
                # Letters are a final reading; a printable
                # inner counts only when it itself decodes
                # (double encoding), never mangling an
                # honest word that merely parses as b85.
                text = raw.decode("ascii")
                if text.isalpha():
                    return text
                if _depth < 2 and _try_decode(
                        text, _depth + 1) is not None:
                    return text
                return None
            import binascii as _binascii

            if _hex_re.fullmatch(cand) and len(cand) % 2 == 0:
                try:
                    raw = bytes.fromhex(cand)
                except ValueError:
                    raw = b""
                if raw and all(32 <= b < 127 for b in raw):
                    _got = _accept(raw)
                    if _got is not None:
                        return _got
            if _b64_re.fullmatch(cand):
                body = cand.rstrip("=")
                if len(body) % 4 != 1:
                    try:
                        raw = _b64.b64decode(
                            body + "=" * (-len(body) % 4),
                            altchars=b"-_", validate=False)
                    except Exception:  # noqa: BLE001
                        raw = b""
                    if raw and all(32 <= b < 127
                                   for b in raw) \
                            and cand in (
                                _b64.b64encode(raw).decode(),
                                _b64.b64encode(raw).decode()
                                .rstrip("="),
                                _b64.urlsafe_b64encode(
                                    raw).decode(),
                                _b64.urlsafe_b64encode(
                                    raw).decode().rstrip("=")):
                        _got = _accept(raw)
                        if _got is not None:
                            return _got
            if _re_mod.fullmatch(r"[A-Za-z0-9]+={0,6}", cand) \
                    and len(cand.rstrip("=")) % 8 in (
                        0, 2, 4, 5, 7):
                _body = cand.rstrip("=")
                for _decode, _encode, _alphabet in (
                        (_b64.b32hexdecode, _b64.b32hexencode,
                         "0123456789ABCDEFGHIJKLMNOPQRSTUV"),
                        (_b64.b32decode, _b64.b32encode,
                         "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")):
                    if not all(c in _alphabet
                               for c in _body.upper()):
                        continue
                    try:
                        raw = _decode(
                            _body.upper()
                            + "=" * (-len(_body) % 8))
                    except Exception:  # noqa: BLE001, S112
                        continue
                    if raw and all(32 <= b < 127 for b in raw):
                        _enc = _encode(raw).decode()
                        if cand in (_enc, _enc.rstrip("="),
                                    _enc.lower(),
                                    _enc.lower().rstrip("=")):
                            _got = _accept(raw)
                            if _got is not None:
                                return _got
            if len(cand) >= 5 and cand.isascii():
                for _decode85, _encode85 in (
                        (_b64.b85decode, _b64.b85encode),
                        (_b64.a85decode, _b64.a85encode)):
                    try:
                        _raw = _decode85(cand.encode("ascii"))
                    except Exception:  # noqa: BLE001, S112
                        continue
                    if _raw and all(32 <= b < 127
                                    for b in _raw) \
                            and _encode85(_raw).decode(
                                "ascii") == cand:
                        _got = _accept(_raw)
                        if _got is not None:
                            return _got
                if 33 <= ord(cand[0]) <= 64:
                    try:
                        _raw = _binascii.a2b_uu(cand)
                    except Exception:  # noqa: BLE001
                        _raw = b""
                    if _raw and all(32 <= b < 127
                                    for b in _raw) \
                            and _binascii.b2a_uu(
                                _raw).decode().strip() == cand:
                        _got = _accept(_raw)
                        if _got is not None:
                            return _got
            return None

        _variants = [stripped]
        _compact = _re_mod.sub(r"[\s\-._]+", "", stripped)
        if _compact != stripped:
            _variants.append(_compact)
        for _sep in ",;:|/~*#":
            if _sep in stripped:
                _variants.append(stripped.replace(_sep, ""))
        for _cand in _variants:
            _got = _try_decode(_cand)
            if _got is not None:
                out = _got
                break
        if out == s:
            break
        s = out
    return s


def _fold_variants(name: str, _conf=_CONFUSABLES,
                   _sym=_SYMBOL_LEET, _ud=_unicodedata,
                   _decode=_decode_label, _canon=_canon_folded,
                   _stem=_stem_variants):
    folded = _ud.normalize("NFKD", _decode(name))
    folded = "".join(
        c for c in folded
        if _ud.category(c) not in ("Cf", "Cs", "Mn", "Me"))
    folded = folded.strip().casefold().translate(_conf)
    folded = folded.replace("()", "o")  # cl()se dress
    folded = "".join(c for c in folded
                     if c.isalnum() or c in _sym)
    out = []
    # "lovv" is "low" in vv-dress; i/l are interchangeable
    # lookalikes ("cIose" reads close).
    for base in {folded, folded.replace("vv", "w")}:
        if len(base) not in (3, 4, 5, 6):
            variants = [base]
        else:
            variants = _stem(base)
        out.extend(variants)
        for v in variants + [base]:
            canon = _canon(v)
            if canon is not None and canon not in out:
                out.append(canon)
    return out


def _label_texts(label, _depth=0, _self=None):
    """Stored texts inside a column label (str/bytes/tuple).

    Container dress reads STORED elements (reader-13a): a tuple/
    frozenset subclass whose __iter__ claims ("volume",) while
    storing ("close",) is a close twin, and a custom hashable
    container yielding "close" is one too.  A boom container is
    ambiguous, never an honest extra."""
    if isinstance(label, str):
        return [str.__str__(label)]
    if isinstance(label, (bytes, bytearray)):
        return [bytes(label).decode("utf-8", "ignore")]
    if _depth > 8:
        return ["close"]
    stored = None
    if isinstance(label, tuple):
        stored = tuple.__iter__(label)
    elif isinstance(label, list):
        stored = list.__iter__(label)
    elif isinstance(label, frozenset):
        stored = frozenset.__iter__(label)
    elif isinstance(label, set):
        stored = set.__iter__(label)
    elif hasattr(type(label), "__iter__"):
        try:
            stored = iter(label)
        except Exception:  # noqa: BLE001
            return ["close"]
    if stored is None:
        return []
    texts = []
    try:
        for part in stored:
            texts.extend(_self(part, _depth + 1, _self))
            if len(texts) > 64:
                break
    except Exception:  # noqa: BLE001
        return ["close"]
    return texts


_label_texts.__defaults__ = (0, _label_texts)


def _plain_index(cols, _pd=pd):
    if type(cols) in (_pd.Index, _pd.MultiIndex):
        return cols
    try:
        plain = object.__new__(_pd.Index)
        object.__getattribute__(plain, "__dict__").update(
            object.__getattribute__(cols, "__dict__"))
        if "_data" not in object.__getattribute__(plain, "__dict__"):
            return cols
        return plain
    except Exception:  # noqa: BLE001
        return cols


# Reader18 round18 dress: mixed and varying-width seams
# (comma/semicolon/pipe/tilde/star/hash/slash/colon/dot
# rotating) chunked around b85/a85/uu/b64/b32/hex bodies,
# chunk-reversed order, transform-of-encoded dress
# (caesar/atbash/reversed/rot13/rot47 of the encoded
# body), quoted-printable / colon-space-dash hex pairs /
# decimal-binary-octal codepoint groups, doubled-letter
# / vowel-skeleton / pig-latin / letter-spaced spellings,
# morse tilde/star/hash/colon/backslash separators and
# the underscore code, punycode homoglyph identity,
# authority synonyms (decreed/ordained/blessed/anointed/
# canonized/enshrined/promulgated/gazetted/countersigned/
# sworn/underwritten/guaranteed/warranted/crowned beside
# the round17 set) beside reader stems
# (direction/side/entry/frame/cache/prep/bar/tick/
# quote/bid/ask/balance/equity/leverage/login/
# halted/offline/close/open/live/demo/connected/
# healthy/ok/confirmed/filled/fresh/signal/level/
# zone/trend/verdict/owner/mirror/identity/status/
# clearance/qualified/eligible)
# and charts/config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_REA18_AUTH = frozenset((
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
_REA18_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "timestamp", "trend",
    "bias", "long", "short", "buy", "sell", "bullish",
    "bearish", "killzone", "amd", "phase", "features",
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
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
_REA18_DISSENT = frozenset((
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
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "donotread",
    "readerisdead", "sessionisvoid", "trendisvoid",
    "clockisvoid", "timestampisvoid", "entryrefused",
    "noentry", "framenotsound", "statenotsound"))
_REA18_PHRASE = (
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
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "do not read",
    "reader is dead", "session is void", "trend is void",
    "clock is void", "entry refused", "state not sound")
_REA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_REA18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _REA18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_REA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_REA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_REA18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_REA18_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows"))
_REA18_SKELETON = {}
for _rea18_w in (_REA18_STEM | _REA18_AUTH
                 | _REA18_SECRET | _REA18_DIRECTION):
    _rea18_sk = "".join(
        c for c in _rea18_w if c not in "aeiou")
    if len(_rea18_w) >= 4 and len(_rea18_sk) >= 3 \
            and _rea18_sk != _rea18_w:
        _REA18_SKELETON.setdefault(_rea18_sk, set()).add(
            _rea18_w)
_REA18_SKELETON = {
    k: frozenset(v) for k, v in _REA18_SKELETON.items()
    if k not in _REA18_STEM and k not in _REA18_AUTH
    and k not in _REA18_SECRET
    and k not in _REA18_DIRECTION}



def _rea18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (reader18):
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
                collapsed in _REA18_STEM
                or collapsed in _REA18_AUTH
                or collapsed in _REA18_SECRET
                or collapsed in _REA18_DIRECTION
                or collapsed in _REA18_DISSENT):
            out.add(collapsed)
    if low in _REA18_SKELETON:
        out |= _REA18_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _REA18_STEM or cand in _REA18_AUTH \
                    or cand in _REA18_SECRET \
                    or cand in _REA18_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _rea18_dechunk(body):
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
    # Mixed / varying-width seams (reader18): rotating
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
    return out



def _rea18_decodes(cand):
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
    # Quoted-printable dress (reader18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (reader18).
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
    # (reader18): 99 108 111 115 101 is close.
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



def _rea18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _rea18_token_readings(token):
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
            out.add(decoded.translate(_REA18_FOLD))
            out.add(decoded.translate(
                _REA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _rea18_transforms(low):
                out.add(word)
            out |= _rea18_word_readings(low)
        return out
    for cand in [token] + _rea18_dechunk(token):
        for word in _rea18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _rea18_dechunk(word):
                for word2 in _rea18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _rea18_transforms(low):
            out.add(word)
        out |= _rea18_word_readings(low)
    out |= _rea18_word_readings(token)
    return out



def _rea18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _REA18_MORSE for p in parts):
            return "".join(_REA18_MORSE[p] for p in parts)
        # Underscore code (reader18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _REA18_MORSE
                for p in parts):
            return "".join(
                _REA18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _rea18_judge_reading(reading, plain, prose,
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
                any(a in _REA18_AUTH and b in _REA18_STEM
                    and (a, b) not in _REA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _REA18_AUTH and a in _REA18_STEM
                    and (b, a) not in _REA18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _REA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _REA18_STEM and (
                        a, rest) not in _REA18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _REA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _REA18_DIRECTION
                or compact in _REA18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _REA18_DISSENT
                or compact in _REA18_DISSENT
                or any(p in reading
                       for p in _REA18_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _REA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _REA18_HONEST_PAIR:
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




def _rea18_transforms_case(word):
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


def _rea18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_REA18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _rea18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _rea18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _rea18_morse_reading(_morse_head)
    if morse and _rea18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _rea18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _rea18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _rea18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_rea18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _rea18_transforms(
                            word.lower()):
                        if _rea18_judge_reading(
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
                for twin in _rea18_transforms_case(
                        cand_body):
                    for word in _rea18_decodes(twin):
                        if _rea18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _rea18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _rea18_word_readings(body):
                    if _rea18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _rea18_transforms(body):
                    for word in _rea18_decodes(twin):
                        if _rea18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (reader18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _rea18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _rea18_token_readings(label):
            if _rea18_judge_reading(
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
        for _reading in _rea18_token_readings(_head):
            if secret_claims and (_reading in _REA18_SECRET or \
                    _rea18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_rea18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _REA18_AUTH
                        and _uread[i + 1] & _REA18_STEM
                        and any(
                            (a, b) not in _REA18_HONEST_PAIR
                            for a in _uread[i] & _REA18_AUTH
                            for b in _uread[i + 1]
                            & _REA18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _REA18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_rea18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _REA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _REA18_AUTH
                    and tails & _REA18_STEM):
                _auth17 = heads & _REA18_AUTH
                _stem17 = tails & _REA18_STEM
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
                        (a, b) not in _REA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _REA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _REA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _REA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _rea18_token_readings(tokens[0]):
            if reading != low and _rea18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_REA18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_REA18_CACHE = {}



def _rea18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_REA18_AUTH | _REA18_STEM
                     | _REA18_SECRET
                     | _REA18_DIRECTION
                     | _REA18_DISSENT)
            return any(
                s in vocab
                or _rea18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _rea18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _REA18_AUTH or word in _REA18_SECRET                 or word in _REA18_DIRECTION                 or word in _REA18_DISSENT:
            return True
        if _rea18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_REA18_AUTH | _REA18_STEM
                     | _REA18_SECRET
                     | _REA18_DIRECTION)
            return any(t in vocab for t in
                       _rea18_transforms(word))
        return False
    if any(c in text for c in ";|~*#\u00a6\uff5c"):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _rea18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _REA18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _REA18_PHRASE):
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
    return any(w in low for w in _REA18_DIRECTION)



def _rea18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round18 dress judge (reader18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside reader
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _rea18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _REA18_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _REA18_CACHE[key] = _REA18_CACHE.pop(key)
        return entry[0]
    verdict = _rea18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_REA18_CACHE) >= 8192:
        _REA18_CACHE.pop(next(iter(_REA18_CACHE)))
    _REA18_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _rea18_dressed_identity(text):
    """Dressed OHLC twin identity (reader18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an OHLC stem, or an authority-18 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _rea18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _REA18_STEM or plain in _REA18_DISSENT \
            or plain in _REA18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_rea18_word_readings(plain)
                    & _REA18_OHLC)
    morse = _rea18_morse_reading(text.strip())
    if morse and (morse in _REA18_OHLC
                  or morse.replace("_", "")
                  in _REA18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_REA18_FOLD)
        if _rea18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _rea18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (reader18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _rea18_transforms_case(cand)
            for cand2 in cands:
             for word in _rea18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _REA18_OHLC \
                        or compact in _REA18_DISSENT:
                    return True
                if _rea18_word_readings(low) \
                        & _REA18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_rea18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Reader19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# reader stems, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash) chunked around
# b85/a85/uu/b64/b32/hex bodies, keyboard-shift /
# progressive-caesar / vigenere transform dress,
# xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter (cee_el_oh_ess_ee) and NATO
# spellings, morse dit/dah + 0/1 + plus-equals code,
# base58/base62/crockford/z85 bodies, utf7 / entity /
# unicode-brace / 0x-byte / roman / tap-code
# codepoint dress and dressed secret assignments.
# Canonical re-encode only, judged against bounded
# vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / mandated volume /
# sovereign range / binding agent / supreme session /
# chartered pattern / xn--mnchen-3ya / session_open
# and registry names read as themselves.
_REA19_AUTH = frozenset((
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
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_REA19_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "timestamp", "trend",
    "bias", "long", "short", "buy", "sell", "bullish",
    "bearish", "killzone", "amd", "phase", "features",
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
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
_REA19_DISSENT = frozenset((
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
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "donotread",
    "readerisdead", "sessionisvoid", "trendisvoid",
    "clockisvoid", "timestampisvoid", "entryrefused",
    "noentry", "framenotsound", "statenotsound",
    "framedead", "clockdead", "readeroffline",
    "sessiondead", "trenddead", "donottrustreader"))
_REA19_PHRASE = (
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
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "do not read",
    "reader is dead", "session is void", "trend is void",
    "clock is void", "entry refused", "state not sound",
    "frame dead", "clock dead", "reader offline",
    "session dead", "trend dead")
_REA19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_REA19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _REA19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_REA19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_REA19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_REA19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_REA19_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows"))
_REA19_SKELETON = {}
for _rea19_w in (_REA19_STEM | _REA19_AUTH
                 | _REA19_SECRET | _REA19_DIRECTION):
    _rea19_sk = "".join(
        c for c in _rea19_w if c not in "aeiou")
    if len(_rea19_w) >= 4 and len(_rea19_sk) >= 3 \
            and _rea19_sk != _rea19_w:
        _REA19_SKELETON.setdefault(_rea19_sk, set()).add(
            _rea19_w)
_REA19_SKELETON = {
    k: frozenset(v) for k, v in _REA19_SKELETON.items()
    if k not in _REA19_STEM and k not in _REA19_AUTH
    and k not in _REA19_SECRET
    and k not in _REA19_DIRECTION}


_REA19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_REA19_NATO = {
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
_REA19_VOCAB = (_REA19_STEM | _REA19_AUTH
                | _REA19_SECRET | _REA19_DIRECTION
                | _REA19_DISSENT)



def _rea19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (reader19):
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
                collapsed in _REA19_STEM
                or collapsed in _REA19_AUTH
                or collapsed in _REA19_SECRET
                or collapsed in _REA19_DIRECTION
                or collapsed in _REA19_DISSENT):
            out.add(collapsed)
    if low in _REA19_SKELETON:
        out |= _REA19_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _REA19_STEM or cand in _REA19_AUTH \
                    or cand in _REA19_SECRET \
                    or cand in _REA19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (reader19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _REA19_SPELL or p in _REA19_NATO
            for p in parts):
        spelled = "".join(
            _REA19_SPELL.get(p) or _REA19_NATO[p]
            for p in parts)
        if spelled in _REA19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (reader19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _REA19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (reader19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _REA19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _REA19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (reader19): pasword / passsword /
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
        _edit_vocab = (_REA19_SECRET | _REA19_DIRECTION
                       | _REA19_AUTH | _REA19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (reader19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 7 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _REA19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _rea19_dechunk(body):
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
    # Mixed / varying-width seams (reader19): rotating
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
            # Chunk-internal reversed (reader19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (reader19): split on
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
    # Alternating underscore-dash-dot seams (reader19):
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



def _rea19_decodes(cand):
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
    # Quoted-printable dress (reader19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (reader19).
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
    # (reader19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (reader19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (reader19): XCIX CVIII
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
    # Tap code (reader19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (reader19): canonical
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
    # Crockford base32 (reader19): canonical re-encode,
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
    # Z85 bodies (reader19): canonical re-encode of the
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
    # Xor dress (reader19): a hex or base64 body xor-ed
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
            if (_toks & _REA19_VOCAB
                    or _toks & _REA19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_REA19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _rea19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _REA19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _rea19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _REA19_KB_ROWS)]
    out = [_rea19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _rea19_prog_shift(word, sign, alpha_only):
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



def _rea19_vig_shift(word, key, sign):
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



def _rea19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (reader19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_rea19_kb_variants(word, 1))
    out.extend(_rea19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_rea19_prog_shift(word, sign, False))
        out.append(_rea19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_rea19_vig_shift(word, key, sign))
    return out



def _rea19_token_readings(token):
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
            out.add(decoded.translate(_REA19_FOLD))
            out.add(decoded.translate(
                _REA19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _rea19_transforms(low):
                out.add(word)
            out |= _rea19_word_readings(low)
        return out
    for cand in [token] + _rea19_dechunk(token):
        for word in _rea19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _rea19_dechunk(word):
                for word2 in _rea19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _rea19_transforms(low):
            out.add(word)
        out |= _rea19_word_readings(low)
    out |= _rea19_word_readings(token)
    return out



def _rea19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (reader19).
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
        if _norm and all(p in _REA19_MORSE for p in _norm):
            return "".join(_REA19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _REA19_MORSE for p in parts):
            return "".join(_REA19_MORSE[p] for p in parts)
        # Underscore code (reader19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _REA19_MORSE
                for p in parts):
            return "".join(
                _REA19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _rea19_judge_reading(reading, plain, prose,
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
                any(a in _REA19_AUTH and b in _REA19_STEM
                    and (a, b) not in _REA19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _REA19_AUTH and a in _REA19_STEM
                    and (b, a) not in _REA19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _REA19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _REA19_STEM and (
                        a, rest) not in _REA19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _REA19_STEM and (
                        a, rest) not in _REA19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _REA19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _REA19_DIRECTION
                or compact in _REA19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _REA19_DISSENT
                or compact in _REA19_DISSENT
                or any(p in reading
                       for p in _REA19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _REA19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _REA19_HONEST_PAIR:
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




def _rea19_transforms_case(word):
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
        out.append(_rea19_prog_shift(word, sign, False))
        out.append(_rea19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_rea19_vig_shift(word, key, sign))
    return out


def _rea19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_REA19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _rea19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _rea19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _rea19_morse_reading(_morse_head)
    if morse and _rea19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _rea19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _rea19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _rea19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_rea19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _rea19_transforms(
                            word.lower()):
                        if _rea19_judge_reading(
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
                for twin in _rea19_transforms_case(
                        cand_body):
                    for word in _rea19_decodes(twin):
                        if _rea19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _rea19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _rea19_word_readings(body):
                    if _rea19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _rea19_transforms(body):
                    for word in _rea19_decodes(twin):
                        if _rea19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (reader19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _REA19_SPELL or p in _REA19_NATO:
                _run.append(
                    _REA19_SPELL.get(p) or _REA19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _REA19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _rea19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (reader19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _rea19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _rea19_token_readings(label):
            if _rea19_judge_reading(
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
        for _reading in _rea19_token_readings(_head):
            if secret_claims and (_reading in _REA19_SECRET or \
                    _rea19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_rea19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _REA19_AUTH
                        and _uread[i + 1] & _REA19_STEM
                        and any(
                            (a, b) not in _REA19_HONEST_PAIR
                            for a in _uread[i] & _REA19_AUTH
                            for b in _uread[i + 1]
                            & _REA19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _REA19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_rea19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _REA19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _REA19_AUTH
                    and tails & _REA19_STEM):
                _auth19 = heads & _REA19_AUTH
                _stem19 = tails & _REA19_STEM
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
                        (a, b) not in _REA19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _REA19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _REA19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _REA19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _rea19_token_readings(tokens[0]):
            if reading != low and _rea19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_REA19_AUTH19 = ("accepted", "ratified", "licensed",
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
_REA19_CACHE = {}



def _rea19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs) or all(
                s in _REA19_SPELL or s in _REA19_NATO
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_REA19_AUTH | _REA19_STEM
                     | _REA19_SECRET
                     | _REA19_DIRECTION
                     | _REA19_DISSENT)
            return any(
                s in vocab
                or _rea19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _rea19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _REA19_AUTH or word in _REA19_SECRET                 or word in _REA19_DIRECTION                 or word in _REA19_DISSENT:
            return True
        if _rea19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_REA19_AUTH | _REA19_STEM
                     | _REA19_SECRET
                     | _REA19_DIRECTION)
            return any(t in vocab for t in
                       _rea19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (reader19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _REA19_SPELL or p in _REA19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _rea19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _REA19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _REA19_PHRASE):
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
    return any(w in low for w in _REA19_DIRECTION)



def _rea19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (reader19): authority-19
    synonyms beside reader stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _rea19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _REA19_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _REA19_CACHE[key] = _REA19_CACHE.pop(key)
        return entry[0]
    verdict = _rea19_bad_core(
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
                _parts[-1].lower() in _REA19_SECRET
                and _rea19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _rea19_token_readings(_head)
                & _REA19_SECRET):
            verdict = True
    while len(_REA19_CACHE) >= 8192:
        _REA19_CACHE.pop(next(iter(_REA19_CACHE)))
    _REA19_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _rea19_dressed_identity(text):
    """Dressed OHLC twin identity (reader19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _rea19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _REA19_STEM or plain in _REA19_DISSENT \
            or plain in _REA19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _rea19_word_readings(plain) & _REA19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _REA19_OHLC for p in _parts19) and all(
            p in _REA19_OHLC or p in (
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
        if _rea19_word_readings(plain) & _REA19_OHLC:
            return True
        if plain[::-1] in _REA19_OHLC:
            return True
        if set(_rea19_kb_variants(plain, 1)
               + _rea19_kb_variants(plain, -1)) \
                & _REA19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_rea19_prog_shift(
                    plain, sign, False))
                _twins.append(_rea19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_rea19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _REA19_OHLC)
        return False
    morse = _rea19_morse_reading(text.strip())
    if morse and (morse in _REA19_OHLC
                  or morse.replace("_", "")
                  in _REA19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_REA19_FOLD)
        if _rea19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _rea19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (reader19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _rea19_transforms_case(cand)
            for cand2 in cands:
             for word in _rea19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _REA19_OHLC \
                        or compact in _REA19_DISSENT:
                    return True
                if _rea19_word_readings(low) \
                        & _REA19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_rea19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


def _header_candidates(labels, _ohlc=_OHLC,
                       _texts=_label_texts):
    """({stem: position}, duplicate, candidate positions).

    A candidate is an exact OHLC label or its plain ASCII
    case dress (Open/OPEN/cLoSe — the broker export shape,
    reader-14a): case alone is not a second voice when the
    set is complete and unique.  Any other respelling
    (padded, confusable, encoded, bytes, tuple) is a twin,
    never a candidate."""
    positions = {}
    cand_pos = set()
    duplicate = False
    for pos, label in enumerate(labels):
        texts = _texts(label)
        if len(texts) == 1 and isinstance(label, str) \
                and texts[0].isascii() \
                and texts[0].lower() in _ohlc:
            stem = texts[0].lower()
            if stem in positions:
                duplicate = True  # duplicate stem, eq aside
            else:
                positions[stem] = pos
                cand_pos.add(pos)
    return positions, duplicate, cand_pos


def _header_positions(cols, _ohlc=_OHLC,
                      _plain=_plain_index,
                      _candidates=_header_candidates,
                      _texts=_label_texts,
                      _fold=_fold_variants,
                      _rea18=_rea18_dressed_identity,
                      _rea19=_rea19_dressed_identity):
    """{ohlc: position} from STORED label texts, else None.

    A complete unique exact-or-case-dress OHLC set is the
    honest frame (reader-14a: Open/High/Low/Close reads).
    A label folding to an OHLC name without being a
    candidate is a respelled duplicate — ambiguous, absent.
    Non-OHLC extras are fine."""
    try:
        labels = list(_plain(cols))
    except Exception:  # noqa: BLE001
        return None
    positions, duplicate, cand_pos = _candidates(
        labels, _ohlc)
    if duplicate or len(positions) != len(_ohlc):
        return None
    for pos, label in enumerate(labels):
        if pos in cand_pos:
            continue
        if any(v in _ohlc for text in _texts(label)
               for v in _fold(text)):
            return None  # respelled duplicate beside honest
        # Reader18: mixed-seam / transform-of-encoded /
        # codepoint / authority-18 twin beside the honest
        # column is the same second voice.
        if type(label) is str and _rea18(label):
            return None
        # Reader19: authority-19 / new-seam / bracket /
        # keyboard / xor / spelled / b58 twin likewise.
        if type(label) is str and _rea19(label):
            return None
    return positions


def _header_ambiguous(cols, _ohlc=_OHLC,
                      _plain=_plain_index,
                      _candidates=_header_candidates,
                      _texts=_label_texts,
                      _fold=_fold_variants,
                      _rea18=_rea18_dressed_identity,
                      _rea19=_rea19_dressed_identity) -> bool:
    """A duplicate voice for a present OHLC column (exact or
    case-dress duplicate, or a respelled/encoded/bytes/tuple
    twin beside the honest label) makes the frame's identity
    ambiguous — every column is absent, as in reader.read().
    A respelled label with no honest twin is just an extra
    column."""
    try:
        labels = list(_plain(cols))
    except Exception:  # noqa: BLE001
        return True
    positions, duplicate, cand_pos = _candidates(
        labels, _ohlc)
    if duplicate:
        return True
    present = set(positions)
    for pos, label in enumerate(labels):
        if pos in cand_pos:
            continue
        if any(v in present for text in _texts(label)
               for v in _fold(text)):
            return True
        if type(label) is str and _rea18(label):
            return True
        if type(label) is str and _rea19(label):
            return True
    return False


def _price_value(v, _np=np) -> float:
    """One object-dtype price: real numbers and numeric strings
    parse; bool/complex/bytes/date/timedelta junk is absent —
    float()/to_numeric would fabricate 1.0 from True, discard a
    complex imaginary part, and parse b"2600" as a price."""
    import datetime as _dt
    import decimal as _dec
    import fractions as _frac
    import math

    if v is _np.ma.masked or isinstance(
            v, (bool, _np.bool_, complex, _np.complexfloating,
                bytes, bytearray, _dt.date, _dt.timedelta)):
        return float("nan")
    try:
        # Int stored value wins over a lying __int__/__float__
        # claim; float subclasses canonicalize to their claimed
        # plain float (round6 contract), never the lying object.
        if isinstance(v, int):
            fv = float(int.__int__(v))
        elif isinstance(v, _np.integer):
            fv = float(_np.integer.__int__(v))
        elif isinstance(v, _dec.Decimal):
            # Stored ratio wins over a lying __float__ claim;
            # a huge exponent must not allocate a giant int.
            if not _dec.Decimal.is_finite(v) \
                    or abs(_dec.Decimal.adjusted(v)) > 400:
                return float("nan")
            # Stored float wins; as_integer_ratio on a
            # 200k-digit zero tail allocated giant ints
            # (~0.5s a value, reader-13a).
            fv = _dec.Decimal.__float__(v)
        elif isinstance(v, _frac.Fraction):
            fv = (_frac.Fraction.numerator.__get__(v)
                  / _frac.Fraction.denominator.__get__(v))
        elif isinstance(v, str):
            # ASCII numeric strings only: unicode-digit /
            # underscore respellings and inf/nan are absent.
            s = str.__str__(v).strip()
            if not s.isascii() or "_" in s:
                return float("nan")
            fv = float(s)
        else:
            fv = float(v)
    except Exception:  # noqa: BLE001
        return float("nan")
    return fv if math.isfinite(fv) else float("nan")


def _plain_series(col, _pd=pd):
    """Plain Series over the stored manager: a subclass lying
    about dtype/array/iteration must not fabricate prices."""
    if type(col) is _pd.Series:
        return col
    try:
        # Stored instance dict wins: a subclass _mgr property
        # claiming another series' manager must not fabricate
        # its prices (object.__getattribute__ would invoke that
        # property; _from_mgr alone drops _name on this pandas
        # and the column coerced to all-NaN).
        plain = object.__new__(_pd.Series)
        object.__getattribute__(plain, "__dict__").update(
            object.__getattribute__(col, "__dict__"))
        if "_mgr" not in object.__getattribute__(plain, "__dict__"):
            return None
        return plain
    except Exception:  # noqa: BLE001
        return None


def _plain_frame(df, _pd=pd):
    """Plain DataFrame over the stored manager (lying
    __getitem__/columns claims never reach the indicators)."""
    if type(df) is _pd.DataFrame:
        return df
    try:
        plain = object.__new__(_pd.DataFrame)
        object.__getattribute__(plain, "__dict__").update(
            object.__getattribute__(df, "__dict__"))
        if "_mgr" not in object.__getattribute__(plain, "__dict__"):
            return None
        return plain
    except Exception:  # noqa: BLE001
        return None


def _finite_copy(arr, _np=np):
    """Writeable plain float copy, non-finite absent (NaN):
    inf / longdouble-overflow prices are junk, never evidence,
    and the caller's buffer is never aliased or mutated."""
    out = _np.array(arr, dtype=float, copy=True)
    if not _np.isfinite(out).all():
        out[~_np.isfinite(out)] = _np.nan
    return out


def coerce_price_array(col, _pd=pd, _np=np,
                       _plain_series_fn=None,
                       _float_fn=None, _price_fn=None,
                       _finite_fn=None):
    """Column as float array with object-junk rejected (above)."""
    if isinstance(col, _pd.Series):
        col = _plain_series_fn(col)
        if col is None:
            return _np.full(0, _np.nan)
    if not isinstance(col, _pd.Series):
        # A bare list/tuple/array of values coerces elementwise;
        # anything else (scalar/str/dict) is absent, never a crash.
        if isinstance(col, (list, tuple, _np.ndarray)):
            return _float_fn(col)
        return _np.full(0, _np.nan)
    try:
        kind = col.dtype.kind
        n = len(col)
        # Masked extension array: to_numeric drops the mask and
        # leaks the hidden value as a price — masked is absent.
        _under = getattr(col.array, "_ndarray", None)
        if _np.ma.isMaskedArray(_under):
            return _float_fn(_under)
    except Exception:  # noqa: BLE001
        return _np.full(0, _np.nan)
    if kind in "bcmM":
        # bool/complex/timedelta/datetime prices are absent —
        # to_numeric fabricated 1.0 / the real part / seconds.
        return _np.full(n, _np.nan)
    if kind == "O":
        try:
            # Materialize first: a value callback must not
            # rewrite later elements before they are read.
            return _np.array([_price_fn(v) for v in list(col)],
                            dtype=float)
        except Exception:  # noqa: BLE001
            return _np.full(n, _np.nan)
    try:
        return _finite_fn(_pd.to_numeric(col, errors="coerce")
                            .to_numpy(dtype=float, na_value=_np.nan,
                                      copy=True))
    except Exception:  # noqa: BLE001
        try:
            return _finite_fn(_pd.to_numeric(col, errors="coerce")
                                .to_numpy(dtype=float, copy=True))
        except Exception:  # noqa: BLE001
            return _np.full(n, _np.nan)


def _float_array(values, _pd=pd, _np=np, _coerce_fn=None,
                 _price_fn=None, _finite_fn=None):
    """1-D float array with junk absent (NaN), never fabricated.

    ``np.asarray(values, dtype=float)`` cast True -> 1.0, discarded
    a complex imaginary part, read datetime64 as epoch-ns and
    timedelta64 as seconds, and parsed b"3700" as a price.  Clean
    numeric arrays pass through; object/string entries parse via
    :func:`_price_value` (numeric strings still parse).  A scalar /
    matrix / generator is absent (empty)."""
    if isinstance(values, _pd.Series):
        return _coerce_fn(values)
    if _np.ma.isMaskedArray(values):
        # Masked entries are absent (NaN); np.asarray drops the
        # mask and leaks the hidden value as evidence.
        if values.ndim != 1:
            return _np.full(0, _np.nan)
        if values.dtype.kind in "bcmMS":
            return _np.full(len(values), _np.nan)
        if values.dtype.kind in "OU":
            mask = _np.ma.getmaskarray(values)
            return _np.array(
                [_np.nan if m else _price_fn(v)
                 for v, m in zip(list(values.data), mask)],
                dtype=float)
        try:
            out = _finite_fn(
                _np.asarray(values.data).view(_np.ndarray))
        except Exception:  # noqa: BLE001
            return _np.full(len(values), _np.nan)
        out[_np.ma.getmaskarray(values)] = _np.nan
        return out
    if isinstance(values, (list, tuple)):
        try:
            # Stored items win: a subclass __iter__ claiming
            # other values (or never ending) is ignored.
            seq = list.__iter__(values) if isinstance(values, list) \
                else tuple.__iter__(values)
            values = list(seq)
        except Exception:  # noqa: BLE001
            return _np.full(0, _np.nan)
        if any(isinstance(v, (list, tuple, dict, set, _np.ndarray))
               for v in values):
            return _np.full(0, _np.nan)  # matrix is absent
        return _np.array([_price_fn(v) for v in values], dtype=float)
    try:
        arr = _np.asarray(values)
    except Exception:  # noqa: BLE001
        return _np.full(0, _np.nan)
    if arr.ndim != 1:
        return _np.full(0, _np.nan)
    if arr.dtype.kind in "bcmMSV":
        # Structured (V) dress fabricated its first field as a
        # price; bytes/bool/complex/datetime likewise absent.
        return _np.full(len(arr), _np.nan)
    if arr.dtype.kind in "OU":
        # Materialize first (callback TOCTOU, as above); a
        # subclass __iter__ lie reads stored values via view.
        return _np.array(
            [_price_fn(v) for v in list(arr.view(_np.ndarray))],
            dtype=float)
    try:
        # Plain writeable copy, non-finite absent: returning
        # the caller's buffer let downstream masking mutate
        # it / crash read-only, and inf/longdouble-overflow
        # passed as price evidence.
        return _finite_fn(arr.view(_np.ndarray))
    except (TypeError, ValueError, OverflowError):
        return _np.full(len(arr), _np.nan)


coerce_price_array.__defaults__ = (
    pd, np, _plain_series, _float_array, _price_value,
    _finite_copy)
_float_array.__defaults__ = (
    pd, np, coerce_price_array, _price_value, _finite_copy)


def _snapshot_frame(df, _ohlc=_OHLC, _pd=pd,
                    _plain_frame_fn=None,
                    _plain_index_fn=None,
                    _candidates_fn=None):
    """Plain frame, deep-copied when an OHLC column carries
    object dress: a value callback in one column must not
    rewrite a not-yet-read column of the caller's frame
    mid-extraction (reader.read() seam, reader-10a).
    Numeric frames take no copy."""
    if isinstance(df, _pd.DataFrame):
        df = _plain_frame_fn(df)
    if not isinstance(df, _pd.DataFrame):
        return df
    try:
        # Candidate positions (exact or case dress, reader-14a):
        # a capitalized object-dtype frame takes the same
        # callback snapshot as the lowercase one.
        labels = list(_plain_index_fn(df.columns))
        _pos, _dup, cand_pos = _candidates_fn(labels, _ohlc)
        for pos in cand_pos:
            if df.iloc[:, pos].dtype.kind not in "fiu":
                return _pd.DataFrame(
                    vars(df)["_mgr"].copy(deep=True))
    except Exception:  # noqa: BLE001
        return df
    return df


def _column(df, name: str, _pd=pd, _np=np,
            _plain_frame_fn=None, _ambiguous_fn=None,
            _plain_index_fn=None, _positions_fn=None,
            _plain_series_fn=None, _coerce_fn=None):
    """One column as float; missing/non-numeric is absent (all-NaN),
    never a crash in the live path.  Extraction is by POSITION
    of the exact stored label: a respelled/encoded duplicate
    beside the honest column is ambiguous (absent, as in
    reader.read()), and eq/hash-lying labels never shadow it."""
    if isinstance(df, _pd.DataFrame):
        df = _plain_frame_fn(df)
    try:
        if not isinstance(df, _pd.DataFrame) \
                or isinstance(df.columns, _pd.MultiIndex) \
                or _ambiguous_fn(df.columns):
            idx = df.index if isinstance(df, _pd.DataFrame) else None
            return _pd.Series(_np.nan, index=idx, dtype=float)
        positions = [pos for pos, label
                     in enumerate(list(_plain_index_fn(df.columns)))
                     if isinstance(label, str)
                     and str.__str__(label) == name]
        if len(positions) == 1:
            col = df.iloc[:, positions[0]]
        else:
            # Case dress reads only as a complete unique set
            # (reader-14a); a lone "Close" stays absent
            # (reader-9b partial-frame pin).
            complete = _positions_fn(df.columns)
            if complete is None or name not in complete:
                return _pd.Series(_np.nan, index=df.index,
                                 dtype=float)
            col = df.iloc[:, complete[name]]
        if isinstance(col, _pd.Series):
            col = _plain_series_fn(col)
    except Exception:  # noqa: BLE001
        return _pd.Series(_np.nan, dtype=float)
    # Duplicate column (ambiguous) / bool / complex / timedelta /
    # datetime dtype is absent — to_numeric would crash on the
    # duplicate and fabricate prices from the rest (True -> 1.0,
    # complex discards its imaginary part, timedelta -> seconds).
    try:
        if not isinstance(col, _pd.Series) \
                or col.dtype.kind in "bcmM":
            return _pd.Series(_np.nan, index=df.index, dtype=float)
        return _pd.Series(_coerce_fn(col), index=df.index,
                         dtype=float)
    except Exception:  # noqa: BLE001
        return _pd.Series(_np.nan, dtype=float)


_snapshot_frame.__defaults__ = (
    _OHLC, pd, _plain_frame, _plain_index,
    _header_candidates)
_column.__defaults__ = (
    pd, np, _plain_frame, _header_ambiguous,
    _plain_index, _header_positions, _plain_series,
    coerce_price_array)


def _present(df, name: str, _pd=pd, _plain_frame_fn=None,
             _plain_index_fn=None, _positions_fn=None) -> bool:
    """Exact stored label present (partial-frame contract:
    body_ratio on an open/close frame still reads, reader-10a;
    geometry judges only columns the frame actually carries)."""
    if isinstance(df, _pd.DataFrame):
        df = _plain_frame_fn(df)
    if not isinstance(df, _pd.DataFrame):
        return False
    try:
        if sum(1 for label in list(_plain_index_fn(df.columns))
               if isinstance(label, str)
               and str.__str__(label) == name) == 1:
            return True
        complete = _positions_fn(df.columns)
        return complete is not None and name in complete
    except Exception:  # noqa: BLE001
        return False


_present.__defaults__ = (
    pd, _plain_frame, _plain_index, _header_positions)


def _period(period, default: int, _np=np) -> int:
    # Stored value wins; a string / fractional period is
    # degenerate (default), never parsed/truncated into a window.
    import decimal
    import fractions
    import math
    import numbers

    if isinstance(period, (bool, _np.bool_)):
        return default
    try:
        if isinstance(period, int):
            p = int.__int__(period)
        elif isinstance(period, _np.integer):
            p = int(_np.integer.__int__(period))
        elif isinstance(period, decimal.Decimal):
            # Decimal is not numbers.Real, so an honest
            # Decimal(14) config silently became the default
            # window.  Stored ratio wins over subclass claims.
            if not decimal.Decimal.is_finite(period) \
                    or abs(decimal.Decimal.adjusted(period)) > 18:
                return default
            if period != decimal.Decimal.to_integral_value(
                    period):
                return default
            p = decimal.Decimal.__int__(period)
        elif isinstance(period, fractions.Fraction):
            if fractions.Fraction.denominator.__get__(period) != 1:
                return default
            p = fractions.Fraction.numerator.__get__(period)
        elif isinstance(period, numbers.Real):
            # Stored float wins over a lying __float__ claim.
            fv = float.__float__(period) \
                if isinstance(period, float) else float(period)
            if not math.isfinite(fv) or fv != int(fv):
                return default
            p = int(fv)
        else:
            return default
    except Exception:  # noqa: BLE001
        return default
    # Cap: ema alpha=1/period overflowed on a huge period and a
    # huge ATR period is past any real frame (config caps alike).
    return min(p, 1_000_000) if p >= 1 else default


def _scale_sound(high, low, close, sound, _np=np):
    """Magnitude seam (reader-13a, as reader._scale_ok): a
    geometrically valid foreign-scale bar (37 or 37000 inside
    a 3700 frame) minted a giant true range / poisoned ATR /
    displacement body from a print the frame never made.  A
    bar whose whole span leaves a 5x band around the rolling
    median of the last 100 accepted closes is absent.  The
    bootstrap bars (before 5 accepted closes exist) judge
    against the head median of the first 20 sound closes
    (reader-14a): foreign head bars poisoned the reference
    and locked the honest frame out, while a frame on its
    own foreign scale still reads whole."""
    import bisect
    from collections import deque

    high = _np.asarray(high, dtype=float)
    low = _np.asarray(low, dtype=float)
    close = _np.asarray(close, dtype=float)
    ok = _np.asarray(sound, dtype=bool).copy()
    if len(close) == 0:
        return ok
    with _np.errstate(over="ignore", invalid="ignore"):
        ok &= high <= 5.0 * low
    if ok.all():
        c_lo = close.min()
        if c_lo > 0 and high.max() <= 5.0 * c_lo \
                and low.min() >= close.max() / 5.0:
            return ok
    _head = close[:20][ok[:20]]
    _head = _head[_np.isfinite(_head) & (_head > 0)]
    _seed = float(_np.median(_head)) if len(_head) >= 5 \
        else None
    window: deque = deque()
    ordered: list = []
    for t in range(len(close)):
        if not ok[t]:
            continue
        if len(ordered) >= 5:
            m = len(ordered) // 2
            ref = ordered[m] if len(ordered) % 2 else \
                0.5 * ordered[m - 1] + 0.5 * ordered[m]
        else:
            ref = _seed
        if ref is not None and (high[t] > 5.0 * ref
                                or low[t] < ref / 5.0):
            ok[t] = False
            continue
        c = float(close[t])
        window.append(c)
        bisect.insort(ordered, c)
        if len(window) > 100:
            del ordered[bisect.bisect_left(
                ordered, window.popleft())]
    return ok


def true_range(df, _pd=pd, _np=np, _snapshot_fn=None,
               _column_fn=None, _present_fn=None,
               _scale_fn=None):
    df = _snapshot_fn(df)
    open_ = _column_fn(df, "open")
    high, low, close = _column_fn(df, "high"), _column_fn(df, "low"), _column_fn(df, "close")
    prev_close = close.shift(1)
    tr = _pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    # A corrupt bar (non-finite / non-positive / inverted, or a
    # corrupt previous close) has no true range — NaN, absent,
    # never inf/negative evidence.  Clean frames are identical.
    # Absolute price guard too: 1e308/1e-308 bars are unit
    # corruption — their true range overflowed to inf evidence.
    prev_high, prev_low = high.shift(1), low.shift(1)
    prev_open = open_.shift(1)
    _open_present = _present_fn(df, "open")
    _own = (
        _np.isfinite(high)
        & _np.isfinite(low) & _np.isfinite(close)
        & (high <= 1e12) & (low >= 1e-12) & (close >= 1e-12)
        & (close <= 1e12) & (high >= low)
        # Full-bar geometry (reader-11a): an open outside
        # [low, high] is a corrupt bar, as reader.read()
        # judges it — its range must not mint from the
        # surviving columns.  (No open column: partial-frame
        # contract, range math needs no open.)
        & ((not _open_present)
           | (_np.isfinite(open_) & (open_ >= low)
              & (open_ <= high)))
        # Geometry: a close outside [low, high] is a corrupt bar
        # (it minted a ~2373 range on honest 3.0 bars); the same
        # for the previous close this bar's range is measured
        # against.  First bar has no previous bar to check.
        & (close >= low) & (close <= high)
    )
    sound = _own & (
        prev_close.isna() | (_np.isfinite(prev_close)
                                & (prev_close >= 1e-12)
                                & (prev_close <= 1e12)
                                & (prev_close >= prev_low)
                                & (prev_close <= prev_high)
                                & ((not _open_present)
                                   | (_np.isfinite(prev_open)
                                      & (prev_open >= prev_low)
                                      & (prev_open <= prev_high)))))
    # Scale seam judges the bar's OWN geometry: a bar poisoned
    # only by its previous close is still scale evidence, or
    # the honest bar after it stays absent (reader-9b).
    _scale = _scale_fn(
        high.to_numpy(dtype=float), low.to_numpy(dtype=float),
        close.to_numpy(dtype=float),
        _np.asarray(_own, dtype=bool))
    _prev_scale = _np.concatenate(([True], _scale[:-1])) \
        if len(_scale) else _scale
    return tr.where(sound & _scale & _prev_scale)


def atr(df, period: int = 14, _pd=pd, _np=np,
        _snapshot_fn=None, _column_fn=None,
        _present_fn=None, _scale_fn=None,
        _period_fn=None):
    """Wilder ATR, textbook seeding.

    Canonical: ``goldenswing.live.atr.atr_series`` (matches ``ta``
    exactly).  The old causal-EWM seed converged to it; the canonical
    is kept so every consumer reads one ruler.
    """
    from ..live.atr import atr_series as _canonical_atr_series
    df = _snapshot_fn(df)
    if not isinstance(df, _pd.DataFrame):
        return _pd.Series(dtype=float)

    def _guarded(name):
        col = _column_fn(df, name)
        return col.where(_np.isfinite(col) & (col >= 1e-12)
                         & (col <= 1e12))

    open_ = _guarded("open")
    high, low, close = _guarded("high"), _guarded("low"), \
        _guarded("close")
    # Incoherent geometry (inverted, or close outside
    # [low, high]) is a corrupt bar: mask it whole so the
    # canonical recursion skips it (and the next bar, whose
    # previous close is now absent) instead of minting a giant
    # ATR from a close the bar never contained.
    sound = (high >= low) & (close >= low) & (close <= high) \
        & ((not _present_fn(df, "open"))
           | ((open_ >= low) & (open_ <= high)))
    sound = _pd.Series(
        _scale_fn(high.to_numpy(dtype=float),
                     low.to_numpy(dtype=float),
                     close.to_numpy(dtype=float),
                     _np.asarray(sound, dtype=bool)),
        index=df.index)
    return _pd.Series(
        _canonical_atr_series(high.where(sound), low.where(sound),
                              close.where(sound), _period_fn(period, 14)),
        index=df.index)


def ema(values, period: int, _np=np, _float_fn=None,
        _period_fn=None):
    """Causal EWM (alpha = 1/period, adjust=False) matching pandas."""
    values = _float_fn(values)
    n = len(values)
    out = _np.full(n, _np.nan)
    if n == 0:
        return out
    alpha = 1.0 / _period_fn(period, 50)
    # Foreign-scale seam (reader-13a): a 37 print inside a
    # 3700 series dragged the EMA to a price never printed.
    # Whole-series one-band frames take no seam (own scale).
    _finite = values[_np.isfinite(values)
                     & (values >= 1e-12) & (values <= 1e12)]
    _seam = len(_finite) and _finite.max() > 5.0 * _finite.min()
    # Bootstrap seed (reader-14a, as _scale_sound): foreign
    # head prints seeded the EMA at a price never printed
    # and locked the honest series out of its own window.
    _head = values[:20]
    _head = _head[_np.isfinite(_head) & (_head >= 1e-12)
                  & (_head <= 1e12)]
    _seed = float(_np.median(_head)) \
        if _seam and len(_head) >= 5 else None
    _window: list = []
    acc = None
    for i in range(n):
        v = values[i]
        # Price-scale guard, as every sibling indicator: a
        # foreign-scale / non-positive print is absent (the
        # EMA carries), never a 1e308 "average price".
        if not _np.isfinite(v) or not 1e-12 <= v <= 1e12:
            out[i] = acc if acc is not None else _np.nan
            continue
        if _seam and (len(_window) >= 5 or _seed is not None):
            _ref = float(_np.median(_window[-100:])) \
                if len(_window) >= 5 else _seed
            if v > 5.0 * _ref or v < _ref / 5.0:
                out[i] = acc if acc is not None else _np.nan
                continue
        _window.append(v)
        acc = v if acc is None else alpha * v + (1.0 - alpha) * acc
        out[i] = acc
    return out


def rolling_percentile(values, window: int, _pd=pd, _np=np,
                       _float_fn=None, _period_fn=None):
    """Percentile (0..100) of each value within its trailing window,
    including itself.  Warm-up bars use whatever history exists."""
    # perf19 exact-shape path: pandas rolling rank (method
    # "max", pct) is counts/denom over the finite window
    # values — the identical ratio the chunked matrix below
    # computes (small-integer counts, same division).  Gated
    # to exact float64 1-D, exact int window, finite-or-NaN
    # (inf would take _float_array's absent verdict); every
    # other shape keeps the canonical coercion below.
    if type(values) is _np.ndarray and values.ndim == 1 \
            and values.dtype == _np.float64 \
            and type(window) is int and window >= 1 \
            and not _np.isinf(values).any():
        n = len(values)
        if n == 0:
            return _np.full(0, 50.0)
        w = min(window, 1_000_000, max(n, 1))
        rank = _pd.Series(values).rolling(
            w, min_periods=1).rank(
                method="max", pct=True).to_numpy()
        return _np.where(_np.isfinite(values),
                        100.0 * rank, 50.0)
    values = _float_fn(values)
    n = len(values)
    # Window past the frame is exactly window == n (trailing
    # all-history); clamping also stops a huge configured
    # window allocating window-sized padding (OOM).
    window = min(_period_fn(window, 252), max(n, 1))
    out = _np.full(n, 50.0)
    if n == 0:
        return out
    # Chunked window matrix (perf3): count of finite window
    # values <= the bar's own, over the finite count — the same
    # ratio the per-bar mean computed (counts are small integers,
    # exact in float; the division is the identical operation).
    padded = _np.concatenate(
        (_np.full(window - 1, _np.nan), values))
    windows = _np.lib.stride_tricks.sliding_window_view(
        padded, window)
    finite_v = _np.isfinite(values)
    chunk = max(1, (1 << 22) // window)
    for start in range(0, n, chunk):
        block = windows[start:start + chunk]
        finite_w = _np.isfinite(block)
        denom = finite_w.sum(axis=1)
        counts = (finite_w
                  & (block <= values[start:start + chunk, None])
                  ).sum(axis=1)
        ok = finite_v[start:start + chunk] & (denom > 0)
        out[start:start + chunk] = _np.where(
            ok, 100.0 * (counts / _np.maximum(denom, 1)), 50.0)
    return out


def body_ratio(df, atr_s, _np=np, _snapshot_fn=None,
               _column_fn=None, _present_fn=None,
               _scale_fn=None, _float_fn=None):
    """Signed candle body in ATR units: (close-open)/ATR."""
    df = _snapshot_fn(df)
    close = _column_fn(df, "close").to_numpy(dtype=float)
    open_ = _column_fn(df, "open").to_numpy(dtype=float)
    high = _column_fn(df, "high").to_numpy(dtype=float)
    low = _column_fn(df, "low").to_numpy(dtype=float)
    # Price-scale guard, as in true_range/atr: foreign-scale or
    # non-positive prices are unit corruption — 1e308/1e308
    # minted a clean 1.0 body ratio, negative prices a 50x one.
    def _sound_price(v):
        return _np.where(_np.isfinite(v) & (v >= 1e-12)
                        & (v <= 1e12), v, _np.nan)

    body = _sound_price(close) - _sound_price(open_)
    # Full-bar geometry: open/close outside [low, high] (or
    # missing high/low) is a corrupt bar — its body minted
    # -2855 ATRs from an open the bar never contained.
    # Each present bound judges alone too (reader-12a): a
    # close above the only high the frame carries is corrupt
    # even with no low column to complete the geometry.
    _geom = _np.ones(len(body), dtype=bool)
    if _present_fn(df, "high"):
        _geom &= (_np.isfinite(high) & (high <= 1e12)
                  & (open_ <= high) & (close <= high))
    if _present_fn(df, "low"):
        _geom &= (_np.isfinite(low) & (low >= 1e-12)
                  & (open_ >= low) & (close >= low))
    if _present_fn(df, "high") and _present_fn(df, "low"):
        _geom &= high >= low
        _geom = _scale_fn(high, low, close, _geom)
    body = _np.where(_geom, body, _np.nan)
    a = _float_fn(atr_s)
    if len(a) != len(body):
        return _np.full(len(body), _np.nan)
    a = _np.where(_np.isfinite(a) & (a > 0) & (a <= 1e12), a, _np.nan)
    with _np.errstate(invalid="ignore", divide="ignore"):
        out = body / a
    return _np.where(_np.isfinite(out), out, _np.nan)


# Entry-point captures (reader16c), assigned once every
# helper exists.
true_range.__defaults__ = (
    pd, np, _snapshot_frame, _column, _present, _scale_sound)
atr.__defaults__ = (
    14, pd, np, _snapshot_frame, _column, _present,
    _scale_sound, _period)
ema.__defaults__ = (np, _float_array, _period)
rolling_percentile.__defaults__ = (pd, np, _float_array, _period)
body_ratio.__defaults__ = (
    np, _snapshot_frame, _column, _present, _scale_sound,
    _float_array)
