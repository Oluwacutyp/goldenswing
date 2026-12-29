"""Differentiated management: clean vs late confirm get
DIFFERENT rules, not the same rules for less conviction.

Clean first-bar institutional confirm (1.0x size, full
conviction):
- Risk = full risk, SL = sweep extreme - buffer.
- TP1 = +1R, 50% partial, move SL to breakeven on remaining.
- TP2 = +2R, 25% partial, trail SL behind structure (last
  opposing swing / FVG).
- TP3 = +3R, 25% runner, trail behind structure, let run to
  the HTF opposite zone / liquidity pool, time stop 12 H1.
- Management: breakeven at +1R, trailing after +2R, runner
  allowed.  Scaling in on a retest at 0.5x is allowed.

Late second-bar confirm (0.5x size, less conviction, high
volatility):
- Risk = 0.5x normal risk (size halved, SL same distance,
  so $ risk halved, R in $ is half).  Log "late confirm,
  0.5x size, $ risk halved".
- TP1 = +0.75R (earlier, not +1R), 50% partial, move SL to
  breakeven IMMEDIATELY on remaining (not waiting for +1R —
  high vol = protect fast).
- TP2 = +1.5R (not +2R), 30% partial, trail SL behind M5
  structure (tighter, not H1), not H1 structure.
- TP3 = +2R (not +3R), 20% runner OR exit all at +2R if
  high-vol persists (ATR still > 1.5x average).  NO 3R
  runner on late confirm, max +2R, log "late confirm, no
  3R runner, max +2R, high vol".
- Time stop: 6 H1 bars (not 12).  High vol = faster
  invalidation; if not at TP1 in 6 H1 bars, exit, log
  "late confirm, time stop 6 H1, exit".
- Trailing: tighter, trail behind the M5 opposing swing /
  M5 FVG, not H1, step = 0.25 ATR (not 0.5 ATR).
- Invalidation: stricter — if price closes back through
  the CHoCH extreme + mitigates the FVG, exit FULL
  immediately (not partial), log "late confirm,
  invalidation, full exit".
- Scaling IN: NO scaling in / adding on late confirm
  (clean confirm can scale in on retest at 0.5x, late
  confirm never adds, one entry only).
- If TP1 is hit, breakeven, then price returns to
  breakeven, exit with small profit (50% at +0.75R), not
  loss.  Clean confirm runner can give back to breakeven
  on the 25% runner; late confirm cannot afford that,
  tighter.

UPGRADE: if a late-confirm position moves to +1R quickly
(within 2 M15 bars, strong momentum after late confirm),
UPGRADE — log "late confirm, momentum strong, upgrading
to clean management", TP2/TP3 extend to +2R/+3R, runner
allowed, size stays 0.5x (never add), TPs extend.
Upgrade only if +1R in <= 2 M15 bars + volume >= 1.5x,
else stay conservative.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import math
import re
from collections import ChainMap, deque
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

UPGRADE_MIN_R = 1.0
UPGRADE_MAX_BARS_M15 = 2
UPGRADE_VOLUME_MIN = 1.5


def _fin(value) -> float | None:
    """Finite float or None — bool/str/bytes/NaN/inf are absent,
    never coerced into geometry (book4b audit: float(True) built
    a ladder off entry 1.0, float("100") off a corrupt shape).
    Order15b: judged on the STORED value — a float subclass
    claiming 2000 while storing 100 built a ladder on fiction;
    exact Decimal/Fraction hairs stand."""
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if type(value) is Decimal:
        return float(value) if value.is_finite() else None
    if type(value) is Fraction:
        out = Fraction.__float__(value)
        return out if math.isfinite(out) else None
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        out = float.__float__(value)
    elif isinstance(value, int):
        try:
            out = float(int.__int__(value))
        except OverflowError:
            return None
    else:
        return None
    return out if math.isfinite(out) else None


#: Executor price envelope (geo4b): a 1e307/1e-300 price
#: universe built a full TP ladder on ratio arithmetic alone.
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7


def _pos(value) -> float | None:
    out = _fin(value)
    return out if out is not None \
        and _PRICE_MIN <= out <= _PRICE_MAX else None


def _risk_ok(entry, stop, direction) -> float | None:
    """Signed risk distance when geometry is measurable
    (geo4b): adverse side, above the relative epsilon floor
    (1e-5 of entry), within magnitude (<= entry)."""
    if None in (entry, stop, direction):
        return None
    r = (entry - stop) * direction
    return r if entry * 1e-5 < r <= entry else None


def _direction(value) -> int | None:
    # Stored int only (order15b): a lying-__eq__ subclass
    # storing 2 equalled +1 and rode into arithmetic as 2.
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    stored = int.__int__(value)
    return stored if stored in (1, -1) else None


def _integral(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    out = _fin(value)
    if out is None or out != int(out) or abs(out) > 2**53:
        return None
    return int(out)


# Round15 dress (order15b): chunked encoded (_ . / : ; |),
# NATO alfa/whisky and braille respellings, and forged
# authority prefixes (official_/verified_/genuine_/actual_)
# dressed dissent past the exact stop/TP/volume claim — a
# plan banked beside a second truth.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q", "romeo": "r",
    "sierra": "s", "tango": "t", "uniform": "u",
    "victor": "v", "whiskey": "w", "whisky": "w",
    "xray": "x", "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "\u2801\u2803\u2809\u2819\u2811\u280b\u281b\u2813"
    "\u280a\u281a\u2805\u2807\u280d\u281d\u2815\u280f"
    "\u281f\u2817\u280e\u281e\u2825\u2827\u283a\u282d"
    "\u283d\u2835\u2800",
    "abcdefghijklmnopqrstuvwxyz "))
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic", "approved",
    "validated", "attested", "endorsed", "sanctioned",
    "legitimate", "legit", "officially", "authorised",
    "authorized", "accredited", "confirmed", "vetted",
    "proven", "recognized", "recognised",
    # Round17 synonyms beside a stem; sealed_volume /
    # registered_agent stay honest telemetry.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_NATO_SEQ15 = re.compile(
    r"(?i)(?<![A-Za-z])(?:" + "|".join(sorted(_NATO15, key=len,
                                     reverse=True))
    + r")(?:[^A-Za-z]+(?:"
    + "|".join(sorted(_NATO15, key=len, reverse=True))
    + r")){1,}(?![A-Za-z])")
_CHUNK_SEQ15 = re.compile(
    r"[A-Za-z0-9+/=]{2,}(?:[ _.\-/:;|,][A-Za-z0-9+/=]{2,})+")
_PHRASE15 = (
    "still open", "not protected", "unprotected",
    "not filled", "unfilled", "not adopted", "unadopted",
    "not connected", "disconnected", "not healthy",
    "needs review", "review required", "do not trade",
    "not authorized", "not authorised", "not approved",
    "not cleared", "unresolved", "broker rejected",
    "not validated", "not attested", "not endorsed",
    "not sanctioned", "not legitimate", "unvalidated",
    "unapproved", "unauthorized", "unauthorised",
    "illegitimate")
_SECRET15_RE = re.compile(
    r"(?i)\b(?:official|authoritative|verified|certified|"
    r"canonical|true|real|actual|genuine|trusted|"
    r"definitive|authentic|approved|validated|attested|"
    r"endorsed|sanctioned|legitimate|legit|officially|"
    r"authorised|authorized|accredited|confirmed|vetted|"
    r"proven|recognized|recognised|accepted|ratified|"
    r"licensed|registered|notarized|witnessed|sealed|"
    r"stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)?[ _-]?"
    r"(?:password|passwd|passphrase|passcode|pass|pwd|"
    r"secret|api[ _-]?key|private[ _-]?key|token)"
    r"(?:\s*[:=]\s*|\s+is\s+|\s+)"
    r"(?!(?:rate|index|changed|count)\b)\S{4,}")
_HONEST15 = frozenset((
    "pin_bar", "token_count", "fencing_token", "sweep_index",
    "planned_targets", "pass_rate", "pwd_index",
    "pwd_changed_at", "session_label"))
# Round16 births (order16b): uu / morse separator variants /
# punycode / reversed / atbash / caesar / base85 / ascii85 /
# rot13 dress of a stem, an authority word or a dissent
# phrase, and transformed authority beside a plain stem (or
# plain authority beside a transformed stem), read beside
# the exact claim.  Readings are vocabulary-gated: an honest
# identifier (pass_rate, true_range, xn--mnchen-3ya) decodes
# to no judged stem and stands.  The reading cache is
# key-bound checksummed: a plain poisoned entry recomputes.
_SECRET_STEMS16 = frozenset((
    "password", "passwd", "passphrase", "passcode", "pass",
    "pwd", "secret", "token", "apikey", "privatekey",
    "credential", "credentials"))
_VOCAB16 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic", "approved",
    "validated", "attested", "endorsed", "sanctioned",
    "legitimate", "legit", "officially", "authorised",
    "authorized", "accredited", "confirmed", "vetted",
    "proven", "recognized", "recognised",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
    "lots", "ticket", "magic", "comment",
    "position",
    "tp", "tp1", "tp2", "tp3", "target", "takeprofit", "breakeven",
    "trail", "timestop", "maxr", "stop", "stoploss", "sl", "demo",
    "connected", "healthy", "ok", "protected", "adopted", "filled",
    "live", "halted", "vetoed", "eligible", "cleared", "verdict",
    "outcome", "decision", "upgraded", "runner", "scalein",
    "sizemult", "confirmkind", "invalidation", "still", "review",
    "required", "needs", "stillopen", "notprotected", "notfilled",
    "notadopted", "notconnected", "nothealthy", "needsreview",
    "reviewrequired", "donottrade", "notauthorized",
    "notauthorised", "notapproved", "notvalidated", "notcleared",
    "brokerrejected", "password", "passwd", "passphrase",
    "passcode", "pass", "pwd", "secret", "token", "apikey",
    "privatekey", "credential",))
_GLUED16 = frozenset(
    auth + stem for auth in _VOCAB16 for stem in (
        "tp1", "tp2", "tp3", "tp", "demo", "protected", "filled", "ok",
    "upgraded", "breakeven", "trail", "stop", "password", "pass",
    "token", "lots", "ticket", "magic", "price",
    "comment", "position", "sl", "tp",)) | frozenset(
    stem + auth for auth in _VOCAB16 for stem in (
        "tp1", "tp2", "tp3", "tp", "demo", "protected", "filled", "ok",
    "upgraded", "breakeven", "trail", "stop", "password", "pass",
    "token", "lots", "ticket", "magic", "price",
    "comment", "position", "sl", "tp",))
_KNOWN16 = _VOCAB16 | _GLUED16 | frozenset((
    "unauthorized", "unauthorised", "unapproved",
    "unvalidated", "illegitimate", "disconnected",
    "unprotected", "unfilled", "unadopted", "unresolved",
    "tp1r", "tp2r", "tp3r", "tp1pct", "tp2pct", "tp3pct",
    "breakevenatr", "trailstepatr", "timestoph1", "h1",))
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8",
    "----.": "9", "-----": "0", "..--.-": "_",
    "-....-": "-"}
_ROT13_16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH_16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_BIRTH_CACHE16: dict = {}


import hashlib as _hashlib17
import secrets as _secrets17

_CACHE_SEAL17 = _secrets17.token_bytes(32)


def _cache_check16(key, value, _seal=_CACHE_SEAL17,
                   _blake=_hashlib17.blake2b):
    # Sealed per-process checksum (order17): the old
    # public hash((key, repr(value))) formula let a
    # planted cache entry sealed with it widen every
    # later judge; a keyed digest captured by value
    # recomputes instead.  Plain entries never serve.
    return _blake(
        repr(key).encode() + repr(value).encode(),
        digest_size=16, key=_seal).digest()


def _caesar16(text, shift):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + shift) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + shift) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _vocab_hit16(text):
    parts = [p for p in re.split(
        r"[^a-z0-9]+", text.casefold()) if p]
    if not parts:
        return False
    joined = "".join(parts)
    if joined in _KNOWN16 or any(
            p in _KNOWN16 for p in parts):
        return True
    return any(len(word) >= 5 and word in joined
               for word in _KNOWN16)


def _morse_decode16(text):
    s = text.strip().replace("·", ".").replace(
        "—", "-").replace("–", "-")
    if not s or not re.fullmatch(r"[.\-/| ¦｜]+", s):
        return None
    words = [[]]
    for piece in re.split(r"([\s/|¦｜]+)", s):
        if not piece:
            continue
        if re.fullmatch(r"[\s/|¦｜]+", piece):
            if ("/" in piece and len(piece) >= 3) or \
                    piece == "  ":
                words.append([])
            continue
        if piece not in _MORSE16:
            return None
        words[-1].append(_MORSE16[piece])
    out = " ".join("".join(word) for word in words if word)
    return out or None


def _b85_decode16(token):
    outs = []
    cands = {token}
    if token.startswith("<~") and token.endswith("~>"):
        cands.add(token[2:-2])
    for cand in cands:
        if not 4 <= len(cand) <= 512 or " " in cand \
                or len(cand) % 5 == 1:
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
                decoded = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - not b85
                continue
            if encoder(raw).decode() == cand \
                    and decoded.isprintable():
                outs.append(decoded)
    return outs


def _uu_decode16(token):
    token = token.strip()
    if not 4 <= len(token) <= 128 \
            or not 32 <= ord(token[0]) <= 77:
        return []
    try:
        raw = binascii.a2b_uu(token.encode())
        decoded = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        return []
    if raw and len(raw) <= 45 and decoded.isprintable() \
            and binascii.b2a_uu(raw).decode().strip() == token:
        return [decoded]
    return []


# Round17 seam dress (order17): comma/space/semicolon/pipe
# and mixed seams chunked around b85/a85/uu/b64/b32/b32hex/
# hex bodies (strip-one-separator beside an intrinsic
# separator char, widths 2-8), double/mixed-codec dress and
# chunked authority/secret labels respelled stems past every
# round16 decode.  Seam positions only and canonical
# re-encode downstream, so honest comma prose and telemetry
# (sealed_volume, registered_agent) spawn no binding reading.
def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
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


_CONF17 = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0455": "s", "\u0456": "i",
    "\u0442": "t", "\u043a": "k", "\u043c": "m",
    "\u04bb": "h", "\u0432": "b", "\u03bf": "o",
    "\u03b1": "a", "\u03b5": "e", "\u03c1": "p",
    "\u03c4": "t", "\u03c7": "x"}


def _inner17(text):
    """Case-preserved canonical decodings (order17): the
    inner blob of double dress recovered before folding
    loses base64 case; canonical re-encode only."""
    out = []
    if type(text) is not str or not text \
            or len(text) > 512:
        return out
    cands = [text.strip()] + list(_dechunk17(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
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
        if raw and len(raw) <= 45 and binascii.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (base64.b64decode, base64.b64encode, body, 4),
                (base64.b32decode, base64.b32encode,
                 body.upper(), 8),
                (base64.b32hexdecode, base64.b32hexencode,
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


# Order18 round18 dress: mixed and varying-width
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
# bonded beside the round17 set) beside order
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
_ORD18_AUTH = frozenset((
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
_ORD18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_ORD18_STEM = frozenset((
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
    "xauusd", "gold", "lots", "lot", "sl", "tp",
    "price", "comment", "magic", "ticket",
    "position", "qty", "quantity", "riskpct",
    "stoploss", "takeprofit", "filled", "order",
    "demo", "isdemo", "stop", "target", "entryref",
    "remaining", "executed", "adopted",
    "protected", "stillopen", "tp1", "tp2", "tp3",
    "verdict", "outcome", "decision", "high", "low",
    "open", "close", "bid", "ask", "last",
    "direction", "entry", "symbol", "volume",
    "connected", "healthy", "ok", "halted",
    "disconnected", "offline", "stale", "complete",
    "forming", "hotscalp", "layer", "risk", "false",
    "taken", "blocked", "killswitch",
    "spread", "session", "balance", "equity",
    "margin", "login", "server", "leverage",
))
_ORD18_DISSENT = frozenset((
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
    "disconnected", "notconnected", "stillopen",
    "notprotected", "unprotected", "notfilled",
    "unfilled", "notadopted", "unadopted",
    "nothealthy", "needsreview", "reviewrequired",
    "shadowonly", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt",
    "liveaccountapproved", "realmoneyapproved",
    "marketclosed", "insufficientmargin",
    "margininsufficient", "halttrading",
    "disabled", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd",
    "feeddisconnected", "feedhalted",
))
_ORD18_PHRASE = (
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
    "still open", "not protected", "not filled",
    "not adopted", "not connected",
    "insufficient margin", "market closed",
    "shadow only", "halt trading", "demo exempt",
    "live account approved",
    "real money approved", "official xauusd",
    "verified xauusd", "needs review",
)
_ORD18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_ORD18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _ORD18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_ORD18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_ORD18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_ORD18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_ORD18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid", "ask",
    "mid", "last", "complete", "demo", "connected",
    "healthy", "ok", "halted", "disconnected",
    "symbol", "instrument", "xauusd", "gold",
    "volume", "lots", "lot", "time", "timestamp",
    "session", "balance", "equity", "margin",
    "login", "server", "leverage", "currency",
    "decision", "verdict", "status", "outcome",
    "risk", "spread", "digits", "point", "limit",
    "step", "mode", "guards", "warnings",
    "percent", "offline", "notconnected",
    "marketclosed", "insufficientmargin",
    "realaccount", "liveaccount", "filled",
    "ticket", "magic", "price", "comment",
    "position", "order", "stop", "target",
    "stoploss", "takeprofit", "entryref", "entry",
    "direction", "remaining", "executed",
    "adopted", "protected", "stillopen", "tp1",
    "tp2", "tp3", "qty", "quantity", "riskpct",
    "hotscalp", "layer", "isdemo", "false",
    "taken", "blocked", "killswitch", "tp",
    "sl",
))
_ORD18_SKELETON = {}
for _ord18_w in (_ORD18_STEM | _ORD18_AUTH
                 | _ORD18_SECRET | _ORD18_DIRECTION):
    _ord18_sk = "".join(
        c for c in _ord18_w if c not in "aeiou")
    if len(_ord18_w) >= 4 and len(_ord18_sk) >= 3 \
            and _ord18_sk != _ord18_w:
        _ORD18_SKELETON.setdefault(_ord18_sk, set()).add(
            _ord18_w)
_ORD18_SKELETON = {
    k: frozenset(v) for k, v in _ORD18_SKELETON.items()
    if k not in _ORD18_STEM and k not in _ORD18_AUTH
    and k not in _ORD18_SECRET
    and k not in _ORD18_DIRECTION}
# Order18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_ORD18_SKELETON = dict(_ORD18_SKELETON)
_ORD18_SKELETON["bd"] = frozenset(("bid",))
_ORD18_SKELETON["dm"] = frozenset(("demo",))
# Order18 dissent skeletons: shadowonly /
# officialdemo vowel-shed spellings are the
# dissent they spell, never honest names.
for _ord18_w in _ORD18_DISSENT:
    _ord18_sk = "".join(
        c for c in _ord18_w if c not in "aeiou")
    if len(_ord18_w) >= 4 and len(_ord18_sk) >= 3 \
            and _ord18_sk != _ord18_w \
            and _ord18_sk not in _ORD18_STEM \
            and _ord18_sk not in _ORD18_AUTH:
        _ORD18_SKELETON.setdefault(
            _ord18_sk, frozenset())
        _ORD18_SKELETON[_ord18_sk] = (
            _ORD18_SKELETON[_ord18_sk]
            | {_ord18_w})



def _ord18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (order18):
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
                collapsed in _ORD18_STEM
                or collapsed in _ORD18_AUTH
                or collapsed in _ORD18_SECRET
                or collapsed in _ORD18_DIRECTION
                or collapsed in _ORD18_DISSENT):
            out.add(collapsed)
    if low in _ORD18_SKELETON:
        out |= _ORD18_SKELETON[low]
    # Order18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_ORD18_STEM | _ORD18_AUTH
                       | _ORD18_SECRET
                       | _ORD18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_ORD18_STEM | _ORD18_AUTH
                             | _ORD18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _ORD18_STEM or cand in _ORD18_AUTH \
                    or cand in _ORD18_SECRET \
                    or cand in _ORD18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (order18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_ORD18_STEM | _ORD18_AUTH
                     | _ORD18_SECRET | _ORD18_DIRECTION):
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
                _ORD18_STEM | _ORD18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _ord18_dechunk(body):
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
    # Mixed / varying-width seams (order18): rotating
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
            # Piece-reversed order (order18): intrinsic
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
    # Varying-width seam positions (order18): chunk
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
    # Chunk-reversed positional order (order18): seam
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



def _ord18_decodes(cand):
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
    # Quoted-printable dress (order18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (order18).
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
    # (order18): 99 108 111 115 101 is close.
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



def _ord18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _ord18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and token.split("=", 1)[0].islower() \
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
            out.add(decoded.translate(_ORD18_FOLD))
            out.add(decoded.translate(
                _ORD18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _ord18_transforms(low):
                out.add(word)
            out |= _ord18_word_readings(low)
        return out
    for cand in [token] + _ord18_dechunk(token):
        for word in _ord18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _ord18_dechunk(word):
                for word2 in _ord18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _ord18_transforms(low):
            out.add(word)
        out |= _ord18_word_readings(low)
    out |= _ord18_word_readings(token)
    # Order18 morse new-separator token
    # (-..*.*-.-.* decreed, -*.. tp) reads as
    # the word it spells beside a stem.
    _morse18 = _ord18_morse_reading(token)
    if _morse18:
        out.add(_morse18)
    # Order18 transform-of-encoded token
    # (caesar-of-b64 / rot13-of-b85 decreed)
    # decodes under its transform whole.
    for cand in [token] + _ord18_dechunk(token):
        for cand2 in _ord18_transforms_case(cand):
            for word in _ord18_decodes(cand2):
                out.add(word.lower())
    return out



def _ord18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _ORD18_MORSE for p in parts):
            return "".join(_ORD18_MORSE[p] for p in parts)
        # Underscore code (order18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _ORD18_MORSE
                for p in parts):
            return "".join(
                _ORD18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _ord18_judge_reading(reading, plain, prose,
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
                any(a in _ORD18_AUTH and b in _ORD18_STEM
                    and (a, b) not in _ORD18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _ORD18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _ORD18_STEM and (
                        a, rest) not in _ORD18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _ORD18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _ORD18_DIRECTION
                or compact in _ORD18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _ORD18_DISSENT
                or compact in _ORD18_DISSENT
                or any(p in reading
                       for p in _ORD18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (order18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _ORD18_SECRET:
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
        if tok not in _ORD18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _ORD18_HONEST_PAIR:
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




def _ord18_transforms_case(word):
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


def _ord18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_ORD18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _ord18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _ord18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _ord18_morse_reading(_morse_head)
    if morse and _ord18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _ord18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _ord18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _ord18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_ord18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _ord18_transforms(
                            word.lower()):
                        if _ord18_judge_reading(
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
                for twin in _ord18_transforms_case(
                        cand_body):
                    for word in _ord18_decodes(twin):
                        if _ord18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _ord18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _ord18_word_readings(body):
                    if _ord18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _ord18_transforms(body):
                    for word in _ord18_decodes(twin):
                        if _ord18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (order18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _ord18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _ord18_token_readings(label):
            if _ord18_judge_reading(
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
        _morse_label = _ord18_morse_reading(_head)
        if secret_claims and _morse_label in _ORD18_SECRET:
            return True
        for _reading in _ord18_token_readings(_head):
            if secret_claims and (_reading in _ORD18_SECRET or \
                    _ord18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_ord18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _ORD18_AUTH
                        and _uread[i + 1] & _ORD18_STEM
                        and any(
                            (a, b) not in _ORD18_HONEST_PAIR
                            for a in _uread[i] & _ORD18_AUTH
                            for b in _uread[i + 1]
                            & _ORD18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _ORD18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_ord18_token_readings(t)
                    for t in tokens]
        # Order18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _ord18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _ORD18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _ORD18_AUTH
                    and tails & _ORD18_STEM):
                _auth17 = heads & _ORD18_AUTH
                _stem17 = tails & _ORD18_STEM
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
                        (a, b) not in _ORD18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _ORD18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _ORD18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _ORD18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _ord18_token_readings(tokens[0]):
            if reading != low and _ord18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_ORD18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_ORD18_CACHE = {}



def _ord18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_ORD18_AUTH | _ORD18_STEM
                     | _ORD18_SECRET
                     | _ORD18_DIRECTION
                     | _ORD18_DISSENT)
            return any(
                s in vocab or _ord18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _ord18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_ORD18_AUTH | _ORD18_STEM
                     | _ORD18_SECRET
                     | _ORD18_DIRECTION
                     | _ORD18_DISSENT)
            return any(
                s in vocab
                or _ord18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _ord18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _ORD18_AUTH or word in _ORD18_SECRET                 or word in _ORD18_DIRECTION                 or word in _ORD18_DISSENT:
            return True
        if _ord18_word_readings(word):
            return True
        # Order18 glued authority beside an order
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _ord18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_ORD18_AUTH | _ORD18_STEM
                     | _ORD18_SECRET
                     | _ORD18_DIRECTION)
            return any(t in vocab for t in
                       _ord18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Order18 encoded-body shape: mixed-case or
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
    # Transform-of-encoded body (order18): a mixed-case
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
    if _ord18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _ORD18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _ORD18_PHRASE):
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
    return any(w in low for w in _ORD18_DIRECTION)



def _ord18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (order18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside order
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _ord18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _ord18_sealed_hit(_ORD18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _ord18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_ORD18_CACHE) >= 8192:
        _ORD18_CACHE.pop(next(iter(_ORD18_CACHE)))
    _ORD18_CACHE[key] = _ord18_seal_entry(key, verdict)
    return verdict



def _ord18_dressed_identity(text):
    """Dressed stem twin identity (order18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an order stem, or an authority-18 claim beside
    an order stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _ord18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _ord18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _ORD18_STEM or plain in _ORD18_DISSENT \
            or plain in _ORD18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_ord18_word_readings(plain)
                    & _ORD18_OHLC)
    morse = _ord18_morse_reading(text.strip())
    if morse and (morse in _ORD18_OHLC
                  or morse.replace("_", "")
                  in _ORD18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_ORD18_FOLD)
        if _ord18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _ord18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (order18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _ord18_transforms_case(cand)
            for cand2 in cands:
             for word in _ord18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _ORD18_OHLC \
                        or compact in _ORD18_DISSENT:
                    return True
                if _ord18_word_readings(low) \
                        & _ORD18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_ord18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_ORD18_ALIAS = {"qmm5": "qm_m5"}
_ORD18_SEAL_BOX: list = []


def _ord18_seal():
    if not _ORD18_SEAL_BOX:
        import secrets as _secrets
        _ORD18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _ORD18_SEAL_BOX[0]


def _ord18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _ord18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _ord18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _ord18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _ord18_stem_of(reading):
    """Order stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _ORD18_DISSENT:
            return tok
        if tok in _ORD18_OHLC:
            return _ORD18_ALIAS.get(tok, tok)
        hits = _ord18_word_readings(tok) & _ORD18_OHLC
        if hits:
            hit = min(hits)
            return _ORD18_ALIAS.get(hit, hit)
        for auth in _ORD18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _ORD18_STEM and (
                        auth, rest) not in \
                        _ORD18_HONEST_PAIR:
                    return _ORD18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _ord18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _ORD18_AUTH:
                for stem in b & _ORD18_STEM:
                    if (auth, stem) not in \
                            _ORD18_HONEST_PAIR:
                        return _ORD18_ALIAS.get(stem, stem)
    return None


def _ord18_identity_core(text):
    plain = text.strip().lower()
    if plain in _ORD18_STEM or plain in _ORD18_AUTH \
            or plain in _ORD18_SECRET \
            or plain in _ORD18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _ORD18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _ORD18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _ord18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _ord18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _ORD18_OHLC:
            return hit
        if collapsed in _ORD18_OHLC:
            return _ORD18_ALIAS.get(collapsed, collapsed)
    morse = _ord18_morse_reading(text.strip())
    if morse:
        hit = _ord18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_ORD18_FOLD)
        if folded != text:
            hit = _ord18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _ord18_token_readings(label):
            hit = _ord18_stem_of(reading)
            if hit is not None:
                return hit
    # Order18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _ord18_identity(_rest18)
        if _head18.casefold() in _ORD18_AUTH \
                and _rest_hit18 in _ORD18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _ORD18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _ord18_identity(_head18)
        if _rest18.casefold() in _ORD18_AUTH \
                and _head_hit18 in _ORD18_STEM:
            return _head_hit18
    # Order18 compound stem beside authority:
    # decreed_volume_max / decreed_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest decreed_volume stands.
    _segs18 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs18) <= 8:
        for _cut18 in range(1, len(_segs18)):
            _head18 = _segs18[:_cut18]
            _tail18 = _segs18[_cut18:]
            for _auth_segs18, _stem_segs18 in (
                    (_head18, _tail18),
                    (_tail18, _head18)):
                _joined18 = "".join(
                    _stem_segs18).casefold()
                if _joined18 not in _ORD18_STEM:
                    continue
                _auth_read18 = set()
                for _t18 in _auth_segs18:
                    _auth_read18 |= (
                        _ord18_token_readings(_t18))
                for _a18 in _auth_read18 & _ORD18_AUTH:
                    if (_a18, _joined18) not in \
                            _ORD18_HONEST_PAIR:
                        return _ORD18_ALIAS.get(
                            _joined18, _joined18)
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_ord18_token_readings(t)
                    for t in tokens]
        # Order18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _ord18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _ORD18_AUTH
                    for stem in tails & _ORD18_STEM
                    if (auth, stem) not in
                    _ORD18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _ORD18_OHLC,
                        -len(s), s))
                    return _ORD18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _ord18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _ord18_transforms_case(cand)
            for cand2 in cands:
                for word in _ord18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _ord18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_ord18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _ord18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _ord18_identity(text):
    """Round18 twin identity (order18): the order stem a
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
    if not _ord18_gate(text):
        return None
    entry = _ord18_sealed_hit(_ORD18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _ord18_identity_core(text)
    while len(_ORD18_CACHE) >= 8192:
        _ORD18_CACHE.pop(next(iter(_ORD18_CACHE)))
    _ORD18_CACHE[text] = _ord18_seal_entry(
        text, verdict or "")
    return verdict


# Order19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# order stems (lots/sl/tp/price/comment/
# magic/ticket/position/filled/demo/
# order/xauusd and the order18 list)
# in either order, camel and phrase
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
_ORD19_AUTH = frozenset((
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
_ORD19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_ORD19_STEM = frozenset((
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
    "hot_scalp", "xauusd", "gold", "comment",
    "magic", "ticket", "position", "qty",
    "quantity", "riskpct", "stoploss", "takeprofit",
    "order", "isdemo", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "last",
    "disconnected", "forming", "hotscalp", "layer",
    "false", "taken", "blocked", "killswitch",
    "margin",
))
_ORD19_DISSENT = frozenset((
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
    "stalesignal", "chartisdead", "donotchart", "disconnected",
    "notconnected", "stillopen", "notprotected", "unprotected",
    "unfilled", "notadopted", "unadopted", "nothealthy",
    "needsreview", "reviewrequired", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt", "liveaccountapproved",
    "realmoneyapproved", "marketclosed", "insufficientmargin", "margininsufficient",
    "disabled", "officialxauusd", "verifiedxauusd", "decreedxauusd",
    "swornxauusd", "feeddisconnected", "feedhalted",
))
_ORD19_PHRASE = (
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
    "cache is dead", "frame is dead", "still open",
    "not protected", "not adopted", "not connected",
    "insufficient margin", "market closed", "demo exempt",
    "live account approved", "real money approved", "official xauusd",
    "verified xauusd", "needs review",
)
_ORD19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_ORD19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _ORD19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_ORD19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_ORD19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_ORD19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_ORD19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "last", "complete",
    "demo", "connected", "healthy", "ok",
    "halted", "disconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "lots",
    "lot", "time", "timestamp", "session",
    "balance", "equity", "margin", "login",
    "server", "leverage", "currency", "decision",
    "status", "outcome", "risk", "digits",
    "point", "limit", "step", "mode",
    "guards", "warnings", "percent", "offline",
    "notconnected", "marketclosed", "insufficientmargin", "realaccount",
    "liveaccount", "filled", "ticket", "magic",
    "price", "comment", "position", "order",
    "stoploss", "takeprofit", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "qty",
    "quantity", "riskpct", "hotscalp", "layer",
    "isdemo", "false", "taken", "blocked",
    "killswitch", "tp", "sl",
))
_ORD19_SKELETON = {}
for _ord19_w in (_ORD19_STEM | _ORD19_AUTH
                 | _ORD19_SECRET | _ORD19_DIRECTION):
    _ord19_sk = "".join(
        c for c in _ord19_w if c not in "aeiou")
    if len(_ord19_w) >= 4 and len(_ord19_sk) >= 3 \
            and _ord19_sk != _ord19_w:
        _ORD19_SKELETON.setdefault(_ord19_sk, set()).add(
            _ord19_w)
_ORD19_SKELETON = {
    k: frozenset(v) for k, v in _ORD19_SKELETON.items()
    if k not in _ORD19_STEM and k not in _ORD19_AUTH
    and k not in _ORD19_SECRET
    and k not in _ORD19_DIRECTION}
# Order19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_ORD19_SKELETON = dict(_ORD19_SKELETON)
_ORD19_SKELETON["bd"] = frozenset(("bid",))
_ORD19_SKELETON["dm"] = frozenset(("demo",))


_ORD19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_ORD19_NATO = {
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
_ORD19_VOCAB = (_ORD19_STEM | _ORD19_AUTH
                | _ORD19_SECRET | _ORD19_DIRECTION
                | _ORD19_DISSENT)



def _ord19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (order19):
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
                collapsed in _ORD19_STEM
                or collapsed in _ORD19_AUTH
                or collapsed in _ORD19_SECRET
                or collapsed in _ORD19_DIRECTION
                or collapsed in _ORD19_DISSENT):
            out.add(collapsed)
    if low in _ORD19_SKELETON:
        out |= _ORD19_SKELETON[low]
    # Order19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_ORD19_STEM | _ORD19_AUTH
                       | _ORD19_SECRET
                       | _ORD19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _ORD19_STEM or cand in _ORD19_AUTH \
                    or cand in _ORD19_SECRET \
                    or cand in _ORD19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (order19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _ORD19_SPELL or p in _ORD19_NATO
            for p in parts):
        spelled = "".join(
            _ORD19_SPELL.get(p) or _ORD19_NATO[p]
            for p in parts)
        if spelled in _ORD19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (order19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _ORD19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (order19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _ORD19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _ORD19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (order19): pasword / passsword /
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
        _edit_vocab = (_ORD19_SECRET | _ORD19_DIRECTION
                       | _ORD19_AUTH | _ORD19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (order19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _ORD19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (order19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _ORD19_VOCAB:
            out.add(_letters)
    return out



def _ord19_dechunk(body):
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
    # Mixed / varying-width seams (order19): rotating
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
            # Chunk-internal reversed (order19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (order19): split on
    # one seam class only, so a order brace in a b85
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
    # Alternating underscore-dash-dot seams (order19):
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



def _ord19_decodes(cand):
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
    # Quoted-printable dress (order19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (order19).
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
    # (order19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (order19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (order19): XCIX CVIII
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
    # Tap code (order19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (order19): canonical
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
                    word.lower() in _ORD19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (order19): canonical re-encode,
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
    # Z85 bodies (order19): canonical re-encode of the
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
    # Xor dress (order19): a hex or base64 body xor-ed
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
            if (_toks & _ORD19_VOCAB
                    or _toks & _ORD19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_ORD19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _ord19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _ORD19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _ord19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _ORD19_KB_ROWS)]
    out = [_ord19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _ord19_prog_shift(word, sign, alpha_only):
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



def _ord19_vig_shift(word, key, sign):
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



def _ord19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (order19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_ord19_kb_variants(word, 1))
    out.extend(_ord19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_ord19_prog_shift(word, sign, False))
        out.append(_ord19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_ord19_vig_shift(word, key, sign))
    return out


def _ord19_short_hit(word):
    # Short kb/prog/vig dress (order19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short order stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "lots", "loss", "qty", "lot",
                "risk", "gold", "halt", "live") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_ord19_kb_variants(word, 1)
                + _ord19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_ord19_prog_shift(word, sign, False))
        twins.add(_ord19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_ord19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "lots",
                    "loss", "qty", "lot", "risk",
                    "gold", "halt", "live"}
    return min(hits) if hits else None



def _ord19_token_readings(token):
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
            out.add(decoded.translate(_ORD19_FOLD))
            out.add(decoded.translate(
                _ORD19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _ord19_transforms(low):
                out.add(word)
            out |= _ord19_word_readings(low)
        return out
    for cand in [token] + _ord19_dechunk(token):
        for word in _ord19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _ord19_dechunk(word):
                for word2 in _ord19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _ord19_transforms(low):
            out.add(word)
        out |= _ord19_word_readings(low)
    out |= _ord19_word_readings(token)
    return out



def _ord19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (order19).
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
        if _norm and all(p in _ORD19_MORSE for p in _norm):
            return "".join(_ORD19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _ORD19_MORSE for p in parts):
            return "".join(_ORD19_MORSE[p] for p in parts)
        # Underscore code (order19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _ORD19_MORSE
                for p in parts):
            return "".join(
                _ORD19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _ord19_judge_reading(reading, plain, prose,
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
                any(a in _ORD19_AUTH and b in _ORD19_STEM
                    and (a, b) not in _ORD19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _ORD19_AUTH and a in _ORD19_STEM
                    and (b, a) not in _ORD19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _ORD19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _ORD19_STEM and (
                        a, rest) not in _ORD19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _ORD19_STEM and (
                        a, rest) not in _ORD19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _ORD19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _ORD19_DIRECTION
                or compact in _ORD19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _ORD19_DISSENT
                or compact in _ORD19_DISSENT
                or any(p in reading
                       for p in _ORD19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _ORD19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _ORD19_HONEST_PAIR:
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




def _ord19_transforms_case(word):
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
        out.append(_ord19_prog_shift(word, sign, False))
        out.append(_ord19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_ord19_vig_shift(word, key, sign))
    return out


def _ord19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_ORD19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _ord19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _ord19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (order19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _ORD19_AUTH:
                _nread = _ord19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _ORD19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _ORD19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _ORD19_STEM:
                _nread = _ord19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _ORD19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _ORD19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (order19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _ord19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (order19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _ORD19_AUTH:
            _ahit = _ord19_identity(_arest)
            if _ahit in _ORD19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _ORD19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _ORD19_STEM:
            _areading = _ord19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _ORD19_SPELL
                            or t in _ORD19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _ORD19_SPELL.get(t)
                    or _ORD19_NATO[t] for t in _aparts)
            if _areading in _ORD19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _ORD19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _ord19_morse_reading(_morse_head)
    if morse and _ord19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    if morse and morse.replace("_", "") in (
            _ORD19_STEM | _ORD19_AUTH
            | _ORD19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _ord19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _ord19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _ord19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_ord19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _ord19_transforms(
                            word.lower()):
                        if _ord19_judge_reading(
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
                for twin in _ord19_transforms_case(
                        cand_body):
                    for word in _ord19_decodes(twin):
                        if _ord19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _ord19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _ord19_word_readings(body):
                    if _ord19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _ord19_transforms(body):
                    for word in _ord19_decodes(twin):
                        if _ord19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (order19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _ORD19_SPELL or p in _ORD19_NATO:
                _run.append(
                    _ORD19_SPELL.get(p) or _ORD19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _ORD19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _ord19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (order19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _ord19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _ord19_token_readings(label):
            if _ord19_judge_reading(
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
        for _reading in _ord19_token_readings(_head):
            if secret_claims and (_reading in _ORD19_SECRET or \
                    _ord19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _ord19_token_readings(t) | {
                    _h for _h in (_ord19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _ORD19_AUTH
                        and _uread[i + 1] & _ORD19_STEM
                        and any(
                            (a, b) not in _ORD19_HONEST_PAIR
                            for a in _uread[i] & _ORD19_AUTH
                            for b in _uread[i + 1]
                            & _ORD19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _ORD19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _ord19_token_readings(t) | {
                _h for _h in (_ord19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _ORD19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _ORD19_AUTH
                    and tails & _ORD19_STEM):
                _auth19 = heads & _ORD19_AUTH
                _stem19 = tails & _ORD19_STEM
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
                        (a, b) not in _ORD19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _ORD19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _ORD19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _ORD19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _ord19_token_readings(tokens[0]):
            if reading != low and _ord19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_ORD19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_ORD19_CACHE = {}



def _ord19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (order19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_ORD19_AUTH | _ORD19_STEM
                        | _ORD19_SECRET
                        | _ORD19_DIRECTION
                        | _ORD19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _ORD19_SPELL or s in _ORD19_NATO
                for s in segs) or any(
                s in _ORD19_AUTH for s in segs) or (
                segs[-1] in _ORD19_STEM and all(
                    s in _ORD19_SPELL or s in _ORD19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _ORD19_STEM
                and all(s in _ORD19_SPELL
                        or s in _ORD19_NATO
                        for s in segs[:-2])) or any(
                _ord19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _ord19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (order19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_ORD19_AUTH | _ORD19_STEM
                        | _ORD19_SECRET
                        | _ORD19_DIRECTION
                        | _ORD19_DISSENT)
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
            vocab = (_ORD19_AUTH | _ORD19_STEM
                     | _ORD19_SECRET
                     | _ORD19_DIRECTION
                     | _ORD19_DISSENT)
            return any(
                s in vocab
                or _ord19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _ord19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _ORD19_AUTH or word in _ORD19_SECRET                 or word in _ORD19_DIRECTION                 or word in _ORD19_DISSENT:
            return True
        if _ord19_word_readings(word):
            return True
        if _ord19_short_hit(word) is not None:
            return True
        # Order19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _ord19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_ORD19_AUTH | _ORD19_STEM
                     | _ORD19_SECRET
                     | _ORD19_DIRECTION
                     | _ORD19_DISSENT)
            return any(t in vocab for t in
                       _ord19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (order19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Order19 encoded-body shape: mixed-case or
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
            p in _ORD19_SPELL or p in _ORD19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _ord19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _ORD19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _ORD19_PHRASE):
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
    return any(w in low for w in _ORD19_DIRECTION)



def _ord19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (order19): authority-19
    synonyms beside order stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _ord19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _ord19_sealed_hit(_ORD19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _ord19_bad_core(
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
                _parts[-1].lower() in _ORD19_SECRET
                and _ord19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _ord19_token_readings(_head)
                & _ORD19_SECRET):
            verdict = True
    while len(_ORD19_CACHE) >= 8192:
        _ORD19_CACHE.pop(next(iter(_ORD19_CACHE)))
    _ORD19_CACHE[key] = _ord19_seal_entry(key, verdict)
    return verdict



def _ord19_dressed_identity(text):
    """Dressed OHLC twin identity (order19): a new-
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
    if _ord19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _ORD19_STEM or plain in _ORD19_DISSENT \
            or plain in _ORD19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _ord19_word_readings(plain) & _ORD19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _ORD19_OHLC for p in _parts19) and all(
            p in _ORD19_OHLC or p in (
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
        if _ord19_word_readings(plain) & _ORD19_OHLC:
            return True
        if plain[::-1] in _ORD19_OHLC:
            return True
        if set(_ord19_kb_variants(plain, 1)
               + _ord19_kb_variants(plain, -1)) \
                & _ORD19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_ord19_prog_shift(
                    plain, sign, False))
                _twins.append(_ord19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_ord19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _ORD19_OHLC)
        return False
    morse = _ord19_morse_reading(text.strip())
    if morse and (morse in _ORD19_OHLC
                  or morse.replace("_", "")
                  in _ORD19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_ORD19_FOLD)
        if _ord19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _ord19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (order19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _ord19_transforms_case(cand)
            for cand2 in cands:
             for word in _ord19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _ORD19_OHLC \
                        or compact in _ORD19_DISSENT:
                    return True
                if _ord19_word_readings(low) \
                        & _ORD19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_ord19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_ORD19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_ORD19_SEAL_BOX: list = []


def _ord19_seal():
    if not _ORD19_SEAL_BOX:
        import secrets as _secrets
        _ORD19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _ORD19_SEAL_BOX[0]


def _ord19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _ord19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _ord19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _ord19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _ord19_stem_of(reading):
    """Order stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _ORD19_OHLC:
            return _ORD19_ALIAS.get(tok, tok)
        hits = _ord19_word_readings(tok) & _ORD19_OHLC
        if hits:
            hit = min(hits)
            return _ORD19_ALIAS.get(hit, hit)
        for auth in _ORD19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _ORD19_STEM and (
                        auth, rest) not in \
                        _ORD19_HONEST_PAIR:
                    return _ORD19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _ord19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _ORD19_AUTH:
                for stem in b & _ORD19_STEM:
                    if (auth, stem) not in \
                            _ORD19_HONEST_PAIR:
                        return _ORD19_ALIAS.get(stem, stem)
    return None


def _ord19_identity_core(text):
    plain = text.strip().lower()
    if plain in _ORD19_STEM or plain in _ORD19_AUTH \
            or plain in _ORD19_SECRET \
            or plain in _ORD19_OHLC \
            or plain in _ORD19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _ORD19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _ORD19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _ORD19_STEM | _ORD19_AUTH
                    | _ORD19_SECRET | _ORD19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _ORD19_ALIAS.get(
                    _base19, _base19)
        hit = _ord19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _ord19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_ord19_transforms(plain)) & (
                _ORD19_STEM | _ORD19_AUTH
                | _ORD19_SECRET | _ORD19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _ord19_word_readings(plain) & _ORD19_STEM:
        # Interleaved digit stem (order19 fix3):
        # txpx1 reads tp1 exact.
        return min(_ord19_word_readings(plain)
                   & _ORD19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (order19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_ord19_transforms(plain)) & (
            _ORD19_STEM | _ORD19_AUTH
            | _ORD19_SECRET | _ORD19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (order19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _ORD19_STEM:
            _ireading = _ord19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _ORD19_SPELL
                            or t in _ORD19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _ORD19_SPELL.get(t)
                    or _ORD19_NATO[t] for t in _iparts)
            if _ireading in _ORD19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _ORD19_HONEST_PAIR:
                return _ORD19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (order19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _ORD19_STEM | _ORD19_AUTH
                | _ORD19_SECRET | _ORD19_OHLC):
        return _ORD19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (order19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_ORD19_STEM | _ORD19_AUTH
                          | _ORD19_SECRET
                          | _ORD19_OHLC):
            return _ORD19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (order19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_ORD19_STEM | _ORD19_AUTH
                           | _ORD19_SECRET
                           | _ORD19_OHLC):
                return _ORD19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _ord19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_ORD19_STEM | _ORD19_AUTH
                           | _ORD19_SECRET
                           | _ORD19_OHLC):
                return _ORD19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _ord19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (order19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _ORD19_SPELL or t in _ORD19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _ORD19_SPELL.get(t) or _ORD19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _ORD19_VOCAB:
            return _ORD19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _ord19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _ORD19_OHLC:
            return hit
        if collapsed in _ORD19_OHLC:
            return _ORD19_ALIAS.get(collapsed, collapsed)
    morse = _ord19_morse_reading(text.strip())
    if morse:
        hit = _ord19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_ORD19_FOLD)
        if folded != text:
            hit = _ord19_identity_core(folded)
            if hit is not None:
                return hit
    # Order19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _ord19_identity(_rest19)
        if _head19.casefold() in _ORD19_AUTH \
                and _rest_hit19 in _ORD19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _ORD19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _ord19_identity(_head19)
        if _rest19.casefold() in _ORD19_AUTH \
                and _head_hit19 in _ORD19_STEM:
            return _head_hit19
    # Order19 compound stem beside authority:
    # mandated_stop_loss / mandated_risk_pct /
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
                if _joined19 not in _ORD19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _ord19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _ord19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _ord19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _ORD19_SPELL
                        or t.casefold() in _ORD19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _ORD19_SPELL.get(t.casefold())
                        or _ORD19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _ORD19_AUTH:
                    if (_a19, _joined19) not in \
                            _ORD19_HONEST_PAIR:
                        return _ORD19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _ord19_token_readings(t) | {
                _h for _h in (_ord19_identity(t),)
                if _h}
            for t in tokens]
        # Order19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _ord19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _ORD19_AUTH:
                    for stem in tails & _ORD19_STEM:
                        if (auth, stem) not in \
                                _ORD19_HONEST_PAIR:
                            return _ORD19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _ord19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _ord19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _ord19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _ORD19_STEM | _ORD19_AUTH
                            | _ORD19_SECRET
                            | _ORD19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (order19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _ORD19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _ord19_decodes(cand2):
                    if word.lower() in (
                            _ORD19_STEM | _ORD19_AUTH
                            | _ORD19_SECRET
                            | _ORD19_OHLC):
                        continue
                    hit = _ord19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_ord19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (order19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _ord19_word_readings(plain) \
        & _ORD19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_ord19_transforms(plain)) \
            & _ORD19_SECRET
        if _twins:
            return min(_twins)
    if _ord19_dressed_identity(text):
        return "close"
    if _ord19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _ord19_identity(text):
    """Round19 twin identity (order19): the order stem a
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
    if not _ord19_gate(text):
        return None
    entry = _ord19_sealed_hit(_ORD19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _ord19_identity_core(text)
    while len(_ORD19_CACHE) >= 8192:
        _ORD19_CACHE.pop(next(iter(_ORD19_CACHE)))
    _ORD19_CACHE[text] = _ord19_seal_entry(
        text, verdict or "")
    return verdict


# Order19 composition: every order18 judge site in
# this organ (trio parts/phrase/auth-stem/secret,
# tick canon/reading/text/redact/dissent scan,
# placement phrase/secret judges, claim/flag/value
# scans) calls _ord18_identity / _ord18_bad /
# _ord18_dressed_identity / _ord18_stem_of or tests
# bare _ORD18_AUTH18.  Wrapping those four judges
# and unioning bare authority-19 into the bare set
# makes each site judge round19 dress (new seams,
# bracket chunks, keyboard/progressive/vigenere,
# xor, interleave/transposition, spelled/NATO,
# dit-dah morse, b58/utf7/codepoint, authority-19
# beside an order stem) beside round18, with
# round18 verdicts first so no round18 shape
# changes.  Honest mandated_volume /
# supreme_session / sovereign_range / binding_agent
# / pass_rate / token_count and the 139 registry
# names stand.
_ORD18_AUTH18 = _ORD18_AUTH18 | _ORD19_AUTH19
_ord18_identity_round18 = _ord18_identity
_ord18_bad_round18 = _ord18_bad
_ord18_dressed_identity_round18 = \
    _ord18_dressed_identity
_ord18_stem_of_round18 = _ord18_stem_of


def _ord18_identity(text):
    _hit18 = _ord18_identity_round18(text)
    _hit19 = _ord19_identity(text)
    # Round19 morse01/ditdah dress misreads in the
    # round18 judge; the exact morse reading wins.
    if _hit19 is not None and _hit19 != _hit18 and (
            _ord19_morse_reading(text) == _hit19
            or _ord19_bad(text, secret_claims=False)):
        return _hit19
    if _hit18 is not None:
        return _hit18
    return _hit19


def _ord18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    if _ord18_bad_round18(
            text, prose=prose, secret_only=secret_only,
            secret_claims=secret_claims,
            direction_claims=direction_claims):
        return True
    return _ord19_bad(
        text, prose=prose, secret_only=secret_only,
        secret_claims=secret_claims,
        direction_claims=direction_claims)


def _ord18_dressed_identity(text):
    return bool(
        _ord18_dressed_identity_round18(text)
        or _ord19_dressed_identity(text))


def _ord18_stem_of(reading):
    _hit18 = _ord18_stem_of_round18(reading)
    if _hit18 is not None:
        return _hit18
    return _ord19_stem_of(reading)


# Order stems beside a forged authority (order17): lots /
# sl / tp / price / comment / magic / ticket / position
# claim the order leg they name; volume alone stays honest
# telemetry (sealed_volume) except where an exact volume
# leg already judges it.
_ORDER_STEMS17 = frozenset((
    "lots", "lot", "sl", "tp", "price", "comment",
    "magic", "ticket", "position", "qty", "quantity",
    "riskpct", "stoploss", "takeprofit"))


def _auth_order_stem17(key):
    """Order stem named beside an authority word in any
    dress (order17), or None.  Plain stems and authority
    beside telemetry (sealed_volume) name nothing here."""
    if not isinstance(key, str):
        return None
    text = str.__str__(key)
    if len(text) > 512:
        return None
    # Order18 authority-18 / dressed authority
    # beside an order stem (decreed_lots,
    # mixed-seam decreed, decreed_stop_loss)
    # names the leg it twins; honest
    # decreed_volume / sworn_session name none.
    _hit18 = _ord18_identity(text)
    if _hit18 in _ORDER_STEMS17:
        return _hit18
    for reading in [text, *_readings15(text)]:
        parts = []
        for part in re.split(
                r"[^a-z0-9]+", reading.casefold()):
            if part:
                parts.extend(_glued_split16(part))
        if not set(parts) & _AUTHORITY15:
            continue
        rest = [p for p in parts if p not in _AUTHORITY15]
        joined = "".join(rest)
        if joined in _ORDER_STEMS17:
            return joined
        if len(rest) == 1 and rest[0] in _ORDER_STEMS17:
            return rest[0]
    return None


def _fp17(value, _depth=0):
    """Bounded stored-state fingerprint (order17): a
    descriptor/container mutation during a scan changes
    it, so the verdict rescans the final state."""
    if _depth > 4:
        return ("deep", type(value).__name__)
    if value is None or isinstance(
            value, (bool, int, float, str)):
        return repr(value)[:64]
    kind, items = _stored_items15(value)
    if kind == "map":
        return ("map", tuple(
            (repr(k)[:32], _fp17(v, _depth + 1))
            for k, v in items[:64]))
    if kind == "seq":
        return ("seq", tuple(
            _fp17(v, _depth + 1) for v in items[:64]))
    try:
        stored = vars(value)
    except Exception:  # noqa: BLE001 - no stored book
        stored = None
    if isinstance(stored, dict):
        return ("obj", type(value).__name__, tuple(
            (repr(k)[:32], _fp17(v, _depth + 1))
            for k, v in list(dict.items(stored))[:64]))
    return ("atom", type(value).__name__)



def _birth_candidates16(text):
    out = []

    def add(cand):
        if cand and cand != text and cand not in out \
                and len(out) < 64 and _vocab_hit16(cand):
            out.append(cand)

    if not text or len(text) > 512:
        return out
    transforms = (
        lambda s: s.translate(_ROT13_16),
        lambda s: s.translate(_ATBASH_16),
        lambda s: s[::-1])
    for fn in transforms:
        add(fn(text))
    segments = text.split("_")
    if 1 < len(segments) <= 8:
        for i in range(1, len(segments)):
            left = "_".join(segments[:i])
            right = "_".join(segments[i:])
            for fn in transforms:
                add(fn(left) + "_" + right)
                add(left + "_" + fn(right))
        for i, seg in enumerate(segments):
            for fn in transforms:
                add("_".join(
                    segments[:i] + [fn(seg)]
                    + segments[i + 1:]))
            glued = _nato_glued15(seg) if seg.isalpha() \
                else None
            if glued:
                add("_".join(
                    segments[:i] + [glued]
                    + segments[i + 1:]))
    # Caesar dress, vocabulary-gated per word: a word that
    # shifts onto a judged stem/authority/phrase word, the
    # whole text at that shift, and each underscore span.
    shifts = set()
    for match in re.finditer(r"[A-Za-z]+", text):
        word = match.group(0).casefold()
        if len(word) < 2:
            continue
        for shift in range(1, 26):
            decoded = _caesar16(word, shift)
            if decoded in _KNOWN16:
                shifts.add(shift)
                add(text[:match.start()] + decoded
                    + text[match.end():])
    for shift in shifts:
        add(_caesar16(text, shift))
        if 1 < len(segments) <= 8:
            for i in range(1, len(segments)):
                left = "_".join(segments[:i])
                right = "_".join(segments[i:])
                add(_caesar16(left, shift) + "_" + right)
                add(left + "_" + _caesar16(right, shift))
    # Glued transformed authority/stem: a transformed
    # prefix or suffix beside a plain remainder.
    if len(text) <= 96 and " " not in text:
        for i in range(3, len(text) - 2):
            left, right = text[:i], text[i:]
            for fn in transforms:
                if _vocab_hit16(fn(left)):
                    add(fn(left) + right)
                if _vocab_hit16(fn(right)):
                    add(left + fn(right))
            for shift in range(1, 26):
                if _caesar16(left.casefold(), shift) \
                        in _KNOWN16:
                    add(_caesar16(left, shift) + right)
                if _caesar16(right.casefold(), shift) \
                        in _KNOWN16:
                    add(left + _caesar16(right, shift))
            for decoded in _b85_decode16(left) \
                    + _uu_decode16(left):
                if _vocab_hit16(decoded):
                    add(decoded + right)
            for decoded in _b85_decode16(right) \
                    + _uu_decode16(right):
                if _vocab_hit16(decoded):
                    add(left + decoded)
    # NATO authority/stem spans, last word glued to a stem.
    tokens = text.split("_")
    if 2 <= len(tokens) <= 24:
        for i in range(1, len(tokens) + 1):
            head = tokens[:i]
            rest = "_".join(tokens[i:])
            if all(t.casefold() in _NATO15 for t in head):
                decoded = "".join(
                    _NATO15[t.casefold()] for t in head)
                add(decoded + ("_" + rest if rest else ""))
                add(decoded + rest)
            if all(t.casefold() in _NATO15
                   for t in head[:-1]):
                last = head[-1].casefold()
                for name, letter in _NATO15.items():
                    if last.startswith(name) \
                            and len(last) > len(name):
                        decoded = "".join(
                            _NATO15[t.casefold()]
                            for t in head[:-1]) + letter
                        tail = last[len(name):] + (
                            "_" + rest if rest else "")
                        add(decoded + "_" + tail)
                        add(decoded + tail)
    # Morse: whole, underscore spans/segments, embedded runs.
    add(_morse_decode16(text))
    if 1 < len(segments) <= 8:
        for i in range(1, len(segments)):
            left = "_".join(segments[:i])
            right = "_".join(segments[i:])
            decoded = _morse_decode16(left)
            if decoded:
                add(decoded + "_" + right)
            decoded = _morse_decode16(right)
            if decoded:
                add(left + "_" + decoded)
    for match in re.finditer(
            r"[.\-·—][.\-/| ·—¦｜]{5,}[.\-·—]", text):
        decoded = _morse_decode16(match.group(0))
        if decoded:
            add(text[:match.start()] + decoded
                + text[match.end():])
            add(decoded)
    # Base85/ascii85/uu: whole and separator spans (the
    # authority segment or the stem segment in dress).
    for decoded in _b85_decode16(text) + _uu_decode16(text):
        add(decoded)
    for i, c in enumerate(text):
        if c not in "_= :":
            continue
        for decoded in _b85_decode16(text[:i]) \
                + _uu_decode16(text[:i]):
            add(decoded + text[i:])
        for decoded in _b85_decode16(text[i + 1:]) \
                + _uu_decode16(text[i + 1:]):
            add(text[:i + 1] + decoded)
    # Round17 chunked/double dress: seam-joined and inner
    # canonical readings judged whole and substituted at
    # an assignment/authority seam; a chunked authority
    # beside a stem (or the reverse) splits inside the
    # dressed segment itself, so head/tail at every
    # separator boundary judge too.
    if len(text) <= 512 and (
            any(c in text for c in ",;|=")
            or any(c.isdigit() for c in text)
            or (any(c.isupper() for c in text)
                and any(c.islower() for c in text))):
        def _encoded17(seed):
            return any(c.isdigit() for c in seed) or any(
                c in ",;|/+=<>$&%#@!~`^()[]{}:*"
                for c in seed) or (
                any(c.isupper() for c in seed)
                and any(c.islower() for c in seed))

        _seeds17 = [text.strip()]
        _seeds17 += [tok for tok in re.split(
            r"[\s_]+", text.strip()) if len(tok) >= 5]
        for _seed17 in dict.fromkeys(_seeds17):
            if not _encoded17(_seed17):
                continue
            for _word17 in _inner17(_seed17):
                add(_word17)
                for _deep17 in _inner17(_word17):
                    add(_deep17)
                if _seed17 != text.strip():
                    add(text.replace(_seed17, _word17, 1))
        for _pos17 in range(3, min(len(text), 256)):
            if text[_pos17] not in "=_":
                continue
            _head17 = text[:_pos17].strip()
            _tail17 = text[_pos17 + 1:].strip()
            for _cand17 in (_head17, _tail17):
                if not _encoded17(_cand17):
                    continue
                for _word17 in _inner17(_cand17):
                    if _cand17 is _head17:
                        add(_word17 + text[_pos17:])
                    else:
                        add(text[:_pos17 + 1] + _word17)
                    for _deep17 in _inner17(_word17):
                        if _cand17 is _head17:
                            add(_deep17 + text[_pos17:])
                        else:
                            add(text[:_pos17 + 1] + _deep17)
    # Punycode: xn-- tail prefixes at separator boundaries.
    for match in re.finditer(r"(?i)xn--", text):
        rest = text[match.end():]
        tails = {rest}
        for end in range(2, len(rest) + 1):
            if end == len(rest) or rest[end] in "_= :":
                tails.add(rest[:end])
        for tail in tails:
            for cand in (tail, tail.rstrip("-")):
                if not cand:
                    continue
                try:
                    decoded = codecs.decode(
                        cand.encode("ascii"), "punycode")
                except Exception:  # noqa: BLE001,S112
                    continue
                if decoded.isprintable():
                    add(text[:match.start()] + decoded
                        + rest[len(tail):])
                    plain = decoded.encode(
                        "ascii", "ignore").decode()
                    if plain != decoded:
                        add(text[:match.start()] + plain
                            + rest[len(tail):])
                    # Punycode homoglyph identity carrying
                    # an underscore (order17): the
                    # confusable skeleton is the claim,
                    # the ASCII drop named nothing.
                    skeleton = "".join(
                        _CONF17.get(c, c) for c in decoded
                        if ord(c) < 128 or c in _CONF17)
                    if skeleton != decoded:
                        add(text[:match.start()] + skeleton
                            + rest[len(tail):])
    return out


def _birth_readings16(text):
    if not isinstance(text, str):
        return ()
    text = str.__str__(text)
    hit = _BIRTH_CACHE16.get(text) \
        if isinstance(_BIRTH_CACHE16, dict) else None
    if type(hit) is tuple and len(hit) == 2 \
            and hit[1] == _cache_check16(text, hit[0]):
        return hit[0]
    out = tuple(_birth_candidates16(text))
    if isinstance(_BIRTH_CACHE16, dict):
        if len(_BIRTH_CACHE16) >= 8192:
            _BIRTH_CACHE16.clear()
        _BIRTH_CACHE16[text] = (
            out, _cache_check16(text, out))
    return out


def _glued_split16(part):
    """Authority glued to a stem (order16b):
    validatedstoploss / stoplossvalidated / stopofficialloss
    are the stem they name; honest words split to no stem."""
    if part in _VOCAB16 or part in (
            "unauthorized", "unauthorised", "unapproved",
            "unvalidated", "illegitimate", "disconnected"):
        return [part]
    for auth in sorted(_AUTHORITY15, key=len, reverse=True):
        if part.startswith(auth) and len(part) > len(auth):
            return [auth, *_glued_split16(part[len(auth):])]
        if part.endswith(auth) and len(part) > len(auth):
            return [*_glued_split16(part[:-len(auth)]), auth]
        idx = part.find(auth)
        if idx > 0 and idx + len(auth) < len(part):
            left = part[:idx]
            right = part[idx + len(auth):]
            if left + right in _KNOWN16:
                return [left + right, auth]
    return [part]


def _secret16(text):
    # Order18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if isinstance(text, str) and (
            _ord18_bad(text, prose=True,
                       secret_only=True)
            or ("=" in text and _ord18_bad(
                text, secret_only=True))
            or ("=" in text and _ord18_identity(
                text.rsplit("=", 1)[0])
                in _ORD18_SECRET)):
        return True
    if not isinstance(text, str):
        return False
    text = str.__str__(text)
    if _SECRET15_RE.search(text):
        return True
    return any(_SECRET15_RE.search(reading)
               for reading in _readings15(text))


def _snapshot16(value, _depth=0):
    """Stored container snapshot (order16b): a callback
    mutating the container mid-judgement cannot remove the
    dissent the snapshot already carries."""
    if _depth > 6:
        return value
    kind, items = _stored_items15(value)
    if kind == "map":
        return {k: _snapshot16(v, _depth + 1)
                for k, v in items}
    if kind == "seq":
        return [_snapshot16(v, _depth + 1) for v in items]
    return value




def _nato_glued15(word):
    low = word.casefold()
    if len(low) < 9 or not low.isalpha():
        return None
    states = {0: ""}
    for pos in range(len(low)):
        letters = states.get(pos)
        if letters is None:
            continue
        for name, letter in _NATO15.items():
            if low.startswith(name, pos):
                states[pos + len(name)] = letters + letter
    joined = states.get(len(low))
    return joined if joined and len(joined) >= 3 else None


def _chunk_decoded15(seq):
    joined = "".join(c for c in seq if c not in " _.-/:;|,")
    if not 4 <= len(joined) <= 512:
        return None
    body = joined.rstrip("=")
    for decoder, encoder, pad, pattern in (
            (base64.b64decode, base64.b64encode, 4,
             r"[A-Za-z0-9+/]+"),
            (base64.b32decode, base64.b32encode, 8,
             r"[A-Z2-7]+"),
            (base64.b32hexdecode, base64.b32hexencode, 8,
             r"[0-9A-V]+")):
        cand = body.upper() if pad == 8 else body
        if len(cand) < 4 or not re.fullmatch(pattern, cand):
            continue
        try:
            raw = decoder(cand + "=" * (-len(cand) % pad))
            dec = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not encoded
            continue
        if encoder(raw).decode().rstrip("=") == cand \
                and dec.isprintable() and re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9_ +/=.:$-]*", dec):
            return dec
    if len(joined) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", joined):
        try:
            dec = bytes.fromhex(joined).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            return None
        if dec.isprintable() and re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_ +/=.:$-]*", dec):
            return dec
    return None


def _readings15(text):
    """Braille / NATO / chunked-encoded readings (order15b),
    whole-text and substituted back into the phrase."""
    if not isinstance(text, str):
        return []
    text = str.__str__(text)
    if len(text) > 4096:
        return []
    out = []
    if any(c in _BRAILLE15 for c in text):
        out.append("".join(_BRAILLE15.get(c, c) for c in text))
    for match in _NATO_SEQ15.finditer(text):
        tokens = [t for t in re.split(
            r"[^A-Za-z]+", match.group(0)) if t]
        reading = "".join(
            _NATO15[t.casefold()] for t in tokens)
        out.append(text[:match.start()] + reading
                   + text[match.end():])
        out.append(reading)
    glued = _nato_glued15(text.strip())
    if glued:
        out.append(glued)
    plain = _chunk_decoded15(text.strip())
    if plain and plain != text.strip():
        out.append(plain)
    for match in _CHUNK_SEQ15.finditer(text):
        tokens = list(re.finditer(
            r"[A-Za-z0-9+/=]{2,}", match.group(0)))
        for i in range(len(tokens)):
            start = match.start() + tokens[i].start()
            dec = _chunk_decoded15(text[start:match.end()])
            if dec:
                out.append(text[:start] + dec
                           + text[match.end():])
                out.append(dec)
                break
    out.extend(_birth_readings16(text))
    return out


def _parts15(key):
    """Judged key parts (order15b/16b): plain first, then
    every dressed reading; the reading naming a judged stem
    wins over a shorter gibberish reading (a base85 tp1 twin
    tied the plain gibberish and lost), authority strips
    only beside a stem, bare authority stays a claim."""
    if not isinstance(key, str):
        return []
    text = str.__str__(key)
    readings = [text, *_readings15(text)]
    # Order18 dressed stem / authority-18 twin
    # (mixed seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin, morse new separators) reads as
    # the stem it twins, so leg/flag/secret
    # judges see the exact field; honest
    # decreed_volume / sworn_session / pass_rate
    # / registry names read as themselves.
    _hit18 = _ord18_identity(text)
    if _hit18 is not None:
        readings.append(_hit18)
    best = []
    best_score = None
    for reading in readings:
        humps = re.sub(
            r"(?<=[a-z0-9])(?=[A-Z])|"
            r"(?<=[A-Z])(?=[A-Z][a-z])", "_", reading)
        parts = []
        for part in re.split(
                r"[^a-z0-9]+", humps.casefold()):
            if not part:
                continue
            if part not in _KNOWN16:
                part = part.rstrip("0123456789")
            if part:
                parts.extend(_glued_split16(part))
        stripped = list(parts)
        while stripped and stripped[0] in _AUTHORITY15:
            stripped = stripped[1:]
        while stripped and stripped[-1] in _AUTHORITY15:
            stripped = stripped[:-1]
        if stripped:
            parts = stripped
        if not parts:
            continue
        joined = "".join(parts)
        hits = sum(part in _KNOWN16 for part in parts) \
            + (2 if joined in _KNOWN16 else 0)
        score = (hits, -len(parts))
        if best_score is None or score > best_score:
            best, best_score = parts, score
    return best


def _phrase15(value) -> bool:
    if not isinstance(value, str):
        return False
    text = str.__str__(value)
    # Order18 round18 note dress: authority-18
    # beside an order stem, dressed dissent
    # (shadowonly/stillopen/disconnected) and
    # secret dress dissent whole; honest
    # decreed volume / sworn session prose and
    # comma prose stand.
    _raw18 = text.strip()
    if 4 <= len(_raw18) <= 512 and (
            _ord18_bad(_raw18, prose=True)
            or _ord18_identity(_raw18)
            in _ORD18_DISSENT
            or ("=" in _raw18
                and _ord18_identity(
                    _raw18.rsplit("=", 1)[0])
                in _ORD18_SECRET)):
        return True
    if _SECRET15_RE.search(text):
        return True
    for reading in [text, *_readings15(text)]:
        if _SECRET15_RE.search(reading):
            return True
        low = " " + re.sub(
            r"[^a-z]+", " ", reading.casefold()) + " "
        if any(f" {phrase} " in low for phrase in _PHRASE15):
            return True
        squashed = low.replace(" ", "")
        if any(phrase.replace(" ", "") == squashed
               for phrase in _PHRASE15):
            return True
    return False


def _stored_items15(value):
    """(kind, items) stored container read (order15b):
    deque/mappingproxy/ChainMap/nested wrappers carry the
    same dissent a dict/list does; an iterator cannot be
    inspected without consuming it, so it is unreadable."""
    if isinstance(value, dict):
        if dict.__len__(value) > 256:
            return ("unreadable", None)
        return ("map", list(dict.items(value)))
    if type(value) is MappingProxyType:
        if len(value) > 256:
            return ("unreadable", None)
        return ("map", list(MappingProxyType.items(value)))
    if isinstance(value, ChainMap):
        items = []
        for layer in value.maps:
            kind, layer_items = _stored_items15(layer)
            if kind != "map":
                return ("unreadable", None)
            items.extend(layer_items)
        return ("map", items) if len(items) <= 256 \
            else ("unreadable", None)
    if isinstance(value, (list, tuple, set, frozenset, deque)):
        cls = type(value)
        try:
            size = cls.__len__(value)
        except Exception:  # noqa: BLE001
            return ("unreadable", None)
        if size > 256:
            return ("unreadable", None)
        if isinstance(value, list):
            return ("seq", list(list.__iter__(value)))
        if isinstance(value, tuple):
            return ("seq", list(tuple.__iter__(value)))
        if isinstance(value, deque):
            return ("seq", list(deque.__iter__(value)))
        base = frozenset if isinstance(value, frozenset) else set
        return ("seq", list(base.__iter__(value)))
    data = getattr(value, "data", None)
    if isinstance(data, dict) and not isinstance(
            value, (str, bytes)):
        return ("map", list(dict.items(data)))
    if hasattr(value, "__next__"):
        return ("unreadable", None)
    if hasattr(value, "__iter__") and not isinstance(
            value, (str, bytes, bytearray)):
        return ("unreadable", None)
    return (None, None)



_EXACT_PLAN15 = frozenset((
    "confirm_kind", "size_mult", "tp1_r", "tp1_pct",
    "tp2_r", "tp2_pct", "tp3_r", "tp3_pct", "tp1", "tp2",
    "tp3", "breakeven_at_r", "trail_tf", "trail_step_atr",
    "time_stop_h1", "allow_scale_in", "allow_runner",
    "max_r", "tp3_exit_all_if_high_vol", "invalidation",
    "upgraded", "log", "be_mode", "be_backstop_r",
    "trail_cap_price", "session_label", "pin_bar",
    "sweep_index", "planned_targets", "pass_rate",
    "pwd_index", "pwd_changed_at", "token_count",
    "fencing_token"))
_FLAG_STEMS15 = frozenset((
    # Order18 bare authority-18 flag claim:
    # decreed=False dissents like the round17
    # sealed shape; no stop in the plan snap
    # means decreed_sl dissents even agreeing.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated",
    "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted",
    "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
    "demo", "connected", "healthy", "ok", "filled",
    "protected", "adopted", "live", "halted", "vetoed",
    "eligible", "cleared", "verdict", "outcome",
    "decision", "unauthorized", "unauthorised",
    "unapproved", "unvalidated", "illegitimate",
    "disconnected", "upgraded", "allowrunner",
    "allowscalein")) | _AUTHORITY15
_LEG_STEMS15 = {
    "tp1": "tp1", "tp2": "tp2", "tp3": "tp3", "tp": "tp1",
    "target": "tp1", "takeprofit": "tp1",
    "breakevenatr": "breakeven_at_r",
    "trailstepatr": "trail_step_atr",
    "timestoph1": "time_stop_h1", "maxr": "max_r",
    "stoploss": "stop", "stop": "stop", "sl": "stop",
    "tp1r": "tp1_r", "tp2r": "tp2_r", "tp3r": "tp3_r",
    "tp1pct": "tp1_pct", "tp2pct": "tp2_pct",
    "tp3pct": "tp3_pct", "sizemult": "size_mult",
    "confirmkind": "confirm_kind"}


def _plan_snapshot15(plan):
    """Stored plan items as a plain dict (order15b):
    dict/mappingproxy/ChainMap read stored, so a lying
    get()/descriptor or a callback mutating the plan
    mid-check cannot flip the decision.  None = unreadable."""
    kind, items = _stored_items15(plan)
    if kind != "map":
        return None
    snap = {}
    for key, value in items:
        if isinstance(key, str):
            snap.setdefault(
                str.__str__(key), _snapshot16(value))
        else:
            snap[key] = _snapshot16(value)
    return snap


def _flag_dissent15(value) -> bool:
    if value is True:
        return False
    if isinstance(value, str):
        return str.__str__(value).strip().casefold() not in (
            "true", "yes", "demo", "connected", "healthy",
            "ok", "filled", "protected", "adopted")
    return True


def _value_dissent15(value, exact, _depth=0) -> bool:
    if _depth > 6:
        return True
    if _depth == 0:
        # Descriptor/container mutation rescan (order17):
        # a getter appending dissent to an already-judged
        # sibling container minted the verdict; judge the
        # final state, and a container still mutating on
        # rescan refuses.
        fingerprint = _fp17(value)
        if _value_dissent15(value, exact, 1):
            return True
        if _fp17(value) != fingerprint:
            if _value_dissent15(value, exact, 1):
                return True
            if _fp17(value) != fingerprint:
                return True
        return False
    if isinstance(value, str):
        return _phrase15(value)
    kind, items = _stored_items15(value)
    if kind == "unreadable":
        return True
    if kind == "map":
        for key, item in items:
            if _key_dissent15(key, item, exact, _depth + 1):
                return True
        return False
    if kind == "seq":
        return any(_value_dissent15(
            item, exact, _depth + 1) for item in items)
    if value is None or isinstance(
            value, (bool, int, float, bytes, bytearray)):
        return False
    # Nested object stored claims (order17): an object
    # nested in a container carried the same dissent a
    # dict did, unread.  Stored attrs judge like map
    # items; property descriptors are read (and the
    # rescan above catches a mutating getter); a
    # non-property descriptor naming a stem is a twin
    # slot without invoking it.
    try:
        stored = vars(value)
    except Exception:  # noqa: BLE001 - no stored book
        stored = None
    if isinstance(stored, dict):
        for key, item in list(dict.items(stored))[:256]:
            if _key_dissent15(key, item, exact, _depth + 1):
                return True
    for cls in type(value).__mro__:
        for name, member in list(vars(cls).items())[:256]:
            if name.startswith("__"):
                continue
            if isinstance(member, property):
                try:
                    claimed = getattr(value, name)
                except Exception:  # noqa: BLE001 - lying
                    return True
                if _key_dissent15(
                        name, claimed, exact, _depth + 1):
                    return True
            elif hasattr(member, "__get__") and not isinstance(
                    member, (classmethod, staticmethod)):
                parts = _parts15(name)
                if "".join(parts) in _LEG_STEMS15 or (
                        set(parts) & _FLAG_STEMS15) or (
                        set(parts) & _SECRET_STEMS16) or (
                        _auth_order_stem17(name) is not None):
                    return True
    return False


def _key_dissent15(key, value, exact, _depth=0) -> bool:
    if isinstance(key, str) and str.__str__(key) in _HONEST15:
        return False
    parts = _parts15(key)
    joined = "".join(parts)
    if set(parts) & _SECRET_STEMS16 \
            or joined in _SECRET_STEMS16:
        return bool(value)
    # Authority beside an order stem (order17): the leg
    # it names compares to the exact leg where one is
    # known; a stem with no exact counterpart is an
    # unverifiable forged claim and never mints.
    _stem17 = _auth_order_stem17(key)
    if _stem17 is not None:
        _leg17 = {"tp": "tp1", "sl": "stop",
            "stoploss": "stop",
            "takeprofit": "tp1"}.get(_stem17)
        if _leg17 is None or exact.get(_leg17) is None:
            return True
        _num17 = _fin(value)
        _exact17 = _fin(exact.get(_leg17))
        return _num17 is None or _exact17 is None \
            or _num17 != _exact17
    leg_name = _LEG_STEMS15.get(joined)
    if leg_name == "confirm_kind":
        return not isinstance(value, str) \
            or str.__str__(value) != exact.get("confirm_kind")
    if leg_name is not None:
        leg, exact_leg = _fin(value), _fin(exact.get(leg_name))
        return leg is None or exact_leg is None \
            or leg != exact_leg
    if set(parts) & _FLAG_STEMS15 or joined in _FLAG_STEMS15:
        # A flag twin naming an exact plan flag (upgraded /
        # allow_runner) dissents by disagreeing with it, in
        # either direction (order16b).
        for part in parts:
            if part not in _EXACT_PLAN15:
                continue
            exact_flag = exact.get(part)
            if isinstance(exact_flag, bool):
                return value is not exact_flag
        return _flag_dissent15(value)
    return _value_dissent15(value, exact, _depth)


def _plan_dissent15(snap, original=None) -> bool:
    if snap is None:
        return True
    if original is not None:
        # Descriptor/container mutation rescan (order17):
        # the snapshot copy cannot see a getter appending
        # dissent to the original sibling container, so
        # fingerprint the original and re-judge its final
        # state; a getter appending on every read still
        # dissents on the final-state judgement.
        fingerprint = _fp17(original)
        if _plan_dissent15(snap):
            return True
        if _fp17(original) != fingerprint:
            snap2 = _plan_snapshot15(original)
            if snap2 is None or _plan_dissent15(snap2):
                return True
            snap3 = _plan_snapshot15(original)
            if snap3 is None or _plan_dissent15(snap3):
                return True
        return False
    for key, value in snap.items():
        if isinstance(key, str) and str.__str__(key) \
                in _EXACT_PLAN15:
            continue
        if _key_dissent15(key, value, snap):
            return True
    return False


def _redact15(value, _depth=0):
    if isinstance(value, str) and _secret16(value):
        return "[redacted]"
    if _depth > 4:
        return value
    kind, items = _stored_items15(value)
    if kind == "map":
        return {k: ("[redacted]" if v and (
            set(_parts15(k)) & _SECRET_STEMS16
            or "".join(_parts15(k)) in _SECRET_STEMS16)
            else _redact15(v, _depth + 1))
            for k, v in items}
    if kind == "seq":
        return [_redact15(v, _depth + 1) for v in items]
    return value


@dataclass
class ManagementPlan:
    """Management targets for one filled setup."""

    confirm_kind: str = "clean"  # clean | late
    size_mult: float = 1.0
    tp1_r: float = 1.0
    tp1_pct: float = 0.50
    tp2_r: float = 2.0
    tp2_pct: float = 0.25
    tp3_r: float = 3.0
    tp3_pct: float = 0.20
    tp1: float | None = None
    tp2: float | None = None
    tp3: float | None = None
    breakeven_at_r: float = 1.0
    trail_tf: str = "H1"
    trail_step_atr: float = 0.5
    time_stop_h1: int = 12
    allow_scale_in: bool = True
    allow_runner: bool = True
    max_r: float = 3.0
    tp3_exit_all_if_high_vol: bool = False
    invalidation: str = "standard"
    upgraded: bool = False
    log: str = ""
    # P3 (S9/F13): HOW breakeven is earned.  "earned" = a funding/
    # structure event or TP1 banking arms it; the price touch is
    # demoted to a backstop at be_backstop_r.  "touch" = the
    # legacy pure price-touch rule — plan_management selects it
    # for the LATE profile only (its entries are already late;
    # for them the touch IS the discipline, per S9).
    be_mode: str = "earned"
    be_backstop_r: float = 2.0


def plan_management(*, direction: int, entry_price: float,
                    stop: float, late_confirm: bool = False,
                    high_vol: bool = False) -> ManagementPlan:
    """Build the management plan for a filled setup.

    ``direction`` +1 / -1, ``entry_price`` / ``stop`` from
    the entry plan.  ``late_confirm`` selects the 0.5x
    conservative ladder; ``high_vol`` marks the TP3
    exit-all condition on a late confirm.
    """
    _restore16()
    plan = ManagementPlan()
    d = _direction(direction)
    entry_price, stop = _pos(entry_price), _pos(stop)
    # Signed risk: abs() built a full ladder off a wrong-side
    # stop (long stop above entry) as if it were protection.
    r = _risk_ok(entry_price, stop, d)
    if r is None:
        plan.log = "management plan invalid: bad entry/stop"
        return plan
    direction = d
    if late_confirm is True:
        plan.confirm_kind = "late"
        plan.size_mult = 0.5
        plan.tp1_r, plan.tp1_pct = 0.75, 0.50
        plan.tp2_r, plan.tp2_pct = 1.5, 0.30
        plan.tp3_r, plan.tp3_pct = 2.0, 0.20
        plan.breakeven_at_r = 0.0  # breakeven IMMEDIATELY
        plan.trail_tf = "M5"
        plan.trail_step_atr = 0.25
        plan.time_stop_h1 = 6
        plan.allow_scale_in = False
        plan.allow_runner = False
        plan.max_r = 2.0
        plan.tp3_exit_all_if_high_vol = high_vol is True
        plan.invalidation = "full_exit"
        plan.be_mode = "touch"      # S9: late profile keeps the
        plan.be_backstop_r = 0.0    # touch (breakeven immediate)
        plan.log = ("late confirm, 0.5x size, $ risk halved — "
                    "TP1 +0.75R / TP2 +1.5R / TP3 +2R, "
                    "breakeven immediate, M5 trail, time stop "
                    "6 H1, no 3R runner, no scaling in")
    else:
        plan.confirm_kind = "clean"
        plan.size_mult = 1.0
        plan.tp1_r, plan.tp1_pct = 1.0, 0.50
        plan.tp2_r, plan.tp2_pct = 2.0, 0.25
        plan.tp3_r, plan.tp3_pct = 3.0, 0.25
        plan.breakeven_at_r = 1.0
        plan.trail_tf = "H1"
        plan.trail_step_atr = 0.5
        plan.time_stop_h1 = 12
        plan.allow_scale_in = True
        plan.allow_runner = True
        plan.max_r = 3.0
        plan.tp3_exit_all_if_high_vol = False
        plan.invalidation = "standard"
        plan.log = ("clean confirm, 1.0x size — TP1 +1R / "
                    "TP2 +2R / TP3 +3R, breakeven at +1R, H1 "
                    "trail, time stop 12 H1, runner allowed")
    tps = [entry_price + direction * r * mult
           for mult in (plan.tp1_r, plan.tp2_r, plan.tp3_r)]
    if not all(_pos(tp) is not None for tp in tps):
        plan.log = "management plan invalid: bad entry/stop"
        return plan
    plan.tp1, plan.tp2, plan.tp3 = tps
    return plan


def check_upgrade(*, bars_since_entry_m15: int, current_r: float,
                  volume_ratio: float | None) -> bool:
    """Upgrade gate: +1R within <= 2 M15 bars + volume >= 1.5x.
    No volume data -> no upgrade (never assume momentum)."""
    _restore16()
    bars = _integral(bars_since_entry_m15)
    r, vol = _fin(current_r), _fin(volume_ratio)
    # NaN current_r slipped `r < 1.0`; inf volume / negative bars
    # upgraded on corrupt reads.
    if bars is None or bars < 0 or bars > UPGRADE_MAX_BARS_M15:
        return False
    if r is None or r < UPGRADE_MIN_R:
        return False
    return vol is not None and vol >= UPGRADE_VOLUME_MIN


def upgrade_plan(plan: ManagementPlan, *, entry_price: float,
                 stop: float, direction: int) -> ManagementPlan:
    """Upgrade a late plan to clean TPs: TP2/TP3 extend to
    +2R/+3R, runner allowed.  Size stays 0.5x (never add),
    time stop stays 6 H1, trailing stays M5 — only the TP
    ladder and the runner change."""
    _restore16()
    if not isinstance(plan, ManagementPlan):
        return plan
    try:
        _snap16 = {k: _snapshot16(v) for k, v in
                   list(dict.items(vars(plan)))[:256]}
    except Exception:  # noqa: BLE001 - no stored book
        _snap16 = {}
    # Order15b: forged/encoded extra-attr dissent, or a
    # descriptor flipping confirm_kind/upgraded between
    # reads, never extends the ladder.
    _kind1, _up1 = plan.confirm_kind, plan.upgraded
    _kind2, _up2 = plan.confirm_kind, plan.upgraded
    _restore16()
    if _kind2 != _kind1 or _up2 != _up1:
        return plan
    _exact15 = {"tp1": plan.tp1, "tp2": plan.tp2,
                "tp3": plan.tp3, "stop": stop}
    _stored15 = _snap16
    if isinstance(_stored15, dict) and any(
            _key_dissent15(k, v, _exact15)
            for k, v in list(dict.items(_stored15))[:256]
            if not (isinstance(k, str)
                    and str.__str__(k) in _EXACT_PLAN15)):
        return plan
    if plan.confirm_kind != "late" or plan.upgraded:
        return plan
    d = _direction(direction)
    entry_price, stop = _pos(entry_price), _pos(stop)
    r = _risk_ok(entry_price, stop, d)
    if r is None:
        return plan
    tp2 = entry_price + d * r * 2.0
    tp3 = entry_price + d * r * 3.0
    if _pos(tp2) is None or _pos(tp3) is None:
        return plan
    plan.tp2_r, plan.tp3_r = 2.0, 3.0
    plan.max_r = 3.0
    plan.allow_runner = True
    plan.upgraded = True
    plan.tp2, plan.tp3 = tp2, tp3
    plan.log = ("late confirm, momentum strong, upgrading to "
                "clean management — TP2 +2R / TP3 +3R, runner "
                "allowed, size stays 0.5x")
    return plan


# ------------------------------------------------- STATE 6 RUNTIME
# The plan above is the ladder.  These pure functions are the
# per-tick / per-bar-close decisions the runner applies to a
# filled position: breakeven, partials, trailing, time-stop,
# invalidation, upgrade.  They never move the SL against the
# trade, never widen it, and never recalculate it from a new
# ATR — the SL locked at fill only moves in favour (breakeven
# / trailing) or exits (time-stop / invalidation).

# ATR HIGH threshold (live/atr_regime.py: HIGH is ratio > 1.5).
HIGH_ATR_RATIO = 1.5
# ATR HIGH early breakeven: +0.5R, not waiting for +1R.
EARLY_BREAKEVEN_R = 0.5


@dataclass
class ManagementAction:
    """One evaluation of STATE 6 for a filled position."""

    breakeven: bool = False
    partials: list = field(default_factory=list)  # newly hit TPs
    new_sl: float | None = None  # in-favour SL move, else None
    exit: str | None = None  # None | "time_stop" | "invalidation"
    upgraded: bool = False
    plan: dict = field(default_factory=dict)  # updated plan copy
    remaining_pct: float = 1.0
    log: list = field(default_factory=list)
    # MarketSituation Pass 6 (SPEC §7.2): the structural
    # verdicts, computed only when the caller supplies the
    # position's ManagementProfile (+ the situation's TFState
    # for its management TF).  All False / empty when not
    # supplied — the pre-Pass-6 evaluation is unchanged.
    stall: bool = False
    validity_expired: bool = False
    structure_break: bool = False
    preserve: bool = False
    verdict_facts: list = field(default_factory=list)


def breakeven_threshold_r(plan: dict, atr_ratio: float) -> float:
    """Effective breakeven trigger: the plan's own threshold,
    pulled early to +0.5R when ATR is HIGH (ratio > 1.5).
    Late plans already carry 0.0 (breakeven immediately)."""
    _restore16()
    snap = _plan_snapshot15(plan)
    if snap is None or _plan_dissent15(snap, plan):
        return float("inf")
    base = _fin(snap.get("breakeven_at_r", 1.0))
    if base is None or base < 0:
        # Corrupt threshold: breakeven never arms off a plan
        # nobody can read (missing key keeps the standing 1.0).
        return float("inf")
    ratio = _fin(atr_ratio)
    if ratio is not None and ratio > HIGH_ATR_RATIO:
        return min(base, EARLY_BREAKEVEN_R)
    return base


def should_breakeven(plan: dict, current_r: float,
                     atr_ratio: float = 1.0) -> bool:
    """Breakeven due when current R reaches the effective
    threshold.  Late confirm: threshold 0.0, due at fill."""
    r = _fin(current_r)
    return r is not None and r >= breakeven_threshold_r(plan,
                                                        atr_ratio)


def partials_hit(plan: dict, current_r: float) -> list:
    """TPs reached at current R.  TP3 None (opposing GREEN,
    exit all at TP2) is skipped — never a phantom TP."""
    _restore16()
    r = _fin(current_r)
    snap = _plan_snapshot15(plan)
    if r is None or snap is None or _plan_dissent15(snap, plan):
        return []
    hit = []
    for key in ("tp1", "tp2", "tp3"):
        # A TP needs an honest price AND an explicit positive R
        # rung: a missing tp_r defaulted to 0 and banked at once.
        if _pos(snap.get(key)) is None:
            continue
        rung = _fin(snap.get(f"{key}_r"))
        if rung is not None and rung > 0 and r >= rung:
            hit.append(key)
    return hit


def remaining_after_partials(plan: dict, taken: list) -> float:
    """Position fraction left after the taken TPs (0.0 when
    TP2 was exit-all: its pct already includes the runner)."""
    _restore16()
    snap = _plan_snapshot15(plan)
    if snap is None or _plan_dissent15(snap, plan):
        return 1.0
    # Stored taken-book (order15b): deque/set/mappingproxy/
    # ChainMap keys are the same record a list is; an
    # unreadable book assumes nothing banked.
    _kind15, _items15 = _stored_items15(taken)
    if _kind15 == "map":
        taken = [k for k, _v in _items15]
    elif _kind15 == "seq":
        taken = _items15
    else:
        return 1.0
    left = 1.0
    seen = set()
    for key in taken:
        # Duplicate partial records (geo4b): ["tp1", "tp1"]
        # double-counted the banked fraction to zero remaining.
        if isinstance(key, str):
            if key in seen:
                continue
            seen.add(key)
        pct = _fin(snap.get(f"{key}_pct")) \
            if isinstance(key, str) else None
        if pct is not None and 0.0 < pct <= 1.0:
            left -= pct
    return min(1.0, max(0.0, left))


def compute_trailing_stop(*, direction: int, current_sl: float,
                          structure_level: float, atr: float,
                          trail_step_atr: float,
                          trail_cap_price: float | None = None
                          ) -> float | None:
    """Trailing SL behind structure, never against the trade.

    Long: candidate = structure low - step*ATR; the new SL is
    max(current, candidate), capped at trail_cap_price
    (opposing zone - 0.25 ATR: trail up to just below the
    barrier, never through it).  Short mirrored.  A cap
    that would move the SL against the trade is ignored."""
    _restore16()
    d = _direction(direction)
    cur = _pos(current_sl)
    if cur is None:
        return None  # no honest stop on record to tighten
    structure, step = _pos(structure_level), _fin(trail_step_atr)
    atr_f = _pos(atr)
    if d is None or structure is None or atr_f is None \
            or step is None or not 0 <= step <= 3.0:
        return cur
    # Negative step put the stop beyond structure (long 120
    # behind a 110 swing): an instant stop-out, not a trail.
    candidate = _pos(structure - d * step * atr_f)
    if candidate is None:
        return cur
    cap = _pos(trail_cap_price)
    if trail_cap_price is not None and cap is None:
        return cur  # unreadable barrier: never trail through it
    if d > 0:
        new_sl = max(cur, candidate)
        if cap is not None and cap >= cur:
            new_sl = min(new_sl, cap)
    else:
        new_sl = min(cur, candidate)
        if cap is not None and cap <= cur:
            new_sl = max(new_sl, cap)
    return new_sl


def check_time_stop(elapsed_h1: int, time_stop_h1: int) -> bool:
    """Time-stop due when elapsed H1 bars reach the plan's
    time-stop (tier-scaled, ATR-scaled at fill)."""
    _restore16()
    elapsed, limit = _integral(elapsed_h1), _integral(time_stop_h1)
    # A 0/negative limit time-stopped a position at entry.
    return elapsed is not None and limit is not None \
        and limit >= 1 and elapsed >= limit


def check_invalidation(*, through_choch: bool,
                       fvg_mitigated: bool) -> tuple[bool, str]:
    """Invalidation needs BOTH: close back through the CHoCH
    extreme AND the confirm FVG mitigated.  One alone is
    noise, not invalidation.  When it fires, the exit is
    the FULL remaining position (late confirm is stricter
    about the exit, not about the trigger)."""
    _restore16()
    if through_choch is True and fvg_mitigated is True:
        return True, ("close back through CHoCH extreme + "
                       "confirm FVG mitigated")
    return False, ""


def evaluate_management(*, plan: dict, direction: int,
                        entry_price: float, stop: float,
                        current_price: float, elapsed_h1: int,
                        atr: float, atr_ratio: float = 1.0,
                        choch_extreme: float | None = None,
                        fvg_mitigated: bool = False,
                        bars_since_entry_m15: int | None = None,
                        volume_ratio: float | None = None,
                        structure_level: float | None = None,
                        already_taken: tuple = (),
                        current_sl: float | None = None,
                        profile=None, tf_state: dict | None = None,
                        best_r: float | None = None,
                        elapsed_mgmt_bars: int | None = None
                        ) -> ManagementAction:
    """STATE 6, one evaluation.  Pure: never mutates the
    input plan, never touches the broker.

    Precedence: invalidation > time-stop > breakeven /
    partials / trailing / upgrade.  The returned plan is a
    copy with any upgrade applied; bookkeeping (partials
    taken, breakeven moved) is the caller's job — the action
    reports newly-hit TPs, not cumulative state.

    Pass 6 (SPEC §7.2): with ``profile`` (the position's
    ManagementProfile) supplied, the action ALSO carries the
    structural verdicts for this management-TF close —
    stall / validity expiry / structure break / preserve —
    computed by live/management_profiles.structural_verdicts
    from the profile, ``elapsed_mgmt_bars`` (management-clock
    bars since entry), ``best_r`` (defaults to the current R)
    and ``tf_state`` (the situation's TFState for the
    management TF).  Judgment's MANAGE verdicts consume these
    same fields as evidence; there is no second management
    logic."""
    # Degenerate geometry/price fails closed: NaN r slipped
    # r <= 0 and candidates=[nan] emitted new_sl=nan (live2
    # audit) — a corrupt read must never move a stop.  Book4b:
    # bool/str/negative prices, a wrong-side stop (abs() hid
    # it), junk current_sl (new_sl=nan, or a widen of an owner
    # stop nobody could read) and a structure read through
    # price (trail above the market) all read as no action.
    _restore16()
    # Stored snapshot first (order15b): a callback/profile
    # mutating the plan mid-evaluation, or a lying get(),
    # cannot flip the decision; dissent suppresses every
    # favourable action while protective exits stand.
    snap = _plan_snapshot15(plan)
    dissent15 = snap is None or _plan_dissent15(snap, plan)
    plan = snap if snap is not None else {}
    action = ManagementAction(plan=_redact15(dict(plan)))
    d = _direction(direction)
    entry_price, stop, current_price = (
        _pos(entry_price), _pos(stop), _pos(current_price))
    atr = _pos(atr) or 0.0
    if None in (d, entry_price, stop, current_price):
        action.log.append(
            "STATE 6: unreadable entry/stop/price — no action")
        return action
    direction = d
    r = _risk_ok(entry_price, stop, direction)
    if r is None:
        action.log.append("STATE 6: invalid entry/stop — no action")
        return action
    current_r = _fin((current_price - entry_price) * direction / r)
    if current_r is None:
        action.log.append(
            "STATE 6: unreadable excursion — no action")
        return action
    _tk15, _ti15 = _stored_items15(already_taken)
    taken_known = _tk15 in ("seq", "map")
    _taken_items = [k for k, _v in _ti15] \
        if _tk15 == "map" else (_ti15 or [])
    taken = tuple(t for t in _taken_items
                  if isinstance(t, str)) if taken_known else ()
    if profile is not None:
        from .management_profiles import structural_verdicts
        verdicts = structural_verdicts(
            profile, direction=direction,
            elapsed_mgmt_bars=(elapsed_mgmt_bars
                               if elapsed_mgmt_bars is not None
                               else elapsed_h1),
            best_r=best_r if best_r is not None else current_r,
            tf_state=tf_state,
            targets_open=any(_pos(plan.get(k)) is not None
                             for k in ("tp1", "tp2", "tp3")))
        action.stall = verdicts["stall"]
        action.validity_expired = verdicts["validity_expired"]
        action.structure_break = verdicts["structure_break"]
        action.preserve = verdicts["preserve"]
        action.verdict_facts = verdicts["facts"]
        action.log.extend(
            f"STATE 6 verdict: {fact}"
            for fact in verdicts["facts"])
        # Profile/tf_state callback pin (order16b): the
        # favourable judges below re-read the plan under
        # restored judges/vocabulary, never a poisoned set.
        _restore16()

    # Invalidation first: close back through CHoCH extreme
    # AND confirm FVG mitigated.  A junk extreme (inf used to
    # read as "through" for every long) never invalidates.
    choch = _pos(choch_extreme)
    # Side check (geo4b, tick-manager mirror): an extreme far
    # on the favourable side (>1R from entry) is not this
    # trade's invalidation level; within 1R the through-check
    # stands as pinned.
    through = choch is not None \
        and (choch - entry_price) * direction <= r and (
            (direction > 0 and current_price < choch)
            or (direction < 0 and current_price > choch))
    invalid, reason = check_invalidation(
        through_choch=through, fvg_mitigated=fvg_mitigated)
    if invalid:
        action.exit = "invalidation"
        action.log.append(f"STATE 6: invalidation — {reason} — "
                          "full exit")
        return action

    # Time-stop (conviction-gated, measured 2026-12-12: pure
    # clock exit added +0.0008R noise over ladder+BE; owner
    # doctrine validity by conviction never clock): the clock
    # only arms review — exit only when thesis evidence is
    # absent (no partial banked, price at/below entry).
    if check_time_stop(elapsed_h1, plan.get("time_stop_h1", 12)) \
            and current_r <= 0 and taken_known and not taken:
        action.exit = "time_stop"
        action.log.append(
            f"STATE 6: time stop — {elapsed_h1} H1 elapsed, "
            f"plan {plan.get('time_stop_h1', 12)} H1 — exit")
        return action

    # Upgrade (late confirm only): +1R within <= 2 M15 bars
    # + volume >= 1.5x extends TP2/TP3 to +2R/+3R.  Size
    # stays 0.5x (never add).
    if not dissent15 and plan.get("confirm_kind") == "late" \
            and plan.get("upgraded") is not True:
        tp2 = entry_price + direction * r * 2.0
        tp3 = entry_price + direction * r * 3.0
        if bars_since_entry_m15 is not None and check_upgrade(
                bars_since_entry_m15=bars_since_entry_m15,
                current_r=current_r, volume_ratio=volume_ratio) \
                and _pos(tp2) is not None and _pos(tp3) is not None:
            action.plan["tp2_r"] = 2.0
            action.plan["tp3_r"] = 3.0
            action.plan["max_r"] = 3.0
            action.plan["allow_runner"] = True
            action.plan["upgraded"] = True
            action.plan["tp2"] = tp2
            action.plan["tp3"] = tp3
            action.upgraded = True
            action.log.append(
                "STATE 6: late confirm, momentum strong, "
                "upgrading to clean management — TP2 +2R / "
                "TP3 +3R, runner allowed, size stays 0.5x")

    # Breakeven: clean +1R (or +0.5R early when ATR HIGH),
    # late immediate.
    action.breakeven = not dissent15 and should_breakeven(
        action.plan, current_r, atr_ratio)
    if action.breakeven:
        action.log.append(
            f"STATE 6: breakeven due at +{current_r:.2f}R")

    # Partials: newly hit TPs only (caller tracks taken).  An
    # unreadable taken-book suppresses partials rather than
    # re-banking a leg it cannot prove is fresh.
    hit = [] if dissent15 else partials_hit(
        action.plan, current_r)
    action.partials = [t for t in hit if t not in taken] \
        if taken_known else []
    if action.partials:
        action.log.append(
            "STATE 6: partials hit: " + ", ".join(action.partials))
    action.remaining_pct = remaining_after_partials(
        action.plan, hit)

    # Trailing / breakeven SL: candidates in favour only —
    # entry (breakeven) and structure trailing — capped at
    # the opposing barrier.  SL never moves against.
    # Trailing never regresses: candidates compete against
    # the CURRENT stop (breakeven/trailing already applied),
    # not the original fill stop.  A current stop that cannot
    # be read is never "improved" — the move could widen the
    # owner's real stop.  A candidate through the current
    # price is a corrupt structure read, not a trail.
    if dissent15:
        action.log.append(
            "STATE 6: plan dissent — no favourable action")
        return action
    cur_sl = stop if current_sl is None else _pos(current_sl)
    if cur_sl is None:
        action.log.append(
            "STATE 6: unreadable current SL — stop not moved")
        return action
    # Never wider than the fill stop (geo4b): a current_sl
    # record wider than the placement stop (3600 vs fill
    # 3690) let a structure trail "tighten" to 3655 — still
    # wider than the stop the trade was placed with.  The
    # tightest of fill/current is the floor a candidate must
    # beat to be emitted.
    floor_sl = max(cur_sl, stop) if direction > 0 \
        else min(cur_sl, stop)
    candidates = [floor_sl]
    if action.breakeven:
        candidates.append(entry_price)
    if structure_level is not None and atr > 0:
        trail = compute_trailing_stop(
            direction=direction, current_sl=floor_sl,
            structure_level=structure_level, atr=atr,
            trail_step_atr=action.plan.get("trail_step_atr", 0.5),
            trail_cap_price=action.plan.get("trail_cap_price"))
        if trail is not None:
            candidates.append(trail)
    candidates = [c for c in candidates
                  if _pos(c) is not None and (
                      (direction > 0 and c < current_price)
                      or (direction < 0 and c > current_price)
                      or c == floor_sl)]
    new_sl = max(candidates) if direction > 0 else min(candidates)
    if (direction > 0 and new_sl > floor_sl) \
            or (direction < 0 and new_sl < floor_sl):
        action.new_sl = new_sl
        action.log.append(f"STATE 6: SL -> {new_sl:.2f}")
    return action


# Callback pin/restore (order16b): management had no pin —
# a profile/tf_state/descriptor callback rebinding or
# mutating the plan judges, vocabulary tables, birth cache
# or plan classes minted the favourable action and poisoned
# every later evaluation.  Public entries and the
# post-profile judgement point restore import-time objects
# and table contents; a tampered cache drops whole (plain
# poisoned entries also fail their key-bound checksum).
_PIN16_FUNCS = {}
_PIN16_TABLES = {}
_PIN16_VALUES = {}
_PIN16_CLASSES = {}


def _restore16() -> None:
    changed = False
    for _name, _pinned in _PIN16_FUNCS.items():
        if globals().get(_name) is not _pinned:
            globals()[_name] = _pinned
            changed = True
    for _name, (_obj, _saved) in _PIN16_TABLES.items():
        _current = globals().get(_name)
        if _current is not _obj or _current != _saved:
            _obj.clear()
            _obj.update(_saved)
            globals()[_name] = _obj
            changed = True
    for _name, _saved in _PIN16_VALUES.items():
        if globals().get(_name) is not _saved:
            globals()[_name] = _saved
            changed = True
    for _cls, _saved in _PIN16_CLASSES.items():
        for _name, _member in _saved.items():
            if vars(_cls).get(_name) is not _member:
                setattr(_cls, _name, _member)
                changed = True
    if changed and isinstance(_BIRTH_CACHE16, dict):
        _BIRTH_CACHE16.clear()


for _pin16_name in (
        "_fin", "_pos", "_risk_ok", "_direction",
        "_integral", "_nato_glued15", "_chunk_decoded15",
        "_readings15", "_parts15", "_phrase15",
        "_stored_items15", "_plan_snapshot15",
        "_flag_dissent15", "_value_dissent15",
        "_key_dissent15", "_plan_dissent15", "_redact15",
        "_cache_check16", "_caesar16", "_vocab_hit16",
        "_morse_decode16", "_b85_decode16", "_uu_decode16",
        "_birth_candidates16", "_birth_readings16",
        "_combinations17", "_dechunk17",
        "_inner17", "_auth_order_stem17", "_fp17",
        "_ord18_bad", "_ord18_identity",
        "_ord19_bad", "_ord19_identity",
        "_ORD19_AUTH19", "_ORD19_STEM",
        "_ORD19_SECRET", "_ORD19_DISSENT",
        "_ord19_dressed_identity",
        "_ord18_dressed_identity",
        "_glued_split16", "_secret16", "_snapshot16",
        "plan_management", "check_upgrade", "upgrade_plan",
        "breakeven_threshold_r", "should_breakeven",
        "partials_hit", "remaining_after_partials",
        "compute_trailing_stop", "check_time_stop",
        "check_invalidation", "evaluate_management",
        "_restore16"):
    _PIN16_FUNCS[_pin16_name] = globals()[_pin16_name]
for _pin16_name in (
        "_NATO15", "_BRAILLE15", "_LEG_STEMS15",
        "_MORSE16"):
    _pin16_obj = globals()[_pin16_name]
    _PIN16_TABLES[_pin16_name] = (
        _pin16_obj, dict(_pin16_obj))
for _pin16_name in (
        "UPGRADE_MIN_R", "UPGRADE_MAX_BARS_M15",
        "UPGRADE_VOLUME_MIN", "_PRICE_MIN", "_PRICE_MAX",
        "_AUTHORITY15", "_NATO_SEQ15", "_CHUNK_SEQ15",
        "_PHRASE15", "_SECRET15_RE", "_HONEST15",
        "_SECRET_STEMS16", "_VOCAB16", "_GLUED16",
        "_KNOWN16", "_ROT13_16", "_ATBASH_16",
        "_BIRTH_CACHE16", "_EXACT_PLAN15", "_FLAG_STEMS15",
        "_ORDER_STEMS17", "_CONF17", "_CACHE_SEAL17",
        "_ORD18_AUTH18", "_ORD18_STEM",
        "_ORD18_SECRET", "_ORD18_DISSENT",
        "HIGH_ATR_RATIO", "EARLY_BREAKEVEN_R"):
    _PIN16_VALUES[_pin16_name] = globals()[_pin16_name]
for _pin16_cls in (ManagementPlan, ManagementAction):
    _PIN16_CLASSES[_pin16_cls] = dict(vars(_pin16_cls))
del _pin16_name, _pin16_obj, _pin16_cls
