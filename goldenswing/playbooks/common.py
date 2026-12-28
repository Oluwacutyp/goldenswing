"""Shared exit discipline + validation summary for the new playbooks.

The new setups (V-reversal, retracement trap, inversion, order block,
killzone open) differ in ENTRY only.  Their exits are held constant,
exactly the exit discipline the FVG-limit A/B validation measured
(``scripts/test_fvg_entry_ab.py``): the entry variable is isolated, the
exit policy is not re-invented per setup.

- Stop: structural invalidation level +/- 0.25 ATR buffer.
- Target: 1.5R fixed.
- Invalidation: a close through the structural level exits
  immediately at that close (before the buffered stop — the
  invalidation level sits inside the stop, as in fvg_limit).
- Max hold: 48 H1 bars; unresolved trades are dropped, never booked.

Promotion doctrine (owner directive 2026-10-22 — this supersedes
the former backtest gate): backtests MAP where a setup historically
worked; they are evidence, never a binary kill/adopt gate.  A
playbook executes on the live DEMO when the owner says it executes,
and forward live-demo performance is the verdict.  The historical
bar below (full-window PF >= 1.10 AND total R > 0 AND >= 30 trades,
measured by ``scripts/validate_new_playbooks.py``) stays recorded
as the map's reference line: a playbook measured under it carries
that reading in its own file, honestly — failures included, never
relabeled.  The reading informs the owner; it does not gate the
``live`` flag.
"""
from __future__ import annotations

import base64 as _b64
import binascii as _binascii
import codecs as _codecs
import re
import sys
import unicodedata as _unicodedata
from types import MappingProxyType

import numpy as np

#: Exact scalar types.  A subclass overriding __eq__/__float__/
#: __abs__ fabricates facts (EvilInt(2) direction halved every
#: R; a lying float overflowed summarize to inf PF).
_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


#: Encoded/forged summary dissent (round15): chunked
#: (space/newline/tab/hyphen) base64/hex, NATO, braille
#: and base32hex spellings of a summary stem, forged-
#: authority twins composed with them, container dress,
#: and pass/pwd/passwd secret dress beside the exact
#: summary are a second, contradictory reading / the
#: credential itself.  Only a decoding landing exactly
#: on a stem dissents; honest pass_rate survives.  Vocab
#: is immutable and captured by reference (layering:
#: common cannot import base, so the decoder pattern is
#: copied small with summary stems).
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic",
    # Round16 synonyms (see signal_sanity): only over a
    # summary stem; approved_volume et al. stay honest.
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially",
    # Round17 synonyms (see base): only over a summary
    # stem; sealed_volume et al. stay honest.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_DRESS_STEMS15 = frozenset((
    "trades", "total_r", "pf", "wins", "losses",
    "win_rate", "avg_r", "trade_count", "trades_count",
    "profit_factor", "pf_value", "win_rate_value",
    "avg_r_value", "best_r", "worst_r", "max_dd_r",
    "pass", "pwd", "passwd", "passphrase", "password",
    "passcode"))
_DRESS_SQUASH15 = frozenset(
    re.sub(r"[^a-z0-9]", "", stem)
    for stem in _DRESS_STEMS15)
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
_CHUNK_SEPS15 = " \t\r\n-_"
# Round16 dress (reader16/data16 births, after the
# shared feed/_dissent helpers; copied small with
# summary stems, layering as above): base85/ascii85
# (framed too), uu, morse, punycode, rot13/reversed/
# atbash/caesar (alpha >= 4; short pf dress honest),
# transformed/encoded/spelled authority beside a stem.
# Canonical re-encode only; xn--mnchen-3ya rides.
_CONF16 = MappingProxyType({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w"})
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
            raw = _binascii.a2b_uu(cand)
        except Exception:  # noqa: BLE001,S112 - not uu
            continue
        if raw and _binascii.b2a_uu(raw).decode().strip() \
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
            bodies = [(cand[2:-2], (_b64.a85decode,
                                     _b64.a85encode))]
        else:
            bodies = [(cand, pair) for pair in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode))]
        for body, (decoder, encoder) in bodies:
            if not 3 <= len(body) <= 128 \
                    or " " in body:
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


