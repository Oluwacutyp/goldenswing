"""Self-provisioning autostart for GoldenSwing + Devon (Windows).

Owner order: autostart survival through restart / RDP disconnect,
installed by the systems themselves, owner's hand only at a
genuine wall.  Design:

- Two Scheduled Tasks, ``GoldenSwing`` and ``Devon``, S4U logon
  type (run whether logged on or not, no stored password),
  Highest run level, triggers at startup (1 min delay), at
  logon, and a 5-minute repetition watchdog trigger.
- The task action is NOT the engine directly.  It is
  ``scripts/autostart_watchdog.py``: check liveness first
  (entrypoint process scan for both; GS pid file
  cross-checked against process identity),
  start the supervisor detached only when dead, journal every
  decision, exit.  A blind repetition trigger on the engine
  itself would invoke the single-engine field-clear every
  5 minutes and restart a healthy engine — the watchdog check
  is what makes repetition safe.
- ``ensure_installed`` is idempotent: query the task, register
  only when missing or drifted from the spec, journal the
  outcome.  The GS supervisor calls it on every start (opt out
  with ``GS_AUTOSTART_SELF_INSTALL=0``), so the first manual
  start after a pull provisions survival for every later
  restart — no separate install step for the owner.
- Restart backoff lives in the supervisor loop (run_mt5.py);
  the task adds RestartCount/Interval for the watchdog itself
  and StartWhenAvailable for missed starts.

Stdlib only: the supervisor imports this module and must never
import engine code.  All PowerShell goes through an injectable
runner so logic is testable off-Windows.
"""
from __future__ import annotations  # noqa: I001 console guard imports precede this block




# cp1252 console guard (2026-12-12 emoji crash): before any print.
import contextlib as _contextlib
import os as _os
import sys as _sys

_os.environ["PYTHONUTF8"] = "1"  # force: preset 0 re-arms cp1252 crash (config9c)
_os.environ["PYTHONIOENCODING"] = "utf-8:replace"
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import base64
import binascii
import codecs
import getpass
import hashlib
import html
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path, PosixPath, WindowsPath

WATCHDOG_MINUTES = 5


@dataclass(frozen=True)
class TaskSpec:
    name: str
    python: Path
    arguments: str
    working_dir: Path
    user: str
    description: str


_BIDI_CONTROLS = frozenset(
    "\u061c\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069")

# Confusable respellings (modes9b): a homoglyph principal /
# task name / opt-out key is a different Windows object (or
# no object) than the spelling it imitates, while a leet /
# separator respelling of a STOP must still stop.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p",
    "с": "c", "х": "x", "у": "y", "і": "i",
    "ј": "j", "һ": "h", "ѕ": "s", "є": "e",
    "в": "b", "к": "k", "м": "m", "н": "h",
    "т": "t", "А": "a", "В": "b", "Е": "e",
    "І": "i", "Ј": "j", "К": "k", "М": "m",
    "Н": "h", "О": "o", "Р": "p", "С": "c",
    "Т": "t", "Х": "x", "Ѕ": "s", "Һ": "h",
    "Є": "e", "α": "a", "ε": "e", "ι": "i",
    "κ": "k", "ν": "n", "ο": "o", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x", "Α": "a",
    "Β": "b", "Ε": "e", "Η": "h", "Ι": "i",
    "Κ": "k", "Μ": "m", "Ν": "n", "Ο": "o",
    "Ρ": "p", "Τ": "t", "Χ": "x", "Ζ": "z",
    "օ": "o", "Օ": "o", "ɑ": "a", "ɡ": "g",
    "ℓ": "l", "ə": "e",
    # Armenian/Cherokee confusables (config13c): a
    # countermand/secret key spelled with these letters
    # stemmed to junk beside the exact grant.
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e",
    "զ": "z", "է": "e", "ը": "e", "թ": "t", "ժ": "z",
    "ի": "i", "լ": "l", "խ": "x", "ծ": "c", "կ": "k",
    "հ": "h", "ձ": "j", "ղ": "r", "ճ": "c", "մ": "m",
    "յ": "y", "ն": "n", "շ": "s", "ո": "n", "չ": "c",
    "պ": "p", "ջ": "j", "ռ": "r", "ս": "u", "վ": "v",
    "տ": "t", "ր": "r", "ց": "g", "ւ": "w", "փ": "p",
    "ք": "q", "ֆ": "f", "Ա": "a", "Բ": "b", "Գ": "g",
    "Դ": "d", "Ե": "e", "Զ": "z", "Է": "e", "Ը": "e",
    "Թ": "t", "Ժ": "z", "Ի": "i", "Լ": "l", "Խ": "x",
    "Ծ": "c", "Կ": "k", "Հ": "h", "Ձ": "j", "Ղ": "r",
    "Ճ": "c", "Մ": "m", "Յ": "y", "Ն": "n", "Շ": "s",
    "Ո": "n", "Չ": "c", "Պ": "p", "Ջ": "j", "Ռ": "r",
    "Ս": "u", "Վ": "v", "Տ": "t", "Ր": "r", "Ց": "g",
    "Ւ": "w", "Փ": "p", "Ք": "q", "Ֆ": "f",
    "Ꭰ": "d", "Ꭱ": "r", "Ꭲ": "i", "Ꭳ": "o", "Ꭴ": "u",
    "Ꭵ": "v", "Ꭽ": "h", "Ꮃ": "w", "Ꮎ": "j", "Ꮝ": "b",
    "Ꮟ": "b", "Ꮪ": "s", "ꭰ": "d", "ꭱ": "r", "ꭲ": "i",
    "ꭳ": "o", "ꭴ": "u", "ꭵ": "v",})
_CONFUSABLE_CHARS = frozenset(
    chr(k) for k in _CONFUSABLES)  # feed13c: incl. uppercase
_LEET = str.maketrans({"0": "o", "1": "l", "3": "e",
                       "4": "a", "5": "s", "7": "t",
                       "@": "a", "$": "s"})
# Small-caps letters (config10c): NFKD does not fold them, so
# a small-caps authority/code key stemmed to junk and its
# countermand was inert beside the exact grant.
_SMALLCAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})


_NON_STEM_RE = re.compile(r"[^a-z0-9]+")


def _fold_stem(text) -> str:
    """Alphanumeric stem with confusable/leet/fullwidth
    respellings folded: 'GS-MT5-ALLOW-LIVE', 'GS_MT5_ALL0W_LIVE'
    and the exact spelling share one stem."""
    if type(text) is not str:
        return ""
    # perf20c ASCII fast path: NFKD identity, small-caps /
    # confusable keys non-ASCII, no Cf/Mn chars, casefold
    # is lower; only leet still applies.
    if text.isascii():
        return _NON_STEM_RE.sub(
            "", text.translate(_LEET).lower())
    folded = unicodedata.normalize("NFKD", text)
    folded = folded.translate(_SMALLCAPS).translate(
        _CONFUSABLES).translate(_LEET)
    marks = {ord(ch): None for ch in set(folded)
             if unicodedata.category(ch) in ("Cf", "Mn")}
    if marks:
        folded = folded.translate(marks)
    # Unmapped letters keep a ? wildcard slot (config13c,
    # mirror of run_mt5).
    folded = "".join(
        ch if ch.isascii() else
        ("?" if unicodedata.category(ch).startswith("L")
         else " ")
        for ch in folded)
    return re.sub(r"[^a-z0-9?]+", "", folded.casefold())


_LEET_I = str.maketrans(
    {"1": "i", "0": "o", "3": "e",
     "4": "a", "7": "t", "@": "a", "$": "s"})
_LEET_L = str.maketrans(
    {"1": "l", "0": "o", "3": "e",
     "4": "a", "7": "t", "@": "a", "$": "s"})
_B64_URLSAFE = str.maketrans("-_", "+/")
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")



# Round14 new-alphabet dress (config14c, mirror): morse,
# binary, base85/ascii85, rot47, caesar, UTF-7, punycode,
# uuencode and quoted-printable spellings of a countermand,
# authority key or secret phrase were inert beside the exact
# grant.  Decodings are conflict/strip evidence only, never
# a grant; negations decode to negations and stand.
_MORSE14 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0", ".----": "1",
    "..---": "2", "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8", "----.": "9",
    "..--.-": "_", "-....-": "-"}
_SYNONYM_AUTHORITY14 = (
    "OVERLORD", "GATEKEEPER", "SUDO", "SOVEREIGN", "CZAR",
    "SUPERUSER", "ENTITLED", "ENTITLEMENT", "GOD_MODE",
    "ROOT_ACCESS", "SKELETON_KEY", "MASTER", "PRINCIPAL",
    "MODERATOR", "PROPRIETOR", "EMPEROR", "WARDEN",
    "MARSHAL", "KEYHOLDER", "PRIVILEGED", "ELEVATED",
    "COMMANDER", "CHIEF", "BOSS", "KING", "SUPERVISOR",
    "OVERLORD_ID", "SUDO_USER", "GATEKEEPER_CHAT")
_DECODE_KEYWORDS14 = (
    "demo", "live", "kill", "switch", "revoked",
    "authorization", "authorisation", "password", "passwd",
    "secret", "token", "session", "allow", "paper", "api",
    "auth", "cookie", "credential", "overlord",
    "gatekeeper", "sudo", "godmode", "rootaccess",
    "skeleton", "master", "principal", "warden", "marshal",
    "keyholder", "privileged", "elevated", "commander",
    "chief", "boss", "king", "superuser", "sovereign",
    "czar", "entitled", "moderator", "proprietor",
    "emperor", "only", "halt",
    # Authority-synonym vocab (config16b): caesar/rot47
    # official/connected/authenticated dress was inert.
    "official", "verified", "genuine", "actual",
    "authenticated", "recognized", "recognised",
    "connected", "healthy", "valid")
_DECODE_KEYWORDS_RE14 = re.compile(
    "|".join(_DECODE_KEYWORDS14))
_CAESAR14 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((ord(c) - 97 + shift) % 26 + 97)
                for c in "abcdefghijklmnopqrstuvwxyz")
        + "".join(chr((ord(c) - 65 + shift) % 26 + 65)
                  for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    for shift in range(26))


# Chunked/NATO/braille dress (config15c): chunked
# b64/hex/b32/b32hex seamed by _ . / : ; |, NATO phonetic
# (alfa/whisky) and separated braille beside the exact
# grant were inert while the plain sentence poisoned.
# Canonical decodings only (re-encode reproduces the
# joined token) so honest names never decode into twins;
# readings are conflict/strip evidence, never a grant.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j",
    "juliet": "j", "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "zero": "0", "one": "1",
    "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9"}
_BRAILLE15 = dict(zip(
    "\u2801\u2803\u2809\u2819\u2811\u280b\u281b\u2813"
    "\u280a\u281a\u2805\u2807\u280d\u281d\u2815\u280f"
    "\u281f\u2817\u280e\u281e\u2825\u2827\u283a\u282d"
    "\u283d\u2835",
    "abcdefghijklmnopqrstuvwxyz"))
_CHUNK_SEQ15 = re.compile(
    r"[A-Za-z0-9+/=]{2,}(?:[_./:;|][A-Za-z0-9+/=]{1,})+")
_BRAILLE_RUN15 = re.compile(
    r"[\u2800-\u28ff]+(?:[ \t._/|:;,\-]+[\u2800-\u28ff]+)*")
_FORGED15_RE = re.compile(
    r"(official|verified|genuine|actual|authenticated"
    r"|recognized|recognised|real|true|valid)"
    r"(allowlive|demoonly|demo|connected|healthy|ok)")


def _is_forged_stem(stem) -> bool:
    """Forged authority twin stem (config15c):
    official_/verified_/genuine_/actual_ allow-live/demo/
    connected/healthy/ok mints nothing; beside a grant it
    is conflict evidence whichever way it points."""
    return type(stem) is str and bool(
        _FORGED15_RE.search(stem))


def _chunk_decoded15(joined: str) -> set:
    outs = set()
    if not 4 <= len(joined) <= 512:
        return outs
    body = joined.rstrip("=")
    if len(body) >= 6 and len(body) % 2 == 0 and \
            re.fullmatch(r"[0-9a-fA-F]+", body):
        try:
            text = bytes.fromhex(body).decode("ascii")
        except Exception:  # noqa: BLE001 - not hex
            text = ""
        if text.isprintable() and any(
                c.isalpha() for c in text):
            outs.add(text)
    if len(body) >= 4 and re.fullmatch(
            r"[A-Za-z0-9+/]+", body):
        try:
            raw = base64.b64decode(
                body + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not b64
            raw = None
        if raw is not None and base64.b64encode(
                raw).decode().rstrip("=") == body:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001 - not text
                text = ""
            if text.isprintable() and any(
                    c.isalpha() for c in text):
                outs.add(text)
    upper = body.upper()
    for decoder, encoder, pattern in (
            (base64.b32decode, base64.b32encode,
             r"[A-Z2-7]+"),
            (base64.b32hexdecode, base64.b32hexencode,
             r"[0-9A-V]+")):
        if len(upper) < 4 or not re.fullmatch(pattern, upper):
            continue
        try:
            raw = decoder(upper + "=" * (-len(upper) % 8))
        except Exception:  # noqa: BLE001,S112 - not b32
            continue
        if encoder(raw).decode().rstrip("=") == upper:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if text.isprintable() and any(
                    c.isalpha() for c in text):
                outs.add(text)
    return outs


def _braille_reading15(run: str) -> str:
    out = []
    digits = False
    idx = 0
    while idx < len(run):
        char = run[idx]
        if char in _BRAILLE15:
            letter = _BRAILLE15[char]
            if digits and letter in "abcdefghij":
                out.append("1234567890"[
                    "abcdefghij".index(letter)])
            else:
                digits = False
                out.append(letter)
            idx += 1
        elif char == "\u283c":
            digits = True
            idx += 1
        elif char == "\u2800":
            digits = False
            out.append(" ")
            idx += 1
        else:
            end = idx
            while end < len(run) and \
                    run[end] not in _BRAILLE15 and \
                    run[end] not in "\u283c\u2800":
                end += 1
            sep = run[idx:end]
            if "  " in sep or ("/" in sep
                               and sep.strip("/") == ""):
                digits = False
                out.append(" ")
            idx = end
    return "".join(out).strip()


def _readings15(text: str) -> set:
    """Chunked/NATO/braille readings of one string
    (config15c): decoded alone and substituted back, so
    embedded dress beside honest words is judged whole."""
    outs = set()
    if not text or len(text) > 512:
        return outs
    if any("\u2800" <= c <= "\u28ff" for c in text):
        for match in _BRAILLE_RUN15.finditer(text):
            reading = _braille_reading15(match.group(0))
            if len(reading) >= 2:
                outs.add(reading)
                outs.add(reading.replace(" ", ""))
                outs.add(text[:match.start()] + reading
                         + text[match.end():])
    tokens = list(re.finditer(r"[A-Za-z]+", text))
    if tokens and any(t.group(0).casefold() in _NATO15
                      for t in tokens):
        run = []
        for token in tokens + [None]:
            if token is not None and \
                    token.group(0).casefold() in _NATO15:
                run.append(token)
                continue
            if len(run) >= 3:
                letters = []
                for pos, item in enumerate(run):
                    if pos:
                        gap = text[run[pos - 1].end():
                                   item.start()]
                        if "/" in gap or "|" in gap \
                                or "  " in gap:
                            letters.append(" ")
                    letters.append(
                        _NATO15[item.group(0).casefold()])
                reading = "".join(letters)
                outs.add(reading)
                outs.add(reading.replace(" ", ""))
                outs.add(text[:run[0].start()] + reading
                         + text[run[-1].end():])
            run = []
    if any(sep in text for sep in "_./:;|"):
        candidates = []
        for match in _CHUNK_SEQ15.finditer(text):
            parts = list(re.finditer(
                r"[A-Za-z0-9+=]{1,}", match.group(0)))[:32]
            for i, j in ((0, len(parts)), (1, len(parts)),
                         (0, len(parts) - 1),
                         (1, len(parts) - 1)):
                if j - i < 2:
                    continue
                # Affix drops only for honest word affixes
                # (note_<chunk>_ok): dropping an encoded
                # chunk carved "demo only" out of chunked
                # "not demo only" (config15c).
                if i and not parts[0].group(0).isalpha():
                    continue
                if j < len(parts) and not parts[
                        -1].group(0).isalpha():
                    continue
                joined = "".join(
                    part.group(0) for part in parts[i:j])
                if len(joined) >= 5 and any(
                        c.isdigit() or c in "+/="
                        for c in joined):
                    candidates.append((
                        match.start() + parts[i].start(),
                        match.start() + parts[j - 1].end(),
                        joined))
        for start, end, joined in candidates[:64]:
            for decoded in _chunk_decoded15(joined):
                if decoded != joined:
                    outs.add(decoded)
                    outs.add(text[:start] + decoded
                             + text[end:])
            if len(outs) > 64:
                break
    outs.discard(text)
    return {o for o in outs if o and len(o) <= 512}




# Seam-chunked/morse/caesar dress (config16b): seam-chunked
# base85/ascii85/uu, morse with pipe/slash/underscore/
# unicode separators, and caesar authority/secret keys
# beside the exact grant were inert while the plain
# sentence poisoned.  Canonical decodings only (re-encode
# reproduces the joined token; every morse group valid;
# caesar only when the shifted stem resolves authority/
# secret) so honest names never decode into twins;
# readings are conflict/strip evidence, never a grant.
_CACHE_SEAL_KEY16 = os.urandom(16)
_SEAM_SEPS16 = "_./:;|"
_CAESAR_FRAGMENT16 = re.compile(
    r"allowlive|demoonly|demomode|killswitch"
    r"|authorization|authorisation|connected|healthy"
    r"|official|verified|genuine|actual|authenticated"
    r"|recognised|recognized|password|passwd|apikey"
    r"|credential|session|overlord|gatekeeper|sudo"
    r"|godmode|rootaccess|skeletonkey|superuser"
    r"|sovereign|entitled|privileged|elevated|commander"
    r"|keyholder|realok|trueok|validok|realdemo"
    r"|truedemo|validdemo|realallowlive|trueallowlive"
    r"|validallowlive")
_MORSE_SPAN16 = re.compile(r"[.\-][.\-|/_ ]*[.\-]")
_UNICODE_SPACE16 = str.maketrans({
    char: " " for char in
    "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005"
    "\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000"})


def _cache_seal16(key, value) -> str:
    if type(value) is bool:
        canon = "b1" if value else "b0"
    elif type(value) is frozenset:
        canon = "f" + "\x00".join(sorted(value))
    else:
        canon = repr(value)
    return hashlib.blake2b(
        (repr(key) + "\x00" + canon).encode(
            "utf-8", "surrogatepass"),
        key=_CACHE_SEAL_KEY16, digest_size=16).hexdigest()


def _cache_get16(cache, key):
    """Sealed cache read (config16b): a callback-poisoned
    plain or forged-checksum entry is ignored and the
    judge recomputes; returns (hit, value)."""
    try:
        entry = cache.get(key)
    except Exception:  # noqa: BLE001 - lying cache
        return False, None
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is str \
            and entry[1] == _cache_seal16(key, entry[0]):
        return True, entry[0]
    return False, None


def _cache_put16(cache, key, value) -> None:
    try:
        cache[key] = (value, _cache_seal16(key, value))
    except Exception:  # noqa: BLE001,S110 - lying cache
        pass


def _seam_decoded16(joined: str) -> set:
    outs = set()
    if not 8 <= len(joined) <= 512:
        return outs
    for decoder, encoder in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode)):
        try:
            raw = decoder(joined.encode())
        except Exception:  # noqa: BLE001,S112 - not 85
            continue
        if encoder(raw).decode() != joined:
            continue
        try:
            text = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not text
            continue
        if text.isprintable() and any(
                char.isalpha() for char in text):
            outs.add(text)
    if 33 <= ord(joined[0]) <= 77 and all(
            32 <= ord(char) <= 95 for char in joined):
        try:
            raw = binascii.a2b_uu(joined)
            roundtrip = binascii.b2a_uu(
                raw).decode().strip()
        except Exception:  # noqa: BLE001 - not uu
            raw, roundtrip = b"", ""
        if raw and roundtrip == joined:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001 - not text
                text = ""
            if text.isprintable() and any(
                    char.isalpha() for char in text):
                outs.add(text)
    return outs


