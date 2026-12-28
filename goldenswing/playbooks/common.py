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
    "pledged", "bonded"))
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
# bonded beside the round17 set) beside summary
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
    # Playbooks18: authority-18 beside a summary stem
    # and mixed-seam/transform/codepoint/doubled/
    # skeleton dressed trades/token dissent whole;
    # plain exact trades and honest pairs ride.
    if isinstance(key, str):
        _text18 = str.__str__(key)
        if _pla18_bad(_text18) or (
                _pla18_identity(_text18) is not None
                and _text18.strip().casefold()
                not in _stems):
            return True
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
        "_summary_key_dissent15", "_pla18_bad",
        "_pla18_identity", "_PLA18_AUTH", "_PLA18_STEM",
        "_PLA18_SECRET", "_PLA18_DISSENT",
        "_secret_dress15",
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