def _puny_readings15(text, _conf=_CONF16):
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
        folded = _unicodedata.normalize(
            "NFKD", decoded.casefold())
        folded = "".join(
            c for c in folded
            if not _unicodedata.combining(c))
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
                 _codecs.encode(word, "rot_13"),
                 word.translate(_ATBASH15),
                 _b64.b64encode(word.encode()).decode(),
                 _b64.b64encode(
                     word.encode()).decode().rstrip("="),
                 _b64.b32encode(word.encode()).decode(),
                 _b64.b32encode(
                     word.encode()).decode().rstrip("="),
                 _b64.b85encode(word.encode()).decode(),
                 _b64.a85encode(word.encode()).decode(),
                 "<~" + _b64.a85encode(
                     word.encode()).decode() + "~>",
                 _binascii.b2a_uu(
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


_SECRET_DRESS_RE15 = re.compile(
    r"(?i)(?<![a-z])(?:passphrase|passwd|password|passcode"
    r"|pass|pwd)(?![a-z])\s*(?:is|was|:|=)\s*[^\s\"\',}]{4,}"
    r"|(?<![a-z=])(?:pass|pwd|passwd)"
    r"(?:\s+|[-_](?!(?:rate|changed|count|length|policy)"
    r"(?![a-z])))"
    r"(?=[^\s]*\d|[^\s]*[-_][^\s]*[a-z])"
    r"[^\s\"\',}()]{8,}")
_SECRET_KEY_RE15 = re.compile(
    r"(?i)^(?:pass|pwd|passwd|passphrase|password|passcode)"
    r"(?:[_-]?(?:value|data|code|text|secret))?$")


def _secret_dress15(text, _re=_SECRET_DRESS_RE15) -> bool:
    return type(text) is str and bool(_re.search(text))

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


def _inner16(text, _mod=_b64):
    """Case-preserved canonical decodings (round17, after
    base perf16 double dress): readings lower-case, so
    the inner blob must be recovered before folding or
    base64 case is lost.  Common had no double/chunk
    readings, so a double-encoded or chunked trades
    twin declared a clean promotion summary."""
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
            raw = _binascii.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _binascii.b2a_uu(
                raw).decode().strip() == cand \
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


def _readings15(text, _nato=_NATO15, _braille=_BRAILLE15,
                _b64decode=_b64.b64decode,
                _b64encode=_b64.b64encode,
                _urlencode=_b64.urlsafe_b64encode,
                _b32hexdecode=_b64.b32hexdecode,
                _b32hexencode=_b64.b32hexencode,
                _depth=0):
    out = set()
    if not text or len(text) > 256:
        return out
    if any(c in _braille for c in text):
        letters, ok = [], True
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
    tokens = [tok for tok in re.split(r"[^A-Za-z]+", text)
              if tok]
    if len(tokens) >= 2 and all(
            tok.casefold() in _nato for tok in tokens):
        out.add("".join(_nato[tok.casefold()]
                        for tok in tokens))
    joined = "".join(c for c in text.strip()
                     if c not in _CHUNK_SEPS15)
    if joined and len(joined) <= 128:
        if len(joined) >= 4 and len(joined) % 2 == 0 and all(
                c in "0123456789abcdefABCDEF" for c in joined):
            try:
                raw = bytes.fromhex(joined)
            except ValueError:
                raw = b""
            if raw and raw.hex() == joined.lower():
                out.add(raw.decode("ascii", "ignore").lower())
        body = joined.rstrip("=")
        if len(body) >= 3 and len(body) % 4 != 1 and all(
                c.isalnum() or c in "+/" for c in body):
            try:
                raw = _b64decode(
                    body + "=" * (-len(body) % 4),
                    altchars=b"-_", validate=False)
            except Exception:  # noqa: BLE001 - not encoded
                raw = b""
            if raw and joined in (
                    _b64encode(raw).decode(),
                    _b64encode(raw).decode().rstrip("="),
                    _urlencode(raw).decode(),
                    _urlencode(raw).decode().rstrip("=")):
                out.add(raw.decode("ascii", "ignore").lower())
        upper = joined.upper()
        if len(upper) >= 4 and all(
                c in "0123456789ABCDEFGHIJKLMNOPQRSTUV="
                for c in upper):
            padded = upper.rstrip("=")
            padded += "=" * (-len(padded) % 8)
            try:
                raw = _b32hexdecode(padded)
            except Exception:  # noqa: BLE001 - not encoded
                raw = b""
            if raw and upper in (
                    _b32hexencode(raw).decode(),
                    _b32hexencode(raw).decode().rstrip("=")):
                out.add(raw.decode("ascii", "ignore").lower())
    out |= _uu_readings15(text)
    out |= _b85_readings15(text)
    out |= _puny_readings15(text)
    out |= {reading for reading, _, _
            in _morse_runs15(text)}
    squash = re.sub(r"[^A-Za-z]", "", text)
    if 4 <= len(squash) <= 40 and re.fullmatch(
            r"[A-Za-z][A-Za-z _\-]*", text.strip()):
        low_squash = squash.casefold()
        out.add(low_squash[::-1])
        out.add(low_squash.translate(_ATBASH15))
        out |= {low_squash.translate(table)
                for table in _CAESAR_TABLES15}
    # Round17: chunk seams + double dress (see _inner16).
    if _depth < 2:
        for cand in _dechunk16(text.strip()):
            out |= _readings15(cand, _depth=_depth + 1)
        for inner in _inner16(text):
            if re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9_ -]*", inner):
                out.add(inner.lower())
            if any(not c.islower() for c in inner):
                out |= _readings15(inner, _depth=_depth + 1)
    return out