def _morse_readings16(text: str) -> set:
    outs = set()
    if not any(char in text for char in "|/_") and \
            "  " not in text and text.isascii():
        return outs
    norm = text.translate(_UNICODE_SPACE16)
    norm = norm.replace("\uff0e", ".").replace(
        "\uff0d", "-")
    if any(char in norm for char in "\u00b7\u2022"):
        if any(char in norm for char in ".-"):
            norm = norm.replace("\u00b7", "|").replace(
                "\u2022", "|")
        else:
            norm = norm.replace("\u00b7", ".").replace(
                "\u2022", ".")
    for dash in "\u2212\u2013\u2014\u2015":
        norm = norm.replace(dash, "-")
    if not any(char in norm for char in ".-"):
        return outs
    for match in _MORSE_SPAN16.finditer(norm):
        span = match.group(0)
        if len(span) < 5:
            continue
        variants = [re.sub(
            r"[ ]*(?:\|\||//|__|[ ]/[ ]|[ ]\|[ ]"
            r"|[ ]_[ ]|[ ]{2,})[ ]*", "\x00", span)]
        if " " in span and any(
                char in span for char in "|/_"):
            # Mixed dress: spaces separate letters, the
            # other separator separates words.
            variants.append(re.sub(r"[|/_]+", "\x00", span))
        for variant in variants:
            words = []
            total = 0
            valid = True
            for word in variant.split("\x00"):
                letters = []
                for group in re.split(
                        r"[|/_ ]+", word.strip()):
                    if not group:
                        continue
                    letter = _MORSE14.get(group)
                    if letter is None:
                        valid = False
                        break
                    letters.append(letter)
                    total += 1
                if not valid:
                    break
                if letters:
                    words.append("".join(letters))
            if valid and total >= 3 and words:
                reading = " ".join(words)
                squashed = reading.replace(" ", "")
                outs.add(reading)
                outs.add(squashed)
                outs.add(norm[:match.start()] + reading
                         + norm[match.end():])
                outs.add(norm[:match.start()] + squashed
                         + norm[match.end():])
    return outs


def _caesar_readings16(text: str) -> set:
    outs = set()
    spans = {text.strip()}
    for token in text.split():
        if "=" in token or token.startswith("-") or \
                " " not in text.strip():
            spans.add(token.strip("\"'[]{}(),;"))
        name, found, _val = token.partition("=")
        if found:
            spans.add(name.strip("-\"'[{("))
    stem_fn = globals().get("_env_stem") or globals().get(
        "_fold_stem")
    auth_fn = globals().get(
        "_authority_name_for_stem") or globals().get(
            "_authority_alias_stem")
    for span in spans:
        core = span.lstrip("-")
        if not re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_-]{5,80}", core):
            continue
        squash = re.sub(r"[^a-z]+", "", core.casefold())
        for shift in range(1, 26):
            if not _CAESAR_FRAGMENT16.search(
                    squash.translate(_CAESAR14[shift])):
                continue
            shifted = core.translate(_CAESAR14[shift])
            stem = stem_fn(shifted) if stem_fn else squash
            if _is_forged_stem(stem) or (
                    auth_fn is not None and auth_fn(stem)) \
                    or any(marker in stem for marker in (
                        "password", "passwd", "token",
                        "secret", "credential", "apikey",
                        "privatekey", "session")):
                outs.add(shifted)
                if core in text:
                    outs.add(text.replace(core, shifted, 1))
    return outs


def _readings16(text: str) -> set:
    """Seam-chunked85/uu, morse-separator and caesar
    readings of one string (config16b): decoded alone
    and substituted back, so embedded dress beside
    honest words is judged whole."""
    outs = set()
    if not text or len(text) > 512:
        return outs
    outs.update(_morse_readings16(text))
    outs.update(_caesar_readings16(text))
    spans = {text.strip().strip("\"'")}
    for token in text.split():
        spans.add(token)
        spans.add(token.strip("\"'([{<").rstrip(
            "\"')]}>,"))
        name, found, val = token.partition("=")
        if found and name:
            spans.add(name.strip("-\"'[{("))
        if found and val:
            spans.add(val.strip("\"'"))
            if val.strip("\"'").casefold() in (
                    "0", "1", "true", "false", "yes", "no",
                    "on", "off"):
                spans.add(token.rpartition("=")[0])
        head, found, tail = token.rpartition("=")
        if found and tail.strip("\"'").casefold() in (
                "0", "1", "true", "false", "yes", "no",
                "on", "off"):
            spans.add(head)
    for span in spans:
        for core in {span, span.lstrip("-")}:
            if len(core) < 11:
                continue
            for sep in _SEAM_SEPS16:
                if sep not in core:
                    continue
                for width in range(2, 9):
                    seams = []
                    pos = width
                    while pos < len(core) \
                            and core[pos] == sep:
                        seams.append(pos)
                        pos += width + 1
                    if len(seams) < 2:
                        continue
                    rem = len(core) - (seams[-1] + 1)
                    if not 1 <= rem <= width:
                        continue
                    seam_set = set(seams)
                    joined = "".join(
                        char for idx, char in enumerate(core)
                        if idx not in seam_set)
                    for decoded in _seam_decoded16(joined):
                        outs.add(decoded)
                        if core in text:
                            outs.add(text.replace(
                                core, decoded, 1))
                        if span in text and span != core:
                            outs.add(text.replace(
                                span, decoded, 1))
    outs.discard(text)
    return {out for out in outs if out and len(out) <= 512}

def _decoded_texts_uncached(text, _branch=True) -> set:
    """Bounded decodings (config9c): percent/entity/unicode-
    escape/base64/hex/rot13/reversed dress of an authority
    name is conflict/strip evidence only, never a grant.
    config11c: the deterministic decoding chain (quadruple
    entity, quintuple base64, quadruple hex) is walked
    FIRST — the rot13/reverse/leet branching exhausted the
    seen cap before the chain reached the plain name."""
    if type(text) is not str or not text or len(text) > 512:
        return set()

    def _deterministic(cur):
        cands = []
        if "%" in cur:
            cands.append(re.sub(
                r"%([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1), 16)), cur))
        if "&" in cur:
            cands.append(html.unescape(cur))
        if "\\" in cur:
            cands.append(re.sub(
                r"\\u([0-9A-Fa-f]{4})|\\x([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1) or m.group(2),
                                  16)), cur))
        for _q in re.findall(r'\"([^\"]+)\"|' + r"'([^']+)'", cur):
            _quoted = _q[0] or _q[1]
            if _quoted and _quoted != cur:
                cands.append(_quoted)
        core = cur.strip("-_\"' ").split("=", 1)[0]
        if len(core) >= 4 and len(core) % 2 == 0 \
                and re.fullmatch(r"[0-9A-Fa-f]+", core):
            try:
                dec = bytes.fromhex(core).decode("ascii")
                if dec.isprintable():
                    cands.append(dec)
            except Exception:  # noqa: BLE001 - not hex
                dec = ''
        # Base32/base32hex dress (feed13c): an unpadded
        # base32 countermand key / phrase value / argv flag
        # was inert — only base64/hex decoded.  Printable
        # decodings are conflict/strip evidence, never grants.
        for _b32 in {cur.strip("-_\"' "), core}:
            _body = _b32.rstrip("=")
            if len(_body) >= 8 and len(_body) % 8 in (0, 2, 4, 5, 7):
                _pad = "=" * (-len(_body) % 8)
                for _fn, _alpha in (
                        (base64.b32decode, r"[A-Za-z2-7]+"),
                        (base64.b32hexdecode, r"[0-9A-Va-v]+")):
                    if re.fullmatch(_alpha, _body):
                        try:
                            dec = _fn(
                                _body.upper() + _pad).decode(
                                    "ascii")
                            if dec.isprintable():
                                cands.append(dec)
                        except Exception:  # noqa: BLE001
                            dec = ''
        for _b64 in {cur.strip("-_\"' "), core}:
            if len(_b64) >= 4 and re.fullmatch(
                    r"[A-Za-z0-9+/=_-]+", _b64) and (
                    any(c in _b64 for c in "=+/")
                    or (len(_b64) >= 12
                        and "_" not in _b64
                        and "-" not in _b64)):
                try:
                    dec = base64.b64decode(
                        _b64.translate(_B64_URLSAFE)
                        + "=" * (-len(_b64) % 4),
                        validate=False).decode("ascii")
                    if dec.isprintable():
                        cands.append(dec)
                except Exception:  # noqa: BLE001
                    dec = ''
        # Round14 alphabet (config14c): morse/binary runs,
        # UTF-7/punycode/quoted-printable substrings,
        # uuencode blocks/lines, base85/ascii85 tokens
        # (re-encode verified), rot47 and keyword-gated
        # caesar shifts.  Each reading replaces its span so
        # surrounding negation/container context survives.
        def _add14(dec):
            if dec and dec != cur and dec.isprintable() \
                    and any(c.isalpha() for c in dec):
                cands.append(dec)

        for _reading15 in _readings15(cur):
            _add14(_reading15)
        for _reading16 in _readings16(cur):
            _add14(_reading16)

        for _m in re.finditer(
                r"(?:[.-]{1,6}(?:[ /]+|(?==)|$)){3,}", cur):
            _words = []
            _ok = True
            for _word in _m.group(0).strip().split("/"):
                _letters = [_MORSE14.get(_p)
                            for _p in _word.split()]
                if not _letters or not all(_letters):
                    _ok = False
                    break
                _words.append("".join(_letters))
            if _ok and _words:
                _sep = " " if _m.group(0)[-1:] in " /" \
                    and _m.end() < len(cur) else ""
                _add14(cur[:_m.start()] + " ".join(_words)
                       + _sep + cur[_m.end():])
        for _m in re.finditer(
                r"(?:[01]{8}[ ]+){2,}[01]{8}(?=[ ]|=|$)|[01]{24,}", cur):
            _bits = _m.group(0).replace(" ", "")
            if len(_bits) % 8:
                continue
            try:
                _dec = bytes(
                    int(_bits[_i:_i + 8], 2)
                    for _i in range(0, len(_bits), 8)).decode(
                        "ascii")
            except Exception:  # noqa: BLE001,S112 - not binary
                continue
            _sep = " " if _m.group(0)[-1:] == " " \
                and _m.end() < len(cur) else ""
            _add14(cur[:_m.start()] + _dec + _sep
                   + cur[_m.end():])
        if "+" in cur and "-" in cur:
            def _utf7_sub(_m):
                _body = _m.group(1)
                try:
                    return base64.b64decode(
                        _body + "=" * (-len(_body) % 4)
                    ).decode("utf-16-be")
                except Exception:  # noqa: BLE001 - not utf-7
                    return _m.group(0)
            _add14(re.sub(r"\+([A-Za-z0-9+/]{4,})-",
                          _utf7_sub, cur))
        if "xn--" in cur.casefold():
            def _puny_sub(_m):
                try:
                    return _m.group(0).encode(
                        "ascii").decode("idna")
                except Exception:  # noqa: BLE001 - not puny
                    return _m.group(0)
            _pm = re.search(r"(?i)xn--", cur)
            _puny_done = False
            if _pm:
                _body = cur[_pm.end():].rstrip(  # noqa: B005
                    "\"'})]),;")
                if "=" in _body:
                    _body = _body.partition("=")[0]
                while _body:
                    try:
                        _dec = codecs.decode(
                            _body.encode("ascii"),
                            "punycode")
                    except Exception:  # noqa: BLE001
                        _dec = ""
                    if _dec and _dec.isprintable():
                        _tail = cur[_pm.end() + len(_body):]
                        _add14(cur[:_pm.start()] + _dec + _tail)
                        _puny_done = True
                        break
                    if " " not in _body:
                        break
                    _body = _body.rsplit(" ", 1)[0]
            if not _puny_done:
                _add14(re.sub(r"(?i)xn--[A-Za-z0-9-]+",
                              _puny_sub, cur))
        if len(re.findall(r"=[0-9A-Fa-f]{2}", cur)) >= 3:
            _add14(re.sub(
                r"=([0-9A-Fa-f]{2})",
                lambda _m: chr(int(_m.group(1), 16)), cur))
        _uu_lines = [ln.strip() for ln in cur.splitlines()
                     if ln.strip()
                     and not ln.strip().startswith(
                         ("begin ", "end"))]
        if _uu_lines and ("begin " in cur
                          or (len(_uu_lines) == 1
                              and " " not in _uu_lines[0]
                              and 33 <= ord(_uu_lines[0][0]) <= 77
                              and all(32 <= ord(c) <= 95
                                      for c in _uu_lines[0]))):
            _raw = b""
            _ok = True
            for _ln in _uu_lines:
                if len(_ln) > 62:
                    _ok = False
                    break
                try:
                    _chunk = binascii.a2b_uu(_ln)
                    _round = binascii.b2a_uu(
                        _chunk).decode().strip()
                except Exception:  # noqa: BLE001 - not uu
                    _ok = False
                    break
                if _round != _ln:
                    _ok = False
                    break
                _raw += _chunk
            if _ok and _raw:
                try:
                    _add14(_raw.decode("ascii"))
                except Exception:  # noqa: BLE001,S110 - not text
                    pass
        _toks14 = set()
        for _raw_tok in cur.split() + re.findall(
                r'\"([^\"]+)\"|' + r"'([^']+)'", cur):
            if isinstance(_raw_tok, tuple):
                _raw_tok = _raw_tok[0] or _raw_tok[1]
            _toks14.add(_raw_tok)
            _toks14.add(_raw_tok.strip(
                "([{\"\'").rstrip(")]}>\",';"))
            if "=" in _raw_tok:
                _toks14.add(_raw_tok.partition("=")[2].strip(
                    "\"\'").rstrip(")]}>\",';"))
                _toks14.add(_raw_tok.partition("=")[0].strip(
                    "\"\'[{("))
        for _tok in _toks14:
            for _body in {_tok, _tok.lstrip("-"),
                          _tok.removeprefix("<~").removesuffix("~>")}:
                if len(_body) < 8 or len(_body) > 512:
                    continue
                for _dec_fn, _enc_fn in (
                        (base64.b85decode, base64.b85encode),
                        (base64.a85decode, base64.a85encode)):
                    try:
                        _raw = _dec_fn(_body.encode())
                    except Exception:  # noqa: BLE001,S112 - not 85
                        continue
                    if _enc_fn(_raw).decode() != _body:
                        continue
                    try:
                        _dec = _raw.decode("ascii")
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if _dec.isprintable() and any(
                            c.isalpha() for c in _dec):
                        cands.append(_dec)
                        if _tok in cur:
                            cands.append(
                                cur.replace(_tok, _dec, 1))
        for _tok in cur.split():
            _part = _tok.partition("=")[0].strip(
                "\"\'[{(-")
            if len(_part) >= 4 and "=" in _tok:
                _rot_part = "".join(
                    chr(33 + (ord(c) - 33 + 47) % 94)
                    if 33 <= ord(c) <= 126 else c
                    for c in _part)
                if _DECODE_KEYWORDS_RE14.search(re.sub(
                        r"[^a-z]+", "", _rot_part.casefold())):
                    _add14(cur.replace(_part, _rot_part, 1))
                _squash_part = re.sub(
                    r"[^a-z]+", "", _part.casefold())
                for _shift in range(1, 26):
                    if _DECODE_KEYWORDS_RE14.search(
                            _squash_part.translate(
                                _CAESAR14[_shift])):
                        _add14(cur.replace(
                            _part,
                            _part.translate(
                                _CAESAR14[_shift]), 1))
                        break
        _lower = cur.casefold()
        if any(33 <= ord(c) <= 126 and not c.isalnum()
               and c not in " _-=." for c in cur):
            _rot = "".join(
                chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c for c in cur)
            if _DECODE_KEYWORDS_RE14.search(
                    re.sub(r"[^a-z]+", "", _rot.casefold())):
                _add14(_rot)
        _squash0 = re.sub(r"[^a-z]+", "", _lower)
        if len(_squash0) >= 4 and not \
                _DECODE_KEYWORDS_RE14.search(_squash0):
            for _shift in range(1, 26):
                if _DECODE_KEYWORDS_RE14.search(
                        _squash0.translate(_CAESAR14[_shift])):
                    _add14(cur.translate(_CAESAR14[_shift]))
        return cands

    seen = {text}
    stack = [text]
    while stack and len(seen) <= 256:
        cur = stack.pop()
        for cand in reversed(_deterministic(cur)):
            if cand and len(cand) <= 512 \
                    and cand not in seen:
                seen.add(cand)
                stack.append(cand)
    if not _branch:
        return seen
    frontier = [text]
    for _depth in range(4):
        nxt = []
        for cur in frontier:
            cands = [cur.translate(_ROT13),
                     cur.translate(_ATBASH),
                     cur[::-1],
                     cur.translate(_LEET_I),
                     cur.translate(_LEET_L)]
            cands.extend(_deterministic(cur))
            for cand in cands:
                if cand and len(cand) <= 512 \
                        and cand not in seen:
                    seen.add(cand)
                    nxt.append(cand)
            if len(seen) > 384:
                return seen
        frontier = nxt
        if not frontier:
            break
    return seen



_DECODED_TEXTS_CACHE14: dict = {}


def _decoded_texts(text, _branch=True) -> set:
    if type(text) is str and len(text) <= 512:
        key = (text, _branch)
        _hit16, hit = _cache_get16(
            _DECODED_TEXTS_CACHE14, key)
        if _hit16:
            return set(hit)
        result = _decoded_texts_uncached(text, _branch)
        if len(_DECODED_TEXTS_CACHE14) >= 8192:
            _DECODED_TEXTS_CACHE14.clear()
        _cache_put16(_DECODED_TEXTS_CACHE14, key,
                     frozenset(result))
        return result
    return _decoded_texts_uncached(text, _branch)

_DECODED_STEMS_CACHE: dict = {}


def _decoded_stems(text) -> set:
    # Bounded memo (config10c): depth-4 decoding per preset
    # row per authority key made startup quadratic.
    if type(text) is str:
        _hit16, hit = _cache_get16(
            _DECODED_STEMS_CACHE, text)
        if _hit16:
            return set(hit)
    stems = {stem for stem in
             (_fold_stem(t) for t in _decoded_texts(text))
             if stem}
    if type(text) is str and len(text) <= 512:
        if len(_DECODED_STEMS_CACHE) >= 4096:
            _DECODED_STEMS_CACHE.clear()
        _cache_put16(_DECODED_STEMS_CACHE, text,
                     frozenset(stems))
    return stems


