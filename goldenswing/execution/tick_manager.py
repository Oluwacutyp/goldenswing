"""Tick-driven trade management — breakeven, trailing, partials and
stops react on the TICK that crosses the level, never on the next
poll or bar.

Why this module exists: the bar-driven :class:`ExitStepper
<goldenswing.execution.manager.ExitStepper>` sets trail levels from
COMPLETED bars only ("a trail set by bar k is first active on bar
k+1") and has NO breakeven move at all.  On a 5-minute poll that
means up to 5 minutes to notice a breakeven or an entry — the exact
failure the owner corrected (2026-10-14).  This manager runs on the
MT5 tick pump instead: every tick re-evaluates the position, and the
caller executes the returned actions immediately (``modify_sl`` /
partial close via the executor) on the same tick.

Layers — scale-in onto ONE position (the owner's "I start
layering"): a layer is an added entry in the same direction with its
own entry / volume / SL / provenance.  The base layer is the first
entry; added layers ride on the same netted MT5 position (same
symbol / direction / magic — the broker nets the deal into the one
position).  The broker SL is the BASE layer's stop (the catastrophic
backstop); added-layer SLs are enforced engine-side by
``layer_stop`` partial closes on the tick that crosses them.  The
base layer's stop is the broker SL, so it never gets an engine-side
layer-stop — when the broker SL is hit, the whole position dies
(``stop_hit``).  ``close_top_layer`` is the manual trim: close the
highest (most recent) layer early while the base rides.

Design (two-phase, execution-safe):

- :meth:`TickManager.on_tick` DECIDES: it updates the observed best
  excursion / wicked-invalidation flag and returns
  :class:`TickAction`\\ s, but does NOT commit execution-dependent
  state (partial fills, SL moves, closes).
- :meth:`TickManager.apply` COMMITS an action after the executor
  reports success.  A failed modify/close is retried on the next
  tick instead of being booked as done.
- The broker's own stop order (placed at the buffered stop0) is the
  primary stop.  A ``stop_hit`` action is the bookkeeping /
  safety-net path: the caller reconciles against
  ``positions_get`` and, only if the position is still open,
  closes at market (the broker SL should already have fired).
- Exit arithmetic reuses :class:`ExitStepper` (same
  ``ExitConfig``: buffered stop, partial at the first pool >=
  ``partial_min_r``, trail ``trail_dist_r`` behind the best
  excursion once ``trail_trigger_r`` is reached) — the tick manager
  changes the RESOLUTION (tick, not bar), not the exit rules.
  Breakeven is the one rule the stepper lacks, so it lives here:
  at ``breakeven_trigger_r`` the SL moves to entry (+
  ``breakeven_offset_r``), on that tick.
"""
from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import math
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal
from types import MappingProxyType

from ..backtest.harness import ExitConfig
from .executor import OrderRequest
from .manager import (
    ExitStepper,
    TrackedPosition,
    _cfg_num,
    _clean_targets,
    _direction,
    _fin,
    _integral,
    _pos_fin,
    _symbol_ok,
)


def _ticket(value) -> int | None:
    """Integral positive ticket or None (True used to hit ticket 1)."""
    out = _integral(value)
    return out if out is not None and out > 0 else None


_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u0251": "a", "\u2113": "l", "\u0131": "i",
    "\u017f": "s", "\u04bb": "h", "\u0501": "d",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u0455": "s",
}


_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s"}


# Order15c encoded dress: chunked separators (_ . / : ; |),
# NATO phonetic runs (alfa..whisky) and braille spellings of
# one identity/flag/playbook/layer word.  Decoding happens
# inside _canon/layer_identity so every consumption seam
# (flags, playbook lists, plan keys, SL-failure windows,
# layer dedupe) reads the word it spells, never a twin.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = {
    chr(0x2800 + _o): _c for _c, _o in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
# Order16c authority synonyms join the order15c set,
# longest first so officially/legitimate strip whole
# before official/legit can leave a residue stem.
_AUTHORITY15 = (
    "authoritative", "legitimate", "sanctioned",
    "definitive", "authorized", "authorised",
    "officially", "canonical", "certified", "validated",
    "attested", "endorsed", "approved", "official",
    "verified", "authentic", "genuine", "trusted",
    "actual", "legit",
    # Round17 synonyms beside a stem; sealed_volume /
    # registered_agent stay honest telemetry.
    "registered", "notarized", "witnessed", "accepted",
    "ratified", "licensed", "stamped", "sealed",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated")


def _decode15(text: str) -> str:
    """Braille/NATO dress decoded to the plain word(s)."""
    if any("\u2800" <= c <= "\u28ff" for c in text):
        text = "".join(_BRAILLE15.get(c, c) for c in text)
    tokens = [t for t in re.split(r"[^A-Za-z0-9]+", text) if t]
    if len(tokens) >= 3:
        out, run, changed = [], [], False
        for token in tokens + [""]:
            if token.casefold() in _NATO15:
                run.append(token)
                continue
            if len(run) >= 3:
                out.append("".join(
                    _NATO15[t.casefold()] for t in run))
                changed = True
            elif run:
                out.extend(run)
            run = []
            if token:
                out.append(token)
        if changed:
            return "".join(out)
    low = text.strip().casefold()
    if len(low) >= 9 and low.isalpha() \
            and low not in _NATO15:
        states = {0: ""}
        for pos in range(len(low)):
            letters = states.get(pos)
            if letters is None:
                continue
            for word, letter in _NATO15.items():
                if low.startswith(word, pos):
                    states[pos + len(word)] = letters + letter
        joined = states.get(len(low))
        if joined and len(joined) >= 3:
            return joined
    return text


#: perf21c: _canon is a pure function of the stored text and
#: the separators flag; on_tick re-canonicalised the same
#: playbook/flag words every tick.  Bounded cache keyed on
#: the exact plain text; a miss computes the fold whole.
_CANON_CACHE: dict = {}


def _canon(value, *, separators: bool = True) -> str:
    """One canonical identity spelling (exec7c): NFKD,
    format/combining chars stripped, homoglyphs and leet
    folded (exec9c: "fa1se" re-enabled a disabled flag,
    "h0t_scalp" bypassed playbook lists), casefolded;
    separators removed unless kept.  Leet folds only in
    word position, so numeric identities keep their digits
    and the fold is idempotent.  Stored text only — a str
    subclass whose strip()/lower() lies cannot mint a new
    identity."""
    if not isinstance(value, str):
        return ""
    _plain = str.__str__(value)
    # Order18 dressed identity (mixed seams,
    # transform-of-encoded, codepoint groups,
    # doubled/skeleton/pig-latin, morse new
    # separators, authority-18 beside a stem)
    # canon to the stem it twins (filled/false/
    # hotscalp), so flag/playbook/layer judges
    # read the word spelled; honest pass_rate /
    # decreed_volume / registry names read as
    # themselves (identity None).
    _hit18 = _ord18_identity(_plain)
    if _hit18 is not None:
        return _hit18.replace("i", "l")
    _cache_key = (_plain, bool(separators)) \
        if len(_plain) <= 256 else None
    if _cache_key is not None:
        # Order16c: checksummed entries only — a plain
        # poisoned verdict recomputes whole.
        _cached = _cache_get16(_CANON_CACHE, _cache_key)
        if _cached is not None:
            return _cached
    current = unicodedata.normalize(
        "NFKD", _decode16(_plain))
    # Fixpoint over the WHOLE transform (battery53, same
    # shape as entry_gates._canon_text): a leet fold can put
    # a neighbour in word position ("S1@T1") AND separator
    # removal can too ("hs-1" -> "hs1" -> "hsl"); the canon
    # must be idempotent or stored identities drift on
    # re-canonicalization.
    for _pass in range(8):
        raw = current
        for _leet_pass in range(4):
            folded = []
            for i, c in enumerate(raw):
                if c in _LEET:
                    prev = raw[i - 1] if i else ""
                    nxt = raw[i + 1] \
                        if i + 1 < len(raw) else ""
                    if (prev.isalpha()
                            and not nxt.isdigit()) or \
                            (nxt.isalpha() and not (
                                prev.isalpha()
                                or prev.isdigit())):
                        c = _LEET[c]
                folded.append(c)
            if "".join(folded) == raw:
                break
            raw = "".join(folded)
        kept = []
        for c in raw:
            if unicodedata.category(c) in ("Cf", "Mn", "Me"):
                continue
            c = _CONFUSABLES.get(c, c)
            if c.isspace() or (separators
                               and c in "_-./:;|"):
                continue
            kept.append(c)
        # i/l are one letter in identity space (exec9c).
        folded = "".join(kept).casefold().replace("i", "l")
        if folded == current:
            if _cache_key is not None:
                if len(_CANON_CACHE) >= 4096:
                    _CANON_CACHE.clear()
                _CANON_CACHE[_cache_key] = _cache_entry16(
                    _cache_key, folded)
            return folded
        current = folded
    if _cache_key is not None:
        if len(_CANON_CACHE) >= 4096:
            _CANON_CACHE.clear()
        _CANON_CACHE[_cache_key] = _cache_entry16(
            _cache_key, current)
    return current


_FLAG_FALSE16 = frozenset(w.replace("i", "l")
                          for w in (
    "0", "false", "no", "off", "not", "never", "disabled",
    "disconnected", "unhealthy", "notok", "nottaken",
    "notfilled", "rejected", "failed"))
_FLAG_TRUE16 = frozenset(w.replace("i", "l")
                         for w in (
    "1", "true", "yes", "on", "ok", "taken", "filled",
    "healthy", "connected", "enabled"))


def _flag(value, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    # Exec6c/7c: "false" respelled (homoglyph / word-joiner
    # / fullwidth) re-enabled a disabled profit-lock/panic/
    # chandelier.  False words mean themselves, any spelling.
    if isinstance(value, str):
        word = _canon(value)
        # Order15c: chunked/NATO/braille false decodes in
        # _canon; dissent words mean themselves too.
        if word in _FLAG_FALSE16:
            return False
        if word in _FLAG_TRUE16:
            return True
    return default


def _pb(value) -> str:
    """Playbook identity normalized (exec6c/7c): whitespace /
    zero-width / case / homoglyph / fullwidth / separator
    respellings bypassed the earned-lock, progress-exclusion
    and fixed-bracket lists.  Order15c: an authority prefix
    (official_/verified_/genuine_/actual_) never evades the
    lists its stem is on — the stem governs."""
    word = _canon(value)
    for prefix in _AUTHORITY15:
        canon_prefix = _canon(prefix)
        if word.startswith(canon_prefix) \
                and len(word) > len(canon_prefix):
            return word[len(canon_prefix):]
    return word


def _is_true(value) -> bool:
    """Only a real True is a set flag (size5c): closed="false"
    / no_partial="false" / sl_gone="false" are truthy junk that
    left positions unmanaged or blocked their banks — the
    manager stepper already reads closed this way."""
    return value is True


def layer_identity(value) -> str:
    """Canonical layer/trigger/funding identity (order6c/7c).

    Respellings of one identity — whitespace, zero-width /
    word-joiner characters, case, homoglyphs, fullwidth, an
    integral float bar index ("100.0" for 100) — re-armed a
    consumed trigger and double-booked a layer fill.  The
    hyphen structure is kept (it separates id parts); every
    other respelling folds.  Non-str reads as no identity."""
    if not isinstance(value, str):
        return ""
    # Size8c: ANY separator run (".", "/", ":", "+", "=", "|",
    # "--", leading/trailing) is one hyphen, unicode decimal
    # digits fold to ASCII, and numeric parts lose leading
    # zeros / integral ".00" dress — "t.01", "t/1" and "t-1"
    # are one consumed trigger, never three layers.
    text = _canon(_decode16(str.__str__(value)),
                  separators=False)
    out = []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "." and out and out[-1].isdigit():
            j = i + 1
            while j < len(text) and text[j] == "0":
                j += 1
            if j > i + 1 and (j == len(text)
                              or not text[j].isalnum()):
                i = j
                continue
        if unicodedata.category(c) == "Nd":
            out.append(str(unicodedata.digit(c)))
        elif c.isalnum():
            out.append(c)
        else:
            out.append("-")
        i += 1
    parts = []
    for part in "".join(out).split("-"):
        if not part:
            continue
        if part.isdigit():
            part = part.lstrip("0") or "0"
            # Order10c: _canon's leet fold needs a word
            # neighbour, so it stopped at the hyphen — a
            # consumed "false-1" replayed as "false-l",
            # "setup-0" as "setup-o", a bar segment "100"
            # as "loo".  A segment made only of leet digits
            # folds to its letter spelling here (identity
            # only; _canon itself keeps numeric flags/digits
            # for _flag/_pb).  Segments carrying a non-leet
            # digit stay numeric ("t-2", "t-12" distinct).
            if all(c in _LEET for c in part):
                part = "".join(
                    "l" if _LEET[c] == "i" else _LEET[c]
                    for c in part)
        parts.append(part)
    # Order15c chunked identity: l.a.y.e.r.1 is layer1
    # spelled one character per chunk, never a second leg.
    if len(parts) >= 3 and all(len(part) == 1
                               for part in parts):
        return "".join(parts)
    return "-".join(parts)


# Order15c dissent/secret dress on consumption extras: a
# taken/filled/ok/demo/connected/healthy claim beside the
# exact fill/action/plan — chunked, NATO, braille or
# authority-prefixed (official_/verified_/genuine_/actual_),
# nested in deque/mappingproxy/ChainMap/containers, behind
# a callback or a descriptor — dissents when it denies the
# claim and never mints one by itself.  Coherent
# restatements, authority over a non-stem (official_session)
# and honest pass_rate/pwd_index telemetry stand.  Bare
# pass/pwd secret dress refuses/redacts like password.
_STEM15 = frozenset((
    "taken", "filled", "ok", "demo", "isdemo", "connected",
    "isconnected", "healthy", "ishealthy", "status",
    "state", "result", "outcome", "verdict", "halted",
    "blocked", "killswitch"))
_SECRET15 = frozenset((
    "pass", "pwd", "password", "passwd", "passphrase",
    "passcode", "secret", "token", "apikey", "credential",
    "credentials"))
_FALSE15 = frozenset((
    "false", "no", "off", "0", "not", "never", "denied",
    "rejected", "failed", "failure", "error", "blocked",
    "halted", "disabled", "invalid", "cancelled",
    "canceled", "expired", "pending", "working",
    "submitted", "nottaken", "notfilled", "unfilled",
    "notok", "unhealthy", "disconnected", "offline",
    "notconnected", "notdemo", "down", "degraded"))
_DEMO_BAD15 = _FALSE15 | {"live", "real", "production",
                          "prod", "funded"}
_AUTH_RE16 = "|".join(_AUTHORITY15)
_SECRET_TEXT15 = re.compile(
    r"(?i)\b(?:(?:" + _AUTH_RE16 + r")[_-]?)?"
    r"(pass|pwd|password|passwd|passphrase|"
    r"passcode|secret|token|api[_-]?key)\b"
    r"(\s*[:=]\s*|\s+)([A-Za-z0-9][A-Za-z0-9_\-]{5,})")
_ASSIGN15 = re.compile(
    r"(?i)\b(?:(?:" + _AUTH_RE16 + r")[_-]?)?"
    r"(taken|filled|ok|demo|connected|healthy|"
    r"status|state|result|outcome|verdict|halted|blocked)"
    r"\s*[:=]\s*([A-Za-z0-9_\-]+)")


# Order16c births merged into the order15c judges: uu /
# morse / punycode / reversed / atbash / caesar / base85 /
# ascii85 / rot13 dress of every word these seams judge
# (flag, playbook, layer, stem, secret, action, plan),
# authority synonyms and transformed/NATO/morse authority
# beside a stem.  Only exact spellings of the bounded
# vocabulary decode, so honest pass_rate / official_volume
# / real_volume / true_range / xn--mnchen-3ya and near-miss
# dress of volume/session/range read as themselves.
_PLAIN16 = frozenset(_AUTHORITY15) | _STEM15 | _SECRET15 \
    | _FALSE15 | _DEMO_BAD15 | frozenset((
        "true", "yes", "on", "enabled", "partial",
        "partialtier", "trail", "breakeven", "profitlock",
        "chandelier", "narrativetrail", "external",
        "modifysl", "layerstop", "scalpcap", "stophit",
        "close", "earned", "touch", "layer", "hotscalp",
        "manual", "qmm5", "funding", "structure",
        "acceptance", "bemode", "lots", "ticket",
        "magic", "price", "comment", "position", "sl",
        "tp"))
_EXTRA16 = ("tp1_r", "tp1_pct", "tp2_r", "tp2_pct",
            "tp3_r", "tp3_pct")
_HONEST16 = frozenset((
    "volume", "session", "range", "form", "rate", "index",
    "count", "through", "word", "words", "mnchen",
    "passrate", "officialvolume", "realvolume",
    "truerange", "sealedvolume", "acceptedvolume",
    "licensedvolume", "registeredagent"))
_MORSE16 = MappingProxyType({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_ROT13_16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_CAESAR16 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26)))
    for shift in range(26))


def _spellings16():
    """Every birth dress of one judged word, mapped back
    to the word.  Caesar binds only long words (short
    stems stay honest); rot13/reversed/atbash from four
    letters.  Exact-case and unambiguous casefold maps:
    base85 is case-sensitive and a casefold collision
    must never decode to the wrong word."""
    morse_word = {letter: code
                  for code, letter in _MORSE16.items()}
    nato_word = {}
    for form, letter in _NATO15.items():
        nato_word.setdefault(letter, form)
    braille_word = {letter: cell
                    for cell, letter in _BRAILLE15.items()}
    words = _PLAIN16 | frozenset(_EXTRA16)
    exact, folded, ambiguous = {}, {}, set()
    for word in sorted(words):
        raw = word.encode()
        b85 = base64.b85encode(raw).decode()
        a85 = base64.a85encode(raw).decode()
        forms = {
            b85, a85, "<~" + a85 + "~>", "<~" + b85 + "~>",
            binascii.b2a_uu(raw).decode().strip()}
        if word.isalpha():
            forms.add(f"xn--{word}-")
            forms.add((word + "ü").encode("idna").decode())
            forms.add(" ".join(morse_word[c] for c in word))
            forms.add("/".join(morse_word[c] for c in word))
            forms.add(" ".join(nato_word[c] for c in word))
            forms.add("".join(
                braille_word[c] for c in word))
        if len(word) >= 4:
            forms.add(word.translate(_ROT13_16))
            forms.add(word[::-1])
            forms.add(word.translate(_ATBASH16))
        if len(word) >= 5 or word in _AUTHORITY15 \
                or word == "pass":
            forms |= {word.translate(_CAESAR16[n])
                      for n in range(1, 26)}
        for form in forms:
            low = form.casefold()
            if low == word or low in words \
                    or low in _HONEST16:
                continue
            exact.setdefault(form, word)
            if low in folded and folded[low] != word:
                ambiguous.add(low)
            else:
                folded.setdefault(low, word)
    for low in ambiguous:
        folded.pop(low, None)
    return MappingProxyType(exact), MappingProxyType(folded)


_SPELLINGS16, _SPELLINGS_CF16 = _spellings16()


def _spelling16(chunk):
    word = _SPELLINGS16.get(chunk)
    if word is None:
        word = _SPELLINGS_CF16.get(chunk.casefold())
    return word


_COMPOSITES16 = frozenset(
    [auth + stem for auth in _AUTHORITY15
     for stem in _STEM15 | _SECRET15 | frozenset((
         "lots", "ticket", "magic", "price",
         "comment", "position", "sl", "tp"))]
    + [stem + auth for auth in _AUTHORITY15
       for stem in _STEM15 | _SECRET15 | frozenset((
           "lots", "ticket", "magic", "price",
           "comment", "position", "sl", "tp"))])


def _composite16(word):
    """Authority+stem/secret (either order) plain reading."""
    if word in _PLAIN16 or word in _COMPOSITES16:
        return word
    return None


# Round17 seam dress (order17c): comma/space/semicolon/pipe
# and mixed seams chunked around b85/a85/uu/b64/b32/b32hex/
# hex bodies (strip-one-separator beside an intrinsic
# separator, widths 2-8), double/mixed-codec dress and
# chunked authority/secret labels.  Canonical re-encode
# only, judged against the bounded vocabulary, so honest
# comma prose and sealed_volume telemetry read as themselves.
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


def _inner17(text):
    """Case-preserved canonical decodings (order17c)."""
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


# Order stems beside a forged authority (order17c); volume
# alone stays honest telemetry (sealed_volume).
_ORDER_STEMS17 = frozenset((
    "lots", "lot", "sl", "tp", "price", "comment",
    "magic", "ticket", "position", "qty", "quantity",
    "riskpct", "stoploss", "takeprofit"))


def _auth_order_stem17(key):
    """Order stem beside an authority word in any dress
    (order17c), or None; the tick scan carries no exact
    leg, so the forged claim itself dissents."""
    if not isinstance(key, (str, bytes, bytearray)):
        return None
    text = key.decode("utf-8", "ignore") \
        if isinstance(key, (bytes, bytearray)) \
        else str.__str__(key)
    if len(text) > 512:
        return None
    # Order18 authority-18 / dressed authority
    # beside an order stem names the leg it
    # twins; honest decreed_volume names none.
    _hit18 = _ord18_identity(text)
    if _hit18 in _ORDER_STEMS17:
        return _hit18
    decoded = _decode16(text)
    parts = [p for p in re.split(
        r"[^a-z0-9]+", decoded.casefold()) if p]
    if set(parts) & set(_AUTHORITY15):
        rest = [p for p in parts
                if p not in _AUTHORITY15]
        joined = "".join(rest)
        if joined in _ORDER_STEMS17:
            return joined
    word = re.sub(r"[^a-z0-9]", "", decoded.casefold())
    for auth in _AUTHORITY15:
        if word.startswith(auth) and \
                word[len(auth):] in _ORDER_STEMS17:
            return word[len(auth):]
        if word.endswith(auth) and \
                word[:-len(auth)] in _ORDER_STEMS17:
            return word[:-len(auth)]
    return None



def _transformed16(chunk):
    """Rot13/atbash/reversed/caesar of a whole composite
    (officialfilled) — exact spellings already cover the
    single judged words."""
    low = chunk.casefold()
    if not low.isalpha() or len(low) < 9:
        return None
    cands = [low.translate(_ROT13_16),
             low.translate(_ATBASH16), low[::-1]]
    cands += [low.translate(_CAESAR16[n])
              for n in range(1, 26) if n != 13]
    for cand in cands:
        if _composite16(cand) is not None:
            return cand
    return None


def _encoded16(chunk):
    """Base85/ascii85/uu of a whole composite, accepted
    only when it spells a judged word/composite."""
    bare = chunk[2:-2] if chunk.startswith("<~") \
        and chunk.endswith("~>") else chunk
    if len(bare) < 8 or bare.isalpha():
        return None
    for decode in (base64.b85decode, base64.a85decode,
                   binascii.a2b_uu):
        try:
            out = decode(bare).decode("utf-8")
        except Exception:  # noqa: BLE001,S112 - not dress
            continue
        if _composite16(out.casefold()) is not None:
            return out.casefold()
    return None