def _summary_key_dissent15(key, _stems=_DRESS_STEMS15,
                           _squash=_DRESS_SQUASH15,
                           _authority=_AUTHORITY15,
                           _secret_key=_SECRET_KEY_RE15,
                           _readings=_readings15,
                           _secret_dress=_secret_dress15,
                           _spellings=_AUTHORITY_SPELLINGS15,
                           _depth=0) -> bool:
    """One summary key/value is encoded/authority/
    container/secret dress (round15/16).  Plain exact
    spellings and honest pass_rate ride."""
    if isinstance(key, str):
        text = str.__str__(key)
        if _secret_dress(text) or _secret_key.match(
                text.strip()):
            return True

        def _hits(remainder, targets=_squash):
            if not remainder:
                return False
            plain = re.sub(r"[^a-z0-9]", "",
                           remainder.casefold())
            if plain in targets:
                return True
            for reading in _readings(remainder):
                got = re.sub(r"[^a-z0-9]", "",
                             reading.casefold())
                if got in targets:
                    return True
                for word in _authority:
                    if got.startswith(word) and \
                            got[len(word):] in targets:
                        return True
                    if got.endswith(word) and \
                            got[:-len(word)] in targets:
                        return True
            return False

        # Dressed secret label assignment (round16):
        # a base85/uu/morse/puny/transformed password
        # label beside a value is the credential.
        secret_squash = frozenset((
            "pass", "pwd", "passwd", "passphrase",
            "password", "passcode"))
        for token in re.split(r"\s+", text.strip()):
            for cut in range(len(token) - 1, 0, -1):
                if token[cut] in "=:" \
                        and cut + 1 < len(token) \
                        and _hits(token[:cut],
                                  secret_squash):
                    return True
            match = re.match(
                r"^([^\s=:]+)\s+(?:is|was)\s+\S", text)
            if match and _hits(match.group(1),
                               secret_squash):
                return True
            break
        squash = re.sub(r"[^a-z0-9]", "", text.casefold())
        if squash in _squash:
            return text not in _stems
        if _hits(text):
            return True
        remainders = []
        low = text.strip().casefold()
        for word in _authority:
            if low.startswith(word) and len(low) > len(word):
                remainders.append(text.strip()[len(word):])
            if low.endswith(word) and len(low) > len(word):
                remainders.append(text.strip()[:-len(word)])
        tokens = [tok for tok in
                  re.split(r"[^A-Za-z0-9=+/]+", text) if tok]
        if any(tok.casefold() in _authority for tok in tokens):
            rest = [tok for tok in tokens
                    if tok.casefold() not in _authority]
            if rest:
                remainders += [" ".join(rest), "".join(rest)]
        # Transformed/encoded/spelled authority (round16).
        for match in re.finditer(r"[^\s_]+", text):
            segment = match.group(0)
            if segment.casefold() in _spellings or any(
                    re.sub(r"[^a-z]", "",
                           reading.casefold()) in _authority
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
                _morse_runs15(text) + _nato_runs15(text)):
            if reading in _authority:
                remainders.append(text[:start] + text[end:])
        return any(_hits(remainder)
                   for remainder in remainders)

    if isinstance(key, (bytes, bytearray)):
        return _summary_key_dissent15(
            bytes(key).decode("utf-8", "ignore"),
            _depth=_depth + 1)
    if _depth > 8:
        return True
    if type(key) is tuple:
        stored = tuple.__iter__(key)
    elif type(key) is list:
        stored = list.__iter__(key)
    elif type(key) is frozenset:
        stored = frozenset.__iter__(key)
    elif type(key) is set:
        stored = set.__iter__(key)
    elif isinstance(key, dict):
        try:
            items = list(key.items())
        except Exception:  # noqa: BLE001 - dying container
            return True
        return any(
            _summary_key_dissent15(k, _depth=_depth + 1)
            or _summary_key_dissent15(v, _depth=_depth + 1)
            for k, v in items)
    elif hasattr(type(key), "__iter__"):
        try:
            stored = iter(key)
        except Exception:  # noqa: BLE001 - dying container
            return True
    else:
        return False
    try:
        return any(
            _summary_key_dissent15(item, _depth=_depth + 1)
            or (isinstance(item, str)
                and re.sub(r"[^a-z0-9]", "",
                           item.casefold()) in _squash)
            for item in stored)
    except Exception:  # noqa: BLE001 - dying container
        return True



def _plain_num(value) -> float | None:
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        # A huge exact int (10**400) is corrupt, not a crash
        # in the exit machine / summary (round8).
        return None
    return out if np.isfinite(out) else None

#: Fixed target, in R (fvg_limit's validated exit).
TARGET_R = 1.5
#: Catastrophic backstop buffer beyond the structural level.
STOP_BUFFER_ATR = 0.25
#: Maximum hold after entry (dropped, as in the fvg_limit validation).
MAX_HOLD_BARS = 48
#: Wilder ATR window (canonical: ``goldenswing.live.atr``).
ATR_N = 14
#: Historical bar: profit factor reference line for validation maps.
MIN_PF = 1.10
#: Historical bar: minimum trade count (enough sample to mean anything).
MIN_TRADES = 30


def _float_array(values):
    """A real numeric 1-D price array, else None.  String /
    bool / object / complex arrays never parse into prices:
    ``np.asarray(["100"], dtype=float)`` fabricates a bar.
    Exact containers only (round10): a list/ndarray subclass
    answers __iter__/__array__ per read, and a generator is
    exhausted by its first reader."""
    if type(values) in (list, tuple):
        # A list/tuple of float subclasses: np.asarray calls
        # the lying __float__ (EvilFloat(1.0) -> 9999.0) and
        # the array reads as fabricated prices (round7).
        if any(type(v) not in _EXACT_NUMBERS for v in values):
            return None
    elif type(values) is np.ndarray or (
            # A spoofed name/module Series (round13)
            # fabricated prices through __array__; only the
            # real pandas Series type is a price array.
            sys.modules.get("pandas") is not None
            and type(values)
            is sys.modules["pandas"].Series):
        pass
    else:
        return None
    if isinstance(values, np.ma.MaskedArray):
        # asarray strips the mask: masked-out corrupt bars read
        # as their underlying values, minting fills.
        return None
    try:
        arr = np.asarray(values)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil array absent
        return None
    if type(arr) is not np.ndarray \
            or isinstance(arr, np.ma.MaskedArray):
        return None
    if arr.dtype.kind not in "fiu" or arr.ndim != 1:
        return None
    return arr.astype(float)


def _scale_ok(entry, closes) -> bool:
    """Entry on the bars' own price scale (round10): a
    foreign-scale entry walked over gold bars books R no
    trade produced.  Half-to-twice the median close."""
    finite = closes[np.isfinite(closes) & (closes > 0)]
    if not len(finite):
        return False
    median = float(np.median(finite))
    return bool(np.isfinite(median) and median > 0
                and 0.5 * median <= entry <= 2.0 * median)


