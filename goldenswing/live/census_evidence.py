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
            or _cen18_bad(text, prose=True)):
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
    "_cen17_bad", "_cen18_bad", "_restore_ce_judges",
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