def _puny16(label):
    body = label[4:].casefold()
    match = re.fullmatch(r"([a-z]+)-[a-z]*(\d+)", body)
    if match and match.group(1) in _PLAIN16:
        return match.group(1) + match.group(2)
    if body.endswith("-") \
            and _composite16(body[:-1]) is not None:
        return body[:-1]
    try:
        decoded = body.encode().decode("punycode")
        canonical = decoded.encode("punycode").decode()
    except Exception:  # noqa: BLE001 - not punycode
        return label
    if canonical != body or not decoded:
        return label
    ascii_part = "".join(
        _CONFUSABLES.get(c, c) for c in decoded
        if ord(c) < 128 or c in _CONFUSABLES).casefold()
    if _composite16(ascii_part) is not None:
        return ascii_part
    # Punycode homoglyph identity carrying an underscore
    # (order17c): xn--seled_filled-... is sealed_filled.
    if _composite16(ascii_part.replace("_", "")) \
            is not None:
        return ascii_part
    folded = unicodedata.normalize("NFKD", decoded)
    skeleton = "".join(
        _CONFUSABLES.get(c, c) for c in folded
        if not unicodedata.combining(c)
        and (ord(c) < 128 or c in _CONFUSABLES)).casefold()
    if _composite16(skeleton) is not None:
        return skeleton
    if _composite16(skeleton.replace("_", "")) \
            is not None:
        return skeleton
    return label


_MORSE_RUN16 = re.compile(
    r"[.\-—·•]+(?:[\s/|;:,¦｜]+[.\-—·•]+)+")


def _morse_text16(text):
    def _sub(match):
        tokens = [tok.translate(
            str.maketrans("—·•", "-.."))
            for tok in re.split(
                r"[\s/|;:,¦｜]+", match.group(0))
            if tok]
        if len(tokens) >= 2 and all(
                tok in _MORSE16 for tok in tokens):
            decoded = "".join(_MORSE16[tok] for tok in tokens)
            if _composite16(decoded) is not None:
                return decoded
        return match.group(0)

    return _MORSE_RUN16.sub(_sub, text)


def _chunk16(chunk):
    """One whitespace chunk in any birth dress read as
    the plain word/composite it spells; honest chunks
    return themselves."""
    if not chunk or len(chunk) > 128:
        return chunk
    word = _spelling16(chunk)
    if word is not None:
        return word
    low = chunk.casefold()
    if _composite16(low) is not None:
        return chunk
    # Round17 chunked/double dress: seam-joined and inner
    # canonical readings judged against the vocabulary;
    # a chunked authority beside a stem (or the reverse)
    # reads segment by segment.
    if len(chunk) <= 512 and (
            any(c in chunk for c in ",;|=")
            or any(c.isdigit() for c in chunk)
            or (any(c.isupper() for c in chunk)
                and any(c.islower() for c in chunk))):
        for _cand17 in [chunk] + list(_dechunk17(chunk)):
            for _word17 in _inner17(_cand17):
                for _read17 in [_word17] + _inner17(_word17):
                    _low17 = _read17.casefold()
                    if _composite16(_low17) is not None or \
                            _low17 in _PLAIN16 or \
                            _low17 in _EXTRA16 or (
                            "=" in _read17 and (
                                _spelling16(
                                    _read17.split("=", 1)[0])
                                is not None
                                or _read17.split(
                                    "=", 1)[0].casefold()
                                in _SECRET15
                                or _composite16(
                                    _read17.split(
                                        "=", 1)[0].casefold())
                                is not None)):
                        return _read17
        for _pos17 in range(3, min(len(chunk), 256)):
            if chunk[_pos17] not in "=_":
                continue
            if chunk[_pos17] == "=" and not re.search(
                    r"[A-Za-z0-9]", chunk[_pos17 + 1:]):
                continue
            _head17 = chunk[:_pos17]
            _tail17 = chunk[_pos17 + 1:]
            for _side17, _other17, _is_head17 in (
                    (_head17, _tail17, True),
                    (_tail17, _head17, False)):
                _decoded17 = _chunk16(_side17)
                if _decoded17 != _side17 and (
                        _decoded17.casefold() in _PLAIN16
                        or _composite16(
                            _decoded17.casefold())
                        is not None
                        or _other17.casefold() in _PLAIN16
                        or _composite16(
                            _other17.casefold())
                        is not None):
                    if _is_head17:
                        _sep17 = "" if chunk[_pos17] == "=" \
                            and _tail17.isdigit() \
                            else chunk[_pos17]
                        return (_decoded17 + _sep17
                                + _tail17)
                    return (_head17 + chunk[_pos17]
                            + _decoded17)
    # Plain identifier fast path (config/request keys
    # every tick): only a dressed part or a long alpha
    # composite can decode; everything else is itself.
    if chunk.replace("_", "").isalnum() and (
            ("_" in chunk and not any(
                _spelling16(part)
                for part in chunk.split("_") if part)) or (
                "_" not in chunk
                and not (chunk.isalpha() and len(chunk) >= 9)
                and not any(_spelling16(chunk[:pos])
                            and chunk[pos:].isdigit()
                            for pos in range(1, len(chunk))))):
        return chunk
    for pos, char in enumerate(chunk):
        if char in "=:" and pos:
            word = _spelling16(chunk[:pos])
            if word is not None:
                return word + char + _chunk16(chunk[pos + 1:])
    for sep in ("=", ":"):
        if sep in chunk:
            head, _, tail = chunk.partition(sep)
            if head and tail and (
                    _spelling16(head) is not None
                    or _composite16(head.casefold())
                    is not None):
                return _chunk16(head) + sep + _chunk16(tail)
            break
    stripped = chunk.strip("\"'()[]{}")
    core = stripped.rstrip(".,;")
    if core != chunk:
        decoded = _chunk16(core)
        if decoded != core:
            return chunk.replace(core, decoded, 1)
    word = _transformed16(chunk) or _encoded16(chunk)
    if word is not None:
        return word
    # Glued dress: dressed authority beside a plain stem,
    # plain authority beside a dressed stem, dressed word
    # glued to a digit (layer1) — every split position.
    for pos in range(1, len(chunk)):
        head = chunk[:pos].rstrip("_-")
        tail = chunk[pos:].lstrip("_-")
        if not head or not tail:
            continue
        head_word = _spelling16(head)
        tail_word = _spelling16(tail)
        head_plain = re.sub(r"[^a-z0-9]", "",
                            head.casefold())
        tail_plain = re.sub(r"[^a-z0-9]", "",
                            tail.casefold())
        sep = "_" if "_" in chunk[pos - 1:pos + 1] else ""
        if head_word is not None and (
                tail.isdigit()
                or _composite16(tail_plain) is not None):
            return head_word + sep + tail
        if tail_word is not None and (
                _composite16(head_plain) is not None):
            return head + sep + tail_word
        if head_word is not None and tail_word is not None:
            return head_word + sep + tail_word
    parts = re.split(r"([_\-./|;:]+)", chunk)
    if len(parts) > 1:
        changed = False
        for i, part in enumerate(parts):
            word = _spelling16(part) if part else None
            if word is not None:
                parts[i] = word
                changed = True
        if changed:
            return "".join(parts)
    return chunk


def _merge16(joined, first_len):
    """Chunked-encoding rejoin only: exact spelling,
    encoded composite, spelling before =value, or a
    spelling spanning the seam glued to a digit/stem.
    Plain word + dressed word across a space never merges
    (trail <dressed password> stays two words)."""
    word = _spelling16(joined)
    if word is not None:
        return word
    for pos, char in enumerate(joined):
        if char == "=" and pos:
            word = _spelling16(joined[:pos])
            if word is not None:
                return word + "=" + _chunk16(joined[pos + 1:])
    word = _encoded16(joined)
    if word is not None:
        return word
    # Round17: space-seamed chunked/double dress rejoined.
    for _word17 in _inner17(joined):
        for _read17 in [_word17] + _inner17(_word17):
            if _composite16(_read17.casefold()) \
                    is not None or _read17.casefold() \
                    in _PLAIN16 or "=" in _read17:
                return _read17
    for pos in range(1, len(joined)):
        head = joined[:pos].rstrip("_-")
        tail = joined[pos:].lstrip("_-")
        if not head or not tail:
            continue
        word = _spelling16(head)
        if word is not None and pos > first_len and (
                tail.isdigit()
                or _composite16(re.sub(
                    r"[^a-z0-9]", "", tail.casefold()))
                is not None):
            return word + (
                "_" if joined[pos:].startswith("_")
                else "") + tail
        tail_word = _spelling16(tail)
        if tail_word is not None and pos < first_len and \
                _composite16(re.sub(
                    r"[^a-z0-9]", "", head.casefold())) \
                is not None:
            return head + (
                "_" if joined[pos:].startswith("_")
                else "") + tail_word
    return None


def _decode16(text):
    """Birth dress decoded in place inside the existing
    judges: braille/NATO (order15c), morse runs, punycode
    labels, chunked encodings rejoined, dressed chunks."""
    if not isinstance(text, str):
        return text
    plain = str.__str__(text)
    if not plain or len(plain) > 4096:
        return plain
    word = _spelling16(plain.strip())
    if word is not None:
        return word
    # Round17: a space/mixed-seamed chunked authority or
    # stem segment beside a plain segment reads segment
    # by segment (the seam lives inside the segment).
    if "_" in plain or "=" in plain:
        for _pos17, _ch17 in enumerate(plain):
            if _ch17 not in "_=" or not 3 <= _pos17 < \
                    len(plain) - 1:
                continue
            if _ch17 == "=" and not re.search(
                    r"[A-Za-z0-9]", plain[_pos17 + 1:]):
                continue
            _left17 = plain[:_pos17]
            _right17 = plain[_pos17 + 1:]
            for _side17, _other17, _is_left17 in (
                    (_left17, _right17, True),
                    (_right17, _left17, False)):
                if not any(c in _side17 for c in ",;| "):
                    continue
                _decoded17 = _chunk16(_side17.strip())
                if _decoded17 != _side17.strip() and (
                        _decoded17.casefold() in _PLAIN16
                        or _composite16(
                            _decoded17.casefold())
                        is not None):
                    if _is_left17:
                        # Padding seam glued to a digit
                        # (layer1) is identity glue, not
                        # an assignment.
                        _sep17 = "" if _ch17 == "=" and \
                            _right17.isdigit() else _ch17
                        return (_decoded17 + _sep17
                                + _right17)
                    return (_left17 + _ch17 + _decoded17)
    if plain.replace("_", "").isalnum() \
            and not (plain.isalpha() and len(plain) >= 9):
        return _chunk16(plain)
    # Braille/NATO runs decode in place (order15c), so
    # <NATO filled>=false keeps its assignment seam;
    # concatenated NATO (no seams) decodes whole.
    out = re.sub(
        r"[\u2800-\u28ff]+",
        lambda m: "".join(
            _BRAILLE15.get(c, "") for c in m.group(0))
        or m.group(0), plain)
    out = _NATO_SEQ15.sub(
        lambda m: "".join(
            _NATO15[t.casefold()] for t in
            re.split(r"[^A-Za-z]+", m.group(0)) if t), out)
    if out == plain and plain.isalpha() and len(plain) >= 9:
        out = _decode15(plain)
    if any(c in out for c in ".-—·•"):
        out = _morse_text16(out)
    if "xn--" in out.casefold():
        out = re.sub(
            r"(?i)xn--[a-z0-9]+(?:_[a-z0-9]+)*-[a-z0-9]*"
            r"|xn--[a-z0-9-]+",
                     lambda m: _puny16(m.group(0)), out)
    tokens = re.split(r"(\s+)", out)
    chunks = [t for t in tokens if t and not t.isspace()]
    if len(chunks) >= 2:
        # Chunked encoding: adjacent chunks rejoined spell
        # one judged word (exact spelling/glued/composite).
        merged, i = [], 0
        while i < len(chunks):
            joined = chunks[i]
            hit = None
            for j in range(i + 1, min(len(chunks), i + 4)):
                joined += chunks[j]
                decoded = _merge16(joined, len(chunks[i]))
                if decoded is not None:
                    hit = (j, decoded)
                    break
            if hit is not None:
                merged.append(hit[1])
                i = hit[0] + 1
            else:
                merged.append(_chunk16(chunks[i]))
                i += 1
        out = " ".join(merged)
        out = re.sub(r"\blayer (\d+)\b", r"layer\1", out)
        return out
    return _chunk16(out.strip()) \
        if out.strip() != out else _chunk16(out)


import secrets as _secrets17

_CACHE_SEAL17 = _secrets17.token_bytes(32)


def _cache_entry16(key, value, _seal=_CACHE_SEAL17):
    """Sealed canon-cache entry (order17c): the old
    unkeyed blake2b formula let a planted entry sealed
    with it decide the next judge; a keyed digest
    captured by value recomputes instead."""
    return (value, hashlib.blake2b(
        repr(key).encode() + repr(value).encode(),
        digest_size=16, key=_seal).digest())


def _cache_get16(cache, key):
    try:
        entry = cache.get(key)
    except Exception:  # noqa: BLE001 - hostile cache
        return None
    if type(entry) is tuple and len(entry) == 2 \
            and isinstance(entry[0], str) \
            and entry[1] == hashlib.blake2b(
                repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16,
                key=_CACHE_SEAL17).digest():
        return entry[0]
    return None


# Callback pin/restore (order16c): a descriptor/generator
# callback rebinding the judges/vocab or poisoning the
# canon cache mid-scan minted the verdict that followed.
# Pin before any callback zone, restore after it (and
# immediately after each descriptor read inside a scan).
_PIN_NAMES16 = (
    "_AUTHORITY15", "_STEM15", "_SECRET15", "_FALSE15",
    "_DEMO_BAD15", "_PLAIN16", "_SPELLINGS16",
    "_SPELLINGS_CF16", "_NATO15", "_BRAILLE15",
    "_CONFUSABLES", "_LEET", "_SECRET_TEXT15",
    "_ASSIGN15", "_NATO_SEQ15", "_CANON_CACHE",
    "_decode15", "_decode16", "_canon", "_flag", "_pb",
    "layer_identity", "_reading15", "_value_bad15",
    "_decode_text15", "_text_bad15", "_redact15",
    "_redact_deep15", "_dissent15", "_forged_via15",
    "_clean_tiers", "_cache_entry16", "_cache_get16",
    "_combinations17", "_dechunk17", "_inner17",
    "_auth_order_stem17", "_ORDER_STEMS17",
    "_ord18_bad", "_ord18_identity",
    "_ord19_bad", "_ord19_identity",
    "_ORD19_AUTH19", "_ORD19_STEM",
    "_ORD19_SECRET", "_ORD19_DISSENT",
    "_ord19_dressed_identity",
    "_ORD18_AUTH18", "_ORD18_STEM",
    "_ORD18_SECRET", "_ORD18_DISSENT",
    "_ord18_dressed_identity",
    "_CACHE_SEAL17",
    "_pin16", "_restore16", "_restore_current16",
    "_fin", "_pos_fin", "_integral", "_direction",
    "_symbol_ok", "_cfg_num", "_clean_targets", "_price",
    "_volume", "_cfg_cap", "_playbooks", "_ticket",
    "_is_true", "_plan_get")


_PIN_STACK16 = []


def _pin16():
    saved = {name: globals()[name] for name in _PIN_NAMES16
             if name in globals()}
    pin = (saved, dict(_CANON_CACHE))
    _PIN_STACK16.append(pin)
    return pin


def _restore16(pin):
    saved, cache = pin
    globals().update(saved)
    try:
        _CANON_CACHE.clear()
        _CANON_CACHE.update(cache)
    except Exception:  # noqa: BLE001 - cache rebound away
        globals()["_CANON_CACHE"] = dict(cache)
    for i in range(len(_PIN_STACK16) - 1, -1, -1):
        if _PIN_STACK16[i] is pin:
            del _PIN_STACK16[i]
            break


def _restore_current16():
    """Restore the innermost pin without popping it: call
    right after a callback zone (descriptor/getattr read)
    inside a pinned entry point, before the next judge."""
    if _PIN_STACK16:
        saved, cache = _PIN_STACK16[-1]
        globals().update(saved)
        try:
            _CANON_CACHE.clear()
            _CANON_CACHE.update(cache)
        except Exception:  # noqa: BLE001 - cache rebound
            globals()["_CANON_CACHE"] = dict(cache)


def _pinned16(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        pin = _pin16()
        restore = _restore16
        try:
            return fn(*args, **kwargs)
        finally:
            restore(pin)

    return wrapper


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
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    ))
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


def _reading15(name) -> str:
    """Plain stem reading of a key/word in any dress."""
    if isinstance(name, (bytes, bytearray)):
        name = bytes(name).decode("utf-8", "ignore")
    if not isinstance(name, str):
        return ""
    word = re.sub(r"[^a-z0-9]", "",
                  _decode16(str.__str__(name)).casefold())
    # Order18 dressed stem reading (decreed_
    # filled, mixed-seam filled) is the stem;
    # honest decreed_volume reads whole.
    _hit18 = _ord18_identity(str.__str__(name))
    if _hit18 is not None:
        return _hit18
    for prefix in _AUTHORITY15:
        if word.startswith(prefix) and len(word) > len(prefix):
            return word[len(prefix):]
    return word


def _value_bad15(stem: str, value) -> bool:
    if value is None:
        return False
    if stem in ("halted", "blocked", "killswitch"):
        word = _reading15(value) if isinstance(
            value, (str, bytes)) else ""
        return value is True or word in (
            "true", "yes", "1", "halted", "blocked")
    if value is False:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value == 0
    if isinstance(value, (str, bytes)):
        word = _reading15(value)
        bad = _DEMO_BAD15 if stem in ("demo", "isdemo") \
            else _FALSE15
        return word in bad
    return False


_NATO_SEQ15 = re.compile(
    r"(?i)\b(?:" + "|".join(sorted(_NATO15)) + r")"
    r"(?:[ \-_./:;|]+(?:" + "|".join(sorted(_NATO15))
    + r")){2,}(?![A-Za-z])")


def _decode_text15(text: str) -> str:
    """Encoded labels inside free text decoded in place,
    so ``<NATO filled>=false`` judges as filled=false.
    Order16c: every birth dress decodes here too."""
    return _decode16(text)


def _text_bad15(text: str) -> bool:
    # Order18 round18 note dress: authority-18
    # beside an order stem, dressed dissent and
    # secret dress dissent whole; honest
    # decreed volume / sworn session prose and
    # comma prose stand.
    _raw18 = text.strip()
    if 4 <= len(_raw18) <= 512 and (
            _ord18_bad(_raw18, prose=True)
            or _ord18_identity(_raw18)
            in _ORD18_DISSENT
            or _ord18_bad(_raw18, prose=True,
                          secret_only=True)
            or ("=" in _raw18 and _ord18_bad(
                _raw18, secret_only=True))
            or ("=" in _raw18 and _ord18_identity(
                _raw18.rsplit("=", 1)[0])
                in _ORD18_SECRET)):
        return True
    norm = _decode_text15(text)
    norm = re.sub(r"(?<=[A-Za-z])[/|;:._\-](?=[A-Za-z])",
                  "", norm)
    for match in _SECRET_TEXT15.finditer(norm):
        label, value = match.group(1).casefold(), \
            match.group(3)
        if label in ("pass", "pwd") and value.casefold() in (
                "rate", "index", "count", "through",
                "word", "words"):
            continue
        if any(c.isdigit() for c in value) \
                or len(value) >= 8:
            return True
    for match in _ASSIGN15.finditer(norm):
        if _value_bad15(match.group(1).casefold(),
                        match.group(2)):
            return True
    plain = re.sub(r"[^a-z0-9]", "", norm.casefold())
    return any(phrase in plain for phrase in (
        "nottaken", "notfilled", "unfilled", "notok",
        "disconnected", "unhealthy")) and bool(re.search(
            r"(?i)\b(not|never)\s+(taken|filled|ok)\b"
            r"|\b(unfilled|disconnected|unhealthy)\b", norm))


def _redact15(text):
    """Secret dress redacted; pass_rate/pwd_index stand."""
    if not isinstance(text, str):
        return text
    # Order18 secret dress redacts whole;
    # pass_rate/pwd_index stand.
    if _ord18_bad(str.__str__(text), prose=True,
                  secret_only=True) or (
            "=" in text and _ord18_bad(
                str.__str__(text),
                secret_only=True)) or (
            "=" in text and _ord18_identity(
                str.__str__(text).rsplit(
                    "=", 1)[0])
            in _ORD18_SECRET):
        return "<redacted>"
    out = _decode_text15(str.__str__(text))

    def _sub(match):
        label, sep, value = match.group(1), match.group(2), \
            match.group(3)
        if label.casefold() in ("pass", "pwd") and \
                value.casefold() in (
                    "rate", "index", "count", "through",
                    "word", "words"):
            return match.group(0)
        if not (any(c.isdigit() for c in value)
                or len(value) >= 8):
            return match.group(0)
        return f"{label}{sep}<redacted>"

    return _SECRET_TEXT15.sub(_sub, out)


def _redact_deep15(value, depth=0):
    if depth > 6:
        return None
    if isinstance(value, str):
        return _redact15(value)
    if isinstance(value, dict):
        return {k: _redact_deep15(v, depth + 1)
                for k, v in list(dict.items(value))[:128]}
    if isinstance(value, (list, tuple)):
        items = list(list.__iter__(value)) \
            if isinstance(value, list) \
            else list(tuple.__iter__(value))
        return [_redact_deep15(v, depth + 1)
                for v in items[:128]]
    return value


def _fp16(budget, value, items):
    budget[2].append((id(value), type(value).__name__,
                      tuple(items[:64])))


