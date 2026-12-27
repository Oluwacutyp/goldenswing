"""Shared round13 dissent shapes for the feed organs.

One home for the shapes every feed seam must judge the
same way (feed13a audit): Armenian/Cherokee/Canadian/IPA/
accented confusables, invisible-tag/bidi/variation-
selector dress, encoded (rot13/base32/base64/hex/quoted-
printable) dissent keys and secret assignments, nested/
container/generator/set dissent dropped beside a healthy
claim, secret tails, and evil tzinfo.  Each organ keeps
its own norm function and vocabulary; this module only
supplies the spellings and the bounded scanners.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import quopri
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from types import MappingProxyType as _MappingProxy

# Confusables past the round12 tables: Armenian, Cherokee,
# Canadian syllabics, IPA, Coptic, Latin-extended and
# small-cap lookalikes respell the same key ("compl<arm-e>te",
# "trade<cherokee-go>able", "<canadian-t>oken", "p<ipa-a>ssword")
# past every feed fold.
CONFUSABLE13 = {
    # Armenian
    "\u0561": "a", "\u0562": "b", "\u0564": "d", "\u0565": "e",
    "\u0567": "e", "\u056b": "i", "\u056d": "x", "\u056f": "k",
    "\u0570": "h", "\u0571": "d", "\u0574": "m", "\u0575": "y",
    "\u0576": "n", "\u0578": "n", "\u057a": "p", "\u057c": "r",
    "\u057d": "u", "\u057f": "t", "\u0580": "r", "\u0581": "c",
    "\u0582": "u", "\u0583": "p", "\u0585": "o", "\u0586": "f",
    # Cherokee
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a", "\u13ac": "e",
    "\u13b3": "w", "\u13bb": "h", "\u13be": "o", "\u13c1": "k",
    "\u13cd": "s", "\u13d2": "r", "\u13d3": "t", "\u13d4": "o",
    "\u13da": "s", "\u13de": "l", "\u13df": "c", "\u13e2": "v",
    "\u13f4": "b",
    # Canadian syllabics
    "\u1401": "a", "\u1407": "e", "\u141f": "i", "\u142f": "k",
    "\u146f": "t", "\u1470": "o",
    # IPA / phonetic
    "\u0251": "a", "\u0252": "a", "\u0254": "o", "\u0256": "d",
    "\u0259": "e", "\u025b": "e", "\u025f": "j", "\u0261": "g",
    "\u0262": "g", "\u0263": "y", "\u0266": "h", "\u0269": "i",
    "\u026a": "i", "\u026b": "l", "\u026d": "l", "\u026e": "l",
    "\u026f": "w", "\u0270": "w", "\u0271": "m", "\u0272": "n",
    "\u0274": "n", "\u0275": "o", "\u0278": "f", "\u0279": "r",
    "\u027a": "r", "\u027c": "r", "\u027d": "r", "\u027e": "r",
    "\u0280": "r", "\u0282": "s", "\u0283": "s", "\u0284": "j",
    "\u0287": "t", "\u0288": "t", "\u0289": "u", "\u028a": "u",
    "\u028b": "v", "\u028c": "v", "\u028d": "w", "\u028e": "y",
    "\u028f": "y", "\u0290": "z", "\u0291": "z", "\u0292": "z",
    "\u0293": "z", "\u0295": "r", "\u0296": "c", "\u0297": "c",
    "\u0298": "o", "\u0299": "b", "\u029a": "e", "\u029b": "g",
    "\u029c": "h", "\u029d": "j", "\u029e": "k", "\u029f": "l",
    # Coptic
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e", "\u2c8b": "h",
    "\u2c8d": "i", "\u2c8f": "k", "\u2c91": "m", "\u2c93": "n",
    "\u2c95": "o", "\u2c97": "p", "\u2c99": "r", "\u2c9b": "n",
    "\u2c9d": "u", "\u2ca4": "s", "\u2ca6": "t", "\u2cbb": "w",
    # Latin-extended / accented bases NFKD leaves whole
    "\u00e6": "ae", "\u0153": "oe", "\u00f0": "d", "\u00fe": "p",
    "\u00f8": "o", "\u0111": "d", "\u0142": "l", "\u0127": "h",
    "\u0167": "t", "\u014b": "n", "\u0192": "f", "\u0180": "b",
    "\u0188": "c", "\u0196": "i", "\u019a": "l", "\u01ad": "t",
    "\u01b0": "u", "\u01b1": "u", "\u01b2": "v", "\u01b3": "y",
    "\u01b5": "z", "\u01bd": "t", "\u01bf": "w", "\u0237": "j",
    "\u00df": "s",
    # Cyrillic / Greek past the round12 tables
    "\u0433": "r", "\u0437": "s", "\u043b": "l", "\u043f": "n",
    "\u044d": "e", "\u0454": "e", "\u04bb": "h", "\u04cf": "l",
    "\u04d9": "a", "\u04e9": "o", "\u04af": "y", "\u0493": "r",
    "\u048f": "r", "\u0501": "d", "\u051b": "q", "\u051d": "w",
    "\u0525": "p", "\u03b2": "b", "\u03b3": "y", "\u03b4": "d",
    "\u03b6": "z", "\u03b7": "n", "\u03bb": "l", "\u03bc": "u",
    "\u03c0": "n", "\u03c3": "o", "\u03c2": "c", "\u03c6": "o",
    "\u03c8": "y", "\u03c9": "w", "\u03f2": "c", "\u03f3": "j",
    "\u03f5": "e", "\u03f9": "c", "\u03fa": "m", "\u03fd": "c",
    # Small caps / modifier letters
    "\u1d00": "a", "\u1d04": "c", "\u1d05": "d", "\u1d07": "e",
    "\u1d0a": "j", "\u1d0b": "k", "\u1d0c": "l", "\u1d0d": "m",
    "\u1d0f": "o", "\u1d18": "p", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u1d22": "z", "\ua730": "f",
    "\ua731": "s", "\u1d3a": "n", "\u1d3c": "o", "\u1d3e": "p",
    "\u1d3f": "r", "\u1d50": "m", "\u1d58": "u", "\u1d65": "v",
    "\u02b0": "h", "\u02b2": "j", "\u02b3": "r", "\u02b7": "w",
    "\u02b8": "y", "\u02e1": "l", "\u02e2": "s", "\u02e3": "x",
    # Letterlike symbols (feed14a audit): script/double-
    # struck capitals respell keys past NFKD.
    "\u2102": "c", "\u210a": "g", "\u210d": "h",
    "\u2110": "i", "\u2112": "l", "\u2115": "n",
    "\u2119": "p", "\u211a": "q", "\u211b": "r",
    "\u211d": "r", "\u2124": "z", "\u212c": "b",
    "\u212e": "e", "\u212f": "e", "\u2130": "e",
    "\u2131": "f", "\u2132": "f", "\u2133": "m",
    "\u2134": "o", "\u2107": "e", "\u1d35": "i",
    # Blank glyphs (feed14a audit): Hangul filler, Braille
    # blank and object replacement read as nothing inside
    # a key (b<blank>id is bid).
    "\u3164": "", "\u2800": "", "\ufffc": "",
    "\u115f": "", "\u1160": "", "\u17b4": "",
    "\u17b5": "",
}

CONFUSABLE13.update({
    k.upper(): v for k, v in list(CONFUSABLE13.items())
    if len(k.upper()) == 1 and k.upper() != k})

_CONFUSABLE13_CAPTURED = _MappingProxy(dict(CONFUSABLE13))

# Honest telemetry / ledger names that must survive twin
# judging and redaction whole (overreach is a bug too).
HONEST_NORM_EXACT = frozenset({
    "pinbar", "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets",  # stop_loss: honest extra, but a
    # twin beside sl on a position record (feed10a)
    # margin_*/currency_* telemetry survives as an extra,
    # but margin_usd / currency_usd beside the account
    # margin/currency is still a currency-dress twin
    # (feed12a), so the honest set is exact, not a prefix.
    "marginused", "marginfree", "marginlevel",
    "margininitial", "marginmaintenance",
    "currencypair", "currencycode", "currencystrength",
    # data15c: pass/pwd telemetry survives; the bare
    # pass/pwd secret label beside it still dissents.
    "passrate", "pwdindex", "pwdchangedat",
})
_SESSION_SECRET_NORMS = frozenset({
    "sessionid", "sessiontoken", "sessionkey",
    "sessionsecret", "sessioncookie", "sessionauth",
})


def honest_norm(norm: str) -> bool:
    if norm in HONEST_NORM_EXACT:
        return True
    if norm.startswith("session"):
        return norm not in _SESSION_SECRET_NORMS
    return False


def untag(text: str) -> str:
    """Invisible tag chars (U+E0020-E007E) encode ASCII
    invisibly: b<tag-i>d is bid to a machine."""
    if not any("\U000e0020" <= ch <= "\U000e007f"
               for ch in text):
        return text
    return "".join(
        chr(ord(ch) - 0xE0000)
        if "\U000e0020" <= ch <= "\U000e007e" else ch
        for ch in text)


def strip_invisible(text: str) -> str:
    """Drop tag/bidi/variation-selector/format dress:
    bid<tag-b> and b<bidi>id both read bid."""
    return "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me")
        and ch not in "\u3164\u2800\ufffc\u115f\u1160"
        and not 0xFE00 <= ord(ch) <= 0xFE0F
        and not 0xE0100 <= ord(ch) <= 0xE01EF)


def fold_key_text(text: str,
                  _confusables=_CONFUSABLE13_CAPTURED,
                  _untag=untag,
                  _strip=strip_invisible) -> str:
    """One spelling for secret-key text: untag, strip
    invisible dress, accent-fold, confusable-fold.
    Tables/judges captured by reference (data15c): a
    value callback rebinding the module vocab mid-judgment
    must not widen the judge."""
    text = _strip(_untag(text))
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text
                   if not unicodedata.combining(c))
    return "".join(_confusables.get(c, c) for c in text)


def _printable_word(raw: bytes):
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    if len(text) < 2 or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_ -]*", text):
        return None
    return text


_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_MORSE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}


def _caesar(text: str, shift: int) -> str:
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr((ord(ch) - 97 + shift) % 26 + 97))
        elif "A" <= ch <= "Z":
            out.append(chr((ord(ch) - 65 + shift) % 26 + 65))
        else:
            out.append(ch)
    return "".join(out)



# Round15 dress (data15c audit): chunked base64/hex,
# NATO phonetic, braille cells and base32hex spell the
# same stem, and a forged-authority claim (official /
# verified close) composed with any of them is the same
# second voice.  Authority only dissents over a dissent
# stem: official_volume / verified_session / true_range
# stay honest extras.  Vocab immutable + captured.
_NATO15 = _MappingProxy({
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f",
    "golf": "g", "hotel": "h", "india": "i",
    "juliett": "j", "juliet": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q",
    "romeo": "r", "sierra": "s", "tango": "t",
    "uniform": "u", "victor": "v", "whisky": "w", "whiskey": "w",
    "xray": "x", "yankee": "y", "zulu": "z"})
_BRAILLE15 = _MappingProxy(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")))
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic",
    # Round16 synonyms (data16c): an approved/validated/
    # attested close claims the same forged authority.
    "approved", "validated", "authorised", "authorized",
    "attested", "endorsed", "sanctioned", "legitimate",
    "legit", "officially",
    # Round17 synonyms (data17): accepted/ratified/
    # licensed/registered/notarized/witnessed/sealed/
    # stamped close claims the same forged authority.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "confirmed", "accredited", "vetted", "proven"))
_FORGED_STEMS15 = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows", "bid", "ask", "mid", "price", "symbol",
    "instrument", "ticker", "pair", "complete", "forming",
    "tradeable", "tradable", "token", "password",
    "passwd", "pwd", "pass", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "sessionid", "authorization", "bearer", "cookie",
    "otp", "pin", "jwt", "time", "timestamp", "spread",
    "balance", "equity", "leverage", "login", "demo",
    "granularity", "timeframe", "disconnected", "stale",
    "halted", "offline", "foreign",
    # Health stems (feed16a audit): approved_connected /
    # validated_healthy / legit_ok claimed the same forged
    # authority over the terminal health flag; the stems
    # carried no connected/healthy/ok, so every synonym
    # and transformed authority beside them served.
    "connected", "healthy", "ok"))
_CHUNK_SEPS15 = " \t\r\n-_./:;|,"
_STEM_ALIAS17 = _MappingProxy({
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "lowest": "low"})


# Round16 dress (data16c audit): uu and punycode twins,
# morse with slash/pipe/unicode separators, and authority
# claims that are themselves transformed, encoded or
# spelled (rot13/base64/uu/punycode/morse/NATO official)
# beside a stem.  Canonical re-encode only, so honest
# names (xn--mnchen-3ya, pass_rate) never decode into a
# twin they are not.
_CONF16 = _MappingProxy({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w"})
_MORSE16_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_MORSE16_TRANS = str.maketrans("−–—·•", "---..")


def _uu_reading16(text):
    """Canonical uu decoding of the whole text or one
    separator-delimited segment ("%8VQO<V4" is close)."""
    out = set()
    if not re.search(r"(?:^|[\s_])[\"#$%&'()*+,\-./0-9:;<=>?@]",
                     text):
        return out
    candidates = [text.strip()]
    candidates += list(_dechunk17(text.strip()))
    candidates += [seg for seg in re.split(r"[\s_]+", text)
                   if seg]
    # Feed17: a uu blob may itself start with a chunk-sep
    # char ("," is the length byte); stripping it corrupts
    # the blob, so judge the unstripped candidate too.
    candidates += [c.strip(_CHUNK_SEPS15)
                   for c in list(candidates)]
    for cand in candidates:
        cand = cand.strip()
        if not 4 <= len(cand) <= 128 \
                or not 34 <= ord(cand[0]) <= 64:
            continue
        try:
            raw = binascii.a2b_uu(cand)
        except Exception:  # noqa: BLE001,S112 - not uu
            continue
        if raw and binascii.b2a_uu(raw).decode().strip() \
                == cand:
            word = _printable_word(raw)
            if word:
                out.add(word)
    return out


def _puny_readings16(text, _conf=_CONF16):
    """Punycode label readings: xn--close- is close,
    xn--lose-k6d is Cyrillic-с close, xn--close-ova is
    closeü; the ASCII/confusable skeleton is the claim.
    Honest IDN (xn--mnchen-3ya) skeletons to mnchen."""
    out = set()
    if "xn--" not in text.casefold():
        return out
    for label in re.findall(r"(?i)xn--[a-z0-9_-]+", text):
        # Authority/stem glued past the punycode label
        # (feed16a audit): xn--official-e6aclose is
        # officialü + close with no seam; every canonical
        # label prefix plus its alpha remainder is a
        # reading too.
        for cut in range(len(label) - 2, 6, -1):
            head, tail = label[:cut], label[cut:]
            if not tail.isalpha():
                continue
            try:
                decoded_head = head[4:].casefold().encode(
                ).decode("punycode")
                if decoded_head.encode(
                        "punycode").decode() \
                        != head[4:].casefold():
                    continue
            except Exception:  # noqa: BLE001,S112
                continue
            out.add(decoded_head + tail)
            folded_head = unicodedata.normalize(
                "NFKD", decoded_head + tail)
            folded_head = "".join(
                c for c in folded_head
                if not unicodedata.combining(c))
            out.add("".join(
                _conf.get(c, c) for c in folded_head
                if ord(c) < 128 or c in _conf))
        body = label[4:].casefold()
        try:
            decoded = body.encode().decode("punycode")
            canonical = decoded.encode(
                "punycode").decode()
        except Exception:  # noqa: BLE001,S112 - not puny
            continue
        if canonical != body or not decoded:
            continue
        out.add(decoded)
        folded = unicodedata.normalize("NFKD", decoded)
        folded = "".join(
            c for c in folded if not unicodedata.combining(c))
        out.add("".join(_conf.get(c, c) for c in folded
                        if ord(c) < 128 or c in _conf))
        out.add("".join(c for c in decoded if ord(c) < 128))
    return {w for w in out if w}


def _morse_runs16(text, _morse=_MORSE):
    """(reading, start, end) for each morse run anywhere
    in the text, any separator dress."""
    runs = []
    if not any(c in text for c in ".-−–—·•"):
        return runs
    for match in _MORSE16_RE.finditer(text):
        tokens = [tok.translate(_MORSE16_TRANS)
                  for tok in re.split(
                      r"[\s/|;:,¦｜]+", match.group(0)) if tok]
        if len(tokens) >= 2 and all(
                tok in _morse for tok in tokens):
            runs.append(("".join(_morse[tok]
                                  for tok in tokens),
                         match.start(), match.end()))
    return runs


def _nato_runs16(text, _nato=_NATO15):
    runs = []
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[A-Za-z]+", text)]
    run = []
    for tok, start, end in tokens + [("", len(text),
                                      len(text))]:
        if tok.casefold() in _nato:
            run.append((_nato[tok.casefold()], start, end))
            continue
        # NATO word glued to the stem (feed16a audit):
        # "... alpha limaclose" spells official + close
        # with the last NATO word carrying the stem.
        glued = next(
            (w for w in _nato
             if tok.casefold().startswith(w)
             and len(tok) > len(w) + 1
             and tok[len(w):].isalpha()), None)
        if glued is not None and run:
            run.append((_nato[glued], start,
                        start + len(glued)))
            if len(run) >= 3:
                runs.append(("".join(
                    c for c, _, _ in run),
                    run[0][1], run[-1][2]))
            run = []
            continue
        if len(run) >= 3:
            runs.append(("".join(c for c, _, _ in run),
                         run[0][1], run[-1][2]))
        run = []
    return runs


def _authority_spellings16(_authority=_AUTHORITY15,
                           _nato=_NATO15,
                           _braille=_BRAILLE15):
    """Every dress one authority claim can wear, mapped
    back to the claim (data16c)."""
    morse_word = {letter: code
                  for code, letter in _MORSE.items()
                  if len(letter) == 1 and letter.isalpha()}
    nato_word = {}
    for word, letter in _nato.items():
        nato_word.setdefault(letter, word)
    braille_word = {letter: cell
                    for cell, letter in _braille.items()}
    spellings = {}
    for word in _authority:
        forms = {word, word[::-1],
                 codecs.encode(word, "rot_13"),
                 word.translate(_ATBASH),
                 base64.b64encode(word.encode()).decode(),
                 base64.b64encode(
                     word.encode()).decode().rstrip("="),
                 base64.b32encode(word.encode()).decode(),
                 base64.b32encode(
                     word.encode()).decode().rstrip("="),
                 base64.b85encode(word.encode()).decode(),
                 base64.a85encode(word.encode()).decode(),
                 binascii.b2a_uu(
                     word.encode()).decode().strip(),
                 word.encode().hex(),
                 f"xn--{word}-",
                 (word + "ü").encode("idna").decode(),
                 " ".join(morse_word[c] for c in word),
                 "/".join(morse_word[c] for c in word),
                 " ".join(nato_word[c] for c in word),
                 "".join(braille_word[c] for c in word)}
        shifts = range(1, 26) if len(word) >= 6 else (13,)
        forms |= {_caesar(word, n) for n in shifts}
        for form in forms:
            spellings.setdefault(form.casefold(), word)
    return _MappingProxy(spellings)


_AUTHORITY_SPELLINGS16 = _authority_spellings16()


def _braille_reading15(text, _braille=_BRAILLE15):
    if not any(c in _braille for c in text):
        return None
    letters = []
    for c in text:
        if c in _braille:
            letters.append(_braille[c])
        elif c == "⠠" or c in _CHUNK_SEPS15:
            continue
        elif c.isascii() and c.isalpha():
            letters.append(c.lower())
        else:
            return None
    return "".join(letters) or None


def _nato_reading15(text, _nato=_NATO15):
    tokens = [t for t in re.split(r"[^A-Za-z]+", text) if t]
    if len(tokens) >= 3 and all(
            t.casefold() in _nato for t in tokens):
        return "".join(_nato[t.casefold()] for t in tokens)
    low = text.strip().casefold()
    if len(low) >= 9 and low.isalpha() and any(
            low.startswith(w) for w in _nato):
        states = {0: ""}
        for pos in range(len(low)):
            letters = states.get(pos)
            if letters is None:
                continue
            for word, letter in _nato.items():
                if low.startswith(word, pos):
                    states[pos + len(word)] = letters + letter
        joined = states.get(len(low))
        if joined and len(joined) >= 3:
            return joined
    return None


def _inner_reading17(raw):
    """Canonical decoding landing on printable ASCII: a
    word, or an inner encoding (Y2xvc2U= / 636c6f7365 /
    V{C78Wd) that itself decodes to the stem (data17)."""
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    if len(text) < 2 or not text.isprintable():
        return None
    # Feed17: a canonical decoding landing on a phrase
    # ("sealed close") is the authority claim itself;
    # spaces only between printable words.
    if " " in text and not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_ -]*", text):
        return None
    return text


def _chunk_decodings15(text):
    """Canonical chunk-joined hex/base64/base32/base32hex
    decodings of one token (data15c): "Y2xv c2U=",
    "63-6c-6f-73-65" and "CDM6-USR5" are close."""
    out = set()
    # Feed17: judge the raw token too -- stripping chunk
    # seps from a double-encoded blob whose inner alphabet
    # carries '_' corrupts it before decoding.
    for _cand17 in {text.strip(),
                    "".join(c for c in text.strip()
                            if c not in _CHUNK_SEPS15),
                    *_dechunk17(text.strip())}:
        out |= _chunk_decodings15_inner(_cand17)
    return out


def _chunk_decodings15_inner(joined):
    out = set()
    if not joined or len(joined) > 128:
        return out
    if len(joined) >= 6 and len(joined) % 2 == 0 and \
            re.fullmatch(r"[0-9a-fA-F]+", joined):
        word = _inner_reading17(bytes.fromhex(joined))
        if word:
            out.add(word)
    body = joined.rstrip("=")
    if len(body) >= 4 and re.fullmatch(
            r"[A-Za-z0-9+/]+", body):
        try:
            raw = base64.b64decode(
                body + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not base64
            raw = None
        if raw is not None and base64.b64encode(
                raw).decode().rstrip("=") == body:
            word = _inner_reading17(raw)
            if word:
                out.add(word)
    upper = body.upper()
    if len(upper) >= 4 and re.fullmatch(r"[A-Z2-7]+", upper):
        try:
            raw = base64.b32decode(
                upper + "=" * (-len(upper) % 8))
        except Exception:  # noqa: BLE001 - not base32
            raw = None
        if raw is not None and base64.b32encode(
                raw).decode().rstrip("=") == upper:
            word = _inner_reading17(raw)
            if word:
                out.add(word)
    if len(upper) >= 4 and re.fullmatch(r"[0-9A-V]+", upper):
        try:
            raw = base64.b32hexdecode(
                upper + "=" * (-len(upper) % 8))
        except Exception:  # noqa: BLE001 - not base32hex
            raw = None
        if raw is not None and base64.b32hexencode(
                raw).decode().rstrip("=") == upper:
            word = _inner_reading17(raw)
            if word:
                out.add(word)
    return out


def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    """Feed17 seam joins (exec17 shape): comma/semi/pipe/
    space/mixed seams at regular widths and strip-one-sep
    irregular widths.  Seam positions only, so an
    intrinsic separator char in an a85/uu body survives;
    canonical re-encode downstream decides."""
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


def _85uu_readings17(text):
    """Chunked base85/ascii85/uu (data17/feed17): the
    85/uu alphabets carry intrinsic comma/semi/pipe/
    space chars, so seam-position joins (mixed seams,
    strip-one-sep beside an intrinsic sep) and one-sep-
    type strips canonical-decode; strip-all corrupts."""
    out = set()
    stripped = text.strip().strip(_CHUNK_SEPS15 + "_")
    # A uu length byte can be a chunk-sep char itself.
    cands = {stripped, text.strip()}
    cands.update(_dechunk17(stripped))
    for sep in ",;| \t":
        if sep in stripped:
            cands.add(stripped.replace(sep, ""))
    for cand in cands:
        if not 4 <= len(cand) <= 128:
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
            except Exception:  # noqa: BLE001,S112 - not 85
                continue
            if encoder(raw).decode() == cand:
                word = _inner_reading17(raw)
                if word:
                    out.add(word)
        if 34 <= ord(cand[0]) <= 64:
            try:
                raw = binascii.a2b_uu(cand)
            except Exception:  # noqa: BLE001 - not uu
                raw = b""
            if raw and binascii.b2a_uu(
                    raw).decode().strip() == cand:
                word = _inner_reading17(raw)
                if word:
                    out.add(word)
    return out


def _readings15(text, _nato=_NATO15, _braille=_BRAILLE15,
                _depth=0):
    out = {text}
    for reading in (_braille_reading15(text, _braille),
                    _nato_reading15(text, _nato)):
        if reading:
            out.add(reading)
    out |= _chunk_decodings15(text)
    # Round16 dress (data16c): uu / punycode / morse-run
    # readings anywhere in the key.
    out |= _uu_reading16(text)
    out |= _puny_readings16(text)
    out |= {reading for reading, _, _
            in _morse_runs16(text)}
    out |= _85uu_readings17(text)
    # Double dress (data17): a canonical reading that is
    # itself an encoding decodes again (bounded); plain
    # lowercase words never recurse.
    if _depth < 2:
        for reading in list(out):
            if reading != text and len(reading) >= 4 \
                    and any(not c.islower()
                            for c in reading):
                out |= _readings15(reading, _nato, _braille,
                                   _depth + 1)
    return out


def _authority_readings15(text, _authority=_AUTHORITY15,
                          _stems=_FORGED_STEMS15,
                          _nato=_NATO15, _braille=_BRAILLE15):
    """Forged-authority remainder readings (data15c):
    official_close / officialclose / official Y2xv c2U= /
    verified braille-close all claim the stem they dress.
    Only a remainder landing on a dissent stem counts."""
    out = set()
    remainders = []
    tokens = [t for t in re.split(r"[^A-Za-z0-9=+/]+", text)
              if t]
    low_tokens = [t.casefold() for t in tokens]
    if any(t in _authority for t in low_tokens):
        rest = [t for t in tokens
                if t.casefold() not in _authority
                and t.casefold() not in ("price", "value",
                                         "the")]
        if rest:
            remainders.append(" ".join(rest))
            remainders.append("".join(rest))
        stripped = re.sub(
            r"(?i)(?<![a-z])(?:"
            + "|".join(sorted(_authority)) + r")(?![a-z])",
            "", text)
        remainders.append(stripped)
    low = text.strip().casefold()
    for word in _authority:
        if low.startswith(word) and len(low) > len(word):
            remainders.append(text.strip()[len(word):])
        if low.endswith(word) and len(low) > len(word):
            remainders.append(text.strip()[:-len(word)])
    # Braille/NATO whole reading may carry the authority
    # glued to the stem (verified + braille close).
    for reading in (_braille_reading15(text, _braille),
                    _nato_reading15(text, _nato)):
        if reading:
            remainders.append(reading)
    # Round16 (data16c): whole readings (morse/uu/puny)
    # may carry authority glued to the stem; a spelled
    # authority run beside a stem, and a transformed/
    # encoded authority segment or glued prefix/suffix,
    # claim the same stem.  Remainder must still land on
    # a dissent stem, so approved_volume stays honest.
    remainders += [
        r for r in _readings15(text, _nato, _braille)
        if re.sub(r"[^a-z]", "", r.casefold()) in _stems
        or any(w in re.sub(r"[^a-z]", "", r.casefold())
               for w in _authority)]
    for reading, start, end in (
            _morse_runs16(text) + _nato_runs16(text, _nato)):
        if reading in _authority:
            remainders.append(text[:start] + text[end:])
    spellings = _AUTHORITY_SPELLINGS16
    for match in re.finditer(r"[^\s_]+", text):
        if match.group(0).casefold() in spellings or \
                _readings15(match.group(0), _nato, _braille) \
                & _authority:
            remainders.append(
                text[:match.start()] + text[match.end():])
    # Feed17 chunked authority beside a stem: the seam
    # chars split the authority segment itself
    # ("cWHE,PWpi,_7WB_close" is witnessed + close), so
    # judge head/tail at every separator boundary.
    for _i17, _ch17 in enumerate(text):
        if _ch17 not in "_- " or not 3 <= _i17 < len(text) - 2:
            continue
        _head17, _tail17 = text[:_i17], text[_i17 + 1:]
        if _readings15(_head17, _nato, _braille) \
                & _authority:
            remainders.append(_tail17)
        if _readings15(_tail17, _nato, _braille) \
                & _authority:
            remainders.append(_head17)
    stripped = text.strip()
    low = stripped.casefold()
    for cut in range(4, min(len(low), 14)):
        if low[:cut] in spellings:
            remainders.append(stripped[cut:])
        if low[-cut:] in spellings:
            remainders.append(stripped[:-cut])
    for remainder in dict.fromkeys(remainders):
        if not remainder or not remainder.strip(
                _CHUNK_SEPS15 + "_"):
            continue
        for reading in _readings15(remainder, _nato, _braille):
            plain = re.sub(r"[^a-z]", "", reading.casefold())
            if plain in _stems:
                out.add(plain)
            # Transformed head+tail (data17): a reversed/
            # rot13/atbash/caesar stem beside a transformed
            # authority claim is the same second voice.
            if plain.isalpha() and len(plain) >= 4:
                forms = {plain[::-1],
                         codecs.encode(plain, "rot_13"),
                         plain.translate(_ATBASH)}
                if len(plain) >= 5:
                    forms |= {_caesar(plain, n)
                              for n in range(1, 26)}
                for form in forms:
                    if form in _stems:
                        out.add(form)
                    elif form in _STEM_ALIAS17:
                        out.add(_STEM_ALIAS17[form])
            # Authority glued inside the reading itself.
            for word in _authority:
                if plain.startswith(word) and \
                        plain[len(word):] in _stems:
                    out.add(plain[len(word):])
                if plain.endswith(word) and \
                        plain[:-len(word)] in _stems:
                    out.add(plain[:-len(word)])
    return out


def decoded_spellings(plain: str) -> set:
    """Encoded dress of one key: rot13 / base64 / base32 /
    hex / quoted-printable spellings decode to the plain
    key they twin (ovq / Ymlk / MJUWI=== / 626964 / b=69d
    beside bid).  Atbash / reverse / caesar / base85 /
    ascii-code / morse / binary dress (feed14a audit:
    yrw / dib / cje beside bid served whole).  Only
    canonical encodings of a printable word count, so
    honest names never decode into twins."""
    out = set()
    if not plain or len(plain) > 128:
        return out
    # Chunked/NATO/braille/base32hex + forged-authority
    # dress (data15c audit).
    out |= _readings15(plain)
    out |= _authority_readings15(plain)
    _assign = re.match(
        r"(?i)(password|passwd|passphrase|passcode|"
        r"pass[_-]?code|pwd|pass|token|secret|api[_-]?key)"
        r"\b\s*(?:is\b|[:=])", plain.strip())
    if _assign:
        out.add(re.sub(r"[^a-z]", "",
                       _assign.group(1).casefold()))
    out.discard(plain)
    if re.fullmatch(r"[A-Za-z_]+", plain):
        out.add(codecs.encode(plain, "rot_13"))
        if len(plain) <= 32:
            out.add(plain.translate(_ATBASH))
            out.add(plain[::-1])
        if re.fullmatch(r"[A-Za-z]{2,32}", plain):
            for shift in range(1, 26):
                out.add(_caesar(plain, shift))
    compact = plain.strip()
    if re.fullmatch(r"[0-9a-fA-F]+", compact) \
            and len(compact) % 2 == 0 and len(compact) >= 4:
        word = _printable_word(bytes.fromhex(compact))
        if word:
            out.add(word)
    # Separated hex / decimal ascii codes (feed14a audit):
    # "62 69 64" / "62:69:64" / "98 105 100" is bid.
    if re.fullmatch(r"(?:[0-9a-fA-F]{2}[ :]){1,31}"
                    r"[0-9a-fA-F]{2}", compact):
        word = _printable_word(bytes.fromhex(
            re.sub(r"[ :]", "", compact)))
        if word:
            out.add(word)
    if re.fullmatch(r"(?:\d{2,3} ){1,31}\d{2,3}", compact):
        codes = [int(c) for c in compact.split()]
        if all(32 <= c < 127 for c in codes):
            word = _printable_word(bytes(codes))
            if word:
                out.add(word)
    if re.fullmatch(r"(?:[01]{8} ){1,31}[01]{8}", compact):
        word = _printable_word(bytes(
            int(c, 2) for c in compact.split()))
        if word:
            out.add(word)
    if re.fullmatch(r"(?:[.-]{1,4} ){1,31}[.-]{1,4}",
                    compact):
        letters = [_MORSE.get(c) for c in compact.split()]
        if all(letters):
            out.add("".join(letters))
    if "=" in plain and re.fullmatch(
            r"(?:[A-Za-z0-9_ -]|=[0-9A-Fa-f]{2})+", plain):
        word = _printable_word(
            quopri.decodestring(plain.encode()))
        if word:
            out.add(word)
    body = compact.rstrip("=")
    if len(body) >= 3 and re.fullmatch(
            r"[A-Za-z0-9+/]+", body):
        try:
            raw = base64.b64decode(
                body + "=" * (-len(body) % 4),
                validate=True)
        except Exception:  # noqa: BLE001 - not base64
            raw = None
        if raw is not None and base64.b64encode(
                raw).decode().rstrip("=") == body:
            word = _printable_word(raw)
            if word:
                out.add(word)
    if len(body) >= 4 and re.fullmatch(r"[A-Z2-7]+", body):
        try:
            raw = base64.b32decode(
                body + "=" * (-len(body) % 8))
        except Exception:  # noqa: BLE001 - not base32
            raw = None
        if raw is not None and base64.b32encode(
                raw).decode().rstrip("=") == body:
            word = _printable_word(raw)
            if word:
                out.add(word)
    # Base85 / ascii85 (feed14a audit): canonical re-encode
    # of a printable word only.
    if 4 <= len(compact) <= 64 and " " not in compact:
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(compact.encode())
            except Exception:  # noqa: BLE001,S112 - not b85
                continue
            if encoder(raw).decode() == compact:
                word = _printable_word(raw)
                if word:
                    out.add(word)
    # Stem alias landing (data17): caesar/atbash "closing"
    # dissents from close, not from a word nobody judges.
    for reading in list(out):
        plain_reading = re.sub(
            r"[^a-z]", "", reading.casefold())
        if plain_reading in _STEM_ALIAS17:
            out.add(_STEM_ALIAS17[plain_reading])
    out.discard(plain)
    return out

def key_norm_variants(name, normfn,
                      _decoded=decoded_spellings,
                      _fold=fold_key_text,
                      _untag=untag,
                      _strip=strip_invisible) -> set:
    """Every norm one key can wear: plain, untagged,
    invisible-stripped, and encoded decodings."""
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except UnicodeDecodeError:
            return set()
    if not isinstance(name, str):
        return set()
    plain = str.__str__(name)
    if plain.startswith("__") and plain.endswith("__"):
        # Python internals are never broker fields; caesar
        # dress would decode __le__ onto canonical sl.
        return set()
    forms = {plain, _untag(plain), _strip(plain),
             _fold(plain)}
    variants = set()
    for form in forms:
        variants.add(normfn(form))
        for decoded in _decoded(form):
            variants.add(normfn(decoded))
            variants.add(normfn(_fold(decoded)))
    return {v for v in variants if v}



_PHRASE_DISSENT_RE = re.compile(
    r"(?i)(?:\bnot\s+(?:gold|xauusd|xau)\b"
    r"|\bis\s+(?:bitcoin|btc|ethereum|eth|silver|oil|"
    r"nasdaq|eurusd|gbpusd|usdjpy)\b"
    r"|\b(?:bar|candle)\s+still\s+forming\b"
    r"|\bstill\s+forming\b"
    r"|(?<!not )\bfeed\s+(?:is\s+)?disconnected\b"
    r"|\bconnection\s+lost\b|\bfeed\s+(?:is\s+)?down\b"
    r"|\bdo\s+not\s+use\b|\bdon'?t\s+use\b"
    r"|\bwrong\s+(?:symbol|instrument|pair)\b"
    r"|\bforeign\s+series\b"
    r"|(?<!not )\bdata\s+(?:is\s+)?stale\b"
    r"|(?<!not )\bstale\s+data\b"
    # Fresh phrase dress (feed14a audit): stale quote,
    # not tradeable, market closed, symbol mismatch,
    # disconnected feed beside a healthy/ok/demo claim.
    r"|(?<!not )\b(?:feed|prices?|quotes?|ticks?|bars?)"
    r"\s+(?:is\s+)?stale\b"
    r"|(?<!not )\bstale\s+(?:quote|feed|tick|bar|price)\b"
    r"|\bnot\s+(?:tradeable|tradable|connected)\b"
    r"|\buntradeable\b|\bmarket\s+closed\b"
    r"|\b(?:symbol|instrument)\s+mismatch\b"
    r"|(?<!not )\bdisconnected\s+feed\b"
    r"|(?<!not )\bdisconnected\b"
    r"(?!\s*[:=]?\s*(?:false|no|0)\b)"
    r"|\bcomplete\s*=\s*false\b"
    r"|\btradeable\s*=\s*false\b"
    r"|\bhalted\b|\boffline\b)")
_PHRASE_WHOLE = frozenset({
    "disconnected", "offline", "stale", "forming",
    "do not use", "not gold", "connection lost", "halted"})
# Concatenated / camelCase compounds (feed14a audit):
# feeddisconnected / feedDisconnected / notgold beside a
# healthy claim read as an ignorable note whole.
_PHRASE_COMPOUNDS = (
    "feeddisconnected", "disconnectedfeed", "notgold",
    "staledata", "datastale", "feedstale", "quotestale",
    "butstale", "completefalse", "tradeablefalse",
    "tradablefalse", "donotuse", "connectionlost",
    "barstillforming", "stillforming", "wrongsymbol",
    "wronginstrument", "wrongpair", "foreignseries",
    "feeddown", "notconnected", "nottradeable",
    "nottradable", "untradeable", "marketclosed",
    "symbolmismatch", "instrumentmismatch")
_LEET_PHRASE = {"0": "o", "1": "i", "3": "e", "4": "a",
                "5": "s", "7": "t", "8": "b", "@": "a",
                "$": "s"}


def _phrase_plain(value: str) -> str:
    text = fold_key_text(value)
    # CamelCase compounds split before casefold.
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = re.sub(r"[_\-./\\:;|]+", " ", text)
    words = []
    for word in text.split():
        if any(c.isalpha() for c in word):
            word = "".join(
                _LEET_PHRASE.get(c, c) for c in word)
        words.append(word)
    return " ".join(words)[:512]


_AUTHORITY_PHRASE16_RE = re.compile(
    r"(?i)\b(?:official|verified|canonical|trusted|"
    r"genuine|certified|authoritative|actual|real|true|"
    r"definitive|authentic|approved|validated|authorised|"
    r"authorized|attested|endorsed|sanctioned|legitimate|"
    r"legit|officially|accepted|ratified|licensed|"
    r"registered|notarized|witnessed|sealed|stamped|"
    r"confirmed|accredited|vetted|proven)\s+"
    r"(?:close|bid|ask|mid|price|"
    r"symbol|instrument|complete|connected|healthy|ok|"
    r"demo|password|pass|pwd|token)\b")


def _phrase_hit(plain: str) -> bool:
    if plain.casefold() in _PHRASE_WHOLE:
        return True
    if _AUTHORITY_PHRASE16_RE.search(plain):
        return True
    if _PHRASE_DISSENT_RE.search(plain):
        return True
    squashed = plain.replace(" ", "").casefold()
    return any(c in squashed for c in _PHRASE_COMPOUNDS)


def phrase_dissent(value, _decoded=decoded_spellings,
                   _plain=None, _hit=None) -> bool:
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            value = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return True
    if not isinstance(value, str):
        return False
    _plain = _plain or _phrase_plain
    _hit = _hit or _phrase_hit
    plain = _plain(str.__str__(value))
    if _hit(plain):
        return True
    # Encoded phrase dress (feed14a audit): base64 / rot13
    # / atbash / reverse of "feed disconnected" beside a
    # healthy claim is the same dissent in another alphabet.
    raw = str.__str__(value).strip()
    if 4 <= len(raw) <= 256:
        # Authority/encoded stem note (feed16a audit):
        # "approved close", its rot13/base64, morse/NATO/
        # uu/punycode authority beside the stem, and an
        # encoded stem alone all decode onto the stem
        # they claim; honest approved_volume /
        # official_volume / true_range decode to no stem.
        if _decoded(raw) & _FORGED_STEMS15:
            return True
        candidates = set(_decoded(raw))
        candidates.add(codecs.encode(raw, "rot_13"))
        candidates.add(raw.translate(_ATBASH))
        candidates.add(raw[::-1])
        for cand in candidates:
            if cand != raw and _hit(_plain(cand)):
                return True
    return False

_NESTED_WORDS = (
    "bid", "ask", "open", "high", "low", "close", "mid",
    "price", "time", "timestamp", "symbol", "instrument",
    "ticker", "pair", "complete", "forming", "tradeable",
    "tradable", "volume", "spread", "token", "password",
    "secret", "credential", "api_key", "session_id", "pin",
    "otp", "cookie", "authorization", "bearer", "jwt",
    "disconnected", "stale", "halted", "offline", "foreign",
    "balance", "equity", "leverage", "login", "granularity",
    "timeframe",
    # Forged demo/authority/mute + concatenated dissent
    # (feed14a audit) nested beside the healthy claim.
    "pass", "pwd", "passcode", "passwd", "passphrase",
    "demo", "is_demo", "account_type", "allow_live",
    "live_allowed", "authorized", "order_authority",
    "muted", "mute", "silenced", "feeddisconnected",
    "notgold", "completefalse", "tradeablefalse",
)
_NESTED_CACHE: dict = {}


def _nested_vocab(normfn, _words=_NESTED_WORDS,
                  _cache=_NESTED_CACHE) -> frozenset:
    # perf24c: pin the function itself — id() reuse after a
    # temp normfn died served the previous fn's vocab.
    entry = _cache.get(id(normfn))
    # Key-bound checksum (data16c): a callback poisoning
    # the cache with an empty vocab must not widen the
    # judge; an unchecksummed entry recomputes.
    if type(entry) is tuple and len(entry) == 3 \
            and entry[0] is normfn \
            and type(entry[1]) is frozenset \
            and entry[2] == hashlib.blake2b(
                repr(sorted(entry[1])).encode()
                + repr(_words).encode(),
                digest_size=16).digest():
        return entry[1]
    vocab = frozenset(normfn(w) for w in _words)
    if len(_cache) >= 64:
        _cache.clear()
    _cache[id(normfn)] = (normfn, vocab, hashlib.blake2b(
        repr(sorted(vocab)).encode()
        + repr(_words).encode(), digest_size=16).digest())
    return vocab


_NESTED_JUDGES15 = ((phrase_dissent, key_norm_variants,
                     honest_norm, _nested_vocab),)
_HEALTH_STEMS16 = frozenset(("connected", "healthy", "ok"))


def health_authority_key(key, variants, normfn=None) -> bool:
    """Authority/encoded health claim (feed16a audit):
    approved_connected and its transformed dress decode
    onto the health stem, while the plain connected /
    healthy telemetry name itself stands.  Variants are
    in the organ's norm (OANDA healthy -> heaithy, MT5
    nested min-variant representative), so the stems
    are normed the same way."""
    stems = _HEALTH_STEMS16 if normfn is None else {
        normfn(h) for h in _HEALTH_STEMS16}
    if not variants & stems:
        return False
    if isinstance(key, (bytes, bytearray)):
        try:
            key = bytes(key).decode("utf-8", "strict")
        except UnicodeDecodeError:
            return True
    if not isinstance(key, str):
        return False
    # Only separator/case dress is the plain telemetry
    # name; morse/encoded dress stripping to the stem
    # ("--- ..-. ..._connected") is not plain.
    text = str.__str__(key)
    if not re.fullmatch(r"[A-Za-z][A-Za-z\s_\-./]*", text):
        return True
    plain = re.sub(r"[\s_\-./]+", "", text.casefold())
    return plain not in _HEALTH_STEMS16


def nested_dissent(value, normfn, _depth=0,
                   _judges=_NESTED_JUDGES15) -> bool:
    """Dissent buried in a container extra: {"meta":
    {"complete": false}}, {"notes": {"feed disconnected"}},
    a generator/set/list carrying the second truth beside
    the healthy claim.  Bounded depth/size; an iterator
    extra cannot be inspected without consuming it, so it
    is absent evidence, never an ignorable extra.  Honest
    nested telemetry (session_*/pin_bar/...) stands.
    Judges captured on entry (data15c): rebinding the
    module vocab/judge names mid-scan must not widen it;
    recursion carries the captured judges."""
    _phrase, _variants, _honest, _vocab = _judges[0]
    if _depth > 4:
        return True
    if isinstance(value, (str, bytes, bytearray,
                          memoryview)):
        return _phrase(value)
    # perf24c container dress: mappingproxy / ChainMap /
    # namespace / dict views / deque carried dissent past
    # the dict/list-only scan.
    if type(value).__name__ in ("mappingproxy", "ChainMap"):
        try:
            value = dict(value)
        except Exception:  # noqa: BLE001 - unreadable: dissent
            return True
    if type(value).__name__ == "dict_keys":
        return nested_dissent(
            {k: None for k in list(value)[:200]},
            normfn, _depth + 1, _judges)
    if type(value).__name__ == "dict_items":
        return nested_dissent(
            dict(list(value)[:200]), normfn, _depth + 1, _judges)
    if type(value).__name__ == "dict_values":
        return any(nested_dissent(item, normfn, _depth + 1, _judges)
                   for item in list(value)[:200])
    if type(value).__name__ == "deque":
        items = list(value)
        if len(items) > 200:
            return True
        return any(nested_dissent(item, normfn, _depth + 1, _judges)
                   for item in items)
    if hasattr(value, "__dict__") and type(value).__name__ \
            in ("SimpleNamespace", "namespace"):
        return nested_dissent(
            dict(vars(value)), normfn, _depth + 1, _judges)
    if isinstance(value, dict):
        vocab = _vocab(normfn)
        items = list(dict.items(value))[:200]
        if len(dict.items(value)) > 200:
            return True
        for key, item in items:
            variants = _variants(key, normfn)
            if health_authority_key(key, variants, normfn):
                return True
            if variants and not any(
                    _honest(v) for v in variants) \
                    and variants & vocab:
                return True
            if nested_dissent(item, normfn, _depth + 1, _judges):
                return True
        return False
    if isinstance(value, (list, tuple, set, frozenset)):
        # Underlying iteration (feed14a audit): a container
        # subclass whose __iter__ claims healthy over stored
        # dissent was believed whole.
        if isinstance(value, list):
            items = list(list.__iter__(value))
        elif isinstance(value, tuple):
            items = list(tuple.__iter__(value))
        elif isinstance(value, frozenset):
            items = list(frozenset.__iter__(value))
        else:
            items = list(set.__iter__(value))
        if len(items) > 200:
            return True
        for item in items:
            if isinstance(item, (str, bytes, bytearray)):
                variants = _variants(item, normfn)
                if health_authority_key(item, variants, normfn):
                    return True
                if variants & _vocab(normfn) and not any(
                        _honest(v) for v in variants):
                    return True
            if nested_dissent(item, normfn, _depth + 1,
                              _judges):
                return True
        return False
    if hasattr(value, "__next__") and hasattr(
            value, "__iter__"):
        return True
    # Feed17 nested descriptor object: a meta dict
    # carrying {"a": [...], "b": Evil()} where Evil.note
    # mutates the sibling list was dropped whole -- the
    # descriptor was never read inside a container.
    # Stdlib value types stand; stored/class names and
    # descriptor values judge like any nested extra.
    module = (getattr(type(value), "__module__", "")
              or "").split(".")[0]
    if module in ("builtins", "datetime", "decimal",
                  "fractions", "numpy", "pandas",
                  "collections", "typing", "enum",
                  "pathlib", "uuid"):
        return False
    vocab = _vocab(normfn)
    stored = {}
    try:
        namespace = vars(value)
        if isinstance(namespace, dict):
            stored.update(namespace)
    except Exception:  # noqa: BLE001,S110 - no stored
        pass
    for klass in type(value).__mro__:
        if klass in (object, dict, list, tuple, set,
                     frozenset, str, bytes, int, float,
                     bool):
            continue
        try:
            class_vars = vars(klass)
        except Exception:  # noqa: BLE001,S112
            continue
        slots = class_vars.get("__slots__")
        if isinstance(slots, str):
            slots = (slots,)
        if slots:
            for slot in slots:
                if isinstance(slot, str) and hasattr(
                        value, slot):
                    stored.setdefault(
                        slot, getattr(value, slot))
        for name, member in list(class_vars.items())[:200]:
            if name.startswith("__"):
                continue
            if isinstance(member, property) or (
                    hasattr(member, "__get__")
                    and not callable(member)):
                try:
                    stored[name] = member.__get__(
                        value, klass)
                except Exception:  # noqa: BLE001
                    return True
            elif isinstance(member, (str, bytes, dict,
                                     list, tuple, set,
                                     frozenset)):
                stored.setdefault(name, member)
    for key, item in list(stored.items())[:200]:
        variants = _variants(key, normfn)
        if health_authority_key(key, variants, normfn):
            return True
        if variants and not any(
                _honest(v) for v in variants) \
                and variants & vocab:
            return True
        if nested_dissent(item, normfn, _depth + 1,
                          _judges):
            return True
    return False



_SECRET_KEY = (
    r"(?:password|passwd|passphrase|passcode|"
    r"pass[_-]?code|"
    r"pwd(?![_-](?:index|count|changed)\b)|"
    r"pass(?![_-](?:rate|index|count|pct|percent|ratio)\b)|"
    # Leet / atbash / reverse key dress (feed14a audit):
    # p@ssw0rd / p455w0rd / kzhhdliw / drowssap = secret.
    r"p[@a]ssw[0o]rd|p455w0rd|kzhhdliw|drowssap|"
    r"secret|hvxivg|terces|s3cret|credential|"
    r"api[_-]?key|private[_-]?key|"
    r"session[_-]?id|authorization|bearer|response|"
    r"glpvm|nekot|t0ken|"
    r"(?<!fencing[_-])token(?![_-]count\b))")
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b" + _SECRET_KEY +
    r"(?:\s+is\s*:?\s*|\s*(?:[:=;]|->|=>|:=|\||/|#|~)"
    r"\s*|-is-)"
    r"(?:\"([^\"]*)\"|'([^']*)'|([^\s,;\"']+))")
# Concatenated secret dress (feed14a audit): password<secret>
# with no separator rode verbatim; honest passwords=3 /
# token_count carry no glued mixed-case/digit tail.
_SECRET_GLUED_RE = re.compile(
    r"(?i)\b(?:password|passwd|passphrase|pwd|token|secret|"
    r"api[_-]?key|session[_-]?id)"
    r"(?=(?-i:[A-Z0-9])[A-Za-z0-9_\-]{7,})[A-Za-z0-9_\-]+")
_ENCODED_LABEL_RE = re.compile(
    r"(?i)\b" + _SECRET_KEY +
    r"\s*(?:\((?:rot13|base32|base64|hex|"
    r"quoted-printable|qp|encoded|atbash|base85|a85|nato|braille|base32hex|chunked|"
    r"reverse|caesar|rot47|morse|binary|uu|uudecode|punycode)\)"
    r"|\[(?:rot13|base32|base64|hex|"
    r"quoted-printable|qp|encoded|atbash|base85|a85|nato|braille|base32hex|chunked|"
    r"reverse|caesar|rot47|morse|binary|uu|uudecode|punycode)\])"
    r"\s*(?:is\s+)?[:=]?\s*\S+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_%-]{12,}")
_HEX_SPACED_RE = re.compile(
    r"(?:[0-9a-fA-F]{2}[ :]){7,}[0-9a-fA-F]{2}")


def _decoded_assignments(token: str,
                         _depth17: int = 0) -> bool:
    """A whole token that is an encoded secret assignment:
    base64/base32/hex/quoted-printable/rot13 of
    "password=<v>" is the credential in another alphabet.
    Atbash / reverse / base85 dress too (feed14a audit)."""
    candidates = [token.translate(_ATBASH), token[::-1]]
    try:
        candidates.append(codecs.encode(token, "rot_13"))
    except Exception:  # noqa: BLE001,S110 - not rot13
        pass
    if "=" in token:
        try:
            candidates.append(quopri.decodestring(
                token.encode()).decode("ascii", "ignore"))
        except Exception:  # noqa: BLE001,S110 - not qp
            pass
    body = token.rstrip("=")
    for decoder, pad in (
            (base64.b64decode, 4), (base64.b32decode, 8)):
        try:
            candidates.append(decoder(
                body + "=" * (-len(body) % pad)).decode(
                    "ascii", "ignore"))
        except Exception:  # noqa: BLE001,S110 - not encoded
            pass
    for decoder in (base64.b85decode, base64.a85decode):
        try:
            candidates.append(decoder(
                token.encode()).decode("ascii", "ignore"))
        except Exception:  # noqa: BLE001,S110 - not base85
            pass
    if len(token) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", token):
        try:
            candidates.append(bytes.fromhex(token).decode(
                "ascii", "ignore"))
        except ValueError:
            pass
    # uu assignment dress (data16c): canonical re-encode.
    if len(token) >= 4 and 34 <= ord(token[0]) <= 64:
        try:
            raw = binascii.a2b_uu(token)
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and binascii.b2a_uu(raw).decode().strip() \
                == token:
            candidates.append(raw.decode("ascii", "ignore"))
    if any(_SECRET_ASSIGN_RE.search(c)
           or _SECRET_GLUED_RE.search(c)
           for c in candidates):
        return True
    # Feed17: chunked/mixed-seam and double-encoded
    # assignments -- dechunk the token, and judge each
    # canonical inner reading as an assignment again
    # (bounded).  Honest labels decode to no assignment.
    if _depth17 < 2:
        inner = set()
        for cand in _dechunk17(token.strip()):
            if _decoded_assignments(cand, _depth17 + 1):
                return True
        for cand in candidates:
            cand = cand.strip()
            if 8 <= len(cand) <= 512 and cand != token \
                    and any(not c.islower() for c in cand):
                inner.add(cand)
        for cand in inner:
            if _decoded_assignments(cand, _depth17 + 1):
                return True
    return False


def redact_encoded_dress(text: str) -> str:
    """Encoded-label tails, whole encoded assignments and
    secret tails (the second copy after the first was
    redacted) never ride a status line verbatim."""
    text = _ENCODED_LABEL_RE.sub("[redacted]", text)
    text = _SECRET_GLUED_RE.sub("[redacted]", text)
    # Round16 label dress (data16c): a uu/punycode/morse
    # secret label assigned a value, and a whole uu secret
    # assignment (its alphabet carries spaces), never ride
    # verbatim.  Honest pass_rate/official_volume labels
    # decode to no secret stem and stand.
    if _decoded_assignments(text.strip()):
        return "[redacted]"
    _secret_stems16 = frozenset((
        "password", "passwd", "passphrase", "passcode",
        "pwd", "pass", "token", "secret", "apikey",
        "sessionid", "credential", "credentials"))
    for match in list(re.finditer(
            r"(?:[.-]{1,4}[ /|¦｜]+)+[.-]{1,4}"
            r"\s*[:=]\s*\S+", text)):
        label = match.group(0).rsplit("=", 1)[0]
        if decoded_spellings(label.strip()) & _secret_stems16:
            text = text.replace(match.group(0), "[redacted]")
    for token in list(text.split()):
        # Every split: a uu label carries "=" in its own
        # alphabet ("(<&%S<W=O<F0=<value>").
        labels = [token[:i] for i, c in enumerate(token)
                  if c in ":=" and i
                  and token[i + 1:].strip(":=,;")]
        if any((decoded_spellings(label)
                | {re.sub(r"[^a-z]", "", label.casefold())})
               & _secret_stems16 for label in labels):
            text = text.replace(token, "[redacted]")
    # Encoded/authority secret label with a space or a
    # trailing colon (feed16a audit): uu/morse/punycode/
    # base85 password and approved_password assigned by
    # whitespace or "label: <secret>" rode verbatim; only
    # the "=" dress was judged.  A secret-shaped value
    # (8+ with a digit) after a label decoding to a
    # secret stem redacts; pass_rate / official_volume /
    # "pass rate 95" decode to no secret stem and stand.
    for match in list(re.finditer(
            r"(?:[.-]{1,4}[ /|¦｜]+)+[.-]{1,4}"
            r"(?:\s*[:=]\s*|\s+)(\S+)", text)):
        label = match.group(0)[:match.start(1)
                                - match.start()].rstrip(
                                    " \t:=/¦｜")
        if decoded_spellings(label.strip()) \
                & _secret_stems16 and re.fullmatch(
                    r"[A-Za-z0-9_\-]{8,}", match.group(1)) \
                and any(c.isdigit()
                        for c in match.group(1)):
            text = text.replace(match.group(0), "[redacted]")
    _tokens16 = list(re.finditer(r"\S+", text))
    _spans16 = []
    for _i16, _tok16 in enumerate(_tokens16):
        for _width16 in (1, 2):
            if _i16 + _width16 >= len(_tokens16):
                continue
            _label16 = " ".join(
                _tokens16[_i16 + _j16].group(0)
                for _j16 in range(_width16))
            _colon16 = _label16.endswith((":", ";"))
            _label16 = _label16.rstrip(":;")
            _value16 = _tokens16[_i16 + _width16].group(0)
            if not re.fullmatch(
                    r"[A-Za-z0-9_\-]{8,}", _value16) \
                    or not any(c.isdigit()
                               for c in _value16):
                continue
            if (decoded_spellings(_label16) | {
                    re.sub(r"[^a-z]", "",
                           _label16.casefold())}) \
                    & _secret_stems16:
                _spans16.append((
                    _tok16.start(),
                    _tokens16[_i16 + _width16].end()))
                break
    for _start16, _end16 in sorted(
            _spans16, reverse=True):
        text = text[:_start16] + "[redacted]" \
            + text[_end16:]
    # Bare pass/pwd dress (data15c): "pass <secret>" with a
    # secret-shaped value; pass_rate / pass rate telemetry
    # is not a credential claim.
    text = re.sub(
        r"(?i)\b(?:pass|pwd)\s+"
        r"(?!(?:rate|index|count)\b)"
        r"(?=[A-Za-z0-9_\-]{8,}\b)(?=\S*\d)\S+",
        "[redacted]", text)
    for match in list(_HEX_SPACED_RE.finditer(text)):
        token = match.group(0)
        try:
            decoded = bytes.fromhex(
                re.sub(r"[ :]", "", token)).decode(
                    "ascii", "ignore")
        except ValueError:
            continue
        if _SECRET_ASSIGN_RE.search(decoded):
            text = text.replace(token, "[redacted]")
    joined15 = "".join(c for c in text.strip()
                       if c not in _CHUNK_SEPS15)
    if joined15 != text.strip() and len(joined15) >= 12 \
            and _decoded_assignments(joined15):
        return "[redacted]"
    # Feed17: a chunked/mixed/double assignment as the
    # whole line (seams are not whitespace, so the token
    # scan below never sees the joined blob).
    if _decoded_assignments(text.strip()):
        return "[redacted]"
    tokens = set(_TOKEN_RE.findall(text))
    tokens |= {t for t in text.split() if len(t) >= 12}
    for token in tokens:
        if "<redacted>" in token or "[redacted]" in token:
            continue
        if _decoded_assignments(token):
            text = text.replace(token, "[redacted]")
    # Secret tail: capture each assigned value and redact
    # every later bare copy of it too.
    values = []
    for match in _SECRET_ASSIGN_RE.finditer(text):
        value = next(g for g in match.groups() if g)
        if len(value) >= 6 and value not in (
                "<redacted>", "[redacted]") \
                and value.casefold() not in (
                    "digest", "basic", "bearer", "token"):
            values.append(value)
    # Bearer/basic scheme values tail the same way.
    for match in re.finditer(
            r"(?i)\b(?:bearer|basic)\s+(\S+)", text):
        if len(match.group(1)) >= 6:
            values.append(match.group(1))
    for value in values:
        text = text.replace(value, "[redacted]")
    return text

def snapshot_tz(value):
    """Plain datetime with a snapshotted, real fixed offset,
    or None.  An evil tzinfo flips/fabricates utcoffset
    after the gate approved, returns +15:00 / sub-minute
    offsets, or raises: the stamp is absent evidence.
    Honest fixed offsets (-12:00..+14:00, whole minutes)
    rebuild exactly."""
    if not isinstance(value, datetime):
        return None
    try:
        tz = datetime.tzinfo.__get__(value)
        fields = (
            datetime.year.__get__(value),
            datetime.month.__get__(value),
            datetime.day.__get__(value),
            datetime.hour.__get__(value),
            datetime.minute.__get__(value),
            datetime.second.__get__(value),
            datetime.microsecond.__get__(value))
        naive = datetime(*fields)
        if tz is None:
            return naive
        if type(tz) is timezone:
            offset = timezone.utcoffset(tz, None)
            offsets = (offset, offset)
        elif type(tz).__module__ == "zoneinfo":
            # Fold is part of the instant (feed14a audit):
            # ambiguous fall-back 01:30 fold=1 is EST, and
            # utcoffset(naive) minted the EDT hour instead.
            probe = naive.replace(
                tzinfo=tz, fold=datetime.fold.__get__(value))
            offsets = (tz.utcoffset(probe),
                       tz.utcoffset(probe))
        else:
            # A custom tzinfo can flip after any number of
            # gate reads (feed13a audit): only the stdlib
            # fixed-offset and zoneinfo clocks are evidence.
            return None
    except Exception:  # noqa: BLE001 - evil tz is absent
        return None
    if offsets[0] is None or offsets[0] != offsets[1]:
        return None
    offset = offsets[0]
    if not isinstance(offset, timedelta):
        return None
    total = offset.total_seconds()
    if total % 60 or not -12 * 3600 <= total <= 14 * 3600:
        return None
    return naive.replace(tzinfo=timezone(offset))
