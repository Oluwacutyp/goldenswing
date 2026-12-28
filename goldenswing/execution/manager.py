"""Position exit management — the Phase-2 exit machinery as a live
stepper, shared by the paper simulator and the MT5 live manager.

The semantics are exactly ``backtest.harness.simulate_signal_v2``:

- the stop sits ``stop_buffer_atr`` x ATR beyond the raw structural
  invalidation (R is measured on that buffered stop);
- ``partial_frac`` of the position banks at the first liquidity pool
  at least ``partial_min_r`` away;
- once the best excursion reaches ``trail_trigger_r``, the remainder
  trails ``trail_dist_r`` behind the best excursion — levels are set
  from COMPLETED bars only, so a trail set by bar k is first active
  on bar k+1 (causal, identical to the backtest);
- the ``horizon``-bar time stop closes what is left;
- per bar, stops are checked BEFORE the partial (the backtest's
  conservative ordering), and the stop wins ties.

The stepper only DECIDES.  It emits :class:`ExitEvent`s carrying the
triggering level; pricing a fill (spread, gaps) is the executor's
business, and on MT5 the broker's own stop order is the last line of
defence between steps.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import html
import math
import numbers
import re
import unicodedata
import urllib.parse
from collections import ChainMap, deque
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

from ..backtest.harness import ExitConfig
from .executor import OrderRequest


def _fin(value) -> float | None:
    """Finite float or None, judged on the STORED value (exec7c).

    Bool/str/bytes/None/NaN/inf are absent, never coerced into
    geometry.  A float/int subclass with a lying ``__float__``
    claimed a tame volume/price/ATR while storing another —
    float(value) read the claim and every downstream book
    (margin, partial, equity) judged fiction.  Base-class
    conversion reads the stored double/int; a custom
    ``numbers.Real`` registration has no stored value and is
    refused, as are Decimal and hostile ``__float__`` objects
    (the hook is never invoked)."""
    # perf21c exact-type fast path: the tick path's own shapes
    # (35 _fin reads per on_tick).
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if type(value) is Decimal:
        # Exact Decimal is a producer number shape (exec9c,
        # the tick-tier precedent); a Decimal subclass with a
        # lying __float__ stays refused below.
        return float(value) if value.is_finite() else None
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, Fraction):
            out = Fraction.__float__(value)
        else:
            out = None
            for base in type(value).__mro__[1:]:
                if base.__module__ == "numpy" \
                        and base.__name__ == "generic":
                    out = base.__dict__["__float__"](value)
                    break
            if out is None:
                return None
    except Exception:  # noqa: BLE001 - hostile conversion
        return None
    return out if math.isfinite(out) else None


def _pos_fin(value) -> float | None:
    out = _fin(value)
    return out if out is not None and out > 0 else None


def _integral(value) -> int | None:
    """Exact int or None, judged on the STORED value (exec7c:
    an int subclass storing 2 while claiming 1 via
    ``__float__``/``__index__`` read as direction +1 and rode
    into arithmetic as 2).  Bool/str/NaN/inf/non-integral
    floats are not integers here."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, numbers.Integral):
        # numpy integer: normalize through its stored value.
        out = _fin(value)
        return int(out) if out is not None else None
    out = _fin(value)
    if out is None or out != int(out):
        return None
    return int(out)


def _direction(value) -> int | None:
    """+1/-1 as a real int, else None (True == 1 stepped long).
    Exec6c: an int subclass with a lying ``__eq__`` (value 2,
    equal to everything) passed ``in (1, -1)`` and rode into
    arithmetic as 2 — exact int (or a normalized numpy int)."""
    iv = _integral(value)
    if iv is None or isinstance(value, float):
        return None
    return iv if iv in (1, -1) else None


def _cfg_num(obj, name: str, default: float,
             lo: float | None = None) -> float:
    """ExitConfig/TickConfig numeric field read at USE time: a
    config mutated to a string/NaN after construction reads as
    the standing default, never crashes the management path."""
    out = _fin(getattr(obj, name, None))
    if out is None or (lo is not None and out < lo):
        return default
    return out


def _clean_targets(raw) -> tuple[float, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    # Exec7c: stored elements only — a list subclass whose
    # __iter__ yields one clean target then raises crashed the
    # open path mid-book; the stored book is the truth.
    items = list(list.__iter__(raw)) if isinstance(raw, list) \
        else list(tuple.__iter__(raw))
    if len(items) > 64:
        # Target flood (exec11c): truncating at 64 hid the
        # nearest pool past the cap and banked on a farther
        # one; a writer target book is small — flood is junk.
        return ()
    # Exec6c: price envelope too — a 1e12 target rode into the
    # close classifier / profit-lock progress as a real pool.
    return tuple(t for t in (_pos_fin(x) for x in items)
                 if t is not None and 1e-4 <= t <= 1e7)


def _symbol_ok(value) -> bool:
    """A broker symbol spelling (exec9c): exact ASCII
    alphanumerics plus ``._-``, no padding — a homoglyph
    respelling ("ХАUUSD") booked a position under a symbol
    reconcile-by-symbol could never find."""
    if not isinstance(value, str):
        return False
    text = str.__str__(value)
    return 1 <= len(text) <= 32 and text == text.strip() \
        and any(c.isascii() and c.isalpha() for c in text) \
        and all(c.isascii() and (c.isalnum() or c in "._-")
                for c in text)


_BAR_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u0455": "s",
    # Exec13c confusables beyond the old map: Armenian oh,
    # small-cap w/r, Greek rho/tau/kappa/iota, dotless i,
    # Cyrillic pe/ghe, Komi de, palochka.
    "\u0585": "o", "\u1d21": "w", "\u0280": "r",
    "\u03c1": "p", "\u03c4": "t", "\u03ba": "k",
    "\u03b9": "i", "\u0131": "i", "\u043f": "n",
    "\u0433": "r", "\u0501": "d", "\u04c0": "l",
    "\u0578": "n", "\u0561": "a", "\u057d": "u",
    "\u0251": "a", "\u0261": "g", "\u1d0f": "o",
    "\u1d1b": "t", "\u1d0b": "k", "\u0274": "n",
    "\u1d18": "p", "\u1d04": "c", "\u1d07": "e",
}
_BAR_LEET = {"0": "o", "1": "i", "3": "e", "4": "a",
             "5": "s", "7": "t", "8": "b", "@": "a", "$": "s"}
# Enclosed-letter dress (exec14c): parenthesised / negative-
# circled / squared letters naming a bar field evaded the
# twin scan (no NFKD decomposition, or "(o)(p)(e)(n)").
_BAR_ENCLOSED14 = {}
for _cp14 in (*range(0x2460, 0x2500),
              *range(0x1F100, 0x1F200)):
    _m14 = re.search(
        r"LETTER ([A-Z])$",
        unicodedata.name(chr(_cp14), ""))
    if _m14:
        _BAR_ENCLOSED14[_cp14] = _m14.group(1).lower()
del _cp14, _m14