def _dissent_scan15(value, _depth=0, _budget=None,
                    _seen=None):
    """True when stored extras deny taken/filled/ok (or
    carry secret/callback dress) in any container."""
    if _budget is None:
        _budget, _seen = [4096, False, [], None], set()
    if _depth > 8 or _budget[0] <= 0:
        return True
    _budget[0] -= 1
    if isinstance(value, str):
        return _text_bad15(str.__str__(value)[:4096])
    if isinstance(value, (bytes, bytearray)):
        return _text_bad15(
            bytes(value).decode("utf-8", "ignore")[:4096])
    if value is None or isinstance(
            value, (bool, int, float, Decimal)):
        return False
    if callable(value):
        return True
    oid = id(value)
    if oid in _seen:
        return False
    _seen.add(oid)
    try:
        type_name = type(value).__name__
        if type_name == "mappingproxy":
            value = dict(value)
            type_name = "dict"
        if type_name == "ChainMap":
            maps = vars(value).get("maps") or []
            return any(_dissent_scan15(dict(m), _depth + 1,
                                  _budget, _seen)
                       for m in list(maps)[:50]
                       if isinstance(m, dict))
        if isinstance(value, dict):
            _fp16(_budget, value, [
                (repr(k)[:32],
                 repr(v)[:32] if isinstance(
                     v, (str, bytes, bool, int, float,
                         type(None)))
                 else type(v).__name__)
                for k, v in list(dict.items(value))])
            for key, item in list(dict.items(value))[:1000]:
                stem = _reading15(key)
                if stem in _SECRET15 and item not in (
                        None, "", "<redacted>"):
                    return True
                if _auth_order_stem17(key) is not None:
                    return True
                # Order18 dressed key beside the
                # exact fill (codepoint-group
                # authority beside filled) is a
                # second voice; honest registry /
                # telemetry keys read clean.
                if isinstance(key, str) and \
                        _ord18_bad(key):
                    return True
                # Order18 bare authority-18 /
                # dressed dissent-secret identity
                # beside the exact fill dissents
                # when it denies; honest
                # decreed_volume telemetry stands
                # (identity None, stem volume).
                if isinstance(key, str) and (
                        key.strip().casefold()
                        in _ORD18_AUTH18
                        and _value_bad15(
                            key.strip().casefold(),
                            item)):
                    return True
                if stem in _AUTHORITY15 and _value_bad15(
                        stem, item):
                    return True
                if stem in _STEM15 and _value_bad15(stem, item):
                    return True
                if _dissent_scan15(item, _depth + 1,
                              _budget, _seen):
                    return True
            return False
        rows = None
        if isinstance(value, list):
            rows = list(list.__iter__(value))
        elif isinstance(value, tuple):
            rows = list(tuple.__iter__(value))
        elif isinstance(value, (set, frozenset)):
            rows = list(set.__iter__(value)) \
                if isinstance(value, set) \
                else list(frozenset.__iter__(value))
        elif type_name == "deque":
            _budget[1] = True
            rows = list(value)
            if _budget[3] is not None:
                _restore16(_budget[3])
        elif type_name == "Counter":
            rows = list(dict.values(value))
        if rows is not None:
            _fp16(_budget, value, [
                repr(r)[:32] if isinstance(
                    r, (str, bytes, bool, int, float,
                        type(None)))
                else type(r).__name__ for r in rows])
            return any(_dissent_scan15(row, _depth + 1,
                                  _budget, _seen)
                       for row in rows[:1000])
        # Descriptor dissent: a property spelling a stem (or
        # authority+stem) judges like the stored field.
        for klass in type(value).__mro__:
            for name, member in list(vars(klass).items()):
                if not isinstance(member, property):
                    continue
                if name in (
                        "symbol", "direction", "volume",
                        "stop_loss", "entry_ref", "targets",
                        "atr", "playbook", "comment", "magic",
                        "order_kind", "order_price",
                        "is_scalp", "is_layer", "alert_id",
                        "bar_index", "risk_money",
                        "structural_stop", "kind", "reason",
                        "level", "wicked_inv"):
                    # Exact producer fields judge by their
                    # stored claim elsewhere (order16c:
                    # a playbook descriptor carrying secret
                    # dress redacts, never refuses the book).
                    continue
                stem = _reading15(name)
                if _auth_order_stem17(name) is not None:
                    return True
                # Order17c: every property is read, not
                # only stem-named ones -- an innocent-name
                # getter appending dissent to an already-
                # scanned sibling container minted the
                # verdict; the rescan fingerprint catches
                # the mutation and re-judges final state.
                _budget[1] = True
                try:
                    claimed = member.__get__(value, klass)
                except Exception:  # noqa: BLE001 - lying desc
                    if stem in _STEM15 or \
                            stem in _SECRET15:
                        return True
                    continue
                finally:
                    # Order16c: the descriptor callback may
                    # have rebound judges/vocab or poisoned
                    # the cache; restore before judging on.
                    if _budget[3] is not None:
                        _restore16(_budget[3])
                _fp16(_budget, value, [(
                    name,
                    repr(claimed)[:64] if isinstance(
                        claimed, (str, bytes, bool, int,
                                  float, type(None)))
                    else type(claimed).__name__)])
                if stem in _SECRET15 and claimed not in (
                        None, "", "<redacted>"):
                    return True
                if stem in _STEM15 and _value_bad15(
                        stem, claimed):
                    return True
                if _dissent_scan15(
                        claimed, _depth + 1,
                        _budget, _seen):
                    return True
        stored = getattr(value, "__dict__", None)
        if isinstance(stored, dict):
            return _dissent_scan15(stored, _depth + 1,
                              _budget, _seen)
        return False
    except Exception:  # noqa: BLE001 - hostile container
        return True
    finally:
        _seen.discard(oid)


def _dissent15(value):
    """Pin/restore + rescan-until-stable wrapper (order16c):
    a callback rebinding judges/vocab, poisoning the canon
    cache, mutating an already-scanned container or
    flipping a descriptor after its first read never mints
    the verdict; entries it planted are restored away."""
    pin = _pin16()
    restore = _restore16
    scan = _dissent_scan15
    try:
        previous, stable = None, 0
        for _round in range(5):
            budget = [4096, False, [], pin]
            if scan(value, 0, budget, set()):
                return True
            if not budget[1]:
                return False
            fingerprint = tuple(budget[2])
            if fingerprint == previous:
                stable += 1
                if stable >= 2:
                    return False
            else:
                stable = 0
            previous = fingerprint
        return True
    finally:
        restore(pin)


def _forged_via15(via) -> bool:
    """An authority/ok/filled claim alone never earns a
    breakeven/profit-lock; a named event (funding, structure,
    acceptance, tp1_banked) does."""
    if not isinstance(via, str):
        return False
    return _reading15(via) in _STEM15 or _text_bad15(
        str.__str__(via)) and _reading15(via) in _STEM15


# Price/volume magnitude envelope (geo4b): the executor's
# [1e-4, 1e7] price and [0.001, 100] lot bounds — a 1e308 stop
# adopted/set/applied here governed as a real stop (instant
# stop_hit at any price, R basis 1e308) while every order-path
# guard refused the same shape.
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7
_VOLUME_MIN = 0.001
_VOLUME_MAX = 100.0
#: Relative epsilon floor for a stop distance (executor shape):
#: 1e-5 of entry is below spread/quote precision on gold and
#: scales to FX/index prices; an epsilon stop inflates R ~1e8x.
_EPS_REL = 1e-5
#: Adverse stop-distance magnitude cap, as a fraction of entry:
#: a protective stop more than 50% from entry is corrupt
#: geometry, not protection (desk stops run ~1% of price).
_STOP_DIST_MAX_REL = 0.5


def _price(value) -> float | None:
    """Envelope price or None (bool/str/NaN/inf/out-of-envelope
    are absent, never a governing level)."""
    out = _pos_fin(value)
    return out if out is not None \
        and _PRICE_MIN <= out <= _PRICE_MAX else None


def _volume(value) -> float | None:
    out = _pos_fin(value)
    return out if out is not None \
        and _VOLUME_MIN <= out <= _VOLUME_MAX else None


def _cfg_cap(obj, name: str, default: float, *,
             lo: float | None = None, hi: float | None = None,
             lo_exclusive: bool = False) -> float:
    """Config numeric at USE time with magnitude caps (geo4b):
    a config mutated after construction (profit-lock fraction
    1e6) read through _cfg_num's floor-only check and minted a
    lock level millions past price.  Unreadable / at-or-below an
    exclusive floor reads as the standing default; above the
    cap clamps to the cap."""
    out = _fin(getattr(obj, name, None))
    if out is None or (lo is not None and (
            out <= lo if lo_exclusive else out < lo)):
        return default
    return min(out, hi) if hi is not None else out


def _playbooks(value) -> tuple:
    if isinstance(value, str):
        return (_pb(value),)
    if isinstance(value, (list, tuple)):
        items = list(list.__iter__(value)) \
            if isinstance(value, list) \
            else list(tuple.__iter__(value))
        return tuple(_pb(x) for x in items[:64]
                     if isinstance(x, str))
    return ()


def _clean_tiers_body(raw) -> tuple:
    """(trigger_R, fraction) tiers, degenerate entries absent:
    trigger finite >= 0, fraction in (0, 1], ascending trigger.

    Order15c containers: an honest deque/mappingproxy/
    ChainMap/nested ladder stands like the plain tuple; a
    dissent/secret/callback row anywhere in the schedule
    corrupts the WHOLE schedule (no partial banks off a
    ladder whose own rows deny the fill)."""
    _dissent = _dissent15

    def _is_num(v):
        return isinstance(v, (int, float, Decimal)) \
            or type(v).__name__ == "Fraction"

    def _rows(value, depth=0):
        if depth > 4:
            return None
        name = type(value).__name__
        if name == "mappingproxy":
            value = dict(value)
            name = "dict"
        if name == "ChainMap":
            merged = {}
            for m in reversed(vars(value).get("maps") or []):
                if isinstance(m, dict):
                    merged.update(dict(m))
            return list(merged.items())
        if isinstance(value, dict):
            return list(dict.items(value))
        if isinstance(value, (list, tuple)) or name == "deque":
            items = list(list.__iter__(value)) \
                if isinstance(value, list) \
                else list(tuple.__iter__(value)) \
                if isinstance(value, tuple) else list(value)
            if len(items) == 2 and _is_num(items[0]) \
                    and _is_num(items[1]):
                return [tuple(items)]
            if items and all(
                    isinstance(x, (list, tuple, dict))
                    or type(x).__name__ in (
                        "deque", "mappingproxy", "ChainMap")
                    for x in items):
                out = []
                for x in items:
                    sub = _rows(x, depth + 1)
                    if sub is None:
                        return None
                    out.extend(sub)
                return out
            return items
        if value is None:
            return []
        items = []
        for item in value:
            items.append(item)
            if len(items) > 32:
                return None
        return items

    try:
        items = _rows(raw)
    except Exception:  # noqa: BLE001 - hostile container
        return ()
    if items is None or len(items) > 32:
        return ()
    tiers = []
    for item in items:
        # Dissent row: judge the whole row's extras; the
        # numeric pair itself carries no claim.
        if isinstance(item, (list, tuple)) \
                or type(item).__name__ == "deque":
            row = list(item)
            if len(row) > 2 and _dissent(row[2:]):
                return ()
            if len(row) != 2:
                if _dissent(item):
                    return ()
                continue
            trig_raw, frac_raw = row
        elif isinstance(item, dict) \
                or type(item).__name__ in (
                    "mappingproxy", "ChainMap"):
            if _dissent(item):
                return ()
            continue
        else:
            try:
                trig_raw, frac_raw = item
            except Exception:  # noqa: BLE001
                if _dissent(item):
                    return ()
                continue

        def _tier_num(v):
            if type(v) is Decimal:
                return float(v) if v.is_finite() else None
            if type(v).__name__ == "Fraction":
                try:
                    return float(v)
                except Exception:  # noqa: BLE001
                    return None
            return _fin(v)
        trig, frac = _tier_num(trig_raw), _tier_num(frac_raw)
        if trig is None or not 0.1 <= trig <= 10.0 \
                or frac is None or not 0.001 <= frac <= 1:
            continue
        tiers.append((trig, frac))
    tiers = list(dict.fromkeys(tiers))
    out, total = [], 0.0
    for trig, frac in sorted(tiers):
        if total >= 1.0:
            break
        frac = min(frac, 1.0 - total)
        if frac > 0:
            out.append((trig, frac))
            total += frac
    return tuple(out)


def _clean_tiers(raw) -> tuple:
    """Order16c: a generator/custom iterable ladder is a
    callback zone — pin judges/vocab/cache around it and
    restore after; plain containers judge direct."""
    if raw is None or isinstance(raw, (list, tuple, dict)) \
            or type(raw).__name__ in (
                "deque", "mappingproxy", "ChainMap"):
        return _clean_tiers_body(raw)
    pin = _pin16()
    restore = _restore16
    try:
        return _clean_tiers_body(raw)
    finally:
        restore(pin)


#: Standing broker volume grid (Exness gold: 0.01 step).  A tier
#: fraction of orig volume is rarely on-grid (50% of 0.03 lots is
#: 0.015); the executor quantizes such a partial DOWN and the
#: short fill read as DONE_PARTIAL, so the tier never burned and
#: re-banked every tick until the whole position was closed at
#: tier 1 (size6c).  Tier volumes are therefore quantized here,
#: cumulatively, so the legs sum to the declared split.
_VOLUME_STEP_DEFAULT = 0.01


def _volume_step(tcfg) -> float:
    """Broker volume step at USE time: junk/out-of-envelope reads
    as the standing 0.01 grid, never a dust or giant grid."""
    out = _fin(getattr(tcfg, "volume_step", None))
    return out if out is not None and 0.001 <= out <= 1.0 \
        else _VOLUME_STEP_DEFAULT


def _quantize_down(value: float, step: float) -> float:
    """Floor ``value`` onto the volume grid (Decimal: float dust
    under-banked a whole step, 0.58*0.5/0.01 = 28.999...)."""
    q = (Decimal(str(value)) / Decimal(str(step))).to_integral_value(
        rounding=ROUND_FLOOR) * Decimal(str(step))
    return round(float(q), 8)


@dataclass(frozen=True)
class TickConfig:
    #: Favourable excursion (R) at which the stop moves to breakeven.
    breakeven_trigger_r: float = 1.0
    #: P3 (S9/F13): HOW breakeven is earned on the TickConfig path.
    #: "touch" = the legacy rule (the trigger above).  "earned" =
    #: breakeven arms only when a funding/structure event or a
    #: banked partial has EARNED it (see mark_be_earned), with the
    #: price touch demoted to a backstop at breakeven_backstop_r.
    #: F13's arithmetic is why touch is no longer the desk
    #: default: the runner constructs its manager with "earned".
    breakeven_mode: str = "touch"
    breakeven_backstop_r: float = 2.0
    #: Breakeven SL = entry + direction * breakeven_offset_r * risk.
    #: 0.0 = exactly entry (pure breakeven).
    breakeven_offset_r: float = 0.0
    #: Tiered partials — (trigger_R, fraction_of_orig_volume) per tier,
    #: fired in order as the excursion crosses each trigger.  Default
    #: is the owner's 50/25/25 split (50% at 1R, 25% at 2R, 25% at
    #: 3R, remainder rides).  When non-empty AND the position is at
    #: least ``tier_min_volume`` lots, tiers OWN partials and the
    #: single pool partial is skipped (two partial mechanisms would
    #: double-bank).  Empty tuple = legacy single pool partial.
    partial_tiers: tuple[tuple[float, float], ...] = (
        (1.0, 0.50), (2.0, 0.25), (3.0, 0.25))
    #: Tier logic applies only at/above this size (owner's gate:
    #: 0.03 lots — below it, one plain pool partial when its
    #: half is on the broker grid; a min-lot 0.01 cannot bank
    #: half and rides the profit-lock instead).
    tier_min_volume: float = 0.03
    #: Broker volume step partial legs quantize DOWN to (size6c:
    #: off-grid tier dust re-banked until the position was gone).
    volume_step: float = _VOLUME_STEP_DEFAULT
    #: Min-lot profit-lock (owner's rule): once the excursion hits
    #: ``profit_lock_trigger_r`` OR ``profit_lock_progress`` of the
    #: way to the first target, move the SL to entry + the lock
    #: distance in favour — ``max(fraction_of_risk * risk,
    #: atr_mult * ATR)``.  One-shot, only ever tightens.
    profit_lock_enabled: bool = True
    profit_lock_trigger_r: float = 1.0
    profit_lock_progress: float = 0.50
    profit_lock_fraction_of_risk: float = 0.50
    profit_lock_atr_mult: float = 0.75
    #: Playbooks whose generic early-lock progress arm is DISABLED:
    #: for these, travelling 50% of the way to TP1 does NOT arm
    #: profit_lock — only a full 1R best excursion does.  Ordered
    #: 2026-10-27: qm_m5's close targets made the progress arm
    #: fire on small moves ("premature profit locking").  Extended
    #: 2026-11-05: hot_scalp joins on the same evidence — ticket
    #: 540274935's progress-armed lock (entry + 0.50R) sat 0.04
    #: above its own entry zone's top edge and 0.26 below TP1;
    #: the first routine retest of the zone ate it 11 seconds
    #: later for +0.46R against a +1.43R objective.  Re-enable
    #: per playbook only on replay-grade evidence.  The best-R
    #: arm, breakeven, trail, Chandelier, and the initial
    #: protective stop are unaffected, and other playbooks keep
    #: the progress arm.
    profit_lock_progress_excluded_playbooks: tuple[str, ...] = (
        "qm_m5", "hot_scalp")
    #: Structure floor for the profit-lock on ZONE-BORN positions
    #: (owner's doctrine: structure determines the stop — applied
    #: to management, 2026-11-05, ticket 540274935): when the
    #: position's entry zone is known, a long's lock level may not
    #: sit within ``profit_lock_zone_buffer_r`` x risk of the
    #: zone's far edge — it is capped at zone_high - buffer
    #: (shorts: zone_low + buffer), so a mere TOUCH of the edge
    #: the trade was built on cannot eat the stop; price must
    #: penetrate the buffer into the zone.  If the cap makes the
    #: lock no tighter than the current stop, the lock does not
    #: fire that tick (the decision is recorded on the tick
    #: state; see profit_lock_state).  Positions without zone
    #: data are untouched — today's exact behaviour.
    profit_lock_zone_buffer_r: float = 0.05
    #: Earned profit-lock (P3 mirror, 2026-11-05): for these
    #: playbooks the +1R touch alone does NOT arm profit_lock —
    #: the lock must be EARNED, either by ACCEPTANCE (an M5 close
    #: beyond the position's first target in its favour, stamped
    #: by the runner's bar-close pass via mark_pl_earned — the
    #: owner's reaction doctrine: acceptance-by-closes, not a
    #: wick touch) or by the BACKSTOP excursion below.  Evidence:
    #: two same-morning live trades — 540274935 (progress arm,
    #: +0.46R; the exclusion above) and 540791314, where the
    #: best-R arm locked at entry + 0.50R exactly (4124.49 ->
    #: 4131.52 on a 14.06 risk) and a normal pullback four
    #: minutes later converted a runner-shaped trade into a
    #: +0.49R scratch.  The +0.5R level had become the de-facto
    #: exit.  The lock LEVEL formula is unchanged — only WHEN
    #: it may fire changes.  Every other playbook keeps the
    #: touch arms exactly as before.
    profit_lock_earned_playbooks: tuple[str, ...] = ("hot_scalp",)
    #: Backstop for the earned profit-lock: an excursion this
    #: deep earns the lock even without an acceptance close
    #: (same value and posture as breakeven_backstop_r).
    profit_lock_backstop_r: float = 2.0
    #: Step 13 (2026-10-29, owner's pick after the Oct 29 journal
    #: evidence): FIXED-BRACKET playbooks — no post-entry stop
    #: tightening of any kind.  Profit-lock, breakeven, the R-trail
    #: and the Chandelier never fire; the position rides its
    #: placement bracket (buffered structural SL + broker TP) to
    #: the exit.  The Oct 29 trades showed the lock and the trail
    #: closing qm_m5 winners well short of their targets (+0.53R
    #: and +0.80R against targets at +1.10R / +1.52R, and the
    #: trail banking +1.05R after price missed TP by ~1pt); the
    #: owner ordered a controlled demo test of the pure bracket.
    #: Closes are NOT management moves and stay live: the initial
    #: stop, panic, holding caps, layer stops, timeouts.  Partials
    #: close volume without moving the stop and also stay.
    #: Supersedes step 10's narrower progress-arm exclusion for
    #: the listed playbooks (the exclusion still governs any
    #: playbook removed from this list later).
    #: Slice S1 (2026-12-08): EMPTY — qm_m5 rode the bracket
    #: and now rides the declared ladder (``ladder_v1`` policy;
    #: its single neckline target is TP1 of a declared ladder
    #: and the runner must live past it, which the bracket's
    #: no-tightening rule forbade).  The tuple and the Step-13
    #: machinery stay (a future fixed-bracket playbook
    #: re-registers here), but no playbook is fixed-bracket
    #: today.
    fixed_bracket_playbooks: tuple[str, ...] = ()
    #: Chandelier trailing (owner's TrailingStopEngine): once the
    #: excursion reaches ``chandelier_activation_r``, the stop is the
    #: best price since entry minus ``chandelier_atr_mult`` x ATR
    #: (long; mirrored for short), ratcheting only.  Needs ATR —
    #: adopted positions (ATR unknown) never get it.
    chandelier_enabled: bool = True
    chandelier_atr_mult: float = 3.0
    chandelier_activation_r: float = 1.5
    #: Panic-candle emergency close (owner's PanicCandleProtector):
    #: when the adverse excursion since entry exceeds
    #: ``panic_mult`` x ATR with severity
    #: adverse / (panic_mult * ATR) > ``panic_severity``, close the
    #: whole position NOW.  Tick-resolution version of the owner's
    #: current-candle rule: same trigger level, trips on the
    #: crossing tick instead of at the candle close.  Needs ATR.
    panic_enabled: bool = True
    panic_mult: float = 3.0
    panic_severity: float = 1.5
    #: Scalp holding cap (owner's scalping_max_holding_minutes): a
    #: position flagged ``is_scalp`` closes after this many minutes
    #: of wall-clock hold, on the tick that crosses the cap.
    scalp_cap_minutes: float = 15.0
    #: Regime-dependent time exit: max holding H1 bars per bedrock
    #: structure.  None = the fixed ExitConfig.horizon for every
    #: structure.  The runner default is DEFAULT_TIME_EXIT_BARS
    #: (engine-derived values, see below).
    time_exit_bars: dict[str, int] | None = None

    def __post_init__(self):
        # Degenerate config reads as the standing default, never as
        # a fabricated management shape (negative breakeven trigger
        # moved the stop on an adverse tick, inf offset emitted an
        # inf modify_sl, negative panic severity panicked at entry,
        # tier fraction 2.0 banked the whole position at tier 1).
        def num(name, default, lo=None, hi=None, lo_exclusive=False):
            v = _fin(getattr(self, name))
            if v is None or (lo is not None and (
                    v <= lo if lo_exclusive else v < lo)):
                v = default
            if hi is not None:
                v = min(v, hi)
            object.__setattr__(self, name, v)
        num("breakeven_trigger_r", 1.0, lo=0.0, hi=10.0)
        num("breakeven_backstop_r", 2.0, lo=0.0, hi=10.0)
        num("breakeven_offset_r", 0.0, lo=-1.0, hi=10.0)
        num("tier_min_volume", 0.03, lo=0.0, hi=_VOLUME_MAX)
        _step = _fin(getattr(self, "volume_step", None))
        object.__setattr__(
            self, "volume_step",
            _step if _step is not None and 0.001 <= _step <= 1.0
            else _VOLUME_STEP_DEFAULT)
        # Profit-lock caps (geo4b): trigger/progress 0 armed the
        # lock at best_r 0 — underwater, level past price; a
        # fraction of 1e6 minted a lock millions beyond market.
        # Degenerate reads as the standing default, magnitude
        # clamps (use-time reads re-cap via _cfg_cap: a config
        # mutated after construction must not re-open this).
        num("profit_lock_trigger_r", 1.0, lo=0.0, hi=10.0,
            lo_exclusive=True)
        num("profit_lock_progress", 0.50, lo=0.0, hi=1.0,
            lo_exclusive=True)
        num("profit_lock_fraction_of_risk", 0.50, lo=0.0, hi=2.0)
        num("profit_lock_atr_mult", 0.75, lo=0.0, hi=3.0)
        num("profit_lock_zone_buffer_r", 0.05, lo=0.0, hi=1.0)
        num("profit_lock_backstop_r", 2.0, lo=0.0, hi=10.0,
            lo_exclusive=True)
        num("chandelier_atr_mult", 3.0, lo=0.0, hi=100.0)
        num("chandelier_activation_r", 1.5, lo=0.0, hi=10.0)
        num("panic_mult", 3.0, hi=100.0)
        if self.panic_mult <= 0:
            object.__setattr__(self, "panic_mult", 3.0)
        num("panic_severity", 1.5, hi=100.0)
        if self.panic_severity <= 0:
            object.__setattr__(self, "panic_severity", 1.5)
        num("scalp_cap_minutes", 15.0, hi=10080.0)
        if self.scalp_cap_minutes <= 0:
            object.__setattr__(self, "scalp_cap_minutes", 15.0)
        for name in ("profit_lock_enabled", "chandelier_enabled",
                     "panic_enabled"):
            # Order15c: chunked/NATO/braille "false" disables.
            object.__setattr__(
                self, name, _flag(getattr(self, name), True))
        _mode = _canon(self.breakeven_mode) \
            if isinstance(self.breakeven_mode, str) else ""
        object.__setattr__(
            self, "breakeven_mode",
            _mode if _mode in ("touch", "earned") else "touch")
        object.__setattr__(self, "partial_tiers",
                           _clean_tiers(self.partial_tiers))
        for name in ("profit_lock_progress_excluded_playbooks",
                     "profit_lock_earned_playbooks",
                     "fixed_bracket_playbooks"):
            v = getattr(self, name)
            if isinstance(v, str):
                v = (v,)
            if isinstance(v, (list, tuple)):
                _items = list(list.__iter__(v)) \
                    if isinstance(v, list) \
                    else list(tuple.__iter__(v))
                v = tuple(str.__str__(x) for x in _items[:64]
                          if isinstance(x, str))
            else:
                v = ()
            object.__setattr__(self, name, v)
        tem = self.time_exit_bars
        if isinstance(tem, dict):
            # Canonical regime keys, capped horizons (exec7c:
            # a respelled "choppy" key / 1e9-bar value disabled
            # the regime time exit).
            tem = {_canon(k): min(int.__int__(v), 10000)
                   for k, v in list(dict.items(tem))
                   if isinstance(k, str) and isinstance(v, int)
                   and not isinstance(v, bool)
                   and int.__int__(v) >= 1}
            object.__setattr__(self, "time_exit_bars", tem or None)
        elif tem is not None:
            object.__setattr__(self, "time_exit_bars", None)

    def policy_parameters(self) -> dict:
        """MarketSituation Pass 6: this config's policy-relevant
        parameters as data — the surface a declared management
        plan stamps and the registry's POLICY_PARAMS are pinned
        against, so a horizon policy's inherited parameters are
        read from the LIVE config, never copied constants that
        could drift apart.  Read-only view; changes nothing."""
        return {
            "breakeven_mode": _canon(self.breakeven_mode)
            if _canon(self.breakeven_mode) in ("touch", "earned")
            else "touch",
            "breakeven_trigger_r": self.breakeven_trigger_r,
            "breakeven_backstop_r": self.breakeven_backstop_r,
            "partial_tiers": [list(t) for t in self.partial_tiers],
            "tier_min_volume": self.tier_min_volume,
            "volume_step": _volume_step(self),
            "profit_lock_enabled": self.profit_lock_enabled,
            "profit_lock_trigger_r": self.profit_lock_trigger_r,
            "profit_lock_progress": self.profit_lock_progress,
            "profit_lock_backstop_r": self.profit_lock_backstop_r,
            "profit_lock_earned_playbooks":
                list(self.profit_lock_earned_playbooks),
            "profit_lock_progress_excluded_playbooks":
                list(self.profit_lock_progress_excluded_playbooks),
            "fixed_bracket_playbooks":
                list(self.fixed_bracket_playbooks),
            "scalp_cap_minutes": self.scalp_cap_minutes,
            "chandelier_enabled": self.chandelier_enabled,
            "chandelier_atr_mult": self.chandelier_atr_mult,
            "chandelier_activation_r": self.chandelier_activation_r,
        }


