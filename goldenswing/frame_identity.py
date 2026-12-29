"""Content identity for frame caches (cache-identity lane
2026-12-13).

The recycling class: a cache keyed by ``id(df)`` serves a dead
frame's data to a new frame that recycled the id; a cache keyed
by a weak fingerprint (length + last stamp / edge prices) serves
one frame's data to a different frame that shares the edges —
same length and last bar, different interior (a revised forming
bar, corrected history, another symbol on the same clock).  Both
shapes shipped live (OB frame cache, scan-states, market-states,
unregistered reads, census, FrameAtr).

The seam: a cache key is a content hash of exactly what the
cached value was computed from — index, column names/dtypes and
values.  A hit is then exact by construction: any bar revised,
appended or swapped changes the key.  Unhashable input returns
None and the caller must not cache (compute fresh), never a
shared fallback key.

Hashing is O(n) vectorized bytes — milliseconds on live-sized
frames, against featurization/prep costs orders larger.  Where a
per-bar caller needs O(1) (FrameAtr), identity with a strong
reference is the fast path and this hash is the identity-miss
path; never id() alone.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import html
import quopri
import re
import unicodedata
import urllib.parse
from types import MappingProxyType as _MappingProxy

import numpy as np
import pandas as pd

# Identity-name folding (data14c): a column/key spelled with
# Cyrillic/Greek confusables, invisible format chars, or an
# encoded (hex/base64/rot13/reversed) spelling of a bar, claim
# or secret name is that name wearing dress — beside the honest
# spelling it is a second dissenting voice, never metadata.
_CONFUSABLES = _MappingProxy({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w", "\u00e0": "a", "\u00e1": "a",
    "\u00e8": "e", "\u00e9": "e", "\u00ec": "i", "\u00ed": "i",
    "\u00f2": "o", "\u00f3": "o", "\u00f9": "u", "\u00fa": "u",
})

#: Bar-column identity vocabulary: synonyms fold to the bar
#: they claim, so "adjclose"/"last" beside "close" is one
#: identity spoken twice.
BAR_IDENTITY = _MappingProxy({
    "open": "open", "o": "open", "opens": "open",
    "opening": "open", "closing": "close",
    "highest": "high", "lowest": "low",
    "openprice": "open", "firstprice": "open",
    "high": "high", "h": "high", "highprice": "high",
    "low": "low", "l": "low", "lowprice": "low",
    "close": "close", "c": "close", "closes": "close",
    "closeprice": "close", "adjclose": "close",
    "adjustedclose": "close", "last": "close",
    "lastprice": "close", "price": "close",
    "volume": "volume", "v": "volume", "vol": "volume",
})

#: Secret-bearing column names (exact folded identity only:
#: honest token_count / fencing_token / session_name are not
#: secrets and survive).
SECRET_IDENTITY = frozenset({
    "token", "secret", "apikey", "apisecret", "password",
    "passwd", "privatekey", "credential", "credentials",
    "auth", "authorization", "cookie", "sessiontoken",
    "accesstoken", "refreshtoken", "seedphrase", "mnemonic",
    "bearertoken", "clientsecret",
    # perf24a synonyms: these minted cache keys beside honest
    # bars (secret column cached under a content key).
    "secretkey", "apitoken", "authtoken", "sessionid", "pwd",
    "passphrase", "seed", "passwordhash", "setcookie",
    # data15c pass/pwd dress: bare pass/passcode/pwd_value
    # minted keys beside honest bars; pass_rate/pwd_index
    # telemetry is a different folded name and survives.
    "pass", "passcode", "pwdvalue",
})

#: Identity-claim column names judged wherever they appear.
CLAIM_IDENTITY = frozenset({
    "symbol", "instrument", "ticker", "currency", "units",
    "unit", "timezone", "tz",
})


def fold_identity_name(name, _confusables=_CONFUSABLES) -> str:
    """Confusable/invisible/separator-folded plain name."""
    if type(name) is not str:
        return ""
    text = unicodedata.normalize("NFKC", name)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) != "Cf")
    text = "".join(_confusables.get(ch, ch) for ch in text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text
                   if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", text.casefold())


_MORSE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z",
    ".----": "1", "..---": "2", "...--": "3", "....-": "4",
    ".....": "5", "-....": "6", "--...": "7", "---..": "8",
    "----.": "9", "-----": "0"}



# Round15 dress (data15c audit): chunked base64/hex, NATO,
# braille and base32hex spellings, and forged-authority
# twins composed with them, mint no identity.  Authority
# only over a dissent stem (official_volume stays honest).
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
    # Round16 synonyms (data16c).
    "approved", "validated", "authorised", "authorized",
    "attested", "endorsed", "sanctioned", "legitimate",
    "legit", "officially",
    # Perf16 synonyms: accredited/vetted/proven twins
    # minted frame keys beside honest bars.
    "accredited", "vetted", "proven",
    # Round17 synonyms (data17): accepted/ratified/
    # licensed/registered/notarized/witnessed/sealed/
    # stamped close claims the same forged authority.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "confirmed",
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
    "instrument", "ticker", "pair", "currency", "units",
    "unit", "timezone", "tz", "complete", "forming",
    "tradeable", "tradable", "token", "password",
    "passwd", "pwd", "pass", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "sessionid", "authorization", "bearer", "cookie",
    "otp", "pin", "jwt", "time", "timestamp", "spread"))
_CHUNK_SEPS15 = " \t\r\n-_./:;|,"


# Round16 dress (data16c): uu/punycode twins, morse runs
# with any separator, transformed/encoded/spelled
# authority.  Canonical re-encode only; honest IDN names
# (xn--mnchen-3ya) skeleton to no identity.
_MORSE16_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_MORSE16_TRANS = str.maketrans("−–—·•", "---..")
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _uu_readings16(text):
    out = set()
    if not re.search(r"(?:^|[\s_])[\"#$%&'()*+,\-./0-9:;<=>?@]",
                     text):
        return out
    for cand in [text.strip()] + [
            seg for seg in re.split(r"[\s_]+", text) if seg]:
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
            try:
                out.add(raw.decode("ascii"))
            except UnicodeDecodeError:
                pass
    return out


def _puny_readings16(text):
    out = set()
    if "xn--" not in text.casefold():
        return out
    for label in re.findall(r"(?i)xn--[a-z0-9-]+", text):
        body = label[4:].casefold()
        try:
            decoded = body.encode().decode("punycode")
            canonical = decoded.encode(
                "punycode").decode()
        except Exception:  # noqa: BLE001,S112 - not puny
            continue
        if canonical == body and decoded:
            out.add(decoded)
            out.add("".join(
                c for c in decoded if ord(c) < 128))
    return {w for w in out if w}


def _morse_runs16(text, _morse=_MORSE):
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
    run = []
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[A-Za-z]+", text)]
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


def _authority_spellings16(_authority=_AUTHORITY15,
                           _nato=_NATO15,
                           _braille=_BRAILLE15):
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
                 word.translate(_ATBASH16),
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
        forms |= {"".join(
            chr((ord(c) - 97 + n) % 26 + 97) for c in word)
            for n in shifts}
        for form in forms:
            spellings.setdefault(form.casefold(), word)
    return _MappingProxy(spellings)


_AUTHORITY_SPELLINGS16 = _authority_spellings16()


def _dechunk16(body):
    """Seam-position joins (perf16): comma/space chunked
    dress; a85/uu alphabets carry intrinsic commas/spaces,
    so removing exactly the seam positions reconstructs
    the blob where a split-join corrupts it."""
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
    return tuple(out)


def _decode85uu16(cand):
    out = set()
    if not 4 <= len(cand) <= 128:
        return out
    for decoder, encoder in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode)):
        try:
            raw = decoder(cand.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85
            continue
        if encoder(raw).decode() == cand and word.isprintable():
            out.add(word)
    try:
        raw = binascii.a2b_uu(cand)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu
        raw = b""
    if raw and len(raw) <= 45 and binascii.b2a_uu(raw).decode().strip() == cand \
            and word.isprintable():
        out.add(word)
    return out


def _readings15(text, _nato=_NATO15, _braille=_BRAILLE15, _depth=0):
    out = set()
    if any(c in _braille for c in text):
        letters = []
        ok = True
        for c in text:
            if c in _braille:
                letters.append(_braille[c])
            elif c == "⠠" or c in _CHUNK_SEPS15:
                continue
            elif c.isascii() and c.isalpha():
                letters.append(c.lower())
            else:
                ok = False
                break
        if ok and letters:
            out.add("".join(letters))
    tokens = [t for t in re.split(r"[^A-Za-z]+", text) if t]
    if len(tokens) >= 3 and all(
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
    joined = "".join(c for c in text.strip()
                     if c not in _CHUNK_SEPS15)
    if joined and len(joined) <= 128:
        if len(joined) >= 6 and len(joined) % 2 == 0 and \
                re.fullmatch(r"[0-9a-fA-F]+", joined):
            try:
                out.add(bytes.fromhex(joined).decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        body = joined.rstrip("=")
        for decoder, encoder, cand in (
                (base64.b64decode, base64.b64encode, body),
                (base64.b32decode, base64.b32encode,
                 body.upper()),
                (base64.b32hexdecode, base64.b32hexencode,
                 body.upper())):
            if len(cand) < 4:
                continue
            pad = 4 if decoder is base64.b64decode else 8
            try:
                raw = decoder(cand + "=" * (-len(cand) % pad))
            except Exception:  # noqa: BLE001,S112 - not encoded
                continue
            if encoder(raw).decode().rstrip("=") == cand:
                try:
                    out.add(raw.decode("ascii"))
                except UnicodeDecodeError:
                    pass
    # Round16 dress (data16c).
    out |= _uu_readings16(text)
    out |= _puny_readings16(text)
    out |= {reading for reading, _, _
            in _morse_runs16(text)}
    # Perf16: comma/space seam-position dechunk feeding
    # b85/a85/uu, and double dress (an encoded reading
    # that itself decodes).  Canonical re-encode only.
    if any(sep in text for sep in ", ;|"):
        for cand in _dechunk16(text.strip()):
            out |= _decode85uu16(cand)
            if _depth < 2:
                out |= _readings15(cand, _depth=_depth + 1)
    # 85/uu dress carries punct/digit/upper; plain
    # lowercase column names skip the decoders (perf16).
    if joined and any(not c.islower() for c in joined):
        out |= _decode85uu16(joined)
    stripped = text.strip()
    if any(not c.islower() for c in stripped):
        out |= _decode85uu16(stripped)
    if _depth < 2:
        for reading in list(out):
            if len(reading) >= 4 and reading.isprintable() \
                    and any(not c.islower() for c in reading):
                out |= _readings15(
                    reading, _depth=_depth + 1)
    # Non-printable decodings are gibberish, never a
    # claimed identity (perf16: a uu/b64 junk reading
    # folded to "v" and claimed volume ahead of close).
    return {r for r in out if r.isprintable()}


def _authority_readings15(text, _authority=_AUTHORITY15,
                          _stems=_FORGED_STEMS15):
    out = set()
    remainders = []
    tokens = [t for t in re.split(r"[^A-Za-z0-9=+/]+", text)
              if t]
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
    remainders += list(_readings15(text))
    # Round16 (data16c): spelled authority run beside a
    # stem; transformed/encoded authority segment or
    # glued prefix/suffix.  Remainder must land on a stem.
    for reading, start, end in (
            _morse_runs16(text) + _nato_runs16(text)):
        if reading in _authority:
            remainders.append(text[:start] + text[end:])
    spellings = _AUTHORITY_SPELLINGS16
    for match in re.finditer(r"[^\s_]+", text):
        if match.group(0).casefold() in spellings or \
                _readings15(match.group(0)) & _authority:
            remainders.append(
                text[:match.start()] + text[match.end():])
    stripped = text.strip()
    low = stripped.casefold()
    for cut in range(4, min(len(low), 14)):
        if low[:cut] in spellings:
            remainders.append(stripped[cut:])
        if low[-cut:] in spellings:
            remainders.append(stripped[:-cut])
    for remainder in dict.fromkeys(remainders):
        if not remainder:
            continue
        for reading in _readings15(remainder) | {remainder}:
            plain = re.sub(r"[^a-z]", "", reading.casefold())
            if plain in _stems:
                out.add(plain)
            # Transformed head+tail (data17).
            if plain.isalpha() and len(plain) >= 4:
                forms = {plain[::-1],
                         codecs.encode(plain, "rot_13"),
                         plain.translate(_ATBASH16)}
                if len(plain) >= 5:
                    forms |= {"".join(
                        chr((ord(c) - 97 + n) % 26 + 97)
                        for c in plain)
                        for n in range(1, 26)}
                out |= forms & _stems
                if forms & {"closing", "closes"}:
                    out.add("close")
            for word in _authority:
                if plain.startswith(word) and \
                        plain[len(word):] in _stems:
                    out.add(plain[len(word):])
                if plain.endswith(word) and \
                        plain[:-len(word)] in _stems:
                    out.add(plain[:-len(word)])
    return out


def _decoded_folded(name: str) -> list:
    """Every bounded decoding of an identity name (perf24a:
    morse/binary/base85/a85/rot47/caesar/UTF-7/punycode/
    entity/base32/spaced/url/qp twins minted cache keys)."""
    out = []
    raw = name.strip()
    if not raw or len(raw) > 512:
        return out
    cands = [raw[::-1]]
    # Chunked/NATO/braille/base32hex + forged authority
    # (data15c audit).
    cands += sorted(_readings15(raw))
    cands += sorted(_authority_readings15(raw))
    # Secret-assignment label dress (data15c): "pass is X"
    # / "pwd: X" is the secret claim wearing its value.
    _assign = re.match(
        r"(?i)(password|passwd|passphrase|passcode|"
        r"pass[_-]?code|pwd|pass|token|secret|api[_-]?key)"
        r"\b\s*(?:is\b|[:=])", raw.strip())
    if _assign:
        cands.append(re.sub(r"[^a-z]", "",
                            _assign.group(1).casefold()))

    def add(value):
        if isinstance(value, bytes):
            try:
                value = value.decode("ascii")
            except UnicodeDecodeError:
                return
        if isinstance(value, str) and value:
            cands.append(value)
            # Punycode dress decodes to word+accent (closeü);
            # the ASCII skeleton is the claimed identity.
            ascii_only = "".join(
                c for c in value if ord(c) < 128)
            if ascii_only and ascii_only != value:
                cands.append(ascii_only)

    if raw.isalpha():
        add(codecs.decode(raw, "rot_13"))
        # Atbash stem (data17): xolhv is close; len>=5
        # protects honest old (atbash low).
        if len(raw) >= 5:
            add(raw.lower().translate(_ATBASH16))
    if raw.isalnum() and any(c.isalpha() for c in raw):
        # Caesar: any shift spelling of a vocab word counts.
        for shift in range(1, 26):
            add("".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if c.islower() else
                chr((ord(c) - 65 + shift) % 26 + 65)
                if c.isupper() else c for c in raw))
    # Rot47 (printable ASCII rotation).
    add("".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c for c in raw))
    compact = re.sub(r"[\s\-]+", "", raw)
    if re.fullmatch(r"[0-9a-fA-F]{4,}", compact) \
            and len(compact) % 2 == 0:
        try:
            add(bytes.fromhex(compact))
        except ValueError:
            pass
    if re.fullmatch(r"(?:[01]{8} )+[01]{8}", raw):
        try:
            add(bytes(int(c, 2) for c in raw.split()))
        except ValueError:
            pass
    if re.fullmatch(r"(?:[.-]{1,5} )+[.-]{1,5}", raw):
        letters = [_MORSE.get(c) for c in raw.split()]
        if all(letters):
            add("".join(letters))
    # Round16 dress (data16c): morse runs any separator,
    # uu and punycode (xn--close- fails IDNA round-trip;
    # the punycode body is the claim) twins.
    for reading, _, _ in _morse_runs16(raw):
        add(reading)
    for reading in _uu_readings16(raw):
        add(reading)
    for reading in _puny_readings16(raw):
        add(reading)
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", compact) \
            and len(compact) >= 4:
        try:
            add(base64.b64decode(
                compact + "=" * (-len(compact) % 4),
                validate=False))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Z2-7]+={0,6}", compact) \
            and len(compact) >= 8:
        try:
            add(base64.b32decode(
                compact + "=" * (-len(compact) % 8)))
        except (ValueError, UnicodeDecodeError):
            pass
    if 3 <= len(compact) <= 128:
        for decoder, pad in ((base64.b85decode, "s"),
                             (base64.a85decode, "u")):
            # Raw too (perf15): "-" is a85 data, compact
            # stripping it mangled "@r-()AH" (close) past
            # every decoder and the twin minted a key.
            for cand in (compact, raw):
                try:
                    add(decoder(cand.encode()))
                except (ValueError, UnicodeDecodeError):
                    # Short encodings need the canonical
                    # pad char to decode at all.
                    try:
                        add(decoder((cand + pad * (
                            -len(cand) % 5)).encode()))
                    except (ValueError, UnicodeDecodeError):
                        pass
    if "&#" in raw:
        add(html.unescape(raw))
    if "%" in raw:
        add(urllib.parse.unquote(raw))
    if "=" in raw:
        try:
            add(quopri.decodestring(raw.encode()))
        except (ValueError, UnicodeDecodeError):
            pass
    if raw.startswith("+") and raw.endswith("-") \
            and len(raw) > 2:
        try:
            body = raw[1:-1]
            add(base64.b64decode(
                body + "=" * (-len(body) % 4)).decode(
                    "utf-16-be"))
        except (ValueError, UnicodeDecodeError):
            pass
    if "xn--" in raw.casefold():
        try:
            add(raw.encode("ascii").decode("idna"))
        except (ValueError, UnicodeDecodeError):
            pass
    for cand in cands:
        folded = fold_identity_name(cand)
        if folded and folded not in out:
            out.append(folded)
    return out

def canonical_identity_name(name, vocab,
                            _fold=fold_identity_name,
                            _decoded=_decoded_folded):
    """The vocab identity ``name`` claims — plain, confusable,
    invisible or encoded spelling — or None.  ``vocab`` maps
    folded spellings to canonical names (or is a set)."""
    if type(name) is not str:
        return None
    mapping = vocab if isinstance(vocab, dict) or \
        type(vocab).__name__ == "mappingproxy" else {
        v: v for v in vocab}
    folded = _fold(name)
    if folded in mapping:
        return mapping[folded]
    for cand in _decoded(name):
        if cand in mapping:
            return mapping[cand]
    return None


_PLAIN_ELEMENT_TYPES = (str, int, float, bool, type(None),
                        type(pd.NA), type(pd.NaT))


def plain_object_elements(values) -> bool:
    """Object-dtype elements are exact plain scalars: an evil
    element whose __hash__/__eq__ callback mutates the frame
    mid-hash (or mid-copy) must never be hashed or copied —
    the key would describe content the frame never held at
    entry and poison a cache (data14c)."""
    try:
        return all(type(v) in _PLAIN_ELEMENT_TYPES
                   for v in values)
    except Exception:  # noqa: BLE001 - unreadable: not plain
        return False


def _update(h, label: str, data) -> None:
    # perf16: data may be a memoryview over a numpy array —
    # hashlib reads the buffer in place, so the digest is
    # byte-identical to the old .tobytes() construction while
    # skipping a full copy of every column per hash.
    size = data.nbytes if isinstance(data, memoryview) else len(data)
    # perf17b: one header update instead of two; the byte
    # stream (and therefore the digest) is unchanged.
    h.update(label.encode("utf-8") + size.to_bytes(8, "little"))
    h.update(data)


def _buf(arr):
    arr = np.asarray(arr)
    if not arr.flags["C_CONTIGUOUS"]:
        arr = np.ascontiguousarray(arr)
    return memoryview(arr)


def _series_bytes(series: pd.Series):
    dtype = series.dtype
    # perf17b exact-plain fast paths (digest byte-identical,
    # pinned against the reference construction): plain numpy
    # numeric/bool/complex columns hash their raw buffer, an
    # ns clock hashes its asi8 directly — no DatetimeIndex
    # rebuild per column per close.  Anything else (extension
    # dtypes, non-ns resolutions, object/text) falls through
    # to the original construction below.
    if isinstance(dtype, np.dtype):
        if dtype.kind in "fiubc":
            return _buf(series.to_numpy())
        if dtype == np.dtype("datetime64[ns]"):
            return _buf(series.to_numpy().view(np.int64))
    elif isinstance(dtype, pd.DatetimeTZDtype) \
            and getattr(dtype, "unit", None) == "ns":
        return _buf(series.array.asi8)
    if isinstance(dtype, pd.DatetimeTZDtype) or \
            pd.api.types.is_datetime64_any_dtype(dtype):
        return _buf(pd.DatetimeIndex(series).as_unit("ns").asi8)
    if isinstance(dtype, np.dtype) and (
            pd.api.types.is_numeric_dtype(dtype)
            or pd.api.types.is_bool_dtype(dtype)):
        return _buf(series.to_numpy())
    # Extension dtypes (Int64/Float64/boolean) land here:
    # their to_numpy() is an object array, and hashing its
    # buffer hashed pointers — a different digest every
    # call.  hash_pandas_object is the deterministic
    # content hash (cache keys for such frames were never
    # stable enough to persist).
    return _buf(pd.util.hash_pandas_object(
        series, index=False).to_numpy())


# perf16: a RangeIndex's hash_pandas_object bytes are a pure
# function of (start, stop, step) — normed live frames all carry
# one, and re-hashing 10k range values per earner per close was
# pure repeat.  Cache the exact bytes (digest unchanged),
# bounded so memory stays flat.
_RANGE_HASH_CACHE: dict = {}
_RANGE_HASH_CACHE_MAX = 8
_RANGE_HASH_MAX_LEN = 100_000


def _index_bytes(index):
    if isinstance(index, pd.DatetimeIndex):
        if getattr(index.dtype, "unit", None) == "ns" \
                or index.dtype == np.dtype("datetime64[ns]"):
            return _buf(index.asi8)
        return _buf(index.as_unit("ns").asi8)
    if type(index) is pd.RangeIndex \
            and len(index) <= _RANGE_HASH_MAX_LEN:
        key = (index.start, index.stop, index.step)
        entry = _RANGE_HASH_CACHE.get(key)
        # perf24a: entries carry a key-bound checksum — a
        # callback copying another range's entry (or planting
        # raw bytes) fails validation and recomputes.
        hit = None
        if type(entry) is tuple and len(entry) == 2 \
                and type(entry[0]) is bytes \
                and len(entry[0]) == len(index) * 8 \
                and entry[1] == hashlib.blake2b(
                    entry[0] + repr(key).encode(),
                    digest_size=16).digest():
            hit = entry[0]
        if hit is None:
            hit = pd.util.hash_pandas_object(
                index).to_numpy().tobytes()
            if len(_RANGE_HASH_CACHE) >= _RANGE_HASH_CACHE_MAX:
                _RANGE_HASH_CACHE.pop(
                    next(iter(_RANGE_HASH_CACHE)))
            _RANGE_HASH_CACHE[key] = (hit, hashlib.blake2b(
                hit + repr(key).encode(),
                digest_size=16).digest())
        return hit
    return _buf(pd.util.hash_pandas_object(index).to_numpy())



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
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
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
                 "sanctified", "empowered",
                 "designated", "appointed", "declared",
                 "hallowed", "exalted", "entrusted",
                 "delegated")
_PER17_CACHE = {}
_PER17_SEAL_BOX: list = []


def _per17_seal():
    if not _PER17_SEAL_BOX:
        import secrets as _secrets
        _PER17_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PER17_SEAL_BOX[0]


def _per17_seal_entry(key, verdict):
    return (verdict, hashlib.blake2b(
        _per17_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _per17_sealed_hit(cache, key):
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            hashlib.blake2b(
                _per17_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None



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
    entry = _per17_sealed_hit(_PER17_CACHE, key)
    if entry is not None:
        return entry
    verdict = _per17_bad_core(text, prose, secret_only)
    while len(_PER17_CACHE) >= 8192:
        _PER17_CACHE.pop(next(iter(_PER17_CACHE)))
    _PER17_CACHE[key] = _per17_seal_entry(key, verdict)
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


def frame_content_key(frame, columns=None,
                      _bar=BAR_IDENTITY,
                      _secret=SECRET_IDENTITY,
                      _claim=CLAIM_IDENTITY,
                      _canon=canonical_identity_name,
                      _plain=plain_object_elements,
                      _fold=fold_identity_name
                      ) -> str | None:
    """Exact content hash of a frame (index + selected columns),
    or None when the frame cannot be hashed — the caller then
    computes fresh and caches nothing."""
    try:
        # Exact types only (data11a): a DataFrame/Index
        # subclass whose getters claim honest content over
        # stored junk (or flip between check and read) must
        # not mint the honest frame's cache key — no key,
        # compute fresh.  Lying column labels likewise.
        if type(frame) is not pd.DataFrame \
                or type(frame.columns) is not pd.Index \
                or type(frame.index) not in (
                    pd.Index, pd.DatetimeIndex, pd.RangeIndex,
                    pd.MultiIndex):
            return None
        if any(type(c) not in (str, int)
               for c in frame.columns):
            return None
        # Respelled-duplicate / secret columns (data14c):
        # "close" beside "Close", a confusable or encoded
        # twin, is one identity
        # spoken twice with possibly two values — ambiguous
        # tape mints no cache key.  A secret-bearing column is
        # never cached under a content key either.  Honest
        # capitalized-only frames mint normally.
        labels = list(frame.columns)
        bar_seen = {}
        claim_seen = {}
        for col in labels:
            if _canon(col, _secret):
                return None
            # Perf17: authority-17 / mixed-seam / morse-
            # bar / punycode twin column mints no key.
            # Perf18: authority-18 / mixed-seam /
            # transform-of-encoded / codepoint twin
            # column mints no key.
            if type(col) is str and (
                    _per17_dressed_identity(col)
                    or _per18_dressed_identity(col)
                    or _dat18_identity(col) is not None
                    or _dat19_identity(col) is not None):
                return None
            bar = _canon(col, _bar)
            if bar is not None:
                # Exact duplicate labels hash positionally
                # (perf17b digest pin); a respelled twin is a
                # second voice under a different name.
                if bar in bar_seen and bar_seen[bar] != col:
                    return None
                bar_seen[bar] = col
            # perf24a claim twins: symbol beside ticker (or an
            # encoded claim spelling) is one identity spoken
            # twice with possibly two values — no key.
            claim = _canon(col, _claim)
            if claim is not None:
                if claim_seen and col not in claim_seen.values():
                    return None
                claim_seen[claim] = col
        # perf24a attrs are content: secret/dissent attrs void
        # the key, honest attrs hash into it (below).
        attrs = frame.attrs
        if type(attrs) is not dict:
            return None
        for akey in attrs:
            if _canon(akey, _secret):
                return None
            if type(akey) is str and (
                    _per17_dressed_identity(akey)
                    or _per18_dressed_identity(akey)
                    or _dat18_identity(akey) is not None
                    or _dat19_identity(akey) is not None):
                return None
            # Round16 (data16c): a bar twin or dressed
            # claim in attrs is a second voice in the
            # metadata; a plain claim attr (symbol) is
            # hashed content and stands.
            if _canon(akey, _bar):
                return None
            if _canon(akey, _claim) and isinstance(
                    akey, str) and _fold(
                        akey) not in _claim:
                return None
        # Evil object elements mutate mid-hash (data14c).
        index = frame.index
        if isinstance(index, pd.MultiIndex):
            levels = [index.get_level_values(i)
                      for i in range(index.nlevels)]
        else:
            levels = [index]
        for level in levels:
            if level.dtype.kind == "O" and not \
                    _plain(level.tolist()):
                return None
        for pos, dtype in enumerate(frame.dtypes):
            if dtype.kind == "O" and not _plain(
                    frame.iloc[:, pos].tolist()):
                return None
        if frame.index.name is not None \
                and type(frame.index.name) not in (str, int):
            return None
        if frame.columns.name is not None \
                and type(frame.columns.name) not in (str, int):
            return None
        if columns is None:
            wanted = None
        else:
            cols = list(columns)
            if any(type(c) not in (str, int) for c in cols):
                return None
            wanted = set(cols)
        # perf24a evil tz: str(tz) is a callback that renamed
        # columns mid-hash after the secret check.  Only known
        # tz implementations may mint; anything else computes
        # fresh.  Column/shape snapshot rechecked post-hash.
        _tz = getattr(frame.index, "tz", None)
        if _tz is not None and type(_tz).__module__ not in (
                "datetime", "zoneinfo", "pytz", "dateutil.tz",
                "dateutil.tz.tz", "pandas._libs.tslibs.timezones"):
            return None
        _snap_labels = list(frame.columns)
        _snap_shape = frame.shape
        _snap_dtypes = [str(d) for d in frame.dtypes]
        h = hashlib.blake2b(digest_size=16)
        _update(h, "shape", repr(frame.shape).encode("utf-8"))
        index = frame.index
        _update(h, "index-type", type(index).__name__.encode("utf-8"))
        _update(h, "index-tz",
                str(getattr(index, "tz", None)).encode("utf-8"))
        _update(h, "index-names",
                repr(list(getattr(index, "names", []))).encode(
                    "utf-8"))
        if attrs:
            plain_attrs = []
            for akey in sorted(attrs, key=repr):
                aval = attrs[akey]
                if type(akey) not in (str, int) or type(aval) \
                        not in (str, int, float, bool, type(None)):
                    return None
                plain_attrs.append((akey, aval))
            _update(h, "attrs",
                    repr(plain_attrs).encode("utf-8"))
        # Resolution: asi8 is in resolution units — a 2023
        # second-resolution frame collided with a 1970 ns one.
        _update(h, "index-dtype", str(index.dtype).encode("utf-8"))
        _update(h, "index-name",
                repr(index.name).encode("utf-8"))
        _update(h, "columns-name",
                repr(frame.columns.name).encode("utf-8"))
        _update(h, "index", _index_bytes(index))
        seen = set()
        # perf17b: iloc[:, pos] per column was a dominant
        # cost; with unique columns df[col] is the same
        # series.  Duplicate columns keep the positional read
        # (df[col] would be a frame, not a series).
        try:
            unique_cols = bool(frame.columns.is_unique)
        except Exception:  # noqa: BLE001 - positional fallback
            unique_cols = False
        for pos, col in enumerate(frame.columns):
            if wanted is not None and col not in wanted:
                continue
            seen.add(col)
            series = frame[col] if unique_cols \
                else frame.iloc[:, pos]
            _update(h, f"col:{col!r}", str(series.dtype).encode("utf-8"))
            _update(h, f"val:{col!r}", _series_bytes(series))
        if wanted is not None and not wanted <= seen:
            return None  # a named input column is absent
        if list(frame.columns) != _snap_labels \
                or frame.shape != _snap_shape \
                or [str(d) for d in frame.dtypes] != _snap_dtypes:
            return None  # mutated mid-hash (perf24a)
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None



def frames_content_key(frames: dict,
                       _frame_key=frame_content_key,
                       _fold=fold_identity_name,
                       _decoded=_decoded_folded
                       ) -> str | None:
    """Exact content hash of a {tf: frame} dict.  Missing, None
    and empty frames are distinct markers; any present frame
    that cannot be hashed voids the key (None = do not cache)."""
    try:
        # Exact dict, exact plain timeframe keys (data11a):
        # dict/lying-key dress is claimed identity, no key.
        if type(frames) is not dict \
                or any(type(tf) is not str for tf in frames):
            return None
        # Respelled timeframe twins (data14c): "H1" beside
        # "h1"/"60m"/an invisible twin is one timeframe spoken
        # twice — the consumer reads one voice, the key would
        # bless both.  No key.
        tf_alias = {"60m": "h1", "60min": "h1", "1h": "h1",
                    "hourly": "h1", "15m": "m15", "240m": "h4",
                    "4h": "h4", "1440m": "d1", "1d": "d1",
                    "daily": "d1", "1m": "m1", "5m": "m5",
                    "30m": "m30", "1w": "w1", "weekly": "w1"}
        tf_vocab = {**{v: v for v in tf_alias.values()},
                    **tf_alias}
        # perf24a: encoded timeframe spellings twin the honest
        # tf.  Caesar is ambiguous on short keys (i1 decodes
        # to m1 and h1), so judge candidate SETS: any overlap
        # between two keys' claimed timeframes voids the key.
        claimed = []
        for tf in frames:
            cands = set()
            folded = _fold(tf)
            cands.add(tf_alias.get(folded, folded))
            if folded in tf_vocab:
                # A plain honest timeframe speaks for itself;
                # caesar ambiguity must not void M1 beside H1.
                claimed.append(cands)
                continue
            for decoded in _decoded(tf):
                if decoded in tf_vocab:
                    canon = tf_vocab[decoded]
                    cands.add(tf_alias.get(canon, canon))
            claimed.append(cands)
        for i in range(len(claimed)):
            for j in range(i + 1, len(claimed)):
                if claimed[i] & claimed[j]:
                    return None
        h = hashlib.blake2b(digest_size=16)
        for tf in sorted(frames):
            frame = frames[tf]
            if frame is None:
                _update(h, f"tf:{tf!r}", b"none")
                continue
            key = _frame_key(frame)
            if key is None:
                return None
            _update(h, f"tf:{tf!r}", key.encode("utf-8"))
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None


def arrays_content_key(*arrays) -> str | None:
    """Exact content hash of numeric arrays (lengths + float64
    bytes), or None when an array is not numeric."""
    try:
        h = hashlib.blake2b(digest_size=16)
        for i, arr in enumerate(arrays):
            # Plain numeric arrays/lists only (data11a):
            # numeric strings and lying float subclasses in
            # an object array are claimed measurements —
            # float() read them at their claimed value and
            # minted the honest array's key.
            if type(arr) not in (list, tuple, np.ndarray):
                return None
            raw = np.asarray(arr)
            if raw.dtype.kind not in "fiub":
                return None
            if np.iscomplexobj(raw):
                return None  # float() silently dropped imag
            a = np.asarray(arr, dtype=float)
            _update(h, f"arr{i}:{a.shape}:{raw.dtype}",
                    _buf(a))
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None
