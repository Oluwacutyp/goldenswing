"""Shared fail-closed sanity for individual-playbook live gates.

``check_live_signal`` is the independent re-verification gate: if
the scanner regressed and minted a corrupt signal, this is where
it dies.  Round5 slice C found the individual playbooks each
re-implementing (or skipping) that check with fail-open shapes —
NaN comparisons reading as pass, ``int(1.9)``/``float("3700")``
coercion fabricating facts, presence-only fact checks, wrong-side
stops sailing through, junk signal/ctx raising instead of
refusing, and whole families inheriting the base ``(True, "")``.

One shared implementation, used by every individual playbook:
exact types only (bool/text never coerce), finite positive
prices, direction exactly +/-1, invalidation/broker stop on the
loss side, targets ahead, signal bar inside the context frame.
Playbook-specific fact checks layer on top with the same exact
readers.  Nothing here invents a band or a score floor — geometry
floors and validated bands stay with their owners.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import copy
import datetime
import hashlib
import html
import json
import math
import re
import unicodedata
from contextlib import contextmanager
from functools import lru_cache, wraps
from types import MappingProxyType, SimpleNamespace
from urllib.parse import unquote

import numpy as np

#: Exact scalar types (plain or numpy producer values).
#: Fraction/Decimal dress is refused at emission (base.py)
#: and everywhere else in the path; the live gate is not a
#: second dialect that approves what emission dropped
#: (play11a).
#: A subclass overriding __eq__/__float__ fabricates facts: an
#: EvilInt(2) read as direction +1, a broker_stop whose __eq__
#: answers True to 0 skipped the stop check entirely.
_EXACT_NUMBERS = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


#: Homoglyphs that respell a known fact key into a second,
#: ignored key ("directi\u043en" with a Cyrillic o describes the
#: opposite trade while the exact key reads clean).
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u03b1": "a",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t", "\u03bd": "v",
    "\u03ba": "k", "\u03b9": "i", "\u200b": "", "\u200c": "",
    "\u200d": "", "\ufeff": "", "\u2060": "",
    # Dotless i / palochka / Armenian n (play11a):
    # "d\u0131rection" is direction wearing a twin.
    "\u0131": "i", "\u04cf": "l", "\u0578": "n",
    "\u03c5": "u", "\u03c7": "x",
    # Next scripts (round13): Armenian/Cherokee/Canadian/
    # IPA/Cyrillic/Greek/Latin-extended lookalikes respell
    # the same key ("t\u0585ken", "directi\u13d4n",
    # "s\u0259cret") past the round11 map.
    "\u0585": "o", "\u0565": "e", "\u0561": "a",
    "\u057d": "u", "\u057f": "t", "\u0580": "r",
    "\u056d": "x", "\u0570": "h", "\u0574": "m",
    "\u057a": "p", "\u056f": "k", "\u0571": "d",
    "\u13d3": "t", "\u13d4": "o", "\u13bb": "h",
    "\u13aa": "a", "\u13ac": "e", "\u13b3": "i",
    "\u13c1": "k", "\u13de": "s", "\u13e2": "v",
    "\u146f": "t", "\u1470": "o", "\u1401": "a",
    "\u1407": "e", "\u141f": "i", "\u142f": "k",
    "\u0261": "g", "\u0259": "e", "\u0251": "a",
    "\u0254": "o", "\u025b": "e", "\u0263": "y",
    "\u0287": "t", "\u028a": "u", "\u028c": "v",
    "\u0237": "j", "\u0283": "s", "\u0292": "z",
    "\u0437": "s", "\u043b": "l", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u043a": "k", "\u0433": "r", "\u044d": "e",
    "\u03b5": "e", "\u03b2": "b", "\u03b3": "y",
    "\u03b4": "d", "\u03b7": "n", "\u03bb": "l",
    "\u03bc": "u", "\u03c0": "n", "\u03c3": "o",
    "\u03c6": "o", "\u03c8": "y", "\u03c9": "w",
    "\u017f": "s", "\u0138": "k", "\u014b": "n",
    "\u0192": "f", "\u00f0": "d", "\u00fe": "p",
    "\u00f8": "o", "\u0111": "d", "\u0142": "l",
    "\u0127": "h", "\u0167": "t", "\u00e6": "a",
    # Next scripts (round14): Lisu/Cherokee/Georgian/
    # Coptic/Cyrillic-barred/IPA lookalikes respell the
    # same key past the round13 map.
    "\ua4c4": "t", "\u13d6": "t", "\u10a0": "a",
    "\u2d00": "a", "\u2c9f": "o", "\u04e9": "o",
    "\u0454": "e", "\u0275": "o", "\u01ab": "t",
}

#: Enclosed alphanumeric supplement (round14): squared /
#: negative-circled / negative-squared letters are the
#: letter they dress as; NFKC does not fold them.
_ENCLOSED = str.maketrans({
    chr(base + i): chr(ord("a") + i)
    for base in (0x1F130, 0x1F150, 0x1F170)
    for i in range(26)})


_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s"})

#: ASCII normalize fold in one translate: leet letters map,
#: alnum stays, everything else deletes (perf20b; the
#: genexpr form is the reference in the lane audit).
_NORM_ASCII_TABLE = {
    code: (chr(code).translate(_LEET)
           if chr(code) in "013457@$"
           else chr(code) if chr(code).isalnum() else None)
    for code in range(128)}

#: Small-caps letters (census10a): "ᴛᴏᴋᴇɴ" / "ꞯᴍ" are the
#: word they dress as; NFKC does not fold them.
_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})


def _untag(text: str) -> str:
    """Invisible tag chars (U+E0020-E007E) encode ASCII
    invisibly: "to<tag k><tag e>n" reads token to a
    machine and ton to a human (round13)."""
    if "\U000e0000" not in text and not any(
            "\U000e0020" <= ch <= "\U000e007f"
            for ch in text):
        return text
    return "".join(
        chr(ord(ch) - 0xE0000)
        if "\U000e0020" <= ch <= "\U000e007e" else ch
        for ch in text)


def _decoded_text(plain: str) -> str:
    """Percent/entity/escape-decoded text (bounded rounds):
    "directi%6fn", "directi&#111;n" and r"directi\\u006fn"
    are "direction" wearing an encoding (round10)."""
    text = plain
    # Quintuple percent/entity dress (round12): bounded
    # rounds past the quadruple encoding sibling organs
    # proved, stable text breaks out immediately.
    for _ in range(8):
        nxt = unquote(html.unescape(text))
        nxt = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(r"\\x([0-9a-fA-F]{2})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        # CSS escape dress (round14): r"\74 oken" is
        # "token" (1-6 hex digits, one space eaten).
        nxt = re.sub(
            r"\\([0-9a-fA-F]{1,6}) ?",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) < 0x110000 else "",
            nxt)
        # Quoted-printable dress (round13):
        # "=74=6f=6b=65=6e=" is "token=".  Only a RUN of
        # escapes decodes: a lone =XX is an assignment
        # value starting hex ("token=abcd..."), never QP.
        nxt = re.sub(
            r"(?:=[2-7][0-9a-fA-F]){3,}",
            lambda m: "".join(
                chr(int(h, 16)) for h in re.findall(
                    r"=([0-9a-fA-F]{2})", m.group(0))), nxt)
        if nxt == text:
            break
        text = nxt
    return text


#: Encoded/forged dissent (play15c, after data15a/15c):
#: chunked (space/newline/tab/hyphen) base64/hex, NATO
#: phonetic, braille and base32hex spellings of a geometry/
#: identity/secret stem, and forged-authority twins
#: (official/verified/canonical/true/... + stem, composed
#: with the encodings), beside the honest key are the same
#: second voice.  Only a decoding landing exactly on a
#: stem dissents, so honest fields, near-miss encodings
#: and the 139 registry names never decode into a twin
#: they are not; official_volume / true_range /
#: canonical_form / verified_session stay honest extras.
#: Vocab is immutable and captured by reference in the
#: decoder defaults: a container/collector callback
#: rebinding it mid-scan must not widen the judge.
_NATO15 = MappingProxyType({
    "alpha": "a", "bravo": "b", "charlie": "c", "delta": "d",
    "echo": "e", "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n", "oscar": "o",
    "papa": "p", "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y", "zulu": "z"})
_BRAILLE15 = MappingProxyType(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")))
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic",
    # Round16 synonyms: an approved/validated/attested/
    # accredited/confirmed/vetted/proven/authorised/
    # endorsed/sanctioned/legitimate/officially stem
    # claims the same forged authority.  Only over a
    # dissent stem: approved_volume / confirmed_volume /
    # accredited_investor / provenance stay honest.
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially",
    # Round17 synonyms (see base): only over a dissent
    # stem; sealed_volume et al. stay honest.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    # Round18 synonyms: decreed/ordained/blessed/
    # anointed/canonized/enshrined/promulgated/
    # gazetted/countersigned/sworn/underwritten/
    # guaranteed/warranted/crowned/enthroned/
    # initialled/pledged/bonded beside a stem claims
    # the same forged authority; beside volume/
    # session/range/agent it stays honest.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated",
    "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted",
    "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    # Round19 synonyms: mandated/commissioned/
    # inaugurated/proclaimed/chartered/credentialed/
    # legitimized/legitimised/conclusive/irrevocable/
    # binding/sovereign/supreme/imperial/consecrated/
    # sanctified/empowered/designated/appointed/
    # declared/hallowed/exalted/entrusted/delegated
    # beside a stem claims the same forged
    # authority; beside volume/session/range/agent
    # it stays honest.
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_STEMS15 = frozenset((
    "direction", "entry", "stop", "invalidation", "target",
    "targets", "score", "index", "zone", "side", "action",
    "ordertype", "orderkind", "tradeaction", "buyorsell",
    "longshort", "buysell", "stoploss", "takeprofit",
    "entryprice", "entryref", "stopprice", "targetprice",
    "signalindex", "entryzone", "payload", "data",
    "context", "meta", "geometry", "execution", "setup",
    "signal", "trade", "order", "facts", "details",
    "orderpayload", "tradepayload", "signalpayload",
    "dispatch", "brokerorder", "mt5order", "routing",
    "params", "attributes", "properties", "record",
    "body", "content", "info", "symbol", "instrument",
    "ticker", "asset", "pair", "currency", "units",
    "unit", "timezone", "timeframe", "tf", "interval",
    "period", "open", "high", "low", "close", "opening",
    "closing", "highest", "lowest", "bid", "ask",
    "token", "secret", "password", "passphrase",
    "passcode", "passwd", "pwd", "pass", "credential",
    "credentials", "apikey", "sessionid", "authorization",
    "cookie", "bearer", "otp", "pin", "jwt", "seed",
    "mnemonic", "recovery", "cvv", "iban", "privatekey",
    "accesstoken", "authtoken", "sessiontoken",
    "long", "short", "buy", "sell"))
_AUTHORITY_STEMS15 = frozenset(
    s for s in _STEMS15 if s not in (
        "long", "short", "buy", "sell", "data", "meta",
        "info", "body", "content", "record", "details"))
_CHUNK_SEPS15 = " \t\r\n-"
# Round16 dress (reader16/data16 births, after the shared
# feed/_dissent helpers; copied small, layering: this
# module cannot import the feed package without dragging
# its poll/oanda surface into every playbook gate):
# base85/ascii85 (framed <~ ~> too), uu, morse (space/
# slash/pipe/unicode separators), punycode (xn--stem-,
# homoglyph skeleton, xn--stem-ova), rot13/reversed/
# atbash/caesar (all shifts; alpha length >= 4, so short
# pf/tf/pin dress stays honest), and authority claims
# themselves transformed/encoded/spelled beside a stem.
# Canonical re-encode only: honest names (xn--mnchen-3ya,
# pass_rate) never decode into a twin they are not.
_MORSE15 = MappingProxyType({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_MORSE_RUN_RE15 = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,_\t¦｜]+[.\-−–—·•]+)+")
_MORSE_TRANS15 = str.maketrans("−–—·•", "---..")
_ATBASH15 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_CAESAR_TABLES15 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((i + shift) % 26 + base)
                for base in (97, 65) for i in range(26)))
    for shift in range(1, 26))


def _printable_word15(raw):
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    if len(text) < 2 or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_ -]*", text):
        return None
    return text


def _uu_readings15(text):
    out = set()
    candidates = [text.strip()]
    candidates += [seg for seg in re.split(r"[\s_]+", text)
                   if seg]
    for cand in candidates:
        cand = cand.strip(_CHUNK_SEPS15)
        if not 4 <= len(cand) <= 128 \
                or not 34 <= ord(cand[0]) <= 64:
            continue
        try:
            raw = binascii.a2b_uu(cand)
        except Exception:  # noqa: BLE001,S112 - not uu
            continue
        if raw and len(raw) <= 45 and binascii.b2a_uu(raw).decode().strip() \
                == cand:
            word = _printable_word15(raw)
            if word:
                out.add(word)
    return out


def _b85_readings15(text):
    out = set()
    candidates = [text.strip()]
    candidates += [seg for seg in re.split(r"[\s_]+", text)
                   if seg]
    for cand in candidates:
        cand = cand.strip(_CHUNK_SEPS15)
        framed = cand.startswith("<~") \
            and cand.endswith("~>") and len(cand) > 4
        if framed:
            bodies = [(cand[2:-2], (base64.a85decode,
                                     base64.a85encode))]
        else:
            bodies = [(cand, pair) for pair in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode))]
        for body, (decoder, encoder) in bodies:
            if not 3 <= len(body) <= 128 \
                    or " " in body:
                continue
            # Canonical 85 bodies are multiple-of-5
            # (a85 'z' aside) and a stem encoding always
            # carries digit/punct/upper dress; attempting
            # both decoders on every prose token was a
            # registry-import perf blowup (play16 merge).
            if len(body) % 5 == 1 and "z" not in body:
                continue
            if body.isalpha() and body.islower():
                continue
            try:
                raw = decoder(body.encode())
            except Exception:  # noqa: BLE001,S112 - not 85
                continue
            if encoder(raw).decode() == body:
                word = _printable_word15(raw)
                if word:
                    out.add(word)
    return out


def _puny_readings15(text, _conf=_CONFUSABLES):
    out = set()
    if "xn--" not in text.casefold():
        return out
    for label in re.findall(r"(?i)xn--[a-z0-9_-]+", text):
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
        folded = unicodedata.normalize(
            "NFKD", decoded.casefold())
        folded = "".join(
            c for c in folded
            if not unicodedata.combining(c))
        out.add("".join(_conf.get(c, c) for c in folded
                        if ord(c) < 128 or c in _conf))
        out.add("".join(c for c in decoded if ord(c) < 128))
    return {w for w in out if w}


def _morse_runs15(text, _morse=_MORSE15):
    """(reading, start, end) per morse run, any
    separator dress (space/slash/pipe/unicode)."""
    runs = []
    if not any(c in text for c in ".-−–—·•"):
        return runs
    for match in _MORSE_RUN_RE15.finditer(text):
        tokens = [tok.translate(_MORSE_TRANS15)
                  for tok in re.split(
                      r"[\s/|;:,_\t¦｜]+", match.group(0))
                  if tok]
        if len(tokens) >= 2 and all(
                tok in _morse for tok in tokens):
            runs.append(("".join(_morse[tok]
                                  for tok in tokens),
                         match.start(), match.end()))
    return runs


def _nato_runs15(text, _nato=_NATO15):
    runs = []
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[A-Za-z]+", text)]
    run = []
    for tok, start, end in tokens + [("", len(text),
                                      len(text))]:
        if tok.casefold() in _nato:
            run.append((_nato[tok.casefold()], start, end))
            continue
        if len(run) >= 3:
            runs.append(("".join(c for c, _, _ in run),
                         run[0][1], run[-1][2]))
        run = []
    return runs


def _authority_spellings15(_authority=_AUTHORITY15,
                           _nato=_NATO15,
                           _braille=_BRAILLE15,
                           _morse=_MORSE15):
    """Every dress one authority claim can wear, mapped
    back to the claim (round16): transformed (rot13/
    reversed/atbash/caesar), encoded (base64/base32/
    base85/ascii85/uu/hex/punycode) or spelled (morse/
    NATO/braille) authority beside a stem claims it."""
    morse_word = {letter: code
                  for code, letter in _morse.items()}
    nato_word = {}
    for word, letter in _nato.items():
        nato_word.setdefault(letter, word)
    braille_word = {letter: cell
                    for cell, letter in _braille.items()}
    spellings = {}
    for word in _authority:
        forms = {word, word[::-1],
                 codecs.encode(word, "rot_13"),
                 word.translate(_ATBASH15),
                 base64.b64encode(word.encode()).decode(),
                 base64.b64encode(
                     word.encode()).decode().rstrip("="),
                 base64.b32encode(word.encode()).decode(),
                 base64.b32encode(
                     word.encode()).decode().rstrip("="),
                 base64.b85encode(word.encode()).decode(),
                 base64.a85encode(word.encode()).decode(),
                 "<~" + base64.a85encode(
                     word.encode()).decode() + "~>",
                 binascii.b2a_uu(
                     word.encode()).decode().strip(),
                 word.encode().hex(),
                 f"xn--{word}-",
                 (word + "ü").encode("idna").decode(),
                 " ".join(morse_word[c] for c in word),
                 "/".join(morse_word[c] for c in word),
                 "|".join(morse_word[c] for c in word),
                 " ".join(nato_word[c] for c in word),
                 "".join(braille_word[c] for c in word)}
        shifts = range(1, 26) if len(word) >= 6 else (13,)
        forms |= {word.translate(_CAESAR_TABLES15[n - 1])
                  for n in shifts}
        for form in forms:
            spellings.setdefault(form.casefold(), word)
    return MappingProxyType(spellings)


_AUTHORITY_SPELLINGS15 = _authority_spellings15()



# Perf16 judge latency: fact keys repeat every close and
# the readings/dissent judges are pure functions of the
# exact text over immutable captured vocab, yet re-ran
# the full decode/transform sweep per key per earner
# (dominant m1close cost).  Sealed bounded LRU memo:
# plain planted entries recompute, copy-out readings.
_JUDGE_CACHE16: dict = {}


def _judge_get16(key):
    entry = _JUDGE_CACHE16.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[0]) is bytes:
        val = entry[1]
        body = repr(sorted(val)).encode() \
            if type(val) is frozenset else repr(val).encode()
        if entry[0] == hashlib.blake2b(
                repr(key).encode() + body,
                digest_size=16).digest():
            _JUDGE_CACHE16[key] = _JUDGE_CACHE16.pop(key)
            return val
    if key in _JUDGE_CACHE16:
        _JUDGE_CACHE16.pop(key, None)
    return None


def _judge_put16(key, val):
    while len(_JUDGE_CACHE16) >= 8192:
        _JUDGE_CACHE16.pop(next(iter(_JUDGE_CACHE16)))
    body = repr(sorted(val)).encode() \
        if type(val) is frozenset else repr(val).encode()
    _JUDGE_CACHE16[key] = (hashlib.blake2b(
        repr(key).encode() + body,
        digest_size=16).digest(), val)


def _dechunk16(body):
    """Seam-position joins (perf16 comma/space; round17
    semi/pipe/mixed seams and strip-one-sep irregular
    widths): a85/uu alphabets carry intrinsic comma/
    semi/pipe/space chars, so removing exactly the seam
    positions reconstructs the blob where a split-join
    corrupts it.  Strip-one-sep only for encoded-looking
    bodies, so honest comma prose spawns no candidate."""
    if type(body) is not str or not 5 <= len(body) <= 256:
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
    # Mixed seams: regular positions, separator varies.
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
    # Strip-one-sep: irregular chunk widths.
    if len(body) >= 7:
        for sep in ",;|":
            if sep not in body:
                continue
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or not c.isalpha()
                            for c in joined):
                out.append(joined)
    return tuple(out)


def _inner16(text, _mod=base64):
    """Case-preserved canonical decodings (perf16 double
    dress: readings lower-case, so the inner blob must be
    recovered before folding or b64 case is lost)."""
    out = []
    cands = [text.strip()] + list(_dechunk16(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 256:
            continue
        for decoder, encoder in (
                (_mod.b85decode, _mod.b85encode),
                (_mod.a85decode, _mod.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - not 85
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = binascii.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and binascii.b2a_uu(raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_mod.b64decode, _mod.b64encode, body, 4),
                (_mod.b32decode, _mod.b32encode,
                 body.upper(), 8),
                (_mod.b32hexdecode, _mod.b32hexencode,
                 body.upper(), 8)):
            if len(form) < 4:
                continue
            try:
                raw = decoder(form + "=" * (-len(form) % pad))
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


def _readings15(text, _nato=_NATO15, _braille=_BRAILLE15,
                _depth=0):
    """Plain readings of one dressed text: braille, NATO
    (separated or concatenated), chunk-joined hex/
    base64/base32/base32hex, base85/ascii85, uu, morse,
    punycode and rot13/reversed/atbash/caesar dress,
    canonical re-encode only."""
    out = set()
    if not text or len(text) > 256:
        return out
    if _depth == 0 and type(text) is str:
        _hit = _judge_get16(("r", text))
        if _hit is not None:
            return set(_hit)
    if any(c in _braille for c in text):
        letters, ok = [], True
        for c in text:
            if c in _braille:
                letters.append(_braille[c])
            elif c == "⠠" or c in _CHUNK_SEPS15 or c == "_":
                continue
            elif c.isascii() and c.isalpha():
                letters.append(c.lower())
            else:
                ok = False
                break
        if ok and letters:
            out.add("".join(letters))
    tokens = [t for t in re.split(r"[^A-Za-z]+", text) if t]
    if len(tokens) >= 2 and all(
            t.casefold() in _nato for t in tokens):
        out.add("".join(_nato[t.casefold()] for t in tokens))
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
        if states.get(len(low)):
            out.add(states[len(low)])
    for joined in {
            "".join(c for c in text.strip()
                    if c not in _CHUNK_SEPS15),
            "".join(c for c in text.strip()
                    if c not in _CHUNK_SEPS15 and c != "_")}:
        if not joined or len(joined) > 128:
            continue
        if len(joined) >= 4 and len(joined) % 2 == 0 and \
                any(c.isdigit() for c in joined) and \
                re.fullmatch(r"[0-9a-fA-F]+", joined):
            try:
                out.add(bytes.fromhex(joined).decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        body = joined.rstrip("=")
        for decoder, encoder, cand in (
                (base64.b64decode, base64.b64encode, body),
                (base64.urlsafe_b64decode,
                 base64.urlsafe_b64encode, body),
                (base64.b32decode, base64.b32encode,
                 body.upper()),
                (base64.b32hexdecode, base64.b32hexencode,
                 body.upper())):
            if len(cand) < 3:
                continue
            if "b64" in decoder.__name__ \
                    and body.isalpha() and body.islower():
                # Canonical b64 of a printable stem
                # always carries upper/digit/pad dress;
                # a plain lowercase word is prose
                # (play16 merge perf).  b32 lowercase
                # form still judged below.
                continue
            pad = 4 if "b64" in decoder.__name__ else 8
            try:
                raw = decoder(cand + "=" * (-len(cand) % pad))
            except Exception:  # noqa: BLE001,S112 - not encoded
                continue
            if encoder(raw).decode().rstrip("=") == cand:
                try:
                    out.add(raw.decode("ascii"))
                except UnicodeDecodeError:
                    pass
    # Round16 dress: uu / base85 / ascii85 / punycode /
    # morse-run readings anywhere in the key.
    out |= _uu_readings15(text)
    out |= _b85_readings15(text)
    out |= _puny_readings15(text)
    out |= {reading for reading, _, _
            in _morse_runs15(text)}
    # Transformed dress: rot13/reversed/atbash/caesar of
    # the alpha squash.  Length >= 4 only — a short stem
    # (pf/tf/pin) in caesar dress is an honest short name,
    # never a twin; a long stem in any shift is itself.
    squash = re.sub(r"[^A-Za-z]", "", text)
    if 4 <= len(squash) <= 40 and re.fullmatch(
            r"[A-Za-z][A-Za-z _\-]*", text.strip()):
        low_squash = squash.casefold()
        out.add(low_squash[::-1])
        out.add(low_squash.translate(_ATBASH15))
        out |= {low_squash.translate(table)
                for table in _CAESAR_TABLES15}
    # Perf16: comma/space seam dechunk + double dress.
    if _depth < 2:
        for cand in _dechunk16(text.strip()):
            out |= _readings15(cand, _depth=_depth + 1)
        for inner in _inner16(text):
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_ -]*", inner):
                out.add(inner.lower())
            if any(not c.islower() for c in inner):
                out |= _readings15(inner, _depth=_depth + 1)
    if _depth == 0 and type(text) is str:
        _judge_put16(("r", text), frozenset(out))
    return out


# Perf18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# perf stems (direction/side/entry/frame/cache/prep/
# bar/tick/quote/bid/ask/balance/equity/leverage/
# login/halted/offline/close/open/live/demo/
# connected/healthy/ok/confirmed/filled/fresh/
# signal/level/zone/trend/verdict/owner/mirror/
# identity/status/clearance/qualified/eligible) and
# charts/config/journal/geometry stems,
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
_PER18_AUTH = frozenset((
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
_PER18_STEM = frozenset((
    "side", "frame", "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask", "balance", "equity",
    "leverage", "login", "offline", "complete",
    "tradeable", "tradable",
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
_PER18_DISSENT = frozenset((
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
    "framenotsound",
    "cachenotsound", "zonenotfresh", "directionisvoid",
    "donotcache", "cacheisdead", "frameisdead"))
_PER18_PHRASE = (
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
    "cache is dead", "frame is dead")
_PER18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PER18_HONEST_PAIR = frozenset((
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
    ("accepted", "session"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_PER18_HONEST_PAIR = _PER18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_PER18_HONEST_PAIR = _PER18_HONEST_PAIR | frozenset(
    (a, s) for a in _PER18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PER18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_PER18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _per18_dechunk(body):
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


def _per18_decodes(cand):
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


def _per18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _per18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _per18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_PER18_FOLD))
            out.add(decoded.translate(
                _PER18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _per18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _per18_dechunk(token):
        for word in _per18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _per18_dechunk(word):
                for word2 in _per18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _per18_transforms(low):
            out.add(word)
    return out


def _per18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PER18_MORSE for p in parts):
            return "".join(_PER18_MORSE[p] for p in parts)
    return ""


def _per18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PER18_AUTH and b in _PER18_STEM
                    and (a, b) not in _PER18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PER18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PER18_STEM and (
                        a, rest) not in _PER18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _PER18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _PER18_DISSENT
                or compact in _PER18_DISSENT
                or any(p in reading
                       for p in _PER18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PER18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PER18_HONEST_PAIR:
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



def _per18_transforms_case(word):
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

def _per18_bad_core(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _per18_judge_reading(
            low, True, prose, secret_only)
    if _per18_extra_bad(text, prose, secret_only):
        return True
    if _per18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _per18_morse_reading(_morse_head)
    if morse and _per18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _per18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _per18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _per18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_per18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _per18_transforms(
                            word.lower()):
                        if _per18_judge_reading(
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
                for twin in _per18_transforms_case(
                        cand_body):
                    for word in _per18_decodes(twin):
                        if _per18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _per18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _per18_transforms(body):
                    for word in _per18_decodes(twin):
                        if _per18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _per18_token_readings(label):
            if _per18_judge_reading(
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
                or len(_head) > 64:
            continue
        for _reading in _per18_token_readings(_head):
            if _reading in _PER18_SECRET or \
                    _per18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_per18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PER18_AUTH
                        and _uread[i + 1] & _PER18_STEM
                        and any(
                            (a, b) not in _PER18_HONEST_PAIR
                            for a in _uread[i] & _PER18_AUTH
                            for b in _uread[i + 1]
                            & _PER18_STEM)):
                    return True
                if not prose and _uread[i] & _PER18_SECRET \
                        and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_per18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PER18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PER18_AUTH
                    and tails & _PER18_STEM):
                _auth18 = heads & _PER18_AUTH
                _stem18 = tails & _PER18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth18
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem18
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PER18_HONEST_PAIR
                        for a in _auth18 for b in _stem18):
                    return True
            if not secret_only and any(
                    h + t in _PER18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _PER18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PER18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _per18_token_readings(tokens[0]):
            if reading != low and _per18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _per18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_PER18_SKEL = {}
for _w in (_PER18_AUTH | _PER18_STEM | _PER18_DISSENT
           | _PER18_SECRET):
    _sk = _per18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _PER18_SKEL and _PER18_SKEL[_sk] != _w:
            _PER18_SKEL[_sk] = ""
        else:
            _PER18_SKEL[_sk] = _w
_PER18_SKEL = {k: v for k, v in _PER18_SKEL.items() if v}
_PER18_VOCAB = (_PER18_AUTH | _PER18_STEM
                | _PER18_DISSENT | _PER18_SECRET)


def _per18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _PER18_VOCAB or not word.isalpha():
        return ""
    hit = _PER18_SKEL.get(word, "")
    if hit and len(word) >= 3:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _PER18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _PER18_VOCAB:
            return cand
    return ""


def _per18_codepoint_readings(text):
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


def _per18_morse18_reading(text):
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
        if all(p in _PER18_MORSE for p in norm):
            return "".join(_PER18_MORSE[p] for p in norm)
    return ""


def _per18_chunkrev_bodies(text):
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
            for joined in _per18_dechunk(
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


def _per18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _per18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _per18_codepoint_readings(token):
        out.add(word)
    morse = _per18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _per18_chunkrev_bodies(token):
        for word in _per18_decodes(body):
            out.add(word.lower())
            for word2 in _per18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _per18_dechunk(token):
        for word in _per18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _per18_transforms_case(cand):
                for word in _per18_decodes(twin):
                    out.add(word.lower())
    return out


def _per18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_per18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _PER18_DISSENT | _PER18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _per18_judge_reading(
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
                        _PER18_DISSENT | _PER18_SECRET)
                    else "note" for w in collapsed]
            if _per18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _per18_codepoint_readings(text):
        if _per18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_per18_codepoint_readings(head))
            heads.add(_per18_morse18_reading(head))
            heads |= _per18_token_extra(head.strip())
            heads |= _per18_token_readings(head.strip())
            if heads & _PER18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _per18_morse18_reading(text)
    if morse and _per18_judge_reading(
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
                    _per18_codepoint_readings(head.strip())
                    or _per18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _PER18_AUTH                         and tail.lower() not in _PER18_STEM:
                    _heads = _per18_token_readings(
                        head.strip())
                    _tails = _per18_token_readings(
                        tail.strip())
                    if any(
                            a in _PER18_AUTH
                            and b in _PER18_STEM
                            and (a, b) not in
                            _PER18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _per18_token_extra(head.strip())
            heads |= set(_per18_codepoint_readings(head))
            tails = _per18_token_extra(tail.strip())
            tails |= set(_per18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _PER18_AUTH and b in _PER18_STEM
                   and (a, b) not in _PER18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _PER18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _per18_chunkrev_bodies(text):
        for word in _per18_decodes(body):
            if _per18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _per18_decodes(word):
                if _per18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _per18_transforms_case(body):
                for word in _per18_decodes(twin):
                    if _per18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


_PER18_AUTH18 = ("decreed", "ordained", "blessed",
                 "anointed", "canonized", "enshrined",
                 "promulgated", "gazetted",
                 "countersigned", "sworn",
                 "underwritten", "guaranteed",
                 "warranted", "crowned", "enthroned",
                 "initialled", "pledged", "bonded")
_PER18_CACHE = {}


def _per18_gate(text):
    low = text.lower()
    import re as _re
    stripped = text.strip()
    if any(a in low for a in _PER18_AUTH18):
        return True
    if stripped == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            return any(
                s in _PER18_VOCAB
                or _per18_word_variant(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in _PER18_VOCAB
                    for x in _per18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            return any(
                s in _PER18_VOCAB
                or _per18_word_variant(s)
                or (len(s) >= 4 and any(
                    x in _PER18_VOCAB
                    for x in _per18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PER18_AUTH or word in _PER18_SECRET \
                or word in _PER18_DISSENT:
            return True
        if _per18_word_variant(word):
            return True
        if len(word) >= 4:
            return any(
                t in _PER18_VOCAB
                for t in _per18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body: a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    if len(stripped) >= 6 and stripped.isalnum() and \
            sum(c.isupper() for c in stripped) >= 3 and \
            sum(c.islower() for c in stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _per18_word_variant(low.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PER18_AUTH18):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PER18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return bool(_re.fullmatch(
        r"[a-z](?: [a-z]){2,}", low.strip()))


def _per18_bad(text, prose=False, secret_only=False):
    """Round18 dress judge (perf18): mixed ~*# seams,
    varying width, chunk-reversed bodies, transform-of-
    encoded, qp/hexpair/0x/codepoint, doubled/skeleton/
    pig-latin/letter-spaced dress, morse new separators,
    authority-18 synonyms beside perf stems.
    Marker-gated and sealed-memoised for the hot path;
    honest telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _per18_gate(text):
        return False
    key = (text, prose, secret_only)
    entry = _PER18_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _PER18_CACHE[key] = _PER18_CACHE.pop(key)
        return entry[0]
    verdict = _per18_bad_core(text, prose, secret_only)
    if secret_only and not verdict:
        # Authority-dressed secret assignment
        # (decreed_pass=..., <dressed decreed>_pass=...)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = (text.strip().rsplit("=", 1)[0]
                 if "=" in text
                 else text.strip().split(":", 1)[0])
        _parts = [t for t in _head.split("_") if t]
        if len(_parts) >= 2 and _parts[-1].lower()                 in _PER18_SECRET and (
                _per18_bad_core(_head)
                or any(
                    (_per18_token_readings(t)
                     | _per18_token_extra(t)
                     | {_per18_word_variant(t.lower())})
                    & _PER18_AUTH
                    for t in _parts[:-1])):
            verdict = True
    while len(_PER18_CACHE) >= 8192:
        _PER18_CACHE.pop(next(iter(_PER18_CACHE)))
    _PER18_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict


def _per18_dressed_identity(text):
    """Dressed stem/dissent identity (perf18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a stem or dissent phrase is that identity in
    dress, even with no authority word beside it.  A
    plain exact name (direction, registry names,
    timestamps) reads as itself."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _per18_bad(text):
        return True
    plain = text.strip().lower()
    if plain in _PER18_STEM or plain in _PER18_DISSENT:
        return False
    # Word-variant / letter-spaced stem alone
    # (doubled/skeleton/pig-latin d_i_r_e_c_t_i_o_n).
    _variant = _per18_word_variant(plain)
    if _variant in _PER18_STEM             or _variant in _PER18_DISSENT:
        return True
    import re as _re
    if _re.fullmatch(r"[a-z](?:[_\-.][a-z])+", plain):
        _joined = _re.sub(r"[^a-z]", "", plain)
        if _joined in _PER18_STEM                 or _joined in _PER18_DISSENT:
            return True
    # Transform-of-encoded / codepoint / chunk-reversed
    # stem alone: token readings land on the stem even
    # though the plain judge needs an authority twin.
    _extra = _per18_token_extra(text.strip())
    if _extra & _PER18_STEM or _extra & _PER18_DISSENT:
        return True
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        return False
    if _re.fullmatch(r"[a-z][a-z0-9_]*", plain) \
            and "_" in plain:
        return False
    morse = _per18_morse_reading(text.strip())
    if morse and (morse in _PER18_STEM
                  or morse.replace("_", "")
                  in _PER18_DISSENT):
        return True
    morse18 = _per18_morse18_reading(text.strip())
    if morse18 and (morse18 in _PER18_STEM
                    or morse18.replace("_", "")
                    in _PER18_DISSENT):
        return True
    frontier = [text.strip()] + _per18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            for word in _per18_decodes(cand):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PER18_STEM \
                        or compact in _PER18_DISSENT:
                    return True
                if _per18_bad_core(
                        word, prose=True,
                        secret_only=True):
                    return True
                nxt.append(word)
                nxt.extend(_per18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Perf17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside perf stems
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
_PER17_AUTH = frozenset((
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
_PER17_STEM = frozenset((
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
_PER17_DISSENT = frozenset((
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
    "stalesignal", "chartisdead", "donotchart"))
_PER17_PHRASE = (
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
    "cache is dead", "frame is dead")
_PER17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PER17_HONEST_PAIR = frozenset((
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
    (a, s) for a in _PER17_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PER17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PER17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _per17_dechunk(body):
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



def _per17_decodes(cand):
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



def _per17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _per17_token_readings(token):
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
            out.add(decoded.translate(_PER17_FOLD))
            out.add(decoded.translate(
                _PER17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _per17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _per17_dechunk(token):
        for word in _per17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _per17_dechunk(word):
                for word2 in _per17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _per17_transforms(low):
            out.add(word)
    return out



def _per17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PER17_MORSE for p in parts):
            return "".join(_PER17_MORSE[p] for p in parts)
    return ""



def _per17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PER17_AUTH and b in _PER17_STEM
                    and (a, b) not in _PER17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PER17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PER17_STEM and (
                        a, rest) not in _PER17_HONEST_PAIR:
                    return True
        # Negated dissent stands (perf16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _PER17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _PER17_DISSENT
                or compact in _PER17_DISSENT
                or any(p in reading
                       for p in _PER17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PER17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PER17_HONEST_PAIR:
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




def _per17_transforms_case(word):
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


def _per17_bad_core(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _per17_judge_reading(
            low, True, prose, secret_only)
    if _per17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _per17_morse_reading(_morse_head)
    if morse and _per17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _per17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _per17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _per17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_per17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _per17_transforms(
                            word.lower()):
                        if _per17_judge_reading(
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
                for twin in _per17_transforms_case(
                        cand_body):
                    for word in _per17_decodes(twin):
                        if _per17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _per17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _per17_transforms(body):
                    for word in _per17_decodes(twin):
                        if _per17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _per17_token_readings(label):
            if _per17_judge_reading(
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
                or len(_head) > 64:
            continue
        for _reading in _per17_token_readings(_head):
            if _reading in _PER17_SECRET or \
                    _per17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_per17_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PER17_AUTH
                        and _uread[i + 1] & _PER17_STEM
                        and any(
                            (a, b) not in _PER17_HONEST_PAIR
                            for a in _uread[i] & _PER17_AUTH
                            for b in _uread[i + 1]
                            & _PER17_STEM)):
                    return True
                if not prose and _uread[i] & _PER17_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_per17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PER17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PER17_AUTH
                    and tails & _PER17_STEM):
                _auth17 = heads & _PER17_AUTH
                _stem17 = tails & _PER17_STEM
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
                        (a, b) not in _PER17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _PER17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _PER17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PER17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _per17_token_readings(tokens[0]):
            if reading != low and _per17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False



_PER17_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped")
_PER17_CACHE = {}
_PER17_SEAL_BOX: list = []



def _per17_gate(text):
    low = text.lower()
    if any(c in text for c in ";|\u00a6\uff5c"):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PER17_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PER17_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    return bool(_re.search(
        r"[.\-]{2,}(?:[\s/_|;\u00a6\uff5c][.\-]+){2,}",
        text))



def _per17_bad(text, prose=False, secret_only=False):
    """Round17 dress judge (perf17): mixed seams, morse
    bars, authority synonyms beside perf stems.
    Marker-gated and sealed-memoised for the hot path;
    honest telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _per17_gate(text):
        return False
    key = (text, prose, secret_only)
    # Sealed memo (play18): a computed-hash plant or a
    # copied-under-other-key entry recomputes; the seal
    # is a per-process secret, never hash(key).
    import hashlib as _hashlib
    if not _PER17_SEAL_BOX:
        import secrets as _secrets
        _PER17_SEAL_BOX.append(_secrets.token_bytes(32))
    _seal = _PER17_SEAL_BOX[0]
    entry = _PER17_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _seal + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        _PER17_CACHE[key] = _PER17_CACHE.pop(key)
        return entry[0]
    if key in _PER17_CACHE:
        _PER17_CACHE.pop(key, None)
    verdict = _per17_bad_core(text, prose, secret_only)
    while len(_PER17_CACHE) >= 8192:
        _PER17_CACHE.pop(next(iter(_PER17_CACHE)))
    _PER17_CACHE[key] = (verdict, _hashlib.blake2b(
        _seal + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())
    return verdict



def _per17_dressed_identity(text):
    """Dressed stem/dissent identity (perf17): a mixed-
    seam / morse-bar / double-codec spelling of a stem
    or dissent phrase is that identity in dress, even
    with no authority word beside it.  A plain exact
    name (direction, registry names, timestamps) reads
    as itself."""
    if type(text) is not str or not text             or len(text) > 512:
        return False
    if _per17_bad(text):
        return True
    plain = text.strip().lower()
    if plain in _PER17_STEM or plain in _PER17_DISSENT:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain)             and not any(c.isdigit() for c in plain):
        return False
    if _re.fullmatch(r"[a-z][a-z0-9_]*", plain)             and "_" in plain:
        return False
    morse = _per17_morse_reading(text.strip())
    if morse and (morse in _PER17_STEM
                  or morse.replace("_", "")
                  in _PER17_DISSENT):
        return True
    frontier = [text.strip()] + _per17_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            for word in _per17_decodes(cand):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PER17_STEM                         or compact in _PER17_DISSENT:
                    return True
                if _per17_bad_core(
                        word, prose=True,
                        secret_only=True):
                    return True
                nxt.append(word)
                nxt.extend(_per17_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Playbooks18 round18 dress: mixed and varying-width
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
# bonded beside the round17 set) beside playbook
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
_PLA18_AUTH = frozenset((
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
_PLA18_STEM = frozenset((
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
))
_PLA18_DISSENT = frozenset((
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
))
_PLA18_PHRASE = (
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
)
_PLA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PLA18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _PLA18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PLA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PLA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_PLA18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_PLA18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_PLA18_SKELETON = {}
for _pla18_w in (_PLA18_STEM | _PLA18_AUTH
                 | _PLA18_SECRET | _PLA18_DIRECTION):
    _pla18_sk = "".join(
        c for c in _pla18_w if c not in "aeiou")
    if len(_pla18_w) >= 4 and len(_pla18_sk) >= 3 \
            and _pla18_sk != _pla18_w:
        _PLA18_SKELETON.setdefault(_pla18_sk, set()).add(
            _pla18_w)
_PLA18_SKELETON = {
    k: frozenset(v) for k, v in _PLA18_SKELETON.items()
    if k not in _PLA18_STEM and k not in _PLA18_AUTH
    and k not in _PLA18_SECRET
    and k not in _PLA18_DIRECTION}



def _pla18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (play18):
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
                collapsed in _PLA18_STEM
                or collapsed in _PLA18_AUTH
                or collapsed in _PLA18_SECRET
                or collapsed in _PLA18_DIRECTION
                or collapsed in _PLA18_DISSENT):
            out.add(collapsed)
    if low in _PLA18_SKELETON:
        out |= _PLA18_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_PLA18_STEM | _PLA18_AUTH
                             | _PLA18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _PLA18_STEM or cand in _PLA18_AUTH \
                    or cand in _PLA18_SECRET \
                    or cand in _PLA18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (play18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_PLA18_STEM | _PLA18_AUTH
                     | _PLA18_SECRET | _PLA18_DIRECTION):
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
                _PLA18_STEM | _PLA18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _pla18_dechunk(body):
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
    # Mixed / varying-width seams (play18): rotating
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
            # Piece-reversed order (play18): intrinsic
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
            # Piece-reversed order (play18): intrinsic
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
    # Varying-width seam positions (play18): chunk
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
    # Chunk-reversed positional order (play18): seam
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



def _pla18_decodes(cand):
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
    # Quoted-printable dress (play18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (play18).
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
    # (play18): 99 108 111 115 101 is close.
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



def _pla18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _pla18_token_readings(token):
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
            out.add(decoded.translate(_PLA18_FOLD))
            out.add(decoded.translate(
                _PLA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _pla18_transforms(low):
                out.add(word)
            out |= _pla18_word_readings(low)
        return out
    for cand in [token] + _pla18_dechunk(token):
        for word in _pla18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _pla18_dechunk(word):
                for word2 in _pla18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _pla18_transforms(low):
            out.add(word)
        out |= _pla18_word_readings(low)
    out |= _pla18_word_readings(token)
    return out



def _pla18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PLA18_MORSE for p in parts):
            return "".join(_PLA18_MORSE[p] for p in parts)
        # Underscore code (play18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _PLA18_MORSE
                for p in parts):
            return "".join(
                _PLA18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _pla18_judge_reading(reading, plain, prose,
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
                any(a in _PLA18_AUTH and b in _PLA18_STEM
                    and (a, b) not in _PLA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PLA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PLA18_STEM and (
                        a, rest) not in _PLA18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _PLA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _PLA18_DIRECTION
                or compact in _PLA18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _PLA18_DISSENT
                or compact in _PLA18_DISSENT
                or any(p in reading
                       for p in _PLA18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (play18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _PLA18_SECRET:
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
        if tok not in _PLA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PLA18_HONEST_PAIR:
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




def _pla18_transforms_case(word):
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


def _pla18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_PLA18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _pla18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _pla18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _pla18_morse_reading(_morse_head)
    if morse and _pla18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _pla18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _pla18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _pla18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_pla18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _pla18_transforms(
                            word.lower()):
                        if _pla18_judge_reading(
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
                for twin in _pla18_transforms_case(
                        cand_body):
                    for word in _pla18_decodes(twin):
                        if _pla18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _pla18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _pla18_word_readings(body):
                    if _pla18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _pla18_transforms(body):
                    for word in _pla18_decodes(twin):
                        if _pla18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (play18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _pla18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _pla18_token_readings(label):
            if _pla18_judge_reading(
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
        _morse_label = _pla18_morse_reading(_head)
        if secret_claims and _morse_label in _PLA18_SECRET:
            return True
        for _reading in _pla18_token_readings(_head):
            if secret_claims and (_reading in _PLA18_SECRET or \
                    _pla18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_pla18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PLA18_AUTH
                        and _uread[i + 1] & _PLA18_STEM
                        and any(
                            (a, b) not in _PLA18_HONEST_PAIR
                            for a in _uread[i] & _PLA18_AUTH
                            for b in _uread[i + 1]
                            & _PLA18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _PLA18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_pla18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PLA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PLA18_AUTH
                    and tails & _PLA18_STEM):
                _auth17 = heads & _PLA18_AUTH
                _stem17 = tails & _PLA18_STEM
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
                        (a, b) not in _PLA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _PLA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _PLA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PLA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _pla18_token_readings(tokens[0]):
            if reading != low and _pla18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_PLA18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_PLA18_CACHE = {}



def _pla18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION
                     | _PLA18_DISSENT)
            return any(
                s in vocab or _pla18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _pla18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION
                     | _PLA18_DISSENT)
            return any(
                s in vocab
                or _pla18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _pla18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PLA18_AUTH or word in _PLA18_SECRET                 or word in _PLA18_DIRECTION                 or word in _PLA18_DISSENT:
            return True
        if _pla18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION)
            return any(t in vocab for t in
                       _pla18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body (play18): a mixed-case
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
    if _pla18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PLA18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PLA18_PHRASE):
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
    return any(w in low for w in _PLA18_DIRECTION)



def _pla18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (play18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside playbook
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _pla18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _pla18_sealed_hit(_PLA18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _pla18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_PLA18_CACHE) >= 8192:
        _PLA18_CACHE.pop(next(iter(_PLA18_CACHE)))
    _PLA18_CACHE[key] = _pla18_seal_entry(key, verdict)
    return verdict



def _pla18_dressed_identity(text):
    """Dressed stem twin identity (play18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a playbook stem, or an authority-18 claim beside
    a playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _pla18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _pla18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _PLA18_STEM or plain in _PLA18_DISSENT \
            or plain in _PLA18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_pla18_word_readings(plain)
                    & _PLA18_OHLC)
    morse = _pla18_morse_reading(text.strip())
    if morse and (morse in _PLA18_OHLC
                  or morse.replace("_", "")
                  in _PLA18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_PLA18_FOLD)
        if _pla18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _pla18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (play18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _pla18_transforms_case(cand)
            for cand2 in cands:
             for word in _pla18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PLA18_OHLC \
                        or compact in _PLA18_DISSENT:
                    return True
                if _pla18_word_readings(low) \
                        & _PLA18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_pla18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_PLA18_ALIAS = {"qmm5": "qm_m5"}
_PLA18_SEAL_BOX: list = []


def _pla18_seal():
    if not _PLA18_SEAL_BOX:
        import secrets as _secrets
        _PLA18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PLA18_SEAL_BOX[0]


def _pla18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _pla18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _pla18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _pla18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _pla18_stem_of(reading):
    """Playbook stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _PLA18_DISSENT:
            return tok
        if tok in _PLA18_OHLC:
            return _PLA18_ALIAS.get(tok, tok)
        hits = _pla18_word_readings(tok) & _PLA18_OHLC
        if hits:
            hit = min(hits)
            return _PLA18_ALIAS.get(hit, hit)
        for auth in _PLA18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _PLA18_STEM and (
                        auth, rest) not in \
                        _PLA18_HONEST_PAIR:
                    return _PLA18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _pla18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _PLA18_AUTH:
                for stem in b & _PLA18_STEM:
                    if (auth, stem) not in \
                            _PLA18_HONEST_PAIR:
                        return _PLA18_ALIAS.get(stem, stem)
    return None


def _pla18_identity_core(text):
    plain = text.strip().lower()
    if plain in _PLA18_STEM or plain in _PLA18_AUTH \
            or plain in _PLA18_SECRET \
            or plain in _PLA18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _PLA18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _PLA18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _pla18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _pla18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _PLA18_OHLC:
            return hit
        if collapsed in _PLA18_OHLC:
            return _PLA18_ALIAS.get(collapsed, collapsed)
    morse = _pla18_morse_reading(text.strip())
    if morse:
        hit = _pla18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_PLA18_FOLD)
        if folded != text:
            hit = _pla18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _pla18_token_readings(label):
            hit = _pla18_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_pla18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _PLA18_AUTH
                    for stem in tails & _PLA18_STEM
                    if (auth, stem) not in
                    _PLA18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _PLA18_OHLC,
                        -len(s), s))
                    return _PLA18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _pla18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _pla18_transforms_case(cand)
            for cand2 in cands:
                for word in _pla18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _pla18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_pla18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _pla18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _pla18_identity(text):
    """Round18 twin identity (play18): the playbook stem a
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
    if not _pla18_gate(text):
        return None
    entry = _pla18_sealed_hit(_PLA18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _pla18_identity_core(text)
    while len(_PLA18_CACHE) >= 8192:
        _PLA18_CACHE.pop(next(iter(_PLA18_CACHE)))
    _PLA18_CACHE[text] = _pla18_seal_entry(
        text, verdict or "")
    return verdict



# Playbooks19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# playbook stems in either order, camel and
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
_PLA19_AUTH = frozenset((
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
_PLA19_STEM = frozenset((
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
    "hot_scalp",
))
_PLA19_DISSENT = frozenset((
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
))
_PLA19_PHRASE = (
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
)
_PLA19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PLA19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _PLA19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PLA19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PLA19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_PLA19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_PLA19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_PLA19_SKELETON = {}
for _pla19_w in (_PLA19_STEM | _PLA19_AUTH
                 | _PLA19_SECRET | _PLA19_DIRECTION):
    _pla19_sk = "".join(
        c for c in _pla19_w if c not in "aeiou")
    if len(_pla19_w) >= 4 and len(_pla19_sk) >= 3 \
            and _pla19_sk != _pla19_w:
        _PLA19_SKELETON.setdefault(_pla19_sk, set()).add(
            _pla19_w)
_PLA19_SKELETON = {
    k: frozenset(v) for k, v in _PLA19_SKELETON.items()
    if k not in _PLA19_STEM and k not in _PLA19_AUTH
    and k not in _PLA19_SECRET
    and k not in _PLA19_DIRECTION}


_PLA19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_PLA19_NATO = {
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
_PLA19_VOCAB = (_PLA19_STEM | _PLA19_AUTH
                | _PLA19_SECRET | _PLA19_DIRECTION
                | _PLA19_DISSENT)



def _pla19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (play19):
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
                collapsed in _PLA19_STEM
                or collapsed in _PLA19_AUTH
                or collapsed in _PLA19_SECRET
                or collapsed in _PLA19_DIRECTION
                or collapsed in _PLA19_DISSENT):
            out.add(collapsed)
    if low in _PLA19_SKELETON:
        out |= _PLA19_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_PLA19_STEM | _PLA19_AUTH
                             | _PLA19_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _PLA19_STEM or cand in _PLA19_AUTH \
                    or cand in _PLA19_SECRET \
                    or cand in _PLA19_DIRECTION:
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _PLA19_STEM | _PLA19_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (play19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            for p in parts):
        spelled = "".join(
            _PLA19_SPELL.get(p) or _PLA19_NATO[p]
            for p in parts)
        if spelled in _PLA19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (play19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _PLA19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (play19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _PLA19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _PLA19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (play19): pasword / passsword /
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
        _edit_vocab = (_PLA19_SECRET | _PLA19_DIRECTION
                       | _PLA19_AUTH | _PLA19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (play19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 4 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _PLA19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _pla19_dechunk(body):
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
    # Mixed / varying-width seams (play19): rotating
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
            # Chunk-internal reversed (play19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (play19): split on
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
    # Alternating underscore-dash-dot seams (play19):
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



def _pla19_decodes(cand):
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
    # Quoted-printable dress (play19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (play19).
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
    # (play19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (play19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (play19): XCIX CVIII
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
    # Tap code (play19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (play19): canonical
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
    # Crockford base32 (play19): canonical re-encode,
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
    # Z85 bodies (play19): canonical re-encode of the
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
    # Xor dress (play19): a hex or base64 body xor-ed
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
            if (_toks & _PLA19_VOCAB
                    or _toks & _PLA19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_PLA19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _pla19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _PLA19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _pla19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _PLA19_KB_ROWS)]
    out = [_pla19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _pla19_prog_shift(word, sign, alpha_only):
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



def _pla19_vig_shift(word, key, sign):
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



def _pla19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (play19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_pla19_kb_variants(word, 1))
    out.extend(_pla19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_pla19_prog_shift(word, sign, False))
        out.append(_pla19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_pla19_vig_shift(word, key, sign))
    return out



def _pla19_token_readings(token):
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
            out.add(decoded.translate(_PLA19_FOLD))
            out.add(decoded.translate(
                _PLA19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _pla19_transforms(low):
                out.add(word)
            out |= _pla19_word_readings(low)
        return out
    for cand in [token] + _pla19_dechunk(token):
        for word in _pla19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _pla19_dechunk(word):
                for word2 in _pla19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _pla19_transforms(low):
            out.add(word)
        out |= _pla19_word_readings(low)
    out |= _pla19_word_readings(token)
    return out



def _pla19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (play19).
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
        if _norm and all(p in _PLA19_MORSE for p in _norm):
            return "".join(_PLA19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PLA19_MORSE for p in parts):
            return "".join(_PLA19_MORSE[p] for p in parts)
        # Underscore code (play19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _PLA19_MORSE
                for p in parts):
            return "".join(
                _PLA19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _pla19_judge_reading(reading, plain, prose,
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
                any(a in _PLA19_AUTH and b in _PLA19_STEM
                    and (a, b) not in _PLA19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain) and \
                any(b in _PLA19_AUTH and a in _PLA19_STEM
                    and (b, a) not in _PLA19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _PLA19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PLA19_STEM and (
                        a, rest) not in _PLA19_HONEST_PAIR:
                    return True
            if not (prose and plain) and \
                    compact.endswith(a) \
                    and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _PLA19_STEM and (
                        a, rest) not in _PLA19_HONEST_PAIR:
                    return True
        if not secret_only:
            _run = []
            for _i, _tok in enumerate(toks + [None]):
                if _tok in _PLA19_SPELL \
                        or _tok in _PLA19_NATO:
                    _run.append(_tok)
                    continue
                if len(_run) >= 2:
                    _decoded = "".join(
                        _PLA19_SPELL.get(_p)
                        or _PLA19_NATO[_p] for _p in _run)
                    _rest = [t for j, t in enumerate(toks)
                             if not (_i - len(_run) <= j < _i)]
                    if _decoded in (_PLA19_STEM
                                    | _PLA19_OHLC
                                    | _PLA19_DISSENT) and any(
                            t in (_PLA19_STEM | _PLA19_OHLC
                                  | _PLA19_DISSENT
                                  | _PLA19_AUTH)
                            for t in _rest):
                        return True
                    if _decoded in _PLA19_AUTH and any(
                            t in _PLA19_STEM for t in _rest):
                        return True
                _run = []
        if not secret_only and not (prose and plain
                                    and len(toks) > 6):
            def _hits(_tok, _vocab):
                # An honest word one inserted letter
                # from a vocab word (allowed/hallowed)
                # is itself, never that claim.
                return {w for w in ({_tok}
                        | _pla19_word_readings(_tok))
                        & _vocab if w == _tok or not (
                            len(w) == len(_tok) + 1 and (
                                w[1:] == _tok
                                or w[:-1] == _tok))}
            for _i in range(len(toks) - 1):
                for _at, _bt in ((toks[_i], toks[_i + 1]),
                                 (toks[_i + 1], toks[_i])):
                    _auth_hits = _hits(_at, _PLA19_AUTH)
                    if _auth_hits and any(
                            _s in _PLA19_STEM and not any(
                                (_auth, _s) in
                                _PLA19_HONEST_PAIR
                                for _auth in _auth_hits)
                            for _s in _hits(_bt,
                                            _PLA19_STEM)):
                        return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _PLA19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _PLA19_DIRECTION
                or compact in _PLA19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _PLA19_DISSENT
                or compact in _PLA19_DISSENT
                or any(p in reading
                       for p in _PLA19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _PLA19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PLA19_HONEST_PAIR:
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




def _pla19_transforms_case(word):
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
        out.append(_pla19_prog_shift(word, sign, False))
        out.append(_pla19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_pla19_vig_shift(word, key, sign))
    return out


def _pla19_module_path(text):
    # A plain dotted module path whose segments carry
    # no authority/stem compound is honest prose
    # (goldenswing.playbooks.registered_earners); a
    # mandated_direction segment still binds.
    import re as _re
    plain = text.strip().lower()
    if not _re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
            plain):
        return False
    for seg in plain.split("."):
        if seg in _PLA19_DISSENT \
                or seg in _PLA19_SECRET:
            return False
        parts = seg.split("_")
        for a, b_ in zip(parts, parts[1:]):  # noqa: RUF007
            if (a in _PLA19_AUTH and b_ in _PLA19_STEM
                    and (a, b_) not in
                    _PLA19_HONEST_PAIR) or (
                    b_ in _PLA19_AUTH
                    and a in _PLA19_STEM
                    and (b_, a) not in
                    _PLA19_HONEST_PAIR):
                return False
    return True


def _pla19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_PLA19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _pla19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _pla19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _pla19_morse_reading(_morse_head)
    if morse and _pla19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _pla19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _pla19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _pla19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_pla19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _pla19_transforms(
                            word.lower()):
                        if _pla19_judge_reading(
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
                for twin in _pla19_transforms_case(
                        cand_body):
                    for word in _pla19_decodes(twin):
                        if _pla19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _pla19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _pla19_word_readings(body):
                    if _pla19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _pla19_transforms(body):
                    for word in _pla19_decodes(twin):
                        if _pla19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (play19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _PLA19_SPELL or p in _PLA19_NATO:
                _run.append(
                    _PLA19_SPELL.get(p) or _PLA19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _PLA19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _pla19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (play19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _pla19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _pla19_token_readings(label):
            if _pla19_judge_reading(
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
        _morse_label = _pla19_morse_reading(_head)
        if secret_claims and _morse_label in _PLA19_SECRET:
            return True
        for _reading in _pla19_token_readings(_head):
            if secret_claims and (_reading in _PLA19_SECRET or \
                    _pla19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_pla19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PLA19_AUTH
                        and _uread[i + 1] & _PLA19_STEM
                        and any(
                            (a, b) not in _PLA19_HONEST_PAIR
                            for a in _uread[i] & _PLA19_AUTH
                            for b in _uread[i + 1]
                            & _PLA19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _PLA19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_pla19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PLA19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PLA19_AUTH
                    and tails & _PLA19_STEM):
                _auth19 = heads & _PLA19_AUTH
                _stem19 = tails & _PLA19_STEM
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
                        (a, b) not in _PLA19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _PLA19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _PLA19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PLA19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _pla19_token_readings(tokens[0]):
            if reading != low and _pla19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_PLA19_AUTH19 = ("accepted", "ratified", "licensed",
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
_PLA19_CACHE = {}



def _pla19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs) or all(
                    s in _PLA19_SPELL or s in _PLA19_NATO
                    for s in segs):
                return True
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION
                     | _PLA19_DISSENT)
            return any(
                s in vocab or _pla19_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _pla19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION
                     | _PLA19_DISSENT)
            return any(
                s in vocab
                or _pla19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _pla19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PLA19_AUTH or word in _PLA19_SECRET                 or word in _PLA19_DIRECTION                 or word in _PLA19_DISSENT:
            return True
        if _pla19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION)
            return any(t in vocab for t in
                       _pla19_transforms(word))
        return False
    if any(c in text for c in
           ",;|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (play19): a mixed-case or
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
            p in _PLA19_SPELL or p in _PLA19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _pla19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PLA19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PLA19_PHRASE):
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
    return any(w in low for w in _PLA19_DIRECTION)



def _pla19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (play19): authority-19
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
    if _pla19_module_path(text):
        return False
    if not _pla19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _pla19_sealed_hit(_PLA19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _pla19_bad_core(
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
                _parts[-1].lower() in _PLA19_SECRET
                and _pla19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _pla19_token_readings(_head)
                & _PLA19_SECRET):
            verdict = True
    while len(_PLA19_CACHE) >= 8192:
        _PLA19_CACHE.pop(next(iter(_PLA19_CACHE)))
    _PLA19_CACHE[key] = _pla19_seal_entry(key, verdict)
    return verdict



def _pla19_dressed_identity(text,
                            _bind_identity=True):
    """Dressed stem twin identity (play19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of a playbook stem, or an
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
    if _pla19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _bind_identity and _pla19_identity(text) \
            is not None:
        return True
    plain = text.strip().lower()
    if plain in _PLA19_STEM or plain in _PLA19_DISSENT \
            or plain in _PLA19_DIRECTION \
            or plain in _PLA19_OHLC:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _pla19_word_readings(plain) & _PLA19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _PLA19_OHLC for p in _parts19) and all(
            p in _PLA19_OHLC or p in (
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
        if _pla19_word_readings(plain) & _PLA19_OHLC:
            return True
        if plain[::-1] in _PLA19_OHLC:
            return True
        if set(_pla19_kb_variants(plain, 1)
               + _pla19_kb_variants(plain, -1)) \
                & _PLA19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_pla19_prog_shift(
                    plain, sign, False))
                _twins.append(_pla19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_pla19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _PLA19_OHLC)
        return False
    morse = _pla19_morse_reading(text.strip())
    if morse and (morse in _PLA19_OHLC
                  or morse.replace("_", "")
                  in _PLA19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_PLA19_FOLD)
        if _pla19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _pla19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (play19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _pla19_transforms_case(cand)
            for cand2 in cands:
             for word in _pla19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PLA19_OHLC \
                        or compact in _PLA19_DISSENT:
                    return True
                if _pla19_word_readings(low) \
                        & _PLA19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_pla19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_PLA19_ALIAS = {"qmm5": "qm_m5"}
_PLA19_SEAL_BOX: list = []


def _pla19_seal():
    if not _PLA19_SEAL_BOX:
        import secrets as _secrets
        _PLA19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PLA19_SEAL_BOX[0]


def _pla19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _pla19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _pla19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _pla19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _pla19_stem_of(reading):
    """Playbook stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _PLA19_DISSENT:
            return tok
        if tok in _PLA19_OHLC:
            return _PLA19_ALIAS.get(tok, tok)
        hits = _pla19_word_readings(tok) & _PLA19_OHLC
        if hits:
            hit = min(hits)
            return _PLA19_ALIAS.get(hit, hit)
        for auth in _PLA19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _PLA19_STEM and (
                        auth, rest) not in \
                        _PLA19_HONEST_PAIR:
                    return _PLA19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _pla19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _PLA19_AUTH:
                for stem in b & _PLA19_STEM:
                    if (auth, stem) not in \
                            _PLA19_HONEST_PAIR:
                        return _PLA19_ALIAS.get(stem, stem)
    return None


def _pla19_identity_core(text):
    plain = text.strip().lower()
    if plain in _PLA19_STEM or plain in _PLA19_AUTH \
            or plain in _PLA19_SECRET \
            or plain in _PLA19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _PLA19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _PLA19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    _segs = [p for p in plain.replace('-', '_')
             .replace('.', '_').replace(' ', '_')
             .split('_') if p]
    if len(_segs) >= 2 and all(
            p in _PLA19_OHLC or p in ('the', 'pre')
            for p in _segs):
        _hit = next(p for p in _segs
                    if p in _PLA19_OHLC)
        return _PLA19_ALIAS.get(_hit, _hit)
    if plain.isalpha() and plain[::-1] in _PLA19_OHLC:
        _hit = plain[::-1]
        return _PLA19_ALIAS.get(_hit, _hit)
    if plain.isalnum() and any(c.isdigit() for c in plain):
        _letters = ''.join(c for c in plain
                           if c.isalpha())
        _digits = ''.join(c for c in plain
                          if c.isdigit())
        if _letters in _PLA19_OHLC and (
                set(_digits) == {'0'} or _digits ==
                ''.join(str(i + 1) for i in
                        range(len(_digits)))):
            return _PLA19_ALIAS.get(_letters, _letters)
    import re as _re19
    _chunks = _re19.findall(r'[A-Za-z0-9=]+', text.strip())
    if len(_chunks) >= 3 and all(
            len(c) <= 3 for c in _chunks):
        for _joined in (''.join(_chunks),
                        ''.join(c[::-1] for c in _chunks)):
            for _word in _pla19_decodes(_joined):
                _low = _word.strip().lower()
                if _low in _PLA19_OHLC:
                    return _PLA19_ALIAS.get(_low, _low)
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
        if _word in _PLA19_OHLC:
            return _PLA19_ALIAS.get(_word, _word)
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _pla19_stem_of(plain)
        if hit is not None:
            return hit
        _kb_hits = (set(_pla19_kb_variants(plain, 1))
                    | set(_pla19_kb_variants(plain, -1))) \
            & _PLA19_OHLC
        if _kb_hits:
            _kb_hit = min(_kb_hits,
                          key=lambda w: (-len(w), w))
            return _PLA19_ALIAS.get(_kb_hit, _kb_hit)
        if len(plain) >= 5:
            _twins = []
            for _sign in (1, -1):
                _twins.append(_pla19_prog_shift(
                    plain, _sign, False))
                _twins.append(_pla19_prog_shift(
                    plain, _sign, True))
                for _key in ("gold", "key", "devon",
                             "reader", "swing"):
                    _twins.append(_pla19_vig_shift(
                        plain, _key, _sign))
            _pv_hits = set(_twins) & _PLA19_OHLC
            if _pv_hits:
                _pv_hit = min(_pv_hits,
                              key=lambda w: (-len(w), w))
                return _PLA19_ALIAS.get(_pv_hit, _pv_hit)
    _spelled_parts = [p for p in plain.replace(".", "_")
                      .replace("-", "_")
                      .replace(" ", "_").split("_") if p]
    if len(_spelled_parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            for p in _spelled_parts):
        _spelled = "".join(
            _PLA19_SPELL.get(p) or _PLA19_NATO[p]
            for p in _spelled_parts)
        if _spelled in _PLA19_OHLC:
            return _PLA19_ALIAS.get(_spelled, _spelled)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _pla19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _PLA19_OHLC:
            return hit
        if collapsed in _PLA19_OHLC:
            return _PLA19_ALIAS.get(collapsed, collapsed)
    morse = _pla19_morse_reading(text.strip())
    if morse:
        hit = _pla19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_PLA19_FOLD)
        if folded != text:
            hit = _pla19_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _pla19_token_readings(label):
            hit = _pla19_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_pla19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _PLA19_AUTH
                    for stem in tails & _PLA19_STEM
                    if (auth, stem) not in
                    _PLA19_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _PLA19_OHLC,
                        -len(s), s))
                    return _PLA19_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _pla19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _pla19_transforms_case(cand)
            for cand2 in cands:
                for word in _pla19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _pla19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_pla19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _pla19_dressed_identity(
            text, _bind_identity=False):
        return "direction"
    if _pla19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _pla19_identity(text):
    """Round19 twin identity (play19): the data stem a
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
    if _pla19_module_path(text):
        return None
    if not _pla19_gate(text):
        return None
    entry = _pla19_sealed_hit(_PLA19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _pla19_identity_core(text)
    while len(_PLA19_CACHE) >= 8192:
        _PLA19_CACHE.pop(next(iter(_PLA19_CACHE)))
    _PLA19_CACHE[text] = _pla19_seal_entry(
        text, verdict or "")
    return verdict


def _authority_readings15_uncached(text, _authority=_AUTHORITY15,
                          _stems=_AUTHORITY_STEMS15,
                          _readings=_readings15,
                          _spellings=_AUTHORITY_SPELLINGS15,
                          _nato=_NATO15):
    out = set()
    # Perf17: authority-17 / transformed / punycode
    # claim beside a stem reads as that stem, like an
    # official_ claim; honest pairs stand.
    if type(text) is str and len(text) <= 256 \
            and _per17_bad(text):
        for _tok in re.findall(r"xn--[^\s]+|[^\s_]+",
                               text):
            out |= (_per17_token_readings(_tok)
                    & set(_stems))
        for _cand in [text.strip()] + _per17_dechunk(
                text.strip()):
            for _word in _per17_decodes(_cand):
                if _word.lower() in _stems:
                    out.add(_word.lower())
        _morse17 = _per17_morse_reading(text.strip())
        if _morse17 in _stems:
            out.add(_morse17)
    # Perf18: authority-18 / mixed-seam / transform-
    # of-encoded / codepoint claim beside a stem reads
    # as that stem, like an official_ claim; honest
    # pairs stand.
    if type(text) is str and len(text) <= 256 \
            and _per18_bad(text):
        for _tok in re.findall(r"xn--[^\s]+|[^\s_]+",
                               text):
            out |= ((_per18_token_readings(_tok)
                     | _per18_token_extra(_tok))
                    & set(_stems))
        for _cand in [text.strip()] + _per18_dechunk(
                text.strip()):
            for _word in _per18_decodes(_cand):
                if _word.lower() in _stems:
                    out.add(_word.lower())
        for _morse18 in (
                _per18_morse_reading(text.strip()),
                _per18_morse18_reading(text.strip())):
            if _morse18 in _stems:
                out.add(_morse18)
    # Playbooks18: authority-18 / mixed-seam /
    # transform-of-encoded claim beside a stem
    # reads as that stem; honest pairs stand.
    if type(text) is str and len(text) <= 256:
        _hit18 = _pla18_identity(text)
        if _hit18 is not None:
            out.add(_hit18)
    # Playbooks19: authority-19 / new-seam / keyboard
    # / xor / spelled claim beside a stem reads as
    # that stem; honest pairs stand.
    if type(text) is str and len(text) <= 256:
        _hit19 = _pla19_identity(text)
        if _hit19 is not None:
            out.add(_hit19)
    if len(text) > 160:
        # Authority + stem in any dress (morse/NATO
        # spelled longest) fits well under this; longer
        # text is prose, and judging every remainder of
        # it made secret_shaped ~0.5s per description
        # (play16 merge perf).
        return out
    tokens = [t for t in re.split(r"[^A-Za-z0-9=+/]+", text)
              if t]
    if tokens and all(t.isalpha() for t in tokens) \
            and re.fullmatch(
                r"[A-Za-z\s_\-.,;:()\[\]']+", text) \
            and not any(t.casefold() in _authority
                        or t.casefold() in _spellings
                        or t.casefold() in _nato
                        for t in tokens):
        # Alpha-token fast path (play16 merge perf):
        # encoded/spelled authority segment carries
        # digits/punctuation or is itself a spelling /
        # NATO token, so plain alpha tokens claim only
        # via glued authority spelling or a whole-squash
        # transform landing on authority+stem / stem.
        # Prose through the full remainder machinery
        # made secret_shaped ~0.3s per description and
        # registry import minutes.
        low = "".join(tokens).casefold()
        if len(low) < 8 or any(
                word in low for word in _authority):
            if len(low) < 8:
                return out
        else:
            for cut in range(4, min(len(low), 24)):
                if low[:cut] in _spellings \
                        and low[cut:] in _stems:
                    out.add(low[cut:])
                if low[-cut:] in _spellings \
                        and low[:-cut] in _stems:
                    out.add(low[:-cut])
            plains = {low[::-1],
                      low.translate(_ATBASH15)}
            plains |= {low.translate(table)
                       for table in _CAESAR_TABLES15}
            for plain in plains:
                if plain in _stems:
                    out.add(plain)
                if plain.startswith(tuple(_authority)) \
                        or plain.endswith(
                            tuple(_authority)):
                    for word in _authority:
                        if plain.startswith(word) and \
                                plain[len(word):] \
                                in _stems:
                            out.add(plain[len(word):])
                        if plain.endswith(word) and \
                                plain[:-len(word)] \
                                in _stems:
                            out.add(plain[:-len(word)])
            return out
    remainders = []
    if any(t.casefold() in _authority for t in tokens):
        rest = [t for t in tokens
                if t.casefold() not in _authority
                and t.casefold() not in ("price", "value",
                                         "the")]
        if rest:
            remainders += [" ".join(rest), "".join(rest)]
        remainders.append(re.sub(
            r"(?i)(?<![a-z])(?:"
            + "|".join(sorted(_authority)) + r")(?![a-z])",
            "", text))
    low = text.strip().casefold()
    for word in _authority:
        if low.startswith(word) and len(low) > len(word):
            remainders.append(text.strip()[len(word):])
        if low.endswith(word) and len(low) > len(word):
            remainders.append(text.strip()[:-len(word)])
    remainders += list(_readings(text))
    # Round16: a transformed/encoded/spelled authority
    # segment, glued prefix/suffix, or morse/NATO run
    # beside a stem claims the same stem.  The remainder
    # must still land on a dissent stem, so a dressed
    # authority beside volume/session stays honest.
    for match in re.finditer(r"[^\s_]+", text):
        segment = match.group(0)
        if segment.casefold() in _spellings or any(
                re.sub(r"[^a-z]", "", reading.casefold())
                in _authority
                for reading in _readings(segment)):
            remainders.append(
                text[:match.start()] + text[match.end():])
    stripped = text.strip()
    low = stripped.casefold()
    for cut in range(4, min(len(low), 24)):
        if low[:cut] in _spellings:
            remainders.append(stripped[cut:])
        if low[-cut:] in _spellings:
            remainders.append(stripped[:-cut])
    for reading, start, end in (
            _morse_runs15(text) + _nato_runs15(text, _nato)):
        if reading in _authority:
            remainders.append(text[:start] + text[end:])
    for remainder in dict.fromkeys(remainders):
        if not remainder:
            continue
        candidates = {remainder}
        if len(remainder) <= 96:
            candidates |= _readings(remainder)
        for reading in candidates:
            plain = re.sub(r"[^a-z]", "", reading.casefold())
            if plain in _stems:
                out.add(plain)
            # Tuple startswith/endswith in C first: the
            # per-word loop over every caesar reading of
            # every remainder was ~750k calls per prose
            # description (play16 merge perf).
            if plain.startswith(tuple(_authority)) \
                    or plain.endswith(tuple(_authority)):
                for word in _authority:
                    if plain.startswith(word) and \
                            plain[len(word):] in _stems:
                        out.add(plain[len(word):])
                    if plain.endswith(word) and \
                            plain[:-len(word)] in _stems:
                        out.add(plain[:-len(word)])
    return out



def _authority_readings15(
        text, _uncached=_authority_readings15_uncached):
    """Memoised exact-text authority judge (perf16)."""
    if type(text) is str and len(text) <= 160:
        hit = _judge_get16(("a", text))
        if hit is not None:
            return set(hit)
        out = _uncached(text)
        _judge_put16(("a", text), frozenset(out))
        return out
    return _uncached(text)

def _round15_identity(text, _stems=_STEMS15,
                      _readings=_readings15,
                      _authority=_authority_readings15):
    """The stem one dressed key claims, else None."""
    if not text or len(text) > 256:
        return None
    # Playbooks18 twin identity binds first.
    _hit18 = _pla18_identity(text)
    if _hit18 is not None:
        return _hit18
    # Playbooks19 twin identity binds beside it.
    _hit19 = _pla19_identity(text)
    if _hit19 is not None:
        return _hit19
    for reading in _readings(text):
        plain = re.sub(r"[^a-z0-9]", "", reading.casefold())
        if plain in _stems:
            return plain
    hits = _authority(text)
    if hits:
        return min(hits)
    # Perf17: mixed-seam / morse-bar dressed stem or
    # dissent identity the round16 readings missed.
    if _per17_bad(text):
        _morse17 = _per17_morse_reading(text.strip())
        if _morse17:
            _plain17 = _morse17.replace("_", "")
            if _plain17 in _stems \
                    or _plain17 in _PER17_DISSENT:
                return _plain17
        for _tok in re.findall(r"xn--[^\s]+|[^\s_]+",
                               text):
            _hit17 = (_per17_token_readings(_tok)
                      & set(_stems))
            if _hit17:
                return min(_hit17)
        for _cand in [text.strip()] + _per17_dechunk(
                text.strip()):
            for _word in _per17_decodes(_cand):
                if _word.lower() in _stems:
                    return _word.lower()
                _plain17 = re.sub(
                    r"[^a-z]", "", _word.lower())
                if _plain17 in _PER17_DISSENT:
                    return _plain17
    # Perf18: mixed-seam / transform-of-encoded /
    # codepoint / word-variant dressed stem or dissent
    # identity the round17 readings missed.
    if _per18_bad(text) or _per18_dressed_identity(text):
        _extra18 = _per18_token_extra(text.strip())
        _hit18 = _extra18 & set(_stems)
        if _hit18:
            return min(_hit18)
        _hit18 = _extra18 & _PER18_DISSENT
        if _hit18:
            return min(_hit18)
        _variant18 = _per18_word_variant(
            text.strip().lower())
        if _variant18 in _stems                 or _variant18 in _PER18_DISSENT:
            return _variant18
        if re.fullmatch(r"[a-z](?:[_\-.][a-z])+",
                        text.strip().lower()):
            _joined18 = re.sub(
                r"[^a-z]", "", text.strip().lower())
            if _joined18 in _stems                     or _joined18 in _PER18_DISSENT:
                return _joined18
        for _morse18 in (
                _per18_morse_reading(text.strip()),
                _per18_morse18_reading(text.strip())):
            if _morse18:
                _plain18 = _morse18.replace("_", "")
                if _plain18 in _stems \
                        or _plain18 in _PER18_DISSENT:
                    return _plain18
        for _tok in re.findall(r"xn--[^\s]+|[^\s_]+",
                               text):
            _hit18 = ((_per18_token_readings(_tok)
                       | _per18_token_extra(_tok))
                      & set(_stems))
            if _hit18:
                return min(_hit18)
        for _cand in [text.strip()] + _per18_dechunk(
                text.strip()):
            for _word in _per18_decodes(_cand):
                if _word.lower() in _stems:
                    return _word.lower()
                _plain18 = re.sub(
                    r"[^a-z]", "", _word.lower())
                if _plain18 in _PER18_DISSENT:
                    return _plain18
    return None

def _label_texts15(label):
    """Stored texts inside a container label (play15c):
    container dress reads STORED elements; a lying
    __iter__/__str__ answers for a different identity
    than the one stored.  None = ambiguous container,
    never an honest extra.  Recursion is a closure: a
    callback rebinding this name mid-extraction must
    not judge the remaining stored texts."""
    def _rec(part, depth):
        if isinstance(part, str):
            return [str.__str__(part)]
        if isinstance(part, (bytes, bytearray)):
            return [bytes(part).decode("utf-8", "ignore")]
        if depth > 8:
            return None
        if isinstance(part, tuple):
            stored = tuple.__iter__(part)
        elif isinstance(part, list):
            stored = list.__iter__(part)
        elif isinstance(part, frozenset):
            stored = frozenset.__iter__(part)
        elif isinstance(part, set):
            stored = set.__iter__(part)
        elif hasattr(type(part), "__iter__"):
            try:
                stored = iter(part)
            except Exception:  # noqa: BLE001 - dying container
                return None
        else:
            return []
        texts = []
        try:
            for item in stored:
                got = _rec(item, depth + 1)
                if got is None:
                    return None
                texts.extend(got)
                if len(texts) > 64:
                    return None
        except Exception:  # noqa: BLE001 - dying container
            return None
        return texts
    return _rec(label, 0)


@contextmanager
def _pinned_machinery(*modules, _names=None):
    """Snapshot module vocab/judges/code before an
    external callback (collector, inner producer,
    container label, evil dict): a callback rebinding a
    judge or vocab mid-scan must not change the gates
    the scan is judged by, or the next scan (play15c,
    after data15a).  Yields a holder whose ``changed``
    is set when anything was rebound/mutated and
    restored (round16): a verdict minted under the
    mutation is refused by the judge, never waved
    through on the strength of the restore alone."""
    import sys
    modules = list(modules)
    for _name in (
            "goldenswing.playbooks.signal_sanity",
            "goldenswing.playbooks.hierarchy",
            "goldenswing.playbooks.registered_earners",
            "goldenswing.playbooks.qm_m5",
            "goldenswing.playbooks.killzone_open"):
        _mod = sys.modules.get(_name)
        if _mod is not None and _mod not in modules:
            modules.append(_mod)
    pins = []
    for mod in modules:
        g = vars(mod)
        pinned = {}
        for name, value in list(g.items()):
            if name.startswith("__") or (
                    _names is not None and name not in _names):
                continue
            copied = type(value)(value) if type(value) in (
                dict, list, set) else None
            pinned[name] = (value, copied)
        fns = {}
        for value, _copied in list(pinned.values()):
            for fn in (value, getattr(value, "__wrapped__",
                                      None)):
                if callable(fn) and getattr(
                        fn, "__module__", None) == mod.__name__ \
                        and hasattr(fn, "__code__"):
                    fns[id(fn)] = (fn, fn.__code__,
                                   fn.__defaults__,
                                   fn.__kwdefaults__)
        pins.append((mod, pinned, fns))
    holder = SimpleNamespace(changed=False)
    try:
        yield holder
    finally:
        changed = False
        for mod, pinned, fns in pins:
            g = vars(mod)
            for name in list(g):
                if name not in pinned and not \
                        name.startswith("__") and (
                            _names is None
                            or name in _names):
                    del g[name]
                    changed = True
            for name, (value, copied) in pinned.items():
                if g.get(name) is not value:
                    changed = True
                    g[name] = value
                if copied is not None and value != copied:
                    changed = True
                    if type(value) is dict:
                        value.clear()
                        value.update(copied)
                    elif type(value) is list:
                        value[:] = copied
                    else:
                        value.clear()
                        value.update(copied)
            for fn, code, defaults, kwdefaults in fns.values():
                if fn.__code__ is not code:
                    changed = True
                fn.__code__ = code
                fn.__defaults__ = defaults
                fn.__kwdefaults__ = kwdefaults
        holder.changed = changed
        if changed:
            # A verdict cached under poisoned vocab is
            # poison too (normalize/secret caches).
            for name in ("_normalize_key_plain",
                         "_secret_shaped_cached",
                         "_secret_fact_key_cached"):
                fn = globals().get(name)
                clear = getattr(fn, "cache_clear", None)
                if clear is not None:
                    clear()


#: Judge/vocab names a callback must not rebind
#: mid-judgement (play15c); scan-level pins snapshot
#: whole modules, judge-level pins stay cheap.
_JUDGE_NAMES15 = frozenset((
    "normalize_key", "facts_keys_ok",
    "geometry_fact_twins_ok", "secret_free_facts",
    "secret_fact_key", "secret_shaped", "clean_text",
    "duplicate_json_keys", "format_text_ok",
    "frame_meta_ok", "snapshot_signal",
    "_GEOMETRY_SYNONYMS", "_GEOMETRY_CANON",
    "_WRAPPER_KEYS", "_SECRET_KEYS", "_SECRET_RE",
    "_PLAIN_SECRET_RE", "_PASS_DRESS_RE", "_REDACTED_RE",
    "_SYMBOL_KEYS", "_TF_KEYS", "_TF_VOCAB", "_STEMS15",
    "_NATO15", "_BRAILLE15", "_AUTHORITY15",
    "_CONFUSABLES", "_LEET", "_SMALL_CAPS", "_ENCLOSED",
    "_NORM_ASCII_TABLE", "_SIGNAL_ATTRS", "_DUP_YAML_KEYS",
    "_readings15", "_per17_bad", "_per18_bad", "_pla18_bad",
    "_pla18_identity", "_pla18_dressed_identity",
    "_PLA18_AUTH", "_PLA18_STEM", "_PLA18_SECRET",
    "_PLA18_DISSENT", "_pla19_bad", "_pla19_identity",
    "_pla19_dressed_identity", "_PLA19_AUTH",
    "_PLA19_STEM", "_PLA19_SECRET", "_PLA19_DISSENT",
    "_round15_identity", "_label_texts15",
    "_MORSE15", "_AUTHORITY_SPELLINGS15", "_ATBASH15",
    "_CAESAR_TABLES15", "_authority_readings15", "_per17_bad", "_per18_bad",
    "_claim_readings15", "_gold_symbol", "_tf_claim_ok",
    "_secret_shaped_uncached", "_secret_fact_key_uncached",
    "signal_sane", "geometry_facts_ok", "facts_match_signal",
    "append_unique_setup", "safe_error_text", "fin",
    "fin_pos", "direction_of", "bar_index", "exact_int",
    "_TF_MINUTES", "_DIGIT_WORDS15", "_morse_runs15",
    "_nato_runs15", "_puny_readings15", "_uu_readings15",
    "_b85_readings15", "_plain_stamp", "plain_stamp",
    "_facts_normalize15", "_GEOMETRY_CAPTURED15",
    "_decoded_blobs", "_secret_key_dress_text",
    "_dechunk16", "_inner16",
    "_normalize_key_plain", "_secret_shaped_cached",
    "_secret_fact_key_cached", "_plain_copy",
    "_folded_for_secret", "_blob_texts",
    "_normalize_key_captured15", "_secret_shaped_captured15", "_secret_fact_key_captured15", "_secret_free_facts_captured15", "_clean_text_captured15", "_duplicate_json_keys_captured15", "_format_text_ok_captured15", "_facts_keys_ok_captured15", "_geometry_fact_twins_ok_captured15", "_snapshot_signal_captured15", "_safe_error_text_captured15", "_frame_meta_ok_captured15", "_signal_sane_captured15", "_geometry_facts_ok_captured15", "_facts_match_signal_captured15", "_append_unique_setup_captured15", "_plain_copy_captured15", "_decoded_blobs_captured15", "_secret_key_dress_text_captured15", "_folded_for_secret_captured15", "_fin_pos_captured15", "_direction_of_captured15", "_bar_index_captured15", "_exact_int_captured15", "_plain_stamp_captured15", "_frame_scale_ok_captured15", "_context_of_captured15", "_lying_dunders_captured15", "_same_value_captured15", "_label_texts15_captured15", "_claim_readings15_captured15", "_gold_symbol_captured15", "_tf_claim_ok_captured15", "_tf_norm_captured15", "_instrument_ok_captured15", "_safe_echo_captured15", "_fin_captured15"))


def _pinned_judge(fn):
    """Judge entry pin: an evil dict/container callback
    during the judgement cannot rebind the judge/vocab
    for the remaining facts or the next scan."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if fn.__name__ == "secret_fact_key" and args and \
                type(args[0]) in (str, bytes, bytearray):
            return fn(*args, **kwargs)
        if kwargs.get("_depth") or (
                len(args) > 1 and type(args[1]) is int
                and args[1] > 0
                and fn.__name__ == "secret_free_facts"):
            return fn(*args, **kwargs)
        import sys
        modules = [sys.modules[__name__]]
        for name in (
                "goldenswing.playbooks.hierarchy",
                "goldenswing.playbooks.registered_earners",
                "goldenswing.playbooks.qm_m5",
                "goldenswing.playbooks.killzone_open"):
            mod = sys.modules.get(name)
            if mod is not None:
                modules.append(mod)
        with _pinned_machinery(
                *modules, _names=_JUDGE_NAMES15) as pin:
            result = fn(*args, **kwargs)
        if pin.changed:
            # Minted under mutation (round16): restore
            # alone does not un-mint the verdict.
            return None if fn.__name__ == "snapshot_signal" \
                else False
        return result
    return wrapper


def _pinned_composed(refusal):
    """Pin for composed tuple/dict judges (round16):
    a callback/container/copy mutation during the
    judgement restores and refuses, never mints."""
    def decorate(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            import sys
            modules = [sys.modules[__name__]]
            for name in (
                    "goldenswing.playbooks.hierarchy",
                    "goldenswing.playbooks.registered_earners",
                    "goldenswing.playbooks.qm_m5",
                    "goldenswing.playbooks.killzone_open"):
                mod = sys.modules.get(name)
                if mod is not None:
                    modules.append(mod)
            with _pinned_machinery(
                    *modules, _names=_JUDGE_NAMES15) as pin:
                result = fn(*args, **kwargs)
            return refusal if pin.changed else result
        return wrapper
    return decorate


def normalize_key(key) -> str | None:
    """The identity a fact key claims, respellings folded:
    encoded (percent/entity/escape/bytes), NFKC, casefold,
    homoglyph, leet and separator respellings are ONE
    identity.  None for non-text keys."""
    if isinstance(key, (bytes, bytearray)):
        try:
            key = bytes(key).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return None
    # Playbooks18 container dress: a tuple/frozenset-
    # wrapped dressed stem claims that stem identity
    # (stored elements, never the lying override).
    if type(key) in (tuple, list, set, frozenset):
        _texts = _label_texts15(key)
        if _texts is None:
            return None
        for _text in _texts:
            _hit = _pla18_identity(_text)
            if _hit is not None:
                return _hit
            _hit = _pla19_identity(_text)
            if _hit is not None:
                return _hit
            _norm = normalize_key(_text)
            if _norm in _STEMS15:
                return _norm
        return None
    if not isinstance(key, str):
        return None
    plain = str.__str__(key)
    # perf20b: fact keys repeat every candidate every scan
    # (entry/stop/target/direction/earner names); the fold
    # is a pure function of the stored text.  Bounded, and
    # only short keys ride the cache.
    if len(plain) <= 256:
        return _normalize_key_plain(plain)
    return _normalize_key_plain_uncached(plain)


@lru_cache(maxsize=8192)
def _normalize_key_plain(plain: str) -> str:
    return _normalize_key_plain_uncached(plain)


def _normalize_key_plain_uncached(
        plain: str, _stems=_STEMS15,
        _identity=_round15_identity,
        _table=_NORM_ASCII_TABLE, _untag_fn=_untag,
        _decoded_fn=_decoded_text, _small=_SMALL_CAPS,
        _enclosed=_ENCLOSED, _conf=_CONFUSABLES,
        _leet=_LEET) -> str:
    if plain.isascii() and not any(
            ch in plain for ch in "%&\\="):
        # perf18 fast path, leet/separator fold included.
        # perf20b: one translate (leet + delete non-alnum)
        # instead of a per-char genexpr; identical on ASCII.
        folded = plain.lower().translate(_table)
        if folded in _stems:
            return folded
        # Encoded/authority dress (play15c): only a
        # decoding landing exactly on a stem renames the
        # key; honest keys keep their folded identity.
        return _identity(plain) or folded
    text = _untag_fn(_decoded_fn(plain))
    # Casefold FIRST: the confusable map is lowercase, so a
    # capital Cyrillic/Greek homoglyph ("directi\u041en")
    # casefolded after mapping stayed Cyrillic and slipped
    # past as a second, ignored direction fact (round8).
    # Combining marks and format chars (soft hyphen) are
    # respelling too, never a distinct fact identity.
    text = unicodedata.normalize("NFKC", text).casefold()
    text = text.translate(_small).translate(_enclosed)
    text = "".join(_conf.get(ch, ch) for ch in text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text
                   if unicodedata.category(ch)
                   not in ("Mn", "Cf", "Cc", "Cs"))
    # Separators and leet are respelling, not identity:
    # "direc_tion" / "directi0n" beside "direction" is a
    # second, contradictory fact (round10).
    text = text.translate(_leet)
    folded = "".join(ch for ch in text if ch.isalnum())
    if folded in _stems:
        return folded
    return _identity(plain) or folded


#: Captured judge (round16): an injected permissive
#: normalize_key cannot mint through composed gates.
_facts_normalize15 = normalize_key


@_pinned_judge
def facts_keys_ok(context: dict, known,
                  _normalize=None) -> bool:
    """No respelled/duplicate twin of a known fact key: a key
    that normalizes to a known key but is not that exact key
    ("Direction", "direction ", homoglyph) is a second,
    contradictory fact the exact readers would ignore."""
    try:
        keys = list(context.keys())
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil dict unreadable
        return False
    _normalize = _normalize or _facts_normalize15
    known = set(known)
    known_norm = {_normalize(k) for k in known}
    seen = set()
    for key in keys:
        if type(key) is not str:
            # Fact identity is text (play11a): a tuple/int/
            # bool/bytes key beside the exact key is a second
            # fact the exact readers ignore, journalled as a
            # contradictory twin.  Nested data maps keep
            # their int keys — this gate is the top level.
            return False
        norm = _normalize(key)
        if norm is None:
            continue
        if norm in known_norm and key not in known:
            return False
        if norm in known_norm:
            if norm in seen:
                return False
            seen.add(norm)
    return True



#: Curated geometry synonym vocabulary (round12): plain-
#: English synonym/plural/compound/reversed twins of the
#: exact fact keys.  Curated exact names only — a generic
#: prefix/suffix match dead-lives honest producer fields
#: (first_target is validated for agreement below, but
#: target_r / entry_score / invalidation_atr / sweep_index /
#: planned_targets / session_* / pin_bar are honest shapes
#: with their own semantics, battery76).  A synonym twin
#: must AGREE with the trade it rides beside (or sit on its
#: scale/side where the honest field legitimately differs,
#: e.g. a buffered stop_loss); a contradictory or
#: foreign-scale twin refuses the whole fact set.
_GEOMETRY_SYNONYMS = {
    "directions": "direction", "directionvalue": "direction",
    "directionlabel": "direction", "side": "direction",
    "tradedirection": "direction",
    "orderdirection": "direction",
    "signaldirection": "direction",
    "accountdirection": "direction",
    "mydirection": "direction",
    "entryprice": "entry", "entryvalue": "entry",
    "entries": "entry", "entryref": "entry",
    "entrylevel": "entry", "fillprice": "entry",
    "openprice": "entry_scale",
    "stoploss": "stop", "stopprice": "stop",
    "stops": "stop", "sl": "stop", "brokerstop": "stop",
    "stoplevel": "stop", "stopvalue": "stop",
    "invalidations": "invalidation",
    "invalidationprice": "invalidation",
    "invalidationlevel": "invalidation",
    "takeprofit": "target", "targetprice": "target",
    "tp": "target", "tp1": "target", "tp1price": "target",
    "firsttarget": "target", "targetvalue": "target",
    "targetss": "targets", "takeprofits": "targets",
    "plannedtargets": "planned_targets",
    "scores": "score", "scorevalue": "score",
    # bar_index is NOT a signal-index twin (battery78):
    # honest per-clock evidence (owner_shape direction
    # alignment H4 bar 203 / M5 confirmation bar 9816
    # beside M15 signal bar 3274) dropped every candidate
    # at emission.  signal_index remains the twin.
    "signalindex": "index",
    "indexes": "index", "indices": "index",
    "entryzone": "zone", "zones": "zone",
    # Downstream-routed twins (round13): the runner/order
    # readers route on trade/order/position/signal side,
    # long_short/buy_sell and sl/tp/px price names, so a
    # contradictory one beside exact facts is a second
    # trade.  trigger_price is scale-judged (a trigger may
    # legitimately sit off the fill); bias stays honest
    # HTF evidence and is deliberately absent.
    "positionside": "direction", "orderside": "direction",
    "tradeside": "direction", "signalside": "direction",
    "longshort": "direction", "buysell": "direction",
    "entrypx": "entry", "fillpx": "entry",
    "triggerprice": "entry_scale",
    "slprice": "stop", "sllevel": "stop",
    "stoppx": "stop", "tpprice": "target",
    "targetpx": "target",
    "invalidationpx": "invalidation",
    # Compound price names (round14): stop_loss_price /
    # entry_point / execution_price beside exact facts is
    # a second trade description, not evidence.
    "stoplossprice": "stop", "stoplosslevel": "stop",
    "takeprofitprice": "target", "takeprofitlevel": "target",
    "targetlevel": "target", "entrypoint": "entry",
    "filllevel": "entry", "executionprice": "entry",
    "positiondirection": "direction",
    "directionsign": "direction", "sign": "direction",
    "polarity": "direction", "buyorsell": "direction",
    "slvalue": "stop", "tpvalue": "target",
    "invalidationpoint": "invalidation",
    "invalidationvalue": "invalidation",
    # Soft direction names: only a buy/sell/long/short
    # value is a direction claim ("action: close" and
    # "order_type: limit" stay honest producer facts).
    "action": "direction_soft",
    "ordertype": "direction_soft",
    "orderkind": "direction_soft",
    "tradeaction": "direction_soft",
}
# Reversed dress is the same twin (noitcerid / yrtne / pots).
_GEOMETRY_SYNONYMS.update({
    name[::-1]: canon
    for name, canon in list(_GEOMETRY_SYNONYMS.items())})
_GEOMETRY_SYNONYMS.update({
    "noitcerid": "direction", "yrtne": "entry",
    "pots": "stop", "tegrat": "target",
    "stegrat": "targets", "erocs": "score",
    "xedni": "index", "enoz": "zone",
    "noitadilavni": "invalidation"})
_GEOMETRY_CANON = frozenset({
    "direction", "entry", "stop", "invalidation", "target",
    "targets", "score", "index", "zone"})
_WRAPPER_KEYS = frozenset({
    "meta", "geometry", "execution", "setup", "signal",
    "trade", "order", "facts", "details",
    # Trade-describing containers (round14): a lone
    # direction inside payload/data/context is the trade
    # it describes, not a lone HTF leg (which stays
    # honest under leg/bias names).
    "payload", "data", "context", "orderpayload",
    "tradepayload", "signalpayload", "dispatch",
    "brokerorder", "mt5order", "routing", "params",
    "attributes", "properties", "record", "body",
    "content", "info"})


#: Captured canon/judges (round16): clearing the
#: synonym dict or injecting a permissive judge
#: before the call cannot mint a twin through.
_GEOMETRY_CAPTURED15 = (
    normalize_key,
    MappingProxyType(dict(_GEOMETRY_SYNONYMS)),
    _GEOMETRY_CANON, _WRAPPER_KEYS, _label_texts15,
    _readings15, _authority_readings15)


@_pinned_judge
def geometry_fact_twins_ok(facts, *, direction=0, entry=None,
                           invalidation=None, stop=None,
                           target=None, targets=None,
                           score=None, index=None,
                           _captured=None) -> bool:
    """No synonym/plural/compound/reversed or nested-wrapper
    geometry twin contradicts the trade (round12).

    Top-level exact keys are the caller's own validation;
    synonym twins beside them and canonical/synonym facts
    inside wrapper dicts (meta/geometry/execution={...})
    must agree with the declared direction/entry/stop/
    target/score/index.  A generic nested dict is scanned
    only when it carries two or more geometry facts (a
    lone nested leg direction is honest evidence; a nested
    direction+entry pair is a second trade description).
    Honest pins: sweep_index (causal, <= index), planned
    targets (ordered, ahead, on scale — the order path may
    plan a ladder the signal did not stamp), pin_bar and
    session_* names (not geometry vocabulary at all)."""
    if not isinstance(facts, dict):
        return False
    # Captured judges/vocab (play15c): a callback during
    # the plain copy / container extraction rebinding
    # module globals must not judge the remaining facts.
    (_normalize, _synonyms, _canon_set, _wrappers,
     _label_texts, _readings, _authority) = \
        _captured or _GEOMETRY_CAPTURED15
    # Snapshot first (round14): an evil dict answered
    # clean on the secret/keys reads and dissent on the
    # plain-copy read; judge one plain copy only.
    try:
        facts = _plain_copy_captured15(facts)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable facts
        return False
    d = _direction_of_captured15(direction) if direction else 0
    entry_f = _fin_pos_captured15(entry) if entry is not None else None
    inv_f = _fin_pos_captured15(invalidation) \
        if invalidation is not None else None
    _ = stop  # stop twins judge side/scale, not equality
    target_f = _fin_pos_captured15(target) if target is not None else None
    if target_f is None and type(targets) in (list, tuple) \
            and targets:
        target_f = _fin_pos_captured15(targets[0])
    target_list = None
    if type(targets) in (list, tuple):
        target_list = [_fin_pos_captured15(t) for t in targets]
        if any(t is None for t in target_list):
            target_list = None
    score_f = _fin_captured15(score) if score is not None else None
    index_i = _bar_index_captured15(index) if index is not None else None
    # Declared facts inside the payload itself anchor twins
    # when the caller has no signal geometry (geometry_facts_ok).
    if entry_f is None and "entry" in facts:
        entry_f = _fin_pos_captured15(facts.get("entry"))
    if d == 0 and "direction" in facts:
        d = _direction_of_captured15(facts.get("direction"))

    def _close(got, want):
        return got is not None and want is not None and \
            abs(got - want) <= 1e-6 * max(1.0, abs(want))

    def _on_scale(price):
        return price is not None and (entry_f is None or
                                      0.5 * entry_f <= price
                                      <= 2.0 * entry_f)

    def _value_ok(canon, value, strict=True):
        if value is None:
            # An absent leg (ladder tp1/planned target not
            # planned) claims no geometry; refusing it
            # dead-lived honest auction/session/reversion
            # emission (battery78).
            return True
        if canon in ("direction_soft", "direction"):
            if type(value) is str:
                text = value.strip().casefold()
                if canon == "direction" and text in (
                        "support", "resistance"):
                    # A zone's side (narrative HTF zone), not
                    # a trade direction claim (battery78).
                    return True
                sides = {"long": 1, "buy": 1, "short": -1,
                         "sell": -1}
                want = sides.get(text)
                if want is None:
                    # Encoded side value (play15c): chunked
                    # base64/hex, NATO, braille, base32hex
                    # or authority dress of sell/buy is the
                    # side it encodes.
                    for reading in _readings(value) | \
                            _authority(value):
                        want = sides.get(
                            reading.strip().casefold())
                        if want is not None:
                            break
                if canon == "direction_soft":
                    return want is None or d == 0 or want == d
                return want is not None and (d == 0
                                             or want == d)
            if canon == "direction_soft":
                return True
            got = _direction_of_captured15(value)
            return got != 0 and (d == 0 or got == d)
        if canon == "entry":
            got = _fin_pos_captured15(value)
            return _on_scale(got) and (
                entry_f is None or _close(got, entry_f))
        if canon == "entry_scale":
            return _on_scale(_fin_pos_captured15(value))
        if canon == "stop":
            got = _fin_pos_captured15(value)
            return _on_scale(got) and (
                entry_f is None or d == 0 or
                entry_f * 1e-9 < (entry_f - got) * d
                <= entry_f)
        if canon == "invalidation":
            got = _fin_pos_captured15(value)
            if not _on_scale(got):
                return False
            if inv_f is not None:
                return _close(got, inv_f)
            return entry_f is None or d == 0 or \
                entry_f * 1e-9 < (entry_f - got) * d \
                <= entry_f
        if canon == "target":
            # Label targets (battery78): rotation plans name
            # WHICH level ("poc" / "opposite_edge" /
            # "asia_mid" / "ib_mid"), not a price — reading
            # the label as a price twin dropped every
            # auction/mean-reversion/session emission.
            if type(value) is str and value.strip().casefold() \
                    in ("poc", "vah", "val", "opposite_edge",
                        "asia_mid", "ib_mid", "mid", "midpoint"):
                return True
            got = _fin_pos_captured15(value)
            if not _on_scale(got):
                return False
            if target_f is not None:
                return _close(got, target_f)
            return entry_f is None or d == 0 or \
                entry_f * 1e-9 < (got - entry_f) * d \
                <= entry_f
        if canon in ("targets", "planned_targets"):
            if type(value) not in (list, tuple) \
                    or len(value) > 32:
                return False
            vals = [_fin_pos_captured15(v) for v in value]
            if any(v is None or not _on_scale(v)
                   for v in vals):
                return False
            if entry_f is not None and d:
                dists = [(v - entry_f) * d for v in vals]
                if any(v <= entry_f * 1e-9 or v > entry_f
                       for v in dists) or \
                        dists != sorted(dists) or \
                        len(set(dists)) != len(dists):
                    return False
            if canon == "targets" and target_list:
                return len(vals) == len(target_list) and \
                    all(_close(g, w) for g, w in
                        zip(vals, target_list))
            return True
        if canon == "score":
            got = _fin_captured15(value)
            return got is not None and 0 <= got <= 100 and (
                not strict or score_f is None
                or _close(got, score_f))
        if canon == "index":
            got = _bar_index_captured15(value)
            return got is not None and (
                not strict or index_i is None
                or got == index_i)
        if canon == "zone":
            if value is None:
                return True  # unset runner zone, not a twin
            if isinstance(value, dict):
                # Honest producer zone dict (narrative
                # {"level": ..., "score": 80}): only
                # price-named values are geometry — a zone
                # score/bars count is not a foreign level
                # (battery78).  A foreign level refuses.
                named = [v for k, v in value.items()
                         if type(k) is str and (
                             k in ("level", "price", "top",
                                   "bottom", "high", "low",
                                   "mid", "wick", "edge",
                                   "extreme_price")
                             or k.endswith(("_level",
                                            "_price")))]
                if any(v is not None
                       and type(v) not in _EXACT_NUMBERS
                       for v in named):
                    return False
                prices = [_fin_pos_captured15(v) for v in named
                          if v is not None]
                return bool(prices) and all(
                    _on_scale(v) for v in prices)
            if type(value) not in (list, tuple) \
                    or len(value) != 2:
                return False
            zlo, zhi = _fin_pos_captured15(value[0]), _fin_pos_captured15(value[1])
            return zlo is not None and zhi is not None \
                and zlo <= zhi and _on_scale(zlo) \
                and _on_scale(zhi)
        return True

    def _scan(mapping, wrapper, depth, budget, top=False):
        if depth > 8 or budget[0] < 0:
            return False
        try:
            items = list(mapping.items())
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil facts
            return False
        if len(items) > 512:
            return False
        # Single pass (perf): normalize each key once.
        normed = []
        geo_keys = 0
        interesting = wrapper
        for key, value in items:
            if type(key) is str:
                norm = _normalize(key)
            elif isinstance(key, (bytes, bytearray, tuple,
                                  list, set, frozenset)) or \
                    hasattr(type(key), "__iter__"):
                # Container dress (play15c): stored texts
                # claim the identity; an ambiguous
                # container is never an honest extra.
                texts = _label_texts(key)
                if texts is None:
                    return False
                norm = None
                for text in texts:
                    got = _normalize(text)
                    if got in _canon_set or \
                            got in _synonyms or \
                            got in _wrappers:
                        norm = got
                        break
            else:
                norm = None
            normed.append((key, norm, value))
            if norm in _canon_set or norm in _synonyms:
                geo_keys += 1
            if norm in _synonyms or norm in _wrappers \
                    or norm in _canon_set or norm == "zone" \
                    or norm == "sweepindex" or \
                    isinstance(value, (dict, list, tuple)):
                interesting = True
        validate_here = wrapper or (geo_keys >= 2
                                    and not top)
        if not interesting and not validate_here:
            return True
        for key, norm, value in normed:
            budget[0] -= 1
            if budget[0] < 0:
                return False
            if norm is None:
                if isinstance(value, dict) and not _scan(
                        value, False, depth + 1, budget):
                    return False
                continue
            if norm == "sweepindex":
                got = _bar_index_captured15(value) \
                    if value is not None else None
                if value is not None and (got is None or
                                          (index_i is not None
                                           and got > index_i)):
                    return False
                continue
            canon = _synonyms.get(norm)
            strict = canon is not None or wrapper
            if canon is None and norm in _canon_set and (
                    validate_here or norm == "zone"
                    # Dressed canon (play15c): an encoded/
                    # authority/container direction beside
                    # the exact key is a twin to judge, not
                    # the caller's own exact fact.
                    or not (type(key) is str and key == norm)):
                canon = norm
            if canon is not None and not _value_ok(
                    canon, value, strict=strict):
                return False
            if isinstance(value, dict):
                if not _scan(value, norm in _wrappers,
                             depth + 1, budget):
                    return False
            elif type(value) in (list, tuple):
                for item in value[:512]:
                    if isinstance(item, dict) and not _scan(
                            item, norm in _wrappers,
                            depth + 1, budget):
                        return False
        return True

    return _scan(facts, False, 0, [2000], top=True)

#: Credential-shaped text must never ride a thesis/kind/
#: reason/context fact into the journal, or leak back out
#: through last_error and gate reasons (round10).  Detection
#: folds encodings/respellings first: "t%6fken=" and the
#: fullwidth spelling are the same credential key.
_SECRET_KEYS = frozenset({
    "token", "tokens", "accesstoken", "authtoken",
    "refreshtoken", "apitoken", "sessiontoken",
    "bearertoken", "apikey", "secret", "secrets",
    "secretkey", "clientsecret", "password", "passwords",
    "passphrase", "passcode", "passwd", "pwd",
    # Bare pass (play15c, after data15a): pass/pwd/passwd
    # labels carried the credential while password reset;
    # honest pass_rate / pwd_changed_at are different
    # folded names and survive (no generic pass prefix).
    "pass", "passvalue", "pwdvalue", "passwdvalue",
    "credential", "credentials", "privatekey",
    "accesskey", "authkey", "signingkey", "sessionid",
    "cookie", "authorization", "bearer", "mnemonic",
    "seedphrase",
    # Compound dress (census11a): pin_code / otp_code /
    # session_cookie / private_key_value / seed_phrase_value
    # / mnemonic_phrase carried credentials through state
    # import/export while token/password keys reset whole.
    "pin", "pincode", "otp", "otpcode", "totp",
    "sessioncookie", "cookievalue", "privatekeyvalue",
    "seedphrasevalue", "mnemonicphrase",
    # Plain-English synonyms (round12): seed/recovery/cvv/
    # iban/passphrase-plural family leaked through thesis,
    # facts and last_error while token/password reset.
    # Honest neighbours stand: pin_bar, seedling, pinned,
    # card, account and recovery_gap are not in this set
    # and no generic seed/recovery prefix match is used.
    "seed", "seeds", "seedvalue", "seeddata", "seedwords",
    "recovery", "recoverycode", "recoveryphrase",
    "recoverywords", "backupphrase", "backupcode",
    "cvv", "cvc", "iban", "ssn", "cardnumber",
    "accountnumber", "securitycode", "verificationcode",
    "verificationpin", "logincode", "onetimecode",
    "authcode", "accesscode", "jwt", "jwtvalue", "hmac",
    "hmacvalue", "hmacdata", "passphrases", "passcodes",
    "pincodes", "pinvalue", "otpvalue", "totpvalue",
    # Key-name synonyms (round13): the assignment text was
    # caught by the bare-key pattern, the fact KEY was not.
    # earner_key / margin / currency stay honest (no generic
    # key suffix match).
    "masterkey", "walletseed", "encryptionkey", "sshkey",
    "sessionkey", "consumerkey", "bearervalue", "authvalue",
    # Round14: 2fa/mfa/access-phrase family.
    "2fa", "mfa", "twofactor", "accessphrase",
    "authphrase", "loginphrase", "walletphrase",
})
_SECRET_RE = re.compile(
    # JSON/quoted/arrow/spaced-compound dress (play11a):
    # '"token": "..."', "token => ...", "api key: ...",
    # "session_id=...", "mnemonic: ..." are the credential
    # assignment they dress as.
    r"(?<![a-z0-9])[\"\']?(?:[a-z]+[_ -])?(?:tokens?|"
    r"api[_ -]?(?:key|token)|secrets?(?:[_ -]?key)?|"
    r"passwords?|passphrases?|passcodes?|passwd|pwd|"
    r"auth(?:[_ -]?token)?|credentials?|"
    r"private[_ -]?key|access[_ -]?(?:key|token)|"
    r"session[_ -]?(?:token|id|cookie)|"
    r"bearer(?:[_ -]?token)?|"
    r"authorization|cookie|mnemonic(?:[_ -]?phrase)?|"
    r"seed[_ -]?phrase|"
    r"client[_ -]?secret|otp(?:[_ -]?code)?|totp|"
    r"pin(?:[_ -]?code)?|one[_ -]?time[_ -]?password|"
    r"seed(?:[_ -]?(?:phrase|words|value|data))?|"
    r"recovery(?:[_ -]?(?:code|phrase|words))?|"
    r"backup[_ -]?(?:phrase|code)|cvv|cvc|iban|ssn|jwt|"
    r"hmac|card[_ -]?number|account[_ -]?number|"
    r"(?:login|verification|security|access|auth|"
    r"one[_ -]?time)[_ -]?code|"
    r"(?:2fa|mfa)(?:[_ -]?code)?|"
    r"(?:access|auth|login|wallet)[_ -]?phrase|"
    r"webhook[_ -]?secret)"
    r"(?:[_ -]?(?:value|key|token))?[\"\']?"
    r"\s*(?:=>|->|[:=;|>]|\s+(?:is|was)\s+)\s*[\"\']?"
    r"(?:bearer\s+|basic\s+)?[^\s\"\',}]{3,}"
    # Space-separated compound dress (census11a): "login
    # credentials X", "private key X", "seed phrase X",
    # "session cookie X", "pin code X" — honest prose
    # ("pin bar", "cookie cutter") carries no digit value.
    r"|(?<![a-z0-9])(?:(?:login|access|auth|refresh|api|"
    r"client|user|account)[_ -])?(?:credentials?|"
    r"private[_ -]?key|seed[_ -]?phrase|"
    r"mnemonic(?:[_ -]?phrase)?|"
    r"session[_ -]?cookie|pin[_ -]?code|otp[_ -]?code|"
    r"seed[_ -]?words|recovery[_ -]?(?:code|phrase|words)|"
    r"backup[_ -]?phrase|login[_ -]?code|"
    r"verification[_ -]?code|security[_ -]?code|"
    r"card[_ -]?number|account[_ -]?number|"
    r"one[_ -]?time[_ -]?(?:password|code))"
    r"\s+(?=[^\s]*\d)[a-z0-9._~+/=-]{6,}"
    # Split-token dress (census11a): to-ken= / tok_en= /
    # t o k e n = / pass-word= / secret-phrase= are the
    # credential assignment they split.
    r"|(?<![a-z0-9])(?:t[ _.-]?o[ _.-]?k[ _.-]?e[ _.-]?n|"
    r"p[ _.-]?a[ _.-]?s[ _.-]?s[ _.-]?w[ _.-]?o[ _.-]?r[ _.-]?d|"
    r"s[ _.-]?e[ _.-]?c[ _.-]?r[ _.-]?e[ _.-]?t)"
    r"(?:[_ -]?(?:value|key|token|phrase))?"
    r"\s*[:=]\s*[^\s\"\',}]{4,}"
    # Bare key with a long mixed value is a credential,
    # not a key level ("key level swept" stays honest).
    r"|(?<![a-z0-9])key\s*[:=]\s*"
    r"(?=[a-z0-9._~+/=-]*\d)(?=[a-z0-9._~+/=-]*[a-z])"
    r"[a-z0-9._~+/=-]{12,}"
    # Reversed key dress (census10a): nekot=... is token=...
    r"|(?<![a-z0-9])(?:nekot|drowssap|terces|esaphssap|"
    r"dees|yrevocer|vvc|nabi|laitnederc|cinomenm|eikooc)"
    r"\s*[:=]\s*[^\s\"\',}]{4,}"
    # Space-separated value with a digit in it: honest
    # prose ("token resistance") carries no digit value.
    r"|(?<![a-z0-9])(?:token|password|secret|passphrase|"
    r"passcode|seed|recovery|cvv|iban|jwt|hmac)"
    r"\s+(?=[^\s]*\d)[a-z0-9._~+/=-]{6,}"
    r"|(?<![a-z0-9])bearer\s+[a-z0-9._~+/=-]{4,}"
    r"|-----begin [a-z ]*private key-----"
    r"|\bgh[pousr]_[a-z0-9]{20,}\b"
    r"|\bgithub_pat_[a-z0-9_]{20,}\b"
    r"|\bsk-(?:ant-|proj-)?[a-z0-9_-]{20,}\b"
    r"|\b(?:ak|as)ia[0-9a-z]{16}\b"
    r"|\beyj[a-z0-9_-]{8,}\.[a-z0-9_-]{4,}\.[a-z0-9_-]{4,}\b"
    r"|\b\d{6,}:[a-z0-9_-]{30,}\b"
    r"|\bxox[baprs]-[a-z0-9-]{10,}\b"
    r"|\baiza[a-z0-9_-]{35}\b"
    r"|\b(?:hf|npm)_[a-z0-9]{20,}\b"
    r"|\bpypi-[a-z0-9_-]{16,}\b")
_BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{12,}")


def _folded_for_secret(text: str) -> str:
    if text.isascii() and not any(
            ch in text for ch in "%&\\") and not re.search(
            r"=[0-9a-fA-F]{2}", text):
        return text.casefold().translate(_LEET)
    folded = unicodedata.normalize(
        "NFKC", _untag(_decoded_text(text))).casefold()
    folded = folded.translate(_SMALL_CAPS).translate(_ENCLOSED)
    # Homoglyph / zero-width / combining dress (play11a):
    # "t\u043eken=", "tok\u200ben=" and "to\u0301ken=" are
    # token= wearing respelling the key fold already knew.
    folded = "".join(_CONFUSABLES.get(ch, ch)
                     for ch in folded)
    folded = unicodedata.normalize("NFKD", folded)
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch)
        not in ("Mn", "Cf", "Cc", "Cs") or ch in "\n\t")
    return folded.translate(_LEET)


def _blob_texts(raw: bytes):
    """Printable ASCII / UTF-16LE readings of decoded
    bytes (round14: a UTF-16 blob is the credential it
    encodes, in base64 or hex dress)."""
    out = []
    try:
        text = raw.decode("ascii", "strict")
        if text.isprintable():
            out.append(text)
    except UnicodeDecodeError:
        pass
    if len(raw) >= 4 and len(raw) % 2 == 0 \
            and raw[1::2].count(0) >= len(raw) // 4:
        try:
            text = raw.decode("utf-16le", "strict")
            if text.isprintable() and text not in out:
                out.append(text)
        except UnicodeDecodeError:
            pass
    return out


#: pass/pwd/passwd dress (play15c): "pass is <v>" /
#: "pwd: <v>" / "pass=<v>" / "pass_<v>" leaked through
#: the shared pattern, whose key list stops at
#: password/passwd with [:=].  The value floor (length
#: or a digit) keeps "pass rate rose" honest prose
#: intact, and honest pass_rate / pwd_changed_at /
#: pass_count assignments are sheltered by the
#: negative lookahead.
_PASS_DRESS_RE = re.compile(
    r"(?i)\b(passphrase|passwd|password|pass|pwd)(?![a-z])"
    r"(?:\s*(?:is|:|=)\s*"
    r"(?=[^\s\"\',}()\[\]<>]{4,})"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|\s+(?=[^\s\"\',}()\[\]<>]*[\d._~+/=-])"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|[-_](?!(?:rate|changed|count|length|policy|index|"
    r"age|updated|status)(?![a-z]))"
    r"(?=[^\s\"\',}()\[\]<>]{4,})"
    r"[^\s\"\',}()\[\]<>]{4,})")
_SECRET_STEMS15 = frozenset((
    "pass", "pwd", "passwd", "password", "passphrase",
    "passcode", "token", "secret", "credential",
    "credentials", "apikey", "sessionid", "cookie",
    "bearer", "otp", "pin", "jwt", "seed", "mnemonic"))


def _secret_key_dress_text(value, _nato=_NATO15,
                           _braille=_BRAILLE15,
                           _stems=_SECRET_STEMS15,
                           _readings=_readings15,
                           _authority=_authority_readings15):
    """Text with encoded secret-key dress spelled plain
    (play15c): chunked base64/hex, NATO, braille,
    base32hex or authority spelling of pass/token/...
    beside a value is the assignment it encodes."""
    if len(value) > 4096:
        return value
    out = value
    # Braille runs.
    def _braille_sub(m):
        letters = "".join(_braille.get(c, "")
                          for c in m.group(0))
        return letters if letters in _stems else m.group(0)
    out = re.sub(r"[⠁-⠵⠠][⠁-⠵⠠ _\-]*[⠁-⠵]",
                 _braille_sub, out)
    # NATO word sequences.
    nato_alt = "|".join(sorted(_nato, key=len, reverse=True))
    def _nato_sub(m):
        words = re.findall(r"[A-Za-z]+", m.group(0).casefold())
        letters = "".join(_nato[w] for w in words)
        return letters if letters in _stems else m.group(0)
    out = re.sub(
        r"(?i)(?<![A-Za-z])(?:(?:" + nato_alt
        + r")[ _\-])+(?:" + nato_alt + r")(?![A-Za-z])",
        _nato_sub, out)
    # Round16 dress: morse runs, punycode labels, framed
    # ascii85 and whole dressed label tokens (base85/uu/
    # rot13/caesar/atbash/reversed, transformed authority
    # beside the stem) spell the secret label plain.
    # Only a reading landing on a secret stem rewrites,
    # so pass_rate= / pwd_changed_at= stay honest.
    def _stem_of(label):
        if len(label) > 48:
            # Encoded authority+secret-stem label fits
            # here; longer is prose chunk, and judging
            # every chunk prefix of a description was
            # the secret_shaped perf blowup (play16).
            plain = re.sub(r"[^a-z]", "", label.casefold())
            return plain if plain in _stems else None
        for reading in _readings(label) | _authority(label):
            plain = re.sub(r"[^a-z]", "", reading.casefold())
            if plain in _stems:
                return plain
        plain = re.sub(r"[^a-z]", "", label.casefold())
        return plain if plain in _stems else None

    for reading, start, end in reversed(_morse_runs15(out)):
        if reading in _stems:
            out = out[:start] + reading + out[end:]

    def _puny_sub(m):
        stem = _stem_of(m.group(0))
        return stem if stem else m.group(0)
    out = re.sub(r"(?i)xn--[a-z0-9_-]+", _puny_sub, out)
    out = re.sub(r"<~[^~\s]+~>", _puny_sub, out)

    def _label_sub(m):
        token = m.group(0)
        core = token.rstrip(".;:!?")
        suffix = token[len(core):]
        # A uu/base85 label may itself carry = or :;
        # try the longest label first.
        for cut in range(len(core) - 1, 0, -1):
            if core[cut] in "=:" and cut + 1 < len(core):
                stem = _stem_of(core[:cut])
                if stem:
                    return stem + core[cut] \
                        + core[cut + 1:] + suffix
        stem = _stem_of(core)
        return stem + suffix if stem else token
    # Chunked secret label (round17): a comma/semi/pipe
    # chunked base64 token label assigned a value; the
    # label token regex below splits at the seam.
    def _chunk_label_sub(m):
        stem = _stem_of(m.group(1))
        return stem + "=" + m.group(2) if stem \
            else m.group(0)
    out = re.sub(
        r"([A-Za-z0-9+/=]{2,}(?:[,;|]"
        r"[A-Za-z0-9+/=]{2,})+)=([^\s\"\',}]{4,})",
        _chunk_label_sub, out)
    out = re.sub(r"[^\s\"',}]{4,}", _label_sub, out)
    # Chunked / single encoded tokens decoding to a stem.
    def _chunk_sub(m):
        text = m.group(0)
        if m.string[m.end():m.end() + 1] == "_" \
                or m.string[m.start() - 1:m.start()] == "_":
            # Part of a longer underscore label, judged
            # whole by _label_sub: rewriting the chunk
            # alone turned rot13 pass_rate into pass_engr
            # and flagged the honest counter (play16).
            return text
        parts = re.split(r"([ \t\r\n\-])", text)
        chunks = parts[::2]
        for k in range(len(chunks), 0, -1):
            prefix = "".join(parts[:2 * k - 1])
            if prefix.replace(" ", "").replace(
                    "-", "").isalpha() \
                    and len(prefix) > 24:
                # Plain prose chunk: a transformed
                # authority+stem squash fits in 24; longer
                # alpha prefixes are description words and
                # judging each was the import blowup.
                continue
            plain = _stem_of(prefix)
            if plain and not (
                    prefix[-1:] in ("=", ":")
                    and prefix[:-1].casefold() in _stems):
                # Plain stem + assignment separator is
                # already spelled plain; rewriting it
                # would eat the separator (play16 merge).
                return plain + "".join(parts[2 * k - 1:])
        return text
    out = re.sub(
        r"[A-Za-z0-9+/=]{2,}(?:[ \t\r\n\-]"
        r"[A-Za-z0-9+/=]{2,})+"
        r"|[A-Za-z0-9+/]{4,}={0,6}",
        _chunk_sub, out)
    return out


def _decoded_blobs(text: str):
    """Encoded blobs in text, decoded: an encoded
    credential assignment is the credential it encodes.
    Canonical re-encode only, so an honest long word
    decoding to gibberish invents nothing.  Round14:
    base85/ascii85, UTF-16 readings, reversed base64,
    and a decoy-blob flood no longer hides the real
    blob past the old 32-blob cap."""
    # Base85/ascii85 alphabets carry punctuation the
    # blob regex splits: judge whitespace tokens whole.
    for token in text.split()[:256]:
        token = token.strip("\"'`,;()[]{}<>")
        if len(token) < 12:
            continue
        # Round17: semi/pipe/mixed/strip-one-sep chunked
        # 85/uu payloads dechunk before decoding.
        for cand in [token] + list(_dechunk16(token)):
            for decoder, encoder in (
                    (base64.b85decode, base64.b85encode),
                    (base64.a85decode, base64.a85encode)):
                try:
                    raw = decoder(cand)
                except (binascii.Error, ValueError):
                    continue
                if encoder(raw).decode() != cand:
                    continue
                yield from _blob_texts(raw)
            try:
                raw = binascii.a2b_uu(cand)
            except (binascii.Error, ValueError):
                raw = b""
            if raw and len(raw) <= 45 and binascii.b2a_uu(
                    raw).decode().strip() == cand:
                yield from _blob_texts(raw)
    # Chunked dress (play15c): space/newline/tab/hyphen
    # split base64/hex/base32hex is the blob it chunks;
    # canonical re-encode + printable only.
    for seq in re.findall(
            r"[A-Za-z0-9+/=]{2,}(?:[ \t\r\n\-,;|]"
            r"[A-Za-z0-9+/=]{2,})+", text)[:64]:
        joined = re.sub(r"[ \t\r\n\-,;|]", "", seq)
        for reading in _readings15(joined):
            # Decodings shrink; rot13/caesar/atbash/reversed
            # readings are the same length as the joined
            # prose and are judged as dress elsewhere —
            # yielding all 25 shifts per prose chunk flooded
            # the secret budget and refused honest long
            # descriptions (play16 merge).
            if reading.isprintable() \
                    and 4 <= len(reading) < len(joined):
                yield reading
    for blob in _BLOB_RE.findall(text)[:256]:
        # Base32hex dress (play15c).
        if re.fullmatch(r"[0-9A-V]+={0,6}", blob) \
                and len(blob) % 8 == 0:
            try:
                raw_hex32 = base64.b32hexdecode(blob)
            except (binascii.Error, ValueError):
                raw_hex32 = None
            if raw_hex32 is not None and \
                    base64.b32hexencode(
                        raw_hex32).decode() == blob:
                yield from _blob_texts(raw_hex32)
        # Base32 dress (round13): canonical re-encode only.
        if re.fullmatch(r"[A-Z2-7]+={0,6}", blob) \
                and len(blob) % 8 == 0:
            try:
                raw32 = base64.b32decode(blob)
            except (binascii.Error, ValueError):
                raw32 = None
            if raw32 is not None and base64.b32encode(
                    raw32).decode() == blob:
                yield from _blob_texts(raw32)
        # Plain and reversed base64 (round14).
        for candidate in (blob, blob[::-1]):
            core = candidate.rstrip("=")
            if len(core) % 4 == 1:
                continue
            padded = core + "=" * (-len(core) % 4)
            for decoder, encoder in (
                    (base64.b64decode, base64.b64encode),
                    (base64.urlsafe_b64decode,
                     base64.urlsafe_b64encode)):
                try:
                    raw = decoder(padded, validate=False) \
                        if decoder is base64.b64decode \
                        else decoder(padded)
                except (binascii.Error, ValueError):
                    continue
                if encoder(raw).decode().rstrip("=") == core:
                    yield from _blob_texts(raw)
                    break
        if len(blob) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", blob):
            try:
                raw = bytes.fromhex(blob)
            except ValueError:
                continue
            yield from _blob_texts(raw)


def secret_shaped(value, _depth=0) -> bool:
    """True when text carries a credential-shaped value,
    in plain, synonym/plural/compound, small-caps,
    reversed or encoded dress (census10a)."""
    if type(value) is not str:
        return False
    # perf20b: the same fact strings are re-judged at
    # emission, snapshot and journal time on every scan;
    # the verdict is a pure function of (text, depth).
    if len(value) <= 1000 and type(_depth) is int:
        return _secret_shaped_cached(value, _depth)
    return _secret_shaped_uncached(value, _depth)


@lru_cache(maxsize=8192)
def _secret_shaped_cached(value: str, _depth: int) -> bool:
    return _secret_shaped_uncached(value, _depth)


#: Plain-phrase secrets (census12a): "recovery phrase
#: alpha bravo", "otp 123456", "card cvv 123", "the iban
#: DE89..." carry the credential with no assignment and
#: no digit-mixed value, so the folded patterns missed
#: them.  Judged on the plain text (the leet fold turns
#: digits into letters).  Honest neighbours stand: pin
#: bar, token_count=42, passcode pattern.
_PLAIN_SECRET_RE = re.compile(
    r"(?<![a-z0-9])(?:seed|recovery|mnemonic|backup)"
    r"[_ -]phrase\s+"
    r"(?!(?:pattern|setup|breakout|formation|structure)\b)"
    r"[a-z]{3,}"
    r"|(?<![a-z0-9])iban\s*[:=]?\s*[a-z]{2}[0-9]{2}"
    r"[a-z0-9]{4,}"
    r"|(?<![a-z0-9])(?:cvv|cvc)\s*[:=]?\s*[0-9]{3,4}\b"
    r"|(?<![a-z0-9])(?:otp|passcode|pin(?:[_ -]code)?)"
    r"\s*[:=]?\s*[0-9]{4,8}\b"
    r"|(?<![a-z0-9])(?:2fa|mfa)(?:[_ -]code)?\s+"
    r"(?=[^\s]*\d)[a-z0-9._~+/=-]{4,}"
    r"|(?<![a-z0-9])(?:access|auth|login)[_ -]phrase\s+"
    r"(?=[^\s]*\d)[a-z0-9._~+/=-]{6,}")


#: A redaction placeholder is the ABSENCE of a credential
#: (round13): "token=<redacted>" is honest journal text,
#: and safe_error_text's own "[redacted]" must not re-flag.
#: The placeholder is stripped and the REST judged, so a
#: real value beside it still leaks.
_REDACTED_RE = re.compile(
    r"<redacted>|\[redacted\]|\(redacted\)|\*{3,}|"
    r"\u2022{3,}", re.IGNORECASE)


def _secret_shaped_uncached(value, _depth=0,
                            _budget=None) -> bool:
    if _REDACTED_RE.search(value):
        value = _REDACTED_RE.sub("x", value)
    if _PLAIN_SECRET_RE.search(value.casefold()):
        return True
    # Perf17: mixed-seam / morse-bar / punycode secret
    # assignment in fact text.
    if _per17_bad(value, prose=True, secret_only=True):
        return True
    # Perf18: mixed-seam / chunk-reversed / transform-
    # of-encoded / codepoint secret assignment in
    # fact text.
    if _per18_bad(value, prose=True, secret_only=True):
        return True
    # Playbooks18 secret dress (see base).
    if _pla18_bad(value, prose=True, secret_only=True):
        return True
    # Playbooks19 secret dress (see base).
    if _pla19_bad(value, prose=True, secret_only=True):
        return True
    if _SECRET_RE.search(_folded_for_secret_captured15(value)):
        return True
    # pass/pwd/passwd + encoded secret-key dress
    # (play15c), judged on the plain-spelled reading.
    dressed = _secret_key_dress_text_captured15(value)
    for candidate in {value, dressed}:
        if _PASS_DRESS_RE.search(candidate):
            return True
        if candidate != value and (
                _PLAIN_SECRET_RE.search(candidate.casefold())
                or _SECRET_RE.search(
                    _folded_for_secret_captured15(candidate))):
            return True
    # Rot13 dress (round13): "gbxra=..." is token= rotated;
    # the key gate already knew rot13, the text gate did not.
    if value.isascii() and _depth == 0:
        rotated = codecs.encode(value, "rot_13")
        if _PLAIN_SECRET_RE.search(rotated.casefold()) \
                or _SECRET_RE.search(
                    _folded_for_secret_captured15(rotated)):
            return True
        # Octal escape dress (round14): r"\164oken=" is
        # "token="; CSS hex reads it differently, so the
        # octal reading is judged beside it.
        if "\\" in value:
            octal = re.sub(
                r"\\([0-7]{3})",
                lambda m: chr(int(m.group(1), 8)), value)
            if octal != value and (
                    _PLAIN_SECRET_RE.search(octal.casefold())
                    or _SECRET_RE.search(
                        _folded_for_secret_captured15(octal))):
                return True
    # Triple/quadruple base64 (round12): depth 4 is the
    # plain text under four encodings.  A shared node
    # budget bounds the decode tree: a flood of nested
    # blobs is refused, never an exponential scan.
    if _depth >= 4:
        return False
    if _budget is None:
        _budget = [128]
    for decoded in _decoded_blobs_captured15(value):
        _budget[0] -= 1
        if _budget[0] < 0:
            return True
        if _secret_shaped_uncached(decoded, _depth + 1,
                                   _budget):
            return True
    return False


@_pinned_judge
def secret_fact_key(key) -> bool:
    if type(key) is str and len(key) <= 256:
        return _secret_fact_key_cached(key)
    return _secret_fact_key_uncached(key)


@lru_cache(maxsize=8192)
def _secret_fact_key_cached(key: str) -> bool:
    return _secret_fact_key_uncached(key)


def _secret_fact_key_uncached(key) -> bool:
    if not isinstance(key, (str, bytes, bytearray)):
        # Container dress (play15c): stored texts claim
        # the identity; ambiguous refuses.
        if isinstance(key, (tuple, list, set, frozenset)) \
                or hasattr(type(key), "__iter__"):
            texts = _label_texts15_captured15(key)
            if texts is None:
                return True
            return any(_secret_fact_key_uncached(text)
                       for text in texts)
        return False
    norm = _normalize_key_captured15(key)
    if norm is None:
        return False
    if norm in _SECRET_KEYS:
        return True
    # Compound dress: auth_token_value / my_secret /
    # token_value are the credential key they compound.
    if norm != "secretary" and (
            norm.endswith(("token", "tokens", "secret",
                           "secrets", "password",
                           "passphrase", "credential",
                           "credentials", "cookie",
                           "privatekey", "seedphrase",
                           "mnemonic", "pincode",
                           "otpcode", "seedvalue",
                           "seeddata", "recoverycode",
                           "recoveryphrase", "cvv",
                           "iban", "jwtvalue",
                           "hmacvalue", "pinvalue",
                           "otpvalue", "passwd", "pwd"))
            or norm.startswith(("token", "secret",
                                "password", "passphrase",
                                "privatekey", "seedphrase",
                                "mnemonic", "sessioncookie",
                                "pincode", "otpcode",
                                "seedvalue", "seeddata",
                                "recoverycode",
                                "recoveryphrase",
                                "backupphrase",
                                "verificationcode",
                                "logincode", "2fa", "mfa",
                                "accessphrase"))):
        return True
    # Reversed / rot13 / encoded key dress.
    plain = str.__str__(key) if isinstance(key, str) else ""
    candidates = [plain[::-1],
                  codecs.encode(plain, "rot_13")
                  if plain.isascii() else ""]
    candidates.extend(_decoded_blobs_captured15(plain))
    return any(_normalize_key_captured15(c) in _SECRET_KEYS
               for c in candidates if c)


@_pinned_judge
def secret_free_facts(value, _depth=0, _budget=None) -> bool:
    """No credential key/value anywhere in a fact payload."""
    if _budget is None:
        _budget = [2000]
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 12:
        return False
    if type(value) is str:
        return not _secret_shaped_captured15(value) \
            and _format_text_ok_captured15(value) \
            and not _duplicate_json_keys_captured15(value)
    if type(value) in (bytes, bytearray):
        # A credential in bytes dress is the credential
        # (round11): decode strict or refuse unreadable.
        try:
            text = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return False
        return not _secret_shaped_captured15(text) \
            and _format_text_ok_captured15(text) \
            and not _duplicate_json_keys_captured15(text)
    if isinstance(value, dict):
        try:
            items = list(value.items())
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil facts
            return False
        def _entry_ok(k, v):
            # Honest counters stand (census12a):
            # token_count / fencing_token / session_id_count
            # wearing an exact bounded int is a counter,
            # not credential material; the same key
            # wearing a string is the credential.
            norm = _normalize_key_captured15(k)
            if norm is not None and type(v) is int \
                    and abs(v) <= 10 ** 15 and (
                        norm in ("tokencount",
                                 "fencingtoken",
                                 "pwdindex", "passindex",
                                 "pwdcount", "passcount")
                        or (norm.endswith("count")
                            and norm[:-5] in (
                                "token", "sessionid",
                                "session", "pin"))):
                return _secret_free_facts_captured15(
                    k, _depth + 1, _budget)
            return not _secret_fact_key_captured15(k) \
                and _secret_free_facts_captured15(
                    k, _depth + 1, _budget) \
                and _secret_free_facts_captured15(
                    v, _depth + 1, _budget)

        return all(_entry_ok(k, v) for k, v in items)
    if isinstance(value, (list, tuple, set, frozenset)):
        try:
            items = list(value)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil container
            return False
        return all(_secret_free_facts_captured15(v, _depth + 1, _budget)
                   for v in items)
    return True


def safe_echo(value) -> str:
    """A bounded, journal-safe echo of a claimed identity:
    honest short labels verbatim, anything else (secret,
    control text, unbounded) named unreadable, never leaked."""
    if type(value) is str and len(value) <= 32 \
            and _clean_text_captured15(value):
        return repr(value)
    return "'<unreadable>'"


def safe_error_text(exc) -> str:
    """Exception evidence for last_error/reasons: type name
    plus a single-line bounded message, credential-shaped
    messages redacted whole (round10)."""
    name = type(exc).__name__
    try:
        message = str(exc)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - hostile __str__
        return f"{name}: <unreadable>"
    if _secret_shaped_captured15(message):
        return f"{name}: [redacted]"
    message = "".join(
        ch if 32 <= ord(ch) != 127 else " "
        for ch in message)[:400]
    return f"{name}: {message}" if message else name


def format_text_ok(value) -> bool:
    """No bidi/format/line-separator/control dress in fact
    text (round13): a U+202E/U+2066/tag-char string rides
    the journal and visually rewrites the line around it,
    while clean_text only guarded kind/thesis/factors.
    Newline/tab ride (multiline assessment prose)."""
    return type(value) is str and all(
        ch in "\n\t" or unicodedata.category(ch)
        not in ("Cc", "Cf", "Zl", "Zp") for ch in value)


_DUP_YAML_KEYS = frozenset({
    "direction", "entry", "stop", "target", "targets",
    "invalidation", "score", "index", "symbol",
    "instrument", "timeframe", "token", "secret",
    "password", "side", "entryprice", "stoploss",
    "takeprofit", "kind", "session"})


def duplicate_json_keys(text) -> bool:
    """Object text carrying the same key twice: a payload
    describing two trades, every reader picking a
    different winner.  Respelled duplicates count (keys
    judged by normalized identity).  Round14 dress:
    embedded/leading-brace objects, JS bare keys,
    single quotes, trailing commas, comments, YAML
    identity keys, and long text past the old cap."""
    if type(text) is not str or len(text) > 1_000_000:
        return False
    # YAML identity-key duplicates (line dress).
    seen_yaml = set()
    for line in text.splitlines()[:512]:
        match = re.match(
            r"""\s*["']?([A-Za-z_][\w -]*)["']?\s*:\s+\S""",
            line)
        if match:
            norm = _normalize_key_captured15(match.group(1))
            if norm in _DUP_YAML_KEYS:
                if norm in seen_yaml:
                    return True
                seen_yaml.add(norm)
    if "{" not in text:
        return False

    def _pairs(pairs):
        norms = [_normalize_key_captured15(k) for k, _v in pairs]
        if len(set(norms)) != len(norms):
            raise ValueError("duplicate json key")
        return dict(pairs)

    decoder = json.JSONDecoder(object_pairs_hook=_pairs)
    starts = [i for i, ch in enumerate(text)
              if ch == "{"][:64]
    for start in starts:
        chunk = text[start:]
        candidates = [chunk]
        # Tolerant dress: comments, single quotes, bare
        # keys, trailing commas -> JSON shape, then the
        # same duplicate judgement.
        tolerant = re.sub(r"/\*.*?\*/", "", chunk,
                          flags=re.DOTALL)
        tolerant = tolerant.replace("'", '"')
        tolerant = re.sub(
            r'(?<![\w"])((?:[A-Za-z_][\w-]*))\s*:',
            r'"\1":', tolerant)
        tolerant = re.sub(r",\s*([}\]])", r"\1", tolerant)
        if tolerant != chunk:
            candidates.append(tolerant)
        for candidate in candidates:
            try:
                decoder.raw_decode(candidate)
            except ValueError as exc:
                if "duplicate json key" in str(exc):
                    return True
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
    return False


def clean_text(value, *, limit: int = 128) -> bool:
    """Exact bounded single-line text (kind/thesis/reason are
    journalled verbatim; a newline/control sequence injects
    fake journal lines, whitespace-only is no identity)."""
    return type(value) is str and bool(value.strip()) \
        and value == value.strip() and len(value) <= limit \
        and not _secret_shaped_captured15(value) \
        and not _duplicate_json_keys_captured15(value) \
        and all(unicodedata.category(ch) not in
                ("Cc", "Cf", "Zl", "Zp") for ch in value)


def _plain_copy(value, _seen=frozenset()):
    if isinstance(value, dict):
        if id(value) in _seen:
            # A cycle silently became {} (round13): declared
            # facts vanished while the candidate emitted.
            raise ValueError("cyclic fact data")
        seen = _seen | {id(value)}
        out = {}
        for k, v in value.items():
            plain_k = _plain_copy_captured15(k, seen)
            # Duplicate keys after plain normalization (an
            # EvilStr("direction") twin beside "direction")
            # collapse last-wins: the surviving fact is chosen
            # by insertion order, not by the producer.  Refuse
            # the whole fact set instead of picking a winner.
            try:
                duplicate = plain_k in out
            except TypeError:
                duplicate = False
            if duplicate:
                raise ValueError(
                    f"duplicate fact key {plain_k!r}")
            out[plain_k] = _plain_copy_captured15(v, seen)
        return out
    if isinstance(value, (set, frozenset)):
        try:
            return {_plain_copy_captured15(v, _seen) for v in value}
        except TypeError:
            return set(value)
    if isinstance(value, (list, tuple)):
        if id(value) in _seen:
            raise ValueError("cyclic fact data")
        seen = _seen | {id(value)}
        items = [_plain_copy_captured15(v, seen) for v in value]
        return items if isinstance(value, list) else tuple(items)
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    if hasattr(value, "__next__"):
        # An iterator fact is exhausted by its first reader;
        # the second reader sees different facts (base.py's
        # copy already refused this shape; this one aliased
        # the live generator into the gate's fact set).
        raise ValueError("iterator fact is not plain data")
    try:
        return copy.deepcopy(value)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - uncopyable rides by ref
        return value


def exact_int(value) -> int | None:
    """An exact integer (never bool/float/text), else None."""
    if type(value) not in _EXACT_INTS:
        return None
    return int(value)


def bar_index(value) -> int | None:
    """A non-negative exact bar index, else None."""
    out = _exact_int_captured15(value)
    return out if out is not None and 0 <= out <= 10 ** 7 else None


def fin(value) -> float | None:
    """An exact finite number (never bool/text), else None.
    A huge exact int (10**400) overflows float() —
    corrupt is absent, never a crash in the gate."""
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return None
    return out if math.isfinite(out) else None


def fin_pos(value) -> float | None:
    # Price floor (round13): a subnormal price (5e-324)
    # passed every relative-epsilon geometry check scaled
    # to itself; no gold price lives below 1e-12.
    out = _fin_captured15(value)
    return out if out is not None \
        and 1e-12 < out <= 10 ** 7 else None


def direction_of(value) -> int:
    """Exactly +1/-1 (int or exact float), else 0."""
    out = _fin_captured15(value)
    if out is None or out not in (1.0, -1.0):
        return 0
    return int(out)


@_pinned_composed({})
def context_of(signal, context) -> dict:
    """Setup facts: explicit context, else the signal's own
    live_context, else {} — a junk shape is absent, never a
    crash and never iterated as facts."""
    # Plain unaliased facts: a dict subclass lies per read and
    # caller mutation after the gate rewrites the setup.  An
    # evil dict (items() raises, duplicate normalized keys) is
    # absent facts, never a crash and never a picked winner.
    try:
        if isinstance(context, dict) and context:
            return _plain_copy_captured15(context)
        live = getattr(signal, "live_context", None)
        if isinstance(live, dict):
            return _plain_copy_captured15(live)
        return _plain_copy_captured15(context) \
            if isinstance(context, dict) else {}
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable facts absent
        return {}


def instrument_ok(ctx, instruments, label: str) -> tuple[bool, str]:
    try:
        instrument = getattr(ctx, "instrument", None)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil ctx absent
        instrument = None
    if not _clean_text_captured15(instrument) \
            or type(instruments) not in (tuple, list, set,
                                         frozenset) \
            or instrument not in [x for x in instruments
                                  if type(x) is str]:
        return False, (f"validated universe is {label}, "
                       f"got {_safe_echo_captured15(instrument)}")
    return True, ""


def frame_scale_ok(entry, df, index=None) -> bool:
    """Entry on the chart's own price scale (round10): a
    foreign-scale entry (1.08) stapled to a 3700 gold chart
    is coherent geometry for a different instrument.  The
    band is generous — half to twice the SIGNAL BAR's close
    (the frame median is only the no-index fallback) — so
    resting limits and gaps stay honest; only a different
    scale refuses.  Anchoring to the whole-frame median
    erased historical candidates whenever price had moved
    >2x across the frame (gold 2000 -> 4300: every old touch
    read "foreign") and judged a bar by future closes.  No
    readable close column is no scale anchor: refuse."""
    price = _fin_pos_captured15(entry)
    if price is None or df is None:
        return False
    try:
        closes = df["close"].to_numpy(dtype=float)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable chart
        return False
    try:
        finite = closes[np.isfinite(closes) & (closes > 0)]
        if not len(finite):
            return False
        if type(index) is int and 0 <= index < len(closes) \
                and math.isfinite(closes[index]) \
                and closes[index] > 0:
            median = float(closes[index])
        else:
            median = float(np.median(finite))
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001
        return False
    return math.isfinite(median) and median > 0 \
        and 0.5 * median <= price <= 2.0 * median


#: Dunders that answer per read / per copy after any finite
#: validation pass.  Plain-field producers (dataclasses,
#: SimpleNamespace) never define them in Python.
_LYING_DUNDERS = ("__getattr__", "__deepcopy__", "__copy__",
                  "__getstate__", "__setstate__")


def lying_dunders(cls) -> bool:
    """True when a class rewires attribute reads or copying
    (round10): a counter-flipping __getattribute__ passes a
    double-read snapshot, then answers the opposite trade
    downstream; a lying __deepcopy__ mints a different
    signal than the gate approved."""
    for klass in cls.__mro__:
        if klass in (object, SimpleNamespace):
            continue
        if "__getattribute__" in klass.__dict__ \
                or "__reduce__" in klass.__dict__ \
                or "__reduce_ex__" in klass.__dict__:
            return True
        if any(d in klass.__dict__ for d in _LYING_DUNDERS):
            return True
    return False


#: Signal attrs the gates read.  Read TWICE and compared: a
#: flipping property (direction +1 on the sanity read, -1 on
#: the band/downstream read) is a TOCTOU twin — each single
#: read looks coherent, the composed trade is the opposite
#: one.  Stable plain fields (every real producer) read equal.
_SIGNAL_ATTRS = ("direction", "index", "entry_ref",
                 "invalidation", "broker_stop", "targets",
                 "kind", "score", "atr", "timestamp",
                 "entry_zone", "factors", "live_context",
                 "sweep_index")
_SIGNAL_DEFAULTS = {"broker_stop": 0.0, "atr": 0.0,
                    "targets": None, "kind": None,
                    "timestamp": None, "entry_zone": None,
                    "factors": None, "live_context": None,
                    "sweep_index": None}


def _same_value(a, b) -> bool:
    if a is b:
        return True
    if type(a) in _EXACT_NUMBERS and type(b) in _EXACT_NUMBERS:
        fa, fb = _fin_captured15(a), _fin_captured15(b)
        return fa is not None and fa == fb
    if type(a) is not type(b):
        return False
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(
            _same_value_captured15(x, y) for x, y in zip(a, b))
    try:
        return bool(a == b)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - lying eq is not same
        return False


@_pinned_judge
def snapshot_signal(signal) -> dict | None:
    """One consistent read of a signal's gate attrs, or None
    when the signal answers differently per read (flipping
    property) or an attr read raises."""
    if signal is None or isinstance(
            signal, (str, bytes, dict, list, tuple)):
        return None
    if _lying_dunders_captured15(type(signal)):
        return None
    # A gate attr backed by a data descriptor (property) can
    # answer differently on every read AFTER any finite
    # double-read check — the gate approves one direction,
    # the executor reads the opposite (round8).  Real
    # producers carry plain fields; a descriptor-backed gate
    # attr is not a signal.
    for attr in _SIGNAL_ATTRS:
        for klass in type(signal).__mro__:
            if attr in klass.__dict__:
                descr = klass.__dict__[attr]
                # Non-data descriptors flip too (round13):
                # a bare __get__ answered +1 through the
                # gate and -1 downstream.  Slot storage
                # (member_descriptor) is a plain field.
                if type(descr).__name__ != "member_descriptor" \
                        and (hasattr(descr, "__get__")
                             or hasattr(descr, "__set__")
                             or isinstance(descr, property)):
                    return None
                break
    # Twin attrs beside the gate attrs (round12): a stored
    # directions/side/entry_price/noitcerid is a second
    # trade identity downstream readers may route on, while
    # the gate reads only the exact fields.  Honest stamps
    # stand exact (battery76): sweep_index, planned_targets,
    # pin_bar, session_* registry names and the order-path
    # stamps are producer fields, not twins.
    try:
        stored = list(vars(signal))
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - no vars, no twins
        stored = []
    # Class/slot/descriptor twins (round14): a class-level
    # side=-1, a __slots__ side, or a side property is a
    # second trade identity vars() never shows, while
    # downstream getattr(signal, "side") reads it whole.
    for klass in type(signal).__mro__:
        if klass in (object, SimpleNamespace):
            continue
        stored.extend(klass.__dict__)
        slots = klass.__dict__.get("__slots__", ())
        if type(slots) is str:
            stored.append(slots)
        elif type(slots) in (list, tuple):
            stored.extend(slots)
    for attr in stored:
        if type(attr) is not str or attr in _SIGNAL_ATTRS:
            continue
        norm = _normalize_key_captured15(attr)
        if norm in ("plannedtargets", "sweepindex",
                    "pinbar") or norm.startswith("session"):
            continue
        if norm in _GEOMETRY_SYNONYMS:
            return None
        # Dressed canon/secret twin (play15c): encoded/
        # authority direction/token attr beside the gate
        # fields is a second identity; exact producer
        # fields keep their standing.
        if attr != norm and (norm in _GEOMETRY_CANON
                             or norm in _SECRET_KEYS):
            return None
    snap = {}
    try:
        for attr in _SIGNAL_ATTRS:
            default = _SIGNAL_DEFAULTS.get(attr)
            first = getattr(signal, attr, default)
            second = getattr(signal, attr, default)
            if not _same_value_captured15(first, second):
                return None
            if isinstance(first, (list, tuple)):
                first = list(first)
            elif attr == "live_context" \
                    and isinstance(first, dict):
                # Plain unaliased facts (census10a): the
                # snapshot aliased the dict, so a check body
                # rewriting live_context in place poisoned
                # the facts the restore claimed to restore.
                first = _plain_copy_captured15(first)
            snap[attr] = first
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable signal absent
        return None
    return snap



def plain_stamp(value):
    """A stamp rebuilt as a plain datetime/date, else None.

    A datetime SUBCLASS overriding __le__/__eq__ answers True
    to every frame bound and bar equality — a future stamp
    wearing this bar's geometry (round8).  Rebuilding from
    the stored fields reads the value once, plainly.
    pd.Timestamp (a datetime subclass) rebuilds the same.
    Round13: the tzinfo is rebuilt too — an evil tzinfo
    whose utcoffset flips per read named a different
    instant at every comparison, and descriptor-backed
    fields flip the wall time itself."""
    if isinstance(value, datetime.datetime):
        exact = type(value) is datetime.datetime or (
            type(value).__name__ == "Timestamp"
            and type(value).__module__.startswith("pandas"))
        if not exact:
            for klass in type(value).__mro__:
                if klass in (datetime.datetime, datetime.date,
                             object):
                    continue
                if any(f in klass.__dict__ for f in (
                        "year", "month", "day", "hour",
                        "minute", "second", "microsecond",
                        "tzinfo", "fold")):
                    return None
        try:
            fields = (value.year, value.month, value.day,
                      value.hour, value.minute, value.second,
                      value.microsecond, value.fold)
            again = (value.year, value.month, value.day,
                     value.hour, value.minute, value.second,
                     value.microsecond, value.fold)
            if fields != again or any(
                    type(f) is not int for f in fields):
                return None
            tz = value.tzinfo
            if tz is None:
                plain_tz = None
            else:
                naive = datetime.datetime(*fields[:7])
                offset = tz.utcoffset(naive)
                if offset != tz.utcoffset(naive) \
                        or not isinstance(
                            offset, datetime.timedelta) \
                        or abs(offset) >= datetime.timedelta(
                            hours=24):
                    return None
                plain_tz = datetime.timezone(offset)
            return datetime.datetime(
                *fields[:7], tzinfo=plain_tz, fold=fields[7])
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk stamp absent
            return None
    if isinstance(value, datetime.date):
        try:
            fields = (value.year, value.month, value.day)
            if fields != (value.year, value.month, value.day) \
                    or any(type(f) is not int for f in fields):
                return None
            return datetime.date(*fields)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            return None
    return None


def stamp_in_frame(stamp, df) -> bool:
    """A signal stamp that names a bar inside the frame.

    Cross-TF producers stamp their own clock's bar (an M15
    signal checked against the H1 context frame), so equality
    with df.index[index] is NOT the contract — but a junk
    stamp, or one before the first / after the last bar, is a
    stale or future signal wearing this geometry (round7).
    An empty/unreadable/non-datetime frame cannot verify the
    stamp at all: unverifiable refuses, never passes
    (round8 — the old except-branch returned True)."""
    stamp = _plain_stamp_captured15(stamp)
    if stamp is None:
        return False
    try:
        index = df.index
        first, last = _plain_stamp_captured15(index[0]), _plain_stamp_captured15(index[-1])
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001
        return False
    if first is None or last is None:
        return False
    try:
        def _naive(v):
            return v.replace(tzinfo=None) \
                if isinstance(v, datetime.datetime) else v
        if isinstance(stamp, datetime.datetime) \
                and isinstance(first, datetime.datetime) \
                and (stamp.tzinfo is None) \
                != (first.tzinfo is None):
            stamp, first, last = (_naive(stamp), _naive(first),
                                  _naive(last))
        return first <= stamp <= last
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001
        return False


@_pinned_composed((False, "signal is not a signal"))
def signal_sane(signal, ctx=None) -> tuple[bool, str]:
    """The signal itself is a tradable shape: exact direction and
    bar, finite positive entry/invalidation on opposite sides of
    the trade, targets ahead, finite score/ATR.  ``ctx`` (when it
    carries a frame) bounds the signal bar to bars that exist —
    a future index is a different signal, not this one."""
    snap = _snapshot_signal_captured15(signal)
    if snap is None:
        return False, "signal is not a signal"
    try:
        instrument = getattr(ctx, "instrument", None) \
            if ctx is not None else None
        df = getattr(ctx, "df", None) \
            if ctx is not None else None
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil ctx absent
        return False, "context carries no instrument"
    if ctx is not None and not _clean_text_captured15(instrument):
        return False, "context carries no instrument"
    d = _direction_of_captured15(snap["direction"])
    if d == 0:
        return False, "signal direction degenerate"
    index = _bar_index_captured15(snap["index"])
    if index is None:
        return False, "signal bar degenerate"
    if snap["kind"] is not None and not _clean_text_captured15(snap["kind"]):
        # Kind absent stays readable here (older producers);
        # the owner band requires it.  A present-but-forged
        # kind (control/whitespace/subclass) refuses.
        return False, "signal kind unreadable"
    if df is not None:
        try:
            n = len(df)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - unreadable frame
            return False, "context frame unreadable"
        # An empty frame bounds every index out: ``if n and``
        # admitted a future bar against no chart at all.
        if index >= n:
            return False, "signal bar beyond available chart state"
        stamp = snap["timestamp"]
        if stamp is not None:
            # The stamp must name the signal bar: a future/junk
            # stamp stapled to an in-range index is a stale or
            # lookahead signal wearing this bar's geometry.
            try:
                bar_stamp = df.index[index]
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                bar_stamp = None
            if bar_stamp is not None and (
                    _plain_stamp_captured15(stamp) is None
                    or _plain_stamp_captured15(stamp)
                    != _plain_stamp_captured15(bar_stamp)):
                return False, "signal timestamp != signal bar"
    entry = _fin_pos_captured15(snap["entry_ref"])
    invalidation = _fin_pos_captured15(snap["invalidation"])
    if entry is None or invalidation is None:
        return False, "signal entry/invalidation unmeasured"
    risk = (entry - invalidation) * d
    if not math.isfinite(risk) or risk <= 0:
        return False, "invalidation on the wrong side of entry"
    if risk <= entry * 1e-9:
        return False, "epsilon risk (degenerate geometry)"
    if risk > entry:
        # Scale incoherence: a stop farther than the whole
        # entry price (short invalidation at 1e7) is a
        # wrong-scale/wrong-symbol level, not structure.
        return False, "signal risk beyond entry scale"
    broker_stop = snap["broker_stop"]
    # Exact unset only: an object whose __eq__ answers True to
    # 0 skipped this check while carrying a wrong-side stop.
    if broker_stop is not None and not (
            type(broker_stop) in _EXACT_NUMBERS
            and _fin_captured15(broker_stop) == 0.0):
        stop = _fin_pos_captured15(broker_stop)
        if stop is None or not math.isfinite((entry - stop) * d) \
                or (entry - stop) * d <= entry * 1e-9 \
                or (entry - stop) * d > entry:
            return False, "broker stop on the wrong side of entry"
    targets = snap["targets"]
    if targets is None:
        targets = []
    if type(targets) not in (list, tuple) or len(targets) > 32:
        return False, "signal targets degenerate"
    prev = entry
    for target in targets:
        value = _fin_pos_captured15(target)
        # A ladder climbs away from entry: unsorted/duplicate/
        # epsilon rungs double-bank one level or bank nothing;
        # a rung farther than the entry price is off-scale.
        if value is None \
                or not math.isfinite((value - prev) * d) \
                or (value - prev) * d <= entry * 1e-9 \
                or (value - entry) * d > entry:
            return False, "target not ahead of entry"
        prev = value
    score = _fin_captured15(snap["score"])
    if score is None or not 0 <= score <= 100 \
            or 0 < score <= 1e-9:
        return False, "signal score unmeasured"
    atr = _fin_captured15(snap["atr"])
    if atr is None or atr < 0 or atr > entry \
            or (0 < atr <= entry * 1e-9):
        # ATR larger than the price itself (or denormal) is a
        # wrong-scale volatility read; every ATR band built on
        # it is meaningless.  0 stays readable (unmeasured is
        # the owner band's refusal, not sanity's).
        return False, "signal ATR unmeasured"
    if df is not None and not _frame_scale_ok_captured15(
            entry, df, index=_bar_index_captured15(snap.get("index"))):
        # Foreign-scale entry on this chart (round10).
        return False, "signal entry off the chart scale"
    # The rest of the surface downstream reads (round10):
    # emission validated zone/factors/sweep/live facts, the
    # live gate did not — junk stapled there verified clean.
    zone = snap.get("entry_zone")
    zone_unset = zone is None or (
        type(zone) in (list, tuple) and len(zone) == 2
        and all(type(z) in _EXACT_NUMBERS and _fin_captured15(z) == 0.0
                for z in zone))
    if not zone_unset:
        if type(zone) not in (list, tuple) or len(zone) != 2:
            return False, "signal entry zone degenerate"
        zlo, zhi = _fin_pos_captured15(zone[0]), _fin_pos_captured15(zone[1])
        if zlo is None or zhi is None or zlo > zhi \
                or zhi - zlo > entry \
                or zlo < 0.5 * entry or zhi > 2.0 * entry:
            # A foreign-scale zone (1.08) stapled to a gold
            # entry is another instrument's geometry
            # (play11a); honest zones sit on entry scale.
            return False, "signal entry zone degenerate"
    factors = snap.get("factors")
    if factors is not None and (
            type(factors) not in (list, tuple)
            or len(factors) > 32
            or not all(_clean_text_captured15(f) for f in factors)):
        return False, "signal factors degenerate"
    sweep = snap.get("sweep_index")
    if sweep is not None:
        sweep_i = _bar_index_captured15(sweep)
        if sweep_i is None or sweep_i > index:
            return False, "signal sweep bar degenerate"
    live = snap.get("live_context")
    if live is not None:
        if not isinstance(live, dict) \
                or not _secret_free_facts_captured15(live) \
                or not _facts_keys_ok_captured15(
                    live, ("direction", "entry", "stop",
                           "invalidation", "target",
                           "targets")):
            return False, "signal live facts degenerate"
        if not _geometry_fact_twins_ok_captured15(
                live, direction=d, entry=entry,
                invalidation=invalidation,
                targets=targets if type(targets)
                in (list, tuple) else None,
                score=score, index=index):
            return False, "signal live facts twin geometry"
        try:
            live = _plain_copy_captured15(live)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            return False, "signal live facts degenerate"
        if "direction" in live and _direction_of_captured15(
                live.get("direction")) != d:
            return False, "signal live facts direction mismatch"
        for key, want in (("entry", entry),
                          ("invalidation", invalidation)):
            if key in live:
                got = _fin_pos_captured15(live.get(key))
                if got is None or abs(got - want) > \
                        1e-6 * max(1.0, abs(want)):
                    return False, \
                        "signal live facts geometry mismatch"
        if "stop" in live:
            # Live stop is the buffered broker stop: on the
            # loss side at/beyond invalidation, on entry
            # scale — never a foreign price (round11).
            live_stop = _fin_pos_captured15(live.get("stop"))
            if live_stop is None \
                    or (entry - live_stop) * d <= entry * 1e-9 \
                    or (entry - live_stop) * d > entry \
                    or (invalidation - live_stop) * d < \
                    -1e-6 * max(1.0, abs(invalidation)):
                return False, \
                    "signal live facts geometry mismatch"
        if "targets" in live:
            live_targets = live.get("targets")
            vals = [_fin_pos_captured15(v) for v in live_targets] \
                if type(live_targets) in (list, tuple) else []
            if type(live_targets) not in (list, tuple) \
                    or not vals or len(vals) > 32 \
                    or any(v is None for v in vals) \
                    or any((v - entry) * d <= entry * 1e-9
                           or (v - entry) * d > entry
                           for v in vals) \
                    or [(v - entry) * d for v in vals] != \
                    sorted((v - entry) * d for v in vals) \
                    or (targets and abs(
                        vals[0] - _fin_pos_captured15(targets[0]))
                        > 1e-6 * max(1.0, abs(vals[0]))):
                return False, \
                    "signal live facts geometry mismatch"
        if "target" in live and targets:
            got = _fin_pos_captured15(live.get("target"))
            want = _fin_pos_captured15(targets[0])
            if got is None or want is None or abs(got - want) \
                    > 1e-6 * max(1.0, abs(want)):
                return False, \
                    "signal live facts geometry mismatch"
    return True, ""


@_pinned_composed((False, "setup facts unreadable"))
def facts_match_signal(signal, context: dict,
                       direction_key: str = "direction"
                       ) -> tuple[bool, str]:
    """Context direction (when declared) is the signal's own —
    facts describing the opposite trade verify nothing."""
    if not isinstance(context, dict) \
            or type(direction_key) is not str:
        return False, "setup facts unreadable"
    # Snapshot first (round14 evil-dict TOCTOU): judge
    # one plain copy, never a dict that answers clean
    # on the secret read and dissent on the copy read.
    try:
        context = _plain_copy_captured15(context)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - duplicate keys refuse
        return False, "setup facts unreadable"
    if not _secret_free_facts_captured15(context):
        return False, "setup facts carry a credential"
    if not _facts_keys_ok_captured15(context, (direction_key,)):
        return False, "setup facts carry a respelled direction"
    snap = _snapshot_signal_captured15(signal) if signal is not None \
        else None
    if signal is not None and snap is None:
        return False, "setup facts direction != signal direction"
    _sig_d = _direction_of_captured15(snap.get("direction")) \
        if snap else 0
    _sig_entry = _fin_pos_captured15(snap.get("entry_ref")) if snap \
        else None
    if not _geometry_fact_twins_ok_captured15(
            context, direction=_sig_d, entry=_sig_entry):
        return False, "setup facts carry twin geometry"
    if direction_key in context:
        d = _direction_of_captured15(context.get(direction_key))
        if d == 0 or d != _sig_d:
            return False, "setup facts direction != signal direction"
    return True, ""


@_pinned_composed((False, "setup facts unreadable"))
def geometry_facts_ok(context: dict, direction: int
                      ) -> tuple[bool, str]:
    """Entry/stop/invalidation/target facts (when declared) are
    exact finite positive prices on the trade's sides.  A fact
    set describing wrong-side geometry verifies nothing, however
    clean its indices look."""
    if not isinstance(context, dict):
        return False, "setup facts unreadable"
    try:
        context = _plain_copy_captured15(context)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - duplicate keys refuse
        return False, "setup facts unreadable"
    if not _secret_free_facts_captured15(context):
        return False, "setup facts carry a credential"
    if not _facts_keys_ok_captured15(
            context, ("entry", "stop", "invalidation",
                      "target", "targets", "direction")):
        return False, "setup facts carry respelled geometry"
    d = _direction_of_captured15(direction)
    if d == 0:
        return False, "setup facts direction degenerate"
    entry = _fin_pos_captured15(context.get("entry")) \
        if "entry" in context else None
    if "entry" in context and entry is None:
        return False, "entry fact degenerate"
    if entry is None and any(
            key in context
            for key in ("stop", "invalidation", "target",
                        "targets")):
        # A stop/target with no entry fact has no verifiable
        # side: wrong-side geometry verified clean (round8).
        return False, "geometry facts carry no entry"
    if not _geometry_fact_twins_ok_captured15(
            context, direction=d, entry=entry,
            invalidation=_fin_pos_captured15(context.get("invalidation"))
            if "invalidation" in context else None,
            target=_fin_pos_captured15(context.get("target"))
            if "target" in context else None,
            targets=context.get("targets")
            if type(context.get("targets"))
            in (list, tuple) else None):
        return False, "setup facts carry twin geometry"
    for key in ("stop", "invalidation"):
        if key in context:
            value = _fin_pos_captured15(context.get(key))
            if value is None:
                return False, f"{key} fact degenerate"
            if entry is not None and (
                    not math.isfinite((entry - value) * d)
                    or (entry - value) * d <= entry * 1e-9
                    or (entry - value) * d > entry):
                return False, f"{key} on the wrong side of entry"
    if "target" in context:
        value = _fin_pos_captured15(context.get("target"))
        if value is None:
            return False, "target fact degenerate"
        if entry is not None and (
                not math.isfinite((value - entry) * d)
                or (value - entry) * d <= entry * 1e-9
                or (value - entry) * d > entry):
            return False, "target not ahead of entry"
    if "targets" in context:
        # The plural ladder is geometry too (round10): a
        # wrong-side rung verified clean beside a sound
        # singular target.
        raw = context.get("targets")
        if type(raw) not in (list, tuple) or len(raw) > 32:
            return False, "targets fact degenerate"
        prev = entry
        for rung in raw:
            value = _fin_pos_captured15(rung)
            if value is None or prev is None \
                    or not math.isfinite((value - prev) * d) \
                    or (value - prev) * d <= entry * 1e-9 \
                    or (value - entry) * d > entry:
                return False, "target not ahead of entry"
            prev = value
    return True, ""


@_pinned_judge
def append_unique_setup(out: list, setup: dict) -> bool:
    """Append a setup unless this bar already emitted the same
    trade (same direction + entry).  Multiple pending records
    for one level (three sweeps of one Asia edge, two false
    breaks of one swing) confirming/retesting on the same bar
    are ONE trade — emitting each triple-counts R in batch and
    stacks duplicate live signals.  First record wins."""
    if type(out) is not list or not isinstance(setup, dict):
        return False
    try:
        setup = _plain_copy_captured15(setup)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - duplicate keys refuse
        return False
    if not _secret_free_facts_captured15(setup):
        return False
    if not _facts_keys_ok_captured15(
            setup, ("direction", "entry", "stop",
                    "invalidation", "target", "targets")):
        return False
    if not _geometry_fact_twins_ok_captured15(
            setup,
            direction=_direction_of_captured15(setup.get("direction")),
            entry=_fin_pos_captured15(setup.get("entry")),
            invalidation=_fin_pos_captured15(setup.get("invalidation"))
            if "invalidation" in setup else None,
            target=_fin_pos_captured15(setup.get("target"))
            if "target" in setup else None,
            targets=setup.get("targets")
            if type(setup.get("targets"))
            in (list, tuple) else None):
        return False
    # One level, one trade per bar (battery78): distinct
    # stop/target from distinct sweep records of the SAME
    # level is the same retest counted again — widening
    # this key to stop/target (round12) triple-counted
    # judas/turtle/trap candidates.  Distinct kind/fill
    # stays distinct at the emission dedupe layer, where
    # kind is a real field.
    def _setup_key(item):
        return (_direction_of_captured15(item.get("direction")),
                _fin_pos_captured15(item.get("entry")))
    key = _setup_key(setup)
    if key[0] == 0 or key[1] is None:
        return False
    for existing in out:
        if not isinstance(existing, dict):
            continue
        try:
            # battery91: _plain_copy reads stored items, so a
            # dict subclass whose get() raises (unreadable to
            # every downstream consumer) looked like an empty
            # record and the duplicate check waved it past.
            existing.get("direction")
            existing.get("entry")
            # Snapshot the kept record too (round14): an
            # evil dict's get() answered a different trade
            # on the dedupe read than downstream reads.
            existing_plain = _plain_copy_captured15(existing)
            if not _secret_free_facts_captured15(existing_plain):
                return False
            existing_key = _setup_key(existing_plain)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil record refuses
            return False
        if existing_key == key:
            return False
    out.append(setup)
    return True


#: Frame-meta identity (round14): producer frames carry
#: df.attrs symbol/timeframe (mt5_export) and sometimes
#: symbol/timeframe columns.  A meta claim naming a
#: foreign instrument or a different clock beside a gold
#: ctx is dissent the scan must not mint through, in
#: dressed key/value spelling alike.  Honest feed/stamp
#: attrs and gold symbol spellings stand.
_SYMBOL_KEYS = frozenset({
    "symbol", "instrument", "ticker", "asset", "pair"})
_TF_KEYS = frozenset({
    "timeframe", "tf", "interval", "period"})
_TF_VOCAB = frozenset({
    "M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1",
    "MN1"})


def _tf_norm(value, _small=_SMALL_CAPS,
             _enclosed=_ENCLOSED, _conf=_CONFUSABLES):
    """Timeframe claim identity: digits are identity
    here (the leet fold would read M5 as "ms"), dressed
    spelling still folds."""
    if type(value) is not str:
        return None
    text = unicodedata.normalize(
        "NFKC", _untag(_decoded_text(value))).casefold()
    text = text.translate(_small).translate(_enclosed)
    text = "".join(_conf.get(ch, ch) for ch in text)
    return "".join(ch for ch in text if ch.isalnum()).upper()


_TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30,
               "H1": 60, "H4": 240, "D1": 1440}
_DIGIT_WORDS15 = MappingProxyType({
    "zero": "0", "one": "1", "two": "2", "three": "3",
    "four": "4", "five": "5", "fifteen": "15",
    "thirty": "30"})


def _claim_readings15(value, _nato=_NATO15,
                      _braille=_BRAILLE15,
                      _digits=_DIGIT_WORDS15,
                      _readings=_readings15,
                      _authority=_authority_readings15,
                      _authority_words=_AUTHORITY15,
                      _spellings=_AUTHORITY_SPELLINGS15,
                      _morse=_MORSE15):
    """Plain readings of a symbol/timeframe claim value
    in encoded dress (play15c), NATO/braille digit
    forms included ("hotel one" / braille H1).  Round16:
    authority/transformed-authority dress beside the
    claim (official_M5 / approved_xauusd) and morse +
    digit-word clocks ("-- five") read as the claim."""
    out = set(_readings(value)) | set(_authority(value))
    remainders = []
    for match in re.finditer(r"[^\s_]+", value):
        if match.group(0).casefold() in _spellings:
            remainders.append(
                value[:match.start()] + value[match.end():])
    low = value.strip().casefold()
    for word in _authority_words:
        if low.startswith(word) and len(low) > len(word):
            remainders.append(value.strip()[len(word):])
        if low.endswith(word) and len(low) > len(word):
            remainders.append(value.strip()[:-len(word)])
    for reading, start, end in (
            _morse_runs15(value) + _nato_runs15(value, _nato)):
        if reading in _authority_words:
            remainders.append(value[:start] + value[end:])
    for remainder in remainders:
        remainder = remainder.strip(" _-")
        if remainder:
            out.add(remainder)
            out |= _readings(remainder)
    parts = [t for t in re.split(r"[\s/|]+", value) if t]
    if len(parts) >= 2 and any(t in _morse for t in parts):
        letters, ok = [], True
        for part in parts:
            low_part = part.casefold()
            if part in _morse:
                letters.append(_morse[part])
            elif low_part in _digits:
                letters.append(_digits[low_part])
            elif low_part in _nato:
                letters.append(_nato[low_part])
            else:
                ok = False
                break
        if ok:
            out.add("".join(letters))
    tokens = [t.casefold() for t in
              re.split(r"[^A-Za-z]+", value) if t]
    if len(tokens) >= 2 and all(
            t in _nato or t in _digits for t in tokens):
        out.add("".join(_nato.get(t) or _digits[t]
                        for t in tokens))
    if any(c in _braille for c in value):
        letters = [_braille[c] for c in value
                   if c in _braille]
        if len(letters) >= 2:
            # Braille a-j double as digits 1-0 after a
            # letter: H + a is H1, M + e is M5.
            digit = {c: str((i + 1) % 10) for i, c in
                     enumerate("abcdefghij")}
            out.add(letters[0] + "".join(
                digit.get(c, c) for c in letters[1:]))
    return out


def _gold_symbol(value) -> bool:
    if type(value) is not str:
        return False
    norm = _normalize_key_captured15(value)
    if bool(norm) and (
            norm.startswith(("xauusd", "gold"))
            or norm in ("xau", "gcf", "gc")):
        return True
    # Encoded claim value (play15c): decoded gold is
    # gold, decoded foreign is foreign; plain foreign
    # already refused above.
    for reading in _claim_readings15_captured15(value):
        got = _normalize_key_captured15(reading)
        if got and (got.startswith(("xauusd", "gold"))
                    or got in ("xau", "gcf", "gc")):
            return True
    return False


def _tf_claim_ok(value, tf) -> bool:
    if tf is None:
        return True
    want = _tf_norm_captured15(tf)
    if type(value) is str:
        norm = _tf_norm_captured15(value)
        if norm in _TF_VOCAB:
            return norm == want
        # Encoded wrong-clock claim (play15c) is the
        # clock it encodes, not honest junk text.
        clocks = {_tf_norm_captured15(reading)
                  for reading in
                  _claim_readings15_captured15(value)}
        clocks &= _TF_VOCAB
        if clocks:
            return clocks == {want}
        return True
    if type(value) is int and type(tf) is str:
        return _TF_MINUTES.get(tf) in (None, value)
    return False


@_pinned_judge
def frame_meta_ok(df, tf=None) -> bool:
    """No foreign symbol / wrong-clock claim in frame
    attrs or symbol/timeframe columns, in encoded/
    authority/container dress alike (play15c)."""
    _normalize = _normalize_key_captured15
    _symbol_keys = _SYMBOL_KEYS
    _tf_keys = _TF_KEYS
    _label_texts = _label_texts15_captured15
    _secret_key = _secret_fact_key_captured15
    _secret_shaped = _secret_shaped_captured15
    _secret_free = _secret_free_facts_captured15

    def _key_norms(key):
        if isinstance(key, str):
            return [_normalize(str.__str__(key))]
        if isinstance(key, (bytes, bytearray, tuple, list,
                            set, frozenset)) or \
                hasattr(type(key), "__iter__"):
            texts = _label_texts(key)
            if texts is None:
                return None
            return [_normalize(text) for text in texts]
        return []

    try:
        attrs = getattr(df, "attrs", None)
        if isinstance(attrs, dict):
            for key, value in list(attrs.items())[:64]:
                norms = _key_norms(key)
                if norms is None:
                    return False
                if _secret_key(key):
                    return False
                if any(n in _symbol_keys for n in norms) \
                        and not _gold_symbol_captured15(value):
                    return False
                if any(n in _tf_keys for n in norms) \
                        and not _tf_claim_ok_captured15(value, tf):
                    return False
                if type(value) is str and len(value) <= 512 \
                        and _secret_shaped(value):
                    return False
                if isinstance(value, (dict, list, tuple,
                                      set, frozenset)) and \
                        not _secret_free(value):
                    return False
        columns = list(getattr(df, "columns", []))
        for col in columns:
            norms = _key_norms(col)
            if norms is None:
                return False
            if _secret_key(col):
                return False
            symbol = any(n in _symbol_keys for n in norms)
            clock = any(n in _tf_keys for n in norms)
            if not symbol and not clock:
                continue
            values = df[col].tolist()
            for value in values[:100000]:
                if value is None:
                    continue
                if symbol and not _gold_symbol_captured15(value):
                    return False
                if clock and not _tf_claim_ok_captured15(value, tf):
                    return False
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable meta
        return False
    return True


def scale_coherent(anchor, values) -> bool:
    """Every value on the anchor's price scale (half to
    twice): a foreign-scale threaded frame beside a gold
    scan is a different instrument voting (round14)."""
    anchor_f = _fin_pos_captured15(anchor)
    if anchor_f is None:
        return False
    for value in values:
        got = _fin_pos_captured15(value)
        if got is None or not 0.5 * anchor_f <= got \
                <= 2.0 * anchor_f:
            return False
    return True


#: Captured judges (round16): composed gates call these
#: originals, so an injected permissive judge/canon
#: rebound in the module namespace cannot mint through
#: them; a callback rebinding a capture itself is
#: pinned, restored and refused by _pinned_judge.
_normalize_key_captured15 = normalize_key
_secret_shaped_captured15 = secret_shaped
_secret_fact_key_captured15 = secret_fact_key
_secret_free_facts_captured15 = secret_free_facts
_clean_text_captured15 = clean_text
_duplicate_json_keys_captured15 = duplicate_json_keys
_format_text_ok_captured15 = format_text_ok
_facts_keys_ok_captured15 = facts_keys_ok
_geometry_fact_twins_ok_captured15 = geometry_fact_twins_ok
_snapshot_signal_captured15 = snapshot_signal
_safe_error_text_captured15 = safe_error_text
_frame_meta_ok_captured15 = frame_meta_ok
_signal_sane_captured15 = signal_sane
_geometry_facts_ok_captured15 = geometry_facts_ok
_facts_match_signal_captured15 = facts_match_signal
_append_unique_setup_captured15 = append_unique_setup
_plain_copy_captured15 = _plain_copy
_decoded_blobs_captured15 = _decoded_blobs
_secret_key_dress_text_captured15 = _secret_key_dress_text
_folded_for_secret_captured15 = _folded_for_secret
_fin_pos_captured15 = fin_pos
_direction_of_captured15 = direction_of
_bar_index_captured15 = bar_index
_exact_int_captured15 = exact_int
_plain_stamp_captured15 = plain_stamp
_frame_scale_ok_captured15 = frame_scale_ok
_context_of_captured15 = context_of
_lying_dunders_captured15 = lying_dunders
_same_value_captured15 = _same_value
_label_texts15_captured15 = _label_texts15
_claim_readings15_captured15 = _claim_readings15
_gold_symbol_captured15 = _gold_symbol
_tf_claim_ok_captured15 = _tf_claim_ok
_tf_norm_captured15 = _tf_norm
_instrument_ok_captured15 = instrument_ok
_safe_echo_captured15 = safe_echo
_fin_captured15 = fin
