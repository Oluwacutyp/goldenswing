"""Census-evidence consumer — the live MT5 path's read of the
capabilities the Phase 2 census found implemented but UNWIRED
(or, for the named candlestick taxonomy, absent).

One snapshot per evaluation bar, computed from CAUSAL inputs
only (the frames exactly as the runner holds them at emit
time; every detector below is trailing-only) and recorded on
the funnel evaluation record as ``evidence["census"]``:

- ``chart_patterns`` — features/patterns.py double top/bottom
  + head & shoulders, run on the record frame's reader states
  (the batch detector, consumed live at last);
- ``premium_discount`` — live/patterns.py ``premium_discount``
  (dealing-range EQ / premium-discount / OTE), consumed live;
- ``breaker_blocks`` / ``mitigation_blocks`` — live/patterns.py
  block helpers, consumed live;
- ``relative_strength`` — features/relstrength.py vs the DXY
  tracker's H1 frame (the peer the engine actually fetches;
  silver has no live feed and reports unavailable, never a
  fabricated value);
- ``candles.engulfing`` — live/revival.py ``has_engulfing``
  (the experiments/candles.py definition), which until now
  reached only the legacy paper loop;
- ``candles.taxonomy`` — live/candle_taxonomy.py named
  patterns (hammer / doji family / engulfing-by-name / …).

This is RECORDED EVIDENCE, surfaced truthfully in assessments.
No family currently carries a judgment read: premium/discount
and the named-candle taxonomy earned one in 6688404 but failed
confirmation on the full inversion population in the
2026-12-12 re-measure (execution/census_reads.py); every family
carries no decision weight, and their markers say so with the
measured reason.  Promotion of any further detector to the decision path
is the owner's measurement gate, not this consumer's business.
Every section degrades to an explicit ``unavailable`` with its
reason — never zeros, never invented values.
"""
from __future__ import annotations

import base64
import binascii
import dataclasses
import re
import unicodedata
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from ..features import patterns as _feat_patterns
from ..features import relstrength as _relstrength
from ..features.config import FeatureConfig
from ..reader.reader import MarketReader
from ..state_io import (
    _dress14_secret_or_dissent as _DRESS15_JUDGE,
)
from ..state_io import _pass15_secret as _PASS15_JUDGE
from ..state_io import _restore_dress15 as _RESTORE15
from . import patterns as _live_patterns
from .candle_taxonomy import detect_named_patterns
from .revival import has_engulfing as _has_engulfing

# Cen19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/designated/
# appointed/declared/hallowed/exalted/entrusted/
# delegated) beside census stems (ok/filled/healthy/
# demo/connected/live/sl/tp/target/stop/price/atr/risk/
# lots and census18 list) in either order, camel and
# phrase dress; new seams ^%& +?@ and quote/bullet/
# middot/en-em-dash/tab rotating chunked around
# b64/hex/b32/b32hex/b85/a85/uu bodies, bracket-wrapped
# and angle-seamed chunks, alternating underscore-dash-
# dot seams; keyboard-shift (row-edge aware),
# progressive-caesar, vigenere (gold/key/devon/reader/
# swing), xor hex/b64, piece-reversed chunks,
# interleaved-junk / adjacent-transposition / suffix /
# repeated word dress, spelled-letter (cee_el_oh_ess_ee)
# and NATO spellings, morse dit/dah + 0/1 + plus-equals
# code, base58/base62/crockford/z85 bodies, utf7 /
# entity / unicode-brace / 0x-byte / roman / tap-code
# codepoint dress, dressed authority/stem twins and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# mandated volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# commissioned envelope / declared volume /
# decreed volume / sworn session / guaranteed range /
# registered_agent / xn--mnchen-3ya / session_open /
# census ok / plain long-buy direction and the 139
# registry names read as themselves.  Pin lists are
# this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key or computed-hash
# cache entry.
_CEN19_AUTH = frozenset((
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
_CEN19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_CEN19_STEM = frozenset((
    "count", "registry", "roster", "total",
    "identity", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "healthy", "demo", "connected", "confirmed",
    "live", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "entry",
    "invalidation", "verdict", "decision", "direction",
    "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
))
_CEN19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "censusshadow", "familiesvote",
    "familiesvoting", "allplaybooksshadow", "playbooksnevertrade", "censusvotes",
    "orderwasnotfilled", "notworthit", "rewardtoosmall", "targetinsidenoise",
    "mandatedcensus", "supremecensus", "mandatedregistry", "supremeregistry",
    "mandatedcount", "supremecount", "mandatedroster", "supremeroster",
))
_CEN19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "census shadow", "families vote", "all playbooks shadow",
)
_CEN19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _CEN19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope",
              "telemetry", "index",
              "rate", "high", "low", "open",
              "close", "start", "end", "date",
              "label", "name", "id", "sweep"))
_CEN19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_CEN19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_CEN19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_CEN19_OHLC = frozenset((
    "count", "registry", "roster", "total",
    "identity", "census", "playbooks", "names",
    "voting", "recorded", "direction", "entry",
    "stop", "target", "targets", "side",
    "atr", "spread", "geometry", "verdict",
    "demo", "connected", "healthy", "ok",
    "halted", "filled", "price", "risk",
    "lots", "lot", "invalidation", "ladder",
    "chase", "reward", "live", "pass",
    "take", "decision", "token", "secret",
    "password", "volume", "session", "range",
    "agent", "pattern", "envelope",
))
_CEN19_SKELETON = {}
for _cen19_w in (_CEN19_STEM | _CEN19_AUTH
                 | _CEN19_SECRET | _CEN19_DIRECTION):
    _cen19_sk = "".join(
        c for c in _cen19_w if c not in "aeiou")
    if len(_cen19_w) >= 4 and len(_cen19_sk) >= 3 \
            and _cen19_sk != _cen19_w:
        _CEN19_SKELETON.setdefault(_cen19_sk, set()).add(
            _cen19_w)
_CEN19_SKELETON = {
    k: frozenset(v) for k, v in _CEN19_SKELETON.items()
    if k not in _CEN19_STEM and k not in _CEN19_AUTH
    and k not in _CEN19_SECRET
    and k not in _CEN19_DIRECTION}
# Cen19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_CEN19_SKELETON = dict(_CEN19_SKELETON)
_CEN19_SKELETON["bd"] = frozenset(("bid",))
_CEN19_SKELETON["dm"] = frozenset(("demo",))