def _marker_decode14(text: str) -> str:
    """Entity/percent/QP marker dress (exec14c):
    ``&#111;pen`` / ``%6fpen`` / ``op=65n`` is the field it
    spells.  Marker-free text is untouched."""
    if "&#" in text or "&" in text and ";" in text:
        text = html.unescape(text)
    if re.search(r"%[0-9a-fA-F]{2}", text):
        text = urllib.parse.unquote(text)
    if re.search(r"=[0-9a-fA-F]{2}", text):
        text = re.sub(
            r"=([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), text)
    return text


def _bar_key(value) -> str:
    """Canonical bar-field spelling (exec9c): homoglyph /
    leet / separator respellings of open/high/low/close are
    the same field — exact-key reads let a respelled bar
    evade the protective stop entirely."""
    if not isinstance(value, str):
        return ""
    decomposed = unicodedata.normalize(
        "NFKD", _marker_decode14(
            str.__str__(value)).translate(_BAR_ENCLOSED14))
    kept = []
    for i, c in enumerate(decomposed):
        if unicodedata.category(c) in ("Cf", "Mn", "Me"):
            continue
        if c in _BAR_LEET:
            prev = decomposed[i - 1] if i else ""
            nxt = decomposed[i + 1] \
                if i + 1 < len(decomposed) else ""
            if (prev.isalpha() and not nxt.isdigit()) or \
                    (nxt.isalpha() and not (
                        prev.isalpha() or prev.isdigit())):
                c = _BAR_LEET[c]
        c = _BAR_CONFUSABLES.get(c, c)
        if c.isspace() or c in "_-":
            continue
        kept.append(c)
    return "".join(kept).casefold().replace("i", "l")


_AFFIX_SUFFIXES = ("usd", "eur", "gbp", "jpy", "ngn", "copy",
                   "backup", "alt", "value")


def _affix_base(canon: str) -> str:
    """Canon key with a currency/copy/value affix stripped
    (exec13c): open_usd / high_copy / password_value are the
    exact field in costume, never a second truth."""
    out = canon
    for _ in range(3):
        stripped = out.rstrip("0123456789")
        if stripped != out and stripped:
            out = stripped
            continue
        for suffix in _AFFIX_SUFFIXES:
            if out.endswith(suffix) and len(out) > len(suffix):
                out = out[:-len(suffix)]
                break
        else:
            break
    return out


def _variant_canons14(key) -> tuple[str, ...]:
    """Bar canons of a key's encoded respellings (exec14c):
    a base85/ascii85 twin (``Z*XO9`` = open) beside the
    exact bar is the field it spells.  Honest identifiers
    have no variants."""
    from .mt5_config import _variant_strings14
    return tuple(_affix_base(_bar_key(variant))
                 for variant in _variant_strings14(key))



# Round15 dress (order15b): chunked encoded (_ . / : ; |),
# NATO alfa/whisky and braille respellings, and forged
# authority prefixes (official_/verified_/genuine_/actual_)
# dressed dissent past the exact stop/TP/volume claim — a
# position booked "protected" beside a second truth.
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
    "pledged", "bonded"))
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
    r"stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded)?[ _-]?"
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
    "lots", "ticket", "magic", "comment",
    "position",
    "stoploss", "stop", "loss", "takeprofit", "take", "profit",
    "target", "tp", "sl", "volume", "filled", "remaining",
    "executed", "demo", "connected", "healthy", "ok", "protected",
    "adopted", "live", "halted", "vetoed", "eligible", "cleared",
    "verdict", "outcome", "decision", "high", "low", "open",
    "close", "bid", "ask", "price", "last", "direction",
    "entryref", "entry", "symbol", "still", "review", "required",
    "needs", "stillopen", "notprotected", "notfilled",
    "notadopted", "notconnected", "nothealthy", "needsreview",
    "reviewrequired", "donottrade", "notauthorized",
    "notauthorised", "notapproved", "notvalidated", "notcleared",
    "brokerrejected", "password", "passwd", "passphrase",
    "passcode", "pass", "pwd", "secret", "token", "apikey",
    "privatekey", "credential",))
_GLUED16 = frozenset(
    auth + stem for auth in _VOCAB16 for stem in (
        "stoploss", "takeprofit", "volume", "demo", "protected",
    "filled", "adopted", "connected", "healthy", "ok", "high",
    "low", "open", "close", "direction", "entryref", "password",
    "pass", "token", "lots", "ticket", "magic",
    "price", "comment", "position", "sl", "tp",)) | frozenset(
    stem + auth for auth in _VOCAB16 for stem in (
        "stoploss", "takeprofit", "volume", "demo", "protected",
    "filled", "adopted", "connected", "healthy", "ok", "high",
    "low", "open", "close", "direction", "entryref", "password",
    "pass", "token", "lots", "ticket", "magic",
    "price", "comment", "position", "sl", "tp",))