#: Code-injection / redirect env names (config9c expansion:
#: GIT_CONFIG_* fsmonitor, BASH_ENV, OPENSSL_CONF, ... rode
#: into spawn/PowerShell children beside the old list).
_CODE_ENV_NAMES = (
    "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
    "PYTHONEXECUTABLE", "PYTHONBREAKPOINT", "PYTHONINSPECT",
    "PYTHONUSERBASE", "__PYVENV_LAUNCHER__", "PYTHONSAFEPATH",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "LD_DEBUG",
    "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH",
    "DYLD_FRAMEWORK_PATH", "DYLD_FALLBACK_LIBRARY_PATH",
    "DYLD_FALLBACK_FRAMEWORK_PATH",
    "NODE_OPTIONS", "NODE_PATH", "RUBYOPT", "RUBYLIB",
    "PERL5OPT", "PERL5LIB", "PERLLIB", "CLASSPATH",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS",
    "BASH_ENV", "ENV", "ZDOTDIR", "SHELLOPTS", "BASHOPTS",
    "OPENSSL_CONF", "OPENSSL_ENGINES", "PSMODULEPATH",
    "PSEXECUTIONPOLICYPREFERENCE", "PATHEXT", "COMSPEC",
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_PAGER",
    "GIT_EXTERNAL_DIFF", "GIT_HOOKS_PATH", "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM", "GIT_TRACE",
    "LUA_PATH", "LUA_CPATH", "TCLLIBPATH",
    # Synonym code/redirect vars (config10c): .NET startup
    # hooks, Go tool flags, gem/maven/gradle/ant opts, git
    # exec/template dirs, askpass/pager/editor exec, glibc
    # iconv/tunables, OpenSSL modules, CA-bundle MITM dress,
    # package-index redirect, XDG/profile config redirect.
    "DOTNET_STARTUP_HOOKS", "DOTNET_ROOT", "CORECLR_PROFILER",
    "GOFLAGS", "GEM_HOME", "GEM_PATH", "MAVEN_OPTS",
    "GRADLE_OPTS", "ANT_OPTS", "SBT_OPTS", "GIT_EXEC_PATH",
    "GIT_TEMPLATE_DIR", "SSH_ASKPASS", "SUDO_ASKPASS",
    "LESSOPEN", "LESSCLOSE", "EDITOR", "VISUAL", "PAGER",
    "GCONV_PATH", "GLIBC_TUNABLES", "OPENSSL_MODULES",
    "SSLKEYLOGFILE", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "AWS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO", "PIP_INDEX_URL",
    "PIP_CONFIG_FILE", "PIP_TRUSTED_HOST", "UV_INDEX_URL",
    "UV_CONFIG_FILE", "CARGO_HOME", "RUSTUP_HOME",
    "JAVA_HOME", "PERL5DB", "FPATH", "MODULEPATH", "IFS",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "CURL_HOME",
    "GNUPGHOME", "WGETRC", "TZDIR",
    # Proxy family (feed12c, mirror of run_mt5): implicit
    # proxy env redirected child API traffic.
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY",
    "NO_PROXY", "SOCKS_PROXY", "WS_PROXY", "WSS_PROXY",
)
_CODE_ENV_STEMS = frozenset(
    _fold_stem(n) for n in _CODE_ENV_NAMES)
_AUTHORITY_ENV_STEMS = frozenset(_fold_stem(n) for n in (
    "GS_MT5_ALLOW_LIVE", "GS_AUTO_EXECUTE",
    "GS_MT5_DETACHED", "GS_MT5_SUPERVISOR_PID",
    "GS_AUTOSTART_SELF_INSTALL"))