def atr(high, low, close, i: int, n: int = ATR_N) -> float:
    """Wilder ATR(n) at closed bar ``i`` (0.0 when ``i < n - 1``).

    Canonical: ``goldenswing.live.atr.atr_at``.  Convenience only —
    O(i) per call; the engines hold a :class:`FrameAtr` instead.
    """
    if type(i) not in _EXACT_INTS or type(n) not in _EXACT_INTS \
            or not 1 <= int(n) <= 10000 or int(i) < 0:
        return 0.0
    h, low_a, c = (_float_array(high), _float_array(low),
                   _float_array(close))
    if h is None or low_a is None or c is None \
            or not (len(h) == len(low_a) == len(c)):
        return 0.0
    from ..live.atr import atr_at as _atr_canonical
    try:
        out = float(_atr_canonical(h, low_a, c, int(i), int(n)))
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - corrupt bars absent
        return 0.0
    return out if np.isfinite(out) and out >= 0 else 0.0


def avg_body(close, open_, i: int, n: int = 20) -> float:
    """Mean absolute body over the n bars ending at i (exclusive of i).

    Degenerate input reads 0.0 (no measurable body), never NaN:
    a NaN body average poisons every displacement comparison
    downstream.  Corrupt bars (non-finite / non-positive prices)
    are absent from the mean, not averaged in.
    """
    i_f, n_f = _plain_num(i), _plain_num(n)
    if i_f is None or n_f is None \
            or int(i_f) != i_f or int(n_f) != n_f \
            or i_f < 1 or n_f < 1:
        return 0.0
    i, n = int(i_f), int(n_f)
    c, o = _float_array(close), _float_array(open_)
    if c is None or o is None or len(c) != len(o):
        # Mismatched frames silently truncated to the prefix
        # fabricate a body average from bars that never
        # coexisted (round8; swings/simulate already refuse).
        return 0.0
    m = min(len(c), i)
    lo = max(0, m - n)
    if m <= lo:
        return 0.0
    bodies = np.abs(c[lo:m] - o[lo:m])
    sound = np.isfinite(c[lo:m]) & np.isfinite(o[lo:m]) \
        & (c[lo:m] > 0) & (o[lo:m] > 0)
    if not sound.any():
        return 0.0
    out = float(bodies[sound].mean())
    return out if np.isfinite(out) else 0.0

#: Median live spread, XAUUSDm (measured; scripts' SPREAD).
#: Bars are bid: entry pays ask, exit receives bid, so every
#: replayed outcome carries SPREAD/risk — live parity.
SPREAD = 0.24


def simulate_exit(direction: int, entry: float, stop: float,
                  invalidation: float, target: float,
                  o, h, l, c, start_idx: int,
                  max_hold: int = MAX_HOLD_BARS,
                  spread: float = SPREAD) -> tuple | None:
    """``simulate_exit_stamped`` without the producer stamp:
    ``(r_multiple, exit_idx, reason)`` or None."""
    out = simulate_exit_stamped(
        direction, entry, stop, invalidation, target,
        o, h, l, c, start_idx, max_hold=max_hold,
        spread=spread)
    return out[:3] if out is not None else None


