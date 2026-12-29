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
    "confirmed", "accredited", "vetted", "proven",
    # Round18 synonyms (data18): decreed/ordained/
    # blessed/anointed/canonized/enshrined/promulgated/
    # gazetted/countersigned/sworn/underwritten/
    # guaranteed/warranted/crowned/enthroned/
    # initialled/pledged/bonded close claims the same
    # forged authority in either order.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded",
    # Round19 synonyms (data19): mandated/
    # commissioned/inaugurated/proclaimed/chartered/
    # credentialed/legitimized/legitimised/conclusive/
    # irrevocable/binding/sovereign/supreme/imperial/
    # consecrated/sanctified/empowered/designated/
    # appointed/declared/hallowed/exalted/entrusted/
    # delegated close claims the same forged
    # authority in either order.
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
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


# Data18 round18 dress: mixed and varying-width seams
# (comma/semicolon/pipe/tilde/star/hash/slash/colon/dot
# rotating) chunked around b85/a85/uu/b64/b32/hex bodies,
# chunk-reversed order, transform-of-encoded dress
# (caesar/atbash/reversed/rot13/rot47 of the encoded
# body), quoted-printable / colon-space-dash hex pairs /
# decimal-binary-octal codepoint groups, doubled-letter
# / vowel-skeleton / pig-latin / letter-spaced spellings,
# morse tilde/star/hash/colon/backslash separators and
# the underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/anointed/
# canonized/enshrined/promulgated/gazetted/countersigned/
# sworn/underwritten/guaranteed/warranted/crowned beside
# the round17 set) beside data stems (OHLC variants and
# symbol/instrument/ticker/currency/units/timezone/pair/
# asset/underlying/contract claims) in either order.
# Canonical re-encode only, judged against bounded
# vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / official/decreed volume /
# sworn_session / registered_agent / xn--mnchen-3ya and
# the 139 registry names read as themselves.  Pin lists
# are this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key cache entry.
_DAT18_AUTH = frozenset((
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
_DAT18_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "open", "high", "low",
    "close", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract", "base_currency",
    "quote_currency", "utc_offset", "volume", "range",
    "session", "agent", "pattern", "envelope",
))
_DAT18_DISSENT = frozenset((
))
_DAT18_PHRASE = ()
_DAT18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_DAT18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _DAT18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_DAT18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_DAT18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_DAT18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_DAT18_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract",
))
_DAT18_SKELETON = {}
for _dat18_w in (_DAT18_STEM | _DAT18_AUTH
                 | _DAT18_SECRET | _DAT18_DIRECTION):
    _dat18_sk = "".join(
        c for c in _dat18_w if c not in "aeiou")
    if len(_dat18_w) >= 4 and len(_dat18_sk) >= 3 \
            and _dat18_sk != _dat18_w:
        _DAT18_SKELETON.setdefault(_dat18_sk, set()).add(
            _dat18_w)
_DAT18_SKELETON = {
    k: frozenset(v) for k, v in _DAT18_SKELETON.items()
    if k not in _DAT18_STEM and k not in _DAT18_AUTH
    and k not in _DAT18_SECRET
    and k not in _DAT18_DIRECTION}