_KNOWN16 = _VOCAB16 | _GLUED16 | frozenset((
    "unauthorized", "unauthorised", "unapproved",
    "unvalidated", "illegitimate", "disconnected",
    "unprotected", "unfilled", "unadopted", "unresolved",
    "tp1", "tp2", "tp3", "h1",))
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
    wins over a shorter gibberish reading (a base85 tp1 /
    high twin tied the plain gibberish at one part and lost),
    authority strips only beside a stem, and a bare
    authority word stays a claim of its own."""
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
    try:
        from .mt5_config import _variant_strings14
        readings.extend(_variant_strings14(text))
    except Exception:  # noqa: BLE001,S110 - dress only tightens
        pass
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


def _container_dissent(value, price_keys, _depth=0) -> bool:
    """Container-wrapped dissent (exec13c): a list/tuple/set
    wrapper, a deeper nest, or a generator naming a price
    field beside the exact bar/row is ambiguous truth.  An
    iterator cannot be inspected without consuming it, so it
    is dissent outright; honest scalar lists (tags) stand.

    Exec14c: a lying list (``__iter__`` empty over stored
    dissent), dict views, a custom iterable, a mappingproxy
    or object attrs naming the field hid the same dissent;
    encoded twin keys inside the container did too."""
    if _depth > 6:
        return True
    if value is None or isinstance(
            value, (bool, int, float, str)):
        return False
    # Order15b: deque/ChainMap stored layers (a ChainMap
    # nested under an honest key hid its dissent whole).
    if isinstance(value, (deque, ChainMap)) \
            or type(value) is MappingProxyType:
        kind, items = _stored_items15(value)
    else:
        from .mt5_config import _container_items14
        kind, items = _container_items14(value, cap=64)
    if kind == "unreadable" or kind == "iterator":
        return True
    if kind == "map":
        for key, item in items:
            canon = _affix_base(_bar_key(key))
            if canon in price_keys or any(
                    variant in price_keys
                    for variant in _variant_canons14(key)) \
                    or _affix_base(_bar_key(
                        "_".join(_parts15(key)))) in price_keys \
                    or _phrase15(item):
                return True
            if _container_dissent(item, price_keys, _depth + 1):
                return True
        return False
    if kind == "seq":
        for item in items:
            if isinstance(item, str) and (
                    _affix_base(_bar_key(item)) in price_keys
                    or any(variant in price_keys
                           for variant in
                           _variant_canons14(item))
                    or _affix_base(_bar_key(
                        "_".join(_parts15(item))))
                    in price_keys or _phrase15(item)):
                return True
            if isinstance(item, tuple) and len(item) == 2 \
                    and isinstance(item[0], str) and (
                        _affix_base(_bar_key(item[0]))
                        in price_keys
                        or any(variant in price_keys
                               for variant in
                               _variant_canons14(item[0]))):
                return True
            if _container_dissent(item, price_keys, _depth + 1):
                return True
        return False
    return False




# Exact producer fields (order15b): anything else naming a
# stop/TP/volume/flag stem in any dress is a second truth.
_EXACT15 = frozenset((
    "symbol", "direction", "volume", "stop_loss",
    "entry_ref", "take_profit", "targets", "atr",
    "risk_money", "alert_id", "bar_index", "magic",
    "comment", "order_kind", "order_price", "is_scalp",
    "structural_stop",
    "is_layer", "kind", "reason", "level", "wicked_inv",
    "session_label", "pin_bar", "sweep_index",
    "planned_targets", "pass_rate", "pwd_index",
    "pwd_changed_at", "token_count", "fencing_token"))
_FLAG_STEMS15 = frozenset((
    # Order18 bare authority-18 flag claim:
    # decreed=False dissents, decreed=True
    # agrees, like the round17 sealed shape.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated",
    "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted",
    "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "demo", "connected", "healthy", "ok", "filled",
    "protected", "adopted", "live", "halted", "vetoed",
    "eligible", "cleared", "verdict", "outcome",
    "decision", "unauthorized", "unauthorised",
    "unapproved", "unvalidated", "illegitimate",
    "disconnected")) | _AUTHORITY15
_LEG_STEMS15 = {
    "stoploss": "stop_loss", "stop": "stop_loss",
    "sl": "stop_loss", "takeprofit": "take_profit",
    "tp": "take_profit", "target": "take_profit",
    "volume": "volume", "filledvolume": "volume",
    "remainingvolume": "volume", "executedvolume": "volume",
    "direction": "direction", "entryref": "entry_ref",
    "entry": "entry_ref", "symbol": "symbol",
    "lots": "volume", "lot": "volume",
    "ticket": "ticket", "magic": "magic",
    "price": "entry_ref"}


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
        _leg17 = {"lots": "volume", "lot": "volume",
            "qty": "volume", "quantity": "volume",
            "sl": "stop_loss", "tp": "take_profit",
            "price": "entry_ref", "ticket": "ticket",
            "magic": "magic",
            "stoploss": "stop_loss",
            "takeprofit": "take_profit"}.get(_stem17)
        if _leg17 is None or exact.get(_leg17) is None:
            return True
        _num17 = _pos_fin(value)
        _exact17 = _pos_fin(exact.get(_leg17))
        return _num17 is None or _exact17 is None \
            or _num17 != _exact17
    leg_name = _LEG_STEMS15.get(joined)
    if leg_name is None and parts:
        if parts[0] in ("stop", "sl", "protective",
                        "invalidation", "guard", "hard",
                        "initial", "exit", "owner"):
            leg_name = "stop_loss"
        elif parts[0] in ("tp", "target", "profit",
                          "takeprofit"):
            leg_name = "take_profit"
        elif parts[0] in ("volume", "filled", "remaining",
                          "executed"):
            leg_name = "volume"
    if leg_name == "symbol":
        return not isinstance(value, str) \
            or str.__str__(value) != exact.get("symbol")
    if leg_name is not None:
        leg = _pos_fin(value) \
            if leg_name != "direction" else _direction(value)
        exact_leg = _pos_fin(exact.get(leg_name))
        if leg_name == "volume" and value == 0:
            return exact_leg not in (None, 0)
        return leg is None or exact_leg is None \
            or leg != exact_leg
    if set(parts) & _FLAG_STEMS15 or joined in _FLAG_STEMS15:
        return _flag_dissent15(value)
    return _value_dissent15(value, exact, _depth)


def _object_dissent15(obj, exact, snapshot=None,
                      _rescan17=False) -> bool:
    """Extra-attr / descriptor dissent beside the exact
    claim (order15b).  Stored attrs only for values; a
    descriptor naming a dissent stem is a twin slot whether
    or not invoking it would agree this time."""
    if snapshot is not None and not _rescan17:
        # Descriptor/container mutation rescan (order17):
        # fingerprint the original stored book; a getter
        # appending dissent to an original sibling the
        # snapshot copy cannot see re-judges final state.
        try:
            _orig17 = vars(obj)
        except Exception:  # noqa: BLE001 - no stored book
            _orig17 = None
        if isinstance(_orig17, dict):
            fingerprint = _fp17(_orig17)
            if _object_dissent15(
                    obj, exact, snapshot, _rescan17=True):
                return True
            if _fp17(_orig17) != fingerprint:
                snap2 = {k: _snapshot16(v) for k, v in
                         list(dict.items(_orig17))[:256]}
                if _object_dissent15(
                        obj, exact, snap2, _rescan17=True):
                    return True
                snap3 = {k: _snapshot16(v) for k, v in
                         list(dict.items(_orig17))[:256]}
                return _object_dissent15(
                    obj, exact, snap3, _rescan17=True)
            return False
    if snapshot is not None:
        stored = snapshot
    else:
        try:
            stored = vars(obj)
        except Exception:  # noqa: BLE001 - no stored book
            stored = {}
    if isinstance(stored, dict):
        for key, value in list(dict.items(stored))[:256]:
            if isinstance(key, str) and str.__str__(key) \
                    in _EXACT15:
                if isinstance(value, str) and _phrase15(value) \
                        and key not in ("alert_id", "comment"):
                    return True
                continue
            if _key_dissent15(key, value, exact):
                return True
    for cls in type(obj).__mro__:
        for name, member in list(
                vars(cls).items())[:512]:
            if name in _EXACT15 or name.startswith("__"):
                continue
            if hasattr(member, "__get__") and not isinstance(
                    member, (classmethod, staticmethod)):
                parts = _parts15(name)
                if "".join(parts) in _LEG_STEMS15 or (
                        parts and parts[0] in (
                            "stop", "sl", "tp", "target",
                            "volume", "filled")) or (
                        set(parts) & _FLAG_STEMS15):
                    return True
    return False


_CLOSE_REASON_SYNONYMS = {
    "stop": "stop", "trail": "trail", "timeout": "timeout",
    "partial": "partial", "manual": "manual",
    "stop_out_blowup": "stop_out_blowup",
    "stop_out": "stop_out_blowup",
    "stopout": "stop_out_blowup",
    "liquidation": "stop_out_blowup",
    "liquidated": "stop_out_blowup",
    "margin_call": "stop_out_blowup",
    "blowup": "stop_out_blowup",
    "blown": "stop_out_blowup",
    # Plain-English dress (exec12c): forced/margin liquidation
    # and broker/emergency closes left the book open unmanaged.
    "forced_liquidation": "stop_out_blowup",
    "margin_liquidation": "stop_out_blowup",
    "forced_close": "stop_out_blowup",
    "emergency_close": "stop_out_blowup",
    "broker_close": "stop_out_blowup",
    "position_closed": "manual",
    "manual_close": "manual",
    "closed_manually": "manual",
    "equity_stop_out": "stop_out_blowup",
    "account_blowup": "stop_out_blowup",
    # Order14c: tp/stop-hit closes left the book open and
    # unmanaged (the broker position was already gone).
    "tp_hit": "manual",
    "target_hit": "manual",
    "take_profit": "manual",
    "take_profit_hit": "manual",
    "stop_hit": "stop",
    "stop_loss_hit": "stop",
    "sl_hit": "stop",
}

# Partial-close reasons (order14c): a "close" event naming
# a partial close reduces the book by its volume; applying
# it as a full close overstated the exit.
_PARTIAL_CLOSE_REASONS = frozenset({
    "partially_closed", "partial_close", "half_closed",
    "partially_close"})


def _close_reason(value) -> str | None:
    """Canonical close reason or None (exec11c): stop-out
    synonyms (stop_out / liquidation / margin_call / blowup,
    any separator/case dress) are the same protective close —
    refusing them left the book open and unmanaged.  Unknown
    reasons stay refused; the set is closed, just spelled
    honestly.

    Battery70: the synonym lookup rode _bar_key, whose
    homoglyph/leet/zero-width folding exists so a respelled
    bar field cannot evade the protective stop — reused here
    it let a respelled reason ("st\\u043ep", "st0p") forge a
    dispatch the exec7c guard refuses.  A close reason is
    ASCII letters with space/_/- separators only; anything
    else is unknown and never dispatches."""
    if not isinstance(value, str):
        return None
    text = str.__str__(value).strip()
    if not text or len(text) > 32 or any(
            not (c.isascii() and (c.isalpha() or c in " _-"))
            for c in text):
        return None
    key = "_".join(
        part for part in
        text.casefold().replace("-", " ").replace("_", " ")
        .split() if part)
    return _CLOSE_REASON_SYNONYMS.get(key)


@dataclass
class ExitEvent:
    kind: str               # "partial" | "close"
    reason: str             # "partial" | "stop" | "trail" | "timeout"
    volume: float           # lots to close with this event
    level: float | None     # triggering price level (None = market/close)
    wicked_inv: bool = False  # price crossed the RAW invalidation this trade


@dataclass
class TrackedPosition:
    ticket: int
    symbol: str
    direction: int
    volume: float               # remaining lots
    orig_volume: float
    entry_price: float
    signal_bar: int             # bar index of the signal
    entry_bar: int              # bar index of the fill
    invalidation: float         # raw structural level
    stop0: float                # buffered structural stop
    risk_price: float           # |entry - stop0|
    alert_id: str = ""
    #: The signal's target levels (first = the TP the close
    #: classifier measures against).  Adopted positions have none.
    targets: tuple[float, ...] = ()
    partial_price: float | None = None
    partial_done: bool = False
    best_r: float = 0.0
    trail_level: float | None = None
    wicked_inv: bool = False
    closed: bool = False
    #: ATR at entry (0.0 = unknown, e.g. adopted positions) — the
    #: Chandelier / profit-lock ATR legs need it.
    atr: float = 0.0
    #: Never partial this position (adopted: no target book, the
    #: setup is unknown).  Distinct from ``partial_done`` ("a partial
    #: was taken"), which tiered partials also set.
    no_partial: bool = False
    #: Tiered partials fired so far (TickManager only).
    tiers_done: int = 0
    #: Closes counted since entry.  Frame indices die on capped
    #: sliding frames (bar_index pins at cap-1); the horizon
    #: counts closes, index difference is only a floor.
    bars_held: int = 0
    #: Worst adverse excursion in R (panic-candle accounting).
    worst_r: float = 0.0
    #: Scalp position (holding cap applies).
    is_scalp: bool = False
    #: Wall-clock open time (epoch seconds) for the scalp cap.
    opened_at: float | None = None
    #: Min-lot profit-lock applied (one-shot).
    profit_lock_done: bool = False
    #: Realized money banked by partial legs on the LIVE MT5 path
    #: (paper keeps its own _meta banked_pnl).  A partial leg's P&L
    #: is booked into day/week at partial time (RiskGuards
    #: record_partial); the full close then books the remainder
    #: only, and the trade total is banked + remainder.  Without
    #: this, banked legs were invisible to every book.
    #: None once any banked leg's money is unknown — the total
    #: is then unknown, never a partial sum posing as the total.
    banked_pnl: float | None = 0.0
    #: Banked legs, each {"volume", "price", "entry", "stop",
    #: "pnl"} — the audit trail for the close total and the
    #: volume-weighted total R (live/exit.realized_r).
    banked_legs: list = field(default_factory=list)
    #: Step 18 (rulings 2026-10-30 §4): the declared management
    #: horizon + resolved policy managing this position, stamped
    #: at fill from the candidate's management block.  Adopted
    #: positions carry neither (their setup is unknown) — "" both.
    management_horizon: str = ""
    management_policy_id: str = ""

    @property
    def active_stop(self) -> float:
        # Corrupt-state safe: a trail_level mutated to inf/str
        # fabricated an inf stop (or crashed the comparison);
        # junk reads as absent and the structural stop governs.
        # 0.0 = no honest stop on record.
        stop = _pos_fin(self.stop0)
        trail = _pos_fin(self.trail_level)
        d = _direction(self.direction)
        # Size5c: a trail locking >50% of entry in favour is
        # fabricated state (trail=1000 on entry=100 stop-closed
        # a flat trade); no favourable excursion that size is
        # a real print in this envelope.
        entry = _pos_fin(self.entry_price)
        if trail is not None and d is not None and entry is not None \
                and (trail - entry) * d > entry * 0.5:
            trail = None
        if trail is not None and d is not None and (
                stop is None
                or (d == 1 and trail > stop)
                or (d == -1 and trail < stop)):
            stop = trail
        return stop if stop is not None else 0.0

    @property
    def stop_is_trail(self) -> bool:
        trail = _pos_fin(self.trail_level)
        return trail is not None and self.active_stop == trail


class ExitStepper:
    """Owns the exit state of every tracked position."""

    def __init__(self, exits: ExitConfig | None = None):
        self.exits = exits if isinstance(exits, ExitConfig) \
            else ExitConfig()

    @staticmethod
    def _degenerate(ticket, symbol, direction, entry_bar) -> TrackedPosition:
        """A refused open, marked: closed, zero volume, no risk
        basis.  Callers must not book it as a live position —
        paper closes it immediately at the fill, the tick
        manager keeps only the broker-stop safety net.  Never
        raise into the fill path, never book unmanaged (a
        wrong-side stop used to book risk<0 and step [] forever).
        """
        return TrackedPosition(
            ticket=ticket if ticket is not None else 0,
            symbol=symbol if isinstance(symbol, str) else "",
            direction=direction if direction is not None else 0,
            volume=0.0, orig_volume=0.0, entry_price=0.0,
            signal_bar=entry_bar or 0, entry_bar=entry_bar or 0,
            invalidation=0.0, stop0=0.0, risk_price=0.0,
            partial_done=True, no_partial=True, closed=True)

    def open(self, *, ticket: int, request: OrderRequest,
             fill_price: float, entry_bar: int) -> TrackedPosition:
        _restore_pin14()
        # Stored container snapshot first (order16b): an
        # exact-leg descriptor callback clearing the meta
        # container or poisoning the judges mid-open cannot
        # remove the dissent already on the request.
        try:
            _snap16 = {k: _snapshot16(v) for k, v in
                       list(dict.items(vars(request)))[:256]}
        except Exception:  # noqa: BLE001 - no stored book
            _snap16 = {}
        ex = self.exits
        tkt = _integral(ticket)
        d = _direction(getattr(request, "direction", None))
        fill = _pos_fin(fill_price)
        stop_loss = _pos_fin(getattr(request, "stop_loss", None))
        volume = _pos_fin(getattr(request, "volume", None))
        symbol = getattr(request, "symbol", None)
        ebar = _integral(entry_bar)
        if ebar is not None and ebar < 0:
            ebar = None
        # Size5c envelope (executor shape): sub-minimum volume,
        # epsilon / >50%-of-entry stop distance and sub-envelope
        # prices are corrupt geometry, not a managed position.
        # Foreign-scale gold (exec12c): a 10.0 entry under an
        # XAUUSD identity booked beside a 4000 book; gold has
        # not printed under 100 in the traded era, and the
        # synthetic 100.0 geometry stays honest.
        _gold_foreign = isinstance(symbol, str) and bool(
            re.fullmatch(
                r"XAUUSD([A-Za-z]|[._-][A-Za-z0-9]{1,3})?",
                str.__str__(symbol))) and fill is not None \
            and fill < 100.0
        # Order13c: a synonym SL/TP leg dissenting from the
        # exact leg, or a targets container that is not the
        # producer list/tuple (dict/set/generator/str), was
        # ignored and the position booked on ambiguous
        # geometry — refuse the open, never guess the leg.
        _raw_targets = getattr(request, "targets", None)
        # Battery86: a scalar targets value (123) is junk
        # absent geometry, not container dress — the exact
        # stop leg still governs and the filled position
        # stays managed with no targets (exec3 pin); only
        # container dress refuses the open.
        _targets_dissent = _raw_targets is not None and not isinstance(
            _raw_targets, (list, tuple)) and (
            isinstance(_raw_targets, (str, bytes, bytearray,
                                      dict, set, frozenset))
            or hasattr(_raw_targets, "__iter__")
            or hasattr(_raw_targets, "__next__"))
        _leg_dissent = False
        for _name in ("stop_price", "protective_stop",
                      "sl_price", "stop_loss_price",
                      "stop_value", "sl_value",
                      # Order14c synonym legs.
                      "protective_sl", "owner_stop",
                      "guard_stop", "hard_stop",
                      "initial_stop", "stop", "sl",
                      "exit_stop", "invalidation_price"):
            _syn = _pos_fin(getattr(request, _name, None))
            if _syn is not None and (
                    stop_loss is None or _syn != stop_loss):
                _leg_dissent = True
        _tp_exact = _pos_fin(getattr(request, "take_profit", None))
        for _name in ("target_price", "tp_price",
                      "take_profit_price", "profit_target",
                      "target_level", "tp_value", "target_value",
                      "take_profit_level", "tp", "target",
                      "profit_level"):
            _syn = _pos_fin(getattr(request, _name, None))
            if _syn is not None and _syn != _tp_exact and all(
                    _syn != _t for _t in _clean_targets(
                        _raw_targets)):
                _leg_dissent = True
        # Order14c partial-fill volume dissent: a filled /
        # remaining / executed volume beside the exact
        # volume booked the full requested size while the
        # broker held only the partial.
        _vol_dissent = False
        for _name in ("filled_volume", "remaining_volume",
                      "executed_volume", "fill_volume",
                      "volume_filled"):
            _syn = _pos_fin(getattr(request, _name, None))
            if _syn is not None and _syn != volume:
                _vol_dissent = True
        _closed_vol = _fin(getattr(request, "closed_volume", None))
        if _closed_vol is not None and _closed_vol != 0:
            _vol_dissent = True
        # Order15b: encoded/forged/container/descriptor
        # dissent beside the exact claim, and a descriptor
        # flipping an exact leg between reads, refuse the
        # open — never book "protected" on a second truth.
        _restore_pin14()
        _exact15 = {"stop_loss": stop_loss,
                    "take_profit": _tp_exact,
                    "volume": volume, "direction": d,
                    "entry_ref": _pos_fin(getattr(
                        request, "entry_ref", None)),
                    "ticket": tkt,
                    "magic": getattr(request, "magic", None),
                    "symbol": symbol}
        _flip15 = False
        for _name in ("direction", "symbol", "volume",
                      "stop_loss", "take_profit"):
            _first = getattr(request, _name, None)
            _second = getattr(request, _name, None)
            if _second is not _first and _second != _first:
                _flip15 = True
        _restore_pin14()
        if _flip15 or _object_dissent15(
                request, _exact15, _snap16):
            _leg_dissent = True
        if _targets_dissent or _leg_dissent or _vol_dissent \
                or _gold_foreign \
                or tkt is None or tkt <= 0 \
                or tkt >= 2 ** 63 or d is None or fill is None \
                or not 1e-4 <= fill <= 1e7 or stop_loss is None \
                or not 1e-4 <= stop_loss <= 1e7 or volume is None \
                or not 0.001 <= volume <= 100.0 or ebar is None \
                or not _symbol_ok(symbol) \
                or (fill - stop_loss) * d <= fill * 1e-5 \
                or (fill - stop_loss) * d > fill * 0.5:
            return self._degenerate(tkt, symbol, d, ebar)
        raw_atr = getattr(request, "atr", None)
        atr = _pos_fin(raw_atr) or 0.0
        buffer_mult = _cfg_num(ex, "stop_buffer_atr", 0.0, lo=0.0)
        # atr absent / exactly 0.0 is the producers' unknown
        # shape (buffered stop == raw stop, pinned); a present
        # but corrupt ATR is different.
        atr_unknown = raw_atr is None or (
            isinstance(raw_atr, (int, float))
            and not isinstance(raw_atr, bool) and raw_atr == 0)
        if buffer_mult > 0 and not atr_unknown and (
                atr <= fill * 1e-5 or atr > fill):
            # Size5c: NaN/epsilon/huge ATR silently dropped the
            # buffer and booked R on the RAW invalidation — a
            # tighter stop than the measured one (planned_stop
            # already fails closed here; the stepper must too).
            return self._degenerate(tkt, symbol, d, ebar)
        buffer = buffer_mult * atr
        stop0 = _pos_fin(stop_loss - d * buffer) \
            if math.isfinite(buffer) else None
        risk = _pos_fin((fill - stop0) * d) if stop0 is not None else None
        if stop0 is None or risk is None:
            # Buffered stop non-positive / overflowed, or the fill
            # is through the stop (risk <= 0): no honest R basis
            # exists — refuse rather than book unmanaged.
            return self._degenerate(tkt, symbol, d, ebar)
        # Size5c: wrong-side targets are not targets — the close
        # classifier / profit-lock progress read targets[0].
        targets = tuple(t for t in _clean_targets(
            getattr(request, "targets", None)) if (t - fill) * d > 0)
        if not targets:
            # TP-only request (exec11c): take_profit was
            # validated then dropped, so the partial bank
            # never armed on a TP-only setup.
            _tp = _pos_fin(getattr(request, "take_profit", None))
            if _tp is not None and 1e-4 <= _tp <= 1e7 \
                    and (_tp - fill) * d > 0:
                targets = (_tp,)
        partial_price: float | None = None
        frac = _fin(getattr(ex, "partial_frac", None))
        if frac is not None and frac > 0:
            min_r = _cfg_num(ex, "partial_min_r", 1.0, lo=0.0)
            if min_r > 10.0:
                min_r = 1.0  # mutated magnitude disables no bank
            ahead = sorted(
                (p for p in targets
                 if (p - fill) * d >= min_r * risk),
                key=lambda p: abs(p - fill))
            if ahead:
                partial_price = float(ahead[0])
        signal_bar = _integral(getattr(request, "bar_index", None))
        if signal_bar is None or signal_bar < 0:
            signal_bar = ebar or 0
        alert_id = getattr(request, "alert_id", "")
        _scalp_raw = getattr(request, "is_scalp", False)
        _restore_pin14()
        return TrackedPosition(
            ticket=tkt, symbol=symbol, direction=d,
            alert_id=("[redacted]" if _secret16(alert_id)
                else str.__str__(alert_id)[:255])
            if isinstance(alert_id, str) else "",
            volume=volume, orig_volume=volume,
            entry_price=fill, signal_bar=signal_bar,
            entry_bar=ebar if ebar is not None else signal_bar,
            invalidation=stop_loss, stop0=stop0, risk_price=risk,
            targets=targets, partial_price=partial_price, atr=atr,
            # Exec10c: the scalp flag was dropped at open, so
            # the scalp holding cap never saw a paper/manager
            # scalp (tick manager re-stamped its own copy).
            # Scalp synonyms (exec11c): "true"/1 dropped the
            # holding cap; the cap only ever tightens.
            is_scalp=_scalp_raw is True
            or (type(_scalp_raw) is int and _scalp_raw == 1)
            or (isinstance(_scalp_raw, str)
                and str.__str__(_scalp_raw).strip().casefold()
                in ("true", "yes", "scalp")))

    def step(self, pos: TrackedPosition, bar: dict,
             bar_index: int) -> list[ExitEvent]:
        """Advance one position over one bar.  ``bar`` needs
        open/high/low/close.  Mutates ``pos`` (trail, partial flag,
        remaining volume on emitted events is the caller's to apply
        via :meth:`apply`)."""
        _restore_pin14()
        # Bar container snapshot first (order16b): a pos
        # descriptor callback mutating the bar mid-step
        # cannot rewrite the extremes being judged.
        if isinstance(bar, dict):
            bar = {k: _snapshot16(v) for k, v in
                   list(dict.items(bar))[:64]}
        # Validate/clean EVERY field before any mutation: corrupt
        # state (trail_level/partial_price/orig_volume as strings,
        # best_r=inf, bars_held/signal_bar junk) used to crash
        # AFTER partial_done was burned, or fabricate an inf
        # trail close.  Junk excursion/level fields read as
        # absent; junk core geometry reads as an absent bar.
        d = _direction(getattr(pos, "direction", None))
        risk = _pos_fin(getattr(pos, "risk_price", None))
        entry = _pos_fin(getattr(pos, "entry_price", None))
        volume = _pos_fin(getattr(pos, "volume", None))
        orig = _pos_fin(getattr(pos, "orig_volume", None))
        invalidation = _pos_fin(getattr(pos, "invalidation", None))
        stop0 = _pos_fin(getattr(pos, "stop0", None))
        if getattr(pos, "closed", True) is True or d is None \
                or None in (risk, entry, volume, orig, invalidation,
                            stop0):
            return []
        # Exec5 coherence: closed="false" (truthy) left the
        # position unmanaged; a wrong-side stop0 emitted a
        # fabricated-profit close; volume>orig dispatched
        # oversize.  Junk closed reads open, incoherent stop
        # refuses the step, volume caps at orig.
        pos.closed = False
        if (entry - stop0) * d <= 0 or entry > 1e7 or stop0 > 1e7:
            return []
        # Exec6c: volume envelope at use too — a mutated
        # 1000-lot book dispatched a 1000-lot stop close.
        volume = min(volume, orig, 100.0)
        orig = min(orig, 100.0)
        if not isinstance(bar, dict):
            return []
        # Stored bar fields (exec7c): a dict subclass whose
        # get() flips between the validity read and the stop
        # read judged one bar and dispatched on another.
        # Respelled keys (exec9c) are the same fields in
        # costume: the protective adverse extreme reads them
        # (most adverse of any duplicate spelling), but a
        # respelled/duplicate bar is never a sane bar for
        # partial/trail purposes.  Exactly half the entry
        # favourable is foreign scale, not a bar (exec9c).
        _fields: dict[str, list] = {}
        _respelled = False
        for _k, _v in list(dict.items(bar))[:64]:
            _canon = _bar_key(_k)
            if _canon not in ("open", "hlgh", "low", "close"):
                # Encoded twin (exec14c): a base85 "high"
                # beside the exact bar banked a partial on
                # ambiguous truth.
                for _variant in _variant_canons14(_k):
                    if _variant in ("open", "hlgh", "low",
                                    "close"):
                        _canon = _variant
                        break
            if _canon in ("open", "hlgh", "low", "close"):
                if _k != {"hlgh": "high"}.get(_canon, _canon):
                    _respelled = True
                _fields.setdefault(_canon, []).append(
                    _pos_fin(_v))
        if any(len(v) > 1 for v in _fields.values()):
            _respelled = True
        # Nested wrapper dissent (exec12c): meta/details/quote
        # naming another high/low beside the exact bar banked a
        # partial on ambiguous truth.  Protective adverse still
        # reads the exact extreme; partial/trail need one truth.
        # Honest pattern facts (sweep_index/session_*/pin_bar)
        # are scalars and never trip this.
        _restore_pin14()
        _twins = []
        _price_keys = ("open", "hlgh", "low", "close", "bld",
                       "ask", "prlce", "last", "o", "h", "l", "c")
        for _k, _v in list(dict.items(bar))[:64]:
            _canon = _affix_base(_bar_key(_k))
            if _container_dissent(_v, _price_keys) or (
                    _canon in ("ohlc", "quote", "prlces")
                    and isinstance(
                        _v, (list, tuple, set, frozenset))):
                _respelled = True
            elif _phrase15(_v) or (
                    _parts15(_k) and _affix_base(_bar_key(
                        "_".join(_parts15(_k))))
                    in _price_keys and _k not in (
                        "open", "high", "low", "close")):
                # Order15b encoded/forged bar twin
                # (official_high / chunked / NATO / braille):
                # protective adverse still reads exact.
                _twins.append((
                    _affix_base(_bar_key(
                        "_".join(_parts15(_k)))), _v))
            elif _canon in _price_keys and _k not in (
                    "open", "high", "low", "close"):
                # Affix/single-letter/synonym price twin
                # (exec13c): high_usd / h / bid naming another
                # market banked a partial on ambiguous truth;
                # an agreeing twin (bid inside the bar) stands.
                _twins.append((_canon, _v))
            elif _k not in ("open", "high", "low", "close"):
                for _variant in _variant_canons14(_k):
                    if _variant in _price_keys:
                        _twins.append((_variant, _v))
                        break

        def _field(name, pick=None):
            vals = [v for v in _fields.get(name, [])
                    if v is not None]
            if not vals:
                return None
            return pick(vals) if pick else vals[0]

        o = _field("open")
        h = _field("hlgh", max if d == -1 else None)
        l = _field("low", min if d == 1 else None)
        c = _field("close")
        _exact = {"open": o, "o": o, "hlgh": h, "h": h,
                  "low": l, "l": l, "close": c, "c": c}
        for _canon, _v in _twins:
            _num = _pos_fin(_v)
            if _canon in _exact:
                if _num is None or _exact[_canon] is None \
                        or _num != _exact[_canon]:
                    _respelled = True
            elif _num is None or l is None or h is None \
                    or not l <= _num <= h:
                _respelled = True
        bar_ok = not _respelled and None not in (o, h, l, c) \
            and h >= l \
            and max(o, h, l, c) <= 1e7 \
            and min(o, h, l, c) >= 1e-4 and l <= o <= h \
            and l <= c <= h \
            and (h - entry if d == 1 else entry - l) < entry * 0.5
        # Corrupt bar: no partial/trail read and it does not
        # count toward the horizon.  Size5c: open/close outside
        # [low, high] means the extremes are fabricated (a 130
        # high on a 100 close minted a partial + trail), and a
        # >50%-of-entry FAVOURABLE excursion is a corrupt
        # print, not a bar.  Exec6c: the adverse side stays
        # live in fact, not just in comment — a fabricated
        # favourable extreme (or junk open/close) used to VETO
        # the stop close on a bar whose adverse extreme had
        # crossed the stop, riding the position through it.
        # The protective stop below reads the adverse extreme
        # alone; everything else needs a sane bar.
        ex = self.exits
        best_r = _fin(getattr(pos, "best_r", None))
        # Size5c: only a real True is a flag — partial_done=
        # "false" (truthy) blocked the bank forever, the same
        # shape closed="false" had.  A stored best_r beyond
        # what a <=50%-of-entry excursion can earn is corrupt.
        pos.partial_done = getattr(pos, "partial_done", False) is True \
            or getattr(pos, "_partial_applied", False) is True
        pos.no_partial = getattr(pos, "no_partial", False) is True
        pos.wicked_inv = getattr(pos, "wicked_inv", False) is True
        max_r = entry * 0.5 / risk
        pos.best_r = best_r if best_r is not None \
            and 0 < best_r <= max_r else 0.0
        _trail = _pos_fin(getattr(pos, "trail_level", None))
        if _trail is not None and (_trail - entry) * d > entry * 0.5:
            _trail = None   # fabricated trail, never earned
        # Exec6c trail/best coherence: a trail locking more
        # than the best excursion ever seen (plus 1R of
        # profit-lock allowance) was never earned — trail=140
        # on entry=100/best_r=0 stop-closed a flat trade at a
        # fabricated level.  The structural stop governs.
        if _trail is not None and (_trail - entry) * d \
                > max(pos.best_r, 1.0) * risk:
            _trail = None
        if _trail is not None and (_trail - entry) * d > 0 \
                and not entry * 1e-5 < risk <= entry * 0.5:
            _trail = None   # junk R basis earns no trail
        pos.trail_level = _trail
        pp = _pos_fin(getattr(pos, "partial_price", None))
        pos.partial_price = pp if pp is not None \
            and (pp - entry) * d > 0 else None
        bars_held = _integral(getattr(pos, "bars_held", None))
        pos.bars_held = bars_held if bars_held is not None \
            and bars_held >= 0 else 0
        signal_bar = _integral(getattr(pos, "signal_bar", None))
        if signal_bar is not None:
            pos.signal_bar = signal_bar
        pos.volume, pos.orig_volume = volume, orig
        pos.entry_price, pos.risk_price = entry, risk
        pos.invalidation, pos.stop0 = invalidation, stop0

        # Exec7c risk coherence: a stored risk_price far below
        # the true stop distance (0.02 against a 5.0 stop)
        # minted best_r=50 and a trail glued to price off a
        # 0.5% move.  R is denominated on the stop that
        # exists; an incoherent denominator turns R-rules off
        # (protective stop / time stop below still govern).
        _stop_dist = abs(entry - stop0)
        risk_coherent = risk >= _stop_dist * (1.0 - 1e-6)
        adverse = l if d == 1 else h
        if bar_ok and ((d == 1 and l < invalidation)
                       or (d == -1 and h > invalidation)):
            pos.wicked_inv = True

        # 1. stops first — buffered structural stop or the trail level
        #    set from bars BEFORE this one.  Reads the adverse
        #    extreme alone (exec6c): a corrupt favourable leg
        #    never vetoes protection.
        # Captured stop (exec7c): pos.active_stop re-reads
        # flipping subclass fields after validation.
        stop = stop0
        _is_trail = False
        if _trail is not None and ((d == 1 and _trail > stop)
                                   or (d == -1 and _trail < stop)):
            stop = _trail
            _is_trail = True
        if adverse is not None and 1e-4 <= adverse <= 1e7 \
                and stop > 0 and ((d == 1 and adverse <= stop)
                                  or (d == -1 and adverse >= stop)):
            pos.closed = True
            return [ExitEvent(
                "close", "trail" if _is_trail else "stop",
                volume, stop, pos.wicked_inv)]
        if not bar_ok:
            return []
        # Exec6c junk-R: an epsilon/huge risk basis (mutated or
        # forged-imported) minted best_r=1000 and a trail glued
        # to price off a 0.1% move.  R-rules (partial/trail)
        # stay off; the stop above and the time stop below —
        # the protective legs — still govern.
        risk_ok = risk_coherent and entry * 1e-5 < risk <= entry * 0.5

        _restore_pin14()
        events: list[ExitEvent] = []
        remaining = volume
        # 2. partial bank at the first liquidity pool
        if risk_ok and not pos.partial_done \
                and pos.partial_price is not None:
            crossed = h >= pos.partial_price if d == 1 \
                else l <= pos.partial_price
            if crossed:
                frac = _fin(getattr(ex, "partial_frac", None))
                vol = (min(max(frac, 0.0), 1.0)
                       if frac is not None else 0.0) * orig
                vol = min(vol, volume)
                if vol > 0 and math.isfinite(vol):
                    # Zero-volume partial (frac 0/junk) banks
                    # nothing — never emit it or burn the one
                    # partial slot on it (mgmt2 lane).
                    pos.partial_done = True
                    # Order4c: a same-bar timeout closes only
                    # what the partial left, never the pre-
                    # partial volume a second time.
                    remaining = max(0.0, volume - vol)
                    if remaining <= 0:
                        # Exec5: full-size partial is a close —
                        # volume 0 / closed False stepped [] forever.
                        pos.closed = True
                        events.append(ExitEvent(
                            "close", "partial", vol,
                            pos.partial_price, pos.wicked_inv))
                    else:
                        events.append(ExitEvent(
                            "partial", "partial", vol,
                            pos.partial_price, pos.wicked_inv))
        # 3. trailing update from THIS bar's excursion (active next bar)
        fav = h if d == 1 else l
        excursion = _fin(d * (fav - entry) / risk) if risk_ok else None
        if excursion is not None:
            pos.best_r = min(max(pos.best_r, excursion), 1e6)
        _trig = _fin(getattr(ex, "trail_trigger_r", None))
        trigger = _trig if _trig is not None \
            and 0 < _trig <= 10.0 else 1.5
        if risk_ok and pos.best_r >= trigger:
            dist = _cfg_num(ex, "trail_dist_r", 1.0, lo=0.0)
            if dist > 10.0:
                dist = 1.0
            lvl = _pos_fin(entry + d * (pos.best_r - dist) * risk)
            if lvl is not None and (pos.trail_level is None
                                    or (d == 1 and lvl > pos.trail_level)
                                    or (d == -1
                                        and lvl < pos.trail_level)):
                pos.trail_level = lvl
        # 4. time stop: horizon bars after the SIGNAL bar (backtest parity)
        pos.bars_held += 1
        horizon = _integral(getattr(ex, "horizon", None))
        if horizon is None or horizon < 1 or horizon > 10000:
            # Exec6c: a mutated horizon=1e9 disabled the time
            # stop forever; junk magnitude reads as default.
            horizon = 72
        idx = _integral(bar_index)
        age = pos.bars_held
        if idx is not None and signal_bar is not None:
            age = max(idx - signal_bar, pos.bars_held)
        if age >= horizon:
            pos.closed = True
            if remaining > 0:
                events.append(ExitEvent(
                    "close", "timeout", remaining, None,
                    pos.wicked_inv))
        return events

    @staticmethod
    def apply(pos: TrackedPosition, event: ExitEvent) -> None:
        """Reduce the tracked volume after an event was executed."""
        _restore_pin14()
        try:
            _snap16 = {k: _snapshot16(v) for k, v in
                       list(dict.items(vars(event)))[:256]}
        except Exception:  # noqa: BLE001 - no stored book
            _snap16 = {}
        kind = getattr(event, "kind", None)
        if isinstance(kind, str):
            kind = str.__str__(kind)
        if not isinstance(kind, str):
            # Exec6c: a lying-__eq__ kind object equalled both
            # "partial" and "close" and drained the book.
            return
        # Order15b: forged/encoded dissent beside the exact
        # close claim never drains the book.
        _restore_pin14()
        if _object_dissent15(event, {
                "volume": getattr(event, "volume", None),
                "stop_loss": getattr(pos, "stop0", None),
                "take_profit": None,
                "direction": getattr(pos, "direction", None),
                "entry_ref": getattr(
                    pos, "entry_price", None),
                "ticket": getattr(pos, "ticket", None),
                "magic": getattr(pos, "magic", None),
                "symbol": getattr(pos, "symbol", None)},
                _snap16):
            return
        # Union idempotency (exec5 + size5c + battery36): hold
        # the event OBJECTS, never id(event) — a discarded
        # event's id is reused by the next event, which silently
        # ate a close apply.  Same-object re-apply returns here;
        # a distinct second partial is stopped by the state
        # markers below.  Both layers, neither alone.
        seen = getattr(pos, "_applied_events", None)
        if not isinstance(seen, list):
            seen = []
            try:
                pos._applied_events = seen
            except Exception:  # noqa: BLE001
                seen = None
        if seen is not None:
            if any(e is event for e in seen):
                return
            seen.append(event)
        if kind == "partial":
            if getattr(pos, "closed", False) is True:
                return
            # Size5c idempotency by STATE, not object identity
            # (a discarded event's id is reused by the next one):
            # the stepper banks one partial; a second apply —
            # same or distinct object — never drains again.
            # no_partial (adopted) and wrong-side levels refuse.
            # step() burns partial_done at EMIT time, so the
            # applied marker is separate state.
            if getattr(pos, "_partial_applied", False) is True \
                    or getattr(pos, "no_partial", False) is True:
                return
            vol = _pos_fin(getattr(event, "volume", None))
            current = _pos_fin(getattr(pos, "volume", None))
            orig = _pos_fin(getattr(pos, "orig_volume", None))
            level = getattr(event, "level", None)
            entry = _pos_fin(getattr(pos, "entry_price", None))
            d = _direction(getattr(pos, "direction", None))
            if vol is None or current is None:
                return
            if orig is not None:
                current = min(current, orig)
            # Exec6c: a partial with NO level banked volume at
            # no price — the stepper always names its pool.
            lvl = _pos_fin(level)
            if lvl is None or entry is None or d is None \
                    or (lvl - entry) * d <= 0:
                return
            pos.partial_done = True
            pos._partial_applied = True
            pos.volume = max(0.0, current - min(vol, current))
        elif kind == "close" and isinstance(
                getattr(event, "reason", None), str) and "_".join(
                str.__str__(event.reason).strip().casefold()
                .replace("-", " ").replace("_", " ").split()) \
                in _PARTIAL_CLOSE_REASONS:
            if getattr(pos, "closed", False) is True:
                return
            vol = _pos_fin(getattr(event, "volume", None))
            current = _pos_fin(getattr(pos, "volume", None))
            orig = _pos_fin(getattr(pos, "orig_volume", None))
            if vol is None or current is None:
                return
            if orig is not None:
                current = min(current, orig)
            if vol >= current:
                pos.volume = 0.0
                pos.closed = True
            else:
                pos.volume = current - vol
        elif kind == "close":
            # Exec6c: a forged close with a junk reason closed
            # the book; the stepper's reasons are a closed set.
            # (Junk volume still closes — protective bookkeeping
            # pinned by exec3 — the reason names the mechanism.)
            _restore_pin14()
            if _close_reason(getattr(event, "reason", None)) \
                    is None:
                return
            pos.volume = 0.0
            pos.closed = True


# Callback pin (exec14c/16b): a fill/alert/descriptor
# callback rebinding or mutating the bar/dissent judges,
# their vocabulary tables, the birth cache or the stepper
# class must not disarm this or the next decision.  Entry
# points and post-callback judgement points restore the
# import-time objects and table contents; a tampered cache
# is dropped whole (plain poisoned entries also fail their
# key-bound checksum on read).
_PIN14_FUNCS = {}
_PIN16_TABLES = {}
_PIN16_VALUES = {}
_PIN16_CLASSES = {}


def _restore_pin14() -> None:
    changed = False
    for _name, _pinned in _PIN14_FUNCS.items():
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


for _pin14_name in (
        "_fin", "_pos_fin", "_integral", "_direction",
        "_cfg_num", "_clean_targets", "_symbol_ok",
        "_marker_decode14", "_bar_key", "_affix_base",
        "_variant_canons14", "_container_dissent",
        "_nato_glued15", "_chunk_decoded15", "_readings15",
        "_parts15", "_phrase15", "_stored_items15",
        "_flag_dissent15", "_value_dissent15",
        "_key_dissent15", "_object_dissent15",
        "_close_reason", "_cache_check16", "_caesar16",
        "_vocab_hit16", "_morse_decode16", "_b85_decode16",
        "_uu_decode16", "_birth_candidates16",
        "_birth_readings16", "_glued_split16", "_secret16",
        "_combinations17", "_dechunk17",
        "_inner17", "_auth_order_stem17", "_fp17",
        "_ord18_bad", "_ord18_identity",
        "_ord18_dressed_identity",
        "_snapshot16", "_restore_pin14"):
    _PIN14_FUNCS[_pin14_name] = globals()[_pin14_name]
for _pin16_name in (
        "_BAR_CONFUSABLES", "_BAR_LEET", "_BAR_ENCLOSED14",
        "_NATO15", "_BRAILLE15", "_LEG_STEMS15",
        "_CLOSE_REASON_SYNONYMS", "_MORSE16"):
    _pin16_obj = globals()[_pin16_name]
    _PIN16_TABLES[_pin16_name] = (
        _pin16_obj, dict(_pin16_obj))
for _pin16_name in (
        "_AFFIX_SUFFIXES", "_AUTHORITY15", "_NATO_SEQ15",
        "_CHUNK_SEQ15", "_PHRASE15", "_SECRET15_RE",
        "_HONEST15", "_SECRET_STEMS16", "_VOCAB16",
        "_GLUED16", "_KNOWN16", "_ROT13_16", "_ATBASH_16",
        "_BIRTH_CACHE16", "_EXACT15", "_FLAG_STEMS15",
        "_ORDER_STEMS17", "_CONF17", "_CACHE_SEAL17",
        "_ORD18_AUTH18", "_ORD18_STEM",
        "_ORD18_SECRET", "_ORD18_DISSENT",
        "_PARTIAL_CLOSE_REASONS"):
    _PIN16_VALUES[_pin16_name] = globals()[_pin16_name]
for _pin16_cls in (ExitEvent, TrackedPosition, ExitStepper):
    _PIN16_CLASSES[_pin16_cls] = dict(vars(_pin16_cls))
del _pin14_name, _pin16_name, _pin16_obj, _pin16_cls