def simulate_exit_stamped(direction: int, entry: float, stop: float,
                  invalidation: float, target: float,
                  o, h, l, c, start_idx: int,
                  max_hold: int = MAX_HOLD_BARS,
                  spread: float = SPREAD) -> tuple | None:
    """Walk-forward exit machine (fvg_limit semantics).

    From the bar AFTER ``start_idx``, in time order within
    each bar: intrabar stop/target first (stop wins a
    same-bar stop+target; a gap through either fills at the
    open), then the invalidation close (known only at bar
    end, so it never pre-empts an intrabar exit).  Every
    outcome is charged ``spread``/risk.  Returns
    ``(r_multiple, exit_idx, reason, r_gross, risk, spread)``
    — the producer stamp, so
    ``r_multiple == r_gross - spread/risk`` exactly — or
    None when the trade is unresolved after ``max_hold``
    bars (dropped, never booked).
    """
    direction_f = _plain_num(direction)
    if direction_f not in (1.0, -1.0):
        return None
    direction = int(direction_f)
    def _num(v):
        return _plain_num(v)
    entry, stop, invalidation, target, spread = (
        _num(entry), _num(stop), _num(invalidation),
        _num(target), _num(spread))
    if None in (entry, stop, invalidation, target, spread):
        return None
    if min(entry, stop, invalidation, target) <= 0 \
            or max(entry, stop, invalidation, target) > 10 ** 7 \
            or spread < 0 or spread > 100 \
            or (target - entry) * direction <= entry * 1e-5 \
            or (target - entry) * direction > entry \
            or (entry - invalidation) * direction \
            <= entry * 1e-5 \
            or (entry - invalidation) * direction > entry:
        # An absurd spread overflows cost R to -inf; epsilon /
        # off-scale geometry books R no trade produced.
        return None
    start_f, hold_f = _plain_num(start_idx), _plain_num(max_hold)
    if start_f is None or hold_f is None \
            or int(start_f) != start_f or int(hold_f) != hold_f \
            or start_f < 0 or start_f > 10 ** 7 \
            or hold_f <= 0 or hold_f > 10 ** 6:
        return None
    start_idx, max_hold = int(start_f), int(hold_f)
    o, h, l, c = (_float_array(o), _float_array(h),
                  _float_array(l), _float_array(c))
    if any(a is None for a in (o, h, l, c)) \
            or not (len(o) == len(h) == len(l) == len(c)) \
            or not _scale_ok(entry, c):
        return None
    risk = (entry - stop) * direction
    if not np.isfinite(risk) or risk <= entry * 1e-5 \
            or risk > entry \
            or (target - entry) * direction / risk > 50.0 \
            or (entry - invalidation) * direction / risk \
            > 50.0:
        # Hair risk (round14): a 0.01 stop under a 10 target
        # booked ~1000R; the fixed 1.5R discipline never
        # declares geometry past 50R, however it is dressed.
        return None
    cost_r = spread / risk
    if not np.isfinite(cost_r) or cost_r > 1e6:
        return None

    def _out(r_value, k, why):
        return (float(r_value), k, why,
                float(r_value) + cost_r, float(risk),
                float(spread)) \
            if np.isfinite(r_value) and abs(r_value) <= 50.0 \
            else None
    n = len(c)
    prev_close = float(c[start_idx]) \
        if start_idx < n and np.isfinite(c[start_idx]) \
        and c[start_idx] > 0 else entry
    for k in range(start_idx + 1, min(start_idx + max_hold + 1, n)):
        # A corrupt bar in the walk voids the outcome: an inf
        # high mints a target fill, a NaN bar silently skips an
        # intrabar stop.  Unknown is dropped, never booked.
        # Sound = finite positive + high >= low (the repo-wide
        # seam): body-inside-range is NOT required — gap bars
        # legitimately open outside the traded range on
        # prev-close-stamped feeds, and requiring it silently
        # dropped batch candidates live_signal had fired
        # (battery2 turtle-soup parity break).
        if not all(np.isfinite(v) and v > 0
                   for v in (o[k], h[k], l[k], c[k])) \
                or h[k] < l[k] \
                or not all(0.5 * entry <= v <= 2.0 * entry
                           for v in (o[k], h[k], l[k], c[k])) \
                or not all(0.75 * prev_close <= v
                           <= 1.25 * prev_close
                           for v in (o[k], h[k], l[k], c[k])) \
                or not l[k] - 1e-6 * h[k] <= c[k] \
                <= h[k] + 1e-6 * h[k]:
            # Whole-bar scale (round13): a foreign gap open
            # booked -396R/+3600R, and a foreign low/high/
            # close beside a gold open minted the stop/
            # target/invalidation fill the bar never traded.
            # Continuity (round14): inside that band a
            # one-bar splice to 1.5x/0.55x entry still
            # booked hundreds of R — gold does not jump
            # 25% bar-to-bar; a close outside the traded
            # range is not a close that traded (the open
            # alone may sit outside on prev-close stamps).
            return None
        prev_close = float(c[k])
        if direction == 1:
            if l[k] <= stop:
                fill = min(float(o[k]), stop)
                if not l[k] - 1e-6 * h[k] <= fill \
                        <= h[k] + 1e-6 * h[k]:
                    return None
                return _out((fill - entry) / risk - cost_r, k, "stop")
            if h[k] >= target:
                fill = max(float(o[k]), target)
                if not l[k] - 1e-6 * h[k] <= fill \
                        <= h[k] + 1e-6 * h[k]:
                    return None
                return _out((fill - entry) / risk - cost_r, k, "target")
            if c[k] < invalidation:
                return _out((c[k] - entry) / risk - cost_r, k,
                            "invalidation")
        else:
            if h[k] >= stop:
                fill = max(float(o[k]), stop)
                if not l[k] - 1e-6 * h[k] <= fill \
                        <= h[k] + 1e-6 * h[k]:
                    return None
                return _out((entry - fill) / risk - cost_r, k, "stop")
            if l[k] <= target:
                fill = min(float(o[k]), target)
                if not l[k] - 1e-6 * h[k] <= fill \
                        <= h[k] + 1e-6 * h[k]:
                    return None
                return _out((entry - fill) / risk - cost_r, k, "target")
            if c[k] > invalidation:
                return _out((entry - c[k]) / risk - cost_r, k,
                            "invalidation")
    return None


def summarize(r_multiples: list[float]) -> dict:
    """Backtest summary over a list of per-trade R multiples.

    Corrupt R (NaN/inf/bool/text) is absent, never a trade: a
    NaN total with an infinite PF is a fabricated reading.
    PF is infinite only for a wins-only book; an empty or
    all-breakeven book reads PF 0.0 (no gross win measured).
    """
    if type(r_multiples) not in (list, tuple, np.ndarray) \
            or (type(r_multiples) is np.ndarray
                and r_multiples.dtype.kind not in "fiu") \
            or len(r_multiples) > 1_000_000:
        # A set's iteration order is arbitrary: max drawdown
        # over a set is a fabricated equity curve (round8).
        # A list subclass / generator answers per read or is
        # exhausted by its first reader (round10).
        rs: list[float] = []
    else:
        items = list(r_multiples)
        # |R| beyond 1e6 is corrupt, not a trade: two such
        # values overflow total/PF to inf/nan readings.  Check
        # the PLAIN value: a lying float's __abs__ hid 1e308.
        rs = [v for v in (_plain_num(r) for r in items)
              if v is not None and abs(v) <= 1e6]
    n = len(rs)
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r < 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    if gross_loss > 0:
        pf = gross_win / gross_loss
    elif gross_win > 0:
        pf = float("inf")
    else:
        pf = 0.0
    # Max drawdown in R (running-peak-to-trough on the equity curve).
    peak = 0.0
    dd = 0.0
    running = 0.0
    for r in rs:
        running += r
        peak = max(peak, running)
        dd = min(dd, running - peak)
    return {
        "trades": n,
        "wins": len(wins),
        "win_rate": len(wins) / n if n else 0.0,
        "total_r": sum(rs),
        "avg_r": sum(rs) / n if n else 0.0,
        "pf": pf,
        "max_dd_r": dd,
        "best_r": max(rs) if rs else 0.0,
        "worst_r": min(rs) if rs else 0.0,
    }