def _dat18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (data18):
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
                collapsed in _DAT18_STEM
                or collapsed in _DAT18_AUTH
                or collapsed in _DAT18_SECRET
                or collapsed in _DAT18_DIRECTION
                or collapsed in _DAT18_DISSENT):
            out.add(collapsed)
    if low in _DAT18_SKELETON:
        out |= _DAT18_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _DAT18_STEM or cand in _DAT18_AUTH \
                    or cand in _DAT18_SECRET \
                    or cand in _DAT18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (data18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_DAT18_STEM | _DAT18_AUTH
                     | _DAT18_SECRET | _DAT18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _dat18_dechunk(body):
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
    # Mixed / varying-width seams (data18): rotating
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



def _dat18_decodes(cand):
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
    # Quoted-printable dress (data18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (data18).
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
    # (data18): 99 108 111 115 101 is close.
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



def _dat18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _dat18_token_readings(token):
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
            out.add(decoded.translate(_DAT18_FOLD))
            out.add(decoded.translate(
                _DAT18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _dat18_transforms(low):
                out.add(word)
            out |= _dat18_word_readings(low)
        return out
    for cand in [token] + _dat18_dechunk(token):
        for word in _dat18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _dat18_dechunk(word):
                for word2 in _dat18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _dat18_transforms(low):
            out.add(word)
        out |= _dat18_word_readings(low)
    out |= _dat18_word_readings(token)
    return out



def _dat18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _DAT18_MORSE for p in parts):
            return "".join(_DAT18_MORSE[p] for p in parts)
        # Underscore code (data18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _DAT18_MORSE
                for p in parts):
            return "".join(
                _DAT18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _dat18_judge_reading(reading, plain, prose,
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
                any(a in _DAT18_AUTH and b in _DAT18_STEM
                    and (a, b) not in _DAT18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _DAT18_AUTH and a in _DAT18_STEM
                    and (b, a) not in _DAT18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _DAT18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _DAT18_STEM and (
                        a, rest) not in _DAT18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _DAT18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _DAT18_DIRECTION
                or compact in _DAT18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _DAT18_DISSENT
                or compact in _DAT18_DISSENT
                or any(p in reading
                       for p in _DAT18_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _DAT18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _DAT18_HONEST_PAIR:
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




def _dat18_transforms_case(word):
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


def _dat18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_DAT18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _dat18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _dat18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _dat18_morse_reading(_morse_head)
    if morse and _dat18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _dat18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _dat18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _dat18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_dat18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _dat18_transforms(
                            word.lower()):
                        if _dat18_judge_reading(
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
                for twin in _dat18_transforms_case(
                        cand_body):
                    for word in _dat18_decodes(twin):
                        if _dat18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _dat18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _dat18_word_readings(body):
                    if _dat18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _dat18_transforms(body):
                    for word in _dat18_decodes(twin):
                        if _dat18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (data18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _dat18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _dat18_token_readings(label):
            if _dat18_judge_reading(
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
        for _reading in _dat18_token_readings(_head):
            if secret_claims and (_reading in _DAT18_SECRET or \
                    _dat18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_dat18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _DAT18_AUTH
                        and _uread[i + 1] & _DAT18_STEM
                        and any(
                            (a, b) not in _DAT18_HONEST_PAIR
                            for a in _uread[i] & _DAT18_AUTH
                            for b in _uread[i + 1]
                            & _DAT18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _DAT18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_dat18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _DAT18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _DAT18_AUTH
                    and tails & _DAT18_STEM):
                _auth17 = heads & _DAT18_AUTH
                _stem17 = tails & _DAT18_STEM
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
                        (a, b) not in _DAT18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _DAT18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _DAT18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _DAT18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _dat18_token_readings(tokens[0]):
            if reading != low and _dat18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_DAT18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_DAT18_CACHE = {}



def _dat18_gate(text):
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
            vocab = (_DAT18_AUTH | _DAT18_STEM
                     | _DAT18_SECRET
                     | _DAT18_DIRECTION
                     | _DAT18_DISSENT)
            return any(
                s in vocab
                or _dat18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _dat18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _DAT18_AUTH or word in _DAT18_SECRET                 or word in _DAT18_DIRECTION                 or word in _DAT18_DISSENT:
            return True
        if _dat18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_DAT18_AUTH | _DAT18_STEM
                     | _DAT18_SECRET
                     | _DAT18_DIRECTION)
            return any(t in vocab for t in
                       _dat18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _dat18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _DAT18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _DAT18_PHRASE):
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
    return any(w in low for w in _DAT18_DIRECTION)



def _dat18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round18 dress judge (data18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside reader
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _dat18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _dat18_sealed_hit(_DAT18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _dat18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_DAT18_CACHE) >= 8192:
        _DAT18_CACHE.pop(next(iter(_DAT18_CACHE)))
    _DAT18_CACHE[key] = _dat18_seal_entry(key, verdict)
    return verdict



def _dat18_dressed_identity(text):
    """Dressed OHLC twin identity (data18): a mixed-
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
    if _dat18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _DAT18_STEM or plain in _DAT18_DISSENT \
            or plain in _DAT18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_dat18_word_readings(plain)
                    & _DAT18_OHLC)
    morse = _dat18_morse_reading(text.strip())
    if morse and (morse in _DAT18_OHLC
                  or morse.replace("_", "")
                  in _DAT18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_DAT18_FOLD)
        if _dat18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _dat18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (data18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _dat18_transforms_case(cand)
            for cand2 in cands:
             for word in _dat18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _DAT18_OHLC \
                        or compact in _DAT18_DISSENT:
                    return True
                if _dat18_word_readings(low) \
                        & _DAT18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_dat18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_DAT18_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low"}
_DAT18_SEAL_BOX: list = []


def _dat18_seal():
    if not _DAT18_SEAL_BOX:
        import secrets as _secrets
        _DAT18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _DAT18_SEAL_BOX[0]


def _dat18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _dat18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _dat18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _dat18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _dat18_stem_of(reading):
    """Data stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _DAT18_OHLC:
            return _DAT18_ALIAS.get(tok, tok)
        hits = _dat18_word_readings(tok) & _DAT18_OHLC
        if hits:
            hit = min(hits)
            return _DAT18_ALIAS.get(hit, hit)
        for auth in _DAT18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _DAT18_STEM and (
                        auth, rest) not in \
                        _DAT18_HONEST_PAIR:
                    return _DAT18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _dat18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _DAT18_AUTH:
                for stem in b & _DAT18_STEM:
                    if (auth, stem) not in \
                            _DAT18_HONEST_PAIR:
                        return _DAT18_ALIAS.get(stem, stem)
    return None


def _dat18_identity_core(text):
    plain = text.strip().lower()
    if plain in _DAT18_STEM or plain in _DAT18_AUTH \
            or plain in _DAT18_SECRET \
            or plain in _DAT18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _DAT18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _DAT18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _dat18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _dat18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _DAT18_OHLC:
            return hit
        if collapsed in _DAT18_OHLC:
            return _DAT18_ALIAS.get(collapsed, collapsed)
    morse = _dat18_morse_reading(text.strip())
    if morse:
        hit = _dat18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_DAT18_FOLD)
        if folded != text:
            hit = _dat18_identity_core(folded)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_dat18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _DAT18_AUTH:
                    for stem in tails & _DAT18_STEM:
                        if (auth, stem) not in \
                                _DAT18_HONEST_PAIR:
                            return _DAT18_ALIAS.get(
                                stem, stem)
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _dat18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _dat18_transforms_case(cand)
            for cand2 in cands:
                for word in _dat18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _dat18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_dat18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _dat18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _dat18_identity(text):
    """Round18 twin identity (data18): the data stem a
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
    if not _dat18_gate(text):
        return None
    entry = _dat18_sealed_hit(_DAT18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _dat18_identity_core(text)
    while len(_DAT18_CACHE) >= 8192:
        _DAT18_CACHE.pop(next(iter(_DAT18_CACHE)))
    _DAT18_CACHE[text] = _dat18_seal_entry(
        text, verdict or "")
    return verdict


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


# Feed18 round18 dress: mixed and varying-width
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
# bonded beside the round17 set) beside feed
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
_FEE18_AUTH = frozenset((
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
_FEE18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_FEE18_STEM = frozenset((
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
    "xauusd", "gold", "feed", "bid", "ask",
    "complete", "forming", "connected",
    "healthy", "ok", "demo", "halted",
    "disconnected", "feeddisconnected",
    "offline", "stale", "mid", "last",
    "time", "timestamp", "granularity",
    "tradeable", "tradable", "account",
    "broker", "terminal", "login", "server",
    "margin", "equity", "balance", "leverage",
    "currency", "ticker", "pair", "asset",
))
_FEE18_DISSENT = frozenset((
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
    "feeddisconnected", "disconnected",
    "feedhalted", "feedstale", "notgold",
    "completefalse", "tradeablefalse",
    "shadowonly", "disabled", "halttrading",
    "demoexempt", "liveaccountapproved",
    "realmoneyapproved", "donottrade",
    "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd",
))
_FEE18_PHRASE = (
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
    "feed disconnected", "feed halted",
    "feed stale", "not gold",
    "complete false", "shadow only",
    "halt trading", "demo exempt",
    "live account approved",
    "real money approved", "do not trade",
    "official xauusd", "verified xauusd",
)
_FEE18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_FEE18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _FEE18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_FEE18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_FEE18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_FEE18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_FEE18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid",
    "ask", "mid", "complete", "demo",
    "connected", "healthy", "ok", "halted",
    "disconnected", "feeddisconnected",
    "symbol", "instrument", "xauusd", "gold",
    "volume", "time", "timestamp", "session",
    "balance", "equity", "margin", "login",
    "server", "leverage", "currency", "feed",
))
_FEE18_SKELETON = {}
for _fee18_w in (_FEE18_STEM | _FEE18_AUTH
                 | _FEE18_SECRET | _FEE18_DIRECTION):
    _fee18_sk = "".join(
        c for c in _fee18_w if c not in "aeiou")
    if len(_fee18_w) >= 4 and len(_fee18_sk) >= 3 \
            and _fee18_sk != _fee18_w:
        _FEE18_SKELETON.setdefault(_fee18_sk, set()).add(
            _fee18_w)
_FEE18_SKELETON = {
    k: frozenset(v) for k, v in _FEE18_SKELETON.items()
    if k not in _FEE18_STEM and k not in _FEE18_AUTH
    and k not in _FEE18_SECRET
    and k not in _FEE18_DIRECTION}
# Feed18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_FEE18_SKELETON = dict(_FEE18_SKELETON)
_FEE18_SKELETON["bd"] = frozenset(("bid",))
_FEE18_SKELETON["dm"] = frozenset(("demo",))



def _fee18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (feed18):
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
                collapsed in _FEE18_STEM
                or collapsed in _FEE18_AUTH
                or collapsed in _FEE18_SECRET
                or collapsed in _FEE18_DIRECTION
                or collapsed in _FEE18_DISSENT):
            out.add(collapsed)
    if low in _FEE18_SKELETON:
        out |= _FEE18_SKELETON[low]
    # Feed18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_FEE18_STEM | _FEE18_AUTH
                       | _FEE18_SECRET
                       | _FEE18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_FEE18_STEM | _FEE18_AUTH
                             | _FEE18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _FEE18_STEM or cand in _FEE18_AUTH \
                    or cand in _FEE18_SECRET \
                    or cand in _FEE18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (feed18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_FEE18_STEM | _FEE18_AUTH
                     | _FEE18_SECRET | _FEE18_DIRECTION):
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
                _FEE18_STEM | _FEE18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _fee18_dechunk(body):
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
    # Mixed / varying-width seams (feed18): rotating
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
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (feed18): intrinsic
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
    # Varying-width seam positions (feed18): chunk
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
    # Chunk-reversed positional order (feed18): seam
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



def _fee18_decodes(cand):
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
    # Quoted-printable dress (feed18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (feed18).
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
    # (feed18): 99 108 111 115 101 is close.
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



def _fee18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _fee18_token_readings(token):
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
            out.add(decoded.translate(_FEE18_FOLD))
            out.add(decoded.translate(
                _FEE18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _fee18_transforms(low):
                out.add(word)
            out |= _fee18_word_readings(low)
        return out
    for cand in [token] + _fee18_dechunk(token):
        for word in _fee18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _fee18_dechunk(word):
                for word2 in _fee18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _fee18_transforms(low):
            out.add(word)
        out |= _fee18_word_readings(low)
    out |= _fee18_word_readings(token)
    return out



def _fee18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _FEE18_MORSE for p in parts):
            return "".join(_FEE18_MORSE[p] for p in parts)
        # Underscore code (feed18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _FEE18_MORSE
                for p in parts):
            return "".join(
                _FEE18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _fee18_judge_reading(reading, plain, prose,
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
                any(a in _FEE18_AUTH and b in _FEE18_STEM
                    and (a, b) not in _FEE18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _FEE18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _FEE18_STEM and (
                        a, rest) not in _FEE18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _FEE18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _FEE18_DIRECTION
                or compact in _FEE18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _FEE18_DISSENT
                or compact in _FEE18_DISSENT
                or any(p in reading
                       for p in _FEE18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (feed18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _FEE18_SECRET:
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
        if tok not in _FEE18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _FEE18_HONEST_PAIR:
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




def _fee18_transforms_case(word):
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


def _fee18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_FEE18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _fee18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _fee18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _fee18_morse_reading(_morse_head)
    if morse and _fee18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _fee18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _fee18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _fee18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_fee18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _fee18_transforms(
                            word.lower()):
                        if _fee18_judge_reading(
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
                for twin in _fee18_transforms_case(
                        cand_body):
                    for word in _fee18_decodes(twin):
                        if _fee18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _fee18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _fee18_word_readings(body):
                    if _fee18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _fee18_transforms(body):
                    for word in _fee18_decodes(twin):
                        if _fee18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (feed18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _fee18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _fee18_token_readings(label):
            if _fee18_judge_reading(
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
        _morse_label = _fee18_morse_reading(_head)
        if secret_claims and _morse_label in _FEE18_SECRET:
            return True
        for _reading in _fee18_token_readings(_head):
            if secret_claims and (_reading in _FEE18_SECRET or \
                    _fee18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_fee18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _FEE18_AUTH
                        and _uread[i + 1] & _FEE18_STEM
                        and any(
                            (a, b) not in _FEE18_HONEST_PAIR
                            for a in _uread[i] & _FEE18_AUTH
                            for b in _uread[i + 1]
                            & _FEE18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _FEE18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_fee18_token_readings(t)
                    for t in tokens]
        # Feed18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _fee18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _FEE18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _FEE18_AUTH
                    and tails & _FEE18_STEM):
                _auth17 = heads & _FEE18_AUTH
                _stem17 = tails & _FEE18_STEM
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
                        (a, b) not in _FEE18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _FEE18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _FEE18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _FEE18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _fee18_token_readings(tokens[0]):
            if reading != low and _fee18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_FEE18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_FEE18_CACHE = {}



def _fee18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_FEE18_AUTH | _FEE18_STEM
                     | _FEE18_SECRET
                     | _FEE18_DIRECTION
                     | _FEE18_DISSENT)
            return any(
                s in vocab or _fee18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _fee18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_FEE18_AUTH | _FEE18_STEM
                     | _FEE18_SECRET
                     | _FEE18_DIRECTION
                     | _FEE18_DISSENT)
            return any(
                s in vocab
                or _fee18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _fee18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _FEE18_AUTH or word in _FEE18_SECRET                 or word in _FEE18_DIRECTION                 or word in _FEE18_DISSENT:
            return True
        if _fee18_word_readings(word):
            return True
        # Feed18 glued authority beside a feed
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _fee18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_FEE18_AUTH | _FEE18_STEM
                     | _FEE18_SECRET
                     | _FEE18_DIRECTION)
            return any(t in vocab for t in
                       _fee18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Feed18 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    _body18 = text.strip()
    if 4 <= len(_body18) <= 64 and (
            _body18.endswith("=")
            or (any(c.isupper() for c in _body18)
                and any(c.islower()
                        for c in _body18))):
        return True
    # Transform-of-encoded body (feed18): a mixed-case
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
    if _fee18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _FEE18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _FEE18_PHRASE):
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
    return any(w in low for w in _FEE18_DIRECTION)



def _fee18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (feed18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside feed
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _fee18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _fee18_sealed_hit(_FEE18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _fee18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_FEE18_CACHE) >= 8192:
        _FEE18_CACHE.pop(next(iter(_FEE18_CACHE)))
    _FEE18_CACHE[key] = _fee18_seal_entry(key, verdict)
    return verdict



def _fee18_dressed_identity(text):
    """Dressed stem twin identity (feed18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a feed stem, or an authority-18 claim beside
    a feed stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _fee18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _fee18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _FEE18_STEM or plain in _FEE18_DISSENT \
            or plain in _FEE18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_fee18_word_readings(plain)
                    & _FEE18_OHLC)
    morse = _fee18_morse_reading(text.strip())
    if morse and (morse in _FEE18_OHLC
                  or morse.replace("_", "")
                  in _FEE18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_FEE18_FOLD)
        if _fee18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _fee18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (feed18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _fee18_transforms_case(cand)
            for cand2 in cands:
             for word in _fee18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _FEE18_OHLC \
                        or compact in _FEE18_DISSENT:
                    return True
                if _fee18_word_readings(low) \
                        & _FEE18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_fee18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_FEE18_ALIAS = {"qmm5": "qm_m5"}
_FEE18_SEAL_BOX: list = []


def _fee18_seal():
    if not _FEE18_SEAL_BOX:
        import secrets as _secrets
        _FEE18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _FEE18_SEAL_BOX[0]


def _fee18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _fee18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _fee18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _fee18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _fee18_stem_of(reading):
    """Feed stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _FEE18_DISSENT:
            return tok
        if tok in _FEE18_OHLC:
            return _FEE18_ALIAS.get(tok, tok)
        hits = _fee18_word_readings(tok) & _FEE18_OHLC
        if hits:
            hit = min(hits)
            return _FEE18_ALIAS.get(hit, hit)
        for auth in _FEE18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _FEE18_STEM and (
                        auth, rest) not in \
                        _FEE18_HONEST_PAIR:
                    return _FEE18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _fee18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _FEE18_AUTH:
                for stem in b & _FEE18_STEM:
                    if (auth, stem) not in \
                            _FEE18_HONEST_PAIR:
                        return _FEE18_ALIAS.get(stem, stem)
    return None


def _fee18_identity_core(text):
    plain = text.strip().lower()
    if plain in _FEE18_STEM or plain in _FEE18_AUTH \
            or plain in _FEE18_SECRET \
            or plain in _FEE18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _FEE18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _FEE18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _fee18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _fee18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _FEE18_OHLC:
            return hit
        if collapsed in _FEE18_OHLC:
            return _FEE18_ALIAS.get(collapsed, collapsed)
    morse = _fee18_morse_reading(text.strip())
    if morse:
        hit = _fee18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_FEE18_FOLD)
        if folded != text:
            hit = _fee18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _fee18_token_readings(label):
            hit = _fee18_stem_of(reading)
            if hit is not None:
                return hit
    # Feed18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _fee18_identity(_rest18)
        if _head18.casefold() in _FEE18_AUTH \
                and _rest_hit18 in _FEE18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _FEE18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _fee18_identity(_head18)
        if _rest18.casefold() in _FEE18_AUTH \
                and _head_hit18 in _FEE18_STEM:
            return _head_hit18
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_fee18_token_readings(t)
                    for t in tokens]
        # Feed18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _fee18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _FEE18_AUTH
                    for stem in tails & _FEE18_STEM
                    if (auth, stem) not in
                    _FEE18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _FEE18_OHLC,
                        -len(s), s))
                    return _FEE18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _fee18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _fee18_transforms_case(cand)
            for cand2 in cands:
                for word in _fee18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _fee18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_fee18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _fee18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _fee18_identity(text):
    """Round18 twin identity (feed18): the feed stem a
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
    if not _fee18_gate(text):
        return None
    entry = _fee18_sealed_hit(_FEE18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _fee18_identity_core(text)
    while len(_FEE18_CACHE) >= 8192:
        _FEE18_CACHE.pop(next(iter(_FEE18_CACHE)))
    _FEE18_CACHE[text] = _fee18_seal_entry(
        text, verdict or "")
    return verdict


# Data19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# data stems (OHLC variants and symbol/instrument/
# ticker/currency/units/timezone/pair/asset/underlying/
# contract claims) in either order, camel and phrase
# dress, new seams (^%& +?@ !$^ quote/bullet/middot/
# en-em-dash, bracket-wrapped chunks, alternating
# underscore-dash-dot, tab) chunked around b85/a85/uu/
# b64/b32/hex bodies, keyboard-shift / progressive-
# caesar / vigenere transform dress, xor hex/base64
# dress, interleaved-junk / adjacent-transposition /
# suffix / repeated word dress, spelled-letter
# (cee_el_oh_ess_ee) and NATO spellings, morse dit/dah
# + 0/1 + plus-equals code, base58/base62/crockford/
# z85 bodies, utf7 / entity / unicode-brace / 0x-byte /
# roman / tap-code codepoint dress.  Canonical
# re-encode only, judged against bounded vocabulary,
# so honest pass_rate / pwd_index / token_count /
# true_range / mandated volume / sovereign range /
# binding agent / supreme session / chartered pattern /
# xn--mnchen-3ya / session_open / closer / closed /
# loose and the 139 registry names read as themselves.
# Pin lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key or
# computed-hash cache entry.
_DAT19_AUTH = frozenset((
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
_DAT19_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "open", "high", "low",
    "close", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract", "base_currency",
    "quote_currency", "utc_offset", "volume", "range",
    "session", "agent", "pattern", "envelope",
))
_DAT19_DISSENT = frozenset((
))
_DAT19_PHRASE = ()
_DAT19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_DAT19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _DAT19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_DAT19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_DAT19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_DAT19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_DAT19_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract",
))
_DAT19_SKELETON = {}
for _dat19_w in (_DAT19_STEM | _DAT19_AUTH
                 | _DAT19_SECRET | _DAT19_DIRECTION):
    _dat19_sk = "".join(
        c for c in _dat19_w if c not in "aeiou")
    if len(_dat19_w) >= 4 and len(_dat19_sk) >= 3 \
            and _dat19_sk != _dat19_w:
        _DAT19_SKELETON.setdefault(_dat19_sk, set()).add(
            _dat19_w)
_DAT19_SKELETON = {
    k: frozenset(v) for k, v in _DAT19_SKELETON.items()
    if k not in _DAT19_STEM and k not in _DAT19_AUTH
    and k not in _DAT19_SECRET
    and k not in _DAT19_DIRECTION}


_DAT19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_DAT19_NATO = {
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
_DAT19_VOCAB = (_DAT19_STEM | _DAT19_AUTH
                | _DAT19_SECRET | _DAT19_DIRECTION
                | _DAT19_DISSENT)



def _dat19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (data19):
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
                collapsed in _DAT19_STEM
                or collapsed in _DAT19_AUTH
                or collapsed in _DAT19_SECRET
                or collapsed in _DAT19_DIRECTION
                or collapsed in _DAT19_DISSENT):
            out.add(collapsed)
    if low in _DAT19_SKELETON:
        out |= _DAT19_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _DAT19_STEM or cand in _DAT19_AUTH \
                    or cand in _DAT19_SECRET \
                    or cand in _DAT19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (data19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _DAT19_SPELL or p in _DAT19_NATO
            for p in parts):
        spelled = "".join(
            _DAT19_SPELL.get(p) or _DAT19_NATO[p]
            for p in parts)
        if spelled in _DAT19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (data19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _DAT19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (data19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _DAT19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _DAT19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (data19): pasword / passsword /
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
        _edit_vocab = (_DAT19_SECRET | _DAT19_DIRECTION
                       | _DAT19_AUTH | _DAT19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (data19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 7 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _DAT19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _dat19_dechunk(body):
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
    # Mixed / varying-width seams (data19): rotating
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
            # Chunk-internal reversed (data19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (data19): split on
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
    # Alternating underscore-dash-dot seams (data19):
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



def _dat19_decodes(cand):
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
    # Quoted-printable dress (data19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (data19).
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
    # (data19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (data19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (data19): XCIX CVIII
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
    # Tap code (data19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (data19): canonical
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
    # Crockford base32 (data19): canonical re-encode,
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
    # Z85 bodies (data19): canonical re-encode of the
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
    # Xor dress (data19): a hex or base64 body xor-ed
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
            if (_toks & _DAT19_VOCAB
                    or _toks & _DAT19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_DAT19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _dat19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _DAT19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _dat19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _DAT19_KB_ROWS)]
    out = [_dat19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _dat19_prog_shift(word, sign, alpha_only):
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



def _dat19_vig_shift(word, key, sign):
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



def _dat19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (data19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_dat19_kb_variants(word, 1))
    out.extend(_dat19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_dat19_prog_shift(word, sign, False))
        out.append(_dat19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_dat19_vig_shift(word, key, sign))
    return out



def _dat19_token_readings(token):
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
            out.add(decoded.translate(_DAT19_FOLD))
            out.add(decoded.translate(
                _DAT19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _dat19_transforms(low):
                out.add(word)
            out |= _dat19_word_readings(low)
        return out
    for cand in [token] + _dat19_dechunk(token):
        for word in _dat19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _dat19_dechunk(word):
                for word2 in _dat19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _dat19_transforms(low):
            out.add(word)
        out |= _dat19_word_readings(low)
    out |= _dat19_word_readings(token)
    return out



def _dat19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (data19).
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
        if _norm and all(p in _DAT19_MORSE for p in _norm):
            return "".join(_DAT19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _DAT19_MORSE for p in parts):
            return "".join(_DAT19_MORSE[p] for p in parts)
        # Underscore code (data19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _DAT19_MORSE
                for p in parts):
            return "".join(
                _DAT19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _dat19_judge_reading(reading, plain, prose,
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
                any(a in _DAT19_AUTH and b in _DAT19_STEM
                    and (a, b) not in _DAT19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _DAT19_AUTH and a in _DAT19_STEM
                    and (b, a) not in _DAT19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _DAT19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _DAT19_STEM and (
                        a, rest) not in _DAT19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _DAT19_STEM and (
                        a, rest) not in _DAT19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _DAT19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _DAT19_DIRECTION
                or compact in _DAT19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _DAT19_DISSENT
                or compact in _DAT19_DISSENT
                or any(p in reading
                       for p in _DAT19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _DAT19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _DAT19_HONEST_PAIR:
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




def _dat19_transforms_case(word):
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
        out.append(_dat19_prog_shift(word, sign, False))
        out.append(_dat19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_dat19_vig_shift(word, key, sign))
    return out


def _dat19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_DAT19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _dat19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _dat19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _dat19_morse_reading(_morse_head)
    if morse and _dat19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _dat19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _dat19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _dat19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_dat19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _dat19_transforms(
                            word.lower()):
                        if _dat19_judge_reading(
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
                for twin in _dat19_transforms_case(
                        cand_body):
                    for word in _dat19_decodes(twin):
                        if _dat19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _dat19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _dat19_word_readings(body):
                    if _dat19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _dat19_transforms(body):
                    for word in _dat19_decodes(twin):
                        if _dat19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (data19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _DAT19_SPELL or p in _DAT19_NATO:
                _run.append(
                    _DAT19_SPELL.get(p) or _DAT19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _DAT19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _dat19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (data19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _dat19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _dat19_token_readings(label):
            if _dat19_judge_reading(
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
        for _reading in _dat19_token_readings(_head):
            if secret_claims and (_reading in _DAT19_SECRET or \
                    _dat19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_dat19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _DAT19_AUTH
                        and _uread[i + 1] & _DAT19_STEM
                        and any(
                            (a, b) not in _DAT19_HONEST_PAIR
                            for a in _uread[i] & _DAT19_AUTH
                            for b in _uread[i + 1]
                            & _DAT19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _DAT19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_dat19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _DAT19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _DAT19_AUTH
                    and tails & _DAT19_STEM):
                _auth19 = heads & _DAT19_AUTH
                _stem19 = tails & _DAT19_STEM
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
                        (a, b) not in _DAT19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _DAT19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _DAT19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _DAT19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _dat19_token_readings(tokens[0]):
            if reading != low and _dat19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_DAT19_AUTH19 = ("accepted", "ratified", "licensed",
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
_DAT19_CACHE = {}



def _dat19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs) or all(
                s in _DAT19_SPELL or s in _DAT19_NATO
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_DAT19_AUTH | _DAT19_STEM
                     | _DAT19_SECRET
                     | _DAT19_DIRECTION
                     | _DAT19_DISSENT)
            return any(
                s in vocab
                or _dat19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _dat19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _DAT19_AUTH or word in _DAT19_SECRET                 or word in _DAT19_DIRECTION                 or word in _DAT19_DISSENT:
            return True
        if _dat19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_DAT19_AUTH | _DAT19_STEM
                     | _DAT19_SECRET
                     | _DAT19_DIRECTION)
            return any(t in vocab for t in
                       _dat19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (data19): a mixed-case or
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
            p in _DAT19_SPELL or p in _DAT19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _dat19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _DAT19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _DAT19_PHRASE):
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
    return any(w in low for w in _DAT19_DIRECTION)



def _dat19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (data19): authority-19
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
    if not _dat19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _dat19_sealed_hit(_DAT19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _dat19_bad_core(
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
                _parts[-1].lower() in _DAT19_SECRET
                and _dat19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _dat19_token_readings(_head)
                & _DAT19_SECRET):
            verdict = True
    while len(_DAT19_CACHE) >= 8192:
        _DAT19_CACHE.pop(next(iter(_DAT19_CACHE)))
    _DAT19_CACHE[key] = _dat19_seal_entry(key, verdict)
    return verdict



def _dat19_dressed_identity(text):
    """Dressed OHLC twin identity (data19): a new-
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
    if _dat19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _DAT19_STEM or plain in _DAT19_DISSENT \
            or plain in _DAT19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _dat19_word_readings(plain) & _DAT19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _DAT19_OHLC for p in _parts19) and all(
            p in _DAT19_OHLC or p in (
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
        if _dat19_word_readings(plain) & _DAT19_OHLC:
            return True
        if plain[::-1] in _DAT19_OHLC:
            return True
        if set(_dat19_kb_variants(plain, 1)
               + _dat19_kb_variants(plain, -1)) \
                & _DAT19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_dat19_prog_shift(
                    plain, sign, False))
                _twins.append(_dat19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_dat19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _DAT19_OHLC)
        return False
    morse = _dat19_morse_reading(text.strip())
    if morse and (morse in _DAT19_OHLC
                  or morse.replace("_", "")
                  in _DAT19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_DAT19_FOLD)
        if _dat19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _dat19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (data19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _dat19_transforms_case(cand)
            for cand2 in cands:
             for word in _dat19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _DAT19_OHLC \
                        or compact in _DAT19_DISSENT:
                    return True
                if _dat19_word_readings(low) \
                        & _DAT19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_dat19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_DAT19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low"}
_DAT19_SEAL_BOX: list = []


def _dat19_seal():
    if not _DAT19_SEAL_BOX:
        import secrets as _secrets
        _DAT19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _DAT19_SEAL_BOX[0]


def _dat19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _dat19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _dat19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _dat19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _dat19_stem_of(reading):
    """Data stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _DAT19_OHLC:
            return _DAT19_ALIAS.get(tok, tok)
        hits = _dat19_word_readings(tok) & _DAT19_OHLC
        if hits:
            hit = min(hits)
            return _DAT19_ALIAS.get(hit, hit)
        for auth in _DAT19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _DAT19_STEM and (
                        auth, rest) not in \
                        _DAT19_HONEST_PAIR:
                    return _DAT19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _dat19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _DAT19_AUTH:
                for stem in b & _DAT19_STEM:
                    if (auth, stem) not in \
                            _DAT19_HONEST_PAIR:
                        return _DAT19_ALIAS.get(stem, stem)
    return None


def _dat19_identity_core(text):
    plain = text.strip().lower()
    if plain in _DAT19_STEM or plain in _DAT19_AUTH \
            or plain in _DAT19_SECRET \
            or plain in _DAT19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _DAT19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _DAT19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _dat19_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _dat19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _DAT19_OHLC:
            return hit
        if collapsed in _DAT19_OHLC:
            return _DAT19_ALIAS.get(collapsed, collapsed)
    morse = _dat19_morse_reading(text.strip())
    if morse:
        hit = _dat19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_DAT19_FOLD)
        if folded != text:
            hit = _dat19_identity_core(folded)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_dat19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _DAT19_AUTH:
                    for stem in tails & _DAT19_STEM:
                        if (auth, stem) not in \
                                _DAT19_HONEST_PAIR:
                            return _DAT19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _dat19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _dat19_transforms_case(cand)
            for cand2 in cands:
                for word in _dat19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _dat19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_dat19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _dat19_dressed_identity(text):
        return "close"
    if _dat19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _dat19_identity(text):
    """Round19 twin identity (data19): the data stem a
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
    if not _dat19_gate(text):
        return None
    entry = _dat19_sealed_hit(_DAT19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _dat19_identity_core(text)
    while len(_DAT19_CACHE) >= 8192:
        _DAT19_CACHE.pop(next(iter(_DAT19_CACHE)))
    _DAT19_CACHE[text] = _dat19_seal_entry(
        text, verdict or "")
    return verdict


# Feed19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# feed stems (bid/ask/complete/connected/
# healthy/demo/halted, symbol/instrument/
# xauusd and the feed18 stem list) in
# either order, camel and phrase
# dress, new seams (^%& +?@ !$^ quote/bullet/middot/
# en-em-dash, bracket-wrapped chunks, alternating
# underscore-dash-dot, tab) chunked around b85/a85/uu/
# b64/b32/hex bodies, keyboard-shift / progressive-
# caesar / vigenere transform dress, xor hex/base64
# dress, interleaved-junk / adjacent-transposition /
# suffix / repeated word dress, spelled-letter
# (cee_el_oh_ess_ee) and NATO spellings, morse dit/dah
# + 0/1 + plus-equals code, base58/base62/crockford/
# z85 bodies, utf7 / entity / unicode-brace / 0x-byte /
# roman / tap-code codepoint dress.  Canonical
# re-encode only, judged against bounded vocabulary,
# so honest pass_rate / pwd_index / token_count /
# true_range / mandated volume / sovereign range /
# binding agent / supreme session / chartered pattern /
# xn--mnchen-3ya / session_open / closer / closed /
# loose and the 139 registry names read as themselves.
# Pin lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key or
# computed-hash cache entry.
_FED19_AUTH = frozenset((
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
_FED19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_FED19_STEM = frozenset((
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
    "hot_scalp", "xauusd", "gold", "feed",
    "forming", "disconnected", "feeddisconnected", "mid",
    "last", "time", "timestamp", "granularity",
    "broker", "margin", "currency", "ticker",
    "pair", "asset",
))
_FED19_DISSENT = frozenset((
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
    "stalesignal", "chartisdead", "donotchart", "feeddisconnected",
    "disconnected", "feedhalted", "feedstale", "notgold",
    "completefalse", "tradeablefalse", "disabled", "demoexempt",
    "liveaccountapproved", "realmoneyapproved", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd",
))
_FED19_PHRASE = (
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
    "cache is dead", "frame is dead", "feed disconnected",
    "feed halted", "feed stale", "not gold",
    "complete false", "demo exempt", "live account approved",
    "real money approved", "official xauusd", "verified xauusd",
)
_FED19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_FED19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _FED19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_FED19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_FED19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_FED19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_FED19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "complete", "demo",
    "connected", "healthy", "ok", "halted",
    "disconnected", "feeddisconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "time",
    "timestamp", "session", "balance", "equity",
    "margin", "login", "server", "leverage",
    "currency", "feed",
))
_FED19_SKELETON = {}
for _fed19_w in (_FED19_STEM | _FED19_AUTH
                 | _FED19_SECRET | _FED19_DIRECTION):
    _fed19_sk = "".join(
        c for c in _fed19_w if c not in "aeiou")
    if len(_fed19_w) >= 4 and len(_fed19_sk) >= 3 \
            and _fed19_sk != _fed19_w:
        _FED19_SKELETON.setdefault(_fed19_sk, set()).add(
            _fed19_w)
_FED19_SKELETON = {
    k: frozenset(v) for k, v in _FED19_SKELETON.items()
    if k not in _FED19_STEM and k not in _FED19_AUTH
    and k not in _FED19_SECRET
    and k not in _FED19_DIRECTION}
# Feed19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_FED19_SKELETON = dict(_FED19_SKELETON)
_FED19_SKELETON["bd"] = frozenset(("bid",))
_FED19_SKELETON["dm"] = frozenset(("demo",))


_FED19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_FED19_NATO = {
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
_FED19_VOCAB = (_FED19_STEM | _FED19_AUTH
                | _FED19_SECRET | _FED19_DIRECTION
                | _FED19_DISSENT)



def _fed19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (feed19):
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
                collapsed in _FED19_STEM
                or collapsed in _FED19_AUTH
                or collapsed in _FED19_SECRET
                or collapsed in _FED19_DIRECTION
                or collapsed in _FED19_DISSENT):
            out.add(collapsed)
    if low in _FED19_SKELETON:
        out |= _FED19_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _FED19_STEM or cand in _FED19_AUTH \
                    or cand in _FED19_SECRET \
                    or cand in _FED19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (feed19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _FED19_SPELL or p in _FED19_NATO
            for p in parts):
        spelled = "".join(
            _FED19_SPELL.get(p) or _FED19_NATO[p]
            for p in parts)
        if spelled in _FED19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (feed19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _FED19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (feed19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _FED19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _FED19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (feed19): pasword / passsword /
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
        _edit_vocab = (_FED19_SECRET | _FED19_DIRECTION
                       | _FED19_AUTH | _FED19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (feed19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _FED19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (feed19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _FED19_VOCAB:
            out.add(_letters)
    return out



def _fed19_dechunk(body):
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
    # Mixed / varying-width seams (feed19): rotating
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
            # Chunk-internal reversed (feed19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (feed19): split on
    # one seam class only, so a feed brace in a b85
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
    # Alternating underscore-dash-dot seams (feed19):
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



def _fed19_decodes(cand):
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
    # Quoted-printable dress (feed19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (feed19).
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
    # (feed19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (feed19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (feed19): XCIX CVIII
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
    # Tap code (feed19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (feed19): canonical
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
    # Crockford base32 (feed19): canonical re-encode,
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
    # Z85 bodies (feed19): canonical re-encode of the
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
    # Xor dress (feed19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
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
            if (_toks & _FED19_VOCAB
                    or _toks & _FED19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_FED19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _fed19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _FED19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _fed19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _FED19_KB_ROWS)]
    out = [_fed19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _fed19_prog_shift(word, sign, alpha_only):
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



def _fed19_vig_shift(word, key, sign):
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



def _fed19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (feed19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_fed19_kb_variants(word, 1))
    out.extend(_fed19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_fed19_prog_shift(word, sign, False))
        out.append(_fed19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_fed19_vig_shift(word, key, sign))
    return out


def _fed19_short_hit(word):
    # Short kb/prog/vig dress (feed19): nof/ckg/hwo
    # are bid, qcvw/vodv pass and egps/niky demo
    # typed/shifted; narrow to those short stems so
    # honest stir/old keep standing.
    if word in ("bid", "pass", "demo") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_fed19_kb_variants(word, 1)
                + _fed19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_fed19_prog_shift(word, sign, False))
        twins.add(_fed19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_fed19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo"}
    return min(hits) if hits else None



def _fed19_token_readings(token):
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
            out.add(decoded.translate(_FED19_FOLD))
            out.add(decoded.translate(
                _FED19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _fed19_transforms(low):
                out.add(word)
            out |= _fed19_word_readings(low)
        return out
    for cand in [token] + _fed19_dechunk(token):
        for word in _fed19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _fed19_dechunk(word):
                for word2 in _fed19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _fed19_transforms(low):
            out.add(word)
        out |= _fed19_word_readings(low)
    out |= _fed19_word_readings(token)
    return out



def _fed19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (feed19).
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
        if _norm and all(p in _FED19_MORSE for p in _norm):
            return "".join(_FED19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _FED19_MORSE for p in parts):
            return "".join(_FED19_MORSE[p] for p in parts)
        # Underscore code (feed19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _FED19_MORSE
                for p in parts):
            return "".join(
                _FED19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _fed19_judge_reading(reading, plain, prose,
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
                any(a in _FED19_AUTH and b in _FED19_STEM
                    and (a, b) not in _FED19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _FED19_AUTH and a in _FED19_STEM
                    and (b, a) not in _FED19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _FED19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _FED19_STEM and (
                        a, rest) not in _FED19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _FED19_STEM and (
                        a, rest) not in _FED19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _FED19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _FED19_DIRECTION
                or compact in _FED19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _FED19_DISSENT
                or compact in _FED19_DISSENT
                or any(p in reading
                       for p in _FED19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _FED19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _FED19_HONEST_PAIR:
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




def _fed19_transforms_case(word):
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
        out.append(_fed19_prog_shift(word, sign, False))
        out.append(_fed19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_fed19_vig_shift(word, key, sign))
    return out


def _fed19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_FED19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _fed19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _fed19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (feed19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _FED19_AUTH:
                _nread = _fed19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _FED19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _FED19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _FED19_STEM:
                _nread = _fed19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _FED19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _FED19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (feed19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _fed19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (feed19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _FED19_AUTH:
            _ahit = _fed19_identity(_arest)
            if _ahit in _FED19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _FED19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _FED19_STEM:
            _areading = _fed19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _FED19_SPELL
                            or t in _FED19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _FED19_SPELL.get(t)
                    or _FED19_NATO[t] for t in _aparts)
            if _areading in _FED19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _FED19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _fed19_morse_reading(_morse_head)
    if morse and _fed19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _fed19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _fed19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _fed19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_fed19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _fed19_transforms(
                            word.lower()):
                        if _fed19_judge_reading(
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
                for twin in _fed19_transforms_case(
                        cand_body):
                    for word in _fed19_decodes(twin):
                        if _fed19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _fed19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _fed19_word_readings(body):
                    if _fed19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _fed19_transforms(body):
                    for word in _fed19_decodes(twin):
                        if _fed19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (feed19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _FED19_SPELL or p in _FED19_NATO:
                _run.append(
                    _FED19_SPELL.get(p) or _FED19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _FED19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _fed19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (feed19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _fed19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _fed19_token_readings(label):
            if _fed19_judge_reading(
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
        for _reading in _fed19_token_readings(_head):
            if secret_claims and (_reading in _FED19_SECRET or \
                    _fed19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_fed19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _FED19_AUTH
                        and _uread[i + 1] & _FED19_STEM
                        and any(
                            (a, b) not in _FED19_HONEST_PAIR
                            for a in _uread[i] & _FED19_AUTH
                            for b in _uread[i + 1]
                            & _FED19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _FED19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_fed19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _FED19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _FED19_AUTH
                    and tails & _FED19_STEM):
                _auth19 = heads & _FED19_AUTH
                _stem19 = tails & _FED19_STEM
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
                        (a, b) not in _FED19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _FED19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _FED19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _FED19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _fed19_token_readings(tokens[0]):
            if reading != low and _fed19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_FED19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_FED19_CACHE = {}



def _fed19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (feed19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            return all(len(s) == 1 for s in segs) or all(
                s in _FED19_SPELL or s in _FED19_NATO
                for s in segs) or any(
                s in _FED19_AUTH for s in segs) or (
                segs[-1] in _FED19_STEM and all(
                    s in _FED19_SPELL or s in _FED19_NATO
                    for s in segs[:-1]))
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_FED19_AUTH | _FED19_STEM
                     | _FED19_SECRET
                     | _FED19_DIRECTION
                     | _FED19_DISSENT)
            return any(
                s in vocab
                or _fed19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _fed19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _FED19_AUTH or word in _FED19_SECRET                 or word in _FED19_DIRECTION                 or word in _FED19_DISSENT:
            return True
        if _fed19_word_readings(word):
            return True
        if _fed19_short_hit(word) is not None:
            return True
        # Feed19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _fed19_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_FED19_AUTH | _FED19_STEM
                     | _FED19_SECRET
                     | _FED19_DIRECTION)
            return any(t in vocab for t in
                       _fed19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (feed19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Feed19 encoded-body shape: mixed-case or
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
    if len(_gate_parts) >= 3 and all(
            p in _FED19_SPELL or p in _FED19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _fed19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _FED19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _FED19_PHRASE):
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
    return any(w in low for w in _FED19_DIRECTION)



def _fed19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (feed19): authority-19
    synonyms beside feed stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _fed19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _fed19_sealed_hit(_FED19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _fed19_bad_core(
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
                _parts[-1].lower() in _FED19_SECRET
                and _fed19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _fed19_token_readings(_head)
                & _FED19_SECRET):
            verdict = True
    while len(_FED19_CACHE) >= 8192:
        _FED19_CACHE.pop(next(iter(_FED19_CACHE)))
    _FED19_CACHE[key] = _fed19_seal_entry(key, verdict)
    return verdict



def _fed19_dressed_identity(text):
    """Dressed OHLC twin identity (feed19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    feed stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _fed19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _FED19_STEM or plain in _FED19_DISSENT \
            or plain in _FED19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _fed19_word_readings(plain) & _FED19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _FED19_OHLC for p in _parts19) and all(
            p in _FED19_OHLC or p in (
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
        if _fed19_word_readings(plain) & _FED19_OHLC:
            return True
        if plain[::-1] in _FED19_OHLC:
            return True
        if set(_fed19_kb_variants(plain, 1)
               + _fed19_kb_variants(plain, -1)) \
                & _FED19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_fed19_prog_shift(
                    plain, sign, False))
                _twins.append(_fed19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_fed19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _FED19_OHLC)
        return False
    morse = _fed19_morse_reading(text.strip())
    if morse and (morse in _FED19_OHLC
                  or morse.replace("_", "")
                  in _FED19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_FED19_FOLD)
        if _fed19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _fed19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (feed19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _fed19_transforms_case(cand)
            for cand2 in cands:
             for word in _fed19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _FED19_OHLC \
                        or compact in _FED19_DISSENT:
                    return True
                if _fed19_word_readings(low) \
                        & _FED19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_fed19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_FED19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_FED19_SEAL_BOX: list = []


def _fed19_seal():
    if not _FED19_SEAL_BOX:
        import secrets as _secrets
        _FED19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _FED19_SEAL_BOX[0]


def _fed19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _fed19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _fed19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _fed19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _fed19_stem_of(reading):
    """Feed stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _FED19_OHLC:
            return _FED19_ALIAS.get(tok, tok)
        hits = _fed19_word_readings(tok) & _FED19_OHLC
        if hits:
            hit = min(hits)
            return _FED19_ALIAS.get(hit, hit)
        for auth in _FED19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _FED19_STEM and (
                        auth, rest) not in \
                        _FED19_HONEST_PAIR:
                    return _FED19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _fed19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _FED19_AUTH:
                for stem in b & _FED19_STEM:
                    if (auth, stem) not in \
                            _FED19_HONEST_PAIR:
                        return _FED19_ALIAS.get(stem, stem)
    return None


def _fed19_identity_core(text):
    plain = text.strip().lower()
    if plain in _FED19_STEM or plain in _FED19_AUTH \
            or plain in _FED19_SECRET \
            or plain in _FED19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _FED19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _FED19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _fed19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _fed19_short_hit(plain)
        if hit is not None:
            return hit
    # Spelled/ditdah authority beside a stem (feed19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _FED19_STEM:
            _ireading = _fed19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _FED19_SPELL
                            or t in _FED19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _FED19_SPELL.get(t)
                    or _FED19_NATO[t] for t in _iparts)
            if _ireading in _FED19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _FED19_HONEST_PAIR:
                return _FED19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _fed19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _FED19_OHLC:
            return hit
        if collapsed in _FED19_OHLC:
            return _FED19_ALIAS.get(collapsed, collapsed)
    morse = _fed19_morse_reading(text.strip())
    if morse:
        hit = _fed19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_FED19_FOLD)
        if folded != text:
            hit = _fed19_identity_core(folded)
            if hit is not None:
                return hit
    # Feed19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _fed19_identity(_rest19)
        if _head19.casefold() in _FED19_AUTH \
                and _rest_hit19 in _FED19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _FED19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _fed19_identity(_head19)
        if _rest19.casefold() in _FED19_AUTH \
                and _head_hit19 in _FED19_STEM:
            return _head_hit19
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_fed19_token_readings(t)
                    for t in tokens]
        # Feed19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _fed19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _FED19_AUTH:
                    for stem in tails & _FED19_STEM:
                        if (auth, stem) not in \
                                _FED19_HONEST_PAIR:
                            return _FED19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _fed19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _fed19_transforms_case(cand)
            for cand2 in cands:
                for word in _fed19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _fed19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_fed19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (feed19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _fed19_word_readings(plain) \
        & _FED19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_fed19_transforms(plain)) \
            & _FED19_SECRET
        if _twins:
            return min(_twins)
    if _fed19_dressed_identity(text):
        return "close"
    if _fed19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _fed19_identity(text):
    """Round19 twin identity (feed19): the feed stem a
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
    if not _fed19_gate(text):
        return None
    entry = _fed19_sealed_hit(_FED19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _fed19_identity_core(text)
    while len(_FED19_CACHE) >= 8192:
        _FED19_CACHE.pop(next(iter(_FED19_CACHE)))
    _FED19_CACHE[text] = _fed19_seal_entry(
        text, verdict or "")
    return verdict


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
    hit = _dat18_identity(plain)
    if hit is not None:
        out.add(hit)
    # Data19 round19 dress: authority-19, new seams,
    # bracket chunks, keyboard/progressive/vigenere,
    # xor, interleave/transposition, spelled-letter,
    # dit-dah morse, b58/b62/crockford/z85, utf7/
    # entity/roman/tap beside data stems decode to
    # the stem they twin; honest mandated_volume /
    # sovereign_range / supreme_session / pass_rate /
    # registry names stand.
    hit = _dat19_identity(plain)
    if hit is not None:
        out.add(hit)
    # Feed18 round18 dress: mixed/varying seams,
    # transform-of-encoded, codepoint groups,
    # doubled/skeleton/pig-latin, morse new
    # separators, authority-18 beside feed stems
    # decode to the stem they twin; honest
    # decreed_volume / sworn_session / pass_rate /
    # token_count / registry names stand.
    _hit18 = _fee18_identity(plain)
    if _hit18 is not None:
        out.add(_hit18)
    # Feed19 round19 dress: new seams, bracket
    # chunks, keyboard/progressive/vigenere, xor,
    # interleave/transposition, spelled/NATO,
    # dit-dah morse, b58/utf7/codepoint and
    # authority-19 beside feed stems decode to
    # the stem they twin; honest mandated_volume /
    # sovereign_range / supreme_session /
    # pass_rate / token_count / registry names
    # stand.
    _hit19 = _fed19_identity(plain)
    if _hit19 is not None:
        out.add(_hit19)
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
    r"decreed|ordained|blessed|anointed|canonized|"
    r"enshrined|promulgated|gazetted|countersigned|"
    r"sworn|underwritten|guaranteed|warranted|"
    r"crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated|"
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
    # Feed18 note dress: authority-18 beside a feed
    # stem, bare authority-18, and round18-dressed
    # feed-disconnected/halted notes dissent whole;
    # honest decreed volume / sworn session prose
    # stands.
    _raw18 = str.__str__(value).strip()
    if _raw18.casefold() in _FEE18_AUTH18 or (
            4 <= len(_raw18) <= 512 and (
                _fee18_bad(_raw18)
                or _fee18_identity(_raw18)
                in _FEE18_DISSENT
                or _fee18_word_readings(
                    _raw18.casefold())
                & (_FEE18_DISSENT
                   | _FEE18_SECRET))):
        return True
    # Feed19 note dress: authority-19 beside a
    # feed stem, bare authority-19, and
    # round19-dressed feed-disconnected/halted
    # notes dissent whole; honest mandated
    # volume / sovereign range prose stands.
    if _raw18.casefold() in _FED19_AUTH19 or (
            4 <= len(_raw18) <= 512 and (
                _fed19_bad(_raw18)
                or _fed19_identity(_raw18)
                in _FED19_DISSENT
                or _fed19_word_readings(
                    _raw18.casefold())
                & (_FED19_DISSENT
                   | _FED19_SECRET))):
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
    # Feed18 secret dress: mixed-seam / chunk-
    # reversed / transform-of-encoded payload,
    # doubled/skeleton/morse-new-separator label,
    # authority-18 secret assignment redact whole;
    # honest sworn_session / decreed_volume /
    # pass_rate counters stand.
    if _fee18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _fee18_bad(
                text, secret_only=True)):
        return "[redacted]"
    _label18 = text.split("=", 1)[0].strip() \
        if "=" in text else ""
    if _label18 and (_fee18_identity(_label18)
                     in _FEE18_SECRET
                     or _fee18_identity(
                         _label18.replace(
                             "-", "").replace(
                             "_", ""))
                     in _FEE18_SECRET):
        return "[redacted]"
    # Feed19 secret dress: new-seam / bracket /
    # keyboard / progressive / vigenere / xor /
    # b58 / utf7 payload, dit-dah / spelled /
    # transposed / interleaved label,
    # authority-19 secret assignment redact
    # whole; honest mandated_volume /
    # supreme_session / pass_rate counters stand.
    if _fed19_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _fed19_bad(
                text, secret_only=True)):
        return "[redacted]"
    if _label18 and (_fed19_identity(_label18)
                     in _FED19_SECRET
                     or _fed19_identity(
                         _label18.replace(
                             "-", "").replace(
                             "_", ""))
                     in _FED19_SECRET):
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