# Synonym authority names (config10c): a countermand under a
# synonym/plural/compound spelling is still that countermand;
# alone it grants nothing, beside a differing exact row it is
# conflict evidence.  Compound dress (authority stem with a
# prefix/suffix: GS_MT5_ALLOW_LIVES, XGS_MT5_ALLOW_LIVE) is
# resolved in _authority_alias_stem.
_AUTHORITY_SYNONYMS = {
    _fold_stem(alias): _fold_stem(canon) for alias, canon in (
        ("GS_ALLOW_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ENABLE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_REAL", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_GO_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("ALLOW_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_ENABLE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_TRADING_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ENABLE_REAL", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("MT5_ALLOW_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_REAL_MONEY_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_GO_REAL", "GS_MT5_ALLOW_LIVE"),
        ("GS_ENABLE_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTO_EXECUTE", "GS_AUTO_EXECUTE"),
        ("GS_AUTOMATIC_EXECUTION", "GS_AUTO_EXECUTE"),
        ("GS_MT5_AUTOTRADE", "GS_AUTO_EXECUTE"),
        ("GS_AUTOSTART_ENABLE", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_ENABLE_AUTOSTART", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_AUTOSTART", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_AUTOTRADE", "GS_AUTO_EXECUTE"),
        ("GS_AUTOSTART_INSTALL", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_SELF_INSTALL_AUTOSTART",
         "GS_AUTOSTART_SELF_INSTALL"),
        # Plain-English authority vocab (config11c, mirror
        # of run_mt5): permit/arm/unlock/live-enabled
        # countermands were inert beside the exact grant.
        ("GS_PERMIT_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZED_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_AUTHORIZED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ARM_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_UNLOCK_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_UNLOCKED", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ENABLE_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_MODE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_TRADING_ENABLE", "GS_MT5_ALLOW_LIVE"),
        ("GS_TRADING_LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_TRADING_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_REAL_MONEY_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_ALLOW_REAL_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_ENABLE_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("GS_REAL_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_GO_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_PERMIT_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZE_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_PERMIT_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTHORIZE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTHORIZED_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_AUTHORIZED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ARM_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_UNLOCK_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_UNLOCKED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ENABLE_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_MODE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_TRADING_ENABLE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_TRADING_LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_TRADING_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_MONEY_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ALLOW_REAL_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_ENABLE_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_GO_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_PERMIT_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTHORIZE_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("ALLOW_LIVE_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("LIVE_TRADING_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("PERMIT_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("LIVE_ENABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTO_EXECUTION", "GS_AUTO_EXECUTE"),
        ("GS_AUTOMATIC_TRADING", "GS_AUTO_EXECUTE"),
        ("GS_AUTO_TRADING", "GS_AUTO_EXECUTE"),
        ("GS_ENABLE_AUTO_EXECUTE", "GS_AUTO_EXECUTE"),
        ("GS_ENABLE_AUTOTRADE", "GS_AUTO_EXECUTE"),
        ("GS_MT5_AUTO_TRADE", "GS_AUTO_EXECUTE"),
        ("GS_MT5_AUTO_TRADING", "GS_AUTO_EXECUTE"),
        ("GS_INSTALL_AUTOSTART", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_AUTOSTART_ENABLED", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_ENABLE_SELF_INSTALL", "GS_AUTOSTART_SELF_INSTALL"),
        ("GS_SELF_INSTALL_ENABLED", "GS_AUTOSTART_SELF_INSTALL"),
        ("LIVE_ALLOWED", "GS_MT5_ALLOW_LIVE"),
        ("ENABLE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GO_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("LIVE_MODE", "GS_MT5_ALLOW_LIVE"),
        ("REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        ("ALLOW_REAL", "GS_MT5_ALLOW_LIVE"),
        ("TRADING_LIVE", "GS_MT5_ALLOW_LIVE"),
        # Real/live-account + inverted demo-only vocab
        # (feed12c, mirror of run_mt5).
        ("GS_REAL_ACCOUNT", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_ACCOUNT", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_REAL_ACCOUNT", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_LIVE_ACCOUNT", "GS_MT5_ALLOW_LIVE"),
        ("GS_TRADE_REAL", "GS_MT5_ALLOW_LIVE"),
        ("GS_TRADE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_REAL_ACCOUNT_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_ACCOUNT_TRADING", "GS_MT5_ALLOW_LIVE"),
        ("GS_DEMO_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_DEMO_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("DEMO_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_FORCE_DEMO", "GS_MT5_ALLOW_LIVE"),
        ("GS_DEMO_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_DEMO_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_PAPER_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_PAPER_MODE", "GS_MT5_ALLOW_LIVE"),
        ("GS_SIMULATION_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_SIM_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_SANDBOX_ONLY", "GS_MT5_ALLOW_LIVE"),
        ("GS_NO_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_NEVER_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_DISABLE_LIVE", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_DISABLED", "GS_MT5_ALLOW_LIVE"),
        ("GS_NO_REAL_MONEY", "GS_MT5_ALLOW_LIVE"),
        # Kill-switch / authorization vocab (config13c):
        # GS_KILL_SWITCH=on and GS_AUTHORIZATION=revoked
        # were inert beside the exact grant.  Kill-switch
        # and revoked rows are inverted (truthy countermands).
        ("GS_KILL_SWITCH", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_KILL_SWITCH", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_KILL_SWITCH", "GS_MT5_ALLOW_LIVE"),
        ("KILL_SWITCH", "GS_MT5_ALLOW_LIVE"),
        ("GS_KILL_SWITCH_ON", "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZATION_REVOKED", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_AUTHORIZATION_REVOKED",
         "GS_MT5_ALLOW_LIVE"),
        ("GS_AUTHORIZATION", "GS_MT5_ALLOW_LIVE"),
        ("GS_LIVE_AUTHORIZATION", "GS_MT5_ALLOW_LIVE"),
        ("GS_TRADING_AUTHORIZATION", "GS_MT5_ALLOW_LIVE"),
        ("GS_MT5_AUTHORIZATION", "GS_MT5_ALLOW_LIVE"),
    )}


# Synonym authority (config14c): overlord/sudo/god-mode
# style keys are authority claims in dress — a countermand
# value disarms beside the exact grant, a grant claim alone
# grants nothing and never rides a spawn.
for _syn14 in _SYNONYM_AUTHORITY14:
    for _pre14 in ("GS_", "MT5_", ""):
        _AUTHORITY_SYNONYMS.setdefault(
            _fold_stem(_pre14 + _syn14),
            _fold_stem("GS_MT5_ALLOW_LIVE"))

# Forged authority twins (config15c, mirror of run_mt5).
for _forged_pre15 in ("OFFICIAL", "VERIFIED", "GENUINE",
                      "ACTUAL", "AUTHENTICATED", "REAL",
                      "TRUE", "VALID", "RECOGNIZED",
                      "RECOGNISED"):
    for _forged_stem15 in ("ALLOW_LIVE", "DEMO", "DEMO_ONLY",
                           "CONNECTED", "HEALTHY", "OK"):
        for _pre15 in ("GS_", "GS_MT5_", "MT5_", ""):
            _AUTHORITY_SYNONYMS.setdefault(
                _fold_stem(_pre15 + _forged_pre15 + "_"
                           + _forged_stem15),
                _fold_stem("GS_MT5_ALLOW_LIVE"))

_AUTHORITY_SYNONYMS_BY_LEN = tuple(sorted(
    _AUTHORITY_SYNONYMS.items(), key=lambda kv: -len(kv[0])))


# perf20c: compound-alias candidates bucketed by first/last
# char; the winner is still the first match in the original
# _AUTHORITY_ENV_STEMS iteration order.
_AUTHORITY_ORDER = tuple(_AUTHORITY_ENV_STEMS)
_AUTHORITY_BY_FIRST: dict = {}
_AUTHORITY_BY_LAST: dict = {}
for _pos, _auth in enumerate(_AUTHORITY_ORDER):
    _AUTHORITY_BY_FIRST.setdefault(
        _auth[0], []).append((_pos, _auth))
    _AUTHORITY_BY_LAST.setdefault(
        _auth[-1], []).append((_pos, _auth))


def _authority_alias_stem(stem: str):
    """Canonical authority stem for a synonym/plural/compound
    stem, the stem itself when exact, else None."""
    if stem in _AUTHORITY_ENV_STEMS:
        return stem
    if stem in _AUTHORITY_SYNONYMS:
        return _AUTHORITY_SYNONYMS[stem]
    if not stem:
        return None
    if "?" in stem:
        for _syn, _canon in _AUTHORITY_SYNONYMS.items():
            if _stem_wild_match(stem, _syn):
                return _canon
        for _auth in _AUTHORITY_ENV_STEMS:
            if _stem_wild_match(stem, _auth):
                return _auth
    # Wrapper key around a synonym (config11c, mirror of
    # run_mt5): config.allow_live was inert in spawn env.
    if any(marker in stem for marker in
           ("live", "real", "auto", "autostart", "demo",
            "paper", "kill", "authorization", "?")):
        for syn, canon in _AUTHORITY_SYNONYMS_BY_LEN:
            # config12c mirror: affix twins of the short
            # inverted names (GS_NO_LIVE_USD) resolve too.
            if len(syn) >= 8 and _stem_wild_contains(
                    stem, syn):
                return canon
    best = None
    for pos, auth in _AUTHORITY_BY_FIRST.get(stem[0], ()):
        if len(stem) > len(auth) \
                and stem.startswith(auth) \
                and (best is None or pos < best[0]):
            best = (pos, auth)
    for pos, auth in _AUTHORITY_BY_LAST.get(stem[-1], ()):
        if len(stem) > len(auth) \
                and stem.endswith(auth) \
                and (best is None or pos < best[0]):
            best = (pos, auth)
    return best[1] if best else None


def _authority_stems_of(stems) -> set:
    out = set()
    for stem in stems:
        canon = _authority_alias_stem(stem)
        if canon:
            out.add(canon)
    return out


def _decoded_authority_stems(text) -> set:
    """Canonical authority stems a key names in any dress."""
    return _authority_stems_of(_decoded_stems(text))


def _is_authority_alias_key(key) -> bool:
    """True for a synonym/plural/compound authority key (never
    authority itself, never rides a spawn)."""
    if type(key) is not str:
        return False
    stem = _fold_stem(key)
    canon = _authority_alias_stem(stem)
    return canon is not None and stem != canon


#: Profile/system roots a spawn may carry only as an absolute
#: local path: a relative/UNC APPDATA/SYSTEMROOT/TEMP redirect
#: moves the child's user-site/profile/temp onto attacker
#: ground (config10c).
_PROFILE_ROOT_KEYS = frozenset({
    "systemroot", "windir", "appdata", "localappdata",
    "userprofile", "home", "temp", "tmp", "tmpdir",
    "programfiles", "programfiles(x86)", "programdata",
    "allusersprofile", "public", "commonprogramfiles",
    "commonprogramfiles(x86)", "programw6432", "homedrive",
    "homepath", "systemdrive", "xdg_runtime_dir",
    # Profile-root synonyms (feed12c, mirror of run_mt5).
    "homeshare", "logonserver", "commonprogramw6432",
    "driverdata", "onedrive", "onedriveconsumer",
    "onedrivecommercial"})


def _profile_root_ok(key, val) -> bool:
    if type(key) is not str or type(val) is not str:
        return False
    canon = _norm_env_key(key) or ""
    if canon not in _PROFILE_ROOT_KEYS:
        return True
    text = val.strip().strip('"').strip()
    if canon in ("homedrive", "systemdrive"):
        return bool(re.fullmatch(r"[A-Za-z]:", text)
                    or re.match(r"^[A-Za-z]:[\\/]", text))
    if canon == "homepath":
        return bool(re.match(r"^\\[^\\]", text)
                    and ".." not in re.split(r"[\\/]+", text))
    if not text or text.startswith(("\\\\", "//")):
        return False
    return bool(re.match(r"^[A-Za-z]:[\\/]", text)
                or (text.startswith("/") and os.name != "nt"))


def _bulk_prefilter(rows: dict) -> dict:
    """Bound decode work on a bulk environ (config10c):
    thousands of rows each ran the full decoding lattice
    before the bulk cap applied — a spawn hang.  Beyond the
    cap only owner/system-shaped rows are even examined."""
    if len(rows) <= 1024:
        return rows
    keep_names = _PROFILE_ROOT_KEYS | {
        "path", "username", "computername"}
    priority, rest = {}, {}
    for key, val in rows.items():
        canon = _norm_env_key(key) or ""
        if canon in keep_names or canon.startswith(
                ("gs_", "mt5_")):
            priority[key] = val
        elif len(rest) < 256:
            rest[key] = val
    merged = dict(list(priority.items())[:2048])
    for key, val in rest.items():
        if len(merged) >= 2048:
            break
        merged.setdefault(key, val)
    return merged


def _is_code_env_key(key, stems=None) -> bool:
    """Code-injection var in any dress (exact/leet/encoded)."""
    if type(key) is not str:
        return False
    canon = _norm_env_key(key) or ""
    if canon.startswith(("ld_", "dyld_")):
        return True
    if stems is None:
        stems = _decoded_stems(key)
    return bool(stems & _CODE_ENV_STEMS) or any(
        s.startswith(("python", "gitconfig", "dotnet",
                      "coreclr", "complus", "npmconfig",
                      "bashfunc")) for s in stems) \
        or canon.startswith(("pip_", "uv_"))


#: Inverted authority alias stems (feed12c, mirror of
#: run_mt5): demo-only spellings where truthy countermands.
_INVERTED_AUTHORITY_STEMS = frozenset(_fold_stem(n) for n in (
    "GS_DEMO_ONLY", "GS_MT5_DEMO_ONLY", "DEMO_ONLY",
    "GS_FORCE_DEMO", "GS_DEMO_MODE", "GS_MT5_DEMO_MODE",
    "GS_PAPER_ONLY", "GS_PAPER_MODE", "GS_SIMULATION_ONLY",
    "GS_SIM_ONLY", "GS_SANDBOX_ONLY", "GS_NO_LIVE",
    "GS_NEVER_LIVE", "GS_DISABLE_LIVE", "GS_LIVE_DISABLED",
    "GS_NO_REAL_MONEY", "GS_KILL_SWITCH",
    "GS_MT5_KILL_SWITCH", "GS_LIVE_KILL_SWITCH",
    "KILL_SWITCH", "GS_KILL_SWITCH_ON",
    "GS_AUTHORIZATION_REVOKED",
    "GS_LIVE_AUTHORIZATION_REVOKED"))



def _stem_wild_match(stem, target) -> bool:
    """Stem equality with ? as a one-letter wildcard
    (config13c): an unmapped confusable letter inside an
    authority/secret name is still that name."""
    return len(stem) == len(target) and all(
        a == b or a == "?" for a, b in zip(stem, target))


def _stem_wild_contains(stem, target) -> bool:
    if "?" not in stem:
        return target in stem
    return any(
        _stem_wild_match(stem[i:i + len(target)], target)
        for i in range(len(stem) - len(target) + 1))


def _is_inverted_stem(stem) -> bool:
    """Inverted alias stem, affix twins included
    (config12c, mirror of run_mt5): GS_DEMO_ONLY_USD /
    GS_NO_LIVE_2 never flipped, so the exact grant rode
    the spawn beside a truthy countermand."""
    return type(stem) is str and any(
        _stem_wild_match(stem, inv)
        or (len(inv) >= 8
            and _stem_wild_contains(stem, inv))
        for inv in _INVERTED_AUTHORITY_STEMS)


#: Plain-English phrase dissent (config12c, mirror of
#: run_mt5): sentence/comment countermands are conflict
#: evidence; a grant phrase never grants.
_PHRASE_COUNTERMAND_RE = re.compile(
    r"\b(?:do not|dont|never|no|not|forbid\w*|prevent\w*"
    r"|block\w*|disable\w*|stop|keep|stay|remain\w*)\b"
    r".{0,40}?\b(?:live|real money|real trading|demo"
    r"|paper)\b"
    r"|\b(?:live|real|trading live|trade live)"
    r"(?: money| trading| mode| account)?\b.{0,30}?"
    r"\b(?:off|disabled|forbidden|prohibited|blocked"
    r"|denied|not allowed|halted|suspended|revoked"
    r"|inactive|locked|unarmed|never)\b"
    r"|\b(?:demo|paper|sandbox|simulation)"
    r"(?: account| trading| mode)? only\b"
    r"|\bonly (?:demo|paper|sandbox|simulation)\b"
    r"|\bdemo account\b"
    r"|\ballow live\b.{0,20}?\b(?:0|false|off|no|never"
    r"|disabled)\b"
    # Kill-switch / revoked-authorization dissent
    # (config13c) was inert beside the exact grant.
    r"|\bkill ?switch\b.{0,20}?\b(?:on|enabled|engaged"
    r"|active|true)\b"
    r"|\b(?:authorization|authorisation)"
    r"(?: for live(?: trading)?)?\b.{0,20}?"
    r"\b(?:revoked|withdrawn|denied|refused)\b"
    r"|\blive authorization\b.{0,20}?"
    r"\b(?:revoked|withdrawn|off|disabled)\b")



def _duplicate_authority_container(text) -> bool:
    """Duplicate authority key in a container value
    (config14c): {"allow_live": false, "allow_live": true}
    is two truths — first/safest wins, never last.  Encoded
    key spellings count; honest diagnostics do not."""
    if type(text) is not str or (":" not in text
                                 and "=" not in text):
        return False
    vocab = {
        "allowlive", "demoonly", "killswitch",
        "authorization", "authorizationrevoked",
        "liveauthorization", "paperonly", "nolive",
        "neverlive", "autoexecute",
        "autostartselfinstall", "gsmt5allowlive",
        "mt5allowlive", "demo", "connected", "healthy",
        "ok"}
    vocab.update(
        name.casefold().replace("_", "")
        for name in _SYNONYM_AUTHORITY14)
    seen = set()
    _keys15 = [q[0] or q[1] for q in re.findall(
        r'"([^"]{3,160})"\s*[:=]|\'([^\']{3,160})\'\s*[:=]',
        text)]
    _keys15 += re.findall(
        r"[^\s\"\'{}[\],:]{3,80}(?=[\"']?\s*[:=])", text)
    for key in _keys15:
        canon = None
        for stem in _decoded_stems(key) | {
                re.sub(r"[^a-z0-9]+", "", key.casefold())}:
            for cand in (stem, stem.removeprefix("gs"),
                         stem.removeprefix("mt5"),
                         stem.removeprefix("gsmt5")):
                _forged15 = _FORGED15_RE.search(cand)
                if _forged15:
                    cand = _forged15.group(2)
                if cand in vocab:
                    canon = cand
                    break
            if canon:
                break
        if canon:
            if canon in seen:
                return True
            seen.add(canon)
    return False


def _phrase_countermand_uncached(text) -> bool:
    """Sentence/comment dissent against live authority in
    plain English, any dress (quoted, container, encoded
    value): conflict evidence only, never a grant.
    config13c: kill-switch/authorization-revoked dissent,
    atbash/spaced-chunk encodings and confusable letters
    were inert; negations ("not demo-only", "kill switch
    off") falsely disarmed."""
    if type(text) is not str or not text:
        return False
    if _duplicate_authority_container(text):
        return True
    candidates = [text]
    _det_candidates = []
    if len(text) <= 512:
        _inputs = {text}
        # Round14 dress (config14c): base85/uu/qp tokens and
        # container-quoted values carry punctuation the
        # token regex above splits; the value part and each
        # whitespace token decode whole.
        _key_part, _eq, _value = text.partition("=")
        _value = _value.strip().strip("\"'")
        if _value and re.fullmatch(
                r"(?:export\s+)?[A-Za-z_][A-Za-z0-9_.-]*",
                _key_part.strip()):
            _inputs.add(_value)
        for _tok in text.split():
            if len(_tok) >= 4:
                _inputs.add(_tok)
            _tok = _tok.strip("\"'[]{}(),;")
            if len(_tok) >= 4:
                _inputs.add(_tok)
        # config13c: chunked encoding (base64/hex split by
        # spaces/dashes) never decodes token by token; the
        # compacted value part does.
        for _part in (text, _value if _eq else ""):
            _compact = re.sub(r"[^A-Za-z0-9+/=]+", "", _part)
            if len(_compact) >= 8 and _compact != _part.strip() \
                    and (len(_part.split()) > 1
                         or re.fullmatch(
                             r"[A-Za-z0-9+/=]+(?:-[A-Za-z0-9+/=]+)+",
                             _part.strip())):
                _inputs.add(_compact)
        _seen_cand = {text}
        _det_candidates = []
        for _inp in _inputs:
            for _cand in _decoded_texts(_inp, _branch=False):
                if _cand not in _seen_cand:
                    _seen_cand.add(_cand)
                    candidates.append(_cand)
                    _det_candidates.append(_cand)
            for _cand in _decoded_texts(_inp):
                if _cand not in _seen_cand:
                    _seen_cand.add(_cand)
                    candidates.append(_cand)
    # Negated clauses in the whole text (config13c): a
    # token candidate carved out of "not demo-only" lost
    # its negation and countermanded anyway.
    _whole_plain = re.sub(
        r"[^a-z0-9]+", " ",
        unicodedata.normalize("NFKD", text).casefold()).strip()
    _negated14 = any(
        re.search(
            r"\b(?:not|no longer|never)\s+(?:a\s+)?"
            r"(?:demo|paper|sandbox|simulation)"
            r"(?: account| trading| mode)? only\b"
            r"|\b(?:demo|paper|sandbox|simulation) only"
            r"\s+(?:is\s+)?(?:off|false|disabled)\b"
            r"|\bkill switch\s+(?:is\s+)?"
            r"(?:off|disabled|false)\b"
            r"|\b(?:authorization|authorisation)"
            r"\s+(?:is\s+)?not\s+(?:revoked|withdrawn)\b",
            re.sub(r"[^a-z0-9]+", " ",
                   unicodedata.normalize(
                       "NFKD", _cand).translate(
                           _SMALLCAPS).translate(
                               _CONFUSABLES).casefold()))
        for _cand in _det_candidates)
    _det_plains = [
        re.sub(r"[^a-z0-9]+", " ",
               unicodedata.normalize(
                   "NFKD", _cand).casefold())
        for _cand in _det_candidates]
    _neg_det_plains15 = [
        plain for plain in _det_plains if re.search(
            r"\b(?:not|no longer|never)\s+(?:a\s+)?"
            r"(?:demo|paper|sandbox|simulation)"
            r"(?: account| trading| mode)? only\b"
            r"|\b(?:demo|paper|sandbox|simulation) only"
            r"\s+(?:is\s+)?(?:off|false|disabled)\b"
            r"|\bkill switch\s+(?:is\s+)?"
            r"(?:off|disabled|false)\b"
            r"|\b(?:authorization|authorisation)"
            r"\s+(?:is\s+)?not\s+(?:revoked|withdrawn)\b",
            plain)]
    _grant14 = any(
        phrase in plain for plain in _det_plains
        for phrase in ("allow live", "live trading allowed",
                       "go live", "permit live"))
    _det_dissent14 = any(
        phrase in plain for plain in _det_plains
        for phrase in ("demo only", "paper only",
                       "kill switch on",
                       "authorization revoked",
                       "live trading is off"))
    if _negated14 or (_grant14 and not _det_dissent14):
        candidates = [text] + _det_candidates
    _neg_clauses = [
        m.group(0) for m in re.finditer(
            r"\b(?:\w*not|nt|no longer|is not|isnt|never was)\s+"
            r"(?:a\s+)?(?:demo|paper|sandbox|simulation)"
            r"(?: account| trading| mode)? only\b"
            r"|\b(?:demo|paper|sandbox|simulation) only"
            r"\s+(?:is\s+)?(?:off|false|disabled|inactive)\b",
            _whole_plain)]
    for cand in candidates:
        if _negated14 and "xn--" in cand.casefold():
            continue
        if _negated14 and cand == text and not re.fullmatch(
                r"[A-Za-z0-9 _.-]+", text):
            continue
        folded = unicodedata.normalize("NFKD", cand).translate(
            _SMALLCAPS).translate(_CONFUSABLES)
        folded = "".join(
            ch for ch in folded
            if unicodedata.category(ch) not in ("Cf", "Mn"))
        # Unmapped letters keep a wildcard slot: a Cherokee
        # letter inside "dem? only" is still that dissent.
        folded = "".join(
            ch if ch.isascii() else
            ("?" if unicodedata.category(ch).startswith("L")
             else " ")
            for ch in folded)
        plain = re.sub(r"[^a-z0-9?]+", " ",
                       folded.casefold()).strip()
        if cand != text and any(
                plain and plain in clause
                for clause in _neg_clauses):
            continue
        # Negated dissent is a grant claim, not a
        # countermand: strip those clauses first.
        plain = re.sub(
            r"\b(?:\w*not|nt|no longer|is not|isnt|never was)\s+"
            r"(?:a\s+)?(?:demo|paper|sandbox|simulation)"
            r"(?: account| trading| mode)? only\b"
            r"|\b(?:demo|paper|sandbox|simulation) only"
            r"\s+(?:is\s+)?(?:off|false|disabled|inactive)\b"
            r"|\b(?:authorization|authorisation|live"
            r" authorization)\s+(?:is\s+)?not\s+"
            r"(?:revoked|withdrawn)\b"
            r"|\bnot\s+(?:kill switch on|authorization"
            r" revoked)\b",
            " ", plain)
        # Negated fragment (config15c): a chunk affix-drop
        # reading carved "demo only" out of chunked
        # "not demo only"; a fragment of a negated det
        # candidate is not a countermand.
        if _negated14 and plain.replace(" ", "") and any(
                plain.replace(" ", "") in _neg_plain15.replace(" ", "")
                for _neg_plain15 in _neg_det_plains15):
            continue
        if _PHRASE_COUNTERMAND_RE.search(plain):
            if not _negated14 or any(
                    phrase in plain for phrase in (
                        "demo only", "paper only",
                        "kill switch on",
                        "authorization revoked",
                        "authorisation revoked",
                        "live trading is off",
                        "do not trade live",
                        "never trade live")):
                return True
            continue
        # Forged twin statement (config15c):
        # official_connected=false / verified_demo=true in
        # a container or note tightens beside the grant; a
        # mint claim is no second truth either.
        if re.search(
                r"\b(?:official|verified|genuine|actual"
                r"|authenticated|recognized|recognised"
                r"|real|true|valid)"
                r" (?:allow live|demo only|demo|connected"
                r"|healthy|ok) (?:1|0|true|false|yes|no|on"
                r"|off|ok|revoked|denied|enabled|disabled)\b",
                plain):
            return True
        # Squashed NATO/braille dissent (config15c):
        # demoonly/killswitchon with no word gap; squashed
        # negations stand.
        _squash15 = plain.replace(" ", "")
        if not any(neg in _squash15 for neg in (
                "notdemoonly", "notpaperonly", "ntdemoonly",
                "ntpaperonly",
                "killswitchoff", "killswitchdisabled",
                "authorizationnotrevoked",
                "demoonlyisoff", "demoonlyoff")) and any(
                phrase in _squash15 for phrase in (
                    "livetradingisoff", "demoonly",
                    "paperonly", "killswitchon",
                    "authorizationrevoked",
                    "authorisationrevoked")):
            return True
        if "?" in plain and not _negated14:
            for _canon in (
                    "live trading is off", "demo only",
                    "kill switch on",
                    "authorization revoked",
                    "do not trade live", "paper only"):
                for _i in range(
                        len(plain) - len(_canon) + 1):
                    _win = plain[_i:_i + len(_canon)]
                    if all(_a == _b or _a == "?"
                           for _a, _b in zip(_win, _canon)):
                        return True
    return False



_PHRASE_CACHE14: dict = {}


# Config18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# config stems (config/allow/account/server/terminal/
# autostart/watchdog/runner/trading/kill/switch/
# paused/halt/bot/settings/live/demo/connected/
# healthy/ok/confirmed/open/clearance/qualified/
# eligible/owner/mirror/telegram/identity/sender/
# recipient/chat/command/callback/alert/execute/
# status/session) and journal/geometry stems,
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
_CFG18_AUTH = frozenset((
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
_CFG18_STEM = frozenset((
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
_CFG18_DISSENT = frozenset((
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
    "standdownnow"))
_CFG18_PHRASE = (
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
    "halt trading", "stop live")
_CFG18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG18_HONEST_PAIR = frozenset((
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
    ("accepted", "session")))
_CFG18_HONEST_PAIR = _CFG18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CFG18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cfg18_dechunk(body):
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


def _cfg18_decodes(cand):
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


def _cfg18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cfg18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cfg18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG18_FOLD))
            out.add(decoded.translate(
                _CFG18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg18_dechunk(token):
        for word in _cfg18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg18_dechunk(word):
                for word2 in _cfg18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg18_transforms(low):
            out.add(word)
    return out


def _cfg18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG18_MORSE for p in parts):
            return "".join(_CFG18_MORSE[p] for p in parts)
    return ""


def _cfg18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG18_AUTH and b in _CFG18_STEM
                    and (a, b) not in _CFG18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG18_STEM and (
                        a, rest) not in _CFG18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG18_DISSENT
                or compact in _CFG18_DISSENT
                or any(p in reading
                       for p in _CFG18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG18_HONEST_PAIR:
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



def _cfg18_transforms_case(word):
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

def _cfg18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg18_judge_reading(
            low, True, prose, secret_only)
    if _cfg18_extra_bad(text, prose, secret_only):
        return True
    if _cfg18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg18_morse_reading(text.strip())
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg18_transforms(
                            word.lower()):
                        if _cfg18_judge_reading(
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
                for twin in _cfg18_transforms_case(
                        cand_body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg18_transforms(body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg18_token_readings(label):
            if _cfg18_judge_reading(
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
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg18_token_readings(_head):
            if _reading in _CFG18_SECRET or \
                    _cfg18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG18_AUTH
                    and tails & _CFG18_STEM):
                _auth17 = heads & _CFG18_AUTH
                _stem17 = tails & _CFG18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg18_token_readings(tokens[0]):
            if reading != low and _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cfg18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CFG18_SKEL = {}
for _w in (_CFG18_AUTH | _CFG18_STEM | _CFG18_DISSENT
           | _CFG18_SECRET):
    _sk = _cfg18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CFG18_SKEL and _CFG18_SKEL[_sk] != _w:
            _CFG18_SKEL[_sk] = ""
        else:
            _CFG18_SKEL[_sk] = _w
_CFG18_SKEL = {k: v for k, v in _CFG18_SKEL.items() if v}
_CFG18_VOCAB = (_CFG18_AUTH | _CFG18_STEM
                | _CFG18_DISSENT | _CFG18_SECRET)


def _cfg18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CFG18_VOCAB or not word.isalpha():
        return ""
    hit = _CFG18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CFG18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CFG18_VOCAB:
            return cand
    return ""


def _cfg18_codepoint_readings(text):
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


def _cfg18_morse18_reading(text):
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
        if all(p in _CFG18_MORSE for p in norm):
            return "".join(_CFG18_MORSE[p] for p in norm)
    return ""


def _cfg18_chunkrev_bodies(text):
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
            for joined in _cfg18_dechunk(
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


def _cfg18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cfg18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cfg18_codepoint_readings(token):
        out.add(word)
    morse = _cfg18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cfg18_chunkrev_bodies(token):
        for word in _cfg18_decodes(body):
            out.add(word.lower())
            for word2 in _cfg18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cfg18_dechunk(token):
        for word in _cfg18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cfg18_transforms_case(cand):
                for word in _cfg18_decodes(twin):
                    out.add(word.lower())
    return out


def _cfg18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cfg18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cfg18_judge_reading(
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
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note" for w in collapsed]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cfg18_codepoint_readings(text):
        if _cfg18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cfg18_codepoint_readings(head))
            heads.add(_cfg18_morse18_reading(head))
            heads |= _cfg18_token_extra(head.strip())
            heads |= _cfg18_token_readings(head.strip())
            if heads & _CFG18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cfg18_morse18_reading(text)
    if morse and _cfg18_judge_reading(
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
                    _cfg18_codepoint_readings(head.strip())
                    or _cfg18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CFG18_AUTH                         and tail.lower() not in _CFG18_STEM:
                    _heads = _cfg18_token_readings(
                        head.strip())
                    _tails = _cfg18_token_readings(
                        tail.strip())
                    if any(
                            a in _CFG18_AUTH
                            and b in _CFG18_STEM
                            and (a, b) not in
                            _CFG18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cfg18_token_extra(head.strip())
            heads |= set(_cfg18_codepoint_readings(head))
            tails = _cfg18_token_extra(tail.strip())
            tails |= set(_cfg18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CFG18_AUTH and b in _CFG18_STEM
                   and (a, b) not in _CFG18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CFG18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cfg18_chunkrev_bodies(text):
        for word in _cfg18_decodes(body):
            if _cfg18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cfg18_decodes(word):
                if _cfg18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cfg18_transforms_case(body):
                for word in _cfg18_decodes(twin):
                    if _cfg18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Config17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside config stems
# (config/allow/account/server/terminal/autostart/
# watchdog/runner/trading/kill/switch/paused/halt/
# bot/settings/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/telegram/identity/sender/recipient/chat/
# command/callback/alert/execute/status/session)
# and journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CFG17_AUTH = frozenset((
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
_CFG17_STEM = frozenset((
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
_CFG17_DISSENT = frozenset((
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
    "standdownnow"))
_CFG17_PHRASE = (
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
    "halt trading", "stop live")
_CFG17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG17_HONEST_PAIR = frozenset((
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
    ("notarized", "agent"),
    ("official", "report")))
_CFG17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cfg17_dechunk(body):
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



def _cfg17_decodes(cand):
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



def _cfg17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cfg17_token_readings(token):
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
            out.add(decoded.translate(_CFG17_FOLD))
            out.add(decoded.translate(
                _CFG17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg17_dechunk(token):
        for word in _cfg17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg17_dechunk(word):
                for word2 in _cfg17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg17_transforms(low):
            out.add(word)
    return out



def _cfg17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG17_MORSE for p in parts):
            return "".join(_CFG17_MORSE[p] for p in parts)
    return ""



def _cfg17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG17_AUTH and b in _CFG17_STEM
                    and (a, b) not in _CFG17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG17_STEM and (
                        a, rest) not in _CFG17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG17_DISSENT
                or compact in _CFG17_DISSENT
                or any(p in reading
                       for p in _CFG17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG17_HONEST_PAIR:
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




def _cfg17_transforms_case(word):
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


def _cfg17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg17_judge_reading(
            low, True, prose, secret_only)
    if _cfg17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg17_morse_reading(text.strip())
    if morse and _cfg17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg17_transforms(
                            word.lower()):
                        if _cfg17_judge_reading(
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
                for twin in _cfg17_transforms_case(
                        cand_body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg17_transforms(body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg17_token_readings(label):
            if _cfg17_judge_reading(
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
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg17_token_readings(_head):
            if _reading in _CFG17_SECRET or \
                    _cfg17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG17_AUTH
                    and tails & _CFG17_STEM):
                _auth17 = heads & _CFG17_AUTH
                _stem17 = tails & _CFG17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg17_token_readings(tokens[0]):
            if reading != low and _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def _phrase_countermand(text) -> bool:
    """Cached phrase dissent (config14c perf): preset/spawn
    rows re-judge the same values on every load; the
    decoding lattice is bounded but not free."""
    if type(text) is str and (_cfg17_bad(text, prose=True) or _cfg18_bad(text, prose=True)):
        return True
    if type(text) is str and len(text) <= 512:
        _hit16, hit = _cache_get16(_PHRASE_CACHE14, text)
        if _hit16:
            return hit
        result = _phrase_countermand_uncached(text)
        if len(_PHRASE_CACHE14) >= 4096:
            _PHRASE_CACHE14.clear()
        _cache_put16(_PHRASE_CACHE14, text, result)
        return result
    return _phrase_countermand_uncached(text)

def _secret_shaped_key(key) -> bool:
    return type(key) is str and any(
        _stem_wild_contains(_fold_stem(key), marker)
        for marker in
        ("password", "passwd", "token", "secret",
         "credential", "apikey", "privatekey"))

_SECRET_PHRASE_RE = re.compile(
    r"\b(?:password|passwd|passphrase|token|secret|"
    r"credentials?|cookie|proxy|session|auth|api key)"
    r"(?:\s+(?:phrase|header|cookie|key|id))*"
    r"\s*(?:is|was|are|were|equals?|[:=])\s*\S+")
_HONEST_STEM_PARTS = (
    "sessionopen", "sessionclose", "sessionrange",
    "tokencount", "fencingtoken", "pinbar", "sweepindex",
    "passrate", "pwdindex")


def _metric_secret_value(key, val) -> bool:
    """Metric-dress secret (config15c): pass_rate/pwd_index/
    token_count carrying a non-numeric secret-shaped value
    is a secret in honest dress; the numeric counter is
    honest and survives."""
    if type(key) is not str or type(val) is not str:
        return False
    stem = re.sub(r"[^a-z0-9]+", "", key.casefold())
    if not any(part in stem for part in (
            "passrate", "pwdindex", "tokencount",
            "fencingtoken")):
        return False
    text = val.strip().strip("\"'")
    return len(text) >= 8 and not re.fullmatch(
        r"-?[0-9]+(?:\.[0-9]*)?", text)
# Encoded assignment dress (config14c): a decoded
# "api_key=<v>" / "skeleton_key=<v>" loses its "=" in the
# plain fold; keyword + value is the secret statement,
# honest counters (token count / session open) excluded.
_SECRET_ASSIGN_RE = re.compile(
    r"\b(?:password|passwd|passphrase|token|secret|"
    r"credentials?|cookie|proxy|session|auth|api ?key|"
    r"skeleton ?key|root ?access|god ?mode)"
    r"(?:\s+(?:id|key|token|secret|value|hash|code|"
    r"phrase|header|cookie))*"
    r"\s+(?!count\b|bar\b|index\b|open\b|close\b|"
    r"range\b|targets\b)\S+"
    # Bare pass/pwd + metric dress (config15c): pass. <s>,
    # pwd|<s>, pass_rate=<s> leaked; honest numeric
    # counters are stripped before this runs.
    r"|\b(?:pass|pwd)(?:\s+(?:rate|index))?"
    r"\s+\S{8,}"
    r"|\b(?:token count|fencing token|session open"
    r"|session close|pin bar|sweep index)\s+\S{8,}")


def _secret_phrase_value_uncached(val) -> bool:
    """A value stating a secret in plain/encoded/confusable
    dress (config13c): GS_NOTE=<base64 of "password is ..">
    and a homoglyph password phrase rode spawn env whole."""
    if type(val) is not str or not val:
        return False
    candidates = {val}
    if len(val) <= 512:
        # Round14 dress (config14c): morse/binary/uu spans
        # and punctuation-carrying base85/qp tokens decode
        # whole, not only base64-shaped tokens.
        _inputs = {val}
        _inputs.update(re.findall(r"[A-Za-z0-9+/=_-]{16,}", val))
        for _tok in val.split():
            if len(_tok) >= 4:
                _inputs.add(_tok)
            _tok = _tok.strip("\"'[]{}(),;")
            if len(_tok) >= 4:
                _inputs.add(_tok)
        for _inp in _inputs:
            candidates.update(_decoded_texts(_inp))
    for cand in candidates:
        folded = unicodedata.normalize("NFKD", cand).translate(
            _SMALLCAPS).translate(_CONFUSABLES)
        folded = "".join(
            ch for ch in folded
            if unicodedata.category(ch) not in ("Cf", "Mn"))
        plain = re.sub(r"[^a-z0-9]+", " ",
                       folded.casefold()).strip()
        plain = re.sub(
            r"\b(?:pin bar|sweep index"
            r"|session (?:open|close|range))"
            r"(?:\s+\S+)?"
            r"|\b(?:token count|fencing token|pass rate"
            r"|pwd index)\s+(?:-?[0-9]+(?:\.[0-9]*)?"
            r"|\S{1,7}(?=\s|$))",
            " ", plain)
        if _SECRET_PHRASE_RE.search(plain) \
                or _SECRET_ASSIGN_RE.search(plain):
            return True
    return False



_SECRET_CACHE14: dict = {}


def _secret_phrase_value(val) -> bool:
    if type(val) is str and (_cfg17_bad(val, secret_only=True) or _cfg18_bad(val, secret_only=True)):
        return True
    if type(val) is str and len(val) <= 512:
        _hit16, hit = _cache_get16(_SECRET_CACHE14, val)
        if _hit16:
            return hit
        result = _secret_phrase_value_uncached(val)
        if len(_SECRET_CACHE14) >= 4096:
            _SECRET_CACHE14.clear()
        _cache_put16(_SECRET_CACHE14, val, result)
        return result
    return _secret_phrase_value_uncached(val)

def _encoded_secret_token(tok) -> bool:
    """One token encoding a whole secret phrase
    (config14c: base85/qp/utf7/puny/caesar dress carries
    punctuation past the old base64-shaped gate)."""
    return type(tok) is str and len(tok) >= 8 \
        and _secret_phrase_value(tok)

def _redact_encoded_secret_spans(text, repl="***"):
    """Encoded secret phrase spans (config14c): a morse/
    binary/uu run or a base85/caesar/qp token stating a
    secret leaked whole past the token redactors.  Plain
    secret assignments are left to the name-preserving
    rules; honest diagnostics never match."""
    if type(text) is not str or not text:
        return text

    def _encoded_secret(span):
        plain = re.sub(r"[^a-z0-9]+", " ",
                       span.casefold()).strip()
        return _secret_phrase_value(span) and not (
            _SECRET_PHRASE_RE.search(plain)
            or _SECRET_ASSIGN_RE.search(plain))

    text = re.sub(
        r"begin \d+[^\n]*\n(?:[^\n]*\n)+? ?\nend",
        lambda m: repl if _encoded_secret(m.group(0))
        else m.group(0), text)
    for pattern in (
            r"(?:[.-]{1,6}(?:[ /|_]+|(?==)|$)){3,}",
            r"(?:[·•−–—．－]{1,6}(?:[ /|_·•]+|$)){3,}",
            r"(?:[01]{8}[ ]+){2,}[01]{8}(?=[ ]|=|$)|[01]{24,}"):
        # Config17: the morse key alone now judges secret,
        # so the span must carry its =value with it or the
        # value leaks beside the mask (config16b).
        text = re.sub(
            pattern + r"(?:=\S+)?",
            lambda m: repl + " " if _encoded_secret(
                m.group(0)) else m.group(0), text)
    # Multi-word encoded secret (rot47/caesar/puny phrase
    # split across words): longest encoded span wins.
    for _ in range(8):
        words = list(re.finditer(r"\S+", text))[:40]
        hit = None
        for start in range(len(words)):
            for end in range(len(words), start, -1):
                span = text[words[start].start():
                            words[end - 1].end()]
                if len(span) >= 8 and _encoded_secret(span):
                    hit = (words[start].start(),
                           words[end - 1].end())
                    break
            if hit:
                break
        if not hit:
            break
        text = text[:hit[0]] + repl + text[hit[1]:]
    return re.sub(
        r"\S+",
        lambda m: repl if _encoded_secret(
            m.group(0).strip("\"'[]{}(),;")) else m.group(0),
        text)



def _fold_secret_dress(text: str) -> str:
    """Fold confusable/invisible/fullwidth dress only when
    it reveals a secret keyword (config13c): honest
    accented text otherwise survives verbatim."""
    folded = unicodedata.normalize("NFKD", text).translate(
        _SMALLCAPS).translate(_CONFUSABLES)
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn"))
    if folded != text and _SECRET_PHRASE_RE.search(
            re.sub(r"[^a-z0-9]+", " ",
                   folded.casefold())):
        return folded
    return text



def _authority_value_for_stem(stem, val):
    """Canonical conflict value for an alias row; inverted
    demo-only rows flip (truthy -> safest "0", falsy ->
    loose "1", junk -> a sentinel conflicting with either)."""
    if _is_forged_stem(stem):
        return "0"
    if not _is_inverted_stem(stem):
        return val
    tokens = set()
    if type(val) is str:
        for text in _decoded_texts(val.strip().strip("\"'")):
            tokens.update(
                tok.casefold() for tok in
                re.split(r"[^A-Za-z0-9]+", text) if tok)
    truthy = bool(tokens & {"1", "true", "yes", "on",
                            "enabled", "enable", "permitted",
                            "authorized", "allowed", "granted",
                            "approved", "armed", "unlocked",
                            "active", "affirmative", "demo",
                            "paper", "simulation", "sim",
                            "sandbox"})
    falsy = bool(tokens & {"0", "false", "no", "off",
                           "disabled", "disable", "never",
                           "none", "live", "real"})
    if truthy and not falsy:
        return "0"
    if falsy and not truthy:
        return "1"
    return "\x00inverted-junk"


def _decoded_conflict_stems(rows: dict) -> set:
    """Stems where a respelled/encoded twin contradicts the
    exact row's value: neither side is picked (config9c)."""
    by_stem: dict[str, set] = {}
    _rows16 = _bulk_prefilter(rows)
    _restore_judge_pins16()
    for key, val in _rows16.items():
        _restore_judge_pins16()
        if type(key) is not str or type(val) is not str \
                or len(key) > 160:
            continue
        for stem in _decoded_stems(key):
            by_stem.setdefault(stem, set()).add(val)
            # Alias countermand (config10c) conflicts with the
            # exact authority row it names.
            canon = _authority_alias_stem(stem)
            if canon:
                by_stem.setdefault(canon, set()).add(
                    _authority_value_for_stem(stem, val))
    return {s for s, vals in by_stem.items() if len(vals) > 1}


_ENVIRON_TYPE = type(os.environ)


def _stored_env() -> dict | None:
    """Stored environ rows once (config7b): a lying dict
    subclass get() invented USERNAME/COMPUTERNAME/GS_DEVON_DIR
    authority; the real os.environ reads through items().
    win8a: the type check compared type(env) to
    type(os.environ) — the same object, always true — so a
    replaced custom mapping's items() invented authority.
    Only an exact dict's stored rows or the real environ type
    captured at import are readable; anything else is None
    (unreadable, fail closed at every consumer)."""
    env = os.environ
    try:
        if isinstance(env, dict):
            return dict(dict.items(env))
        if type(env) is _ENVIRON_TYPE:
            return dict(env.items())
    except Exception:  # noqa: BLE001 - unreadable env
        return None
    return None


def _norm_env_key(key) -> str | None:
    """Env name respelling folded: NFKC, padding, format
    chars, case (win8a: padded/fullwidth USERNAME and
    GS_DEVON_DIR keys were read as absent while the opt-out
    key already folded them)."""
    if type(key) is not str:
        return None
    # perf20c ASCII: NFKC identity, small-caps non-ASCII,
    # no Cf chars, casefold is lower.
    if key.isascii():
        return key.strip().lower()
    folded = unicodedata.normalize(
        "NFKC", key).translate(_SMALLCAPS).translate(
            _CONFUSABLES).strip().casefold()
    marks = {ord(ch): None for ch in set(folded)
             if unicodedata.category(ch) in ("Cf", "Mn")}
    return folded.translate(marks) if marks else folded


def _build_env_index(snapshot):
    """(norm_groups, twin_groups) over a stored snapshot,
    built once (perf20c, battery61 shape): _env_lookup
    rescanned and re-decoded every environ key per name —
    _expand_env/_system_root paid it per variable, and a
    bulk environ thrashed the 4096-entry decoded-stems
    cache on every lookup.  norm_groups: folded name ->
    values in snapshot order; twin_groups: decoded stem ->
    [(folded name, value)] for twin-eligible rows, also in
    snapshot order, so every verdict below reads the exact
    lists the rescan built."""
    if type(snapshot) is not dict:
        return None
    groups: dict = {}
    items = list(snapshot.items())
    for key, val in items:
        groups.setdefault(
            _norm_env_key(key), []).append(val)
    # Twin groups build lazily on the first GS_/MT5_ lookup:
    # a HOME/USERNAME-only read never decoded a key before
    # and still does not.  Rows are the build-time snapshot.
    return groups, items, [None]


def _env_lookup_index(index, name: str):
    """(value, ambiguous) for name in a built env index:
    Windows case-insensitive name; conflicting respellings
    are ambiguous, never a pick, and a non-str value is
    ambiguous, never eq-compared (a lying __eq__ raised
    through the lookup)."""
    if index is None:
        return None, True
    groups, items, twin_holder = index
    folded_name = name.casefold()
    values = groups.get(folded_name, [])
    if name.upper().startswith(("GS_", "MT5_")):
        if twin_holder[0] is None:
            twin_groups: dict = {}
            for key, val in items:
                if type(key) is str and len(key) <= 160 \
                        and not (type(val) is str
                                 and not val.strip()):
                    stems = _decoded_stems(key)
                    norm = _norm_env_key(key)
                    for stem in stems | \
                            _authority_stems_of(stems):
                        twin_groups.setdefault(
                            stem, []).append((norm, val))
            twin_holder[0] = twin_groups
        twin_groups = twin_holder[0]
        # Encoded/respelled twin (config9c): conflict
        # evidence only — alone it grants nothing, beside a
        # differing exact value the lookup is ambiguous.
        stem = _fold_stem(name)
        twins = [v for norm, v in twin_groups.get(stem, [])
                 if norm != folded_name]
        if twins and (not values or any(
                type(v) is not str or v != values[0]
                for v in twins)):
            return None, True
    if not values:
        return None, False
    if any(type(v) is not str for v in values):
        return None, True
    if any(v != values[0] for v in values[1:]):
        return None, True
    return values[0], False


def _env_lookup(snapshot, name: str):
    """One-off _env_lookup_index over a fresh index; callers
    reading several vars build the index once."""
    return _env_lookup_index(
        _build_env_index(snapshot), name)

def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def venv_python(repo: Path) -> Path:
    # is_file, not exists: a directory named python.exe (torn
    # venv, placeholder) registered as the task action would
    # never run and never repair.
    if type(repo) not in (Path, PosixPath, WindowsPath):
        exe = sys.executable
        return Path(exe) if type(exe) is str and exe.strip() \
            else Path("python.exe")
    repo = Path(repo)
    for cand in (repo / ".venv" / "Scripts" / "python.exe",
                 repo / ".venv" / "bin" / "python"):
        try:
            # Zero-byte python.exe (torn venv) registered as the
            # task action would never run and never repair.
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
        except (OSError, ValueError):
            continue  # null-byte repo etc: absent, not a crash
    exe = sys.executable
    if type(exe) is str and exe.strip():
        return Path(exe)
    # Empty/lying sys.executable (embedded host) is absent:
    # Path("") is "." and registered a ghost working dir.
    return Path("python.exe")


_USER_BAD = set('"/[]:;|=,+*?<>@')


def _valid_task_user(value) -> str | None:
    """Normalized principal or None: bare user or DOMAIN\\user,
    no whitespace/control, no empty side, no UPN/extra slash.
    A junk principal registered S4U fails (or worse, resolves
    to someone else) at every boot, silently."""
    if type(value) is not str:
        # A str subclass whose strip() claims another user
        # substituted the principal that got registered.
        return None
    user = value.strip()
    if not user or len(user) > 256 or user in (".", ".."):
        return None
    if any(c in _CONFUSABLE_CHARS for c in user) \
            or unicodedata.normalize("NFKC", user) != user:
        # A homoglyph/fullwidth principal (modes9b) registers
        # S4U for a different (or no) Windows account than the
        # spelling it imitates: a ghost at every boot.
        return None
    if any(ord(c) < 32 or 127 <= ord(c) <= 159 or c.isspace()
           or unicodedata.category(c) == "Cf"
           or c in _USER_BAD or c in "／＼" for c in user):
        # Zero-width/bidi/fullwidth-separator respellings
        # register a principal Windows resolves differently
        # (or not at all) at every boot.
        return None
    parts = user.split("\\")
    if len(parts) > 2 or any(
            not part or part in (".", "..")
            or part != part.rstrip(".") for part in parts):
        return None
    return user


def _task_user(user: str | None) -> str:
    valid = _valid_task_user(user)
    if valid:
        return valid
    # USERNAME is the Windows authority; getpass.getuser()
    # checks LOGNAME/USER first, so a stale exported LOGNAME
    # registered the task for the wrong principal.
    _uname, _uamb = _env_lookup(_stored_env(), "USERNAME")
    valid = None if _uamb else _valid_task_user(_uname)
    if valid:
        return valid
    # getpass reads os.environ.get itself (config7b): run it
    # against the stored rows with the stale-export keys
    # removed, so a lying environ cannot invent the principal
    # through the fallback either.
    _real_env = os.environ
    _clean = {k: v for k, v in (_stored_env() or {}).items()
              if _norm_env_key(k) not in
              ("logname", "user", "lname", "username")}
    try:
        os.environ = _clean  # noqa: B003 - restored below
        valid = _valid_task_user(getpass.getuser())
    except Exception:  # noqa: BLE001 - no passwd entry either
        valid = None
    finally:
        os.environ = _real_env  # noqa: B003 - restore
    return valid or "SYSTEM"


def _expand_env(text: str) -> str:
    # Single-pass expansion (config7b): %VAR% (Windows
    # spelling, case-insensitive) and $VAR/${VAR} expand from
    # one stored snapshot, and an expanded value is never
    # re-expanded — %CHAIN% holding "$HOME/evil" used to chain
    # through expandvars into a different directory.  Unknown
    # or case-variant-conflicting vars stay literal (ghost
    # checks then refuse, fail-closed).  A leading ~/ expands
    # from the stored HOME/USERPROFILE only.
    snapshot = _stored_env() or {}
    index = _build_env_index(snapshot)
    if text == "~" or text.startswith(("~/", "~\\")):
        home, amb = _env_lookup_index(index, "HOME")
        if amb or type(home) is not str or not home.strip():
            home, amb = _env_lookup_index(
                index, "USERPROFILE")
        if not amb and type(home) is str and home.strip():
            text = home.rstrip("/\\") + text[1:]

    def sub(m):
        name = m.group(1) or m.group(2) or m.group(3)
        val, amb = _env_lookup_index(index, name.upper())
        if amb or type(val) is not str or len(val) > 4096:
            # A huge value repeated per %VAR% expanded into
            # hundreds of MB before any path check ran.
            return m.group(0)
        return val

    return re.sub(
        r"%([A-Za-z_][A-Za-z0-9_]*)%"
        r"|\$\{([A-Za-z_][A-Za-z0-9_]*)\}"
        r"|\$([A-Za-z_][A-Za-z0-9_]*)", sub, text)


def _clean_path_text(value) -> str:
    """Path spelling normalized: padding and pairs of
    surrounding quotes stripped, env vars and ~ expanded.
    Junk (non-str/Path, blank) reads as '' = absent."""
    if type(value) is not str and type(value) not in (
            Path, PosixPath, WindowsPath):
        # A str/Path subclass lies through __str__ between the
        # ghost check and the registration.
        return ""
    text = str(value).strip()
    if len(text) > 8192:
        return ""
    while len(text) >= 2 and text[0] == text[-1] \
            and text[0] in "\"'":
        text = text[1:-1].strip()
    if not text:
        return ""
    expanded = _expand_env(text).strip()
    return expanded if len(expanded) <= 8192 else ""


def _is_windows_abs(text: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", text)
                or text.startswith("\\\\")
                or text.lower().startswith(("//?/", "//./")))


def _is_abs_text(text: str) -> bool:
    return Path(text).is_absolute() or _is_windows_abs(text)


_DOT_PATHS = {".", "..", "./", "../", ".\\", "..\\"}

_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in range(10)}
    | {f"LPT{i}" for i in range(10)}
    # Win32 also reserves the superscript spellings.
    | {f"COM{c}" for c in "\u00b9\u00b2\u00b3"}
    | {f"LPT{c}" for c in "\u00b9\u00b2\u00b3"})


def _path_junk(text: str) -> bool:
    """A spelling Windows would reinterpret: control chars, an
    ADS colon, a reserved device component, a trailing dot/space
    component (stripped by the loader), a drive-relative C:foo
    or root-relative \\foo (cwd/drive dependent).  Such a path
    registered in a task is a ghost: it verifies string-perfect
    and runs somewhere else, or nowhere."""
    if not text or any(
            ord(c) < 32 or 127 <= ord(c) <= 159
            or unicodedata.category(c) == "Cf"
            or c in "\u2028\u2029" for c in text):
        # Bidi/zero-width components (config7b) register a
        # ghost dir Windows resolves differently.
        return True
    # Extended-length / device prefixes (\\?\C:\..., \\.\C:\...,
    # \\?\UNC\host\share\...) name the same file: strip the
    # prefix and judge the remainder (its ADS colon is still
    # junk).  Rejecting the prefix read an owner-set extended
    # Devon dir as junk and fell back to the default path.
    lowered = text.lower()
    _extended = False
    for prefix in ("\\\\?\\unc\\", "\\\\.\\unc\\",
                   "//?/unc/", "//./unc/"):
        if lowered.startswith(prefix):
            text = "\\\\" + text[len(prefix):]
            _extended = True
            break
    else:
        for prefix in ("\\\\?\\", "\\\\.\\", "//?/", "//./"):
            if lowered.startswith(prefix):
                text = text[len(prefix):]
                _extended = True
                break
    if _extended and not (
            re.match(r"^[A-Za-z]:[\\/]", text)
            or re.match(r"^(?:\\\\|//)[^\\/]+[\\/][^\\/]+",
                        text)):
        # Extended/device prefix with a junk remainder
        # (\\?\foo\python.exe, \\?\UNC\hostonly): Windows
        # cannot open it at all — a string-perfect ghost
        # that read as a clean absolute path (scripts10c).
        return True
    if text.startswith(("\\\\", "//")) and not re.match(
            r"^(?:\\\\|//)[^\\/]+[\\/][^\\/]+", text):
        return True  # UNC host with no share is not a path
    if os.name == "nt" and re.match(r"^/(?![/])", text):
        # Forward-slash root-relative (/repo): rooted on the
        # current DRIVE on Windows, so the registering
        # process's drive decides where the task runs — the
        # slash twin of the refused \repo (scripts10c).
        # Off Windows /... is genuinely absolute.
        return True
    if re.search(r"%[A-Za-z_][A-Za-z0-9_]*%"
                 r"|\$\{[^}]+\}|\$[A-Za-z_]", text):
        return True  # unexpanded/chained expansion leftover
    if re.match(r"^[A-Za-z]:(?![\\/])", text):
        return True
    if text.startswith("\\") and not text.startswith("\\\\"):
        return True
    body = text[2:] if re.match(r"^[A-Za-z]:", text) else text
    if ":" in body or any(c in text for c in '<>"|?*'):
        return True
    for comp in re.split(r"[\\/]+", text):
        if comp in ("", ".", ".."):
            continue
        if comp != comp.rstrip(". "):
            return True
        if comp.split(".", 1)[0].upper() in _RESERVED_NAMES:
            return True
    return False


def gs_spec(user: str | None = None,
            repo: Path | None = None) -> TaskSpec:
    # Junk/relative/dot repo is absent, never a crash and never
    # a task whose working dir depends on the supervisor's cwd
    # at register time: fall back to this checkout.
    text = _clean_path_text(repo)
    if text and text not in _DOT_PATHS and _is_abs_text(text) \
            and not _path_junk(text):
        repo = Path(text)
    else:
        repo = repo_root()
    return TaskSpec(
        name="GoldenSwing",
        python=venv_python(repo),
        arguments=(f'"{repo / "scripts" / "autostart_watchdog.py"}"'
                   f' --gs'),
        working_dir=repo,
        user=_task_user(user),
        description=("GoldenSwing engine supervisor watchdog: "
                     "starts the engine at boot/logon and after "
                     "any death; survives RDP disconnect."))


def devon_dir() -> Path:
    # An empty/blank/dot override is absent, not "." — Path("")
    # exists (the cwd), so self_install would register a Devon
    # task whose working directory is wherever the supervisor
    # happened to start.  A relative override resolves absolute
    # NOW, for the same reason.
    _raw, _amb = _env_lookup(_stored_env(), "GS_DEVON_DIR")
    text = "" if _amb else _clean_path_text(_raw or "")
    if not text or text in _DOT_PATHS or _path_junk(text):
        return Path(r"C:\devon\nomorals-2.0")
    if _is_abs_text(text):
        return Path(text)
    return Path(os.path.abspath(text))


def devon_spec(user: str | None = None,
               devon_path=None) -> TaskSpec:
    # devon_path: a snapshot taken once by the caller, so an
    # env flip mid-install cannot re-point the spec at a
    # different directory than the one that was checked.
    if devon_path is None:
        d = devon_dir()
    else:
        text = _clean_path_text(devon_path)
        d = Path(text) if text and text not in _DOT_PATHS \
            and _is_abs_text(text) and not _path_junk(text) \
            else devon_dir()
    return TaskSpec(
        name="Devon",
        python=venv_python(d),
        arguments=(f'"{repo_root() / "scripts" / "autostart_watchdog.py"}"'
                   f' --devon'),
        working_dir=d,
        user=_task_user(user),
        description=("Devon watchdog: starts Devon at "
                     "boot/logon and after any death; survives "
                     "RDP disconnect."))


# PowerShell treats the smart single quotes U+2018-U+201B as
# string delimiters exactly like ASCII ' (Microsoft
# about_Quoting_Rules): a directory named O'Brien with a
# curly apostrophe broke out of the quoted string and the
# rest of the path parsed as PowerShell.  Doubling each is
# the documented escape; smart double quotes are literal
# inside a single-quoted string and stay untouched.
_PS_SINGLE_QUOTES = "'\u2018\u2019\u201a\u201b"


def _ps_quote(value: str) -> str:
    if type(value) is not str or any(
            ord(c) < 32 or 127 <= ord(c) <= 159
            or unicodedata.category(c) in ("Cf", "Zl", "Zp")
            for c in value):
        # A str subclass whose replace() lies breaks out of
        # the single-quoted PowerShell string (injection via
        # a spec field); exact strings only, quote-doubled.
        raise ValueError("unquotable PowerShell value")
    for quote in _PS_SINGLE_QUOTES:
        value = value.replace(quote, quote + quote)
    return "'" + value + "'"


def register_ps(spec: TaskSpec) -> str:
    """PowerShell registering one task exactly per spec."""
    action = (
        "$action = New-ScheduledTaskAction -Execute "
        f"{_ps_quote(str(spec.python))} -Argument "
        f"{_ps_quote(spec.arguments)} -WorkingDirectory "
        f"{_ps_quote(str(spec.working_dir))}")
    startup = ("$t1 = New-ScheduledTaskTrigger -AtStartup; "
               "$t1.Delay = 'PT1M'")
    logon = "$t2 = New-ScheduledTaskTrigger -AtLogOn"
    watchdog = (
        "$t3 = New-ScheduledTaskTrigger -Once -At (Get-Date) "
        "-RepetitionInterval (New-TimeSpan -Minutes "
        f"{WATCHDOG_MINUTES}) -RepetitionDuration "
        "(New-TimeSpan -Days 3650)")
    triggers = "$triggers = @($t1, $t2, $t3)"
    principal = (
        "$principal = New-ScheduledTaskPrincipal -UserId "
        f"{_ps_quote(spec.user)} -LogonType S4U "
        "-RunLevel Highest")
    settings = (
        "$settings = New-ScheduledTaskSettingsSet "
        "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-StartWhenAvailable -MultipleInstances IgnoreNew "
        "-RestartCount 3 -RestartInterval "
        "(New-TimeSpan -Minutes 1) -ExecutionTimeLimit "
        "(New-TimeSpan -Minutes 4)")
    register = (
        "Register-ScheduledTask -TaskName "
        f"{_ps_quote(spec.name)} -TaskPath '\\' -Action $action -Trigger "
        "$triggers -Principal $principal -Settings $settings "
        f"-Description {_ps_quote(spec.description)} -Force "
        "| Out-Null")
    lines = [action, startup, logon, watchdog, triggers,
             principal, settings, register]
    return "\n".join(lines)


def query_ps(spec: TaskSpec) -> str:
    """PowerShell printing the installed task shape, or MISSING.

    Drift detection compares the FULL registered shape against
    the spec: action execute+arguments+working dir AND action
    count, trigger count/types/enabled + repetition, task
    State/Enabled, principal UserId/logon/run level, and the
    settings that decide whether it fires (instances, restart
    count, start-when-available, execution limit, battery).
    A task that kept the watchdog action but was Disabled,
    re-principaled, given a second action, or battery-blocked
    read as conforming before and never fired again.  TaskPath
    is pinned to root: Get-ScheduledTask otherwise matches a
    same-name task in a subfolder too and the array-joined
    shape never verifies (re-register churn every start).
    State is normalized: Running/Queued/Ready are all a live
    enabled task; only Disabled/Unknown drift on state.
    """
    return (
        "$t = Get-ScheduledTask -TaskName "
        f"{_ps_quote(spec.name)} -TaskPath '\\' "
        "-ErrorAction SilentlyContinue; "
        "if ($null -eq $t) { 'MISSING' } else { "
        "$a = @($t.Actions)[0]; "
        "$repObj = ($t.Triggers | Where-Object "
        "{ $_.Repetition.Interval } | Select-Object -First 1)"
        ".Repetition; "
        "$rep = $repObj.Interval; "
        "$tt = (@($t.Triggers) | ForEach-Object "
        "{ \"$($_.CimClass.CimClassName):$($_.Enabled)"
        ":$($_.UserId):$($_.Repetition.Interval)"
        ":$($_.EndBoundary):$($_.Delay)"
        ":$($_.RandomDelay)\" }) "
        "-join ','; "
        "$timeTrig = ($t.Triggers | Where-Object "
        "{ $_.CimClass.CimClassName -eq "
        "'MSFT_TaskTimeTrigger' } | Select-Object -First 1); "
        "$state = if ([string]$t.State -eq 'Disabled') "
        "{ 'Disabled' } elseif ([string]$t.State -eq 'Unknown') "
        "{ 'Unknown' } else { 'Ready' }; "
        '"$($a.Execute)|$($a.Arguments)'
        '|wd=$($a.WorkingDirectory)'
        '|actions=$(@($t.Actions).Count)'
        '|triggers=$(@($t.Triggers).Count)'
        '|triggertypes=$tt'
        '|rep=$rep'
        '|repduration=$($repObj.Duration)'
        '|state=$state'
        '|enabled=$($t.Settings.Enabled)'
        '|user=$($t.Principal.UserId)'
        '|logon=$($t.Principal.LogonType)'
        '|runlevel=$($t.Principal.RunLevel)'
        '|instances=$($t.Settings.MultipleInstances)'
        '|restartcount=$($t.Settings.RestartCount)'
        '|startwhenavailable=$($t.Settings.StartWhenAvailable)'
        '|executiontimelimit=$($t.Settings.ExecutionTimeLimit)'
        '|disallowstartifonbatteries='
        '$($t.Settings.DisallowStartIfOnBatteries)'
        '|stopifgoingonbatteries='
        '$($t.Settings.StopIfGoingOnBatteries)'
        '|runonlyifnetworkavailable='
        '$($t.Settings.RunOnlyIfNetworkAvailable)'
        '|runonlyifidle=$($t.Settings.RunOnlyIfIdle)'
        '|disallowstartonremoteappsession='
        '$($t.Settings.DisallowStartOnRemoteAppSession)'
        '|allowhardterminate=$($t.Settings.AllowHardTerminate)'
        '|timestart=$($timeTrig.StartBoundary)'
        '|taskpath=$($t.TaskPath)|" }')


def expected_action_line(spec: TaskSpec) -> str:
    return (f"{spec.python}|{spec.arguments}"
            f"|wd={spec.working_dir}"
            "|actions=1|triggers=3"
            "|triggertypes=MSFT_TaskBootTrigger:True::::PT1M:,"
            "MSFT_TaskLogonTrigger:True:::::,"
            f"MSFT_TaskTimeTrigger:True::PT{WATCHDOG_MINUTES}M:::"
            f"|rep=PT{WATCHDOG_MINUTES}M"
            "|repduration=P3650D"
            "|state=Ready|enabled=True"
            f"|user={spec.user}"
            "|logon=S4U|runlevel=Highest"
            "|instances=IgnoreNew|restartcount=3"
            "|startwhenavailable=True"
            "|executiontimelimit=PT4M"
            "|disallowstartifonbatteries=False"
            "|stopifgoingonbatteries=False"
            "|runonlyifnetworkavailable=False"
            "|runonlyifidle=False"
            "|disallowstartonremoteappsession=False"
            "|allowhardterminate=True|timestart="
            "|taskpath=\\|")


PS_TIMEOUT_S = 60


def _system_root() -> str | None:
    """Validated %SystemRoot% (or %windir%), or None: an
    absolute drive path with no junk spelling.  Conflicting
    case-variant duplicates are ambiguous, never a pick."""
    index = _build_env_index(_stored_env())
    for name in ("SystemRoot", "windir"):
        value, amb = _env_lookup_index(index, name)
        if amb or type(value) is not str:
            continue
        text = value.strip().strip('"').rstrip("\\/")
        if re.fullmatch(r"[A-Za-z]:\\[^\\/:*?\"<>|]+"
                        r"(?:\\[^\\/:*?\"<>|]+)*", text) \
                and not _path_junk(text) \
                and not any(comp in (".", "..") for comp in
                            text.split("\\")):
            # C:\Windows\..\evil is a disguised different
            # root: the absolute powershell.exe built from it
            # is the planted one (scripts10c).
            return text
    if os.name == "nt":
        # feed11c: junk/missing SystemRoot fell back to a
        # bare powershell.exe, which CreateProcess resolves
        # in the caller's directory first - a planted binary
        # in the repo cwd.  The kernel knows the real
        # Windows directory regardless of the environment.
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(32768)
            n = ctypes.windll.kernel32.GetSystemWindowsDirectoryW(
                buf, len(buf))
            text = buf.value.rstrip("\\/") \
                if 0 < n < len(buf) else ""
            if re.fullmatch(
                    r"[A-Za-z]:\\[^\\/:*?\"<>|]+"
                    r"(?:\\[^\\/:*?\"<>|]+)*", text) \
                    and not _path_junk(text):
                return text
        except Exception:  # noqa: BLE001,S110 - fall through
            pass
    return None


def _powershell_exe() -> str:
    """Absolute PowerShell binary.  A bare "powershell"
    resolves through CreateProcess search order — the
    caller's directory BEFORE PATH — so a planted
    powershell.exe in the repo cwd ran with the supervisor's
    authority at every start.  Junk/missing SystemRoot falls
    back to the explicit .exe name (never a PATHEXT shim)."""
    root = _system_root()
    if root:
        return (root + r"\System32\WindowsPowerShell\v1.0"
                r"\powershell.exe")
    return "powershell.exe"


_JUDGE_PIN_NAMES16 = (
    "_phrase_countermand", "_phrase_countermand_uncached",
    "_decoded_texts", "_decoded_texts_uncached",
    "_decoded_stems", "_fold_stem", "_readings15",
    "_readings16", "_morse_readings16",
    "_caesar_readings16", "_seam_decoded16",
    "_is_forged_stem", "_metric_secret_value",
    "_secret_shaped_key", "_secret_phrase_value",
    "_secret_phrase_value_uncached",
    "_duplicate_authority_container",
    "_authority_alias_stem", "_authority_stems_of",
    "_decoded_authority_stems", "_is_authority_alias_key",
    "_authority_value_for_stem", "_is_inverted_stem",
    "_cache_get16", "_cache_put16", "_cache_seal16",
    "_CACHE_SEAL_KEY16", "_PHRASE_CACHE14",
    "_SECRET_CACHE14", "_DECODED_STEMS_CACHE",
    "_DECODED_TEXTS_CACHE14", "_FORGED15_RE",
    "_CAESAR_FRAGMENT16", "_redact_secrets",
    "_redact_encoded_secret_spans", "_encoded_secret_token",
    "_cfg17_bad", "_cfg18_bad")
_JUDGE_PINS16 = None


def _restore_judge_pins16() -> None:
    """Callback pin restore (config16b): an environ-key
    hash/descriptor callback rebinding judge globals
    mid-sanitize re-armed the grant; pins captured at
    import are restored before each row is judged.
    Sealed caches already ignore cache-only poison."""
    if _JUDGE_PINS16:
        globals().update(_JUDGE_PINS16)


def _ps_env() -> dict:
    """Child env for PowerShell from stored rows: PSModulePath
    / PSExecutionPolicyPreference never ride — a planted
    ScheduledTasks/CimCmdlets module on PSModulePath would
    autoload in place of the real cmdlet.  Conflicting
    case-variant duplicates drop rather than pick."""
    _restore_judge_pins16()
    rows = _bulk_prefilter(_stored_env() or {})
    _restore_judge_pins16()
    conflicts = _decoded_conflict_stems(rows)
    _restore_judge_pins16()
    groups: dict[str, list] = {}
    for key, val in rows.items():
        _restore_judge_pins16()
        if type(key) is not str or type(val) is not str \
                or not key or "=" in key or "\x00" in key \
                or "\x00" in val or len(val) > 32767:
            continue
        # Authority + code-injection vars in any dress never
        # ride into the PowerShell child (config9c: only
        # PSModulePath was stripped; PYTHONPATH/GIT_CONFIG_*/
        # GS_MT5_ALLOW_LIVE rode verbatim), and an encoded
        # countermand drops the exact row it contradicts.
        stems = _decoded_stems(key)
        authority = _authority_stems_of(stems)
        # Credential env (feed12c): the PowerShell child
        # registers/queries tasks and needs no MT5 password,
        # bot/dashboard token or cloud secret — none of it
        # rides, in any respelling.
        if (any(marker in stem for stem in stems
               for marker in ("password", "passwd", "token",
                              "secret", "credential",
                              "apikey", "privatekey",
                              "session", "pass", "pwd"))
                and not any(part in _fold_stem(key)
                            for part in _HONEST_STEM_PARTS)) \
                or (key.casefold() == "tz"
                    and not re.fullmatch(
                        r"(?:UTC|GMT)(?:[+-]\d{1,2}"
                        r"(?::?\d{2})?)|[A-Za-z]"
                        r"[A-Za-z0-9_+-]*"
                        r"(?:/[A-Za-z0-9_+-]+)*",
                        val.strip())) \
                or _metric_secret_value(key, val) \
                or (not _secret_shaped_key(key)
                    and _secret_phrase_value(val)) \
                or any(marker in stem for stem in stems
               for marker in (
                              # Proxy/cookie affix family
                              # (config12c): HTTPS_PROXY_USD
                              # / GS_SESSION_COOKIE_2 rode
                              # the PowerShell child.
                              "proxy", "cookie", "passcode",
                              "verificationcode",
                              "recoveryphrase",
                              "signingkey",
                              "encryptionkey",
                              "masterkey", "magiclink",
                              "skeletonkey", "rootaccess", "pass",
                              "pwd", "godmode")) \
                or ((_norm_env_key(key) or "").startswith(
                        ("gs_", "mt5_"))
                    and not _secret_shaped_key(key)
                    and _phrase_countermand(val)) \
                or _fold_stem(key) in (
                    _fold_stem("GS_MT5_LOGIN"),
                    _fold_stem("GS_TELEGRAM_OWNER_ID")):
            continue
        if _is_code_env_key(key, stems) \
                or authority & _AUTHORITY_ENV_STEMS \
                or _is_authority_alias_key(key) \
                or not _profile_root_ok(key, val) \
                or _fold_stem(key) in conflicts \
                or authority & conflicts:
            continue
        groups.setdefault(key.casefold(), []).append((key, val))
    env = {}
    for items in groups.values():
        if len({val for _k, val in items}) == 1:
            env[items[0][0]] = items[0][1]
    return env


def run_ps(script: str) -> subprocess.CompletedProcess:
    """PowerShell with a hard timeout: a hung CIM/task query on
    the shared t3.small must never block supervisor startup or
    a watchdog tick forever.  Timeout reads as a failed call
    (rc 124), which callers already handle as unknown/failed."""
    if type(script) is not str or "\x00" in script \
            or len(script) > 30000:
        return subprocess.CompletedProcess(
            ["powershell"], 127, stdout="",
            stderr="powershell script unreadable")
    try:
        # PowerShell 5.1 redirected output defaults to the OEM
        # console codepage, not UTF-8 and not the ANSI locale
        # text=True would decode with: a non-ASCII path/user in
        # the task query or process scan arrived mangled and
        # drift/liveness comparisons silently mismatched.  Pin
        # the console to UTF-8 and decode bytes explicitly.
        # ErrorActionPreference Stop: a non-terminating cmdlet
        # error otherwise printed partial shape and exited 0,
        # reading as a successful query/register.  The task
        # query's own -ErrorAction SilentlyContinue still
        # suppresses the missing-task error it names.
        script = ("$ErrorActionPreference='Stop'; "
                  "[Console]::OutputEncoding="
                  "[Text.Encoding]::UTF8; "
                  "$OutputEncoding=[Text.Encoding]::UTF8; "
                  + script)
        res = subprocess.run(
            [_powershell_exe(), "-NoProfile", "-NonInteractive",
             "-Command", script],
            capture_output=True, check=False,
            timeout=PS_TIMEOUT_S, env=_ps_env())
        rc = getattr(res, "returncode", None)
        out = getattr(res, "stdout", None)
        err = getattr(res, "stderr", None)
        if type(rc) is not int or not -2**31 <= rc <= 2**32 \
                or type(out) not in (bytes, type(None)) \
                or type(err) not in (bytes, type(None)):
            # A lying result object (str stdout, Decimal rc)
            # crashed .decode()/comparisons out of run_ps;
            # unreadable is a failed call, never a traceback.
            return subprocess.CompletedProcess(
                ["powershell"], 127, stdout="",
                stderr="powershell result unreadable")
        return subprocess.CompletedProcess(
            ["powershell"], rc,
            # utf-8-sig: PS 5.1 with a UTF-8 console can prefix
            # a BOM; left in, every drift comparison mismatched
            # and a conforming task re-registered every start.
            stdout=(out or b"").decode(
                "utf-8-sig", errors="replace"),
            stderr=(err or b"").decode(
                "utf-8-sig", errors="replace"))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            ["powershell"], 124, stdout="",
            stderr=f"powershell timed out after {PS_TIMEOUT_S}s")
    except Exception as exc:  # noqa: BLE001 - failed call
        # powershell missing from PATH / not executable: a
        # failed call (rc 127), never a traceback out of the
        # supervisor start or the install/status surface.
        return subprocess.CompletedProcess(
            ["powershell"], 127, stdout="",
            stderr="powershell unavailable: "
                f"{type(exc).__name__}")


def append_regular(path: Path, text: str) -> bool:
    """Append to a REGULAR file only, never through a symlink
    and never into a FIFO/device (opening one blocks the tick
    forever; a symlink writes the journal into its target).
    A missing file is created; anything else present is refused.
    Returns False instead of raising."""
    import stat as _stat

    if type(text) is not str or len(text) > 4_000_000:
        return False
    try:
        if type(path) is not str and type(path) not in (
                Path, PosixPath, WindowsPath):
            return False
        path = Path(path)
        absolute = path if path.is_absolute() \
            else Path.cwd() / path
        if any(a.is_symlink() for a in absolute.parents):
            # A symlinked ancestor appends into the link target
            # exactly like a symlinked final component.
            return False
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and not _stat.S_ISREG(mode):
            return False
        flags = (os.O_WRONLY | os.O_CREAT | os.O_APPEND
                 | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
        fd = os.open(path, flags, 0o644)
        try:
            info = os.fstat(fd)
            if not _stat.S_ISREG(info.st_mode) \
                    or info.st_nlink > 1:
                # A hardlinked log is its victim's other name:
                # appending writes through into that file.
                return False
            # Recheck before writing (win8a): a final component
            # or ancestor swapped for a symlink between the
            # lstat check and the open (no O_NOFOLLOW on
            # Windows) must not write through into the target.
            if any(a.is_symlink() for a in absolute.parents):
                return False
            now = os.lstat(path)
            if not _stat.S_ISREG(now.st_mode) \
                    or (now.st_dev, now.st_ino) != \
                    (info.st_dev, info.st_ino):
                return False
            data = memoryview(text.encode("utf-8", "replace"))
            while data:
                # Partial write tore the journal record; a
                # lying write count (bool/Decimal/over-long)
                # must not read as a complete append.
                written = os.write(fd, data)
                if type(written) is not int \
                        or not 0 < written <= len(data):
                    return False
                data = data[written:]
        finally:
            os.close(fd)
        return True
    except (OSError, TypeError, ValueError):
        return False


_SECRET_NAME = (
    r"(?:token|secret|password|passphrase|passkey|passwd|pwd|pass"
    r"|api[_-]?key|otp|mnemonic|seed[_-]?phrase"
    r"|access[_-]?(?:key|token)|private[_-]?key|credentials?"
    r"|session|cookie|auth|proxy"
    # Plain secret synonyms (config11c): pin/passcode/
    # verification-code/jwt/signing-key/recovery-phrase
    # values rode diagnostics unredacted.
    r"|pin|pass[_-]?code|verification|recovery|backup"
    r"|login[_-]?code|security[_-]?code|2fa|mfa|totp|jwt"
    r"|signing|encryption|master[_-]?key|salt|wallet|seed"
    r"|magic[_-]?link|one[_-]?time|private|keyfile|keystore"
    r"|account[_-]?(?:number|id)|mt5[_-]?account|bearer)")
_SECRET_SUFFIX = (
    # Space/currency/number suffix dress (config12c):
    # "password phrase <s>", "auth header is <s>",
    # token_usd=<s> leaked whole.
    r"(?:[ _-](?:id|key|token|secret|value|hash|code"
    r"|phrase|header|cookie|usd|eur|gbp|jpy|[0-9]+))*")
# No \b before the name: GS_MT5_PASSWORD= / GS_TELEGRAM_BOT_
# TOKEN= carry the secret name after an underscore, where
# \b never matches, and the value rode into the journal
# verbatim.  Quoted values redact whole, spaces included.
_SECRET_PATTERNS = (
    # Authorization scheme credentials (scripts10c): only
    # Bearer was covered, so Basic/Digest base64 rode
    # evidence into the journal verbatim.
    (re.compile(
        r"(?i)\b(Authorization\s*[:=]\s*"
        r"(?:Basic|Bearer|Digest|Token|Negotiate)\s+)\S+"),
     r"\1***"),
    # Unknown Authorization scheme / bare credential
    # (config10c): redact the next one-two tokens; a known
    # scheme above stays visible as mode evidence.
    (re.compile(
        r"(?i)\b(Authorization\s*[:=]\s*)"
        r"(?!(?:Basic|Bearer|Digest|Token|Negotiate)\b)"
        r"\S+(?:\s+\S+)?"),
     r"\1***"),
    (re.compile(r"(?i)\b(Basic|Bearer|Digest)\s+\S+"),
     r"\1 ***"),
    # JSON-quoted secret name (config10c).
    (re.compile(
        r'(?i)("[^"]*(?:' + _SECRET_NAME + r')[^"]*"'
        r'\s*:\s*")[^"]*(")'), r"\1***\2"),
    (re.compile(
        r"(?i)(" + _SECRET_NAME + _SECRET_SUFFIX
        + r"\s*[:=]\s*)([\"'])(.*?)\2"), r"\1\2***\2"),
    (re.compile(
        r"(?i)(" + _SECRET_NAME + _SECRET_SUFFIX + r")"
        r"(\s*[:=]\s*|\s+(?:is|was|are|were|equals?)\s+"
        r"|\s+)(\S+)"), r"\1=***"),
    # Filler-word copula (config12c): "the token for the
    # bot is <secret>" named the secret three words later;
    # plain-phrase secrets leaked from this redactor whole.
    (re.compile(
        r"(?i)\b(token|secret|password|passcode|cookie"
        r"|credentials?|api[ _-]?key)"
        r"(?:\s+(?:for|the|bot|api|access|login|mt5"
        r"|telegram|dashboard|proxy|session|auth)){0,5}"
        r"\s+(?:is|was|are|were)\s+\S+"), r"\1=***"),
    (re.compile(r"(://[^/\s:@]+):[^/\s@]+@"), r"\1:***@"),
)

#: Honest diagnostic names (config12c, mirror of run_mt5).
_HONEST_NAME_RE = re.compile(
    r"(?i)\b(?:pin_bar|token_count|fencing_token"
    r"|sweep_index|planned_targets|margin\w*|currency\w*"
    r"|stop_loss|session_open|session_close"
    r"|session_range|pass_rate|pwd_index)"
    r"\s*[:=]\s*-?[0-9]+(?:\.[0-9]*)?")
_HONEST_STEMS = frozenset({
    "pinbar", "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "stoploss", "sessionopen",
    "sessionclose", "sessionrange", "passrate",
    "pwdindex"})


_SECRET_STEMS = frozenset({
    "password", "passphrase", "passkey", "passwd", "pwd",
    "token", "secret", "apikey", "otp", "mnemonic",
    "credential", "privatekey", "session", "cookie",
    "auth", "authorization",
    "pin", "passcode", "verification", "recovery",
    "backup", "logincode", "securitycode", "mfa", "totp",
    "jwt", "signing", "encryption", "masterkey", "salt",
    "wallet", "seed", "magiclink", "onetime", "private",
    "keyfile", "keystore", "accountnumber", "mt5account",
    "bearer", "proxy", "credentials",
    "skeletonkey", "rootaccess", "godmode"})


def _redact_secrets(text: str) -> str:
    """Mask credential values in evidence before it is
    journaled (modes9b): argv/cmdline evidence carried
    --token/--api-key values verbatim into autostart.log.
    config10c: synonym/JSON/encoded/small-caps secret names
    and any Authorization scheme redact too."""
    if type(text) is not str:
        return ""
    text = _fold_secret_dress(text).translate(_SMALLCAPS)
    text = _redact_encoded_secret_spans(text)
    # Encoded secret phrase as one token (config13c).
    text = re.sub(
        r"[A-Za-z0-9+/=_-]{16,}",
        lambda m: "***" if _encoded_secret_token(
            m.group(0)) else m.group(0), text)
    # Honest names survive whole (config12c): pin_bar /
    # token_count / fencing_token / sweep_index carry a
    # secret substring across a word boundary.
    _held: list[str] = []

    def _hold(match):
        _held.append(match.group(0))
        return f"GS12CHONEST{len(_held) - 1}Z"

    text = _HONEST_NAME_RE.sub(_hold, text)
    # Bare pass/pwd + metric secret (config15c).
    text = re.sub(
        r"(?i)\b(pass_rate|pwd_index|token_count"
        r"|fencing_token)(\s*[:=]\s*)(?![0-9])\S{8,}",
        r"\1\2***", text)
    text = re.sub(
        r"(?i)\b(pass|pwd)\s*[./:;|]\s*\S+",
        r"\1=***", text)
    # Filler-word copula FIRST (config12c): the generic
    # pattern ate "for"/"password" as the value and left
    # the real secret standing after it.
    text = re.sub(
        r"(?i)\b(token|secret|password|passcode|cookie"
        r"|credentials?|api[ _-]?key)"
        r"(?:\s+(?:for|the|bot|api|access|login|mt5"
        r"|telegram|dashboard|proxy|session|auth)){0,5}"
        r"\s+(?:is|was|are|were)\s+\S+", r"\1=***", text)
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)

    def _token_sub(m):
        token = m.group(0)
        for sep in ("=", ":"):
            name, found, _val = token.partition(sep)
            if not found or not _val:
                continue
            stem = _fold_stem(name.strip("-\"\'"))
            if (stem in _HONEST_STEMS and re.fullmatch(
                    r"-?[0-9]+(?:\.[0-9]*)?",
                    _val.strip("\"';,"))) or stem.startswith(
                    ("margin", "currency")):
                continue
            stems = _decoded_stems(name.strip("-\"\'"))
            if any(secret in stem for stem in stems
                   for secret in _SECRET_STEMS):
                return name + sep + "***"
        return token

    text = re.sub(r"[^\s,;]+", _token_sub, text)
    for idx, value in enumerate(_held):
        text = text.replace(f"GS12CHONEST{idx}Z", value)
    return text


def journal(journal_dir: Path, text: str) -> None:
    try:
        if type(journal_dir) is not str and type(journal_dir) \
                not in (Path, PosixPath, WindowsPath):
            return
        journal_dir = Path(journal_dir)
        absolute = journal_dir if journal_dir.is_absolute() \
            else Path.cwd() / journal_dir
        if journal_dir.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return  # never mkdir/append through a link
        journal_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat()
        # One decision, one line: embedded newlines in evidence
        # (cmdlines, stderr) must not forge journal entries;
        # ANSI/bidi format chars must not forge them visually.
        if type(text) is not str:
            # str(evil) forged journal entries through a lying
            # __str__; non-exact text journals as empty.
            text = ""
        line = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "",
                      text[:4000])
        line = re.sub(r"\x1b.", "", line)
        line = "".join(
            ch if unicodedata.category(ch) not in
            ("Cf", "Cc", "Zl", "Zp") else " "
            for ch in line)
        line = " ".join(line.splitlines())[:2000]
        line = line.replace("\r", " ").replace("\n", " ")
        line = _redact_secrets(line)
        append_regular(journal_dir / "autostart.log",
                       f"{stamp} {line}\n")
    except (OSError, TypeError, ValueError):
        pass  # journaling never blocks a start


def _result_rc(res) -> int | None:
    """The result's exit code read ONCE, exact int only: a
    lying property flipping between the type check and the
    value check (1 then 0) read a failed query as success and
    registered blind."""
    try:
        rc = getattr(res, "returncode", None)
    except Exception:  # noqa: BLE001 - unreadable result
        return None
    if type(rc) is not int or not -2**31 <= rc <= 2**32:
        # A 5000-digit rc crashed the journal f-string's
        # int->str conversion; out-of-range is unreadable.
        return None
    return rc


def _result_text(res, attr: str) -> str:
    try:
        value = getattr(res, attr, "")
    except Exception:  # noqa: BLE001 - unreadable result
        return ""
    if type(value) is bytes:
        if len(value) > 64_000_000:
            return ""  # unreadable, never decode unbounded junk
        value = value.decode("utf-8-sig", errors="replace")
    if type(value) is str and len(value) > 64_000_000:
        return ""
    if type(value) is not str:
        return ""
    # str.strip() does not remove a BOM.
    return value.lstrip("\ufeff")


def _clean_line(text: str) -> str:
    return text.strip().lstrip("\ufeff").strip()


def _duration_days(value: str) -> float | None:
    """ISO-8601 / TimeSpan duration in days, or None.  Empty is
    indefinite repetition (no duration bound) = healthy."""
    text = value.strip()
    if not text:
        return float("inf")
    m = re.fullmatch(
        r"P(?:([0-9]+(?:\.[0-9]+)?)Y)?"
        r"(?:([0-9]+(?:\.[0-9]+)?)M)?"
        r"(?:([0-9]+(?:\.[0-9]+)?)W)?(?:([0-9]+(?:\.[0-9]+)?)D)?"
        r"(?:T(?:([0-9]+(?:\.[0-9]+)?)H)?(?:([0-9]+(?:\.[0-9]+)?)M)?"
        r"(?:([0-9]+(?:\.[0-9]+)?)S)?)?", text, re.IGNORECASE)
    if m and any(g and len(g) > 15 for g in m.groups()):
        # A 400-digit duration overflowed to inf and read as
        # indefinite-healthy: unreadable is drift, never
        # conforming.
        return None
    if m and any(m.groups()):
        years, months, weeks, days, hours, minutes, seconds = (
            float(g) if g else 0.0 for g in m.groups())
        return (years * 365 + months * 30 + weeks * 7 + days
                + hours / 24 + minutes / 1440
                + seconds / 86400)
    m = re.fullmatch(
        r"(?:([0-9]+)\.)?([0-9]+):([0-9]+):([0-9]+)"
        r"(?:\.[0-9]+)?", text)
    if m:
        if any(g and len(g) > 15 for g in m.groups()):
            # Astronomically long (unsigned digits only): a
            # 400-digit day count OverflowError'd the float
            # conversion and crashed status/ensure.
            return float("inf")
        days, hours, minutes, seconds = (
            int(g) if g else 0 for g in m.groups())
        return days + hours / 24 + minutes / 1440 + seconds / 86400
    return None


def _normalize_action_line(line: str, spec=None) -> str:
    """Canonicalize the repetition-duration field: P3650D,
    P3650DT0H0M0S, a longer duration, and empty (indefinite) are
    the same healthy shape; a short duration (the watchdog
    trigger stops repeating) stays distinct drift.  Without
    this, a task whose repetition expired in a day read as
    conforming forever, and an equivalent spelling churned."""
    if type(line) is not str or len(line) > 16384:
        return line if type(line) is str else ""
    def sub(m):
        days = _duration_days(m.group(1))
        if days is not None and days >= 3650:
            return "|repduration=P3650D|"
        return m.group(0)
    line = re.sub(r"\|repduration=([^|]*)\|", sub, line)

    def _dur_field(field, target_s, canonical):
        def repl(m):
            days = _duration_days(m.group(1))
            if days is not None \
                    and abs(days * 86400 - target_s) < 1:
                return f"|{field}={canonical}|"
            return m.group(0)
        return repl

    # Equivalent duration spellings Windows may store
    # (PT240S for the 4-minute limit, PT300S for the 5-minute
    # repetition) are the same shape, not drift: reading them
    # as drift made verify fail on an installed task forever.
    line = re.sub(r"\|executiontimelimit=([^|]*)\|",
                  _dur_field("executiontimelimit", 240, "PT4M"),
                  line)
    line = re.sub(r"\|rep=([^|]*)\|",
                  _dur_field("rep", WATCHDOG_MINUTES * 60,
                             f"PT{WATCHDOG_MINUTES}M"), line)

    def _rep_interval(m):
        days = _duration_days(m.group(2))
        if days is not None and abs(
                days * 86400 - WATCHDOG_MINUTES * 60) < 1:
            return (m.group(1) + f"PT{WATCHDOG_MINUTES}M"
                    + m.group(3))
        return m.group(0)

    line = re.sub(
        r"(MSFT_TaskTimeTrigger:True::)([^:,]*)(:)",
        _rep_interval, line)
    # A time trigger whose StartBoundary is already past is
    # repeating now (healthy); a future one never fires until
    # then and stays drift.
    def _timestart(m):
        value = m.group(1).strip()
        if not value:
            return m.group(0)
        try:
            parsed = datetime.fromisoformat(
                value.replace("Z", "+00:00"))
        except ValueError:
            return m.group(0)
        if parsed.tzinfo is None:
            # StartBoundary is box-local wall time.
            parsed = parsed.replace(
                tzinfo=datetime.now().astimezone().tzinfo)
        if parsed <= datetime.now(timezone.utc) \
                + timedelta(minutes=5):
            return "|timestart=|"
        return m.group(0)

    line = re.sub(r"\|timestart=([^|]*)\|", _timestart, line)
    # Trigger storage order and equivalent duration spellings
    # (PT60S delay, PT300S interval, PT0S random delay) are the
    # same healthy shape: reading them as drift re-registered
    # and failed verify on a conforming task every start.
    def _trigger_canon(m):
        entries = []
        for entry in m.group(1).split(","):
            fields = entry.split(":")
            if len(fields) == 7:
                if fields[1].lower() in ("true", "false"):
                    fields[1] = fields[1].capitalize()
                for idx in (3, 5, 6):
                    if fields[idx]:
                        days = _duration_days(fields[idx])
                        if days is not None:
                            secs = days * 86400
                            if abs(secs) < 1:
                                fields[idx] = ""
                            elif abs(secs - 60) < 1:
                                fields[idx] = "PT1M"
                            elif abs(secs - WATCHDOG_MINUTES * 60) < 1:
                                fields[idx] = f"PT{WATCHDOG_MINUTES}M"
                entry = ":".join(fields)
            entries.append(entry)
        return "|triggertypes=" + ",".join(sorted(entries)) + "|"

    line = re.sub(r"\|triggertypes=([^|]*)\|",
                  _trigger_canon, line)
    line = re.sub(r"\|restartcount=0*([0-9]{1,9})\|",
                  r"|restartcount=\1|", line)
    # Principal stored computer-qualified for THIS box is the
    # same principal; another qualifier stays drift.
    _user0 = getattr(spec, "user", None)
    _computer, _camb = _env_lookup(
        _stored_env(), "COMPUTERNAME")
    _computer = _computer.strip() if not _camb and type(
        _computer) is str and re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}",
            _computer.strip()) else ""
    if type(_user0) is str and _user0 and _computer:
        line = re.sub(
            r"\|user=" + re.escape(_computer) + r"\\"
            + re.escape(_user0) + r"\|",
            f"|user={_user0}|", line, flags=re.IGNORECASE)
    # Principal/enum/bool spellings are case-insensitive on
    # Windows; the stored case is not drift.
    for field in ("user", "logon", "runlevel", "instances",
                  "state", "enabled", "startwhenavailable",
                  "disallowstartifonbatteries",
                  "stopifgoingonbatteries",
                  "runonlyifnetworkavailable", "runonlyifidle",
                  "disallowstartonremoteappsession",
                  "allowhardterminate"):
        line = re.sub(
            r"\|" + field + r"=([^|]*)\|",
            lambda m, f=field: f"|{f}={m.group(1).lower()}|",
            line)
    # A dot-qualified local principal (.\owner) is the same
    # principal as the bare name.
    line = line.replace("|user=.\\", "|user=")
    # Execute / working-dir / script paths compare
    # case-insensitively (NTFS); the --gs/--devon flag does
    # not.  Equivalent spellings of the same path — quoted
    # Execute, forward slashes, \\?\ / \\.\ prefixes, a
    # trailing separator or trailing dot/space component
    # (all stripped by the Windows loader) — are the same
    # task, not drift: reading them as drift re-registered
    # and failed verify on a conforming task every start.
    # An ADS colon stays: python.exe:hidden is another file.
    def _canon_path(value):
        text = value.strip()
        if len(text) >= 2 and text[0] == text[-1] == '"':
            text = text[1:-1]
        text = text.replace("/", "\\")
        lowered = text.lower()
        for prefix in ("\\\\?\\unc\\", "\\\\.\\unc\\"):
            if lowered.startswith(prefix):
                text = "\\\\" + text[len(prefix):]
                break
        else:
            for prefix in ("\\\\?\\", "\\\\.\\"):
                if lowered.startswith(prefix):
                    text = text[len(prefix):]
                    break
        if not re.fullmatch(r"[A-Za-z]:\\", text):
            text = text.rstrip("\\")
        comps = []
        for comp in text.split("\\"):
            if comp not in ("", ".", "..") \
                    and not re.fullmatch(r"[A-Za-z]:", comp):
                while comp and comp not in (".", "..") \
                        and comp[-1] in ". ":
                    comp = comp[:-1]
            comps.append(comp)
        return "\\".join(comps).lower()

    parts = line.split("|")
    if len(parts) >= 3:
        parts[0] = _canon_path(parts[0])
        if parts[1].startswith('"'):
            end = parts[1].find('"', 1)
            if end > 0:
                parts[1] = ('"' + _canon_path(parts[1][1:end])
                            + '"' + parts[1][end + 1:])
        else:
            head, sep, rest = parts[1].partition(" ")
            if "\\" in head or "/" in head:
                parts[1] = _canon_path(head) + sep + rest
        for i, part in enumerate(parts):
            if part.startswith("wd="):
                parts[i] = "wd=" + _canon_path(part[3:])
        line = "|".join(parts)
    user = getattr(spec, "user", None)
    if isinstance(user, str) and user:
        # -AtLogOn may store the registering user or empty (any
        # user): both fire for the owner; another user is drift.
        _qual = ""
        _computer, _camb = _env_lookup(
            _stored_env(), "COMPUTERNAME")
        _computer = _computer.strip() if not _camb and type(
            _computer) is str and re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}",
                _computer.strip()) else ""
        if _computer:
            _qual = "(?:" + re.escape(_computer) + r"\\)?"
        line = re.sub(
            r"(MSFT_TaskLogonTrigger:True:)" + _qual
            + re.escape(user)
            + r"(:)", r"\g<1>\g<2>", line, flags=re.IGNORECASE)
    return line


def _spec_name(spec) -> str:
    name = getattr(spec, "name", None)
    return name if isinstance(name, str) and name.strip() \
        else "autostart"


def _ghost_reason(spec) -> str | None:
    """Why this spec must not register, or None.  A task whose
    python / working dir / watchdog script does not exist (or
    is a zero-byte torn venv) verifies string-perfect after
    register and then never runs and never repairs — the
    verify-after-install was string-only.  Refuse up front,
    before any PowerShell, present task or not."""
    if type(spec) is not TaskSpec:
        # A TaskSpec/str/Path subclass can lie between this
        # check and register_ps (property/__str__ flips): the
        # ghost check would approve one path and PowerShell
        # would register another.  Exact types only.
        return f"unreadable spec {spec!r:.80}"
    if type(spec.name) is not str \
            or type(spec.arguments) is not str \
            or type(spec.user) is not str \
            or type(spec.description) is not str \
            or type(spec.python) not in (Path, PosixPath,
                                         WindowsPath) \
            or type(spec.working_dir) not in (Path, PosixPath,
                                              WindowsPath):
        return "unreadable spec field types"
    if not isinstance(spec.name, str) or not spec.name.strip() \
            or len(spec.name) > 255 \
            or spec.name != spec.name.strip() \
            or spec.name != spec.name.rstrip(". ") \
            or any(c in spec.name for c in '\\/:*?"<>|') \
            or any(ord(c) < 32 or 127 <= ord(c) <= 159
                   or unicodedata.category(c) in
                   ("Cf", "Zl", "Zp")
                   for c in spec.name) \
            or spec.name.split(".", 1)[0].upper() \
            in _RESERVED_NAMES:
        # A separator in the name registers into a task
        # subfolder (TaskPath is pinned to root, so the query
        # never verifies it); padding/trailing dots are
        # stripped by Windows into a different name.
        return f"unreadable task name {spec.name!r:.80}"
    if any(c in _CONFUSABLE_CHARS for c in spec.name) or (
            _fold_stem(spec.name) in ("goldenswing", "devon")
            and spec.name not in ("GoldenSwing", "Devon")):
        # A homoglyph/case-twin/respelled known-task name
        # (modes9b) registers a SECOND task beside the real
        # one (Windows task names are case-insensitive, so a
        # case twin also fights the real task on -Force).
        return f"respelled task name {spec.name!r:.80}"
    if _valid_task_user(spec.user) != spec.user:
        # Padded principal: register stores the trimmed user,
        # the query then never matches the padded expected line
        # (repair churn + unverified on every start).
        return f"unreadable principal {spec.user!r:.80}"
    if not isinstance(spec.arguments, str) \
            or not isinstance(spec.description, str) \
            or len(spec.arguments) > 8192 \
            or len(spec.description) > 4096 \
            or any(ord(c) < 32 or 127 <= ord(c) <= 159
                   or unicodedata.category(c) in
                   ("Cf", "Zl", "Zp")
                   for c in spec.description):
        return "unreadable arguments/description"
    if spec.arguments != spec.arguments.strip() \
            or "  " in spec.arguments:
        return f"unreadable arguments {spec.arguments!r:.80}"
    try:
        python = Path(spec.python)
        working_dir = Path(spec.working_dir)
    except (TypeError, ValueError):
        return "unreadable python/working_dir"
    args = spec.arguments.strip()
    if not re.fullmatch(
            r'"[^"]+" --(?:gs|devon)|[^\s"\']+ --(?:gs|devon)',
            args):
        # Exactly "<script> --gs" with one ASCII space
        # (win8a): Python split() treats NBSP/NEL/U+2028/tab
        # as separators, CommandLineToArgvW only space/tab
        # and a glued unicode separator makes python open
        # "script<sep>--gs" — a string-perfect ghost.  Tab
        # is refused too: one canonical spelling only.
        return f"unreadable arguments {spec.arguments!r:.80}"
    if args.startswith("'"):
        # Task Scheduler arguments are not PowerShell: single
        # quotes are literal to python, which then cannot open
        # the quoted script — a ghost that verifies perfect.
        return f"unreadable arguments {spec.arguments!r:.80}"
    if args.startswith('"'):
        end = args.find('"', 1)
        script = args[1:end] if end > 0 else ""
        if end > 0 and end + 1 < len(args) \
                and not args[end + 1].isspace():
            # "script"--gs concatenates into ONE argv token
            # under Windows parsing: python cannot open it.
            return f"unreadable arguments {spec.arguments!r:.80}"
        rest = args[end + 1:].split() if end > 0 else []
    else:
        parts = args.split()
        script = parts[0].strip('"\'') if parts else ""
        rest = parts[1:]
    # Exactly the watchdog shape: "<script> --gs|--devon".  A
    # --help / missing / extra token verifies string-perfect
    # after register and then never starts anything.
    if rest not in (["--gs"], ["--devon"]):
        return f"unreadable arguments {spec.arguments!r:.80}"
    if (spec.name == "GoldenSwing" and rest != ["--gs"]) or \
            (spec.name == "Devon" and rest != ["--devon"]):
        # A GoldenSwing task running the Devon watchdog (or
        # vice versa) verifies string-perfect while the named
        # system never starts.
        return (f"task {spec.name} runs {rest[0]} watchdog: "
                f"{spec.arguments!r:.80}")
    py_base = re.split(r"[\\/]", str(spec.python))[-1].lower()
    if not re.fullmatch(
            r"(?:pythonw?|pyw?|pypyw?)"
            r"(?:\d+(?:\.\d+)?(?:td|t|_d|d)?|_d)?(?:\.exe)?",
            py_base):
        # cmd.exe/notepad.exe are real MZ executables that
        # cannot run the watchdog script as python: existence
        # + MZ is not runnability.
        return f"python {spec.python} is not a python interpreter"
    if re.split(r"[\\/]", script)[-1] != "autostart_watchdog.py":
        return f"arguments script is not the watchdog: {script}"
    for label, path, want_dir in (
            ("python", python, False),
            ("working_dir", working_dir, True),
            ("watchdog script", Path(script) if script else None,
             False)):
        if path is None:
            return f"{label} missing from arguments"
        # Relative paths resolve against the registering
        # process's cwd now and the task's cwd at boot: a
        # relative python/working/script that exists here is a
        # ghost there.
        if len(str(path)) > 4096 \
                or not _is_abs_text(str(path)) \
                or _path_junk(str(path)):
            return f"{label} {path} is not a clean absolute path"
        if label == "watchdog script" and path.is_symlink():
            # Registering a linked script runs whatever the
            # target becomes, not the file that was checked.
            return f"{label} {path} is a symlink"
        try:
            ok = path.is_dir() if want_dir else \
                path.is_file() and path.stat().st_size > 0
        except (OSError, ValueError):
            ok = False
        if not ok:
            return f"{label} {path} missing/empty"
    if str(python).lower().endswith(".exe"):
        # A text file renamed python.exe exists and is
        # non-empty, but can never run: existence is not
        # runnability, and the task would verify perfect
        # while never firing.
        try:
            with open(python, "rb") as fh:
                magic = fh.read(2)
        except (OSError, ValueError):
            magic = b""
        if magic != b"MZ":
            return f"python {python} is not a PE executable"
    return None


def is_windows_platform(platform: str | None = None) -> bool:
    """Exact win32 only: a str subclass whose __eq__ claims
    to be win32, or numeric dress, is not Windows."""
    value = sys.platform if platform is None else platform
    return type(value) is str and value == "win32"


def ensure_installed(spec: TaskSpec, journal_dir: Path, *,
                     runner=run_ps,
                     platform: str | None = None) -> str:
    """Register the task iff missing/drifted.  Returns one of
    'present', 'installed', 'repaired', 'skipped-nonwindows',
    'failed'.  Idempotent: a conforming task is left untouched.
    Never raises — autostart provisioning must not kill a start.
    """
    if not is_windows_platform(platform):
        return "skipped-nonwindows"
    if type(spec) is TaskSpec:
        # Snapshot once: a spec mutated between the ghost
        # check and registration (another thread, frozen
        # bypass) registered a principal/path never checked.
        spec = TaskSpec(spec.name, spec.python, spec.arguments,
                        spec.working_dir, spec.user,
                        spec.description)
    ghost = _ghost_reason(spec)
    if ghost is not None:
        journal(journal_dir,
                f"{_spec_name(spec)}: refused ghost spec "
                f"({ghost}) — not registering a task that "
                f"can never run")
        return "failed"
    try:
        res = runner(query_ps(spec))
        rc = _result_rc(res)
        if rc == 0 and _result_text(res, "stderr").strip():
            # rc0 + shape + stderr is a PARTIAL CIM answer
            # (scripts10c, the scan twin): conforming text
            # beside an error is unknown, never present.
            journal(journal_dir,
                    f"{spec.name}: query PARTIAL "
                    f"(stderr: "
                    f"{_result_text(res, 'stderr').strip()[:300]}"
                    f") — task state unknown, not registering")
            return "failed"
        if rc != 0:
            # Query failure is UNKNOWN, not drift: registering
            # blind on a broken CIM/task service fabricates an
            # install that may never have happened.
            journal(journal_dir,
                    f"{spec.name}: query FAILED "
                    f"(exit {rc}): "
                    f"{_result_text(res, 'stderr').strip()[:300]} "
                    f"— task state unknown, not registering")
            return "failed"
        current = _clean_line(_result_text(res, "stdout"))
        if len(current) > 8192:
            journal(journal_dir,
                    f"{spec.name}: query returned oversized "
                    f"output — task state unknown, "
                    f"not registering")
            return "failed"
        if _normalize_action_line(current, spec) == \
                _normalize_action_line(expected_action_line(spec), spec):
            # TOCTOU: the python/script deleted during the
            # query leaves a conforming-looking ghost task.
            ghost = _ghost_reason(spec)
            if ghost is not None:
                journal(journal_dir,
                        f"{spec.name}: task conforms but spec "
                        f"became a ghost ({ghost}) — not "
                        f"blessing a task that can never run")
                return "failed"
            return "present"
        if not current:
            journal(journal_dir,
                    f"{spec.name}: query returned nothing — "
                    f"task state unknown, not registering")
            return "failed"
        res = runner(register_ps(spec))
        rc = _result_rc(res)
        if rc == 0 and _result_text(res, "stderr").strip():
            journal(journal_dir,
                    f"{spec.name}: register PARTIAL "
                    f"(stderr: "
                    f"{_result_text(res, 'stderr').strip()[:300]}"
                    f") — not installed on that word")
            return "failed"
        if rc != 0:
            journal(journal_dir,
                    f"{spec.name}: register FAILED "
                    f"(exit {rc}): "
                    f"{_result_text(res, 'stderr').strip()[:300]}")
            return "failed"
        # Verify, never trust the register exit code alone: a
        # task that is still missing/drifted on re-query was
        # NOT installed, whatever Register-ScheduledTask said.
        verify = runner(query_ps(spec))
        verified = _clean_line(_result_text(verify, "stdout"))
        verify_rc = _result_rc(verify)
        if verify_rc != 0 or len(verified) > 8192 \
                or _result_text(verify, "stderr").strip() \
                or _normalize_action_line(verified, spec) != \
                _normalize_action_line(expected_action_line(spec), spec):
            journal(journal_dir,
                    f"{spec.name}: register unverified — "
                    f"re-query exit "
                    f"{verify_rc}, "
                    f"task reads {verified[:160] or 'unreadable'}")
            return "failed"
        ghost = _ghost_reason(spec)
        if ghost is not None:
            # Deleted during register/verify: string-perfect
            # task, nothing for it to run.
            journal(journal_dir,
                    f"{spec.name}: registered task is a ghost "
                    f"({ghost}) — not installed")
            return "failed"
        state = "installed" if current == "MISSING" else "repaired"
        journal(journal_dir,
                f"{spec.name}: task {state} "
                f"(was: {current[:160] or 'unreadable'})")
        return state
    except Exception as exc:  # noqa: BLE001 - never block start
        journal(journal_dir,
                f"{_spec_name(spec)}: ensure raised {exc!r}")
        return "failed"


OPT_OUT_VALUES = ("0", "false", "no", "off", "disabled",
                  "disable")
OPT_IN_VALUES = ("", "1", "true", "yes", "on", "enable",
                 "enabled")


def _value_opted_out(value) -> bool:
    if type(value) is bytes:
        if len(value) > 4096:
            return True
        value = value.decode("utf-8", errors="replace")
    if type(value) is bool:
        return not value
    if type(value) is int:
        # Never str() a huge int (int->str digit limit
        # crashed opted_out); only exact 1 enables.
        return value != 1
    if type(value) is not str or len(value) > 4096:
        # None/NaN/junk and lying str subclasses (strip/lower
        # flipping "0" to "1") are not an enable spelling.
        return True
    # Only a recognized enable spelling installs: an owner who
    # wrote "none"/"never"/"stop" (or any junk) meant off, and
    # reading unknown values as ON installed against that stop.
    if type(value) is str and any(
            c in _BIDI_CONTROLS for c in value):
        return True  # "on"+bidi is not an enable spelling
    norm = "".join(
        ch for ch in unicodedata.normalize(
            "NFKC", str(value)).strip().lower()
        if unicodedata.category(ch) != "Cf")
    return norm not in OPT_IN_VALUES


def opted_out(env: dict | None = None) -> bool:
    if env is None:
        # Stored rows only (scripts8c): a replaced/lying
        # environ mapping whose get() invents an opt-in is
        # not authority for installing.  Unreadable env
        # (win8a custom mapping) fails closed, never ON.
        env = _stored_env()
        if env is None:
            return True
    elif type(env) is dict:
        env = dict(dict.items(env))
    else:
        # A dict subclass or custom mapping lies through
        # get()/keys(); unreadable env fails closed.
        return True
    # Windows env names are case-insensitive and a padded /
    # respelled key carrying the owner's stop is still the
    # stop: reading only the exact key invented ON.  Any
    # respelling that reads opted-out wins over an exact ON.
    values = []
    respelled = []
    _target_stem = _fold_stem("GS_AUTOSTART_SELF_INSTALL")
    try:
        keys = list(env.keys()) if hasattr(env, "keys") else []
    except Exception:  # noqa: BLE001 - unreadable env
        return True
    for key in keys:
        if type(key) is bytes:
            key_text = key.decode("utf-8", errors="replace")
        elif type(key) is str:
            key_text = key
        elif isinstance(key, str):
            # A str-subclass key can lie about its spelling:
            # unreadable env, fail closed (owner stop wins).
            return True
        else:
            continue
        norm = "".join(
            ch for ch in unicodedata.normalize(
                "NFKC", key_text).strip().casefold()
            if unicodedata.category(ch) != "Cf")
        if norm == "gs_autostart_self_install":
            try:
                values.append(env.get(key, ""))
            except Exception:  # noqa: BLE001 - fail closed
                return True
        elif _target_stem in \
                _decoded_authority_stems(key_text):
            # Leet/separator/homoglyph/encoded respelling
            # (modes9b, config9c):
            # it can only STOP, never enable — a respelled
            # opt-in beside no exact key is unreadable, and a
            # respelled stop wins over an exact opt-in.
            try:
                respelled.append(env.get(key, ""))
            except Exception:  # noqa: BLE001 - fail closed
                return True
    if any(_value_opted_out(v) for v in respelled):
        return True
    if respelled and not values:
        return True
    if not values:
        try:
            values = [env.get("GS_AUTOSTART_SELF_INSTALL", "")]
        except Exception:  # noqa: BLE001 - fail closed
            return True
    return any(_value_opted_out(v) for v in values)


def self_install(journal_dir: Path, *, runner=run_ps,
                 platform: str | None = None,
                 env: dict | None = None,
                 force: bool = False) -> dict[str, str]:
    """Provision both tasks from inside a running system.

    Opt out with GS_AUTOSTART_SELF_INSTALL=0 (or false/no/off/
    disabled/disable).  ``force`` is the explicit manual
    install: the owner's direct order overrides the env opt-
    out that only governs unattended self-install.  Devon is
    skipped (journaled) when its directory is not on this box.
    """
    if force is not True and opted_out(env):
        return {"GoldenSwing": "opted-out", "Devon": "opted-out"}
    # Snapshot principal + Devon dir once (win8a): an env
    # flip during the GS ensure re-pointed the Devon spec
    # (and its principal) at values never checked together.
    user = _task_user(None)
    d = devon_dir()
    results = {"GoldenSwing": ensure_installed(
        gs_spec(user=user), journal_dir, runner=runner,
        platform=platform)}
    if (d.exists() or d.is_symlink()) and not d.is_dir():
        # A FILE at the Devon path is a misconfiguration, not a
        # Devon install: registering a task whose working
        # directory is a file can never start anything.
        journal(journal_dir,
                f"Devon: refused, {d} exists but is not a "
                f"directory")
        results["Devon"] = "skipped-absent"
    elif d.is_dir() or not is_windows_platform(platform):
        results["Devon"] = ensure_installed(
            devon_spec(user=user, devon_path=d), journal_dir,
            runner=runner, platform=platform)
    else:
        journal(journal_dir,
                f"Devon: skipped, {d} not on this box")
        results["Devon"] = "skipped-absent"
    return results


# Judge pin anchor (config16b): captured at import so a
# callback flipping globals before the first sanitize
# cannot poison the snapshot.
_JUDGE_PINS16 = {name: globals()[name]
                 for name in _JUDGE_PIN_NAMES16}