def confirmed_swings(high, low, up_to: int, n: int = 3,
                     lookback: int = 200
                     ) -> tuple[list[tuple[int, float]],
                                list[tuple[int, float]]]:
    """Confirmed fractal swings with last bar index <= ``up_to``.

    A bar ``i`` is a swing high iff ``high[i]`` is strictly greater
    than every other bar in ``[i-n, i+n]``; swing low is the mirror.
    A swing is CONFIRMED only once ``i + n`` bars have closed, so the
    caller passes ``up_to`` = the last bar that may contain a
    confirmed swing (``t - n`` for a live bar ``t``).  Pure function
    of closed bars — no state, no repainting: a confirmed swing never
    moves.  Returns ``(highs, lows)`` as ``(index, price)`` pairs.

    Only the last ``lookback`` bars are scanned: callers (trap, OB)
    only ever need recent swings, and a full rescan from bar 0 on
    every call would be O(n^2) over a 2-year frame.
    """
    # Exact ints only: int("3") / int(2.9) fabricate a swing
    # definition the caller never declared.
    if any(type(v) not in _EXACT_INTS
           for v in (n, lookback, up_to)):
        # An int subclass whose __lt__ answers False for n=0
        # minted every bar a confirmed swing.
        return [], []
    n, lookback, up_to = int(n), int(lookback), int(up_to)
    h, l = _float_array(high), _float_array(low)
    if h is None or l is None or len(h) != len(l) \
            or n < 1 or n > 1000 or lookback < 0 \
            or lookback > 10 ** 7 or up_to < 0:
        return [], []
    lo = max(n, up_to - lookback)
    hi = min(up_to, len(h) - n - 1)
    if hi < lo:
        return [], []
    # Vectorized (perf lane 2026-12-12): the same strict
    # comparisons against each of the n bars either side, as
    # shifted-array masks — exact float compares, identical set.
    # Degenerate bars mint nothing: centre finite positive, every
    # confirmation-window bar finite positive.
    core_h = h[lo:hi + 1]
    core_l = l[lo:hi + 1]
    # An impossible centre bar (high < low) mints no swing.
    possible = core_h >= core_l
    # Price scale, same floor/cap as the sound frame: a
    # denormal (1e-310) or 1e308 centre is not a swing level
    # any floor repair may select (round8).
    hi_ok = np.isfinite(core_h) & (core_h > 1e-12) \
        & (core_h <= 1e7) & possible
    lo_ok = np.isfinite(core_l) & (core_l > 1e-12) \
        & (core_l <= 1e7) & possible
    for k in range(1, n + 1):
        hi_ok &= core_h > h[lo - k:hi + 1 - k]
        hi_ok &= core_h > h[lo + k:hi + 1 + k]
        hi_ok &= np.isfinite(h[lo - k:hi + 1 - k]) \
            & (h[lo - k:hi + 1 - k] > 1e-12) \
            & (h[lo - k:hi + 1 - k] <= 1e7)
        hi_ok &= np.isfinite(h[lo + k:hi + 1 + k]) \
            & (h[lo + k:hi + 1 + k] > 1e-12) \
            & (h[lo + k:hi + 1 + k] <= 1e7)
        lo_ok &= core_l < l[lo - k:hi + 1 - k]
        lo_ok &= core_l < l[lo + k:hi + 1 + k]
        lo_ok &= np.isfinite(l[lo - k:hi + 1 - k]) \
            & (l[lo - k:hi + 1 - k] > 1e-12) \
            & (l[lo - k:hi + 1 - k] <= 1e7)
        lo_ok &= np.isfinite(l[lo + k:hi + 1 + k]) \
            & (l[lo + k:hi + 1 + k] > 1e-12) \
            & (l[lo + k:hi + 1 + k] <= 1e7)
    highs = [(int(i + lo), float(h[i + lo]))
             for i in np.flatnonzero(hi_ok)]
    lows = [(int(i + lo), float(l[i + lo]))
            for i in np.flatnonzero(lo_ok)]
    return highs, lows


