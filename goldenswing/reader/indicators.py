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
                      _fold=_fold_variants):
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
    return positions


def _header_ambiguous(cols, _ohlc=_OHLC,
                      _plain=_plain_index,
                      _candidates=_header_candidates,
                      _texts=_label_texts,
                      _fold=_fold_variants) -> bool:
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