#: Default regime-dependent time-exit map (H1 bars from the signal
#: bar), set deliberately from THIS engine's own evidence — NOT the
#: owner's old-bot 8–20 values, whose bar unit is unverified (copying
#: them onto H1 bars would silently cut swing holds from 72h to
#: 8–20h).  Anchors:
#:
#: - The fixed horizon is 72 H1 bars (~3 days): Phase-2's own swing
#:   horizon ("gives the 3-day swing room to breathe").
#: - ``clean_trend`` gets the full 72: a trend needs room; a trend
#:   that hasn't hit stop/target in 3 days is stale.
#: - ``range`` 48 (2 days): a range trade should reach the opposite
#:   edge, or the range read is stale.
#: - ``compression`` 36 (1.5 days): compression resolves by breakout
#:   or fails fast; longer is dead money.
#: - ``breakout`` / ``reversal`` 24 (1 day): breakouts either follow
#:   through immediately or fail; reversals are counter-trend and
#:   the lowest-confidence label (0.45) — both get a short leash.
#: - ``choppy`` 12 (~half a day): choppy has no core fit (wicky +
#:   doji hunting); ~Phase-1's ~11-bar scalp-out scale.
#: - ``unclear`` 72: classification failed — same as the fixed
#:   horizon, explicit rather than a silent fallback.
#: Keys are exactly the structures ``classify_regime`` produces.
DEFAULT_TIME_EXIT_BARS: dict[str, int] = {
    "clean_trend": 72,
    "range": 48,
    "compression": 36,
    "breakout": 24,
    "reversal": 24,
    "choppy": 12,
    "unclear": 72,
}


@dataclass
class Layer:
    """One entry leg of a position.  The base layer is layers[0]."""

    entry: float
    volume: float
    sl: float                   # the layer's own stop (engine-side)
    alert_id: str = ""
    playbook: str = ""


@dataclass(frozen=True)
class TickAction:
    kind: str          # "modify_sl" | "partial" | "stop_hit" | "timeout" |
                       # "layer_stop" | "trim" | "panic" | "scalp_cap"
    level: float | None = None   # SL level (modify_sl) / trigger (others)
    volume: float = 0.0          # lots to close (partial / stop / timeout /
                                 # layer_stop / trim / panic / scalp_cap)
    alert_id: str | None = None  # layer identity (trim/layer_stop):
                                 # a stale action re-applied must
                                 # never pop the next layer that
                                 # merely shares volume/stop
    reason: str = ""             # "breakeven" | "trail" | "partial" |
                                 # "stop" | "timeout" | "layer_stop" |
                                 # "trim" | "panic" | "scalp_cap" |
                                 # "partial_tier_N" | "profit_lock" |
                                 # "chandelier"
    action_id: int = 0           # issued trim/layer_stop token
                                 # (order10c): binds the action to
                                 # the exact layer object it was
                                 # issued for; copies/rebuilds keep
                                 # it, so a stale copy can never
                                 # pop the next identical layer.
                                 # 0 = legacy/manual action.


@dataclass
class _TickState:
    pos: TrackedPosition
    breakeven_done: bool = False
    #: P3 earned-breakeven state: set by mark_be_earned (funding/
    #: structure event) or by a banked partial (TP1) in apply().
    be_earned: bool = False
    be_earned_by: str = ""
    #: Earned profit-lock state (mirror of be_earned): set by
    #: mark_pl_earned (an acceptance close beyond TP1, fed by
    #: the runner's bar-close pass) or in on_tick when the
    #: backstop excursion first arms the lock.  Only consulted
    #: for TickConfig.profit_lock_earned_playbooks.
    pl_earned: bool = False
    pl_earned_by: str = ""
    #: SL actually on the broker (breakeven/trailing moves only tighten).
    broker_sl: float | None = None
    #: Broker says this position is gone (a modify reported "no
    #: position"): management stands down for this ticket and waits
    #: for _reconcile to book the broker_closed close.  Never
    #: retried — the Oct 27 journal shows "no position" retried on
    #: the very next tick after the broker already closed the trade.
    sl_gone: bool = False
    #: Consecutive modify_sl failures per (reason, level) inside the
    #: current side-valid window.  A side-invalid tick closes the
    #: window (see reset_sl_window): the level may be tried again
    #: when price recovers, but never more than
    #: SL_MAX_FAILURES_PER_WINDOW times per window — the Oct 27
    #: journal shows 52 identical "Invalid stops" for one ticket.
    sl_failures: dict = field(default_factory=dict)
    #: Playbook that opened this position ("" when unknown, e.g.
    #: restart adoption): the progress-arm exclusion above keys
    #: on it.  Set by the runner at fill time; never parsed out
    #: of the alert id for gating.
    playbook: str = ""
    #: Entry legs: base first, added layers after.
    layers: list = field(default_factory=list)
    #: Narrative management plan (``live/management.py`` dict from
    #: ``mark_entered``) attached by the runner.  When present, the
    #: plan OWNS breakeven / partials / trailing / time-stop for
    #: this position — the TickConfig defaults below are NOT used
    #: for those (profit-lock, the R-trail and the Chandelier are
    #: skipped, so two trailing mechanisms never fight).  Panic,
    #: scalp-cap and the broker stop are safety, not management,
    #: and stay active.  None = legacy TickConfig behaviour.
    narrative_plan: dict | None = None
    #: Slice S1 — the DECLARED ladder's partial tiers, as
    #: (trigger_R, fraction_of_orig_volume) pairs for the
    #: TP1/TP2 legs (the runner leg is the broker TP, never a
    #: tier).  When present, these tiers ARE the position's
    #: partial schedule: a narrative plan still wins (it is
    #: its own ladder), but the generic TickConfig tiers never
    #: fire alongside them — one execution of the ladder, not
    #: two partial mechanisms banking the same move.  Empty =
    #: no declared ladder (adopted / pre-S1 positions), which
    #: keep the TickConfig tiers exactly as before.
    ladder_tiers: tuple = ()
    #: ATR at fill for the narrative trailing step (ATR-step
    #: trailing = best price since entry minus trail_step_atr x
    #: this ATR).  The SL locked at fill is never recalculated
    #: from a LATER ATR — this snapshot only sets the trailing
    #: step.
    narrative_atr: float = 0.0
    #: Narrative invalidation context: {"choch_extreme": float|None,
    #: "fvg": {"top": float, "bottom": float}|None}.  See
    #: :meth:`TickManager.check_narrative_invalidation`.
    narrative_context: dict = field(default_factory=dict)
    #: The entry zone the position was born from, (low, high),
    #: carried from the signal at fill time (``open(entry_zone=)``).
    #: None = unknown (adopted positions, zone-less signals):
    #: the profit-lock zone cap does not apply and management
    #: behaves exactly as before the cap existed.
    entry_zone: tuple | None = None
    #: Reason of the last modify_sl actually applied to the
    #: broker ("breakeven" | "trail" | "profit_lock" |
    #: "chandelier" | ...).  "" = the stop never moved: the
    #: placement stop is still the stop.  The close classifier
    #: names the exit from THIS record, never from price
    #: geometry — geometry mislabelled ticket 540274935's
    #: profit_lock exit as "(trail)" (2026-11-05).
    last_sl_reason: str = ""
    #: The last profit-lock zone-cap decision, when the cap was
    #: evaluated: {"raw_level", "level", "zone_low", "zone_high",
    #: "buffer", "suppressed"}.  Refreshed on every tick that
    #: evaluates a profit-lock candidate; None when no candidate
    #: was evaluated or the cap did not bind.  The runner reads
    #: it via profit_lock_state() to journal capped / held locks.
    profit_lock_zone_cap: dict | None = None
    #: Lifecycle event log (chart truth): every EXECUTED event on
    #: this position, in order — {"kind": "open"|"sl"|"partial",
    #: "ts": epoch, ...}.  Appended only at the booking seams
    #: (open / apply / bank_leg), so it records what the broker
    #: confirmed, never what a tick merely proposed.  The close
    #: chart (charts.signal_model.LifecycleStudy) reads it via
    #: lifecycle_events(); the journal notes remain the audit
    #: trail, this is the same facts in structured form.
    events: list = field(default_factory=list)

    @property
    def effective_stop(self) -> float:
        # A broker_sl mutated to NaN/True/str is absent, never a
        # fabricated stop or a crash: the structural/trail stop
        # governs (exec3 audit — the safety net must survive).
        # Geo4b: the TIGHTEST of the broker record and the
        # engine-applied trail governs — an external widen of
        # the broker record (96) erased a profit-lock trail
        # (105) and price sailed through the lock with no
        # stop_hit.  stop0 does NOT compete when a broker
        # record exists: reconcile drift legitimately moves
        # the record off the placement stop (the record is
        # broker truth), only an applied tighten outranks it.
        broker = _price(self.broker_sl)
        trail = _price(getattr(self.pos, "trail_level", None))
        d = _direction(getattr(self.pos, "direction", None))
        # Size5c: a trail locking >50% of entry in favour is
        # fabricated state (trail=1000 on entry=100 stop-closed
        # a flat trade); the broker record governs instead.
        _entry = _price(getattr(self.pos, "entry_price", None))
        if trail is not None and d is not None \
                and _entry is not None \
                and (trail - _entry) * d > _entry * 0.5:
            trail = None
        if broker is not None and trail is not None \
                and d is not None:
            return max(broker, trail) if d == 1 \
                else min(broker, trail)
        if broker is not None:
            return broker
        active = _price(self.pos.active_stop)
        return active if active is not None else 0.0


#: Max identical modify_sl submissions per side-valid window.
#: A window ends when the quote goes side-invalid for the level
#: (price fell back); a fresh window opens when price recovers.
#: 3 bounds the broker spam without forfeiting a level that
#: becomes valid again — the Oct 27 journal's 52 identical
#: rejections for one ticket came from an unbounded retry.
SL_MAX_FAILURES_PER_WINDOW = 3


def sl_level_valid(direction: int, level: float, bid: float, ask: float,
                   margin: float) -> bool:
    """True when a proposed SL can be sent to the broker.

    Long: the stop must sit at least ``margin`` below the bid.
    Short: at least ``margin`` above the ask.  A stop on the wrong
    side of the quote, or inside the broker's stops/freeze
    distance, is rejected as "Invalid stops" — and resubmitting
    it unchanged every tick is spam, not management.
    """
    lvl, b, a, m = _price(level), _price(bid), _price(ask), \
        _fin(margin)
    if None in (lvl, b, a, m) or m < 0:
        return False
    if _direction(direction) == 1:
        return lvl <= b - m
    if _direction(direction) == -1:
        return lvl >= a + m
    return False


_LOCK_CREATE_GUARD = threading.Lock()


def _locked(fn):
    """Serialise one TickManager method on the instance RLock.

    win5b: there was NO lock — command workers read
    (tickets/position/layers) while the tick thread mutated,
    add_layer's dedupe check-then-append double-booked a layer
    under concurrent taps, note_sl_failure lost counts, and
    tickets() could raise 'dictionary changed size'.  RLock:
    on_tick/apply call sibling methods on the same thread.
    No IO runs inside these methods, so the lock is never held
    across a broker call (decide/apply stay separate phases).
    """
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        lock = self.__dict__.get("_lock")
        if type(lock) is not type(threading.RLock()):
            # Size8c: a forged no-op context manager in _lock
            # ran "serialised" methods concurrently and
            # double-booked partials/layers.
            lock = None
        if lock is None:      # unpickled / __new__-built instance
            # win6b: lazy creation raced — two threads minted
            # two locks and ran "serialised" methods concurrently.
            with _LOCK_CREATE_GUARD:
                lock = self.__dict__.get("_lock")
                if type(lock) is not type(threading.RLock()):
                    lock = self._lock = threading.RLock()
        with lock:
            return fn(self, *args, **kwargs)
    return wrapper


def _plan_get(plan, key: str, default=None):
    """Narrative-plan field by canonical key (exec7c): a
    respelled key in a mutated plan read as absent and the
    defaults governed; stored items only.

    The query is canonicalized here (battery53): callers
    hand-wrote supposedly-canonical keys ("tp1r",
    "timestoph1", "trailstepatr") that are NOT the canon of
    the stored keys ("tplr", "timestophl", "trallstepatr" —
    leet fold + i/l), so TP1/TP3 tiers, the narrative time
    stop and the trail step/cap silently read absent and
    defaults governed.  Canonicalizing both sides makes
    raw and pre-canonicalized queries land identically."""
    if not isinstance(plan, dict) or not isinstance(key, str):
        return default
    canon_key = _canon(key)
    for k, v in list(dict.items(plan)):
        if isinstance(k, str) and _canon(k) == canon_key:
            return v
    return default