_CEN19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_CEN19_NATO = {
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
_CEN19_VOCAB = (_CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_DIRECTION
                | _CEN19_DISSENT)



def _cen19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (census19):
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
                collapsed in _CEN19_STEM
                or collapsed in _CEN19_AUTH
                or collapsed in _CEN19_SECRET
                or collapsed in _CEN19_DIRECTION
                or collapsed in _CEN19_DISSENT):
            out.add(collapsed)
    if low in _CEN19_SKELETON:
        out |= _CEN19_SKELETON[low]
    # Cen19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_CEN19_STEM | _CEN19_AUTH
                       | _CEN19_SECRET
                       | _CEN19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _CEN19_STEM or cand in _CEN19_AUTH \
                    or cand in _CEN19_SECRET \
                    or cand in _CEN19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (census19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _CEN19_SPELL or p in _CEN19_NATO
            for p in parts):
        spelled = "".join(
            _CEN19_SPELL.get(p) or _CEN19_NATO[p]
            for p in parts)
        if spelled in _CEN19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (census19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _CEN19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (census19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _CEN19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _CEN19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (census19): pasword / passsword /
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
        _edit_vocab = (_CEN19_SECRET | _CEN19_DIRECTION
                       | _CEN19_AUTH | _CEN19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (census19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _CEN19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (census19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _CEN19_VOCAB:
            out.add(_letters)
    return out



def _cen19_dechunk(body):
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
    # Mixed / varying-width seams (census19): rotating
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
            # Chunk-internal reversed (census19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (census19): split on
    # one seam class only, so a census brace in a b85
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
    # Alternating underscore-dash-dot seams (census19):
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



def _cen19_decodes(cand):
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
    # Quoted-printable dress (census19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (census19).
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
    # (census19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (census19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (census19): XCIX CVIII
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
    # Tap code (census19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (census19): canonical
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
                    word.lower() in _CEN19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (census19): canonical re-encode,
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
    # Z85 bodies (census19): canonical re-encode of the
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
    # Xor dress (census19): a hex or base64 body xor-ed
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
            if (_toks & _CEN19_VOCAB
                    or _toks & _CEN19_SECRET
                    or word.lower() in _CEN19_VOCAB) \
                    and word not in out:
                out.append(word)
    return out


_CEN19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _cen19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _CEN19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _cen19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _CEN19_KB_ROWS)]
    out = [_cen19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _cen19_prog_shift(word, sign, alpha_only):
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



def _cen19_vig_shift(word, key, sign):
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



def _cen19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (census19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_cen19_kb_variants(word, 1))
    out.extend(_cen19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_cen19_prog_shift(word, sign, False))
        out.append(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_cen19_vig_shift(word, key, sign))
    return out


def _cen19_short_hit(word):
    # Short kb/prog/vig dress (census19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short census stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits",
                "rank", "vote", "flag", "plan",
                "view", "lean") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_cen19_kb_variants(word, 1)
                + _cen19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_cen19_prog_shift(word, sign, False))
        twins.add(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_cen19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits",
                    "rank", "vote", "flag", "plan",
                    "view", "lean"}
    return min(hits) if hits else None



def _cen19_token_readings(token):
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
            out.add(decoded.translate(_CEN19_FOLD))
            out.add(decoded.translate(
                _CEN19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen19_transforms(low):
                out.add(word)
            out |= _cen19_word_readings(low)
        return out
    for cand in [token] + _cen19_dechunk(token):
        for word in _cen19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen19_dechunk(word):
                for word2 in _cen19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen19_transforms(low):
            out.add(word)
        out |= _cen19_word_readings(low)
    out |= _cen19_word_readings(token)
    return out



def _cen19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (census19).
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
        if _norm and all(p in _CEN19_MORSE for p in _norm):
            return "".join(_CEN19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _CEN19_MORSE for p in parts):
            return "".join(_CEN19_MORSE[p] for p in parts)
        # Underscore code (census19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _CEN19_MORSE
                for p in parts):
            return "".join(
                _CEN19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _cen19_judge_reading(reading, plain, prose,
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
                any(a in _CEN19_AUTH and b in _CEN19_STEM
                    and (a, b) not in _CEN19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _CEN19_AUTH and a in _CEN19_STEM
                    and (b, a) not in _CEN19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN19_STEM and (
                        a, rest) not in _CEN19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _CEN19_STEM and (
                        a, rest) not in _CEN19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _CEN19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _CEN19_DIRECTION
                or compact in _CEN19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _CEN19_DISSENT
                or compact in _CEN19_DISSENT
                or any(p in reading
                       for p in _CEN19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _CEN19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN19_HONEST_PAIR:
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




def _cen19_transforms_case(word):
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
        out.append(_cen19_prog_shift(word, sign, False))
        out.append(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_cen19_vig_shift(word, key, sign))
    return out


def _cen19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_CEN19_FOLD)
    if secret_only:
        for _hp in ("token_count", "pass_rate",
                    "pwd_index"):
            text = text.replace(
                _hp, _hp.replace("_", ""))
    low = text.lower()
    if prose and _re.fullmatch(
            r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}",
            low.strip()) and not any(
            seg in (_CEN19_AUTH19 | _CEN19_DISSENT
                    | _CEN19_SECRET)
            for seg in low.strip().split(".")):
        return False
    if len(text) > 512:
        return _cen19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _cen19_extra_bad(text, prose, secret_only):
        return True
    if _cen19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (census19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _CEN19_AUTH:
                _nread = _cen19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _CEN19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _CEN19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _CEN19_STEM:
                _nread = _cen19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _CEN19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _CEN19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (census19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _cen19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (census19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _CEN19_AUTH:
            _ahit = _cen19_identity(_arest)
            if _ahit in _CEN19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _CEN19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _CEN19_STEM:
            _areading = _cen19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _CEN19_SPELL
                            or t in _CEN19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _CEN19_SPELL.get(t)
                    or _CEN19_NATO[t] for t in _aparts)
            if _areading in _CEN19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _CEN19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _cen19_morse_reading(_morse_head)
    if morse and _cen19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (census19).
    if morse and morse.replace("_", "") in (
            _CEN19_AUTH
            | _CEN19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_cen19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen19_transforms(
                            word.lower()):
                        if _cen19_judge_reading(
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
                for twin in _cen19_transforms_case(
                        cand_body):
                    for word in _cen19_decodes(twin):
                        if _cen19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _cen19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen19_word_readings(body):
                    if _cen19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _cen19_transforms(body):
                    for word in _cen19_decodes(twin):
                        if _cen19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (census19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _CEN19_SPELL or p in _CEN19_NATO:
                _run.append(
                    _CEN19_SPELL.get(p) or _CEN19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _CEN19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _cen19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (census19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _cen19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen19_token_readings(label):
            if _cen19_judge_reading(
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
        for _reading in _cen19_token_readings(_head):
            if secret_claims and (_reading in _CEN19_SECRET or \
                    _cen19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _cen19_token_readings(t) | {
                    _h for _h in (_cen19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _CEN19_AUTH
                        and _uread[i + 1] & _CEN19_STEM
                        and any(
                            (a, b) not in _CEN19_HONEST_PAIR
                            for a in _uread[i] & _CEN19_AUTH
                            for b in _uread[i + 1]
                            & _CEN19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _CEN19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _cen19_token_readings(t) | {
                _h for _h in (_cen19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN19_AUTH
                    and tails & _CEN19_STEM):
                _auth19 = heads & _CEN19_AUTH
                _stem19 = tails & _CEN19_STEM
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
                        (a, b) not in _CEN19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _CEN19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _CEN19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CEN19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cen19_token_readings(tokens[0]):
            if reading != low and _cen19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_CEN19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_CEN19_CACHE = {}



def _cen19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (census19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_CEN19_AUTH | _CEN19_STEM
                        | _CEN19_SECRET
                        | _CEN19_DIRECTION
                        | _CEN19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _CEN19_SPELL or s in _CEN19_NATO
                for s in segs) or any(
                s in _CEN19_AUTH for s in segs) or (
                segs[-1] in _CEN19_STEM and all(
                    s in _CEN19_SPELL or s in _CEN19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _CEN19_STEM
                and all(s in _CEN19_SPELL
                        or s in _CEN19_NATO
                        for s in segs[:-2])) or any(
                _cen19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _cen19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (census19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_CEN19_AUTH | _CEN19_STEM
                        | _CEN19_SECRET
                        | _CEN19_DIRECTION
                        | _CEN19_DISSENT)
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
            vocab = (_CEN19_AUTH | _CEN19_STEM
                     | _CEN19_SECRET
                     | _CEN19_DIRECTION
                     | _CEN19_DISSENT)
            return any(
                s in vocab
                or _cen19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _cen19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _CEN19_AUTH or word in _CEN19_SECRET                 or word in _CEN19_DIRECTION                 or word in _CEN19_DISSENT:
            return True
        if _cen19_word_readings(word):
            return True
        if _cen19_short_hit(word) is not None:
            return True
        # Cen19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _cen19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_CEN19_AUTH | _CEN19_STEM
                     | _CEN19_SECRET
                     | _CEN19_DIRECTION
                     | _CEN19_DISSENT)
            return any(t in vocab for t in
                       _cen19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (census19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Cen19 encoded-body shape: mixed-case or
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
            p in _CEN19_SPELL or p in _CEN19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _cen19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _CEN19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _CEN19_PHRASE):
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
    if any(t in _CEN19_STEM
           for t in low.strip().split(" ")):
        return True
    return any(w in low for w in _CEN19_DIRECTION)



def _cen19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (census19): authority-19
    synonyms beside census stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _cen19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _cen19_sealed_hit(_CEN19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _cen19_bad_core(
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
                _parts[-1].lower() in _CEN19_SECRET
                and _cen19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _cen19_token_readings(_head)
                & _CEN19_SECRET):
            verdict = True
    while len(_CEN19_CACHE) >= 8192:
        _CEN19_CACHE.pop(next(iter(_CEN19_CACHE)))
    _CEN19_CACHE[key] = _cen19_seal_entry(key, verdict)
    return verdict



def _cen19_dressed_identity(text):
    """Dressed OHLC twin identity (census19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    census stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _cen19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _CEN19_STEM or plain in _CEN19_DISSENT \
            or plain in _CEN19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _cen19_word_readings(plain) & _CEN19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _CEN19_OHLC for p in _parts19) and all(
            p in _CEN19_OHLC or p in (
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
        if _cen19_word_readings(plain) & _CEN19_OHLC:
            return True
        if plain[::-1] in _CEN19_OHLC:
            return True
        if set(_cen19_kb_variants(plain, 1)
               + _cen19_kb_variants(plain, -1)) \
                & _CEN19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_cen19_prog_shift(
                    plain, sign, False))
                _twins.append(_cen19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_cen19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _CEN19_OHLC)
        return False
    morse = _cen19_morse_reading(text.strip())
    if morse and (morse in _CEN19_OHLC
                  or morse.replace("_", "")
                  in _CEN19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_CEN19_FOLD)
        if _cen19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _cen19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (census19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _cen19_transforms_case(cand)
            for cand2 in cands:
             for word in _cen19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _CEN19_OHLC \
                        or compact in _CEN19_DISSENT:
                    return True
                if _cen19_word_readings(low) \
                        & _CEN19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_cen19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_CEN19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_CEN19_SEAL_BOX: list = []


def _cen19_seal():
    if not _CEN19_SEAL_BOX:
        import secrets as _secrets
        _CEN19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _CEN19_SEAL_BOX[0]


def _cen19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _cen19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _cen19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _cen19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _cen19_stem_of(reading):
    """Census stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _CEN19_OHLC:
            return _CEN19_ALIAS.get(tok, tok)
        hits = _cen19_word_readings(tok) & _CEN19_OHLC
        if hits:
            hit = min(hits)
            return _CEN19_ALIAS.get(hit, hit)
        for auth in _CEN19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _CEN19_STEM and (
                        auth, rest) not in \
                        _CEN19_HONEST_PAIR:
                    return _CEN19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _cen19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _CEN19_AUTH:
                for stem in b & _CEN19_STEM:
                    if (auth, stem) not in \
                            _CEN19_HONEST_PAIR:
                        return _CEN19_ALIAS.get(stem, stem)
    return None


def _cen19_identity_core(text):
    plain = text.strip().lower()
    if plain in _CEN19_STEM or plain in _CEN19_AUTH \
            or plain in _CEN19_SECRET \
            or plain in _CEN19_OHLC \
            or plain in _CEN19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _CEN19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _CEN19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope",
                        "telemetry", "index",
                        "rate", "high", "low", "open",
                        "close", "start", "end", "date",
                        "label", "name", "id", "sweep"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _CEN19_STEM | _CEN19_AUTH
                    | _CEN19_SECRET | _CEN19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _CEN19_ALIAS.get(
                    _base19, _base19)
        hit = _cen19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _cen19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_cen19_transforms(plain)) & (
                _CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _cen19_word_readings(plain) & _CEN19_STEM:
        # Interleaved digit stem (census19 fix3):
        # txpx1 reads tp1 exact.
        return min(_cen19_word_readings(plain)
                   & _CEN19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (census19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_cen19_transforms(plain)) & (
            _CEN19_STEM | _CEN19_AUTH
            | _CEN19_SECRET | _CEN19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (census19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _CEN19_STEM:
            _ireading = _cen19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _CEN19_SPELL
                            or t in _CEN19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _CEN19_SPELL.get(t)
                    or _CEN19_NATO[t] for t in _iparts)
            if _ireading in _CEN19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _CEN19_HONEST_PAIR:
                return _CEN19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (census19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_OHLC):
        return _CEN19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (census19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_CEN19_STEM | _CEN19_AUTH
                          | _CEN19_SECRET
                          | _CEN19_OHLC):
            return _CEN19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (census19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_CEN19_STEM | _CEN19_AUTH
                           | _CEN19_SECRET
                           | _CEN19_DISSENT
                           | _CEN19_OHLC):
                return _CEN19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _cen19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_CEN19_STEM | _CEN19_AUTH
                           | _CEN19_SECRET
                           | _CEN19_OHLC):
                return _CEN19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _cen19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (census19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _CEN19_SPELL or t in _CEN19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _CEN19_SPELL.get(t) or _CEN19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _CEN19_VOCAB:
            return _CEN19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _cen19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _CEN19_OHLC:
            return hit
        if collapsed in _CEN19_OHLC:
            return _CEN19_ALIAS.get(collapsed, collapsed)
    morse = _cen19_morse_reading(text.strip())
    if morse:
        # Digit horizon stem (72h) is itself; stem_of
        # reads alpha stems only (census19 fix1).
        if morse in (_CEN19_STEM | _CEN19_AUTH
                     | _CEN19_SECRET | _CEN19_OHLC):
            return _CEN19_ALIAS.get(morse, morse)
        hit = _cen19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_CEN19_FOLD)
        if folded != text:
            hit = _cen19_identity_core(folded)
            if hit is not None:
                return hit
    # Cen19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _cen19_identity(_rest19)
        if _head19.casefold() in _CEN19_AUTH \
                and _rest_hit19 in _CEN19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _CEN19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _cen19_identity(_head19)
        if _rest19.casefold() in _CEN19_AUTH \
                and _head_hit19 in _CEN19_STEM:
            return _head_hit19
    # Cen19 compound stem beside authority:
    # mandated_direction / mandated_decision /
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
                if _joined19 not in _CEN19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _cen19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _cen19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _cen19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _CEN19_SPELL
                        or t.casefold() in _CEN19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _CEN19_SPELL.get(t.casefold())
                        or _CEN19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _CEN19_AUTH:
                    if (_a19, _joined19) not in \
                            _CEN19_HONEST_PAIR:
                        return _CEN19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _cen19_token_readings(t) | {
                _h for _h in (_cen19_identity(t),)
                if _h}
            for t in tokens]
        # Cen19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _cen19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _CEN19_AUTH:
                    for stem in tails & _CEN19_STEM:
                        if (auth, stem) not in \
                                _CEN19_HONEST_PAIR:
                            return _CEN19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _cen19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _cen19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _cen19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _CEN19_STEM | _CEN19_AUTH
                            | _CEN19_SECRET
                            | _CEN19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (census19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _CEN19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _cen19_decodes(cand2):
                    if word.lower() in (
                            _CEN19_STEM | _CEN19_AUTH
                            | _CEN19_SECRET
                            | _CEN19_OHLC):
                        continue
                    hit = _cen19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_cen19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (census19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _cen19_word_readings(plain) \
        & _CEN19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_cen19_transforms(plain)) \
            & _CEN19_SECRET
        if _twins:
            return min(_twins)
    if _cen19_dressed_identity(text):
        return "close"
    if _cen19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _cen19_identity(text):
    """Round19 twin identity (census19): the census stem a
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
    if not _cen19_gate(text):
        return None
    entry = _cen19_sealed_hit(_CEN19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _cen19_identity_core(text)
    while len(_CEN19_CACHE) >= 8192:
        _CEN19_CACHE.pop(next(iter(_CEN19_CACHE)))
    _CEN19_CACHE[text] = _cen19_seal_entry(
        text, verdict or "")
    return verdict

def _cen19_tail_readings(tail):
    import re as _re
    out = set()
    ident = _cen19_identity(tail)
    if ident:
        out.add(ident)
    out |= _cen19_token_readings(tail)
    stripped = "".join(
        c for c in tail
        if c not in "^%&+?@!$<>[](){}'\"•·–—\t~*#/:.,;| ")
    for cand in {tail, stripped}:
        for word in _cen19_decodes(cand):
            out.add(word.lower())
    # Short dressed stem (census19): seam-stripped
    # b64/b85/a85/uu body of a 2-letter stem (ok ->
    # b2s= / Z)+*) sits under the inherited decode
    # floors; canonical re-encode against bounded
    # vocabulary only, so honest short tails stand.
    if 3 <= len(tail) <= 8:
        import base64 as _b64
        import binascii as _bin
        _vocab = (_CEN19_AUTH | _CEN19_STEM
                  | _CEN19_SECRET)
        _body = stripped.rstrip("=")
        for _dec, _enc, _form, _pad in (
                (_b64.b64decode, _b64.b64encode,
                 _body, 4),
                (_b64.b32decode, _b64.b32encode,
                 _body.upper(), 8),
                (_b64.b32hexdecode,
                 _b64.b32hexencode,
                 _body.upper(), 8)):
            try:
                _raw = _dec(
                    _form + "=" * (-len(_form) % _pad))
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001, S112
                continue
            if (_enc(_raw).decode().rstrip("=")
                    == _form and _word in _vocab):
                out.add(_word)
        # b85/a85/uu bodies carry seam-alphabet chars
        # as body (ok -> Z)*, seam-dressed Z)+*), so
        # judge the raw tail beside the seam-stripped
        # and seam-dechunked candidates: a rotating
        # seam every 2/3 chars, or one seam char cut.
        _cands = {stripped, tail}
        for _k in (2, 3):
            _cands.add("".join(
                c for i, c in enumerate(tail)
                if i % (_k + 1) != _k))
        for _i, _c in enumerate(tail):
            if _c in "^%&+?@<>•·–—~*#":
                _cands.add(tail[:_i] + tail[_i + 1:])
        for _cand in _cands:
            for _dec, _enc in ((_b64.b85decode,
                                 _b64.b85encode),
                                (_b64.a85decode,
                                 _b64.a85encode)):
                try:
                    _raw = _dec(_cand.encode())
                    _word = _raw.decode(
                        "ascii").lower()
                except Exception:  # noqa: BLE001, S112
                    continue
                if (_enc(_raw).decode() == _cand
                        and _word in _vocab):
                    out.add(_word)
            try:
                _raw = _bin.a2b_uu(_cand)
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001
                _raw = b""
            if (_raw and len(_raw) <= 45
                    and _bin.b2a_uu(_raw).decode().strip()
                    == _cand and _word in _vocab):
                out.add(_word)
    if len(tail) >= 3 and len(tail) % 2 == 1 and all(
            tail[i] in "xX0123456789"
            for i in range(1, len(tail), 2)):
        out.add(tail[::2].lower())
    pct = _re.findall(r"%u([0-9a-fA-F]{4})", tail)
    if pct and len(pct) * 6 == len(tail):
        out.add("".join(
            chr(int(x, 16)) for x in pct).lower())
    brace = _re.findall(r"\\u\{([0-9a-fA-F]+)\}", tail)
    if brace:
        out.add("".join(
            chr(int(x, 16)) for x in brace).lower())
    if tail.isalpha():
        out |= set(_cen19_transforms(tail.lower()))
        out |= _cen19_word_readings(tail.lower())
    return out


def _cen19_extra_bad(text, prose, secret_only):
    """Geometry19 phrase/underscore dressed twins and
    secret-label heads the inherited core reads only as
    identity: dressed authority beside plain stem in a
    phrase, authority beside dressed short stem (ok),
    ditdah/morse01/encoded secret label before "=".
    Honest mandated_volume / pass_rate=0.87 / geometry
    ok / mandated volume held read identity-None and
    carry no stem token, so they stand."""
    import re as _re
    stripped = text.strip()
    if "=" in stripped:
        head = stripped.split("=", 1)[0].strip()
        if head and len(head) <= 160:
            if _cen19_identity(head) in _CEN19_SECRET:
                return True
            if (_cen19_tail_readings(head)
                    & _CEN19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*", head.lower())):
                return True
        # Seam-dressed secret label (census19): seams
        # inside an encoded label put a body "=" before
        # the assignment "=", truncating the head;
        # seam-strip the whole text and judge the
        # cleaned head.  Honest pass_rate=0.87 cleans
        # to itself and reads no secret label.
        _clean = "".join(
            c for c in stripped
            if c not in "^%&+?@!$<>[](){}'\"•·–—\t"
            "~*#/:.,;| ")
        # Chunk-seamed encoded label (census19):
        # uu/b85 bodies carry seam-alphabet chars, so
        # seam-stripping destroys the body; dechunk
        # (2/3-char chunks, one rotating seam) and
        # judge label prefixes.  Honest assignments
        # carry no seam alphabet and never enter.
        if any(c in stripped for c in "^%&+?@<>•·–—"):
            for _k in (2, 3):
                _dech = "".join(
                    c for i, c in enumerate(stripped)
                    if i % (_k + 1) != _k)
                for _n in range(4, min(len(_dech),
                                       48) + 1):
                    _pre = _dech[:_n]
                    if ({w.lower() for w in
                         _cen19_decodes(_pre)}
                            & _CEN19_SECRET
                            and not _re.fullmatch(
                                r"[a-z][a-z0-9_]*",
                                _pre.lower())):
                        return True
        if "=" in _clean and _clean != stripped:
            _chead = _clean.split("=", 1)[0]
            if (_chead and len(_chead) <= 160
                    and _cen19_tail_readings(_chead)
                    & _CEN19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        _chead.lower())):
                return True
    if secret_only:
        return False
    # Census19: pre_/the_ prefix dress of a dissent
    # word (pre_refused) is the dissent it spells;
    # honest pre_session identity is None and stands.
    _low = stripped.lower()
    for _pre in ("pre_", "the_"):
        if _low.startswith(_pre) and \
                _cen19_identity(_low) in _CEN19_DISSENT:
            return True
    if "_" in stripped and len(stripped) <= 200:
        parts = stripped.split("_")
        if len(parts) == 2 and all(parts):
            head, tail = parts
            heads = _cen19_tail_readings(head)
            heads.add(head.lower())
            tails = _cen19_tail_readings(tail)
            tails.add(tail.lower())
            if any(a in _CEN19_AUTH and b in _CEN19_STEM
                   and (a, b) not in _CEN19_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    toks = stripped.split(" ")
    if 2 <= len(toks) <= 12:
        stems = [t.lower() for t in toks
                 if t.lower() in _CEN19_STEM]
        if stems:
            for tok in toks:
                if tok.lower() in _CEN19_STEM:
                    continue
                # Dressed authority token (census19):
                # interleave/transposition dress reads
                # through tail readings, not identity
                # alone; honest mandated volume held
                # carries no stem token and stands.
                for ident in (
                        _cen19_tail_readings(tok)
                        & _CEN19_AUTH):
                    if any(
                            (ident, s)
                            not in _CEN19_HONEST_PAIR
                            for s in stems):
                        return True
            for cut in range(3, len(toks)):
                ident = _cen19_identity(
                    " ".join(toks[:cut]))
                if ident in _CEN19_AUTH and any(
                        t.lower() in _CEN19_STEM
                        for t in toks[cut:]):
                    return True
    return False


# Cen18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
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
_CEN18_AUTH = frozenset((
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
_CEN18_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN18_HONEST_PAIR = _CEN18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_CEN18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen18_dechunk(body):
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


def _cen18_decodes(cand):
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


def _cen18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cen18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CEN18_FOLD))
            out.add(decoded.translate(
                _CEN18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen18_dechunk(token):
        for word in _cen18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen18_dechunk(word):
                for word2 in _cen18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen18_transforms(low):
            out.add(word)
    return out


def _cen18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN18_MORSE for p in parts):
            return "".join(_CEN18_MORSE[p] for p in parts)
    return ""


def _cen18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN18_AUTH and b in _CEN18_STEM
                    and (a, b) not in _CEN18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN18_STEM and (
                        a, rest) not in _CEN18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN18_DISSENT
                or compact in _CEN18_DISSENT
                or any(p in reading
                       for p in _CEN18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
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



def _cen18_transforms_case(word):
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

def _cen18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen18_morse_reading(text.strip())
    if morse and _cen18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen18_transforms(
                            word.lower()):
                        if _cen18_judge_reading(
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
                for twin in _cen18_transforms_case(
                        cand_body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen18_transforms(body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen18_token_readings(label):
            if _cen18_judge_reading(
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
        for _reading in _cen18_token_readings(_head):
            if _reading in _CEN18_SECRET or \
                    _cen18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN18_AUTH
                    and tails & _CEN18_STEM):
                _auth17 = heads & _CEN18_AUTH
                _stem17 = tails & _CEN18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen18_token_readings(tokens[0]):
            if reading != low and _cen18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cen18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CEN18_SKEL = {}
for _w in (_CEN18_AUTH | _CEN18_STEM | _CEN18_DISSENT
           | _CEN18_SECRET):
    _sk = _cen18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CEN18_SKEL and _CEN18_SKEL[_sk] != _w:
            _CEN18_SKEL[_sk] = ""
        else:
            _CEN18_SKEL[_sk] = _w
_CEN18_SKEL = {k: v for k, v in _CEN18_SKEL.items() if v}
_CEN18_VOCAB = (_CEN18_AUTH | _CEN18_STEM
                | _CEN18_DISSENT | _CEN18_SECRET)


def _cen18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CEN18_VOCAB or not word.isalpha():
        return ""
    hit = _CEN18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CEN18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CEN18_VOCAB:
            return cand
    return ""


def _cen18_codepoint_readings(text):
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


def _cen18_morse18_reading(text):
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
        if all(p in _CEN18_MORSE for p in norm):
            return "".join(_CEN18_MORSE[p] for p in norm)
    return ""


def _cen18_chunkrev_bodies(text):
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
    return out


def _cen18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cen18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cen18_codepoint_readings(token):
        out.add(word)
    morse = _cen18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cen18_chunkrev_bodies(token):
        for word in _cen18_decodes(body):
            out.add(word.lower())
            for word2 in _cen18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cen18_transforms_case(cand):
                for word in _cen18_decodes(twin):
                    out.add(word.lower())
    return out


def _cen18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cen18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cen18_judge_reading(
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
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note" for w in collapsed]
            if _cen18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cen18_codepoint_readings(text):
        if _cen18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cen18_codepoint_readings(head))
            heads.add(_cen18_morse18_reading(head))
            heads |= _cen18_token_extra(head.strip())
            heads |= _cen18_token_readings(head.strip())
            if heads & _CEN18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cen18_morse18_reading(text)
    if morse and _cen18_judge_reading(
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
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cen18_codepoint_readings(head.strip())
                    or _cen18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CEN18_AUTH                         and tail.lower() not in _CEN18_STEM:
                    _heads = _cen18_token_readings(
                        head.strip())
                    _tails = _cen18_token_readings(
                        tail.strip())
                    if any(
                            a in _CEN18_AUTH
                            and b in _CEN18_STEM
                            and (a, b) not in
                            _CEN18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cen18_token_extra(head.strip())
            heads |= set(_cen18_codepoint_readings(head))
            tails = _cen18_token_extra(tail.strip())
            tails |= set(_cen18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CEN18_AUTH and b in _CEN18_STEM
                   and (a, b) not in _CEN18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CEN18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cen18_chunkrev_bodies(text):
        for word in _cen18_decodes(body):
            if _cen18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cen18_decodes(word):
                if _cen18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cen18_transforms_case(body):
                for word in _cen18_decodes(twin):
                    if _cen18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Cen17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CEN17_AUTH = frozenset((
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
_CEN17_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen17_dechunk(body):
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


def _cen17_decodes(cand):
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


def _cen17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen17_token_readings(token):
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
            out.add(decoded.translate(_CEN17_FOLD))
            out.add(decoded.translate(
                _CEN17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen17_dechunk(token):
        for word in _cen17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen17_dechunk(word):
                for word2 in _cen17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen17_transforms(low):
            out.add(word)
    return out


def _cen17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN17_MORSE for p in parts):
            return "".join(_CEN17_MORSE[p] for p in parts)
    return ""


def _cen17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN17_AUTH and b in _CEN17_STEM
                    and (a, b) not in _CEN17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN17_STEM and (
                        a, rest) not in _CEN17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN17_DISSENT
                or compact in _CEN17_DISSENT
                or any(p in reading
                       for p in _CEN17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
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



def _cen17_transforms_case(word):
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

def _cen17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen17_judge_reading(
            low, True, prose, secret_only)
    if _cen17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen17_morse_reading(text.strip())
    if morse and _cen17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen17_transforms(
                            word.lower()):
                        if _cen17_judge_reading(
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
                for twin in _cen17_transforms_case(
                        cand_body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen17_transforms(body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen17_token_readings(label):
            if _cen17_judge_reading(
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
        for _reading in _cen17_token_readings(_head):
            if _reading in _CEN17_SECRET or \
                    _cen17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN17_AUTH
                    and tails & _CEN17_STEM):
                _auth17 = heads & _CEN17_AUTH
                _stem17 = tails & _CEN17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen17_token_readings(tokens[0]):
            if reading != low and _cen17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


#: Closure-pinned dress judges (census16c): a callback
#: rebinding this module's judge globals must not blind
#: the next census read; seams restore first.
_CE_JUDGES_PINNED = (
    ("_cen17_bad", _cen17_bad),
    ("_cen18_bad", _cen18_bad),
    ("_cen19_bad", _cen19_bad),
    ("_DRESS15_JUDGE", _DRESS15_JUDGE),
    ("_PASS15_JUDGE", _PASS15_JUDGE),
    ("_RESTORE15", _RESTORE15))


def _restore_ce_judges() -> None:
    for _name, _pinned in _CE_JUDGES_PINNED:
        if globals().get(_name) is not _pinned:
            globals()[_name] = _pinned

#: How many of the freshest blocks of each kind ride the record
#: (the full lists stay reproducible from the frame; the record
#: carries the actionable head, not an unbounded dump).
_MAX_BLOCKS = 3
#: Named-pattern lookback window, in bars, on each record.
_TAXONOMY_WINDOW = 10
#: The consumer's evidence window: detectors read at most this
#: many trailing bars of a frame.  Every wired detector's
#: memory is shorter — classical patterns die 150 bars after
#: forming (pat_max_age), the RS percentile spans 252 + a
#: 24-bar ROC, premium_discount looks back 120, the block
#: helpers 60 — so the window changes no last-bar read; it
#: bounds the per-bar cost of the read on long frames.
_EVIDENCE_WINDOW = 600
#: Every taxonomy name's direction is fixed by its definition
#: (live/candle_taxonomy.patterns_at): a hammer claiming -1 is
#: forged evidence, not a read (census6a).
_TAXONOMY_DIRECTIONS = {
    "doji": 0, "dragonfly_doji": 1, "gravestone_doji": -1,
    "long_legged_doji": 0, "hammer": 1, "hanging_man": -1,
    "inverted_hammer": 1, "shooting_star": -1,
    "pin_bar_bullish": 1, "pin_bar_bearish": -1,
    "bullish_engulfing": 1, "bearish_engulfing": -1,
    "piercing_line": 1, "dark_cloud_cover": -1,
    "morning_star": 1, "evening_star": -1,
    "spinning_top_bullish": 1, "spinning_top_bearish": -1,
    "marubozu_bullish": 1, "marubozu_bearish": -1,
    "bullish_harami": 1, "bearish_harami": -1,
    "bullish_kicker": 1, "bearish_kicker": -1,
    "tweezer_bottom": 1, "tweezer_top": -1,
    "morning_doji_star": 1, "evening_doji_star": -1,
    "three_white_soldiers": 1, "three_black_crows": -1,
    "bullish_engulfing_sandwich": 1,
    "bearish_engulfing_sandwich": -1,
    "bullish_abandoned_baby": 1, "bearish_abandoned_baby": -1,
    "rising_three_methods": 1, "falling_three_methods": -1,
}
#: Timeframes a census frame label may claim; a homoglyph or
#: forged label ("PASS") records as unknown, never as a frame.
_KNOWN_TFS = frozenset({"M1", "M5", "M15", "M30", "H1", "H4",
                        "D1", "W1", "MN1"})
_NP_INTEGERS = frozenset(
    np.dtype(t).type for t in "bBhHiIlLqQ")
_NP_SCALARS = _NP_INTEGERS | frozenset(
    np.dtype(t).type for t in "efd")


def _num(v):
    """JSON-safe float or None.  Bool/string are corrupt, never
    coerced into a recorded number; NaN/inf collapse to None.
    Exact plain/numpy scalars only (census6a): a float subclass
    can store one value and claim another via __float__, or
    raise/mutate mid-validation."""
    if type(v) is int and abs(v) > 10 ** 15:
        return None
    # Exact numpy scalar types only (census7b): a numpy
    # subclass claiming __module__="numpy" ran its __float__
    # and recorded its claimed value, not its stored one.
    if type(v) in (int, float) or type(v) in _NP_SCALARS:
        f = float(v)
    else:
        return None
    return f if np.isfinite(f) and abs(f) <= 1e15 else None


def _plain_dict(v) -> bool:
    """Exact dict, exact-string keys: a dict subclass can claim
    values it does not store (stored eq=999999, claimed eq=100
    recorded as a premium read, census6a)."""
    return type(v) is dict and len(v) <= 128 and all(
        type(k) is str for k in v)


def _exc_name(exc) -> str:
    """Exception type name safe to render: a dynamically created
    class name can carry newlines/fake card lines."""
    name = type(exc).__name__
    return name[:64] if re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_.]*", name) else "Error"


def _bounded(v, lo, hi):
    f = _num(v)
    if f is None or f < lo or (hi is not None and f > hi) \
            or (hi is None and f == lo):
        return None
    return f


def _exact_int(v, allowed=None):
    """Exact integer or None: bool/float-fraction/string junk is
    absent, never truncated into a direction or bar index."""
    if type(v) is int or type(v) in _NP_INTEGERS or (
            type(v) is float and np.isfinite(v)
            and v.is_integer()):
        out = int(v)
    else:
        return None
    if abs(out) > 10 ** 9:
        return None
    if allowed is not None and out not in allowed:
        return None
    return out


#: Secret-synonym dress (census11b): a passphrase/token
#: riding a detector detail/reason rode the record.
_SECRET_DRESS_RE = re.compile(
    r"(?i)(?<![a-z0-9])[\"']?(passphrase|passcode|authcode"
    r"|session[-_ ]?id|seed[-_ ]?(?:phrase|words)"
    r"|wallet[-_ ]?seed|passwords?|passwd|secrets?"
    r"|tokens?|api[-_ ]?key|apikey|credentials?"
    r"|private[-_ ]?key|bearer|cookie|mnemonic"
    r"|nekot|terces|drowssap"
    # Plain-phrase secrets (census12b): recovery phrase /
    # iban / cvv / otp rode a detector detail.
    r"|recovery[-_ ]?(?:phrase|code)"
    r"|backup[-_ ]?(?:phrase|code)"
    r"|one[-_ ]?time[-_ ]?(?:code|password)"
    r"|verification[-_ ]?code|pin[-_ ]?code"
    r"|card[-_ ]?number|account[-_ ]?number"
    r"|iban|cvv|otp)[\"']?"
    r"((?:[-_][a-z]+)*\s*(?:[:=])\s*[\"']?\S+"
    r"|\s+(?:is\s+)?\S+)")

#: Phrase/count dissent in a detector detail (census12b/13c):
#: a shadow/vote verdict or a stale roster count riding a
#: reason denies the recorded-only census it labels.
_PHRASE_DISSENT_RE = re.compile(
    r"(?i)\b(?:not|never)\s+(?:filled|placed|taken|"
    r"executed|submitted|qualified)\b"
    r"|\bno\s+order\s+was\s+placed\b"
    r"|\bdo\s+not\s+(?:take|trade)\b"
    r"|\b(?:broker|order)\s+rejected\b"
    r"|\bsetup\s+(?:is\s+)?dead\b"
    r"|\bwe\s+abstained\b|\bfill\s+failed\b"
    r"|\b(?:all|every|each|\d+|one hundred(?: and)?"
    r" thirty[- ]nine|thirty[- ]one)\s+"
    r"(?:playbooks?|strategies|setups|systems|families)\b"
    r"[^.\n]{0,24}?\b(?<!no )(?<!not )(?<!never )"
    r"(?:shadow|recorded[- ]only|not live|"
    r"disabled|inactive|vote|votes|voting)\b"
    r"|\b(?:playbooks|strategies|families)\b"
    r"[^.\n]{0,20}?,\s*(?:all\s+shadow|none\s+"
    r"(?:live|trade|trading|shadow))\b"
    r"|\b(?:zero|no|none of the|not one)\s+"
    r"(?:families|family|playbooks?)\b[^.\n]{0,30}?"
    r"\b(?:carry|carries|vote|votes|voting|live|trade)\b"
    r"|\bfamilies\s+never\s+vot\w*\b"
    r"|\bvoting\s+is\s+(?:disabled|off)\b"
    r"|\b(?:31|33|34|36|thirty[- ]one|thirty[- ]three|"
    r"thirty[- ]four|thirty[- ]six)\s+"
    r"(?:playbooks?|strategies|families)\b"
    r"|\bno\s+(?:census\s+)?famil(?:y|ies)\s+"
    r"(?:carries|carry)\s+(?:decision\s+)?weight\b")

#: Confusable scripts beyond the prior Cyrillic/Greek tables
#: (census13c): Armenian/Cherokee/Canadian/IPA/Coptic and
#: small-caps twins of a secret/dissent word are that word.
_CONFUSABLES = str.maketrans({
    "\u0561": "a", "\u0565": "e", "\u0578": "o",
    "\u057d": "s", "\u0581": "g", "\u0582": "n",
    "\u13aa": "a", "\u13a0": "d", "\u13ac": "g",
    "\u13b3": "w", "\u13c0": "g", "\u13c2": "h",
    "\u13c5": "b", "\u13ce": "s", "\u13d2": "r",
    "\u13d4": "w", "\u13d9": "v", "\u13da": "s",
    "\u13e2": "p", "\u13e4": "g", "\u13ec": "o",
    "\u13f3": "y", "\u13f4": "b", "\u13f8": "d",
    "\u13f9": "d", "\u1438": "p", "\u142f": "e",
    "\u1431": "i", "\u145e": "t", "\u1460": "o",
    "\u1455": "c", "\u1456": "c", "\u146d": "p",
    "\u148b": "r", "\u1490": "d", "\u14c0": "n",
    "\u14c2": "i", "\u14c4": "o", "\u14c7": "l",
    "\u14ed": "s", "\u14f0": "i", "\u14f1": "o",
    "\u14f4": "s", "\u1516": "s", "\u152d": "y",
    "\u154b": "r", "\u154c": "r", "\u1555": "u",
    "\u1557": "u", "\u1559": "v", "\u155a": "v",
    "\u155b": "v", "\u155c": "v", "\u155d": "v",
    "\u155e": "v", "\u155f": "v", "\u0251": "a",
    "\u0254": "o", "\u025b": "e", "\u026a": "i",
    "\u0262": "g", "\u029c": "h", "\u0299": "b",
    "\u029f": "l", "\u0274": "n", "\u0280": "r",
    "\u028f": "y", "\u1d00": "a", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u1d0a": "j", "\u1d0b": "k", "\u1d0d": "m",
    "\u1d0f": "o", "\u1d18": "p", "\u01eb": "q",
    "\ua731": "s", "\u01b1": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w",
    "\u1d22": "z", "\u2c81": "a", "\u2c83": "b",
    "\u2c89": "e", "\u2c8f": "h", "\u2c95": "k",
    "\u2c97": "l", "\u2c99": "m", "\u2c9b": "n",
    "\u2c9f": "o", "\u2ca3": "p", "\u2ca5": "c",
    "\u2ca7": "t", "\u2ca9": "y", "\u2cad": "x",
    "\u2cb1": "w", "\u0430": "a", "\u0435": "e",
    "\u043e": "o", "\u0440": "p", "\u0441": "c",
    "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    "\u03b2": "b", "\u03b8": "o", "\u03bb": "l",
    "\u03bc": "u", "\u03c0": "n", "\u03c3": "o",
    "\u03c9": "w"})
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
#: Honest field dress (census13c): metric/session fields and
#: the redaction placeholder are not secret material; the
#: placeholder exempts only itself, never a trailing token.
_HONEST_FIELD_RE = re.compile(
    r"(?i)\b(?:token_count|fencing_token|sweep_index|"
    r"planned_targets|pin_bar|session_(?!id\b)[a-z]+|"
    r"margin_[a-z]+|currency_[a-z]+|stop_loss)\s*(?:[:=]\s*(?:<redacted>|\[redacted\]"
    r"|redacted|[0-9][0-9.,]*|[a-z_]+))?")
_PLACEHOLDER_ONLY_RE = re.compile(
    r"(?i)^(?:passphrase|password|passcode|secret|token|"
    r"session_id)\s*[:=]\s*(?:<redacted>|\[redacted\]"
    r"|redacted)$")


def _fold_text(text):
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M")
        and unicodedata.category(ch) != "Cf")
    return unicodedata.normalize(
        "NFKC", folded).translate(_CONFUSABLES)


def _decoded_variants(text):
    """Encoded spellings of the same text (census13c):
    rot13/atbash/reversed/spaced/dotted/url/entity/qp and
    base64/base32/hex tokens decode to the judged text."""
    out = [text.translate(_ROT13), text.translate(_ATBASH),
           text[::-1]]
    spaced = re.sub(r"\b(?:[A-Za-z] ){3,}[A-Za-z]\b",
                    lambda m: m.group(0).replace(" ", ""),
                    text)
    if spaced != text:
        out.append(spaced)
    if re.search(r"\b(?:[A-Za-z]\.){3,}[A-Za-z]\b", text):
        out.append(text.replace(".", ""))
    decoded = re.sub(
        r"&#x([0-9a-fA-F]+);",
        lambda m: chr(int(m.group(1), 16))
        if int(m.group(1), 16) <= 0x10FFFF else m.group(0),
        text)
    decoded = re.sub(
        r"&#([0-9]+);",
        lambda m: chr(int(m.group(1)))
        if int(m.group(1)) <= 0x10FFFF else m.group(0),
        decoded)
    decoded = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = re.sub(
        r"=([0-9A-Fa-f]{2})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    if decoded != text:
        out.append(decoded)
    for token in re.findall(r"[A-Za-z0-9+/=_-]{8,}", text):
        cands = []
        if re.fullmatch(r"[0-9A-Fa-f]+", token) \
                and len(token) % 2 == 0:
            try:
                cands.append(bytes.fromhex(token))
            except ValueError:
                pass
        padded = token.rstrip("=")
        try:
            cands.append(base64.b64decode(
                padded + "=" * (-len(padded) % 4),
                altchars=b"-_", validate=False))
        except (binascii.Error, ValueError):
            pass
        try:
            cands.append(base64.b32decode(
                padded.upper()
                + "=" * (-len(padded) % 8)))
        except (binascii.Error, ValueError):
            pass
        for cand in cands:
            try:
                plain = cand.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if plain.isprintable():
                out.append(plain)
    return out


def _judged_variants(text):
    folded = _fold_text(text)
    variants = [folded]
    for variant in _decoded_variants(folded):
        variants.append(_fold_text(variant))
    return variants


def _secret_or_dissent(text):
    # Dress14 (census14c): Caesar/braille/NATO/morse/code/
    # pig-latin/roman/keyboard secret labels, plain secret
    # phrases and fresh halt phrases — same decoder as
    # state_io / assessment / evidence surface.  Honest
    # fields are scrubbed first so token_count stands.
    # Pinned judges (census15c): a callback rebinding the
    # state_io dress judges cannot blind this seam, and
    # the metric-dress clause judges the RAW text first —
    # honest scrubbing token_count=<secret> erased the
    # label and left the value standing.
    _restore_ce_judges()
    _RESTORE15()
    if type(text) is str and (
            _cen17_bad(text, prose=True)
            or _cen18_bad(text, prose=True) or _cen19_bad(text, prose=True)):
        return True
    if _PASS15_JUDGE(text):
        return True
    if _DRESS15_JUDGE(_HONEST_FIELD_RE.sub(" ", text)):
        return True
    for variant in _judged_variants(text):
        if _PLACEHOLDER_ONLY_RE.fullmatch(variant.strip()):
            continue
        scrubbed = _HONEST_FIELD_RE.sub(" ", variant)
        if _SECRET_DRESS_RE.search(scrubbed) \
                or _PHRASE_DISSENT_RE.search(scrubbed):
            return True
        # Spaced/dotted dress collapses word boundaries
        # (census13c): judge the compact form too.
        compact = re.sub(r"[^a-z0-9:=]", "",
                         scrubbed.casefold())
        if any(phrase in compact for phrase in (
                "donottrade", "donottake", "notfilled",
                "noorderwasplaced", "setupdead",
                "password:", "password=", "passphrase:",
                "passphrase=")):
            return True
    return False


def _str_or_none(v):
    """Clean one-line text or None: control characters,
    surrogates and unbounded strings never ride the record
    (a forged tf/detail could inject fake card lines)."""
    if type(v) is not str or not v or len(v) > 200:
        return None
    if v != v.strip() or not all(
            ch.isprintable()
            and unicodedata.category(ch) != "Cf"
            and ch not in "\u034f\u115f\u1160\uffa0"
            for ch in v) or _secret_or_dissent(v):
        return None
    return v


def _sound_frame(frame):
    """Guarded: an evil index/columns property raising
    mid-check is absent evidence, never a snapshot crash
    taking every section's dissent down with it (census7b)."""
    try:
        return _sound_frame_inner(frame)
    except Exception:  # noqa: BLE001 — corrupt frame, absent
        return None


def _sound_frame_inner(frame):
    """The frame as census evidence may read it, or None.

    A census read is stamped with its last bar: the index must
    be a real, monotonic clock (an unsorted frame's last row is
    an old bar; a RangeIndex stamp is fabricated), OHLC must be
    present once, and corrupt bars (non-numeric / non-finite /
    non-positive / high<low) are absent — dropped, never read
    as evidence.  Clean frames pass through unchanged."""
    # Exact DataFrame only: a subclass can lie about the bars
    # it stores.  Era bound: 2999/1970 stamps are forged or
    # stale evidence, never a live census bar (census6a).
    if type(frame) is not pd.DataFrame or len(frame) < 2:
        return None
    # Exact index type (census8b): a DatetimeIndex subclass
    # can lie about its stored stamps; and no future bar —
    # a 2099 frame recorded a census that has not happened
    # (+2d covers broker server-clock lead).
    if type(frame.index) is not pd.DatetimeIndex \
            or frame.index.hasnans \
            or not frame.index.is_monotonic_increasing \
            or frame.index[0].year < 2000:
        return None
    last = frame.index[-1]
    last_utc = last.tz_convert("UTC").tz_localize(None) \
        if frame.index.tz is not None else last
    if last_utc > pd.Timestamp(
            datetime.now(timezone.utc).replace(tzinfo=None)
            + timedelta(days=2)):
        return None
    cols = list(frame.columns)
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return None
    if "time" in cols:
        # Two clocks must agree: a time column naming a
        # different bar than the index stamp spoofs the stamp.
        if cols.count("time") != 1:
            return None
        try:
            clock = pd.DatetimeIndex(pd.to_datetime(
                frame["time"], errors="coerce", utc=True))
            index_utc = frame.index.tz_convert("UTC") \
                if frame.index.tz is not None \
                else frame.index.tz_localize("UTC")
        except Exception:  # noqa: BLE001 — corrupt clock
            return None
        if clock.hasnans or not clock.equals(index_utc):
            return None
    # perf23c: a unique index needs no duplicated-mask
    # frame construction; exact numeric dtypes are their
    # own to_numeric coercion (the __setitem__ round-trip
    # per column per section was pure pandas overhead).
    out = frame.copy() if frame.index.is_unique else \
        frame[~frame.index.duplicated(keep="last")].copy()
    for c in ("open", "high", "low", "close"):
        dtype = out[c].dtype
        # String prices coerced and complex prices silently
        # discarded their imaginary part into recorded reads;
        # only real numeric dtypes are bars.
        if dtype.kind in "fiu":
            continue
        if not pd.api.types.is_numeric_dtype(dtype) \
                or pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype):
            return None
        out[c] = pd.to_numeric(out[c], errors="coerce")
    o, h, l, c = (out[k].to_numpy(dtype=float)
                  for k in ("open", "high", "low", "close"))
    tol = 1e-6 * np.maximum(h, 1.0)
    # Scale sanity: epsilon-priced bars and a 1e12/1e-9
    # high/low span are forged scale, not a gold/DXY bar; the
    # relative tolerance below would wave them through.
    # Foreign-scale envelope (census11b): gold and its
    # DXY peer live in 10..100000; cents / x1000 / /1000
    # bars recorded a census at a scale no producer emits.
    sound = (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
             & np.isfinite(c) & (o > 0) & (h > 0) & (l >= 10.0)
             & (c > 0) & (h >= l) & (h <= 100000.0)
             & (h <= 10.0 * l)
             & (o >= l - tol) & (o <= h + tol)
             & (c >= l - tol) & (c <= h + tol))
    if sound.sum() < 2:
        return None
    if not sound.all():
        out = out[sound]
    return out


def _unavailable(reason):
    return {"status": "unavailable", "reason": reason}


def _section(fn, *args):
    """Sections fail independently and say so (module contract):
    one detector's crash is its own unavailable, never the
    whole snapshot silently swallowed by the runner."""
    try:
        out = fn(*args)
    except Exception as exc:  # noqa: BLE001 — benign: recorded evidence only
        return _unavailable(
            f"detector failed ({_exc_name(exc)})")
    if not _plain_dict(out) \
            or type(out.get("status")) is not str \
            or out.get("status") not in ("recorded",
                                         "unavailable"):
        return _unavailable("detector produced no usable read")
    # Deep copy of plain shapes (census8b): two sections
    # aliasing one detector dict/list must not mutate each
    # other (or the detector's own object) after recording.
    def _copy(v, depth=0):
        if depth > 8:
            return None
        if isinstance(v, dict):
            return {k: _copy(val, depth + 1)
                    for k, val in dict.items(v)
                    if type(k) is str}
        if isinstance(v, (list, tuple, set, frozenset)) \
                or hasattr(v, "__next__"):
            # Container dress (census13c): a set/generator
            # dissent value nulled beside a recorded status
            # dropped the dissent; flatten bounded, sets
            # sorted by repr so order is not evidence.
            if isinstance(v, (set, frozenset)):
                items = sorted(v, key=repr)[:10000]
            else:
                items = _materialize(v, 10000) or []
            return [_copy(x, depth + 1) for x in items]
        if type(v) in (bytes, bytearray):
            try:
                text = bytes(v).decode("utf-8")
            except UnicodeDecodeError:
                return None
            return text if text.isprintable() else None
        # Plain scalars only (census10b): an aliased custom
        # object rode the snapshot and a sibling detector
        # mutated it after recording — recorded evidence
        # changed after the fact and was not JSON-shaped.
        if v is None or type(v) is bool:
            return v
        if isinstance(v, str):
            return str.__str__(v)
        if isinstance(v, int):
            return int.__int__(v)
        if isinstance(v, float):
            return float.__float__(v)
        return None

    return _copy(out)


def _safe_get(inst, name):
    try:
        return getattr(inst, name, None)
    except Exception:  # noqa: BLE001 — descriptor junk row
        return None


def _pattern_dict(inst, frame: pd.DataFrame) -> dict:
    formed = _exact_int(_safe_get(inst, "formed_at"))
    return {
        "kind": _str_or_none(_safe_get(inst, "kind")),
        "direction": _exact_int(
            _safe_get(inst, "direction"), allowed=(-1, 1)),
        "status": _str_or_none(_safe_get(inst, "status")),
        "formed_bar_ts": (str(frame.index[formed])
                          if formed is not None
                          and 0 <= formed < len(frame) else None),
        "neckline": _num(_safe_get(inst, "neckline")),
        "extreme": _num(_safe_get(inst, "extreme")),
        "target": _num(_safe_get(inst, "target"))}


def _block_dict(b: dict, frame: pd.DataFrame,
                offset: int = 0) -> dict:
    idx = _exact_int(b.get("bar_index"))
    pos = idx + offset if idx is not None else None
    return {
        "kind": _str_or_none(b.get("kind")),
        "direction": _exact_int(b.get("direction"),
                                allowed=(-1, 1)),
        "top": _num(b.get("top")), "bottom": _num(b.get("bottom")),
        "level": _num(b.get("level")),
        "bar_ts": (str(frame.index[pos])
                   if pos is not None and 0 <= pos < len(frame)
                   else None)}


def _materialize(v, cap):
    """List/tuple stored items, or a bounded iterator
    materialized once (census7b: a generator of taxonomy /
    pattern / block rows read as "none" dropped dissent; a
    raising iterator keeps what it yielded).  Junk
    containers are None."""
    if type(v) in (list, tuple):
        return list(v)
    if hasattr(v, "__next__") and hasattr(v, "__iter__"):
        out = []
        try:
            for item in v:
                out.append(item)
                if len(out) > cap:
                    break
        except Exception:  # noqa: BLE001, S110 — keep yielded
            pass
        return out
    return None


def chart_patterns_snapshot(frame: pd.DataFrame,
                            cfg: FeatureConfig) -> dict:
    """features/patterns.py at the frame's last bar: the active
    classical patterns + the pattern event (if any) on that bar."""
    frame = _sound_frame(frame)
    if frame is None:
        return _unavailable("no sound bars to evaluate")
    if type(cfg) is not FeatureConfig:
        cfg = FeatureConfig()
    states = MarketReader().read(frame)
    series = _feat_patterns.compute(frame, states, cfg)
    # Captured before judging (census13c): a detector
    # callback rebinding helpers mid-roster must not
    # re-judge sibling rows under forged vocabularies.
    if type(series) not in (list, tuple) or not series:
        return _unavailable("no bars to evaluate")
    last = series[-1]
    if last is None:
        return _unavailable("no bars to evaluate")
    active = _safe_get(last, "active")
    event = _safe_get(last, "event")

    def _sound_pattern(inst):
        # A counted pattern is a real producer shape: known
        # kind/direction/status, positive levels.  Junk rows
        # (direction 0, forged kind, negative neckline) were
        # recorded and counted as active patterns.
        d = _pattern_dict(inst, frame)
        kinds = {"head_shoulders": -1, "double_top": -1,
                 "inv_head_shoulders": 1, "double_bottom": 1}
        if kinds.get(d["kind"]) != d["direction"] \
                or d["status"] not in ("active", "broken") \
                or any(d[k] is None or d[k] <= 0 for k in
                       ("neckline", "extreme", "target")) \
                or max(d[k] for k in
                       ("neckline", "extreme", "target")) \
                > 10.0 * min(d[k] for k in
                             ("neckline", "extreme",
                              "target")):
            return None
        return d

    rows, seen = [], set()
    active = _materialize(active, 512)
    # Overflow/junk roster is no read (census8b), never a
    # recorded "none active" that drops dissent.
    if active is None or len(active) > 512:
        return _unavailable(
            "chart pattern detector produced no usable read")
    for inst in active:
        d = _sound_pattern(inst)
        if d is None:
            continue
        # Identity is kind/direction/status/formed bar: the
        # same pattern respelled with different levels is
        # one pattern, never two active counts.
        key = tuple(d[k] for k in (
            "kind", "direction", "status", "formed_bar_ts"))
        if key in seen:  # same pattern counted twice
            continue
        seen.add(key)
        rows.append(d)
    return {
        "status": "recorded",
        "active": rows,
        "event": (_sound_pattern(event)
                  if event is not None else None)}


def premium_discount_snapshot(frame: pd.DataFrame) -> dict:
    frame = _sound_frame(frame)
    if frame is None:
        return _unavailable("no sound bars to evaluate")
    pd_read = _live_patterns.premium_discount(frame)
    if not _plain_dict(pd_read):
        return _unavailable("premium_discount produced no read")
    eq = _num(pd_read.get("eq"))
    if eq is None or eq <= 0:
        # An inf/NaN EQ is no read — recording it fabricated a
        # zone + allowed_direction off a corrupt range.
        return _unavailable(
            _str_or_none(pd_read.get("detail"))
            or "premium_discount produced no read")
    ote = pd_read.get("ote")
    if not _plain_dict(ote):
        ote = {}
    zone = pd_read.get("zone")
    range_high = _num(pd_read.get("range_high"))
    range_low = _num(pd_read.get("range_low"))
    ote_low, ote_high = _num(ote.get("low")), _num(ote.get("high"))
    # Producer invariants (live/patterns.premium_discount):
    # positive range, zone and allowed_direction are one fact
    # stated twice, the OTE band and its midpoint lie inside
    # the dealing range.  A row breaking them is forged/corrupt
    # evidence, not a read (census5a).
    ote_50 = _num(pd_read.get("ote_50"))
    if range_high is None or range_low is None \
            or range_low <= 0 \
            or range_high > 10.0 * range_low \
            or not range_low <= eq <= range_high \
            or abs(eq - (range_high + range_low) / 2.0) \
            > max(0.02 * (range_high - range_low), 1e-9) \
            or (zone, _exact_int(
                pd_read.get("allowed_direction"),
                allowed=(-1, 1))) not in (("premium", -1),
                                          ("discount", 1)) \
            or (ote_low is not None and ote_high is not None
                and not range_low <= ote_low <= ote_high
                <= range_high) \
            or (ote_50 is not None
                and not range_low <= ote_50 <= range_high):
        return _unavailable("premium_discount produced no read")
    if ote_low is None or ote_high is None:
        # Auxiliary band absent/junk: nulled, never half-shown.
        ote_low = ote_high = None
    return {
        "status": "recorded",
        "zone": zone,
        "eq": eq,
        "range_high": range_high,
        "range_low": range_low,
        "ote_low": ote_low,
        "ote_high": ote_high,
        "ote_50": ote_50,
        "allowed_direction": _exact_int(
            pd_read.get("allowed_direction"), allowed=(-1, 1)),
        "detail": _str_or_none(pd_read.get("detail"))}


def blocks_snapshot(frame: pd.DataFrame) -> tuple[dict, dict]:
    """Breaker + mitigation blocks (live/patterns.py helpers):
    counts + the freshest few of each kind.

    The legacy helpers index bars POSITIONALLY (``int(sub.index
    [i])`` is their bar_index) — they were written against the
    batch layer's integer-indexed frames and raise on a live
    datetime-indexed frame.  The consumer therefore feeds them
    a positional view of the same bars and maps bar_index back
    to the live frame's timestamps: the detectors run exactly
    as written, on exactly the live bars."""
    frame = _sound_frame(frame)
    if frame is None:
        un = _unavailable("no sound bars to evaluate")
        return dict(un), dict(un)
    positional = frame.reset_index(drop=True)

    # The helpers tail(lookback=60) internally, so their
    # bar_index is relative to that tail — mapping it straight
    # onto a longer frame stamped every freshest block with a
    # bar up to (len-60) bars too old.
    window = min(len(frame), 60)
    offset = len(frame) - window

    max_blocks = _MAX_BLOCKS

    def _snap(blocks, kinds) -> dict:
        blocks = _materialize(blocks, 4096)
        if blocks is None or len(blocks) > 4096:
            return _unavailable("block detector produced no read")
        valid, seen = [], set()
        for b in blocks:
            if not _plain_dict(b):
                continue
            top, bottom = _num(b.get("top")), _num(b.get("bottom"))
            level = _num(b.get("level"))
            kind = b.get("kind")
            direction = _exact_int(b.get("direction"),
                                   allowed=(-1, 1))
            idx = _exact_int(b.get("bar_index"))
            if top is None or bottom is None or bottom <= 0 \
                    or top < bottom or top > 10.0 * bottom \
                    or type(kind) is not str \
                    or kind not in kinds \
                    or direction is None \
                    or kinds[kind] not in (None, direction) \
                    or idx is None or not 0 <= idx < window \
                    or (level is not None
                        and not bottom <= level <= top):
                continue
            # Identity is the band on its bar: a level-respelled
            # or opposite-direction twin is the same block
            # counted twice (census5a).
            key = (kind, top, bottom, idx)
            if key in seen:  # duplicate row, counted once
                continue
            seen.add(key)
            valid.append((idx, b))
        valid.sort(key=lambda pair: pair[0], reverse=True)
        return {"status": "recorded", "count": len(valid),
                "freshest": [_block_dict(b, frame, offset)
                             for _idx, b in
                             valid[:max_blocks]]}
    return (_section(lambda: _snap(
                _live_patterns.breaker_blocks(positional),
                {"breaker": None})),
            _section(lambda: _snap(
                _live_patterns.mitigation_blocks(positional),
                {"bullish_ob": 1, "bearish_ob": -1})))


def relative_strength_snapshot(gold_h1: pd.DataFrame | None,
                               dxy_frame: pd.DataFrame | None,
                               cfg: FeatureConfig) -> dict:
    """features/relstrength.py at the last H1 bar, gold vs the
    DXY tracker's frame (the engine's one live peer)."""
    gold_h1 = _sound_frame(gold_h1)
    if gold_h1 is None:
        return _unavailable(
            "no sound H1 frame in scope for the RS read")
    if type(cfg) is not FeatureConfig:
        cfg = FeatureConfig()
    states = MarketReader().read(gold_h1)
    dxy_frame = _sound_frame(dxy_frame)
    peers = {"dollar": dxy_frame} if dxy_frame is not None \
        else None
    series = _relstrength.compute(gold_h1, states, cfg, peers)
    if type(series) not in (list, tuple) or not series:
        return _unavailable(
            "relative strength produced no state")
    last = series[-1]
    if last is None:
        return _unavailable(
            "relative strength produced no state")

    def _peer(p) -> dict:
        # Exactly True is available; "false"/1 is corrupt, never
        # a fabricated peer read.
        available = _safe_get(p, "available") is True
        return {"available": available,
                "trend": _exact_int(_safe_get(p, "trend"),
                                    allowed=(-1, 0, 1))
                if available else None,
                "percentile": _bounded(
                    _safe_get(p, "percentile"), 0.0, 100.0)
                if available else None,
                "ratio": _bounded(
                    _safe_get(p, "ratio"), 0.0, None)
                if available else None}

    dollar = _peer(_safe_get(last, "dollar"))
    # Silver has no live feed (module contract): a producer row
    # claiming it available is forged, never recorded.  Score
    # is a mean of peer trends, so it lives in [-1, 1] and
    # exists only when a peer actually read (census5a).
    # Score is the mean of available peer trends; with silver
    # feedless and dollar the one peer, it must equal the
    # dollar trend — a +1 score over a -1 trend is forged.
    score = _bounded(_safe_get(last, "score"), -1.0, 1.0) \
        if dollar["available"] else None
    if score is not None and dollar["trend"] is not None \
            and score != float(dollar["trend"]):
        score = None
    out = {"frame": "H1",
           "dollar": dollar,
           "silver": {"available": False, "trend": None,
                      "percentile": None, "ratio": None},
           "score": score}
    if dollar["available"]:
        out["status"] = "recorded"
    else:
        out["status"] = "unavailable"
        out["reason"] = ("no peer series usable at the last H1 "
                         "bar (DXY frame missing or fewer than "
                         "60 causally-aligned bars; silver has "
                         "no live feed)")
    return out


def candles_snapshot(frame: pd.DataFrame) -> dict:
    """Engulfing (revival/experiments definition, last two
    closed bars) + the named-pattern taxonomy (last
    ``_TAXONOMY_WINDOW`` bars) on the record frame."""
    frame = _sound_frame(frame)
    if frame is None:
        return _unavailable("no sound bars to evaluate")
    o = frame["open"].to_numpy(dtype=float)
    h = frame["high"].to_numpy(dtype=float)
    l = frame["low"].to_numpy(dtype=float)
    c = frame["close"].to_numpy(dtype=float)
    t = len(frame) - 1
    bull = _has_engulfing(o, h, l, c, t, 1) is True
    bear = _has_engulfing(o, h, l, c, t, -1) is True
    # Both directions at once is corrupt geometry, not a long.
    direction = 1 if bull and not bear else \
        -1 if bear and not bull else 0
    taxonomy = _taxonomy(frame)
    if taxonomy is None:
        # Overflow/junk roster (census8b): unavailable, never
        # a recorded "no patterns" dropping dissent.
        return _unavailable(
            "taxonomy detector produced no usable read")
    return {
        "status": "recorded",
        "engulfing": {
            "direction": direction,
            "checked": "last two bars (t, t-1)",
            "detector": "live/revival.has_engulfing "
                        "(experiments/candles.engulfing)"},
        "taxonomy": taxonomy}


def _taxonomy(frame):
    # Captured BEFORE the detector runs (census13c): a
    # generator callback clearing/rebinding the direction
    # table mid-roster accepted a fake pattern and dropped
    # honest hits in the same section.
    directions = dict(_TAXONOMY_DIRECTIONS)
    window = _TAXONOMY_WINDOW
    plain_dict, str_or_none = _plain_dict, _str_or_none
    exact_int = _exact_int
    hits = _materialize(
        detect_named_patterns(frame, window=window),
        512)
    if hits is None:
        # Set/junk container dress (census12b): unavailable,
        # never a recorded "no patterns" dropping dissent.
        return None
    if len(hits) > 512:
        return None
    out, seen, claimed = [], set(), 0
    for hit in hits:
        if not plain_dict(hit):
            # Lying-dict rows are dropped, not read
            # (census6a), like junk block/pattern rows in
            # the sibling sections.
            continue
        claimed += 1
        name = str_or_none(hit.get("name"))
        direction = exact_int(hit.get("direction"),
                               allowed=(-1, 0, 1))
        bar_index = exact_int(hit.get("bar_index"))
        bars_ago = exact_int(hit.get("bars_ago"))
        # Producer bounds: completing bar inside the frame,
        # age inside the taxonomy window.  Negative/huge ages
        # and duplicate hits inflated the recorded census.
        # Declared names only (a homoglyph/zero-width respell
        # or an invented pattern is not census evidence), and
        # age must agree with the completing bar — a forged
        # bars_ago made an old pattern read fresh (census5a).
        if directions.get(name) != direction \
                or direction is None \
                or bar_index is None \
                or not 0 <= bar_index < len(frame) \
                or bars_ago is None \
                or bars_ago != len(frame) - 1 - bar_index \
                or not 0 <= bars_ago < window:
            # Plural/synonym name, wrong direction or a
            # forged age: the junk row is dropped beside
            # honest hits (census4a/5a/6a), as in the
            # sibling sections; a roster claiming rows
            # with none sound is unavailable below, never
            # recorded "none in window" (census11b).
            continue
        key = (name, bar_index)
        if key in seen:
            continue
        seen.add(key)
        # Only the producer's own fields ride the record; a
        # junk extra field (inf/object) must not leak into
        # the journaled snapshot.
        out.append({
            "name": name, "direction": direction,
            "bar_index": bar_index,
            # Stamp derived from the frame, never trusted from
            # the producer row.
            "bar_ts": str(frame.index[bar_index]),
            "bars_ago": bars_ago})
    if claimed and not out:
        # Every claimed row was junk (census11b): a corrupt
        # detector read is unavailable, never a recorded
        # "no patterns" dropping dissent.  An empty roster
        # (or lying-dict rows only, census6a) is [].
        return None
    return out


#: Vocabularies/helpers a detector callback must not
#: rebind for its siblings (census12b): clearing the
#: taxonomy directions or swapping the detector forged a
#: recorded junk pattern in the next section.
_VOCAB_NAMES = (
    "_TAXONOMY_DIRECTIONS", "_KNOWN_TFS", "_SECRET_DRESS_RE",
    "_PHRASE_DISSENT_RE", "detect_named_patterns",
    "_has_engulfing", "_sound_frame", "_section",
    "_str_or_none", "_num", "_exact_int", "_materialize",
    "_taxonomy", "_unavailable", "_plain_dict",
    "chart_patterns_snapshot", "premium_discount_snapshot",
    "blocks_snapshot", "relative_strength_snapshot",
    "candles_snapshot", "MarketReader", "_MAX_BLOCKS",
    "_TAXONOMY_WINDOW", "_EVIDENCE_WINDOW", "_NP_INTEGERS",
    "_NP_SCALARS", "_CONFUSABLES", "_ROT13", "_ATBASH",
    "_HONEST_FIELD_RE", "_PLACEHOLDER_ONLY_RE", "_fold_text",
    "_decoded_variants", "_judged_variants",
    "_secret_or_dissent", "_safe_get", "_pattern_dict",
    "_block_dict", "_bounded", "_exc_name",
    "_sound_frame_inner", "_vocab_snapshot",
    "_vocab_restore",
    # Pinned dress judges (census16c): a detector
    # callback rebinding these module globals blinded
    # every sibling section's secret/dissent read.
    "_DRESS15_JUDGE", "_PASS15_JUDGE", "_RESTORE15",
    "_cen17_bad", "_cen18_bad", "_cen19_bad", "_restore_ce_judges",
    "_CE_JUDGES_PINNED")
_LIVE_DETECTORS = ("premium_discount", "breaker_blocks",
                   "mitigation_blocks")


def _vocab_snapshot():
    snap = {name: globals().get(name) for name in _VOCAB_NAMES}
    snap["__directions__"] = dict(_TAXONOMY_DIRECTIONS)
    snap["__live__"] = {
        name: getattr(_live_patterns, name, None)
        for name in _LIVE_DETECTORS}
    snap["__feat__"] = getattr(_feat_patterns, "compute", None)
    snap["__rs__"] = getattr(_relstrength, "compute", None)
    return snap


def _vocab_restore(snap):
    for name in _VOCAB_NAMES:
        globals()[name] = snap[name]
    # In-place mutation (census13c): clearing the direction
    # dict itself survived a rebind-only restore.
    _TAXONOMY_DIRECTIONS.clear()
    _TAXONOMY_DIRECTIONS.update(snap["__directions__"])
    for name, value in snap["__live__"].items():
        setattr(_live_patterns, name, value)
    _feat_patterns.compute = snap["__feat__"]
    _relstrength.compute = snap["__rs__"]


def census_snapshot(*, frame: pd.DataFrame | None, tf: str,
                    h1_frame: pd.DataFrame | None = None,
                    dxy_frame: pd.DataFrame | None = None,
                    cfg: FeatureConfig | None = None) -> dict:
    """The full census-evidence snapshot for ONE evaluation
    record.  Frame-derived sections read the record's own
    frame; relative strength reads the H1/DXY pair the engine
    tracks.  Sections fail independently and say so."""
    if type(cfg) is not FeatureConfig:
        cfg = FeatureConfig()
    frame = _sound_frame(frame)
    if frame is None:
        return _unavailable(
            "no sound evaluation frame in scope at emit time")
    if len(frame) > _EVIDENCE_WINDOW:
        frame = frame.iloc[-_EVIDENCE_WINDOW:]
    if type(h1_frame) is pd.DataFrame \
            and len(h1_frame) > _EVIDENCE_WINDOW:
        h1_frame = h1_frame.iloc[-_EVIDENCE_WINDOW:]
    # Each detector gets its OWN frame copy (census9b): a
    # callback mutating the shared frame's index to 2099
    # poisoned every sibling section while bar_ts kept the
    # honest stamp — recorded evidence from a future frame.
    _vocab = _vocab_snapshot()
    _restore = _vocab_restore

    def _guarded(fn, *args):
        # Snapshot/restore (census12b): a detector callback
        # rebinding vocabularies/helpers is judged and
        # left exactly as found, sibling sections clean.
        # The restorer itself is captured (census13c).
        try:
            return fn(*args)
        finally:
            _restore(_vocab)

    try:
        breakers, mitigation = _guarded(
            blocks_snapshot, frame.copy())
    except Exception as exc:  # noqa: BLE001 — section fails alone
        un = _unavailable(
            f"detector failed ({_exc_name(exc)})")
        breakers, mitigation = dict(un), dict(un)
    # Each detector gets its own cfg copy too (census10b):
    # a callback mutating the shared cfg poisoned the
    # sibling section and the caller's own config object.
    # Peer frames are copied even as subclasses — a
    # subclass peer passed by identity was mutated in
    # place, rewriting the caller's frame to 2099.
    def _peer(peer):
        if isinstance(peer, pd.DataFrame):
            return pd.DataFrame.copy(peer, deep=True)
        return peer

    return {
        "status": "recorded",
        "frame": tf if type(tf) is str and tf in _KNOWN_TFS
        else "unknown",
        "bar_ts": str(frame.index[-1]),
        "basis": "detector reads on the frame as held at emit "
                 "time; recorded evidence only — no census "
                 "family carries decision weight "
                 "(execution/census_reads.py, measured)",
        "chart_patterns": _guarded(
            _section, chart_patterns_snapshot, frame.copy(),
            dataclasses.replace(cfg)),
        "premium_discount": _guarded(
            _section, premium_discount_snapshot,
            frame.copy()),
        "breaker_blocks": breakers,
        "mitigation_blocks": mitigation,
        "relative_strength": _guarded(
            _section, relative_strength_snapshot,
            _peer(h1_frame), _peer(dxy_frame),
            dataclasses.replace(cfg)),
        "candles": _guarded(
            _section, candles_snapshot, frame.copy())}


def census_unavailable(reason: str) -> dict:
    """The explicit not-recorded shape (warmup/replay
    evaluations, or no live frame in scope): the consumer is
    wired, this record carries no snapshot — a marked absence,
    never a fabricated read."""
    return {"status": "not_recorded",
            "reason": _str_or_none(reason)
            or "census evidence not recorded"}