def _promotion_verdict_inner(summary: dict) -> tuple[bool, str]:
    """Historical-bar reading of a validation summary: does the
    measured window clear the reference bar (PF >= 1.10 AND total
    R > 0 AND >= 30 trades)?  A MAP reading, not a promotion gate —
    under the owner directive of 2026-10-22 the verdict on a
    playbook is its forward live-demo performance, decided by the
    owner; this function only reports where the historical
    measurement sits against the bar.

    A corrupt summary never clears: NaN comparisons are False
    both ways, so a NaN PF/total/trades read as "clears the
    historical bar" before this guard.
    """
    if not isinstance(summary, dict):
        return False, "no readable summary"
    from .signal_sanity import (  # noqa: I001
        _facts_keys_ok_captured15 as facts_keys_ok,
        _normalize_key_captured15 as normalize_key,
        _secret_free_facts_captured15 as secret_free_facts)
    if not secret_free_facts(summary):
        return False, "summary carries a credential"
    if not facts_keys_ok(
            summary, ("trades", "total_r", "pf", "wins",
                      "losses", "win_rate", "avg_r")):
        return False, "summary carries respelled facts"
    try:
        plain = {}
        for k, v in summary.items():
            plain_k = str.__str__(k) if isinstance(k, str) else k
            if plain_k in plain:
                return False, "summary carries duplicate facts"
            plain[plain_k] = v
        summary = plain
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil dict unreadable
        return False, "no readable summary"
    # Encoded/authority/container/secret dress twins
    # (round15) anywhere in the summary refuse whole;
    # honest pass_rate beside the exact fields rides.
    if _summary_key_dissent15(summary):
        return False, "summary carries respelled facts"
    # Synonym/wrapper summary twins (round12): a
    # trade_count/profit_factor or meta={trades:...} beside
    # the exact summary is a second, contradictory reading
    # of the same book, however clean the exact fields look.
    _summary_synonyms = {
        "tradecount": "trades", "tradescount": "trades",
        "profitfactor": "pf",
        "pfvalue": "pf", "winratevalue": "win_rate",
        "avgrvalue": "avg_r", "sedart": "trades",
        "fp": "pf"}
    for _key, _value in summary.items():
        if type(_key) is not str:
            continue
        _norm = normalize_key(_key)
        if _norm in _summary_synonyms:
            return False, "summary carries respelled facts"
        if _norm in ("meta", "geometry", "execution") \
                and isinstance(_value, dict) and any(
                    type(k) is str and normalize_key(k) in (
                        "trades", "totalr", "pf", "wins",
                        "losses", "winrate", "avgr",
                        *_summary_synonyms)
                    for k in _value):
            return False, "summary carries respelled facts"
    trades = summary.get("trades")
    total_r = summary.get("total_r")
    pf = summary.get("pf")
    def _num(v):
        # PF may legitimately be +inf (wins-only book); every
        # other field is checked finite by the caller.
        if type(v) not in _EXACT_NUMBERS:
            return None
        try:
            return float(v)
        except (OverflowError, ValueError):
            return None
    trades_f, total_f, pf_f = _num(trades), _num(total_r), _num(pf)
    if trades_f is None or not np.isfinite(trades_f) \
            or int(trades_f) != trades_f or trades_f < 0 \
            or trades_f > 10 ** 7 \
            or total_f is None or not np.isfinite(total_f) \
            or abs(total_f) > 1e6 * max(trades_f, 1) \
            or pf_f is None or np.isnan(pf_f) or pf_f < 0:
        return False, "corrupt summary (unreadable trades/total R/PF)"
    # Declared bookkeeping must cohere with itself: wins/losses
    # beyond the trade count, a win_rate/avg_r contradicting
    # the totals, or infinite PF over a book with losses is a
    # fabricated reading, however clean PF/total look (round7).
    # Present-but-unreadable bookkeeping (round13):
    # wins=True/Decimal/text read as absent and the
    # summary cleared; a declared count must read exact.
    if ("wins" in summary
            and _num(summary.get("wins")) is None) or (
            "losses" in summary
            and _num(summary.get("losses")) is None):
        return False, "corrupt summary (wins/losses)"
    wins_f = _num(summary.get("wins")) \
        if "wins" in summary else None
    losses_f = _num(summary.get("losses")) \
        if "losses" in summary else None
    for count in (wins_f, losses_f):
        if count is not None and (
                not np.isfinite(count) or int(count) != count
                or count < 0 or count > trades_f):
            return False, "corrupt summary (wins/losses)"
    if wins_f is not None and losses_f is not None \
            and wins_f + losses_f > trades_f:
        return False, "corrupt summary (wins+losses > trades)"
    if pf_f == float("inf") and losses_f:
        return False, "corrupt summary (infinite PF with losses)"
    if wins_f == 0 and (pf_f > 0 or total_f > 0):
        return False, "corrupt summary (profit with no wins)"
    if losses_f == 0 and wins_f and pf_f != float("inf"):
        # A wins-only book's PF is infinite by construction;
        # a finite PF beside zero losses is fabricated
        # bookkeeping (round11).
        return False, "corrupt summary (finite PF, no losses)"
    if losses_f == 0 and wins_f and total_f < 0:
        return False, "corrupt summary (loss with no losses)"
    if pf_f == 0 and wins_f:
        return False, "corrupt summary (zero PF with wins)"
    if "win_rate" in summary:
        rate_f = _num(summary.get("win_rate"))
        if rate_f is None or not np.isfinite(rate_f) \
                or not 0 <= rate_f <= 1 \
                or (wins_f is not None and trades_f
                    and abs(rate_f - wins_f / trades_f) > 1e-6):
            return False, "corrupt summary (win_rate)"
    if "avg_r" in summary:
        avg_f = _num(summary.get("avg_r"))
        if avg_f is None or not np.isfinite(avg_f) \
                or (trades_f and abs(
                    avg_f - total_f / trades_f)
                    > 1e-6 * max(1.0, abs(avg_f))):
            return False, "corrupt summary (avg_r)"
    if trades_f < MIN_TRADES:
        return False, (f"only {int(trades_f)} trades "
                       f"(historical bar >= {MIN_TRADES})")
    if total_f <= 0:
        return False, f"total R {total_f:+.1f} (bar > 0)"
    if pf_f < MIN_PF:
        return False, f"PF {pf_f:.2f} (bar >= {MIN_PF})"
    return True, "clears the historical bar"