class TickManager:
    """Per-tick exit management for live MT5 positions."""

    def __init__(self, exits: ExitConfig | None = None,
                 tick: TickConfig | None = None) -> None:
        self.exits = exits if isinstance(exits, ExitConfig) \
            else ExitConfig()
        self.tick_cfg = tick if isinstance(tick, TickConfig) \
            else TickConfig()
        self._stepper = ExitStepper(self.exits)
        self._lock = threading.RLock()
        self._states: dict[int, _TickState] = {}
        #: Last duplicate-ticket open/adopt refusal, named
        #: (order4c: a duplicate silently returning the live
        #: position hid a second fill's lost management).
        self.last_duplicate_open: dict | None = None
        #: Named set_protection refusals per ticket (the runner
        #: journals them; a bare False was silent).
        self._protection_refusals: dict[int, str] = {}

    def _state(self, ticket) -> _TickState | None:
        tkt = _ticket(ticket)
        return self._states.get(tkt) if tkt is not None else None

    # ------------------------------------------------------------ lifecycle
    @staticmethod
    @_pinned16
    def planned_stop(request: OrderRequest,
                     exits: ExitConfig | None = None) -> float:
        """Broker SL for a new order: the BUFFERED structural stop.

        The backtest/paper stepper measures R on the buffered stop
        (invalidation + ``stop_buffer_atr`` x ATR), so the live
        broker SL must sit there too — placing it at the raw
        invalidation would trade a tighter stop than was measured.
        """
        if _dissent15(request):
            # Order15c: a not-taken/not-filled twin beside the
            # request never mints a placeable stop.
            return 0.0
        ex = exits if isinstance(exits, ExitConfig) else ExitConfig()
        d = _direction(getattr(request, "direction", None))
        _restore_current16()
        sl = _price(getattr(request, "stop_loss", None))
        _restore_current16()
        if d is None or sl is None:
            return 0.0
        # Side/magnitude against the entry reference when one is
        # declared (geo4b): a long stop ABOVE entry buffered to
        # a placeable-looking 3747.5, an epsilon stop minted R
        # off quote noise, a stop 99% from entry sized off a
        # fiction.  Entry-less sizing probes (entry_ref absent)
        # keep the envelope checks only.
        entry = _price(getattr(request, "entry_ref", None))
        if entry is not None:
            dist = (entry - sl) * d
            if dist <= entry * _EPS_REL \
                    or dist > entry * _STOP_DIST_MAX_REL:
                return 0.0
        # Buffer default is the standing 0.25 ATR (geo4b): a
        # mutated negative/NaN buffer read through a 0.0 default
        # and silently returned the RAW invalidation — a tighter
        # stop than the measured one.  An explicit 0.0 buffer
        # stays honoured (declared no-buffer variants).
        buffer_mult = _cfg_num(ex, "stop_buffer_atr", 0.25, lo=0.0)
        atr = _price(getattr(request, "atr", None))
        if buffer_mult > 0:
            # Degenerate ATR cannot place the BUFFERED stop:
            # fail closed (0.0 sentinel), never drop the buffer
            # and place the raw invalidation.  Epsilon ATR
            # (<= 1e-5 of the level) measures nothing either.
            anchor = entry if entry is not None else sl
            if atr is None or atr <= anchor * _EPS_REL \
                    or atr > anchor:
                return 0.0
            buffer = buffer_mult * atr
        else:
            buffer = 0.0
        if not math.isfinite(buffer):
            return 0.0
        # Overflow geometry (atr 1e308, huge buffer) produced a
        # negative / -inf "placeable" SL; 0.0 is the documented
        # non-placeable sentinel.
        out = _price(sl - d * buffer)
        return out if out is not None else 0.0

    @_locked
    @_pinned16
    def open(self, *, ticket: int, request: OrderRequest,
             fill_price: float, entry_bar: int,
             broker_sl: float | None = None,
             now: float | None = None,
             playbook: str = "",
             management_horizon: str = "",
             management_policy_id: str = "",
             narrative_plan: dict | None = None,
             narrative_atr: float = 0.0,
             narrative_choch_extreme: float | None = None,
             narrative_fvg: dict | None = None,
             ladder_tiers: tuple | None = None,
             entry_zone=None) -> TrackedPosition:
        """Start tracking a live position (after the order filled).

        ``request.stop_loss`` is the raw structural invalidation;
        the stepper derives the buffered stop0 from it.
        ``broker_sl`` is the SL actually placed on the broker
        (``planned_stop``); when omitted it defaults to stop0.
        ``now`` is the wall-clock open time (epoch seconds) for the
        scalp cap — defaults to ``time.time()``.
        ``narrative_plan`` is the management dict from
        ``mark_entered`` (attached via
        :meth:`attach_narrative_plan`); when given, the plan owns
        breakeven / partials / trailing / time-stop for this
        position instead of the TickConfig defaults.
        ``ladder_tiers`` (Slice S1) is the position's DECLARED
        ladder as (trigger_R, fraction) pairs for the TP1/TP2
        legs — the tick-level execution of the ladder.  A
        narrative plan still wins over it; otherwise it
        replaces the generic TickConfig tiers, so the ladder
        banks exactly once.
        ``entry_zone`` is the signal's entry zone (low, high)
        the position was born from; it rides onto the tick state
        and floors the profit-lock outside the zone (see
        ``TickConfig.profit_lock_zone_buffer_r``).  A (0.0, 0.0)
        / empty / degenerate zone means "unknown" — no cap.
        """
        tkt = _ticket(ticket)
        if tkt is not None and tkt in self._states:
            # Duplicate ticket: refuse — silently overwriting the
            # live management state orphaned the first position.
            # Named, never silent (order4c).
            self.last_duplicate_open = {
                "ticket": tkt,
                "reason": "duplicate open refused: ticket already "
                          "tracked, live management kept"}
            return self._states[tkt].pos
        _req_dissent = _dissent15(request)
        # Snapshot (exec7c): flipping request getters judged
        # one shape in the stepper and booked another here.
        try:
            _targets = getattr(request, "targets", None)
            # Capture BEFORE the snapshot replaces the request
            # (exec9c: reading playbook off the snapshot, which
            # has none, silently dropped the layer identity).
            _req_playbook = getattr(request, "playbook", "")
            request = OrderRequest(
                symbol=getattr(request, "symbol", None),
                direction=getattr(request, "direction", None),
                volume=getattr(request, "volume", None),
                stop_loss=getattr(request, "stop_loss", None),
                entry_ref=_fin(getattr(request, "entry_ref", 0.0))
                or 0.0,
                targets=list(list.__iter__(_targets))
                if isinstance(_targets, list)
                else list(tuple.__iter__(_targets))
                if isinstance(_targets, tuple) else [],
                atr=getattr(request, "atr", 0.0),
                alert_id=getattr(request, "alert_id", ""),
                bar_index=getattr(request, "bar_index", 0),
                is_scalp=getattr(request, "is_scalp", False)
                is True)
        except Exception:  # noqa: BLE001 - unreadable request
            _req_playbook = ""
        # Order16c: snapshot getters are a callback zone;
        # restore judges/vocab/cache before booking on.
        _restore_current16()
        pos = self._stepper.open(ticket=ticket, request=request,
                                 fill_price=fill_price,
                                 entry_bar=entry_bar)
        if _req_dissent:
            # Order15c: taken/filled/ok dissent (any dress,
            # container, callback or descriptor) beside the
            # exact fill books no phantom management.
            pos.closed = True
            pos.volume = 0.0
            return pos
        d = _direction(getattr(request, "direction", None))
        _vol_raw = _pos_fin(getattr(request, "volume", None))
        # Safety-net size: a corrupt-size broker position is
        # still real — book it capped at the envelope max with
        # R-rules off (stepper degenerate), never dispatch its
        # claimed size.  Junk/negative size books nothing.
        volume = min(_vol_raw, _VOLUME_MAX) \
            if _vol_raw is not None else None
        symbol = getattr(request, "symbol", None)
        _fill_px = _pos_fin(fill_price)
        _gold_foreign = isinstance(symbol, str) \
            and _fill_px is not None and _fill_px < 100.0 \
            and bool(re.fullmatch(
                r"XAUUSD([A-Za-z]|[._-][A-Za-z0-9]{1,3})?",
                str.__str__(symbol)))
        if _gold_foreign or tkt is None or d is None \
                or volume is None or not _symbol_ok(symbol):
            # No honest identity/direction/size to manage: the
            # degenerate-marked position is returned unbooked.
            # Size5c: oversize/sub-minimum volume used to be
            # RESURRECTED here after the stepper refused it
            # (1000 lots booked, stop_hit dispatched 1000).
            return pos
        broker = _price(broker_sl)
        fill_px = _price(fill_price)
        if broker is not None and fill_px is not None and (
                (fill_px - broker) * d <= fill_px * _EPS_REL
                or (fill_px - broker) * d
                > fill_px * _STOP_DIST_MAX_REL):
            # Size5c: a fresh fill's broker SL on the wrong side
            # of entry (or 99% away) is corrupt geometry, not a
            # trailed stop — it stop-hit the position at entry.
            # Ignore it; the structural stop0 governs.
            broker = None
        if pos.closed:
            # Degenerate geometry (fill through the stop, NaN
            # fill): the broker position is real, so book the
            # safety net — broker-stop stop_hit and set_protection
            # still govern it; R-rules stay off (risk basis 0).
            fill = _pos_fin(fill_price)
            stop_loss = _pos_fin(getattr(request, "stop_loss", None))
            pos.closed = False
            pos.direction = d
            pos.volume = pos.orig_volume = volume
            pos.entry_price = fill if fill is not None else 0.0
            pos.invalidation = stop_loss if stop_loss is not None \
                else pos.entry_price
            pos.stop0 = broker if broker is not None \
                else (stop_loss if stop_loss is not None
                      else pos.entry_price)
            pos.risk_price = 0.0
            pos.no_partial = True
            pos.partial_done = True
        if broker is None:
            broker = _price(pos.stop0)
        pos.is_scalp = getattr(request, "is_scalp", False) is True
        opened = _pos_fin(now)
        pos.opened_at = opened if opened is not None else time.time()
        # Step 18: the declared management horizon + policy ride
        # onto the position — the close record names them, and
        # the policy id must agree with the playbook-derived
        # resolution (asserted in the step-18 acceptance tests).
        pos.management_horizon = management_horizon \
            if isinstance(management_horizon, str) else ""
        pos.management_policy_id = management_policy_id \
            if isinstance(management_policy_id, str) else ""
        zone = None
        if isinstance(entry_zone, (list, tuple)):
            _zone_items = list(list.__iter__(entry_zone)) \
                if isinstance(entry_zone, list) \
                else list(tuple.__iter__(entry_zone))
        else:
            _zone_items = []
        if len(_zone_items) >= 2:
            _zlo, _zhi = _price(_zone_items[0]), _price(_zone_items[1])
            if _zlo is not None and _zhi is not None and _zhi > _zlo:
                zone = (_zlo, _zhi)
        alert_id = getattr(request, "alert_id", "")
        req_playbook = _req_playbook
        _st = _TickState(
            pos=pos, broker_sl=broker,
            playbook=_redact15(playbook)
            if isinstance(playbook, str) else "",
            entry_zone=zone,
            ladder_tiers=(_clean_tiers(ladder_tiers)
                          or (((1e18, 0.0),) if ladder_tiers else ())),
            layers=[Layer(entry=_pos_fin(fill_price) or 0.0,
                          volume=volume,
                          sl=broker if broker is not None
                          else (_pos_fin(pos.stop0) or 0.0),
                          alert_id=_redact15(alert_id)
                          if isinstance(alert_id, str) else "",
                          playbook=_redact15(req_playbook)
                          if isinstance(req_playbook, str)
                          else "")])
        _st.events.append({
            "kind": "open", "ts": float(pos.opened_at),
            "price": _pos_fin(fill_price) or 0.0,
            "broker_sl": broker})
        self._states[tkt] = _st
        if narrative_plan is not None:
            self.attach_narrative_plan(
                tkt, narrative_plan, atr=narrative_atr,
                choch_extreme=narrative_choch_extreme,
                fvg=narrative_fvg)
        return pos

    # --------------------------------------------- narrative plan wiring
    @_locked
    @_pinned16
    def attach_narrative_plan(self, ticket: int, plan: dict, *,
                              atr: float = 0.0,
                              choch_extreme: float | None = None,
                              fvg: dict | None = None) -> bool:
        """Attach a narrative management plan to a tracked position.

        Returns False when the ticket is unknown (never creates a
        phantom position).  The plan is stored as-is; derived
        values (breakeven trigger, partial tiers, trailing step,
        time-stop) are read from it on every tick, so a plan the
        runner updates (e.g. an upgrade) takes effect on the next
        tick without re-attaching.  ``atr`` is the ATR snapshot at
        fill for the trailing step; ``choch_extreme`` / ``fvg``
        are the invalidation context (see
        :meth:`check_narrative_invalidation`).
        """
        st = self._state(ticket)
        if st is None:
            return False
        # Order15c containers: honest mappingproxy/ChainMap
        # plans stand; dissent inside any container refuses.
        if type(plan).__name__ == "mappingproxy":
            plan = dict(plan)
        elif type(plan).__name__ == "ChainMap":
            merged = {}
            for _m in reversed(vars(plan).get("maps") or []):
                if isinstance(_m, dict):
                    merged.update(dict(_m))
            plan = merged
        if not isinstance(plan, dict):
            return False
        if _dissent15(plan):
            return False
        _restore_current16()
        _keys = [_reading15(k) for k in dict.keys(plan)
                 if isinstance(k, str)]
        if _keys and all(k in _STEM15 for k in _keys):
            # Authority/ok claims alone never mint a plan.
            return False
        # Deep copy + canonical keys (exec7c): the shallow
        # copy aliased nested plan dicts — caller mutation
        # after attach rewrote breakeven/tiers mid-trade; a
        # respelled duplicate key shadowed the real one.
        def _deep(value, depth=0):
            if depth > 6:
                return None
            if isinstance(value, dict):
                out = {}
                for k, v in list(dict.items(value))[:128]:
                    if not isinstance(k, str):
                        continue
                    canon = _canon(k)
                    if any(_canon(existing) == canon
                           for existing in out):
                        return None  # ambiguous duplicate
                    out[str.__str__(k)] = _deep(v, depth + 1)
                return out
            if isinstance(value, (list, tuple)):
                items = list(list.__iter__(value)) \
                    if isinstance(value, list) \
                    else list(tuple.__iter__(value))
                return [_deep(v, depth + 1) for v in items[:128]]
            if isinstance(value, str):
                return str.__str__(value)
            num = _fin(value)
            return num if num is not None else value \
                if value is None or isinstance(value, bool) else None

        copied = _deep(plan)
        if copied is None:
            return False
        st.narrative_plan = copied
        st.narrative_atr = _price(atr) or 0.0
        # FVG shape is validated at attach (geo4b): a junk dict
        # stored as-is read as "an FVG exists" at check time
        # while a junk non-dict read as NO FVG — and no-FVG is
        # the choch-alone-invalidates path.  A supplied but
        # unreadable FVG is recorded invalid: it can never
        # confirm mitigation, so invalidation cannot fire off
        # it.  Only an absent FVG (None) is choch-alone.
        if fvg is None:
            fvg_rec = None
        elif isinstance(fvg, dict) \
                and _price(dict.get(fvg, "top")) is not None \
                and _price(dict.get(fvg, "bottom")) is not None \
                and _price(dict.get(fvg, "top")) \
                > _price(dict.get(fvg, "bottom")):
            fvg_rec = {"top": _price(dict.get(fvg, "top")),
                       "bottom": _price(dict.get(fvg, "bottom"))}
        else:
            fvg_rec = {"invalid": True}
        st.narrative_context = {
            "choch_extreme": _price(choch_extreme),
            "fvg": fvg_rec}
        return True

    @_locked
    def narrative_plan(self, ticket: int) -> dict | None:
        """The narrative management plan attached to a position
        (copy), or None when the position runs on TickConfig."""
        st = self._state(ticket)
        if st is None or not isinstance(st.narrative_plan, dict):
            return None
        # Deep copy out (exec7c aliasing, mirror of attach).
        def _deep_out(value, depth=0):
            if depth > 6:
                return None
            if isinstance(value, dict):
                return {k: _deep_out(v, depth + 1)
                        for k, v in list(dict.items(value))[:128]
                        if isinstance(k, str)}
            if isinstance(value, list):
                return [_deep_out(v, depth + 1)
                        for v in list(list.__iter__(value))[:128]]
            return value

        return _redact_deep15(_deep_out(st.narrative_plan))

    @_locked
    def ladder_tiers(self, ticket: int) -> tuple:
        """Slice S1: the declared ladder's partial tiers for a
        position (``(trigger_R, fraction)`` pairs, TP1/TP2),
        or () when the position carries no declared ladder."""
        st = self._state(ticket)
        if st is None:
            return ()
        return tuple(getattr(st, "ladder_tiers", None) or ())

    # --------------------------------------- P3 earned breakeven
    @_locked
    def mark_be_earned(self, ticket: int, via: str) -> bool:
        """Arm breakeven for a position: a funding/structure event
        printed in its favour (or another earner the runner
        names).  The stop itself moves on the next tick via the
        ordinary candidate path — this only records the earning,
        so /status and the journal can say WHY.  False when the
        ticket is unknown or breakeven already happened."""
        st = self._state(ticket)
        if st is None or _is_true(st.breakeven_done):
            return False
        if _forged_via15(via):
            return False
        if not st.be_earned:
            st.be_earned = True
            st.be_earned_by = _redact15(via) \
                if isinstance(via, str) else ""
        return True

    @_locked
    def be_state(self, ticket: int) -> dict:
        st = self._state(ticket)
        if st is None:
            return {}
        return {"earned": _is_true(st.be_earned),
                "by": _redact15(st.be_earned_by),
                "done": _is_true(st.breakeven_done)}

    # --------------------------------------- earned profit-lock
    @_locked
    def mark_pl_earned(self, ticket: int, via: str) -> bool:
        """Arm the earned profit-lock for a position: an
        acceptance close beyond TP1 printed in its favour (the
        runner's bar-close pass names the event).  The lock
        itself fires on the next tick via the ordinary candidate
        path — this only records the earning, so /status and
        the journal can say WHY.  False when the ticket is
        unknown or the lock already happened."""
        st = self._state(ticket)
        if st is None or _is_true(st.pos.profit_lock_done):
            return False
        if _forged_via15(via):
            return False
        if not st.pl_earned:
            st.pl_earned = True
            st.pl_earned_by = _redact15(via) \
                if isinstance(via, str) else ""
        return True

    @_locked
    def pl_state(self, ticket: int) -> dict:
        st = self._state(ticket)
        if st is None:
            return {}
        return {"earned": _is_true(st.pl_earned),
                "by": _redact15(st.pl_earned_by),
                "done": _is_true(st.pos.profit_lock_done)}

    @_locked
    def last_sl_reason(self, ticket: int) -> str:
        """Reason of the last modify_sl applied for this ticket
        ("profit_lock" / "trail" / "breakeven" / "chandelier");
        "" when the stop never moved (the placement stop is
        still the stop) or the ticket is unknown."""
        st = self._state(ticket)
        return _redact15(st.last_sl_reason) \
            if st is not None else ""

    @_locked
    def profit_lock_state(self, ticket: int) -> dict:
        """Profit-lock bookkeeping for the journal path:
        {"done", "zone_cap"} — zone_cap is the last zone-cap
        decision (raw vs capped level, the zone, whether the
        cap suppressed the lock this evaluation) or None."""
        st = self._state(ticket)
        if st is None:
            return {}
        return {"done": _is_true(st.pos.profit_lock_done),
                "zone_cap": (_redact_deep15(
                    dict(st.profit_lock_zone_cap))
                             if st.profit_lock_zone_cap is not None
                             else None)}

    @_locked
    def entry_zone(self, ticket: int) -> tuple | None:
        """The entry zone the position was born from (see
        :meth:`open`), or None when the zone is unknown or the
        ticket is not tracked.  Read-only view for the runner's
        sleeve accounting (zone-consumption checks when a second
        position stacks onto the same parent thesis)."""
        st = self._state(ticket)
        return st.entry_zone if st is not None else None

    @_locked
    def book_external_partial(self, ticket: int,
                              volume: float) -> bool:
        """Book a partial the RUNNER executed outside the tick
        action flow (bar-close management: progress trim, drift
        trim, zone bank, ADR bank, pre-print trim).  Keeps the
        tracked volume honest so tiers/stops stay consistent.
        False when the ticket is unknown.  Volume only — the
        leg's P&L is recorded separately via :meth:`bank_leg`
        (the runner owns pricing/specs, this class owns state).
        """
        st = self._state(ticket)
        # Size8c: exact Decimal volume is honest dress (the
        # sizing path's own shape); a Decimal subclass stays out.
        vol = _pos_fin(float(volume)) \
            if type(volume) is Decimal and volume.is_finite() \
            else _pos_fin(volume)
        current = _pos_fin(st.pos.volume) if st is not None else None
        orig = _pos_fin(st.pos.orig_volume) if st is not None else None
        if st is None or _is_true(st.pos.closed) or vol is None \
                or current is None:
            return False
        if orig is not None:
            current = min(current, orig)
        # Size8c: off-grid/denormal external legs banked a
        # remainder no broker grid holds and re-banked dust
        # against it (apply() already refused this shape; the
        # external seam did not).  A full remainder still banks.
        _step = _volume_step(self.tick_cfg)
        _grid_q = round(vol / _step)
        if vol != current and (_grid_q < 1
                               or abs(_grid_q * _step - vol)
                               > 1e-9):
            return False
        if vol > current:
            # Size5c: an external partial larger than the tracked
            # position is a corrupt claim — capping it closed
            # the whole position on a fabricated bank.
            return False
        cut = vol
        st.pos.volume = max(0.0, current - cut)
        self._reduce_layers(st, cut)
        if st.pos.volume <= 0:
            st.pos.closed = True
        return True

    @_locked
    def bank_leg(self, ticket: int, *, volume: float, price: float,
                 entry: float, stop: float,
                 pnl_money: float | None) -> bool:
        """Record one banked partial leg's realized P&L on the
        position (live MT5 path).  The runner computes the leg
        money (it owns the symbol spec); this only stores it, so
        the full close can report the trade total (banked +
        remainder) and the volume-weighted total R.  False when
        the ticket is unknown or the position is closed — a leg
        on a dead position is never recorded."""
        st = self._state(ticket)
        vol = _volume(volume)
        px, ent, stp = _price(price), _price(entry), _price(stop)
        if st is None or _is_true(st.pos.closed) or None in (vol, px, ent, stp):
            return False
        orig = _pos_fin(st.pos.orig_volume)
        _legs = list(list.__iter__(st.pos.banked_legs)) \
            if isinstance(st.pos.banked_legs, list) else []
        banked_vol = sum(
            v for v in (_pos_fin(dict.get(leg, "volume"))
                        for leg in _legs
                        if isinstance(leg, dict))
            if v is not None)
        if orig is not None and banked_vol + vol > orig + 1e-12:
            # Size5c: banked legs can never exceed the position
            # that existed (a 99-lot leg on 0.10 lots booked).
            return False
        pnl = _fin(pnl_money)  # inf/NaN money = unknown, never summed
        if pnl is not None and abs(pnl) > 1e15:
            pnl = None      # magnitude-corrupt money is unknown
        # Exec7c geometry cap: $1e12 banked on a 0.01-lot leg
        # that moved $1.  Money beyond a 50%-of-entry move on
        # the leg (100 oz/lot, generous) is unknown, never
        # summed into the close total.
        if pnl is not None and abs(pnl) > vol * 100.0 * ent * 0.5:
            pnl = None
        if not isinstance(st.pos.banked_legs, list):
            st.pos.banked_legs = []
        if not isinstance(st.events, list):
            st.events = []
        if _fin(st.pos.banked_pnl) is None \
                and st.pos.banked_pnl is not None:
            st.pos.banked_pnl = None  # corrupt total = unknown
        st.pos.banked_legs.append({
            "volume": vol, "price": px, "entry": ent, "stop": stp,
            "pnl": pnl})
        if pnl is None or st.pos.banked_pnl is None:
            # One unknown leg makes the banked total unknown.
            st.pos.banked_pnl = None
        else:
            total = st.pos.banked_pnl + pnl
            # Overflow to inf is an unknown total, never a sum
            # the close book can spend (book4b audit).
            st.pos.banked_pnl = total if math.isfinite(total) \
                else None
        st.events.append({
            "kind": "partial", "ts": time.time(),
            "price": px, "volume": vol})
        return True

    @_locked
    def check_narrative_invalidation(self, ticket: int, price: float,
                                     *, fvg_mitigated: bool = False) -> bool:
        """Tick-level narrative invalidation query for the runner.

        True when price is back through the CHoCH extreme AND the
        confirm FVG is mitigated — both required, one alone is
        noise (mirrors ``live/management.py``).  With no FVG
        recorded (e.g. a breakout-stop entry) the CHoCH break
        alone invalidates.  False when no narrative plan is
        attached or no CHoCH extreme was recorded.  Query only:
        the runner decides the exit — this never closes anything.
        """
        st = self._state(ticket)
        if st is None or st.narrative_plan is None:
            return False
        choch = _price(st.narrative_context.get("choch_extreme"))
        price = _price(price)
        entry = _price(st.pos.entry_price)
        if choch is None or price is None or entry is None:
            return False
        d = _direction(st.pos.direction)
        # Side check (geo4b): a CHoCH extreme far on the
        # FAVOURABLE side of entry (long 110 vs entry 100,
        # 2R away) read price at entry as "through" and
        # invalidated the trade at its fill — that level is
        # not this trade's invalidation extreme.  An extreme
        # within 1R favourable is the retest-level shape the
        # management runtime pins; adverse always qualifies.
        risk = _pos_fin(st.pos.risk_price)
        if d is None or (risk is not None
                         and (choch - entry) * d > risk) \
                or (risk is None
                    and (entry - choch) * d <= entry * _EPS_REL):
            return False
        through = (d == 1 and price < choch) or \
            (d == -1 and price > choch)
        if not through:
            return False
        fvg = st.narrative_context.get("fvg")
        if fvg is None:
            return True
        if not isinstance(fvg, dict) or fvg.get("invalid") is True:
            return False
        # is-True identity (geo4b): fvg_mitigated="false" is a
        # truthy string and confirmed mitigation nobody measured.
        return fvg_mitigated is True

    @staticmethod
    def _narrative_tiers(plan: dict) -> tuple[tuple[float, float], ...]:
        """Partial tiers from a narrative plan: (TP_R, fraction)
        per TP with a price and a positive fraction.  TP3 None
        (opposing GREEN, exit all at TP2) is skipped — the TP2
        fraction already includes the runner there."""
        if not isinstance(plan, dict):
            return ()
        return _clean_tiers(
            (_plan_get(plan, f"{key}r"), _plan_get(plan, f"{key}pct"))
            for key in ("tp1", "tp2", "tp3"))

    @_locked
    def adopt(self, *, ticket: int, symbol: str, direction: int,
              volume: float, entry_price: float, sl: float | None,
              entry_bar: int | None = None, alert_id: str = "",
              tp: float | None = None,
              playbook: str = "") -> TrackedPosition:
        """Track a position the broker already holds (restart sync).

        It gets breakeven + trailing + stop — but NO partial
        (there is no target book to bank against; the broker TP,
        when it sits ahead of entry, rides as the single target
        so the close classifier and drift check read broker
        truth).  Its live SL is taken as both invalidation and
        stop0 (buffer 0).  ``playbook`` is the identity recovered
        from the alert_id — management rules keyed on it
        (fixed-bracket, earned profit-lock) must survive restart.

        Age is UNKNOWN at adoption: ``entry_bar=None`` records
        the -1 sentinel and the time stop counts closes from
        adoption (``bars_held``) — never index difference
        against a fabricated bar 0, which timed every adopted
        position out on the first H1 close (adoption lane).
        A caller that knows the current frame index passes it
        and the horizon runs from adoption either way.

        Degenerate broker rows never become tracked geometry
        (resume lane): non-finite / non-positive volume or entry
        raises ValueError for the caller to journal and skip; a
        non-finite or zero SL is no stop at all (None), never a
        risk denominator.  An SL beyond entry is a profit-locked
        trailed stop — legitimate, kept.
        """
        # Strict broker-row validation (mgmt2 lane): bool/str/None
        # geometry is absent, never coerced — float(None) used to
        # raise TypeError past reconcile's ValueError journal-and-
        # skip, and bool volume/direction tracked as 1.
        tkt = _ticket(ticket)
        _existing = self._states.get(tkt) \
            if tkt is not None else None
        if _existing is not None and not _is_true(
                _existing.pos.closed):
            # Duplicate ticket: refuse, never overwrite live
            # management with a second adoption.  Named.
            self.last_duplicate_open = {
                "ticket": tkt,
                "reason": "duplicate adopt refused: ticket already "
                          "tracked, live management kept"}
            return _existing.pos
        # Order9b: a CLOSED tracked state on a reused ticket is
        # stale slot state, not a duplicate — returning it left
        # the new broker position tracked as the dead trade
        # (closed, opposite identity) and unmanaged.  It is
        # replaced below once the new row validates; a junk
        # row still raises and the closed record stands.
        vol, entry = _volume(volume), _price(entry_price)
        bar = -1 if entry_bar is None else _integral(entry_bar)
        _gold_foreign = isinstance(symbol, str) and entry \
            is not None and entry < 100.0 and bool(
                re.fullmatch(
                    r"XAUUSD([A-Za-z]|[._-][A-Za-z0-9]{1,3})?",
                    str.__str__(symbol)))
        if _gold_foreign or tkt is None or tkt >= 2 ** 63 \
                or _direction(direction) is None \
                or vol is None or entry is None \
                or not _symbol_ok(symbol) \
                or bar is None or bar < -1 or bar > 10 ** 7:
            # entry_bar inf used to raise OverflowError past the
            # ValueError journal-and-skip contract; str/True were
            # coerced into a fabricated age.  Geo4b: entry/volume
            # outside the executor envelope (1e308 lots, a
            # 1e-300 price universe) is the same corrupt row.
            # Bounded message (exec12c): a huge-int ticket
            # printed 400 digits into every journal/log line.
            raise ValueError(
                "degenerate adopted position "
                f"ticket={str(ticket)[:24]} "
                f"direction={str(direction)[:24]} "
                f"volume={str(volume)[:24]} "
                f"entry={str(entry_price)[:24]} "
                f"entry_bar={str(entry_bar)[:24]}")
        volume, entry_price = vol, entry
        # Junk SL/TP is no stop/target at all, never a crash.
        # Geo4b envelope: sl=1e308 governed as a real stop —
        # instant stop_hit at entry, risk basis 1e308.  An
        # adverse stop >50% from entry is likewise corrupt
        # (naked + protection lane, never a fiction basis); a
        # profit-locked stop beyond entry stays legitimate.
        sl = _price(sl)
        if sl is not None and (entry_price - sl) * direction \
                > entry_price * _STOP_DIST_MAX_REL:
            sl = None
        if sl is not None and (
                (sl - entry_price) * direction
                > entry_price * _STOP_DIST_MAX_REL
                or 0 < (sl - entry_price) * direction
                <= entry_price * _EPS_REL):
            # Exec6c: a favourable SL >50% past entry (or an
            # epsilon past it) stop-hit the adoption at its
            # first tick at a fabricated level.  Naked +
            # protection lane, never a fiction stop.
            sl = None
        tp = _price(tp)
        targets: tuple[float, ...] = ()
        if tp is not None and direction * (tp - entry_price) \
                > entry_price * _EPS_REL:
            targets = (tp,)
        alert_id = _redact15(alert_id) \
            if isinstance(alert_id, str) else ""
        playbook = _redact15(playbook) \
            if isinstance(playbook, str) else ""
        direction = _direction(direction)
        symbol = str.__str__(symbol)
        # Epsilon stop distance (geo4b): the broker stop still
        # safety-nets, but it is no R denominator — risk 0
        # keeps R-rules off instead of inflating them ~1e8x.
        risk = abs(entry_price - sl) if sl is not None else 0.0
        if risk <= entry_price * _EPS_REL:
            risk = 0.0
        pos = TrackedPosition(
            ticket=tkt, symbol=symbol, direction=direction,
            volume=volume, orig_volume=volume, entry_price=entry_price,
            signal_bar=bar, entry_bar=bar,
            invalidation=sl if sl is not None else entry_price,
            stop0=sl if sl is not None else entry_price,
            risk_price=risk,
            alert_id=alert_id, targets=targets, partial_price=None,
            partial_done=True, no_partial=True)
        self._states[tkt] = _TickState(
            pos=pos, broker_sl=sl, playbook=playbook,
            layers=[Layer(entry=entry_price, volume=volume,
                          sl=sl if sl is not None else entry_price,
                          alert_id=alert_id, playbook=playbook)])
        return pos

    @_locked
    def protection_refusal(self, ticket: int) -> str:
        """Named reason the last set_protection leg was refused
        for this ticket ("" when none).  Order4c: refusals are
        named, never a silent False / dropped leg."""
        tkt = _ticket(ticket)
        if tkt is None:
            return ""
        return self._protection_refusals.get(tkt, "")

    @_locked
    def set_protection(self, ticket: int, *, sl: float,
                       tp: float | None = None) -> bool:
        """Book broker-confirmed protective geometry onto a tracked
        position (manual-adoption lane): a naked adoption carried
        invalidation=entry / risk_price=0, so tick rules could not
        manage it.  Only called after the broker accepted the
        modify — never optimistically.  An existing stop is never
        widened here: a proposed SL further from entry than the
        current broker SL is refused."""
        tkt = _ticket(ticket)
        st = self._state(ticket)
        new_sl = _price(sl)
        new_tp = _price(tp) if tp is not None else None
        if st is None or new_sl is None \
                or (tp is not None and new_tp is None):
            # sl None raised TypeError, sl True booked a 1.0 stop
            # on a naked-recorded position, str was coerced.
            if tkt is not None:
                self._protection_refusals[tkt] = (
                    "set_protection refused: untracked ticket or "
                    f"junk geometry sl={sl!r} tp={tp!r}")
            return False
        pos = st.pos
        d = _direction(pos.direction)
        entry = _price(pos.entry_price)
        if d is None or entry is None or _is_true(pos.closed):
            self._protection_refusals[tkt] = (
                "set_protection refused: position closed or "
                "direction/entry corrupt")
            return False
        adverse = (entry - new_sl) * d
        # Never widen against the EFFECTIVE stop: the TIGHTEST
        # of broker / trail / structural governs (order4c — a
        # loose broker record 96 beside a profit-lock trail 105
        # used to let 100 through, widening the real stop).
        # A naked adoption (no broker stop, no trail, stop0 ==
        # entry placeholder, risk 0) has no stop to widen.
        broker = _price(st.broker_sl)
        trail = _price(pos.trail_level)
        stop0 = _price(pos.stop0)
        risk = _pos_fin(pos.risk_price)
        stops = [x for x in (broker, trail) if x is not None]
        if stop0 is not None and (risk is not None
                                  or stop0 != entry):
            stops.append(stop0)
        current = (max(stops) if d == 1 else min(stops)) \
            if stops else None
        if current is not None and (
                (d == 1 and new_sl < current)
                or (d == -1 and new_sl > current)):
            self._protection_refusals[tkt] = (
                f"set_protection refused: sl {new_sl} would widen "
                f"the effective stop {current}")
            return False
        # Epsilon/magnitude geometry (geo4b): sl == entry booked
        # risk 0 with a broker stop at entry (instant stop_hit
        # on the entry tick); sl=1e308 booked a 1e308 R basis;
        # an adverse stop >50% from entry is corrupt, not
        # protection.  A profit-locked stop beyond entry (the
        # tightening case) stays legitimate.  Judged after the
        # widen check so a widening refusal names the widen.
        if abs(entry - new_sl) <= entry * _EPS_REL \
                or adverse > entry * _STOP_DIST_MAX_REL:
            self._protection_refusals[tkt] = (
                f"set_protection refused: sl {new_sl} is "
                f"epsilon-close to / implausibly far from "
                f"entry {entry}")
            return False
        if current is None and adverse <= entry * _EPS_REL:
            # Establishing protection on a naked position: the
            # stop must sit on the adverse side — a beyond-entry
            # "stop" would mint a wrong-side R basis.
            self._protection_refusals[tkt] = (
                f"set_protection refused: sl {new_sl} is "
                f"wrong-side of entry {entry} for a naked "
                f"position")
            return False
        # Wrong-side legs are refused and NAMED, never silently
        # dropped: a TP behind entry never books, an SL beyond
        # the first target is nonsense geometry.  A refused TP
        # leg does not block the SL leg.
        refusal = ""
        if new_tp is not None and (
                d * (new_tp - entry) <= entry * _EPS_REL
                or d * (new_tp - entry) > entry):
            refusal = (f"set_protection tp leg refused: tp "
                       f"{new_tp} is wrong-side of / epsilon-close "
                       f"to / implausibly far from entry {entry}")
            new_tp = None
        targets = tuple(t for t in _clean_targets(pos.targets)
                        if _price(t) is not None)
        if new_tp is not None:
            targets = (new_tp,)
        if targets and d * (new_sl - targets[0]) > 0:
            self._protection_refusals[tkt] = (
                f"set_protection refused: sl {new_sl} is "
                f"wrong-side beyond target {targets[0]}")
            return False
        # No R-basis rewrite (geo4b): tightening an existing
        # stop (95 -> 97) rewrote invalidation/stop0/risk_price,
        # so every later R (best_r, tiers, lock) denominated on
        # the tightened distance — the trade's measured risk
        # changed because management moved.  The basis is
        # established ONLY on a naked position (no current
        # stop); otherwise only the broker record + trail move.
        if current is None:
            pos.invalidation = new_sl
            pos.stop0 = new_sl
            pos.risk_price = abs(entry - new_sl)
        st.broker_sl = new_sl
        if trail is None or (d == 1 and new_sl > trail) \
                or (d == -1 and new_sl < trail):
            pos.trail_level = new_sl
        if type(st.layers) is list and st.layers:
            # Only the BASE layer's stop is the broker SL; added
            # layers keep their own engine-side stops (order4c:
            # overwriting every layer destroyed their stops).
            base = st.layers[0]
            if isinstance(base, Layer):
                base.sl = new_sl
        if new_tp is not None:
            pos.targets = (new_tp,)
        if refusal:
            self._protection_refusals[tkt] = refusal
        else:
            self._protection_refusals.pop(tkt, None)
        return True

    @_locked
    def remove(self, ticket: int) -> None:
        tkt = _ticket(ticket)
        if tkt is not None:
            self._states.pop(tkt, None)

    # ------------------------------------------- broker-aware SL moves
    @_locked
    def mark_broker_gone(self, ticket: int) -> bool:
        """Stand a ticket down: the broker reports no such position.

        True when the ticket was tracked and not already stood
        down.  The state itself stays so _reconcile can book the
        broker_closed close on its normal cadence — only further
        management actions stop.
        """
        st = self._state(ticket)
        if st is None or _is_true(st.sl_gone):
            return False
        st.sl_gone = True
        return True

    @_locked
    def note_sl_failure(self, ticket: int, reason: str,
                        level: float) -> bool:
        """Record one failed modify_sl.  Returns True when the
        (reason, level) window is exhausted and the level is
        blocked until the runner re-opens the window (quote went
        side-invalid) or a success clears it."""
        st = self._state(ticket)
        lvl = _pos_fin(level)
        if st is None or lvl is None:
            return False
        if not isinstance(st.sl_failures, dict):
            st.sl_failures = {}
        self._recanon_sl_failures(st)
        # Canonical reason (exec7c): a respelled reason opened
        # a fresh failure window — unbounded invalid-stops spam.
        # Order15c: encoded dress decodes in _canon and a
        # secret in the reason is never stored in the key.
        key = (_canon(_redact15(reason)
                      if isinstance(reason, str) else reason),
               lvl)
        count = _integral(dict.get(st.sl_failures, key))
        st.sl_failures[key] = (count if count is not None
                               and count >= 0 else 0) + 1
        return st.sl_failures[key] >= SL_MAX_FAILURES_PER_WINDOW

    @staticmethod
    def _recanon_sl_failures(st) -> None:
        if not isinstance(st.sl_failures, dict):
            st.sl_failures = {}
            return
        clean = {}
        for key, v in list(dict.items(st.sl_failures)):
            if not (isinstance(key, tuple) and len(key) == 2):
                continue
            lvl = _pos_fin(key[1])
            if lvl is None:
                continue
            canon = (_canon(_redact15(key[0])
                            if isinstance(key[0], str)
                            else key[0]), lvl)
            count = _integral(v)
            val = count if count is not None and count >= 0 else 0
            clean[canon] = max(clean.get(canon, 0), val)
        st.sl_failures = clean

    def _sl_blocked(self, ticket: int, reason: str,
                    level: float) -> bool:
        st = self._state(ticket)
        lvl = _pos_fin(level)
        if st is None or lvl is None:
            return False
        self._recanon_sl_failures(st)
        count = _integral(dict.get(
            st.sl_failures, (_canon(
                _redact15(reason)
                if isinstance(reason, str) else reason), lvl)))
        return count is not None and count >= SL_MAX_FAILURES_PER_WINDOW

    @_locked
    def sl_blocked(self, ticket: int, reason: str,
                   level: float) -> bool:
        """Public read of the failure window (the runner checks it
        before submitting, belt-and-braces over on_tick's skip)."""
        return self._sl_blocked(ticket, reason, level)

    @_locked
    def reset_sl_window(self, ticket: int, reason: str,
                        level: float) -> None:
        """Close the failure window for (reason, level): the quote
        went side-invalid, so the next side-valid window starts
        with a fresh failure budget."""
        st = self._state(ticket)
        lvl = _pos_fin(level)
        if st is not None and lvl is not None:
            self._recanon_sl_failures(st)
            st.sl_failures.pop((_canon(
                _redact15(reason)
                if isinstance(reason, str) else reason),
                lvl), None)

    @_locked
    def tickets(self) -> list[int]:
        return list(self._states)

    @_locked
    def position(self, ticket: int) -> TrackedPosition | None:
        st = self._state(ticket)
        return st.pos if st is not None else None

    @_locked
    def lifecycle_events(self, ticket: int) -> list[dict]:
        """The position's executed lifecycle, in order (open /
        stop modifications / partial legs), as recorded at the
        booking seams. Empty for an unknown ticket — the chart
        layer treats that as "no lifecycle recorded", never as
        license to reconstruct one from prices."""
        st = self._state(ticket)
        if st is None or not isinstance(st.events, list):
            return []
        return [_redact_deep15(dict(ev))
                for ev in st.events if isinstance(ev, dict)]

    @_locked
    def effective_stop(self, ticket: int) -> float | None:
        """SL actually governing the position (broker SL if moved,
        else the stepper's active stop).  None when untracked."""
        st = self._state(ticket)
        if st is None:
            return None
        return _price(st.effective_stop)

    @_locked
    def is_fixed_bracket(self, ticket: int) -> bool:
        """Step 13: True when this position's playbook rides a
        fixed bracket (no post-entry stop tightening).  Runner
        paths that move stops outside ``on_tick`` (news pre-print
        breakeven, layer-fill rolls) consult this BEFORE touching
        the broker stop."""
        st = self._state(ticket)
        return st is not None and _pb(st.playbook) in _playbooks(
            getattr(self.tick_cfg, "fixed_bracket_playbooks", ()))

    @_locked
    def note_external_stop(self, ticket: int,
                           level: float | None) -> bool:
        """Record a broker-side stop change the ENGINE did not
        make (§3.11 reconcile drift): ``broker_sl`` is defined as
        the SL actually on the broker, so when reconcile finds
        the broker holding a different stop (or none), the record
        follows the broker — a ledger correction, never an order:
        nothing is sent, no management state beyond the stop
        record changes, and step 13 is untouched (``apply`` still
        refuses to book ENGINE modifies for fixed-bracket
        playbooks; this seam exists precisely because an external
        move is not an engine modify).  The close classifier will
        name a later stop exit "external" — the truthful label
        for a stop whose last move was not the engine's.
        Returns False when the ticket is untracked."""
        st = self._state(ticket)
        if st is None:
            return False
        lvl = _price(level)
        if level is not None and lvl is None:
            # Junk level (NaN/inf/negative) is not a removal —
            # booking it as one erased the broker-stop record.
            return False
        _d = _direction(getattr(st.pos, "direction", None))
        _entry = _price(getattr(st.pos, "entry_price", None))
        if lvl is not None and _d is not None and _entry is not None \
                and abs(lvl - _entry) > _entry * _STOP_DIST_MAX_REL:
            # Exec6c: an external level >50% from entry is
            # corrupt evidence, not broker truth to record.
            return False
        st.broker_sl = lvl
        st.last_sl_reason = "external"
        if lvl is not None:
            if not isinstance(st.events, list):
                st.events = []
            st.events.append({
                "kind": "sl", "ts": time.time(),
                "level": lvl, "reason": "external"})
        return True

    # ---------------------------------------------------------------- layers
    @_locked
    def layers(self, ticket: int) -> list[Layer]:
        """Entry legs of a position (base first).  Deep-ish copy
        (order4c: the list copy shared the Layer objects, so a
        caller mutating a returned layer rewrote live stops) —
        mutate via add_layer / apply only."""
        st = self._state(ticket)
        # Order7c: exact list only — a list subclass dying
        # mid-iteration crashed the layer decision unnamed;
        # a corrupt container reads as no book, and the
        # volume-sum checks downstream name the disagreement.
        if st is None or type(st.layers) is not list:
            return []
        out = []
        for layer in list(st.layers):
            if isinstance(layer, Layer):
                try:
                    out.append(Layer(
                        entry=layer.entry, volume=layer.volume,
                        sl=layer.sl, alert_id=layer.alert_id,
                        playbook=layer.playbook))
                except Exception:  # noqa: BLE001,S112 - dying leg
                    # Order7c: a leg whose fields raise reads
                    # absent; the sum checks name the gap.
                    continue
            # Order5c: a non-Layer entry is a corrupt book, not a
            # leg — returning it shared let callers mutate/trim
            # volume nobody booked.  It reads absent; the volume
            # sum checks downstream name the disagreement.
        return out

    @staticmethod
    def _layer_book_sum(st: _TickState) -> float | None:
        """Sum of layer volumes, or None when the book is corrupt
        (order5c): non-Layer legs, junk entry/stop/volume, or a
        zero-volume added leg.  The base leg may sit at zero
        after banking; added legs may not."""
        if not type(st.layers) is list or not st.layers:
            return None
        total = 0.0
        for i, layer in enumerate(list(st.layers)):
            try:
                fields = (layer.entry, layer.sl, layer.alert_id,
                          layer.playbook, layer.volume) \
                    if isinstance(layer, Layer) else None
            except Exception:  # noqa: BLE001 - dying leg
                return None
            if fields is None \
                    or _price(fields[0]) is None \
                    or _price(fields[1]) is None \
                    or not isinstance(fields[2], str) \
                    or not isinstance(fields[3], str):
                return None
            vol = _fin(fields[4])
            if vol is None or vol < 0 or vol > _VOLUME_MAX \
                    or (i > 0 and vol <= 0):
                return None
            total += vol
        return total if math.isfinite(total) else None

    @staticmethod
    def _reduce_layers(st: _TickState, volume: float) -> None:
        """Shrink the layer book by a banked partial (order4c:
        layer volumes never reduced, so layer_stop/trim closed
        volume the position no longer held).  LIFO: the newest
        leg banks first, the base leg (identity/entry/risk
        anchor) shrinks last.  Sum of layers tracks pos.volume."""
        if not type(st.layers) is list:
            return
        # Order5c: junk cut volume never wipes the book — NaN
        # made min(vol, NaN) return vol for every leg, True cut
        # a full lot, a string raised.  The cut is also capped
        # at the book itself.
        left = _pos_fin(volume)
        if left is None:
            return
        book = TickManager._layer_book_sum(st)
        if book is not None:
            left = min(left, book)
        for layer in reversed(st.layers):
            if left <= 0:
                break
            vol = _pos_fin(getattr(layer, "volume", None))
            if vol is None:
                continue
            cut = min(vol, left)
            layer.volume = vol - cut
            left -= cut
        # Fully-banked added legs leave the book; the base leg
        # record stays even at zero (position identity).
        st.layers = [ly for i, ly in enumerate(st.layers)
                     if i == 0
                     or (_pos_fin(getattr(ly, "volume", None))
                         or 0.0) > 0]

    @_locked
    def add_layer(self, ticket: int, *, entry: float, volume: float,
                  sl: float, alert_id: str = "",
                  playbook: str = "") -> Layer | None:
        """Append an added layer after its fill.  The position's
        tracked volume grows by the layer; management (breakeven /
        trail / partial) keeps keying off the BASE entry + risk."""
        st = self._state(ticket)
        ent, vol, stop = _price(entry), _volume(volume), _price(sl)
        d = _direction(st.pos.direction) if st is not None else None
        current = _pos_fin(st.pos.volume) if st is not None else None
        orig = _pos_fin(st.pos.orig_volume) if st is not None else None
        book = self._layer_book_sum(st) if st is not None else None
        if st is None or _is_true(st.pos.closed) or None in (ent, vol, stop) \
                or d is None or current is None or orig is None \
                or book is None \
                or abs(book - current) > 1e-6 \
                or current > orig + 1e-6 \
                or d * (ent - stop) <= ent * _EPS_REL \
                or d * (ent - stop) > ent * _STOP_DIST_MAX_REL \
                or current + vol > _VOLUME_MAX \
                or orig + vol > _VOLUME_MAX \
                or not math.isfinite(current + vol) \
                or not math.isfinite(orig + vol):
            # Degenerate layer (negative/NaN volume poisoned the
            # tracked volume; wrong-side SL layer-stopped on the
            # next tick; overflow to inf volume made on_tick
            # return [] through the stop) never joins.  Order5c:
            # neither does a layer onto a corrupt book — a NaN
            # base volume or a book sum disagreeing with the
            # tracked volume buried the disagreement under new
            # risk.
            return None
        alert = _redact15(alert_id).strip() \
            if isinstance(alert_id, str) else ""
        if alert and layer_identity(alert):
            # Dedupe by alert id (order4c): re-booking the same
            # layer fill doubled volume.  Added layers only —
            # a layer may legitimately share the base alert id.
            # Whitespace variants are the same identity (order5c);
            # order6c: case/zero-width/integral-float respellings
            # are too (layer_identity).
            for existing in st.layers[1:]:
                if isinstance(existing, Layer) \
                        and layer_identity(existing.alert_id) \
                        == layer_identity(alert):
                    # Copy, never the live book object (order6c:
                    # mutating the returned layer rewrote the
                    # booked volume/stop, the layers() aliasing
                    # shape through the add seam).
                    return Layer(entry=existing.entry,
                                 volume=existing.volume,
                                 sl=existing.sl,
                                 alert_id=existing.alert_id,
                                 playbook=existing.playbook)
        layer = Layer(entry=ent, volume=vol, sl=stop,
                      alert_id=alert,
                      playbook=_redact15(playbook)
                      if isinstance(playbook, str) else "")
        st.layers.append(layer)
        st.pos.volume = current + vol
        st.pos.orig_volume = orig + vol
        return Layer(entry=layer.entry, volume=layer.volume,
                     sl=layer.sl, alert_id=layer.alert_id,
                     playbook=layer.playbook)

    @_locked
    def close_top_layer(self, ticket: int) -> TickAction | None:
        """Manual trim: close the most recent added layer early while
        the base rides.  Returns the action for the caller to execute
        (``apply`` commits it).  None when there is no added layer."""
        st = self._state(ticket)
        if st is None or _is_true(st.pos.closed) \
                or not type(st.layers) is list \
                or len(st.layers) <= 1:
            return None
        top = st.layers[-1]
        vol = _volume(getattr(top, "volume", None)) \
            if isinstance(top, Layer) else None
        lvl = _price(getattr(top, "sl", None))
        current = _pos_fin(st.pos.volume)
        orig = _pos_fin(st.pos.orig_volume)
        book = self._layer_book_sum(st)
        if vol is None or lvl is None or current is None \
                or orig is None or book is None \
                or abs(book - current) > 1e-6 \
                or vol >= current or vol > orig:
            # Order5c: a mutated top volume (50 lots on a
            # 1.5-lot position, or exactly the whole position)
            # trimmed the base away with the layer.  Trim is
            # the top leg only, strictly inside the position,
            # on a book that sums to the tracked volume.
            return None
        return TickAction(
            "trim", level=lvl, volume=vol, reason="trim",
            alert_id=str.__str__(top.alert_id)
            if isinstance(top.alert_id, str) else "",
            action_id=self._issue_layer_action(ticket, top))

    def _issue_layer_action(self, ticket, layer) -> int:
        """Order10c: mint the token binding an issued
        trim/layer-stop to the exact layer object.  Object
        identity alone (order9c) let a copied/rebuilt action
        pop the next identical layer, and an issued action
        whose layer left by another path popped an identical
        replacement.  The registry is capped; a pruned token
        reads stale (fail-closed, a fresh action reissues)."""
        seq = getattr(self, "_layer_action_seq", 0)
        seq = seq + 1 if type(seq) is int and seq >= 0 else 1
        self._layer_action_seq = seq
        registry = getattr(self, "_issued_layer_actions", None)
        if type(registry) is not dict:
            registry = self._issued_layer_actions = {}
        dict.__setitem__(registry, seq, (ticket, layer))
        while dict.__len__(registry) > 512:
            dict.pop(registry, next(iter(dict.keys(registry))))
        return seq

    def _layer_action_stale(self, ticket, action, layer) -> bool:
        """True when an issued action does not name THIS layer
        object on THIS ticket (copied after consumption, its
        layer already popped/replaced, or a forged token).
        Legacy/manual actions (action_id 0) keep the geometry
        path their callers already validate."""
        aid = getattr(action, "action_id", 0)
        if type(aid) is not int or aid == 0:
            return False
        registry = getattr(self, "_issued_layer_actions", None)
        entry = dict.get(registry, aid) \
            if type(registry) is dict else None
        return entry is None or entry[0] != ticket \
            or entry[1] is not layer

    def _layer_action_consumed(self, action) -> bool:
        """Order9c/10c: one issued trim/layer-stop action pops
        ONE layer.  Identical empty-alert layers share volume,
        stop and identity, so geometry matching alone let a
        stale re-apply pop the next layer the broker never
        closed.  Consumed actions are remembered by object
        identity AND issued token (a copy/rebuild of the same
        action is the same instruction, never a fresh one)."""
        consumed = getattr(self, "_consumed_layer_actions", None)
        if type(consumed) is list and any(
                held is action for held in consumed):
            return True
        aid = getattr(action, "action_id", 0)
        ids = getattr(self, "_consumed_layer_action_ids", None)
        return type(aid) is int and aid != 0 \
            and type(ids) is list and aid in ids

    def _consume_layer_action(self, action) -> None:
        consumed = getattr(self, "_consumed_layer_actions", None)
        if type(consumed) is not list:
            consumed = self._consumed_layer_actions = []
        consumed.append(action)
        del consumed[:-256]
        aid = getattr(action, "action_id", 0)
        if type(aid) is int and aid != 0:
            ids = getattr(
                self, "_consumed_layer_action_ids", None)
            if type(ids) is not list:
                ids = self._consumed_layer_action_ids = []
            ids.append(aid)
            del ids[:-512]

    # ------------------------------------------------------------ per tick
    @_locked
    def on_tick(self, ticket: int, price: float,
                now: float | None = None) -> list[TickAction]:
        """Actions this tick demands (decide; caller executes + applies).

        Order mirrors the stepper's conservative ordering: stops
        first, then the partial, then SL-tightening moves.  At most
        one SL move is emitted per tick — it is the TIGHTEST
        candidate (breakeven / profit-lock / R-trail / Chandelier)
        that improves on the current stop.
        """
        st = self._state(ticket)
        if st is None:
            return []
        pos = st.pos
        # Size5c: envelope price — a 1e9 / 1e-9 tick banked a
        # partial and minted a trail / stop_hit at entry.
        price = _price(price)
        d = _direction(getattr(pos, "direction", None))
        if price is None or _is_true(pos.closed) or _is_true(st.sl_gone) or d is None:
            return []
        # Broker-stop safety net FIRST (exec3 audit): guard
        # ordering used to lose it — entry NaN with broker_sl
        # 89.5 and tick 80 returned [] through the stop, and a
        # str broker_sl raised.  A junk broker_sl is absent; the
        # structural stop below still nets.
        broker = _price(st.broker_sl)
        _orig0 = _pos_fin(pos.orig_volume)
        net_volume = min(_pos_fin(pos.volume) or 0.0,
                         _orig0 if _orig0 is not None else _VOLUME_MAX,
                         _VOLUME_MAX)
        if broker is not None and ((d == 1 and price <= broker)
                                   or (d == -1 and price >= broker)):
            return [TickAction("stop_hit", level=broker,
                                volume=net_volume, reason="stop")]
        entry = _price(pos.entry_price)
        volume = _pos_fin(pos.volume)
        orig = _pos_fin(pos.orig_volume)
        invalidation = _price(pos.invalidation)
        stop = _price(st.effective_stop)
        if None in (entry, volume, orig, invalidation, stop):
            # Degenerate tracked geometry = absent read beyond
            # the safety net: no partial/SL move is fabricated.
            return []
        # Size5c: tracked volume never exceeds orig (a mutated
        # 10.0 on a 0.10 position dispatched a 10-lot stop_hit),
        # and a tick >50% from entry is a corrupt print — the
        # broker SL, not this tick, owns a real gap that size.
        volume = min(volume, orig, _VOLUME_MAX)
        if (price - entry) * d >= entry * _STOP_DIST_MAX_REL:
            # Exactly half the entry favourable is foreign
            # scale too (exec9c: a 1850 tick on a 3700 short
            # minted a chandelier lock at fabricated R).
            # Favourable corrupt print only: an adverse gap
            # through the stop already netted above and must
            # never be silenced by this guard.
            return []
        pos.closed = False
        pos.no_partial = _is_true(pos.no_partial)
        pos.partial_done = _is_true(pos.partial_done)
        pos.profit_lock_done = _is_true(pos.profit_lock_done)
        st.breakeven_done = _is_true(st.breakeven_done)
        st.be_earned = _is_true(st.be_earned)
        st.pl_earned = _is_true(st.pl_earned)
        risk = _pos_fin(pos.risk_price)
        if risk is not None and (risk <= entry * _EPS_REL
                                 or risk > entry
                                 or risk < abs(entry - _price(
                                     pos.stop0) or entry)
                                 * (1.0 - 1e-6)):
            # Epsilon/magnitude/incoherent R basis (geo4b/
            # exec7c: risk 0.02 against a 5.0 stop minted
            # best_r=25 and a trail off a 0.5% move): R-rules
            # off, broker net above already governed.  The
            # structural stop still nets below.
            if (d == 1 and price <= stop) \
                    or (d == -1 and price >= stop):
                _net_vol = min(volume, orig, _VOLUME_MAX)
                return [TickAction("stop_hit", level=stop,
                                   volume=_net_vol, reason="stop")]
            risk = None
        if risk is None:
            # Zero/unknown risk basis (adopted naked, or SL
            # exactly at entry): R-rules cannot run and a naked
            # position never fabricates a stop_hit at the entry
            # placeholder — the protection lane owns placing its
            # geometry (mgmt2 lane).  The broker net above has
            # already had its chance.
            return []
        # Clean corrupt excursion/state fields before any use:
        # best_r=inf fabricated a partial + profit-lock, worst_r
        # =inf panicked, str fields raised TypeError, best_r=NaN
        # disabled tiers forever.  Junk reads as absent/0.
        best_r = _fin(pos.best_r)
        _max_r = entry * _STOP_DIST_MAX_REL / risk
        pos.best_r = best_r if best_r is not None \
            and 0 < best_r <= _max_r else 0.0
        worst_r = _fin(pos.worst_r)
        pos.worst_r = worst_r if worst_r is not None \
            and 0 < worst_r <= _max_r else 0.0
        atr = _fin(pos.atr)
        # Exec6c: epsilon ATR (1e-9) made panic severity
        # astronomical on a 0.1R dip and glued the Chandelier
        # to the best price.  Sub-quote-precision ATR is
        # unknown ATR.
        pos.atr = atr if atr is not None \
            and entry * _EPS_REL < atr <= entry else 0.0
        pos.targets = tuple(t for t in _clean_targets(pos.targets)
                            if _price(t) is not None)
        _pp = _price(pos.partial_price)
        # Size5c: wrong-side partial price was crossed at entry.
        pos.partial_price = _pp if _pp is not None \
            and (_pp - entry) * d > 0 else None
        pos.trail_level = _price(pos.trail_level)
        pos.entry_price, pos.volume, pos.orig_volume = entry, volume, orig
        pos.invalidation, pos.risk_price = invalidation, risk
        tiers_done = _integral(pos.tiers_done)
        tiers_blocked = tiers_done is None or tiers_done < 0
        ex = self.exits
        tcfg = self.tick_cfg

        # Failure windows are runs of side-valid ticks: a tick
        # whose mid price puts a failed level back on the wrong
        # side closes its window, so the level gets a fresh
        # budget when price recovers.  Without this, a blocked
        # level could never be retried — on_tick skips blocked
        # levels, so the runner would never see the tick that
        # should re-open the window.  (Mid is the conservative
        # proxy here: level above mid is certainly above bid for
        # a long; the runner's margin-precise check still gates
        # every actual submission.)
        self._recanon_sl_failures(st)
        if isinstance(st.sl_failures, dict):
            for _key in list(dict.keys(st.sl_failures)):
                if not (isinstance(_key, tuple) and len(_key) == 2
                        and _pos_fin(_key[1]) is not None):
                    st.sl_failures.pop(_key, None)
                    continue
                _lvl = _key[1]
                if (d == 1 and _lvl > price) or \
                        (d == -1 and _lvl < price):
                    st.sl_failures.pop(_key, None)
        else:
            st.sl_failures = {}

        # Wicked invalidation (observation only, never a close).
        if (d == 1 and price < invalidation) or \
                (d == -1 and price > invalidation):
            pos.wicked_inv = True

        # 1. Stop: the effective (broker/trail/structural) stop.
        #    The broker leg already netted above; this catches a
        #    trail/structural stop when the broker record is
        #    absent or junk.
        if (d == 1 and price <= stop) or (d == -1 and price >= stop):
            return [TickAction("stop_hit", level=stop, volume=volume,
                                reason="stop")]

        # 1a. Panic: adverse excursion since entry past the panic
        #     threshold — close the whole position NOW, before any
        #     partial or layer stop.  A crossed stop above already
        #     returned, so panic never mislabels a stop hit.
        adverse_r = _fin(-d * (price - entry) / risk)
        if adverse_r is not None:
            pos.worst_r = min(max(pos.worst_r, adverse_r), 1e6)
        panic_mult = _cfg_cap(tcfg, "panic_mult", 3.0, lo=0.0,
                              hi=100.0, lo_exclusive=True)
        panic_severity = _cfg_cap(tcfg, "panic_severity", 1.5,
                                  lo=0.0, hi=100.0,
                                  lo_exclusive=True)
        if _flag(getattr(tcfg, "panic_enabled", True)) \
                and pos.atr > 0 and panic_mult > 0 \
                and panic_severity > 0:
            severity = (pos.worst_r * risk) / (panic_mult * pos.atr)
            if math.isfinite(severity) and severity > panic_severity:
                return [TickAction("panic", level=price,
                                   volume=volume, reason="panic")]

        # 1b. Scalp holding cap: wall-clock hold past the cap closes
        #     the whole position.  Panic (above) wins on a tie —
        #     an emergency close outranks a time exit.
        if pos.is_scalp is True and _pos_fin(pos.opened_at) is not None:
            now_ts = _pos_fin(now)
            if now_ts is None:
                now_ts = time.time()
            if pos.opened_at > now_ts + 3600.0:
                # Exec6c: a future open stamp disabled the cap
                # forever; the cap runs from first sight.
                pos.opened_at = now_ts
            cap = _cfg_cap(tcfg, "scalp_cap_minutes", 15.0,
                           lo=0.0, hi=10080.0, lo_exclusive=True)
            if cap > 0 and now_ts - pos.opened_at >= cap * 60.0:
                return [TickAction("scalp_cap", level=price,
                                   volume=volume,
                                   reason="scalp_cap")]

        actions: list[TickAction] = []
        # 1b. Added-layer stops (engine-side): an added layer whose
        # own SL is crossed closes alone — the base layer rides.
        # The base layer's stop is the broker SL (handled above).
        # A corrupt layer (str/NaN sl or volume) is skipped, never
        # a crash or a fabricated close volume.
        layers = list(list.__iter__(st.layers))[:64] \
            if type(st.layers) is list else []
        _layer_left = volume
        for layer in layers[1:]:
            layer_sl = _price(getattr(layer, "sl", None))
            layer_vol = _pos_fin(getattr(layer, "volume", None))
            layer_entry = _price(getattr(layer, "entry", None))
            if layer_sl is None or layer_vol is None \
                    or layer_entry is None or _layer_left <= 0 \
                    or d * (layer_entry - layer_sl) \
                    <= layer_entry * _EPS_REL:
                # Exec6c: a mutated layer SL on the favourable
                # side of its entry layer-stopped at any price.
                continue
            hit = (d == 1 and price <= layer_sl) or \
                (d == -1 and price >= layer_sl)
            if hit:
                # Size5c: corrupt layer book cannot dispatch
                # more volume than the position holds.
                layer_vol = min(layer_vol, _layer_left)
                _layer_left -= layer_vol
                actions.append(TickAction(
                    "layer_stop", level=layer_sl, volume=layer_vol,
                    reason="layer_stop",
                    alert_id=str.__str__(layer.alert_id)
                    if isinstance(
                        getattr(layer, "alert_id", None), str)
                    else "",
                    action_id=self._issue_layer_action(
                        ticket, layer)))
        if actions:
            return actions

        # Order15c: mutated config/plan dissent (healthy/
        # filled/ok denied, secret dress) stands management
        # down — the broker/layer stop nets above already
        # governed; no partial or SL move banks off it.
        if _dissent15(self.tick_cfg) or (
                isinstance(st.narrative_plan, dict)
                and _dissent15(st.narrative_plan)):
            return []

        # 3. Best excursion from THIS tick (not the next bar) —
        #    evaluated BEFORE partials/SL moves so a tier, the
        #    profit-lock, and the Chandelier all see this tick's
        #    excursion (a gap tick must not leave them a tick late).
        excursion = _fin(d * (price - entry) / risk)
        if excursion is not None:
            pos.best_r = min(max(pos.best_r, excursion), 1e6)

        # 2. Partial bank: a narrative plan owns partials (its TP
        #    ladder); otherwise the DECLARED ladder owns them
        #    (Slice S1 — its TP1/TP2 tiers, so the ladder banks
        #    exactly once); otherwise tiered partials own them
        #    when configured and the position is big enough, else
        #    the legacy single pool partial.  A plan with no usable
        #    TPs falls back to the TickConfig tiers.
        plan = st.narrative_plan \
            if isinstance(st.narrative_plan, dict) else None
        ladder_owns = bool(getattr(st, "ladder_tiers", None))
        _raw_tiers = getattr(tcfg, "partial_tiers", ())
        if plan is not None:
            tiers = self._narrative_tiers(plan) \
                or _clean_tiers(_raw_tiers)
        elif ladder_owns:
            tiers = _clean_tiers(st.ladder_tiers)
        else:
            tiers = _clean_tiers(_raw_tiers)
        # Size7c: a DECLARED tier schedule that cleans to
        # nothing (respelled/hostile fractions mutated in after
        # construction) is a corrupt schedule, not "no tiers" —
        # falling back to the legacy 50% pool partial banked
        # MORE than the declared split.  No partial banks.
        _tiers_corrupt = not tiers and not ladder_owns and (
            _raw_tiers is not None and not (
                isinstance(_raw_tiers, (list, tuple))
                and len(_raw_tiers) == 0))
        tier_min = _cfg_cap(tcfg, "tier_min_volume", 0.03,
                            lo=0.0, hi=_VOLUME_MAX)
        if (tiers or ladder_owns) and not pos.no_partial \
                and orig >= tier_min:
            # Corrupt tiers_done (-1 fired the LAST tier first,
            # 0.5/str raised) blocks tier partials rather than
            # resetting to 0 and re-banking a fired tier.
            if not tiers_blocked and tiers_done < len(tiers):
                # Cumulative quantization (size6c): each leg is
                # the grid-floored cumulative split minus the
                # grid-floored split already banked, so legs are
                # on-grid and sum to the declared fractions
                # (0.03 lots at 50/25/25 banks 0.01/0.01/0.01,
                # never 0.015 dust re-banked to a full close).
                # Sub-step tiers accumulate: the first crossed
                # tier whose cumulative leg reaches the grid
                # fires, carrying the skipped tiers with it.
                step = _volume_step(tcfg)
                prev_cum = sum(f for _t, f in tiers[:tiers_done])
                # Size8c: external partials (runner trims) bank
                # volume outside tiers_done — the tier leg is
                # the cumulative declared split minus ALL
                # volume already banked, never the full tier
                # fraction on top of a trim (0.04 trimmed +
                # 0.05 tier banked 90% at the 50% tier).
                banked_q = max(
                    _quantize_down(prev_cum * orig, step),
                    round(orig - volume, 8))
                cum = prev_cum
                for idx in range(tiers_done, len(tiers)):
                    trig_r, frac = tiers[idx]
                    if pos.best_r < trig_r:
                        break
                    cum += frac
                    vol = _quantize_down(round(
                        _quantize_down(cum * orig, step)
                        - banked_q, 8), step)
                    vol = round(min(vol, volume), 8)
                    if 0 < round(volume - vol, 8) < step and vol < volume:
                        vol = round(vol - step, 8)
                    if vol <= 0:
                        continue
                    level = _pos_fin(entry + d * trig_r * risk)
                    if math.isfinite(vol) and level is not None:
                        actions.append(TickAction(
                            "partial", level=level, volume=vol,
                            reason=f"partial_tier_{idx + 1}"))
                    break
        elif not _tiers_corrupt and not pos.no_partial \
                and not pos.partial_done \
                and pos.partial_price is not None:
            crossed = price >= pos.partial_price if d == 1 \
                else price <= pos.partial_price
            if crossed:
                frac = _fin(getattr(ex, "partial_frac", None))
                step = _volume_step(tcfg)
                # Size8c: same cumulative rule as tiers — an
                # external trim already banked part of the
                # declared pool split.
                vol = _quantize_down(round(
                    (min(max(frac, 0.0), 1.0)
                     if frac is not None else 0.0) * orig
                    - max(0.0, round(orig - volume, 8)), 8),
                    step)
                vol = round(min(vol, volume), 8)
                if 0 < round(volume - vol, 8) < step and vol < volume:
                    vol = round(vol - step, 8)
                if vol > 0 and math.isfinite(vol):
                    actions.append(TickAction(
                        "partial", level=pos.partial_price,
                        volume=vol, reason="partial"))

        # Step 13: fixed-bracket playbooks get NO SL-tightening
        #    candidates at all — the placement bracket is the whole
        #    exit policy.  Partial actions computed above still
        #    stand (they close volume; they never move the stop).
        if _pb(st.playbook) in _playbooks(
                getattr(tcfg, "fixed_bracket_playbooks", ())):
            return actions

        # 4/5. SL-tightening candidates — at most ONE SL move per
        #    tick, and it is the TIGHTEST candidate that improves on
        #    the current stop.  Breakeven, profit-lock, the R-trail,
        #    and the Chandelier are all "move the SL tighter" — the
        #    tightest wins; a one-shot whose action is not applied
        #    stays pending (its level stays a candidate next tick).
        #    A candidate that would LOOSEN the stop never fires.
        candidates: list[tuple[float, str]] = []
        if plan is not None:
            # Narrative plan owns SL moves: breakeven at the
            # plan's threshold (late confirm 0.0 = immediate)
            # and ATR-step trailing behind the best excursion
            # (best price since entry minus trail_step_atr x
            # the ATR snapshot at fill, capped at the opposing
            # barrier).  Profit-lock, the R-trail and the
            # Chandelier are skipped — the plan is the single
            # owner of SL moves.  Structure-level (FVG/swing)
            # trailing stays in live/management.py on bar
            # closes; this tick trailing is its best-excursion
            # equivalent.
            be_trig = _fin(_plan_get(plan, "breakevenatr", 1.0))
            be_trig = be_trig if be_trig is not None \
                and 0 <= be_trig <= 10.0 else 1.0
            # P3: the plan's be_mode governs.  "earned" (clean
            # profile): the plan's touch threshold no longer arms
            # breakeven by itself — an earning event (funding /
            # TP1) or the backstop excursion does.  "touch" (late
            # profile): the threshold arms it, as before.
            if _pb(_plan_get(plan, "bemode", "touch")) == "earned":
                backstop = _fin(_plan_get(plan, "bebackstopr"))
                backstop = backstop if backstop is not None \
                    and 0 <= backstop <= 10.0 else _cfg_num(
                        tcfg, "breakeven_backstop_r", 2.0, lo=0.0)
                be_armed = st.be_earned or pos.best_r >= backstop
            else:
                be_armed = pos.best_r >= be_trig
            if not st.breakeven_done and be_armed:
                candidates.append((pos.entry_price, "breakeven"))
            narrative_atr = _price(st.narrative_atr) or 0.0
            if narrative_atr > 0:
                best_price = entry + d * pos.best_r * risk
                step = _fin(_plan_get(plan, "trailstepatr", 0.5))
                step = step if step is not None and 0 <= step <= 3.0 else 0.5
                cand = best_price - d * step * narrative_atr
                cap = _price(_plan_get(plan, "trailcapprice"))
                if cap is not None:
                    if d == 1 and cap >= stop:
                        cand = min(cand, cap)
                    elif d == -1 and cap <= stop:
                        cand = max(cand, cap)
                candidates.append((cand, "trail"))
        else:
            if not pos.profit_lock_done and _flag(
                    getattr(tcfg, "profit_lock_enabled", True)):
                tp = pos.targets[0] if pos.targets else None
                target_dist = d * (tp - entry) \
                    if tp is not None and d * (tp - entry) > 0 \
                    else 2.0 * risk
                # Favourable progress ONLY: the old abs() armed
                # profit_lock on adverse excursion too (a long
                # falling away from its target counted as "progress"
                # toward it) — the move then fired while the trade
                # was underwater.
                progress = d * (price - entry) / target_dist \
                    if target_dist > 0 else 0.0
                if _pb(st.playbook) in _playbooks(getattr(
                        tcfg, "profit_lock_earned_playbooks", ())):
                    # EARNED lock (P3 mirror): the +1R touch alone
                    # does NOT arm it — an acceptance close beyond
                    # TP1 (mark_pl_earned, fed by the runner's
                    # bar-close pass) or the backstop excursion
                    # earns it.  The backstop earning is stamped
                    # the tick it first holds, so the record names
                    # it even when a tighter candidate (trail /
                    # chandelier) wins that tick's modify.
                    if not st.pl_earned and pos.best_r >= _cfg_cap(
                            tcfg, "profit_lock_backstop_r", 2.0,
                            lo=0.0, hi=10.0, lo_exclusive=True):
                        st.pl_earned = True
                        st.pl_earned_by = (
                            f"backstop (best_r {pos.best_r:.2f}R)")
                    lock_armed = st.pl_earned
                else:
                    # Capped use-time reads (geo4b): trigger/
                    # progress 0 armed underwater at best_r 0.
                    lock_armed = \
                        pos.best_r >= _cfg_cap(
                            tcfg, "profit_lock_trigger_r", 1.0,
                            lo=0.0, hi=10.0, lo_exclusive=True) \
                        or (progress >= _cfg_cap(
                                tcfg, "profit_lock_progress", 0.50,
                                lo=0.0, hi=1.0, lo_exclusive=True)
                            # Manual intent (adopt2): no lock
                            # before +1R — progress alone never
                            # tightens an owner's trade.
                            and _pb(st.playbook) != "manual"
                            # Canonical both sides (battery46):
                            # _playbooks() separator-strips its
                            # entries ("qm_m5" -> "qmm5"), so the
                            # raw playbook never matched and the
                            # step-10 exclusion silently failed
                            # open for every excluded playbook.
                            and _pb(st.playbook) not in _playbooks(
                                getattr(
                                    tcfg,
                                    "profit_lock_progress_"
                                    "excluded_playbooks",
                                    ())))
                if _pb(st.playbook) == "manual" and pos.best_r < 1.0:
                    # Size5c owner invariant: a manual trade's
                    # stop is never tightened by profit-lock
                    # before +1R, whatever trigger is configured.
                    lock_armed = False
                if lock_armed:
                    lock_dist = max(
                        _cfg_cap(tcfg,
                                 "profit_lock_fraction_of_risk",
                                 0.50, lo=0.0, hi=2.0) * risk,
                        _cfg_cap(tcfg, "profit_lock_atr_mult", 0.75,
                                 lo=0.0, hi=3.0) * pos.atr
                        if pos.atr > 0 else 0.0)
                    lock_level = entry + d * lock_dist
                    # Structure floor (2026-11-05): a zone-born
                    # position's lock may not sit within the buffer
                    # of its entry zone's far edge — ticket
                    # 540274935's lock sat 0.04 ABOVE the zone top
                    # and a touch of the edge ate it.  Cap the
                    # level a buffer INSIDE the far edge; if the
                    # capped level no longer tightens the current
                    # stop, the lock stays pending (never marked
                    # done).  The decision is recorded on the
                    # state either way — the runner journals
                    # capped/held locks from profit_lock_state().
                    #
                    # Geo4b zone identity: the cap binds only a
                    # zone that plausibly IS this entry's zone —
                    # it contains entry, or its far edge sits
                    # within 1R adverse of entry (a breakout fill
                    # just beyond the edge).  A zone further away
                    # is stale/mismatched data: capping to it
                    # suppressed the lock forever.  And a capped
                    # level on the adverse side of ENTRY never
                    # fires: it burned the one-shot for a
                    # sub-entry "profit" lock.
                    st.profit_lock_zone_cap = None
                    zone = st.entry_zone if isinstance(
                        st.entry_zone, (list, tuple)) \
                        and len(st.entry_zone) >= 2 else None
                    zlo = _price(zone[0]) if zone else None
                    zhi = _price(zone[1]) if zone else None
                    lock_suppressed = lock_dist <= 0
                    if zlo is not None and zhi is not None \
                            and zhi > zlo:
                        far_edge = zhi if d == 1 else zlo
                        edge_adverse_r = (entry - far_edge) * d \
                            / risk
                        if edge_adverse_r <= 1.0:
                            buffer = _cfg_cap(
                                tcfg, "profit_lock_zone_buffer_r",
                                0.05, lo=0.0, hi=1.0) * risk
                            cap = zhi - buffer if d == 1 \
                                else zlo + buffer
                            if (d == 1 and lock_level > cap) or \
                                    (d == -1 and lock_level < cap):
                                tightens = (d == 1 and cap > stop) \
                                    or (d == -1 and cap < stop)
                                in_profit = (cap - entry) * d >= 0
                                st.profit_lock_zone_cap = {
                                    "raw_level": lock_level,
                                    "level": cap,
                                    "zone_low": zlo,
                                    "zone_high": zhi,
                                    "buffer": buffer,
                                    "suppressed": not (
                                        tightens and in_profit)}
                                if tightens and in_profit:
                                    lock_level = cap
                                else:
                                    lock_suppressed = True
                    # A lock level past the current price AND
                    # beyond the best excursion ever seen is
                    # not a lock (geo4b huge-fraction shape:
                    # level minted past market by config
                    # magnitude).  A level past price only
                    # because price retraced from the excursion
                    # that earned it keeps the step9 contract:
                    # on_tick emits, the runner stands it down
                    # and journals it, the lock stays pending.
                    if not lock_suppressed and not (
                            (price - lock_level) * d < 0
                            and lock_dist > pos.best_r * risk
                            and not st.pl_earned):
                        candidates.append((lock_level,
                                           "profit_lock"))
            # P3: earned mode — the +1R touch alone does NOT move
            # the stop (F13); an earning event or the backstop
            # excursion does.  Touch mode keeps the legacy rule
            # (default TickConfig — the runner opts into earned).
            # Size5c: a 0R trigger moved the stop on an adverse
            # tick; degenerate reads as the standing default.
            if _pb(getattr(tcfg, "breakeven_mode", "touch")) \
                    == "earned":
                be_armed = st.be_earned or pos.best_r >= _cfg_cap(
                    tcfg, "breakeven_backstop_r", 2.0, lo=0.0,
                    hi=10.0, lo_exclusive=True)
            else:
                be_armed = pos.best_r >= _cfg_cap(
                    tcfg, "breakeven_trigger_r", 1.0, lo=0.0,
                    hi=10.0, lo_exclusive=True)
            if not st.breakeven_done and be_armed:
                candidates.append((
                    entry + d * _cfg_cap(
                        tcfg, "breakeven_offset_r", 0.0,
                        lo=-1.0, hi=1.0) * risk,
                    "breakeven"))
            if pos.best_r >= _cfg_cap(ex, "trail_trigger_r", 1.5,
                                      lo=0.0, hi=10.0,
                                      lo_exclusive=True):
                candidates.append((
                    entry + d * (pos.best_r - _cfg_cap(
                        ex, "trail_dist_r", 1.0, lo=0.0,
                        hi=100.0)) * risk,
                    "trail"))
            if _flag(getattr(tcfg, "chandelier_enabled", True)) \
                    and pos.atr > 0 and pos.best_r >= _cfg_cap(
                        tcfg, "chandelier_activation_r", 1.5,
                        lo=0.0, hi=10.0, lo_exclusive=True):
                best_price = entry + d * pos.best_r * risk
                candidates.append((
                    best_price - d * _cfg_cap(
                        tcfg, "chandelier_atr_mult", 3.0, lo=0.0,
                        hi=100.0)
                    * pos.atr, "chandelier"))
        tighter = [(lvl, rsn) for lvl, rsn in candidates
                   if _price(lvl) is not None
                   and ((d == 1 and lvl > stop)
                        or (d == -1 and lvl < stop))]
        if tighter:
            level, reason = max(tighter, key=lambda c: c[0]) \
                if d == 1 else min(tighter, key=lambda c: c[0])
            # A level that exhausted its failure window is NOT
            # re-emitted: the runner re-opens the window when the
            # quote goes side-invalid for it (price fell back),
            # and a fresh window tries again when price recovers.
            if not self._sl_blocked(ticket, reason, level):
                actions.append(TickAction("modify_sl", level=level,
                                          reason=reason))
        return actions

    @_locked
    @_pinned16
    def apply(self, ticket: int, action: TickAction) -> None:
        """Commit an action after the executor reported success.

        Validate EVERYTHING before any mutation (exec3 audit):
        a partial with str volume/level used to raise after the
        tier one-shot was burned, a modify at exactly the current
        stop burned profit_lock/breakeven, and a modify on a
        closed position moved its broker_sl.  Closed is a no-op;
        only a STRICT tighten books a modify or its one-shots.
        """
        st = self._state(ticket)
        if st is None:
            return
        if _dissent15(action):
            # Order15c: dissent/secret/callback dress on the
            # action never commits a bank/close/modify.
            return
        pos = st.pos
        if _is_true(pos.closed) or _is_true(st.sl_gone):
            # Size5c: broker-gone is stood down — a stale action
            # applied after it banked volume nobody held.
            return
        kind = getattr(action, "kind", None)
        _restore_current16()
        if not isinstance(kind, str):
            return  # lying-__eq__ kind (exec6c)
        # Order15c encoded kind/reason reads as the plain
        # mechanism it spells (chunked/NATO/braille).
        kind = _reading15(kind)
        kind = {"modifysl": "modify_sl",
                "layerstop": "layer_stop",
                "scalpcap": "scalp_cap",
                "stophit": "stop_hit"}.get(kind, kind)
        reason = getattr(action, "reason", "")
        _restore_current16()
        reason = _reading15(reason) \
            if isinstance(reason, str) else ""
        reason = {"profitlock": "profit_lock",
                  "narrativetrail": "narrative_trail",
                  "layerstop": "layer_stop",
                  "scalpcap": "scalp_cap"}.get(reason, reason)
        if reason.startswith("partialtier"):
            reason = "partial_tier_" + reason[len("partialtier"):]
        if kind == "modify_sl":
            # Known mechanisms only (exec7c): a junk/respelled
            # reason booked a fabricated 140 stop past every
            # coherence check keyed on the reason name.
            if reason not in ("breakeven", "trail", "profit_lock",
                              "chandelier", "narrative_trail",
                              "external"):
                return
            level = _price(getattr(action, "level", None))
            d = _direction(pos.direction)
            stop = _price(st.effective_stop)
            if level is None or d is None or stop is None:
                return
            if not ((d == 1 and level > stop)
                    or (d == -1 and level < stop)):
                return
            if reason == "profit_lock":
                _entry = _price(pos.entry_price)
                if _entry is None or (level - _entry) * d < 0:
                    # Size5c: a sub-entry "profit" lock burned
                    # the one-shot with no profit locked.
                    return
            # Exec6c level coherence: a modify locking >50% of
            # entry, or (trail/chandelier/unearned lock) more
            # than the best excursion ever seen + 1R, is a
            # fabricated stop — broker_sl booked it and the
            # next tick stop-hit at the fiction level.
            _entry = _price(pos.entry_price)
            _risk = _pos_fin(pos.risk_price)
            _best = _fin(pos.best_r)
            if _entry is not None and (level - _entry) * d \
                    > _entry * _STOP_DIST_MAX_REL:
                return
            if reason in ("trail", "chandelier", "profit_lock",
                          "narrative_trail", "external",
                          "breakeven") \
                    and _entry is not None and _risk is not None \
                    and not (reason == "profit_lock"
                             and _is_true(st.pl_earned)) \
                    and (level - _entry) * d > max(
                        _best if _best is not None and _best > 0
                        else 0.0, 1.0) * _risk:
                return
            if _pb(st.playbook) in _playbooks(getattr(
                    self.tick_cfg, "fixed_bracket_playbooks", ())):
                # Step 13 defense in depth: a fixed-bracket position's
                # stop is never booked as moved, whatever path built
                # the action.  (Decision points gate before the
                # broker is touched; this keeps the book honest if
                # one is ever missed.)
                return
            if not isinstance(st.events, list):
                st.events = []
            if not isinstance(st.sl_failures, dict):
                st.sl_failures = {}
            st.broker_sl = level
            st.events.append({
                "kind": "sl", "ts": time.time(),
                "level": level, "reason": reason})
            # The close classifier names the exit from the LAST
            # mechanism that actually moved the stop — recorded
            # here, at the one seam every modify path books
            # through, never inferred from price geometry later.
            st.last_sl_reason = reason
            # A success closes the failure window for this level:
            # the next candidate (if any) starts with a fresh budget.
            st.sl_failures.pop((reason, level), None)
            if reason == "breakeven":
                st.breakeven_done = True
                if not st.be_earned:
                    # Fired on the backstop (or legacy touch): the
                    # record says so — earned stays distinguishable
                    # from touched in the journal/status.
                    st.be_earned_by = st.be_earned_by or "backstop"
            if reason == "profit_lock":
                pos.profit_lock_done = True
                if not st.pl_earned and _pb(st.playbook) in _playbooks(
                        getattr(self.tick_cfg,
                                "profit_lock_earned_playbooks", ())):
                    # Fired on the backstop excursion (the in-tick
                    # stamp normally precedes it): the record says
                    # so — earned-by-backstop stays distinguishable
                    # from earned-by-acceptance in the journal.
                    st.pl_earned_by = st.pl_earned_by or "backstop"
            # Keep the stepper's trail level in sync so active_stop
            # never disagrees with the broker SL on the next tick.
            trail = _price(pos.trail_level)
            if trail is None or (d == 1 and level > trail) \
                    or (d == -1 and level < trail):
                pos.trail_level = level
        elif kind == "partial":
            vol = _pos_fin(getattr(action, "volume", None))
            level = getattr(action, "level", None)
            current = _pos_fin(pos.volume)
            orig = _pos_fin(pos.orig_volume)
            if orig is not None and current is not None:
                current = min(current, orig)
            # Size5c forged partials: adopted no_partial, junk
            # reason and wrong-side level never bank.
            if _is_true(pos.no_partial) or not (
                    reason == "partial"
                    or reason.startswith("partial_tier_")):
                return
            if _fin(getattr(action, "volume", None)) == 0.0 \
                    and reason.startswith("partial_tier_"):
                # Size6c: a tier the broker grid cannot bank is
                # skipped ONCE (tiers_done advances) — no volume
                # moves and no partial/be-earned is fabricated,
                # but the tier never retries every tick.
                _suffix = reason.rsplit("_", 1)[-1]
                if not _suffix or not all(
                        c in "0123456789" for c in _suffix) \
                        or int(_suffix[:6]) < 1:
                    return
                done = _integral(pos.tiers_done)
                base = done if done is not None and done >= 0 else 0
                pos.tiers_done = base + 1
                return
            # Exec6c: level required, volume may not exceed
            # what the position holds (capping a forged
            # 100-lot partial closed the whole book).
            # Size7c: the banked leg must sit ON the broker
            # volume grid — an off-grid/denormal/epsilon-over
            # partial booked a remainder no broker grid holds
            # and re-banked dust against it.  A full remaining
            # leg below one step (orig off-grid) still banks.
            _step = _volume_step(self.tick_cfg)
            _grid_q = round(vol / _step) if vol is not None else 0
            _on_grid = vol is not None and (
                vol == current or (
                    _grid_q >= 1
                    and abs(_grid_q * _step - vol) <= 1e-9))
            if vol is None or current is None \
                    or vol > current + 1e-12 or not _on_grid \
                    or _pos_fin(level) is None:
                return
            _entry = _price(pos.entry_price)
            _d = _direction(pos.direction)
            if _entry is None or _d is None \
                    or (_pos_fin(level) - _entry) * _d <= 0:
                return
            if reason == "partial" and _is_true(pos.partial_done):
                # Idempotent apply (order4c): the legacy single
                # partial re-applied banked volume twice.
                return
            if reason.startswith("partial_tier_"):
                _suffix = reason.rsplit("_", 1)[-1]
                if not _suffix or not all(
                        c in "0123456789" for c in _suffix) \
                        or int(_suffix[:6]) < 1:
                    return  # malformed tier reason never banks
                # Huge tier number: beyond every schedule, banks
                # as the one partial actually booked (book4b).
                tier_no = int(_suffix) if len(_suffix) <= 6 \
                    else 10 ** 9
                done = _integral(pos.tiers_done)
                base = done if done is not None and done >= 0 else 0
                if tier_no is not None and tier_no <= base:
                    # Already-booked tier re-applied: no-op,
                    # never a second bank of the same tier.
                    return
                # A forged/stale tier number beyond every known
                # schedule burned all future tiers at once; it
                # counts as the one partial actually booked.
                known = max(
                    len(self._narrative_tiers(st.narrative_plan))
                    if isinstance(st.narrative_plan, dict) else 0,
                    len(_clean_tiers(
                        getattr(st, "ladder_tiers", ()))),
                    len(_clean_tiers(getattr(
                        self.tick_cfg, "partial_tiers", ()))),
                    base + 1)
                pos.tiers_done = max(base + 1, tier_no or 0) \
                    if tier_no is not None and tier_no <= known \
                    else base + 1
            pos.partial_done = True
            # P3/S9: banking TP1 EARNS breakeven (the desk's rule:
            # once the first bank is in, the rest rides free).
            if not st.be_earned:
                st.be_earned = True
                st.be_earned_by = "tp1_banked"
            cut = min(vol, current)
            pos.volume = max(0.0, current - cut)
            self._reduce_layers(st, cut)
            if pos.volume <= 0:
                pos.closed = True
        elif kind == "layer_stop":
            if self._layer_action_consumed(action):
                return
            # Drop the layer whose SL was crossed (match on volume —
            # a layer is uniquely identified by (volume, sl) within
            # a position; the base layer is never emitted here).
            act_vol = _volume(getattr(action, "volume", None))
            _raw_level = getattr(action, "level", None)
            act_level = _price(_raw_level) \
                if _raw_level is not None else None
            current = _pos_fin(pos.volume)
            book = self._layer_book_sum(st)
            if act_vol is None or current is None \
                    or book is None \
                    or abs(book - current) > 1e-6 \
                    or act_vol >= current \
                    or (_raw_level is not None
                        and act_level is None) \
                    or not type(st.layers) is list:
                return
            matched_index = None
            matched_vol = None
            _act_alert = getattr(action, "alert_id", None)
            for i, layer in enumerate(st.layers[1:], start=1):
                layer_vol = _volume(getattr(layer, "volume", None)) \
                    if isinstance(layer, Layer) else None
                layer_sl = _price(getattr(layer, "sl", None))
                if _act_alert is not None and (
                        not isinstance(_act_alert, str)
                        or layer_identity(
                            getattr(layer, "alert_id", None))
                        != layer_identity(_act_alert)):
                    # Order8c: identity-carrying action pops
                    # ITS layer only — identical volume/stop
                    # on the next layer is not a match.
                    continue
                if layer_vol == act_vol and (
                        act_level is None or layer_sl == act_level):
                    matched_index, matched_vol = i, layer_vol
                    break
            if matched_index is None or matched_vol >= current:
                # No such layer: booking the volume anyway shrank
                # the position on a forged/stale action.  A leg
                # at/above the whole position never pops either
                # (order5c: the base rides).
                return
            if self._layer_action_stale(
                    ticket, action, st.layers[matched_index]):
                # Order10c: issued for a different (identical)
                # layer object — copied/stale, never this leg.
                return
            self._consume_layer_action(action)
            st.layers.pop(matched_index)
            pos.volume = max(0.0, current - matched_vol)
            if pos.volume <= 0:
                pos.closed = True
        elif kind == "trim":
            if self._layer_action_consumed(action):
                return
            # Manual trim: drop the top (most recent) added layer
            # and book ITS volume, never the action's claim.
            if not type(st.layers) is list or len(st.layers) <= 1:
                return
            top_vol = _volume(getattr(st.layers[-1], "volume", None)) \
                if isinstance(st.layers[-1], Layer) else None
            top_sl = _price(getattr(st.layers[-1], "sl", None))
            current = _pos_fin(pos.volume)
            act_vol = _volume(getattr(action, "volume", None))
            act_level = getattr(action, "level", None)
            book = self._layer_book_sum(st)
            _act_alert = getattr(action, "alert_id", None)
            if top_vol is None or top_sl is None \
                    or current is None or act_vol is None \
                    or book is None \
                    or abs(book - current) > 1e-6 \
                    or top_vol >= current \
                    or act_vol != top_vol \
                    or (_act_alert is not None and (
                        not isinstance(_act_alert, str)
                        or layer_identity(_act_alert)
                        != layer_identity(
                            getattr(st.layers[-1],
                                    "alert_id", None)))) \
                    or (act_level is not None
                        and _price(act_level) != top_sl):
                # Stale/re-applied trim for a layer already
                # popped: never pop the next layer instead.
                # Order5c: a top leg at/above the whole position
                # never pops — trim cannot close the base.
                return
            if self._layer_action_stale(
                    ticket, action, st.layers[-1]):
                # Order10c: issued for a popped/replaced top
                # layer — the identical replacement rides.
                return
            self._consume_layer_action(action)
            st.layers.pop()
            pos.volume = max(0.0, current - top_vol)
            if pos.volume <= 0:
                pos.closed = True
        elif kind in ("stop_hit", "timeout", "panic", "scalp_cap"):
            # Exec6c: the reason must name the mechanism — a
            # forged action with a junk reason closed the book.
            if reason not in (kind, "stop" if kind == "stop_hit"
                              else kind):
                return
            pos.closed = True

    # ----------------------------------------------------------- bar close
    @_locked
    def on_bar_close(self, ticket: int, bar_index: int,
                     regime_structure: str | None = None,
                     ) -> list[TickAction]:
        """Time stop, evaluated on H1 bar closes (inherently bar-based).

        Everything price-based is tick-based (:meth:`on_tick`); the
        horizon time stop is the one rule that is defined in bars, so
        it fires here, on the bar close — never from a poll timer.
        ``regime_structure`` is the bedrock structure at the close;
        when the configured ``time_exit_bars`` map has an entry for
        it, that horizon replaces the fixed one.
        """
        st = self._state(ticket)
        if st is None:
            return []
        pos = st.pos
        volume = _pos_fin(pos.volume)
        if _is_true(pos.closed) or volume is None:
            return []
        volume = min(volume, _pos_fin(pos.orig_volume)
                     or _VOLUME_MAX, _VOLUME_MAX)
        horizon = _integral(getattr(self.exits, "horizon", None))
        if horizon is None or horizon < 1 or horizon > 10000:
            horizon = 72  # junk magnitude disables no time stop
        # A narrative plan owns the time-stop: its time_stop_h1
        # (tier- and ATR-scaled at fill) replaces both the fixed
        # horizon and the regime-structure map for this position.
        plan = st.narrative_plan \
            if isinstance(st.narrative_plan, dict) else None
        if plan is not None:
            ts = _integral(_plan_get(plan, "timestoph1"))
            if ts is not None and 1 <= ts <= 10000:
                horizon = ts
        else:
            time_map = getattr(self.tick_cfg, "time_exit_bars", None)
            # An unhashable regime (list/dict) raised TypeError on
            # the map lookup; only a string structure can match.
            if isinstance(time_map, dict) \
                    and isinstance(regime_structure, str):
                _canon_map = {_canon(k): v for k, v
                              in list(dict.items(time_map))
                              if isinstance(k, str)}
                mapped = _integral(
                    _canon_map.get(_canon(regime_structure)))
                if mapped is not None and 1 <= mapped <= 10000:
                    horizon = mapped
        bars_held = _integral(pos.bars_held)
        pos.bars_held = (bars_held if bars_held is not None
                         and bars_held >= 0 else 0) + 1
        # signal_bar -1/junk = age unknown (adopted at restart,
        # or corrupt — NaN/str used to kill/raise the time stop):
        # the horizon counts closes since adoption, never an
        # index difference against a fabricated origin.
        signal_bar = _integral(pos.signal_bar)
        idx = _integral(bar_index)
        if signal_bar is None or signal_bar < 0 or idx is None:
            age = pos.bars_held
        else:
            age = max(idx - signal_bar, pos.bars_held)
        if age >= horizon:
            return [TickAction("timeout", level=None, volume=volume,
                               reason="timeout")]
        return []