def promotion_verdict(summary: dict) -> tuple[bool, str]:
    """Promotion reading with callback containment
    (round15): an evil summary dict whose items()
    rebinds _plain_num / signal_sanity.normalize_key
    mid-read poisoned every later gate while its own
    summary cleared.  Snapshot the gate helpers, restore
    them, and refuse a summary minted under mutation."""
    from . import signal_sanity as _ss
    specs = [(sys.modules[__name__], name) for name in (
        "_plain_num", "_float_array", "_scale_ok",
        "_EXACT_NUMBERS", "_EXACT_INTS",
        "_summary_key_dissent15", "_secret_dress15",
        "_readings15", "_NATO15", "_BRAILLE15",
        "_AUTHORITY15", "_DRESS_STEMS15", "_b64",
        "_MORSE15", "_AUTHORITY_SPELLINGS15", "_ATBASH15",
        "_CAESAR_TABLES15", "_CONF16", "_binascii",
        "_codecs", "_unicodedata", "_morse_runs15",
        "_nato_runs15", "_puny_readings15",
        "_uu_readings15", "_b85_readings15",
        "_dechunk16", "_inner16",
        "_promotion_verdict_inner")]
    specs += [(_ss, name) for name in (
        "normalize_key", "secret_free_facts",
        "facts_keys_ok", "secret_shaped", "clean_text",
        "_MORSE15", "_AUTHORITY_SPELLINGS15", "_STEMS15",
        "_AUTHORITY15", "_normalize_key_captured15",
        "_secret_free_facts_captured15",
        "_facts_keys_ok_captured15",
        "_secret_shaped_captured15",
        "_clean_text_captured15")
        if hasattr(_ss, name)]
    snap = [(mod, name, vars(mod).get(name),
             name in vars(mod)) for mod, name in specs]
    try:
        result = _promotion_verdict_inner(summary)
    finally:
        changed = False
        for mod, name, want, present in snap:
            namespace = vars(mod)
            if not present:
                if name in namespace:
                    changed = True
                    del namespace[name]
            elif namespace.get(name) is not want:
                changed = True
                namespace[name] = want
    if changed:
        return False, "summary carries respelled facts"
    return result

#: Geometry-floor legs (execution/geometry_floor.py — measured,
#: fail-closed, NOT loosened by producer-side repair): a setup
#: whose invalidation sits inside 0.50x ATR or whose first
#: target sits inside 1.00x ATR never becomes a TAKE.
FLOOR_MIN_INVALIDATION_ATR = 0.50
FLOOR_MIN_TARGET_ATR = 1.00
#: Farthest structural invalidation a floor repair may select,
#: in ATR.  Measured 2026-12-12 (scripts/floor_repair_replay.py,
#: real MT5 export, $0.24 spread, halves): cap 1.50 beats cap
#: 2.00 on expectancy for both wired producers (killzone_open
#: +0.395R n=189 vs +0.385R n=195; inversion +0.177R n=529 vs
#: +0.172R n=579) at a small total-R cost — the nearer
#: structural level is the thesis, the farther one is a
#: different trade.
STRUCTURAL_INVALIDATION_CAP_ATR = 1.50


def floor_aware_invalidation(high, low, entry: float,
                             direction: int, atr: float,
                             entry_bar: int,
                             extra_levels=()) -> float | None:
    """Nearest structural level behind ``entry`` that clears
    the geometry floor's invalidation leg.

    The candidate pool is confirmed fractal swings on the
    adverse side (confirmed by ``entry_bar`` — causal, no
    repainting) plus any playbook-structural ``extra_levels``
    (e.g. killzone's pre-range midpoint / opposite edge).
    Returns the nearest level whose distance sits in
    [0.50, 1.50]x ATR, or None when no structural level
    qualifies — the producer then abstains instead of emitting
    geometry the desk floor will refuse.  This selects among
    real levels; it never invents a price at the floor.
    """
    def _price(v):
        # Exact numbers only (round10): Decimal/Fraction
        # dress is refused everywhere else in the emission
        # path; a repair level is not a second dialect.
        out_v = _plain_num(v)
        return out_v if out_v is not None \
            and 1e-12 < out_v <= 10 ** 7 else None

    entry_f = _price(entry)
    atr_f = _price(atr)
    direction_f = _plain_num(direction)
    d = int(direction_f) if direction_f in (1.0, -1.0) else 0
    if entry_f is None or atr_f is None or d == 0 \
            or atr_f > entry_f or atr_f <= entry_f * 1e-6:
        # Hair ATR (round14): 0.001 ATR under gold made a
        # 0.0005 invalidation "structural" at the floor.
        return None
    if type(extra_levels) not in (list, tuple):
        # A generator/dict/set of declared levels is
        # exhausted or unordered dress; silently ignoring
        # it selected a swing the producer never declared.
        return None
    bar_f = _plain_num(entry_bar)
    if bar_f is None or int(bar_f) != bar_f or bar_f < 0:
        return None
    entry, atr, direction = entry_f, atr_f, d
    entry_bar = int(bar_f)
    h_arr, l_arr = _float_array(high), _float_array(low)
    if h_arr is None or l_arr is None \
            or len(h_arr) != len(l_arr) \
            or entry_bar >= len(h_arr) \
            or not _scale_ok(entry, (h_arr + l_arr) / 2.0):
        # entry_bar beyond the frame selected swings from
        # bars that do not exist (round11).
        return None
    highs, lows = confirmed_swings(high, low, entry_bar - 3)
    if direction > 0:
        pool = [p for _i, p in lows if p < entry]
    else:
        pool = [p for _i, p in highs if p > entry]
    extra = extra_levels
    pool += [p for p in (_price(v) for v in extra[:1000])
             if p is not None
             and 0.5 * entry <= p <= 2.0 * entry
             and (entry - p) * direction > 0]
    for level in sorted(set(pool),
                        key=lambda p: (entry - p) * direction):
        dist_atr = (entry - level) * direction / atr
        if FLOOR_MIN_INVALIDATION_ATR <= dist_atr \
                <= STRUCTURAL_INVALIDATION_CAP_ATR:
            return float(level)
    return None
