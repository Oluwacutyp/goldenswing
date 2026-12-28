"""Multi-day structural zones: historical levels, immediate price decides.

ROOT CAUSE, confirmed in code (2026-10-16, owner-confirmed): the
engine was STARVED OF DATA — 20 D1 bars, short history, no
multi-year zones, no persistent zone memory, an H1-centric view.
The bias gate and the session were SYMPTOMS, not the cause: with
20 D1 bars the D1 structure bias flips on noise and the zone book
is empty, so the engine looks dead.  The fix is data, not gates:
fetch 3+ years (feed ``_WARM_BARS``: D1 2000, H4 4200, W1 500,
MN1 300), catalog every swing into a persistent store, and serve
the execution path from an in-memory cache.  There is NO 20-bar
cap anywhere in this module.

Real traders read historical candles from days/weeks/years prior:
past levels hold as unmitigated order blocks, liquidity pools form
at equal highs/lows, major turning points echo.  This module is
the engine's historical memory — the WHERE.  It never triggers a
trade on its own: a zone alone fires nothing.  The immediate
price decides WHEN (POI touch + POI confirm family on the M5/M15
entry clock, score >= 60, confluence, manipulation filter, cost
gate, margin — the existing gates, unchanged).

Architecture (three layers, one writer):

1. :class:`ZoneStore` — the DURABLE store (SQLite ``zones.db``,
   journal-adjacent, never ``/tmp``).  Historical swing points
   cataloged once, updated incrementally on each bar close (new
   swing -> insert, touch -> increment touch count, mitigation /
   break -> mark, never delete).  Major zones NEVER expire on time
   alone — only on mitigation or break.  Minor zones fade after
   20 D1 bars / 100 H4 bars untested.
2. :class:`ZoneCache` — the EXECUTION path (in-memory, versioned,
   copy-on-write).  The tick loop NEVER queries SQLite: it
   bisects the cache's sorted list (``O(log n + k)``, sub-ms).
   Zones are price-stationary, so a price move changes which
   zones are nearby, not the zones themselves — ``nearby()``
   re-bisects per call, always fresh.  The snapshot rebuilds
   only on bar closes (new / mitigated / broken zones).
3. Transactions — the single-writer ordered atomic commit (see
   :meth:`ZoneStore.apply`).  The tick loop is SINGLE-THREADED:
   one writer, no concurrent cache writers.  Each transaction:
   snapshot closed bars at tick start (forming bar excluded) ->
   compute ALL outcomes from that SAME snapshot in deterministic
   order (TF slowest first MN1 -> W1 -> D1 -> H4 -> H1 -> M15 ->
   M5, then price ascending) -> persist all outcomes in ONE
   SQLite transaction -> swap the cache reference (version++).
   Readers see the old version until the swap, then the new
   version — never a torn read (the snapshot is immutable).
   If outcome computation crashes, the transaction is discarded,
   the old cache is kept, nothing is persisted — never partial.
   Idempotent: each transaction carries a ``tick_id`` (max closed
   bar timestamp); replaying the same ``tick_id`` re-applies
   nothing (``last_applied_tick_id`` check).

One outcome per zone per transaction: MITIGATED OR BROKEN OR
TOUCHED OR NONE — never both.  The CLOSE governs:

- MITIGATED = close INSIDE the zone + penetration >= 0.5x ATR
  from the near edge (the OB got filled / liquidity taken).
- BROKEN = close BEYOND the far edge, 2 consecutive closes
  beyond, + M15 BOS in the breakout direction (resistance breaks
  UP: BOS = close above the last confirmed M15 swing high;
  support breaks DOWN: close below the last confirmed M15 swing
  low).  A wick beyond the far edge + BOS present + close INSIDE
  is MITIGATED — the close governs, the wick is noted in the
  reason, never double-counted.  (v1 had this BOS direction
  inverted — resistance mapped to a bearish BOS — which would
  have made BROKEN almost never fire on real breaks.  Fixed
  here; v1 was never run.)
- Bars are applied sequentially; the FIRST terminal transition
  (MITIGATED or BROKEN) wins and stops further evaluation for
  that zone in this transaction.
- Cluster rule: if a cluster's slowest-TF zone BROKE, faster-TF
  sub-zones inside its band are also BROKEN (not mitigated) —
  logged "cluster broken, sub-zones broken with parent".

Significance score (0-100, not binary):

- TF weight: MN1 50, W1 45, D1 40, H4 25, H1 10, M15/M5 5.
- Touches: each respected touch (wick into the zone + close
  away) +10, max 30.  A touch that broke the zone (single close
  beyond, returned) = -20 (weakened, once).
- Displacement: move away from the zone after formation >= 2x
  ATR14 = +15, 1-2x = +5, <1x = 0.
- Confluence (split buckets): overlap another TF zone within
  0.5 ATR = +15, liquidity pool (3+ equal points) = +10, round
  number = +5.
- Recency: provisional >= 60 (MAJOR track) -> age <5 D1 +10,
  5-20 +5, older +0 — a MAJOR is never penalised for age alone.
  Else -> age <5 +10, 5-20 +5, 20-100 +0, >100 -10 (minor fades).
- Volume: above-average volume at the swing bar +10.
- MAJOR >= 60, MINOR 40-59, noise < 40.

Cluster / conflict: zones within 0.5 ATR of each other (pairwise
tolerance 0.5 x max(atr1, atr2)).  Same direction -> CLUSTER,
combined score = max + 10 (cap 100), one stronger POI.  Opposite
directions -> CONFLICT: the engine waits for immediate confirm
(tick touch + BOS/FVG/QM on M5/M15), never picks historical
alone.  Example: 2-year-old W1 OB at 4100 (score 90) vs fresh H4
FVG at 4110 (score 70), same direction -> CLUSTER score 100.

Last pattern: each zone keeps ``last_tested`` (date) and
``last_pattern`` (OB/FVG/QM/sweep).  A touch bar whose extreme
exceeded the zone's far edge records "sweep", else "OB".
(Playbook-to-store wiring for QM/FVG patterns is an explicit
follow-up — bar-shape mapping only, never faked.)

Deliberate non-gate: the score is PRIORITISATION, not an arming
gate.  A fresh swing has no touches / displacement yet by
construction, so gating arming on MAJOR-only would blind the
engine to fresh levels — the exact failure the range regime was
built to fix.  Arming stays on POI touch + confirm family; the
zones annotate the setup (``major_zone`` when the armed POI
coincides with a MAJOR zone) and fill /status.
"""
from __future__ import annotations

import bisect
import copy
import hashlib
import logging
import math
import os
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..finite import secret_dress15
from .multitf import atr14, find_swings

_log = logging.getLogger(__name__)

# TF slowest-first (deterministic transaction order).
TF_ORDER = ["MN1", "W1", "D1", "H4", "H1", "M15", "M5"]
TF_WEIGHT = {"MN1": 50.0, "W1": 45.0, "D1": 40.0, "H4": 25.0,
             "H1": 10.0, "M15": 5.0, "M5": 5.0}
SWING_N = 3
ZONE_HALF_ATR = 0.5         # zone = swing level +/- 0.5 ATR
OVERLAP_ATR = 0.5           # cross-TF overlap / pool / round tolerance
ROUND_STEP = 50.0           # gold round numbers: multiples of 50
MITIGATION_PUSH_ATR = 0.5   # penetration into the zone to mitigate
MAJOR_MIN = 60.0
MINOR_MIN = 40.0
# A2 lifecycle thresholds — the freshness consumption model is the
# single grading source (spec §11 A1/A2); these mirror
# live/freshness.py TIRED_TOUCH / EXHAUSTED_TOUCH exactly.
TIRED_TOUCH = 3
EXHAUSTED_TOUCH = 4
# A1 touch grade (v2): touches CONSUME a zone, they never add to it.
# Untested = a small freshness premium that spends down with each
# respected touch (kept small on purpose: the premium must order
# fresh > tested without re-tiering zones wholesale).  The
# tired/exhausted PENALTIES live in freshness.py (conditional on
# the reaction after the touch) — applied once, there, not here.
TOUCH_GRADE = {0: 5.0, 1: 2.0, 2: 0.0}
# P3 departure-ratio canon (zone mining A3): impulse out of the
# base / base width.  >= 2:1 = a validated departure (Moreno);
# >= 3:1 = Seiden's ideal.  Below 1:1 there is no imbalance.
DEPARTURE_RATIO_MIN = 2.0
DEPARTURE_RATIO_IDEAL = 3.0
# A10 interaction-silence decay (P3): the -fresh clock is TIME
# SINCE THE LAST INTERACTION, never the zone's birthday — a
# 3-month-old level touched yesterday is fresher than a 3-week
# level nobody has visited since.  Applied in score_zone.
SILENCE_DECAY_DAYS = ((90.0, -5.0), (180.0, -10.0))
# Expiry: H4 untested after 100 H4 bars (~400h); H1/M15/M5
# untested after 20 D1 bars.  D1/W1/MN1 NEVER expire on age.
H4_EXPIRY_HOURS = 100 * 4
INTRADAY_EXPIRY_DAYS = 20.0
EXPIRY_TFS = ("H4", "H1", "M15", "M5")
# Cache radii (in ATR14 of the H1 frame).
NEARBY_RADIUS_ATR = 2.0
MAJOR_PRECOMPUTE_ATR = 5.0
VACUUM_THRESHOLD = 10000    # VACUUM + ANALYZE on open above this many zones
SCHEMA_VERSION = 1


# perf12: bar stamps repeat across every zone apply; the
# iso string is a pure function of the stamp.  Bounded cache
# for plain hashable stamp shapes (Timestamp/str/int/float);
# junk keeps the original conversion path verbatim.
_TS_ISO_CACHE: dict = {}


def _zone_seal(key, val):
    # Perf16 sealed cache: plain planted entries (or a
    # real entry copied under another key) carry no valid
    # key-bound checksum and recompute.
    return (hashlib.blake2b(
        repr(key).encode() + repr(val).encode(),
        digest_size=16).digest(), val)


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
                 "sealed", "stamped")
_PER17_CACHE = {}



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
    entry = _PER17_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _PER17_CACHE[key] = _PER17_CACHE.pop(key)
        return entry[0]
    verdict = _per17_bad_core(text, prose, secret_only)
    while len(_PER17_CACHE) >= 8192:
        _PER17_CACHE.pop(next(iter(_PER17_CACHE)))
    _PER17_CACHE[key] = (verdict, hash(key + (verdict,)))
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


def _zone_hit(cache, key):
    # Perf17: a round17-dressed stamp identity never
    # serves a sealed ts/age entry, even correctly
    # sealed; honest stamps stand.
    # Perf18: a round18-dressed stamp identity never
    # serves a sealed ts/age entry, even correctly
    # sealed; honest stamps stand.
    if type(key) is str and (
            _per17_dressed_identity(key)
            or _per18_dressed_identity(key)):
        cache.pop(key, None)
        return None
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[0]) is bytes and entry[0] == \
            hashlib.blake2b(
                repr(key).encode()
                + repr(entry[1]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)  # LRU recency
        return entry[1]
    if key in cache:
        cache.pop(key, None)
    return None


def _zone_put(cache, key, val):
    if type(key) is str and (
            _per17_dressed_identity(key)
            or _per18_dressed_identity(key)):
        return
    # Perf16 LRU eviction of the oldest entry instead of
    # clear-all at capacity (perf15 thrash cliff).
    while len(cache) >= 8192:
        cache.pop(next(iter(cache)))
    cache[key] = _zone_seal(key, val)


def _ts_iso(ts) -> str:
    if type(ts) in (pd.Timestamp, str, int, float):
        hit = _zone_hit(_TS_ISO_CACHE, ts)
        if hit is not None:
            return hit
        try:
            out = ts.isoformat() if type(ts) is pd.Timestamp \
                else pd.Timestamp(ts).isoformat()
        except Exception:  # noqa: BLE001 - junk stamp, str() it
            out = str(ts)
        _zone_put(_TS_ISO_CACHE, ts, out)
        return out
    try:
        return pd.Timestamp(ts).isoformat()
    except Exception:
        return str(ts)


def _finite(x) -> bool:
    # perf8 fast path: plain float/int (the seed's 8.6M calls)
    # skip float() + try.  Bool/string/Decimal are junk types,
    # never coerced: True is not a 1.0 level, "4000" is not a
    # price, and a Decimal level passed this guard then
    # crashed float arithmetic downstream (cache nearby).
    # A huge int is finite mathematically but not a price:
    # float() on it raised out of the tick path.
    if type(x) is float:
        return math.isfinite(x)
    if type(x) is int:
        return abs(x) <= 10 ** 308
    if isinstance(x, (np.integer, np.floating)) \
            and not isinstance(x, bool):
        try:
            return math.isfinite(float(x))
        except (TypeError, ValueError, OverflowError):
            return False
    return False


def _valid_geometry(level, top, bottom) -> bool:
    """A real zone band: finite positive prices with the level
    inside [bottom, top].  Negative/zero/bool/string levels
    scored MAJOR on TF weight alone before this guard."""
    return _finite(level) and _finite(top) and _finite(bottom) \
        and bottom > 0 and bottom <= level <= top


def _zone_geometry_ok(zone) -> bool:
    return _valid_geometry(getattr(zone, "level", None),
                           getattr(zone, "top", None),
                           getattr(zone, "bottom", None))


def _zone_band_ok(zone) -> bool:
    """List/cache/cluster membership: a finite positive level
    and a real band (bottom > 0, bottom <= top).  Level-inside-
    band is score_zone's stricter grading guard, not a
    membership rule."""
    level = getattr(zone, "level", None)
    top = getattr(zone, "top", None)
    bottom = getattr(zone, "bottom", None)
    # Identity is part of the band: a homoglyph/unknown
    # side ("suppоrt", "junk") read as resistance geometry
    # by default and entered the cache as a MAJOR, and a
    # junk tf has no weight/lifecycle meaning at all.
    return getattr(zone, "side", None) in ("support",
                                           "resistance") \
        and getattr(zone, "tf", None) in TF_WEIGHT \
        and _finite(level) and level > 0 \
        and _finite(top) and _finite(bottom) \
        and 0 < bottom <= top


# perf11: swing_ts strings repeat across every score refresh;
# pd.Timestamp(str) parsing was half of _age_d1's cost.  Bounded
# parse cache (cleared wholesale at the cap — values identical,
# Timestamps immutable).  Only plain strings cache; every other
# shape keeps the original conversion path.
_AGE_PARSE_CACHE: dict = {}


def _age_d1(swing_ts, now_ts) -> float:
    """Zone age in days from swing timestamp to ``now_ts``.

    A future swing clamps to 0 (never a negative age delaying
    expiry); an unparseable timestamp is infinitely old — corrupt
    provenance earns no recency premium and expires on schedule,
    never reads as fresh.
    """
    try:
        if type(swing_ts) is str:
            swing = _zone_hit(_AGE_PARSE_CACHE, swing_ts)
            if swing is None:
                swing = pd.Timestamp(swing_ts)
                _zone_put(_AGE_PARSE_CACHE, swing_ts, swing)
        else:
            swing = pd.Timestamp(swing_ts)
        delta = pd.Timestamp(now_ts) - swing
        age = float(delta.total_seconds() / 86400.0)
    except Exception:
        return math.inf
    if not math.isfinite(age):
        return math.inf
    return max(0.0, age)


def _fmt_age(age_d1: float) -> str:
    if not _finite(age_d1):
        return "unknown age"
    if age_d1 >= 365:
        return f"{age_d1 / 365:.1f}y"
    if age_d1 >= 1:
        return f"{age_d1:.0f}d"
    return f"{age_d1 * 24:.0f}h"


# ---------------------------------------------------------------- zones

@dataclass
class StructuralZone:
    """One historical level with its significance + lifecycle."""

    tf: str              # "MN1" | "W1" | "D1" | "H4" | "H1" | "M15" | "M5"
    side: str            # "resistance" (swing high) | "support" (swing low)
    level: float
    top: float
    bottom: float
    score: float = 0.0
    tier: str = "noise"  # "MAJOR" | "MINOR" | "noise"
    status: str = "active"  # "active" | "mitigated" | "broken" | "expired" | "noise"
    touches: int = 0
    displacement_atr: float = 0.0
    confluence: bool = False   # overlaps another TF's zone
    liquidity: bool = False    # 3+ equal highs/lows at this level
    round_number: bool = False  # within 0.5 ATR of a round number
    weak_break: bool = False   # a single close beyond, returned (-20)
    age_d1: float = 0.0       # age in D1 bars at last score refresh
    swing_ts: object = None
    volume_ratio: float | None = None  # swing-bar volume / frame mean
    atr: float = 0.0          # ATR14 at formation (stable)
    last_tested: str | None = None  # ISO ts of last touch/mitigation/break
    last_pattern: str | None = None  # "OB" | "sweep" (bar-shape mapping)
    seen_inside: bool = False  # a close inside the zone (no mitigate yet)
    consec_beyond: int = 0    # consecutive closes beyond the far edge
    # --- v2 grading geometry (spec §11 A3/A4) -------------------------
    # Formation departure: max excursion AWAY from the zone achieved
    # before the first touch/inside close, in formation ATR.  Unlike
    # displacement_atr (monotonic max excursion, later travel
    # included), this separates the departure that CREATED the zone
    # from everything price did afterwards (mining F2).
    departure_atr: float = 0.0
    # Base length in bars at formation (A4): consecutive small-range
    # bars ending at the swing whose ranges overlap the band.
    base_bars: int = 0
    # --- P3 zone completion (spec v3 §12, zone mining A11/A3) ----
    # Base-candle geometry: the body edges of the formation base.
    # ``base_proximal`` = the base-body edge nearest incoming price
    # (demand: highest body top of the base; supply: lowest body
    # bottom); ``base_distal`` = the wick extreme of the base.
    # None on legacy rows / rows seeded before P3 — consumers fall
    # back to the swing band.
    base_proximal: float | None = None
    base_distal: float | None = None
    # Departure ratio (P3): formation departure distance / base
    # width, computed by score_zone (Moreno >= 2:1 / Seiden >= 3:1
    # canon, graded).  0.0 = not computable (legacy / no base).
    departure_ratio: float = 0.0
    # Liquidity swept through this zone's far edge BEFORE it broke
    # (a wick beyond the far edge while the zone was active) — the
    # canon condition that turns a break into a BREAKER record.
    swept_first: bool = False
    # True for breaker records (flipped polarity of a swept-then-
    # broken zone).  A breaker is tradeable on retest like any
    # zone; the flag is provenance for grading/journaling.
    is_breaker: bool = False
    _key_cache: tuple | None = field(  # lazy key() memo, compare=False
        default=None, compare=False, repr=False)  # (eq ignores it)

    # ------------------------------------------------ A11 edges
    @property
    def proximal(self) -> float:
        """A11 proximal edge: the edge nearest incoming price —
        the entry reference.  P3: where base-candle geometry
        exists it WINS (the base's body edge is where the
        imbalance actually starts — Sam Seiden's proximal line);
        legacy rows fall back to the swing band edge."""
        if self.base_proximal is not None \
                and _finite(self.base_proximal) \
                and self.base_proximal > 0:
            return float(self.base_proximal)
        if self.side not in ("support", "resistance"):
            return 0.0
        edge = self.top if self.side == "support" else self.bottom
        return float(edge) if _finite(edge) and edge > 0 else 0.0

    @property
    def distal(self) -> float:
        """A11 distal edge: the stop reference — base wick extreme
        where base geometry exists, else the far band edge."""
        if self.base_distal is not None and _finite(self.base_distal) \
                and self.base_distal > 0:
            return float(self.base_distal)
        if self.side not in ("support", "resistance"):
            return 0.0
        edge = self.bottom if self.side == "support" else self.top
        return float(edge) if _finite(edge) and edge > 0 else 0.0

    @property
    def base_width(self) -> float:
        """Formation base width in price (proximal -> distal);
        the swing band width when no base geometry was stored."""
        if self.base_proximal is not None \
                and self.base_distal is not None \
                and _finite(self.base_proximal) \
                and _finite(self.base_distal) \
                and self.base_proximal > 0 \
                and self.base_distal > 0:
            return abs(float(self.base_proximal)
                       - float(self.base_distal))
        if _finite(self.top) and _finite(self.bottom):
            return abs(float(self.top) - float(self.bottom))
        return 0.0

    @property
    def departure_validated(self) -> bool:
        """A3 departure validation (P3 ratio form): the move that
        left the base must be >= 2x the base width (Moreno's
        minimum; Seiden's 3:1 grades higher in score_zone).
        Legacy rows without a computable ratio fall back to the
        ATR form (>= 2 formation ATR)."""
        if _finite(self.departure_ratio) and self.departure_ratio > 0:
            return self.departure_ratio >= DEPARTURE_RATIO_MIN
        # Same effective-departure fallback score_zone grades by:
        # formation departure when known, else the displacement.
        disp = self.departure_atr if _finite(self.departure_atr) \
            and self.departure_atr > 0 else self.displacement_atr
        return _finite(disp) and disp >= 2.0

    # ------------------------------------------------ A2 lifecycle
    @property
    def lifecycle(self) -> str:
        """Lifecycle class (spec §11 A2): ``fresh`` | ``tested`` |
        ``used_up``, from the freshness consumption thresholds.
        Behaviour mapping consumed by the decision flow:
        fresh -> resting-limit eligible (A6); tested -> score /
        funding entry only; used_up -> abandoned, not traded even
        on confirmation.  A non-active zone (mitigated / broken /
        expired) is used_up by definition — a broken zone survives
        in the store as its A7 breaker record, never as a trade."""
        if self.status != "active" \
                or not isinstance(self.touches, (int, float)) \
                or isinstance(self.touches, bool) \
                or not _finite(self.touches) or self.touches < 0:
            return "used_up"
        if self.touches == 0:
            return "fresh"
        if self.touches < TIRED_TOUCH:
            return "tested"
        return "used_up"

    @property
    def resting_limit_eligible(self) -> bool:
        """A6: only a FRESH MAJOR zone may hold a resting limit.
        P3 adds the A3 canon condition: the departure must be
        validated (>= 2:1 ratio / >= 2 ATR) — a zone price merely
        left, without imbalance, never holds a resting order."""
        return self.lifecycle == "fresh" and self.tier == "MAJOR" \
            and self.departure_validated

    @property
    def key(self) -> tuple:
        """Stable identity: (tf, side, swing_ts).  Unique in the DB.

        Lazily cached: key is read once per zone per bar in the
        per-bar loop — recomputing pd.Timestamp().isoformat() on
        every access was the seed's remaining hotspot.  The memo
        validates against the raw fields (cheap equality), so a
        mutated tf/side/swing_ts can never serve a stale key.
        """
        cached = self._key_cache
        if cached is None or cached[0] != self.tf \
                or cached[1] != self.side \
                or cached[2] != self.swing_ts:
            cached = (self.tf, self.side, self.swing_ts,
                      (self.tf, self.side, _ts_iso(self.swing_ts)))
            # Memo only (validated against the raw fields
            # above): a frozen snapshot zone must still
            # answer its key on the tick path.
            object.__setattr__(self, "_key_cache", cached)
        return cached[3]

    @property
    def zone_id(self) -> str:
        return f"{self.tf}:{self.side}:{_ts_iso(self.swing_ts)}"

    def to_dict(self) -> dict:
        from ..finite import sanitize_finite

        def _num(x):
            return float(x) if _finite(x) else None

        def _int(x):
            return int(x) if _finite(x) else 0

        return sanitize_finite({
            "tf": self.tf, "side": self.side, "level": _num(self.level),
            "top": _num(self.top), "bottom": _num(self.bottom),
            "score": _num(self.score), "tier": self.tier,
            "status": self.status, "touches": _int(self.touches),
            "displacement_atr": _num(self.displacement_atr),
            "confluence": bool(self.confluence),
            "liquidity": bool(self.liquidity),
            "round_number": bool(self.round_number),
            "weak_break": bool(self.weak_break),
            "age_d1": _num(self.age_d1),
            "swing_ts": _ts_iso(self.swing_ts),
            "volume_ratio": _num(self.volume_ratio),
            "atr": _num(self.atr),
            "last_tested": self.last_tested,
            "last_pattern": self.last_pattern,
            # v2 grading surface (A2/A3/A4/A11): the decision flow
            # and the journal read lifecycle + geometry from here.
            "lifecycle": self.lifecycle,
            "departure_atr": _num(self.departure_atr),
            "base_bars": _int(self.base_bars),
            "proximal": float(self.proximal),
            "distal": float(self.distal),
            # P3 zone completion surface.
            "base_proximal": _num(self.base_proximal),
            "base_distal": _num(self.base_distal),
            "departure_ratio": _num(self.departure_ratio),
            "departure_validated": bool(self.departure_validated),
            "is_breaker": bool(self.is_breaker),
            "swept_first": bool(self.swept_first),
        })

    def describe(self, *, now=None, cluster: bool = False) -> str:
        """``W1 4100, 2.1y old, score 90, 3 touches, unmitigated``.

        ``now`` recomputes the live age; without it the stored
        ``age_d1`` (age at the last score refresh) is used.
        """
        age = _age_d1(self.swing_ts, now) if now is not None \
            else (float(self.age_d1) if _finite(self.age_d1)
                  else math.inf)
        word = "unmitigated" if self.status == "active" else self.status
        level = f"{float(self.level):.1f}" \
            if _finite(self.level) and self.level > 0 else "?"
        score = f"{float(self.score):.0f}" \
            if _finite(self.score) else "?"
        age_txt = _fmt_age(age)
        if age_txt != "unknown age":
            age_txt += " old"
        out = (f"{self.tf} {level}, {age_txt}, "
               f"score {score}, {self.touches} touches, {word}")
        if cluster:
            out += ", CLUSTER"
        return out


@dataclass
class ZoneOutcome:
    """Exactly one outcome for one zone in one transaction."""

    zone_key: tuple          # (tf, side, swing_ts iso)
    outcome: str             # MITIGATED | BROKEN | TOUCHED | INSERTED | EXPIRED | FADED | ACTIVATED
    reason: str = ""
    detail: str = ""         # human detail (zone describe + note)


def _safe_items(items) -> list:
    """List from a caller iterable, [] for junk/raising
    iterables: a lying generator must never crash the
    tick path or publish a torn half-list."""
    if items is None or isinstance(items, (str, bytes)):
        return []
    try:
        return list(items)
    except Exception:  # noqa: BLE001
        return []


def _real_zone(zone) -> bool:
    """Exact StructuralZone (or its frozen snapshot form):
    a lying subclass's properties can change level/status
    between the check and the use."""
    frozen = globals().get("_FrozenZone")
    return type(zone) is StructuralZone or (
        frozen is not None and type(zone) is frozen)


def active_zones(zones: list[StructuralZone]) -> list[StructuralZone]:
    """Tradeable/watchable zones: status active (MAJOR + MINOR)."""
    return [z for z in _safe_items(zones)
            if _real_zone(z)
            and getattr(z, "status", None) == "active"
            and _zone_band_ok(z)]


def major_zones(zones: list[StructuralZone]) -> list[StructuralZone]:
    """Active MAJOR zones, score desc."""
    return sorted((z for z in _safe_items(zones)
                   if _real_zone(z)
                   if getattr(z, "status", None) == "active"
                   and getattr(z, "tier", None) == "MAJOR"
                   and _zone_band_ok(z)
                   and _finite(getattr(z, "score", None))),
                  key=lambda z: -float(z.score))


# ---------------------------------------------------------------- scoring

def _prepared_others(others, _sort=True):
    """Confluence-scan snapshot (perf5): (zone, level,
    atr-or-None, tf) for the others score_zone would not skip.
    Valid while no level/atr/tf/status-class changes — during
    compute()'s score refresh scoring mutates only flags,
    departure_ratio and active->noise (both classes are in the
    snapshot), so one snapshot serves the whole refresh."""
    out = _PreparedOthers()
    max_atr = None
    for other in _safe_items(others):
        if not _real_zone(other):
            continue
        if getattr(other, "status", None) not in ("active",
                                                  "noise"):
            continue
        level = getattr(other, "level", None)
        if not _finite(level) or level <= 0:
            continue
        atr = getattr(other, "atr", None)
        o_atr = float(atr) if _finite(atr) and atr > 0 else None
        if o_atr is not None and (max_atr is None
                                  or o_atr > max_atr):
            max_atr = o_atr
        out.append((other, float(level), o_atr,
                    getattr(other, "tf", None)))
    # perf8: level-sorted so score_zone bisects the confluence
    # window instead of scanning every other zone per score.
    # Only when the snapshot is reused (score refresh): a
    # single-use snapshot (insert scoring) keeps the plain
    # scan — sorting it would cost more than it saves.
    # pool_n/confluence are order-free either way.
    if _sort:
        out.sort(key=lambda e: e[1])
        out.levels = [e[1] for e in out]
        out.max_atr = max_atr
    return out


class _PreparedOthers(list):
    """Confluence snapshot; levels set only when level-sorted."""
    levels = None
    max_atr = None


# perf9: incremental level-sorted index over the transaction's
# working set, so insert/breaker scoring slices the confluence
# window instead of rebuilding _prepared_others over every zone
# per insert (3212 inserts x ~1800 zones on the seed).  Entries
# are [level_float, seq, zone]; the zone pointer is swapped to
# the working copy on copy-on-touch, so status reads at window
# time are exactly the _view(working) rebuild semantics.
# Zones with a non-finite level never enter (the rebuild skips
# them); level/atr/tf never mutate inside compute().

def _score_index_new(mirror) -> dict:
    state = {"entries": [], "levels": [], "by_key": {},
             "max_atr": None, "seq": 0}
    for key, zone in mirror.items():
        _score_index_add(state, key, zone)
    return state


def _score_index_add(state, key, zone) -> None:
    level = zone.level
    if type(level) is float or type(level) is int:
        if not math.isfinite(level) or level <= 0:
            return
        level = float(level)
    elif _finite(level) and level > 0:
        level = float(level)
    else:
        return
    atr = zone.atr
    # perf10: o_atr/tf cached in the entry — atr/tf never
    # mutate inside compute(), and the window loop was
    # recomputing o_atr per entry per insert.
    if ((type(atr) is float or type(atr) is int)
            and math.isfinite(atr) and atr > 0) \
            or (_finite(atr) and atr > 0):
        o_atr = atr
        if state["max_atr"] is None or atr > state["max_atr"]:
            state["max_atr"] = atr
    else:
        o_atr = None
    pos = bisect.bisect_right(state["levels"], level)
    entry = [level, state["seq"], zone, o_atr, zone.tf]
    state["seq"] += 1
    state["entries"].insert(pos, entry)
    state["levels"].insert(pos, level)
    state["by_key"][key] = entry


def _score_index_window(state, zone) -> _PreparedOthers:
    """_PreparedOthers for score_zone, window-sliced.

    Bound is a superset of every entry's tolerance (max_atr
    tracks all indexed zones, eligible or not, and never
    shrinks), and the per-entry filter/check inside score_zone
    is unchanged — pool_n/confluence identical to the rebuild.
    """
    if not _finite(zone.level) or zone.level <= 0:
        out = _PreparedOthers()
        out.levels = []
        out.max_atr = state["max_atr"]
        return out
    atr = zone.atr if _finite(zone.atr) and zone.atr > 0 else 1.0
    bound = OVERLAP_ATR * max(
        atr, state["max_atr"] if state["max_atr"] is not None
        else atr)
    levels = state["levels"]
    lo = bisect.bisect_left(levels, zone.level - bound)
    hi = bisect.bisect_right(levels, zone.level + bound)
    out = _PreparedOthers()
    append = out.append
    # perf11: levels built in the same pass (identical list to
    # the post listcomp over out) instead of a second walk.
    levels_out: list = []
    levels_append = levels_out.append
    for level, _seq, other, o_atr, o_tf in \
            state["entries"][lo:hi]:
        if other.status in ("active", "noise"):
            append((other, level, o_atr, o_tf))
            levels_append(level)
    out.levels = levels_out
    out.max_atr = state["max_atr"]
    return out


def _active_entry(key, zone) -> list:
    """Actives entry for compute()'s bar loop (perf10):
    [key, zone, level, top, bottom, atr_eff, resistance, fast,
    inserted_bar].

    Geometry/atr/side never mutate inside compute(), so they
    are cached once per transaction instead of re-read (with
    9 isfinite checks) per bar per zone in _apply_bar.  The
    zone pointer swaps to the working copy on copy-on-touch,
    so mutable lifecycle fields read exactly as _apply_bar
    would read them.  ``fast`` only for plain finite float/int
    geometry with bottom <= top and plain atr (atr_eff is
    _apply_bar's exact fallback); anything junk keeps the
    full _apply_bar path every bar."""
    level, top, bottom, atr = zone.level, zone.top, zone.bottom, zone.atr
    fast = (type(level) in (float, int)
            and type(top) in (float, int)
            and type(bottom) in (float, int)
            and type(atr) in (float, int)
            and math.isfinite(level) and math.isfinite(top)
            and math.isfinite(bottom) and level > 0
            and 0 < bottom <= top)
    atr_eff = atr if (type(atr) in (float, int)
                      and math.isfinite(atr) and atr > 0) else 1.0
    return [key, zone, level, top, bottom, atr_eff,
            zone.side == "resistance", fast, -1]

def _stash_flags(zone, confluence, liquidity, round_number):
    """Scoring's flag write-back, read-only-safe: a frozen
    snapshot zone scores without crashing on its guard."""
    try:
        zone.confluence = confluence
        zone.liquidity = liquidity
        zone.round_number = round_number
    except AttributeError:
        pass


def score_zone(zone: StructuralZone, others, *, age_d1: float,
               silence_d1: float = 0.0,
               _prepared=None) -> tuple[float, str]:
    """New scoring (replaces the v1 buckets).  Pure function.

    ``others`` = all zones in the working set (for confluence /
    pool).  Returns ``(score, tier)``.  Recency is resolved
    without circularity: provisional (everything except recency)
    >= 60 -> MAJOR track (recency +10/+5/0, never negative);
    else recency = +10/+5/0/-10 by age.

    P3: ``silence_d1`` = days since the zone's last interaction
    (touch / inside close / break) — the A10 decay clock.  It is
    NOT the zone's age: compute() derives it from ``last_tested``
    (falling back to the swing time for never-tested zones).
    """
    if not _real_zone(zone):
        return 0.0, "noise"
    # Degenerate geometry earns nothing: a non-finite level/ATR
    # zone is corrupt, never MAJOR by TF weight alone (legacy
    # atr == 0 rows keep the 1.0 ruler fallback).  Junk
    # side/tf identity earns nothing either.
    if not _zone_geometry_ok(zone) or not _zone_band_ok(zone) \
            or not _finite(zone.atr) or zone.atr < 0:
        _stash_flags(zone, False, False, False)
        return 0.0, "noise"
    if not _finite(age_d1):
        age_d1 = math.inf      # corrupt age: no recency premium
    if not _finite(silence_d1):
        silence_d1 = math.inf  # corrupt silence: long silence
    age_d1 = max(0.0, float(age_d1))
    silence_d1 = max(0.0, float(silence_d1))
    atr = float(zone.atr) if zone.atr > 0 else 1.0
    provisional = TF_WEIGHT.get(zone.tf, 0.0) \
        if isinstance(zone.tf, str) else 0.0
    # A1 (v2): the v1 term paid +10 per touch (cap +30) — the
    # inverted freshness sign.  Touches consume; the grade now pays
    # a freshness premium that spends down (TOUCH_GRADE).  Tired /
    # exhausted penalties are freshness.py's, applied once there.
    provisional += TOUCH_GRADE.get(
        int(zone.touches) if _finite(zone.touches) else -1, 0.0)
    if zone.weak_break:
        provisional -= 20.0
    # A10 interaction-silence decay (P3): a level price abandoned
    # loses significance even if its birthday is recent — graded
    # deduction, never a veto (freshness.py's reaction penalties
    # still apply separately on the decision path).
    for days, penalty in sorted(SILENCE_DECAY_DAYS, reverse=True):
        if silence_d1 > days:
            provisional += penalty  # largest applicable tier
            break
    # A3 departure validation (P3 ratio form): where the base
    # width is known, the impulse that left the base is graded
    # against the base itself — >= 2:1 validated (full marks),
    # >= 3:1 Seiden-ideal (full marks; the ratio is recorded for
    # consumers), 1-2:1 partial, < 1:1 no imbalance (deducted).
    # The ratio is (re)computed here and stashed on the zone —
    # scoring is the only writer, matching the flag precedent.
    width = zone.base_width
    if _finite(width) and width > 0 and _finite(zone.departure_atr) \
            and zone.departure_atr > 0:
        try:
            zone.departure_ratio = \
                zone.departure_atr * atr / width
        except AttributeError:  # frozen snapshot zone
            pass
    if _finite(zone.departure_ratio) and zone.departure_ratio > 0:
        if zone.departure_ratio >= DEPARTURE_RATIO_MIN:
            provisional += 15.0
        elif zone.departure_ratio >= 1.0:
            provisional += 5.0
        else:
            provisional -= 10.0
    else:
        # Legacy fallback: ATR-denominated departure (v2 form).
        disp = zone.departure_atr if _finite(zone.departure_atr) \
            and zone.departure_atr > 0 else zone.displacement_atr
        if _finite(disp) and disp >= 2.0:
            provisional += 15.0
        elif _finite(disp) and disp >= 1.0:
            provisional += 5.0
        elif _finite(zone.departure_atr) and zone.departure_atr > 0:
            provisional -= 10.0
    # A4 (v2): base length grades the departure's quality — a short
    # base precedes a strong departure; a long base weakens it.
    # Graded, never a veto (Wyckoff range-edge caveat).
    base_bars = zone.base_bars if _finite(zone.base_bars) else 0
    if base_bars > 6:
        provisional -= 5.0
    elif 0 < base_bars <= 3:
        provisional += 5.0
    confluence = False
    pool_n = 0
    if _prepared is None:
        _prepared = _prepared_others(others, _sort=False)
    entries = _prepared
    levels = getattr(_prepared, "levels", None)
    if levels is not None:
        # Window bound: tol <= OVERLAP_ATR * max(atr, max other
        # atr); exact per-entry check inside the window.
        bound = OVERLAP_ATR * max(
            atr, _prepared.max_atr
            if _prepared.max_atr is not None else atr)
        lo_i = bisect.bisect_left(levels, zone.level - bound)
        hi_i = bisect.bisect_right(levels, zone.level + bound)
        entries = _prepared[lo_i:hi_i]
    for other, level, other_atr, other_tf in entries:
        if other is zone:
            continue
        tol = OVERLAP_ATR * max(
            atr, other_atr if other_atr is not None else atr)
        if abs(level - zone.level) <= tol:
            pool_n += 1
            if other_tf != zone.tf:
                confluence = True
    pool = pool_n + 1 >= 3  # +1 = this zone itself
    nearest_round = round(zone.level / ROUND_STEP) * ROUND_STEP
    round_number = abs(zone.level - nearest_round) <= OVERLAP_ATR * atr
    if confluence:
        provisional += 15.0
    if pool:
        provisional += 10.0
    if round_number:
        provisional += 5.0
    if zone.volume_ratio is not None \
            and _finite(zone.volume_ratio) and zone.volume_ratio > 1.0:
        provisional += 10.0
    if provisional >= MAJOR_MIN:
        recency = 10.0 if age_d1 < 5 else (5.0 if age_d1 < 20 else 0.0)
    else:
        if age_d1 < 5:
            recency = 10.0
        elif age_d1 < 20:
            recency = 5.0
        elif age_d1 <= 100:
            recency = 0.0
        else:
            recency = -10.0
    from ..finite import clamp_finite
    score = clamp_finite(provisional + recency, 0.0, 100.0, 0.0)
    tier = "MAJOR" if score >= MAJOR_MIN else (
        "MINOR" if score >= MINOR_MIN else "noise")
    # Stash the confluence / pool / round flags on the zone for
    # to_dict / describe consumers (scoring is the only writer).
    _stash_flags(zone, confluence, pool, round_number)
    return score, tier


# ---------------------------------------------------------------- clusters

def find_clusters(zones, *, include_statuses=("active",)) -> list[dict]:
    """Group zones within 0.5 ATR of each other (pairwise tolerance
    0.5 x max(atr1, atr2), transitive sweep by price).

    Same direction -> CLUSTER, combined = max + 10 (cap 100).
    Opposite directions -> CONFLICT (engine waits for immediate
    confirm, never picks historical alone).  Singletons are not
    clusters.  ``include_statuses`` defaults to active-only; the
    cluster rule passes ("active", "broken") so a parent that
    broke THIS transaction still clusters with its sub-zones.
    """
    if isinstance(include_statuses, str):
        # One status, never a substring test ("act" matched
        # include_statuses="active" before this).
        include_statuses = (include_statuses,)
    try:
        statuses = tuple(include_statuses)
    except TypeError:
        return []
    ordered = sorted((z for z in _safe_items(zones)
                      if _real_zone(z)
                      if getattr(z, "status", None) in statuses
                      and _zone_band_ok(z)),
                     key=lambda z: float(z.level))
    groups: list[list] = []
    cur: list = []
    for z in ordered:
        if not cur:
            cur = [z]
            continue
        prev = cur[-1]
        tol = OVERLAP_ATR * max(
            z.atr if _finite(z.atr) and z.atr > 0 else 1.0,
            prev.atr if _finite(prev.atr) and prev.atr > 0 else 1.0)
        if abs(float(z.level) - float(prev.level)) <= tol:
            cur.append(z)
        else:
            groups.append(cur)
            cur = [z]
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        if len(g) < 2:
            continue
        sides = {getattr(z, "side", None) for z in g}
        same = len(sides) == 1
        out.append({
            "zones": list(g),
            "same_direction": same,
            "conflict": not same,
            "combined_score": (
                min(100.0, max(
                    (z.score for z in g
                     if _finite(getattr(z, "score", None))),
                    default=0.0) + 10.0) if same else None),
            "levels": [float(z.level) for z in g],
        })
    return out


def describe_zone(zone, *, now=None, cluster: bool = False) -> str:
    """Module-level describe (same format as ``zone.describe``)."""
    if not _real_zone(zone):
        return ""
    return zone.describe(now=now, cluster=cluster)


# ---------------------------------------------------------------- store

class ZoneStore:
    """Persistent zone store (SQLite, journal-adjacent ``zones.db``).

    Durable, NOT the execution path: the tick loop never queries
    this store (see :class:`ZoneCache`).  The store is written
    only from :meth:`apply`, which runs on bar closes.

    Transaction model (single writer, copy-on-write):

    - :meth:`compute` is PURE: it reads the in-memory mirror,
      mutates only copies, and returns ``(outcomes, changed,
      new_cursors)``.  A crash inside compute leaves the mirror,
      the DB, and the cache exactly as before.
    - :meth:`persist` writes ``changed`` + cursors + tick id in
      ONE SQLite transaction (atomic).  On success the mirror
      adopts the copies; on failure (rollback) the mirror is
      untouched and the next refresh re-derives the same
      transaction cleanly from the old cursors.
    - :meth:`apply` = compute + persist, the single commit point.
    """

    def __init__(self, path):
        self.path = str(path)
        try:
            self._open()
        except sqlite3.DatabaseError:
            # Torn/corrupt book (live2 audit): quarantine the
            # file (never silently delete the record) and
            # rebuild empty — the runner previously caught the
            # raise and skipped zones forever.
            try:
                self._conn.close()
            except Exception as exc:  # noqa: BLE001
                _log.warning("zone store close failed: %s", exc)
            stamp = time.strftime("%Y%m%d%H%M%S")
            quarantine = f"{self.path}.corrupt-{stamp}"
            try:
                os.replace(self.path, quarantine)
                _log.warning(
                    "zone store corrupt — quarantined to %s, "
                    "rebuilding empty", quarantine)
            except OSError as exc:
                _log.warning(
                    "zone store corrupt, quarantine failed: %s",
                    exc)
                raise
            self._open()

    def _open(self):
        self._conn = sqlite3.connect(self.path, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._mirror: dict[tuple, StructuralZone] = {}
        self._cursors: dict[str, str] = {}      # tf -> last bar ts (ISO)
        self._swing_marks: dict[str, str] = {}  # tf -> last swing ts checked
        self._last_applied_tick_id: str | None = None
        self._bos_cache: dict | None = None  # per-transaction _bos memo;
        # None outside a transaction (see apply() / _bos()).
        self.vacuumed = False
        self.rtree_available = False
        self._load()
        # VACUUM / ANALYZE on open when the book is large — keeps
        # the R-tree + covering indexes fast on rebuild.
        try:
            n = self._conn.execute(
                "SELECT COUNT(*) FROM zones").fetchone()[0]
            if n > VACUUM_THRESHOLD:
                self._conn.execute("VACUUM")
                self._conn.execute("ANALYZE")
                self.vacuumed = True
                _log.info("zone store: VACUUM + ANALYZE on %d zones",
                          n)
        except Exception as exc:
            _log.warning("zone store VACUUM/ANALYZE skipped: %s", exc)

    # -- schema ------------------------------------------------------

    def _init_schema(self) -> None:
        c = self._conn
        c.execute(
            "CREATE TABLE IF NOT EXISTS zones ("
            "id INTEGER PRIMARY KEY, tf TEXT NOT NULL, "
            "side TEXT NOT NULL, level REAL NOT NULL, "
            "top REAL NOT NULL, bottom REAL NOT NULL, "
            "score REAL NOT NULL DEFAULT 0, tier TEXT NOT NULL, "
            "status TEXT NOT NULL, touches INTEGER NOT NULL DEFAULT 0, "
            "displacement_atr REAL NOT NULL DEFAULT 0, "
            "confluence INTEGER NOT NULL DEFAULT 0, "
            "liquidity INTEGER NOT NULL DEFAULT 0, "
            "round_number INTEGER NOT NULL DEFAULT 0, "
            "weak_break INTEGER NOT NULL DEFAULT 0, "
            "age_d1 REAL NOT NULL DEFAULT 0, "
            "swing_ts TEXT NOT NULL, volume_ratio REAL, atr REAL, "
            "last_tested TEXT, last_pattern TEXT, "
            "seen_inside INTEGER NOT NULL DEFAULT 0, "
            "consec_beyond INTEGER NOT NULL DEFAULT 0, "
            "UNIQUE(tf, side, swing_ts))")
        # v2 migration: formation-geometry columns (A3/A4).  Guarded
        # ALTERs so an existing zones.db (EC2) gains them in place.
        cols = {r["name"] for r in
                c.execute("PRAGMA table_info(zones)").fetchall()}
        if "departure_atr" not in cols:
            c.execute("ALTER TABLE zones ADD COLUMN "
                      "departure_atr REAL NOT NULL DEFAULT 0")
        if "base_bars" not in cols:
            c.execute("ALTER TABLE zones ADD COLUMN "
                      "base_bars INTEGER NOT NULL DEFAULT 0")
        # P3 migration: base-candle geometry + departure ratio +
        # breaker provenance.  Same guarded-ALTER pattern; legacy
        # rows read back with base edges None (band fallback).
        if "base_proximal" not in cols:
            c.execute("ALTER TABLE zones ADD COLUMN "
                      "base_proximal REAL")
        if "base_distal" not in cols:
            c.execute("ALTER TABLE zones ADD COLUMN base_distal REAL")
        if "departure_ratio" not in cols:
            c.execute("ALTER TABLE zones ADD COLUMN "
                      "departure_ratio REAL NOT NULL DEFAULT 0")
        if "swept_first" not in cols:
            c.execute("ALTER TABLE zones ADD COLUMN "
                      "swept_first INTEGER NOT NULL DEFAULT 0")
        if "is_breaker" not in cols:
            c.execute("ALTER TABLE zones ADD COLUMN "
                      "is_breaker INTEGER NOT NULL DEFAULT 0")
        c.execute(
            "CREATE TABLE IF NOT EXISTS meta ("
            "key TEXT PRIMARY KEY, value TEXT)")
        # B-tree: (status, tf, price) for active-by-TF reads.
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_zones_status_tf_level "
            "ON zones(status, tf, level)")
        # B-tree: price for range reads.
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_zones_level ON zones(level)")
        # Covering index for score-sorted active reads.
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_zones_status_score "
            "ON zones(status, score DESC, level)")
        # R-tree for price-range queries on rebuild (RTREE may be
        # unavailable in minimal SQLite builds — fall back to the
        # B-tree price index, never crash).
        try:
            c.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS zones_rtree "
                "USING rtree(id, min_price, max_price)")
            self.rtree_available = True
        except Exception as exc:
            _log.warning("zone store: R-tree unavailable (%s) — "
                         "using B-tree price index", exc)
            self.rtree_available = False
        c.commit()

    def _load(self) -> None:
        rows = self._conn.execute("SELECT * FROM zones").fetchall()
        for row in rows:
            try:
                zone = self._row_to_zone(row)
            except (TypeError, ValueError, KeyError,
                    IndexError) as exc:
                _log.warning("zone store: skipping corrupt row %s",
                             exc)
                continue
            if not _zone_band_ok(zone):
                _log.warning(
                    "zone store: skipping degenerate zone %s",
                    zone.key)
                continue
            self._mirror[zone.key] = zone
        for row in self._conn.execute("SELECT key, value FROM meta"):
            # Cursors are TIMESTAMPS (ISO), not frame indices: a
            # re-fetched frame shifts indices, timestamps never
            # move — a re-warm can never double-count a bar.
            if row["key"].startswith("cursor_"):
                self._cursors[row["key"][7:]] = row["value"]
            elif row["key"].startswith("swing_"):
                self._swing_marks[row["key"][6:]] = row["value"]
            elif row["key"] == "last_applied_tick_id":
                self._last_applied_tick_id = row["value"]

    @staticmethod
    def _row_to_zone(row) -> StructuralZone:
        keys = row.keys()
        return StructuralZone(
            tf=row["tf"], side=row["side"], level=float(row["level"]),
            top=float(row["top"]), bottom=float(row["bottom"]),
            score=float(row["score"]), tier=row["tier"],
            status=row["status"], touches=int(row["touches"]),
            displacement_atr=float(row["displacement_atr"]),
            confluence=bool(row["confluence"]),
            liquidity=bool(row["liquidity"]),
            round_number=bool(row["round_number"]),
            weak_break=bool(row["weak_break"]),
            age_d1=float(row["age_d1"]),
            swing_ts=row["swing_ts"],
            volume_ratio=(float(row["volume_ratio"])
                          if row["volume_ratio"] is not None else None),
            atr=float(row["atr"] or 0.0),
            last_tested=row["last_tested"],
            last_pattern=row["last_pattern"],
            seen_inside=bool(row["seen_inside"]),
            consec_beyond=int(row["consec_beyond"]),
            departure_atr=(float(row["departure_atr"])
                           if "departure_atr" in keys else 0.0),
            base_bars=(int(row["base_bars"])
                       if "base_bars" in keys else 0),
            base_proximal=(float(row["base_proximal"])
                           if "base_proximal" in keys
                           and row["base_proximal"] is not None
                           else None),
            base_distal=(float(row["base_distal"])
                         if "base_distal" in keys
                         and row["base_distal"] is not None
                         else None),
            departure_ratio=(float(row["departure_ratio"])
                             if "departure_ratio" in keys else 0.0),
            swept_first=(bool(row["swept_first"])
                         if "swept_first" in keys else False),
            is_breaker=(bool(row["is_breaker"])
                        if "is_breaker" in keys else False))

    @staticmethod
    def _zone_to_row(zone: StructuralZone) -> tuple:
        return (zone.tf, zone.side, float(zone.level), float(zone.top),
                float(zone.bottom), float(zone.score), zone.tier,
                zone.status, int(zone.touches),
                float(zone.displacement_atr), int(zone.confluence),
                int(zone.liquidity), int(zone.round_number),
                int(zone.weak_break), float(zone.age_d1),
                _ts_iso(zone.swing_ts), zone.volume_ratio,
                float(zone.atr), zone.last_tested, zone.last_pattern,
                int(zone.seen_inside), int(zone.consec_beyond),
                float(zone.departure_atr), int(zone.base_bars),
                zone.base_proximal, zone.base_distal,
                float(zone.departure_ratio), int(zone.swept_first),
                int(zone.is_breaker))

    # -- reads -------------------------------------------------------

    def active_zones(self) -> list[StructuralZone]:
        """Active zones from the mirror (no SQL on the tick path).

        Expiry is applied at compute time (bar closes), not at
        read time: a zone ages out only when new bars arrive, and
        compute() runs on every bar close.
        """
        return [z for z in self._mirror.values()
                if _real_zone(z) and z.status == "active"
                and _zone_band_ok(z)]

    def major_zones(self) -> list[StructuralZone]:
        return major_zones(self.active_zones())

    def load_active_via_rtree(self, price: float, atr: float, *,
                              radius_atr: float = NEARBY_RADIUS_ATR
                              ) -> list[StructuralZone]:
        """Rebuild path: active zones near ``price`` via the R-tree
        (or the B-tree price index when RTREE is unavailable).
        Used when the mirror must be rebuilt from disk without a
        full scan — e.g. cache recovery.  Not on the tick path.
        """
        if not (_finite(price) and _finite(atr) and atr > 0
                and _finite(radius_atr) and radius_atr >= 0):
            return []
        lo, hi = price - radius_atr * atr, price + radius_atr * atr
        if self.rtree_available:
            rows = self._conn.execute(
                "SELECT z.* FROM zones z JOIN zones_rtree r "
                "ON z.id = r.id WHERE z.status = 'active' "
                "AND r.max_price >= ? AND r.min_price <= ?",
                (lo, hi)).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM zones WHERE status = 'active' "
                "AND bottom <= ? AND top >= ?", (hi, lo)).fetchall()
        zones = []
        for r in rows:
            try:
                zone = self._row_to_zone(r)
            except (TypeError, ValueError, KeyError, IndexError):
                continue
            if _zone_band_ok(zone):
                zones.append(zone)
        return zones

    def bulk_insert(self, zones) -> int:
        """Insert zones in ONE transaction (tests / seeding).

        Existing keys are skipped (INSERT OR IGNORE).  Mirror
        adopts the inserted rows.
        """
        zones = [z for z in _safe_items(zones)
                 if _real_zone(z) and _zone_band_ok(z)
                 and z.status in ("active", "mitigated",
                                  "broken", "expired", "noise")
                 and z.tier in ("MAJOR", "MINOR", "noise")
                 and (z.swing_ts is None or isinstance(
                     z.swing_ts,
                     (str, pd.Timestamp, int, float)))
                 and all(_finite(getattr(z, f, None))
                         for f in ("score", "atr", "touches",
                                   "displacement_atr", "age_d1",
                                   "consec_beyond",
                                   "departure_atr", "base_bars",
                                   "departure_ratio"))
                 and z.atr >= 0]
        if not zones:
            return 0
        inserted = 0
        with self._conn:
            for zone in zones:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO zones (tf, side, level, "
                    "top, bottom, score, tier, status, touches, "
                    "displacement_atr, confluence, liquidity, "
                    "round_number, weak_break, age_d1, swing_ts, "
                    "volume_ratio, atr, last_tested, last_pattern, "
                    "seen_inside, consec_beyond, departure_atr, "
                    "base_bars, base_proximal, base_distal, "
                    "departure_ratio, swept_first, is_breaker) VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    self._zone_to_row(zone))
                if cur.rowcount:
                    inserted += 1
                    self._mirror[zone.key] = zone
                    if self.rtree_available:
                        zid = self._conn.execute(
                            "SELECT id FROM zones WHERE tf = ? AND "
                            "side = ? AND swing_ts = ?",
                            (zone.tf, zone.side,
                             _ts_iso(zone.swing_ts))).fetchone()[0]
                        self._conn.execute(
                            "INSERT OR REPLACE INTO zones_rtree "
                            "(id, min_price, max_price) VALUES (?, ?, ?)",
                            (zid, float(zone.bottom), float(zone.top)))
        return inserted

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    # -- transaction: compute (pure) + persist (one txn) -------------

    def apply(self, frames: dict, tick_id) -> list[ZoneOutcome]:
        """Compute + persist one atomic zone transaction.

        ``frames`` = {TF: closed-bars DataFrame} snapshotted at
        tick start (forming bar excluded).  ``tick_id`` = max
        closed-bar timestamp (idempotency key).  Returns the
        outcomes; on ANY failure raises (the caller keeps the old
        cache — never partial).
        """
        # Per-transaction _bos memo: _bos depends only on the (fixed)
        # M15 snapshot + (direction, bar ts), but _apply_bar calls it
        # once per zone per bar — without the memo a seed re-runs
        # find_swings over the whole M15 prefix thousands of times
        # (the full-engine backtest never finished its first
        # refresh).  The cache lives only for this transaction and
        # is cleared in finally, so a later transaction with a
        # different M15 snapshot can never read a stale entry.
        self._bos_cache = {}
        try:
            outcomes, changed, new_marks = self.compute(frames, tick_id)
        finally:
            self._bos_cache = None
        if not changed and not new_marks:
            return outcomes
        self.persist(changed, new_marks, tick_id)
        return outcomes

    def seed(self, frames: dict) -> list[ZoneOutcome]:
        """Replay all frames through :meth:`apply` (tick_id 'seed').

        No-op for bars already processed — cursors persist per TF,
        so a later boot replays only new bars.  Seeding covers
        MN1/W1/D1/H4/H1; M15/M5 are cataloged incrementally from
        live bars onward (replaying 3y of M15/M5 is not worth the
        cost — their zones are intraday, they fade in 20 days).
        """
        return self.apply(frames, "seed")

    def compute(self, frames: dict, tick_id
                ) -> tuple[list[ZoneOutcome], list[StructuralZone],
                           dict[str, dict]]:
        """Pure outcome computation.  Reads the mirror, mutates
        only COPIES.  Never writes.  Returns ``(outcomes, changed,
        new_marks)`` where ``changed`` holds the copies and
        ``new_marks[tf] = {"cursor": last-bar-ts, "swing":
        last-checked-swing-ts}`` (timestamps, never indices — a
        re-fetched frame shifts indices, timestamps never move, so
        a re-warm can never double-count a bar or a swing).
        """
        if tick_id is not None and \
                tick_id == self._last_applied_tick_id:
            return [], [], {}
        outcomes: list[ZoneOutcome] = []
        working: dict[tuple, StructuralZone] = {}
        m15 = frames.get("M15")
        score_index = _score_index_new(self._mirror)

        def _working(key, zone: StructuralZone) -> StructuralZone:
            """Copy-on-touch: the first mutation of a zone in this
            transaction works on a copy; the mirror stays pristine
            until persist().  The caller carries the key (perf5:
            zone.key re-derives a Timestamp isoformat per call)."""
            w = working.get(key)
            if w is None:
                w = working[key] = copy.copy(zone)
                entry = score_index["by_key"].get(key)
                if entry is not None:
                    entry[2] = w
            return w

        def _swings(ohlc):
            """{index -> (side, price)} for swings in the masked
            frame (computed once per TF per transaction).  Corrupt
            bars are NaN here, so no swing window containing one
            can confirm."""
            try:
                highs, lows = find_swings(
                    ohlc[:, 1], ohlc[:, 2], SWING_N)
            except Exception:
                return {}
            out = {}
            for idx, price in highs:
                out[int(idx)] = ("resistance", float(price))
            for idx, price in lows:
                out[int(idx)] = ("support", float(price))
            return out

        new_marks: dict[str, dict] = {}
        for tf in TF_ORDER:
            frame = frames.get(tf) if isinstance(frames, dict) else None
            if not isinstance(frame, pd.DataFrame) \
                    or len(frame) < 2 * SWING_N + 5:
                continue
            # Clock first: sort stable, duplicate timestamps
            # keep-last.  Duplicate bars previously re-applied
            # one instant many times (touches/breaks counted per
            # copy) and poisoned the cursors/swing marks so the
            # next clean refresh diverged from the clean path.
            if isinstance(frame.index, pd.DatetimeIndex) \
                    and frame.index.hasnans:
                frame = frame[~frame.index.isna()]
                if len(frame) < 2 * SWING_N + 5:
                    continue
            if not frame.index.is_monotonic_increasing:
                frame = frame.sort_index(kind="stable")
            if not frame.index.is_unique:
                frame = frame[~frame.index.duplicated(keep="last")]
            # Corrupt bars are ABSENT, masked per bar — never
            # whole-frame poison (one inf bar previously voided
            # every zone and froze the cursor forever) and never
            # evidence (an inverted bar's close counted toward
            # mitigation/break; its true range minted a giant
            # short-frame ATR and a giant zone).  Junk-typed
            # (bool/string) OHLC columns are unreadable, not
            # coerced prices.
            if frame.columns.duplicated().any() or any(
                    c not in frame.columns
                    or frame[c].dtype.kind not in "fiu"
                    for c in ("open", "high", "low", "close")):
                _log.warning(
                    "zone store: %s frame unreadable, skipped", tf)
                continue
            ohlc = frame[["open", "high", "low", "close"]] \
                .to_numpy(dtype=float)
            _o, _h, _l, _c = (ohlc[:, i] for i in range(4))
            valid = (np.isfinite(ohlc).all(axis=1)
                     & (ohlc > 0).all(axis=1)
                     & (_h >= np.maximum(_o, _c))
                     & (_l <= np.minimum(_o, _c)))
            if not valid.any():
                _log.warning(
                    "zone store: %s frame degenerate, skipped", tf)
                continue
            if not valid.all():
                ohlc = np.where(valid[:, None], ohlc, np.nan)
            last_ts = frame.index[-1]
            cursor_ts = self._cursors.get(tf)
            swing_mark = self._swing_marks.get(tf) or None
            # New bars: timestamps strictly after the cursor.
            if cursor_ts is None:
                new_pos = range(len(frame))
            else:
                try:
                    cut = pd.Timestamp(cursor_ts)
                    idx = frame.index
                    if isinstance(idx, pd.DatetimeIndex) \
                            and not idx.hasnans:
                        new_pos = range(
                            int(idx.searchsorted(cut, side="right")),
                            len(frame))
                    else:
                        new_pos = [p for p, ts in enumerate(idx)
                                   if pd.Timestamp(ts) > cut]
                except Exception:
                    new_pos = range(len(frame))
            swings = _swings(ohlc)
            # Per-TF array context (perf5): bars/inserts read
            # python-float lists + prefix ATR instead of
            # frame.iloc row extraction and a Wilder recompute
            # over the whole prefix per insert.  Values are the
            # frame's own (degenerate-checked above).
            ctx = self._tf_ctx(frame, ohlc)
            # Active zones of this TF as (key, zone) pairs,
            # maintained incrementally: inserts append, terminal
            # zones drop out (identity).
            actives: list[list] = []
            for key, zone in self._mirror.items():
                if zone.tf == tf and zone.status == "active":
                    actives.append(_active_entry(
                        key, working.get(key, zone)))
            for key, zone in working.items():
                if zone.tf == tf and zone.status == "active" \
                        and key not in self._mirror:
                    actives.append(_active_entry(key, zone))
            max_swing_ts = swing_mark
            for p in new_pos:
                if p < 2 * SWING_N:
                    continue  # swing window [p-6, p] incomplete
                if not ctx["valid"][p]:
                    # Absent bar: no insert, no touch/break
                    # verdict — but the swing mark still advances
                    # past it so it cannot poison later refreshes.
                    swing_ts = ctx["iso_list"][p - 3]
                    if max_swing_ts is None \
                            or swing_ts > max_swing_ts:
                        max_swing_ts = swing_ts
                    continue
                bar = None  # built lazily (perf10): most bars
                # touch no zone and never need the bar dict
                bh, bl = ctx["high"][p], ctx["low"][p]
                # 1) Swing confirmed at q = p-3 (3 bars closed
                # after it).  Insert + apply bars q+1..p.
                q = p - 3
                swing_ts = ctx["iso_list"][q]
                if (swing_mark is None or swing_ts > swing_mark) \
                        and swings.get(q) is not None:
                    side, price = swings[q]
                    key = (tf, side, swing_ts)
                    if key not in self._mirror and key not in working:
                        zone = self._insert_zone(
                            tf, side, price, frame, q, p, m15,
                            outcomes, working, ctx,
                            score_index=score_index)
                        if zone is not None:
                            if zone.status == "active":
                                entry = _active_entry(key, zone)
                                entry[8] = p
                                actives.append(entry)
                if max_swing_ts is None or swing_ts > max_swing_ts:
                    max_swing_ts = swing_ts
                # 2) Apply bar p to every other active zone of tf.
                # Terminal removals collect and filter once after
                # the bar (perf5): zones later in this bar never
                # read actives, so outcome order is unchanged.
                dead_keys: set[tuple] = set()
                for entry in actives:
                    if entry[8] == p:
                        continue  # inserted this bar, already fed
                    key, zone = entry[0], entry[1]
                    # perf10 exact no-op skip: an away bar that
                    # cannot reach/enter/break/wick the zone
                    # (resistance: high < bottom; support: low
                    # > top, given bottom <= top) with no
                    # beyond-streak to reset can only move
                    # displacement/departure, and only when the
                    # excursion beats the stored maxima —
                    # exc <= factor  <=>  bar extreme stays
                    # inside level -/+ atr_eff*factor (atr_eff
                    # > 0; clamp at 1000 only shrinks exc).
                    # Bar floats are degenerate-checked finite
                    # for the whole frame above.  Anything else
                    # takes the full _apply_bar path.
                    if entry[7] and zone.consec_beyond == 0:
                        disp = zone.displacement_atr
                        if type(disp) in (float, int):
                            if zone.touches or zone.seen_inside:
                                factor = disp
                            elif type(zone.departure_atr) \
                                    in (float, int):
                                factor = min(
                                    disp, zone.departure_atr)
                            else:
                                factor = None
                            if factor is not None:
                                if entry[6]:
                                    if bh < entry[4] and bl >= \
                                            entry[2] - entry[5] \
                                            * factor:
                                        continue
                                elif bl > entry[3] and bh <= \
                                        entry[2] + entry[5] \
                                        * factor:
                                    continue
                    w = _working(key, zone)
                    entry[1] = w
                    if bar is None:
                        bar = self._bar_at_ctx(ctx, p)
                    term, note = self._apply_bar(w, bar, m15)
                    if term is not None:
                        outcomes.append(ZoneOutcome(
                            zone_key=key, outcome=term,
                            reason=note,
                            detail=w.describe(now=last_ts)))
                        if term in ("MITIGATED", "BROKEN"):
                            dead_keys.add(key)
                if dead_keys:
                    actives[:] = [entry for entry in actives
                                  if entry[0] not in dead_keys]
            # 3) Expiry (untested minors only; majors never expire
            # on age — only on mitigation / break).
            for entry in list(actives):
                key, zone = entry[0], entry[1]
                if zone.touches != 0:
                    continue
                age_days = _age_d1(zone.swing_ts, last_ts)
                if tf == "H4" and age_days * 24.0 > H4_EXPIRY_HOURS:
                    w = _working(key, zone)
                    w.status = "expired"
                    outcomes.append(ZoneOutcome(
                        zone_key=key, outcome="EXPIRED",
                        reason="H4 zone untested 100 bars",
                        detail=w.describe(now=last_ts)))
                    actives[:] = [e for e in actives
                                  if e[1] is not zone]
                elif tf in ("H1", "M15", "M5") and \
                        age_days > INTRADAY_EXPIRY_DAYS:
                    w = _working(key, zone)
                    w.status = "expired"
                    outcomes.append(ZoneOutcome(
                        zone_key=key, outcome="EXPIRED",
                        reason="intraday zone untested 20 D1 bars",
                        detail=w.describe(now=last_ts)))
                    actives[:] = [e for e in actives
                                  if e[1] is not zone]
            # 4) Score refresh for the TF's actives (live age).
            # Copy-first: score_zone mutates confluence flags.
            view = self._view(working)
            prepared = _prepared_others(view)
            for entry in list(actives):
                key, zone = entry[0], entry[1]
                w = _working(key, zone)
                age = _age_d1(w.swing_ts, last_ts)
                # A10: silence = time since last interaction
                # (last_tested), NOT since birth (swing_ts).
                silence = _age_d1(w.last_tested or w.swing_ts,
                                   last_ts)
                score, tier = score_zone(w, view, age_d1=age,
                                         silence_d1=silence,
                                         _prepared=prepared)
                if score != w.score or tier != w.tier:
                    w.score, w.tier = score, tier
                    w.age_d1 = age
                    if w.status == "active" and tier == "noise":
                        w.status = "noise"
                        outcomes.append(ZoneOutcome(
                            zone_key=key, outcome="FADED",
                            reason="score fell to noise",
                            detail=w.describe(now=last_ts)))
                        actives[:] = [e for e in actives
                                      if e[1] is not zone]
            new_marks[tf] = {"cursor": _ts_iso(last_ts),
                             "swing": max_swing_ts or swing_mark or ""}
        # 5) Cluster rule: slowest-TF BROKEN propagates to
        # sub-zones inside its band (BROKEN wins over MITIGATED).
        # Same-transaction scope only: a parent that broke in an
        # earlier transaction is already dead; a sub-zone that
        # holds on its own afterwards is a genuine hold.
        self._apply_cluster_rule(outcomes, working, frames,
                                 score_index=score_index)
        # 6) P3 BREAKER records (canon-conditional): a zone that
        # was SWEPT FIRST (liquidity taken through its far edge
        # while it lived) and then BROKE leaves a flipped-polarity
        # record at the same band — support becomes resistance and
        # vice versa — tradeable on retest.  A zone that broke
        # WITHOUT a prior sweep stays simply broken: no record, no
        # retest interest (the break carried no trapped liquidity
        # story).  Runs after the cluster rule so cluster-broken
        # sub-zones are judged on their final state.
        self._record_breakers(outcomes, working, frames,
                              score_index=score_index)
        changed = [w for w in working.values()
                   if w != self._mirror.get(w.key)]
        return outcomes, changed, new_marks

    def _record_breakers(self, outcomes, working, frames,
                         score_index=None) -> None:
        """Create breaker records for this transaction's BROKEN
        outcomes whose zones were swept first.  Mutates ``working``
        + ``outcomes`` only (compute() stays pure)."""
        broken_keys = [o.zone_key for o in outcomes
                       if o.outcome == "BROKEN"]
        if not broken_keys:
            return
        view = self._view(working)
        for key in broken_keys:
            zone = working.get(key) or next(
                (z for z in view if z.key == key), None)
            if zone is None or not zone.swept_first \
                    or not _zone_band_ok(zone):
                continue
            frame = frames.get(zone.tf)
            if frame is None or not len(frame):
                continue
            break_ts = _ts_iso(frame.index[-1])
            flipped = "support" if zone.side == "resistance" \
                else "resistance"
            bkey = (zone.tf, flipped, break_ts)
            if bkey in self._mirror or bkey in working:
                continue
            breaker = StructuralZone(
                tf=zone.tf, side=flipped, level=float(zone.level),
                top=float(zone.top), bottom=float(zone.bottom),
                status="active", swing_ts=break_ts,
                atr=float(zone.atr),
                base_proximal=zone.base_proximal,
                base_distal=zone.base_distal,
                base_bars=int(zone.base_bars), is_breaker=True,
                age_d1=0.0)
            if score_index is not None:
                score, tier = score_zone(
                    breaker, (), age_d1=0.0,
                    _prepared=_score_index_window(
                        score_index, breaker))
            else:
                score, tier = score_zone(
                    breaker, view + [breaker], age_d1=0.0)
            breaker.score, breaker.tier = score, tier
            if tier == "noise":
                breaker.status = "noise"
            working[bkey] = breaker
            if score_index is not None:
                _score_index_add(score_index, bkey, breaker)
            outcomes.append(ZoneOutcome(
                zone_key=bkey, outcome="BREAKER",
                reason=("swept first, then broke — flipped "
                        "polarity record (breaker)"),
                detail=breaker.describe(now=frame.index[-1])))

    def _view(self, working: dict) -> list[StructuralZone]:
        """Current-transaction working set (copies + untouched)."""
        view = dict(self._mirror)
        view.update(working)
        return list(view.values())

    @staticmethod
    def _bar_at(frame, p: int) -> dict:
        row = frame.iloc[p]
        return {"ts": frame.index[p],
                "high": float(row["high"]), "low": float(row["low"]),
                "close": float(row["close"])}

    @staticmethod
    def _tf_ctx(frame, ohlc) -> dict:
        """Array context for one TF frame in compute() (perf5).

        ``atr`` is the full-frame Wilder series: its value at p
        is exactly atr14(frame.iloc[:p+1]) for p+1 >= 14 (the
        recursion is causal, same seed, same operations — a
        seed that lands after p reads 0.0 both ways).  Short
        prefixes keep atr14's raw mean-TR form via ``raw_tr``.
        Volume arrays only when the columns are numeric-typed;
        junk-typed volume keeps _insert_zone's original path.
        """
        from .atr import atr_series
        high, low, close = ohlc[:, 1], ohlc[:, 2], ohlc[:, 3]
        prev = np.empty_like(close)
        if len(close):
            prev[0] = close[0]
            prev[1:] = close[:-1]
        raw_tr = np.maximum(
            high - low,
            np.maximum(np.abs(high - prev), np.abs(low - prev)))
        # Geometry mask: corrupt bars arrive NaN-masked from
        # compute(); a true range also needs the previous close
        # sound.  The short-prefix mean over raw_tr previously
        # read an inverted/inf bar into a giant formation ATR.
        valid = np.isfinite(ohlc).all(axis=1) \
            & (ohlc > 0).all(axis=1) \
            & (high >= np.maximum(ohlc[:, 0], close)) \
            & (low <= np.minimum(ohlc[:, 0], close))
        # ATR parity with multitf.atr14 (the docstring's
        # contract): atr14 masks close-geometry bars absent
        # (high >= close >= low; open is not an ATR input)
        # before the Wilder recursion, so the bar AFTER a
        # corrupt one has no true range either (its prev
        # close is absent).  Feeding atr_series the raw
        # arrays let that next bar update the recursion off
        # the corrupt close — prefix ATR diverged from
        # atr14 from there on.  Mask here too; compute()
        # already strict-masks, so production is unchanged
        # and direct callers get the same fail-closed read.
        valid_close = (np.isfinite(high) & np.isfinite(low)
                       & np.isfinite(close) & (high > 0)
                       & (low > 0) & (close > 0)
                       & (high >= close) & (low <= close))
        sound = valid_close & np.concatenate(
            [[valid_close[0]], valid_close[:-1]]) \
            if len(valid_close) else valid_close
        raw_tr = np.where(sound & np.isfinite(raw_tr),
                          raw_tr, np.nan)
        atr_high = np.where(valid_close, high, np.nan)
        atr_low = np.where(valid_close, low, np.nan)
        atr_close = np.where(valid_close, close, np.nan)
        # perf11: ts/iso precomputed once per TF — compute()
        # reads swing_ts for nearly every bar and _bar_at_ctx
        # boxed frame.index[p] twice per touched bar (47k
        # Timestamp boxings per seed).  Iteration boxes each
        # stamp once; values identical to index[p] / _ts_iso.
        ts_list = list(frame.index)
        ctx = {
            "open": ohlc[:, 0].tolist(),
            "high": high.tolist(),
            "low": low.tolist(),
            "close": close.tolist(),
            "index": frame.index,
            "ts": ts_list,
            "iso_list": [_ts_iso(ts) for ts in ts_list],
            "atr": atr_series(atr_high, atr_low, atr_close),
            "raw_tr": raw_tr,
            "valid": valid.tolist(),
            "volume": None,
            "real_volume": None,
        }
        ctx["volume_junk"] = False
        for col in ("volume", "real_volume"):
            if col in frame:
                if frame[col].dtype.kind in "fiu":
                    ctx[col] = frame[col].to_numpy(dtype=float)
                else:
                    ctx["volume_junk"] = True
        return ctx

    @staticmethod
    def _bar_at_ctx(ctx, p: int) -> dict:
        return {"ts": ctx["ts"][p], "ts_iso": ctx["iso_list"][p],
                "high": ctx["high"][p], "low": ctx["low"][p],
                "close": ctx["close"][p]}

    def _insert_zone(self, tf, side, price, frame, q, p, m15,
                     outcomes, working,
                     ctx=None, score_index=None
                     ) -> StructuralZone | None:
        """Create a zone from a confirmed swing at ``q``; apply the
        bars after the swing (``q+1..p``) immediately.  A zone that
        goes terminal inside its own formation window is stored
        with that terminal status (never briefly active)."""
        if not _finite(price) or float(price) <= 0:
            return None
        try:
            if ctx is not None and p + 1 >= 14:
                atr = float(ctx["atr"][p])
            elif ctx is not None and p + 1 >= 2:
                _tr = ctx["raw_tr"][:p + 1]
                _tr = _tr[np.isfinite(_tr)]
                atr = float(np.mean(_tr)) if len(_tr) else 0.0
            elif ctx is not None:
                atr = 0.0
            else:
                atr = float(atr14(frame.iloc[:p + 1]))
        except Exception:
            return None
        if not _finite(atr) or atr <= 0:
            return None
        # The band itself must be a real price band: a giant
        # ATR pushing bottom through zero (or top to inf) is a
        # degenerate zone, never stored.
        if not _valid_geometry(
                float(price), float(price) + ZONE_HALF_ATR * atr,
                float(price) - ZONE_HALF_ATR * atr):
            return None
        try:
            if ctx is not None and not ctx["volume_junk"] and (
                    ctx["volume"] is not None
                    or ctx["real_volume"] is not None):
                # Same choice/sums as the frame path: pandas sum
                # (skipna) decides real_volume, numpy mean over
                # the same prefix values.
                if ctx["real_volume"] is not None and float(
                        pd.Series(ctx["real_volume"][:p + 1]).sum()
                ) > 0:
                    vols = ctx["real_volume"][:p + 1]
                    swing_vol = float(ctx["real_volume"][q])
                elif ctx["volume"] is not None:
                    vols = ctx["volume"][:p + 1]
                    swing_vol = float(ctx["volume"][q])
                else:
                    # real_volume present but not positive and no
                    # volume column: the frame path KeyErrors.
                    raise KeyError("volume")
                mean_vol = float(vols.mean()) if len(vols) else 0.0
                volume_ratio = (swing_vol / mean_vol) \
                    if mean_vol > 0 and _finite(swing_vol) \
                    and _finite(mean_vol) else None
                if volume_ratio is not None \
                        and not _finite(volume_ratio):
                    volume_ratio = None
            elif ctx is not None and not ctx["volume_junk"] \
                    and "volume" not in frame \
                    and "real_volume" not in frame:
                volume_ratio = None
            else:
                vol_col = "real_volume" if "real_volume" in frame \
                    and float(frame.iloc[:p + 1]["real_volume"]
                              .sum()) > 0 else "volume"
                vols = frame.iloc[:p + 1][vol_col] \
                    .to_numpy(dtype=float)
                mean_vol = float(vols.mean()) if len(vols) else 0.0
                swing_vol = float(frame.iloc[q][vol_col]) \
                    if vol_col in frame else 0.0
                volume_ratio = (swing_vol / mean_vol) \
                    if mean_vol > 0 and _finite(swing_vol) \
                    and _finite(mean_vol) else None
                if volume_ratio is not None \
                        and not _finite(volume_ratio):
                    volume_ratio = None
        except Exception:
            volume_ratio = None
        # A4 base length: consecutive bars ending at the swing
        # whose ranges overlap the band and stay within 1 ATR —
        # the consolidation price sat in before departing.
        # P3: the same walk captures BASE-CANDLE GEOMETRY (A11
        # full version): the body edges of that base.  Demand:
        # proximal = the highest body top in the base (where the
        # imbalance starts), distal = the lowest wick.  Supply is
        # the mirror.  When no bar qualifies as base, the swing
        # bar alone is the base.
        base_bars = 0
        base_proximal = None
        base_distal = None
        try:
            band_lo = float(price) - ZONE_HALF_ATR * atr
            band_hi = float(price) + ZONE_HALF_ATR * atr
            body_edges: list[tuple[float, float, float, float]] = []
            j = q
            while j >= 0 and base_bars < 12:
                if ctx is not None:
                    hi, lo = ctx["high"][j], ctx["low"][j]
                    o, cl = ctx["open"][j], ctx["close"][j]
                else:
                    row = frame.iloc[j]
                    hi, lo = float(row["high"]), float(row["low"])
                    o, cl = float(row["open"]), float(row["close"])
                if not all(_finite(v) and v > 0
                           for v in (hi, lo, o, cl)) \
                        or hi < max(o, cl) or lo > min(o, cl) \
                        or hi - lo > 1.0 * atr \
                        or hi < band_lo or lo > band_hi:
                    break
                body_edges.append((max(o, cl), min(o, cl), hi, lo))
                base_bars += 1
                j -= 1
            if not body_edges:
                if ctx is not None:
                    o, cl = ctx["open"][q], ctx["close"][q]
                    hi_q, lo_q = ctx["high"][q], ctx["low"][q]
                else:
                    row = frame.iloc[q]
                    o, cl = float(row["open"]), float(row["close"])
                    hi_q, lo_q = float(row["high"]), float(row["low"])
                body_edges.append((max(o, cl), min(o, cl),
                                   hi_q, lo_q))
            if side == "support":
                base_proximal = max(e[0] for e in body_edges)
                base_distal = min(e[3] for e in body_edges)
            else:
                base_proximal = min(e[1] for e in body_edges)
                base_distal = max(e[2] for e in body_edges)
        except Exception:
            base_bars = 0
            base_proximal = None
            base_distal = None
        if not (_finite(base_proximal) and base_proximal > 0
                and _finite(base_distal) and base_distal > 0):
            base_proximal = base_distal = None
        zone = StructuralZone(
            tf=tf, side=side, level=float(price),
            top=float(price) + ZONE_HALF_ATR * atr,
            bottom=float(price) - ZONE_HALF_ATR * atr,
            status="active", swing_ts=frame.index[q],
            atr=atr, volume_ratio=volume_ratio, base_bars=base_bars,
            base_proximal=base_proximal, base_distal=base_distal,
            age_d1=_age_d1(frame.index[q], frame.index[p]))
        for j in range(q + 1, p + 1):
            term, note = self._apply_bar(
                zone,
                self._bar_at_ctx(ctx, j) if ctx is not None
                else self._bar_at(frame, j), m15)
            if term is not None:
                outcomes.append(ZoneOutcome(
                    zone_key=zone.key, outcome=term, reason=note,
                    detail=zone.describe(now=frame.index[p])))
                break
        if zone.status == "active":
            if score_index is not None:
                score, tier = score_zone(
                    zone, (), age_d1=zone.age_d1,
                    _prepared=_score_index_window(
                        score_index, zone))
            else:
                score, tier = score_zone(
                    zone, self._view(working),
                    age_d1=zone.age_d1)
            zone.score, zone.tier = score, tier
            if tier == "noise":
                zone.status = "noise"
        working[zone.key] = zone
        if score_index is not None:
            _score_index_add(score_index, zone.key, zone)
        return zone

    def _apply_bar(self, zone: StructuralZone, bar: dict, m15
                   ) -> tuple[str | None, str]:
        """One bar against one zone.  Returns ``(terminal, note)``
        where terminal is MITIGATED / BROKEN / TOUCHED / None.

        The CLOSE governs: inside -> mitigation candidate, beyond
        -> break candidate, away -> touch candidate.  A wick
        beyond the far edge never decides by itself.
        """
        if zone.status != "active":
            return None, ""
        c, h, l = bar["close"], bar["high"], bar["low"]
        # A degenerate bar is no evidence: it must not count a
        # touch (NaN close fell into the away branch), sweep, or
        # move displacement.  perf9: plain-float fast path
        # inlines _finite (743k calls on the seed); junk types
        # keep the original conversion verdicts.
        level, top, bottom = zone.level, zone.top, zone.bottom
        if type(c) is float and type(h) is float \
                and type(l) is float and type(level) is float \
                and type(top) is float and type(bottom) is float:
            isfinite = math.isfinite
            if not (isfinite(c) and isfinite(h) and isfinite(l)
                    and c > 0 and h > 0 and l > 0
                    and l <= c <= h
                    and isfinite(level) and isfinite(top)
                    and isfinite(bottom) and level > 0
                    and 0 < bottom <= top):
                return None, ""
        elif not (_finite(c) and _finite(h) and _finite(l)
                  and c > 0 and h > 0 and l > 0
                  and l <= c <= h
                  and level > 0 and 0 < bottom <= top):
            return None, ""
        z_atr = zone.atr
        if type(z_atr) is float or type(z_atr) is int:
            atr = z_atr if math.isfinite(z_atr) \
                and z_atr > 0 else 1.0
        else:
            atr = z_atr if _finite(z_atr) and z_atr > 0 else 1.0
        # Displacement: max excursion AWAY from the zone.
        resistance = zone.side == "resistance"
        if resistance:
            exc = (level - l) / atr
        else:
            exc = (h - level) / atr
        # A near-zero formation ATR makes the ratio overflow to
        # inf; clamp so departure/displacement stay finite facts.
        if type(exc) is float:
            exc = min(exc, 1000.0) if math.isfinite(exc) else 0.0
        else:
            exc = min(exc, 1000.0) if _finite(exc) else 0.0
        if exc > zone.displacement_atr:
            zone.displacement_atr = exc
        # A3: formation departure tracks the same excursion ONLY
        # until the zone is first tested (a touch or an inside
        # close) — after that, later travel must not rewrite the
        # grade the departure earned at formation.
        if zone.touches == 0 and not zone.seen_inside \
                and exc > zone.departure_atr:
            zone.departure_atr = exc
        far = top if resistance else bottom
        near = bottom if resistance else top
        inside = bottom <= c <= top
        beyond = (c > far) if resistance else (c < far)
        wick_beyond = (h > far) if resistance else (l < far)
        breakout_dir = 1 if resistance else -1
        ts_iso = bar.get("ts_iso") or _ts_iso(bar["ts"])
        # P3 breaker provenance: liquidity was swept through the
        # far edge while this zone lived.  Recorded on ANY bar
        # whose wick pierces the far edge — if the zone later
        # breaks (rather than rejecting), the sweep-first canon
        # condition for a breaker record is met.
        if wick_beyond:
            zone.swept_first = True
        if inside:
            if zone.consec_beyond > 0:
                zone.weak_break = True  # beyond close, returned
            zone.consec_beyond = 0
            zone.seen_inside = True
            zone.last_tested = ts_iso
            penetration = (c - near) if resistance else (near - c)
            if penetration >= MITIGATION_PUSH_ATR * atr:
                zone.status = "mitigated"
                zone.last_pattern = "sweep" if wick_beyond else "OB"
                note = ""
                if wick_beyond and self._bos(
                        m15, breakout_dir, bar["ts"]):
                    note = ("wick beyond far edge + BOS present, "
                            "close inside -> MITIGATED (close governs)")
                return "MITIGATED", note
            return None, ""
        if beyond:
            zone.consec_beyond += 1
            zone.last_tested = ts_iso
            zone.last_pattern = "sweep"
            if zone.consec_beyond >= 2 and self._bos(
                    m15, breakout_dir, bar["ts"]):
                zone.status = "broken"
                note = ""
                if zone.seen_inside:
                    note = ("prior inside close, then 2 closes "
                            "beyond + BOS")
                return "BROKEN", note
            return None, ""
        # Away: close never entered the zone.
        if zone.consec_beyond > 0:
            zone.weak_break = True  # beyond close, returned
        zone.consec_beyond = 0
        reached = (h >= near) if resistance else (l <= near)
        if reached:
            zone.touches += 1
            zone.last_tested = ts_iso
            zone.last_pattern = "sweep" if wick_beyond else "OB"
            return "TOUCHED", ""
        return None, ""

    def _bos(self, m15, direction: int, up_to_ts) -> bool:
        """M15 break of structure in ``direction``, causal: only
        M15 bars with ts <= ``up_to_ts``.  No/short M15 -> True
        (closes alone decide; documented, not fabricated).

        Pure in (M15 snapshot, direction, up_to_ts): within one
        transaction the M15 snapshot is fixed, so results are
        memoized per transaction by apply() (see _bos_cache).
        Outside a transaction the cache is None and this computes
        directly.
        """
        cache = self._bos_cache
        key = None
        if cache is not None:
            try:
                # The M15 snapshot is part of the identity: a
                # different snapshot inside one transaction must
                # not read the first snapshot's verdict (the
                # _bos_ctx guard already knew this; the result
                # memo did not).  The strong ref keeps id(m15)
                # from recycling inside the transaction.
                refs = cache.setdefault("_bos_refs", {})
                refs[id(m15)] = m15
                key = (id(m15), int(direction), _ts_iso(up_to_ts))
            except Exception:
                key = None
            if key is not None and key in cache:
                return cache[key]
        result = self._bos_fast(m15, direction, up_to_ts)
        if cache is not None and key is not None:
            cache[key] = result
        return result

    def _bos_ctx(self, m15):
        """Precomputed M15 swings for this transaction, or None.

        ``_bos`` is called once per zone per bar; recomputing
        ``find_swings`` over the whole M15 prefix on every call is
        O(bars x zones x M15) and never finished the first refresh
        in the full-engine backtest.  The swings are computed ONCE
        per transaction over the full M15 frame and reused: a swing
        at position ``i`` depends only on bars ``[i-n, i+n]``, so
        the swings valid for a prefix of length ``L`` are exactly
        the full-frame swings with ``i < L - n`` (no lookahead —
        same window, same values).  Returns ``(index, highs,
        lows)`` or None (no cache / non-monotonic index -> the
        caller falls back to the direct computation).
        """
        cache = self._bos_cache
        if cache is None or m15 is None:
            return None
        ctx = cache.get("_ctx")
        if ctx is not None:
            if ctx[0] is m15:
                return ctx
            # Different M15 snapshot inside one transaction (should
            # not happen): recompute rather than reuse.
        try:
            if not m15.index.is_monotonic_increasing:
                return None
            highs, lows = find_swings(
                m15["high"].to_numpy(dtype=float),
                m15["low"].to_numpy(dtype=float), SWING_N)
        except Exception:
            return None
        ctx = (m15, m15.index, highs, lows,
               [p[0] for p in highs], [p[0] for p in lows])
        cache["_ctx"] = ctx
        return ctx

    def _bos_fast(self, m15, direction: int, up_to_ts) -> bool:
        """BOS via the precomputed per-transaction M15 swings."""
        ctx = self._bos_ctx(m15)
        if ctx is None:
            return self._bos_uncached(m15, direction, up_to_ts)
        _, index, highs, lows, high_pos, low_pos = ctx
        try:
            ts = pd.Timestamp(up_to_ts)
        except Exception:
            return True
        length = int(index.searchsorted(ts, side="right"))
        if length < 2 * SWING_N + 5:
            return True
        try:
            close = float(m15["close"].iloc[length - 1])
        except Exception:
            return True
        if not _finite(close) or close <= 0:
            return True
        # Swings valid for this prefix: position i < length - n
        # (their [i-n, i+n] window lies fully inside the prefix).
        limit = length - SWING_N
        if direction > 0:
            k = bisect.bisect_right(high_pos, limit - 1)
            return k > 0 and close > highs[k - 1][1]
        k = bisect.bisect_right(low_pos, limit - 1)
        return k > 0 and close < lows[k - 1][1]

    def _bos_uncached(self, m15, direction: int, up_to_ts) -> bool:
        if m15 is None or len(m15) < 2 * SWING_N + 5:
            return True
        try:
            sub = m15.loc[:pd.Timestamp(up_to_ts)]
        except Exception:
            return True
        if len(sub) < 2 * SWING_N + 5:
            return True
        try:
            highs, lows = find_swings(
                sub["high"].to_numpy(dtype=float),
                sub["low"].to_numpy(dtype=float), SWING_N)
            close = float(sub.iloc[-1]["close"])
        except Exception:
            return True
        if not _finite(close) or close <= 0:
            return True
        if direction > 0:
            return bool(highs) and close > highs[-1][1]
        return bool(lows) and close < lows[-1][1]

    def _apply_cluster_rule(self, outcomes, working, frames,
                            score_index=None) -> None:
        """Cluster consistency: a BROKEN slowest-TF zone breaks
        its faster-TF sub-zones inside its band (BROKEN wins over
        MITIGATED / TOUCHED / NONE).  Each zone keeps exactly one
        outcome: an overridden outcome REPLACES the original in
        the outcomes list (the original is noted in the reason).
        """
        view = self._view(working)
        # Candidates: active zones + zones that went terminal THIS
        # transaction (BROKEN parents + MITIGATED sub-zones are the
        # override's whole point — a mitigated sub-zone inside a
        # broken parent's band becomes BROKEN, not mitigated).
        # A parent broken in an EARLIER transaction is already
        # dead and does not propagate; EXPIRED / FADED zones keep
        # their own terminal state.
        terminal = {"BROKEN", "MITIGATED"}
        # Precompute once: the original code re-scanned ALL outcomes
        # per zone (zones x outcomes) while recomputing z.key
        # (pd.Timestamp().isoformat()) on every comparison — 176s
        # of a 189s seed.  Set lookups are exactly equivalent here:
        # candidates are computed before the loop mutates outcomes.
        terminal_keys = {o.zone_key for o in outcomes
                         if o.outcome in terminal}
        candidates = []
        key_of = {}
        for z in view:
            if z.status == "active" or z.key in terminal_keys:
                candidates.append(z)
                key_of[id(z)] = z.key
        # perf9: broken_keys / first-outcome maintained
        # incrementally (the per-cluster rebuild over all
        # outcomes was clusters x outcomes).  Mutations only
        # ADD broken keys and append BROKEN outcomes for subs
        # that are then status-broken (never reprocessed), so
        # the incremental sets see exactly what the rebuild
        # saw; final order = surviving originals + appends in
        # processing order, as the in-place replace produced.
        broken_keys = {o.zone_key for o in outcomes
                       if o.outcome == "BROKEN"}
        first_outcome = {}
        for o in outcomes:
            if o.zone_key not in first_outcome:
                first_outcome[o.zone_key] = o.outcome
        removed_keys = set()
        appended = []
        tf_rank = {tf: i for i, tf in enumerate(TF_ORDER)}
        for cluster in find_clusters(
                candidates,
                include_statuses=("active", "broken", "mitigated")):
            zones = cluster["zones"]
            broken = [z for z in zones
                      if key_of[id(z)] in broken_keys]
            if not broken:
                continue
            broken = [z for z in broken if z.tf in tf_rank]
            if not broken:
                continue
            parent = min(broken, key=lambda z: tf_rank[z.tf])
            parent_key = key_of[id(parent)]
            parent_rank = tf_rank[parent.tf]
            for sub in zones:
                sub_key = key_of[id(sub)]
                if sub_key == parent_key:
                    continue
                if sub.tf not in tf_rank \
                        or tf_rank[sub.tf] <= parent_rank:
                    continue
                if not (parent.bottom <= sub.level <= parent.top):
                    continue
                w = working.get(sub_key)
                if w is None:
                    w = copy.copy(sub)
                    working[sub_key] = w
                    if score_index is not None:
                        entry = score_index["by_key"].get(sub_key)
                        if entry is not None:
                            entry[2] = w
                if w.status == "broken":
                    continue
                prev = first_outcome.get(sub_key, "NONE")
                w.status = "broken"
                w.last_pattern = "sweep"
                # Replace the sub-zone's outcome (one per zone).
                removed_keys.add(sub_key)
                broken_keys.add(sub_key)
                frame = frames.get(sub.tf)
                appended.append(ZoneOutcome(
                    zone_key=sub_key, outcome="BROKEN",
                    reason=("cluster broken, sub-zones broken with "
                            f"parent (was {prev})"),
                    detail=w.describe(
                        now=_ts_iso(frame.index[-1])
                        if frame is not None and len(frame)
                        else None)))
        if appended:
            outcomes[:] = [o for o in outcomes
                           if o.zone_key not in removed_keys] \
                + appended

    def persist(self, changed, new_marks, tick_id) -> None:
        """Write ``changed`` + watermarks + tick id in ONE SQLite
        transaction.  On success the mirror adopts the copies +
        watermarks; on failure the transaction rolls back and the
        mirror is untouched (the next refresh re-derives it).
        """
        changed = [z for z in changed if _zone_band_ok(z)
                   and _finite(z.score) and _finite(z.atr)]
        with self._conn:
            for zone in changed:
                self._conn.execute(
                    "INSERT INTO zones (tf, side, level, top, "
                    "bottom, score, tier, status, touches, "
                    "displacement_atr, confluence, liquidity, "
                    "round_number, weak_break, age_d1, swing_ts, "
                    "volume_ratio, atr, last_tested, last_pattern, "
                    "seen_inside, consec_beyond, departure_atr, "
                    "base_bars, base_proximal, base_distal, "
                    "departure_ratio, swept_first, is_breaker) VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(tf, side, swing_ts) DO UPDATE SET "
                    "level=excluded.level, top=excluded.top, "
                    "bottom=excluded.bottom, score=excluded.score, "
                    "tier=excluded.tier, status=excluded.status, "
                    "touches=excluded.touches, "
                    "displacement_atr=excluded.displacement_atr, "
                    "confluence=excluded.confluence, "
                    "liquidity=excluded.liquidity, "
                    "round_number=excluded.round_number, "
                    "weak_break=excluded.weak_break, "
                    "age_d1=excluded.age_d1, "
                    "volume_ratio=excluded.volume_ratio, "
                    "atr=excluded.atr, last_tested=excluded.last_tested, "
                    "last_pattern=excluded.last_pattern, "
                    "seen_inside=excluded.seen_inside, "
                    "consec_beyond=excluded.consec_beyond, "
                    "departure_atr=excluded.departure_atr, "
                    "base_bars=excluded.base_bars, "
                    "base_proximal=excluded.base_proximal, "
                    "base_distal=excluded.base_distal, "
                    "departure_ratio=excluded.departure_ratio, "
                    "swept_first=excluded.swept_first, "
                    "is_breaker=excluded.is_breaker",
                    self._zone_to_row(zone))
                if self.rtree_available:
                    zid = self._conn.execute(
                        "SELECT id FROM zones WHERE tf = ? AND "
                        "side = ? AND swing_ts = ?",
                        (zone.tf, zone.side,
                         _ts_iso(zone.swing_ts))).fetchone()[0]
                    self._conn.execute(
                        "INSERT OR REPLACE INTO zones_rtree "
                        "(id, min_price, max_price) VALUES (?, ?, ?)",
                        (zid, float(zone.bottom), float(zone.top)))
            for tf, marks in new_marks.items():
                self._conn.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (f"cursor_{tf}", str(marks["cursor"])))
                self._conn.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (f"swing_{tf}", str(marks["swing"])))
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("last_applied_tick_id", str(tick_id)))
        for zone in changed:
            self._mirror[zone.key] = zone
        for tf, marks in new_marks.items():
            self._cursors[tf] = str(marks["cursor"])
            self._swing_marks[tf] = str(marks["swing"])
        self._last_applied_tick_id = str(tick_id)


# ---------------------------------------------------------------- cache

@dataclass(frozen=True)
class _Snapshot:
    """One immutable cache version.  Readers hold a reference —
    never torn (the snapshot never mutates after publication)."""

    version: int
    zones: tuple            # all active zones, sorted by level
    prices: tuple           # their levels (bisect index)
    majors: tuple           # active MAJOR zones, sorted by level
    major_prices: tuple     # their levels (bisect index)
    outcomes: tuple         # last applied outcomes (ZoneOutcome)
    tick_id: str
    reason: str
    refreshed_at: str


class _FrozenZone(StructuralZone):
    """A snapshot zone: attribute writes fail closed (conc4c).

    The snapshot claimed immutability while aliasing the store
    mirror's mutable zones — a later status/level mutation (or a
    reader mutating a returned zone) rewrote the published
    snapshot away from its bisect index.  Freezing on publish
    keeps the tick-path query copy-free: nearby() hands out the
    frozen objects themselves."""

    def __setattr__(self, name, value):
        if getattr(self, "_frozen", False):
            raise AttributeError(
                f"snapshot zone is immutable: {name!r}")
        super().__setattr__(name, value)

    def __delattr__(self, name):
        if getattr(self, "_frozen", False):
            raise AttributeError(
                f"snapshot zone is immutable: {name!r}")
        super().__delattr__(name)


def _secret_dress(text) -> bool:
    """Secret assignment dress in a free-text zone field
    (perf24b; perf15 chunked/NATO/braille/pass-pwd shapes
    via the finite seam, honest pass_rate stands)."""
    return secret_dress15(text)


def _scrub_text(value, fallback=""):
    if type(value) is str and _secret_dress(value):
        return fallback
    return value


def _freeze_zone(zone) -> _FrozenZone:
    # perf24b: a forged _FrozenZone that was never frozen
    # (_frozen unset) was trusted as-is and stayed mutable
    # inside the published snapshot.  Only an exact-type,
    # actually-frozen zone rides; everything else refreezes
    # from a deep copy (nested mutables were shared).
    if type(zone) is _FrozenZone \
            and zone.__dict__.get("_frozen") is True:
        return zone
    frozen = object.__new__(_FrozenZone)
    frozen.__dict__.update(
        {k: copy.deepcopy(v) if isinstance(v, (list, dict, set))
         else v for k, v in zone.__dict__.items()
         if k != "_frozen"})
    # Junk MAJOR score (nan/inf/negative) demotes: major_zones
    # judged finite, the cache did not.
    if not (_finite(frozen.__dict__.get("score"))
            and frozen.__dict__.get("score", 0) >= 0):
        frozen.__dict__["tier"] = "noise"
        frozen.__dict__["score"] = 0.0
    for _field in ("swing_ts", "last_tested", "last_pattern"):
        if _field in frozen.__dict__:
            frozen.__dict__[_field] = _scrub_text(
                frozen.__dict__[_field], None)
    object.__setattr__(frozen, "_frozen", True)
    return frozen


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1,
              max(0, math.ceil(p / 100.0 * len(sorted_vals)) - 1))
    return sorted_vals[idx]


class ZoneCache:
    """In-memory execution-path zone cache (versioned, copy-on-write).

    The tick loop queries THIS, never SQLite.  Single writer (the
    tick loop): :meth:`swap` builds a new immutable snapshot and
    swaps the reference (version++).  Readers copy the reference
    and read only from that snapshot — old or new, never mixed.
    Query timings are recorded per call (deque, maxlen 2000) for
    the /status p50/p95/p99 line.
    """

    def __init__(self):
        self._current = _Snapshot(
            version=0, zones=(), prices=(), majors=(),
            major_prices=(), outcomes=(), tick_id="",
            reason="startup", refreshed_at="")
        self._lock = threading.Lock()
        self._durations: deque = deque(maxlen=2000)
        self._queries = 0
        #: Guards durations/queries (conc4c): stats() iterating the
        #: deque while a query appends, and lost counter increments
        #: under concurrent readers.
        self._stats_lock = threading.Lock()

    def swap(self, zones, outcomes, tick_id, *,
             reason: str = "bar close") -> int:
        """Publish a new snapshot (copy-on-write).  Returns the new
        version.  ``zones`` = full active list (from the store's
        mirror).  Infallible reference swap — the caller persists
        to SQLite BEFORE swapping, so a persist failure never
        leaves a swapped-but-unpersisted cache.

        win5b: the build runs UNDER the swap lock.  Building
        outside it let a slow swap (started first, older data)
        publish after a newer swap and silently rewind the
        cache — version still incremented, so nothing looked
        wrong.  Readers never take this lock, so holding it
        across the build stalls only other writers.
        """
        with self._lock:
            return self._swap_locked(zones, outcomes, tick_id,
                                     reason=reason)

    def _swap_locked(self, zones, outcomes, tick_id, *,
                     reason: str = "bar close") -> int:
        # Freeze on publish (conc4c): the snapshot is immutable,
        # so it must not alias the caller's mutable zone objects
        # — the store mirror keeps mutating its zones
        # (status/touches) after the swap.
        # Freeze first, judge the frozen snapshot: a lying
        # subclass's properties are not read at all, and a
        # raising iterable publishes empty (fail closed),
        # never a torn half-list or a tick-path crash.
        actives = sorted(
            (fz for fz in (_freeze_zone(z)
                           for z in _safe_items(zones)
                           if _real_zone(z))
             if getattr(fz, "status", None) == "active"
             and _zone_band_ok(fz)),
            key=lambda z: float(z.level))
        majors = tuple(z for z in actives if z.tier == "MAJOR")
        outcome_items = [o for o in _safe_items(outcomes)
                         if type(o) is ZoneOutcome]
        try:
            tick_id = str(tick_id)
        except Exception:  # noqa: BLE001 - junk id, absent
            tick_id = ""
        tick_id = _scrub_text(tick_id, "")
        if not isinstance(reason, str):
            reason = "bar close"
        reason = _scrub_text(reason, "bar close")
        outcome_items = [copy.copy(o) for o in outcome_items]
        for _o in outcome_items:
            for _field in ("detail", "tick_id", "reason"):
                if _field in _o.__dict__:
                    _o.__dict__[_field] = _scrub_text(
                        _o.__dict__[_field], "")
        version = self._current.version + 1
        self._current = _Snapshot(
            version=version,
            zones=tuple(actives),
            prices=tuple(float(z.level) for z in actives),
            majors=majors,
            major_prices=tuple(float(z.level) for z in majors),
            outcomes=tuple(outcome_items),
            tick_id=tick_id,
            reason=reason,
            refreshed_at=pd.Timestamp.now(tz="UTC").isoformat())
        return version

    def nearby(self, price: float, atr: float, *,
               radius_atr: float = NEARBY_RADIUS_ATR):
        """Zones within price +/- radius*ATR.  O(log n + k), no DB,
        no SQL.  Returns ``(version, [zones])`` — the version tags
        the snapshot the result came from (torn-read tests)."""
        snap = self._current
        t0 = time.perf_counter()
        try:
            if not (_finite(price) and _finite(atr) and atr > 0
                    and _finite(radius_atr) and radius_atr >= 0):
                return snap.version, []
            span = float(radius_atr) * float(atr)
            if not math.isfinite(span):
                # An overflowing radius is a match-everything
                # pass, never a query.
                return snap.version, []
            lo = float(price) - span
            hi = float(price) + span
            i = bisect.bisect_left(snap.prices, lo)
            j = bisect.bisect_right(snap.prices, hi)
            # Frozen zones (conc4c): safe to hand out directly.
            return snap.version, list(snap.zones[i:j])
        finally:
            with self._stats_lock:
                self._durations.append(
                    (time.perf_counter() - t0) * 1000.0)
                self._queries += 1

    def major_nearby(self, price: float, atr: float, *,
                     radius_atr: float = MAJOR_PRECOMPUTE_ATR):
        """Active MAJOR zones within price +/- radius*ATR — the
        precomputed MAJOR list (built once per swap, bisected per
        call).  O(log n + k), no DB."""
        snap = self._current
        t0 = time.perf_counter()
        try:
            if not (_finite(price) and _finite(atr) and atr > 0
                    and _finite(radius_atr) and radius_atr >= 0):
                return snap.version, []
            span = float(radius_atr) * float(atr)
            if not math.isfinite(span):
                # An overflowing radius is a match-everything
                # pass, never a query.
                return snap.version, []
            lo = float(price) - span
            hi = float(price) + span
            i = bisect.bisect_left(snap.major_prices, lo)
            j = bisect.bisect_right(snap.major_prices, hi)
            return snap.version, list(snap.majors[i:j])
        finally:
            with self._stats_lock:
                self._durations.append(
                    (time.perf_counter() - t0) * 1000.0)
                self._queries += 1

    def last_outcomes_summary(self, outcomes=None) -> str:
        """``D1 BROKEN 4227.5, H1 MITIGATED 4210.0`` or ``""``."""
        parts = []
        for o in (self._current.outcomes
                  if outcomes is None else outcomes):
            if getattr(o, "outcome", None) in (
                    "MITIGATED", "BROKEN", "EXPIRED",
                    "FADED", "ACTIVATED"):
                # detail = "D1 4227.5, ..." — level is the 2nd token.
                detail = o.detail if isinstance(
                    getattr(o, "detail", None), str) else ""
                lvl = detail.split(",")[0].split(" ")[-1] \
                    if detail else "?"
                key = getattr(o, "zone_key", None)
                tf = key[0] if isinstance(key, (tuple, list)) \
                    and key else "?"
                parts.append(f"{tf} {o.outcome} {lvl}")
        return ", ".join(parts)

    def stats(self) -> dict:
        """Cache stats for /status: version, counts, query p50/p95/
        p99 (ms), last refresh reason/ts, last outcomes."""
        snap = self._current
        with self._stats_lock:
            vals = sorted(self._durations)
            queries = self._queries
        return {
            "version": snap.version,
            "n_zones": len(snap.zones),
            "n_major": len(snap.majors),
            "queries": queries,
            "p50_ms": _pct(vals, 50),
            "p95_ms": _pct(vals, 95),
            "p99_ms": _pct(vals, 99),
            "last_tick_id": snap.tick_id,
            "last_refresh_reason": snap.reason,
            "last_refresh_ts": snap.refreshed_at,
            "last_outcomes": self.last_outcomes_summary(
                snap.outcomes),
        }


def fib_flip_zone_dict(frame, *, direction: int, tf: str,
                       swing_n: int = 3) -> dict | None:
    """A fib 0.5 FLIP zone as a zone dict (kind="fib_flip").

    A level that WAS resistance and is now support (or the
    reverse): the fib 0.5 level of the last swing range, where
    the frame shows the flip MEASURED — price closed on the far
    side of the level, then broke through it to the near side,
    and the last close is still on the near side (the pullback
    is happening now).  No flip in the frame -> None (the zone
    does not exist until the flip is measured, never asserted).

    The band is the 0.5 level +/- 0.5 x ATR14, the same band
    convention as the structural zones.  The dict is zone-dict
    shaped (top/bottom/tf/side/level/status/touches/atr plus
    kind + fib_frac + ote_band) so the reader, the confluence
    read and the journal take it exactly like any other zone;
    it is never persisted to zones.db (a StructuralZone row is
    mined from swings; a flip zone is derived from the fib).
    Freshness treatment is the same as other zones: active,
    with touches counted since the breakout.
    """
    from .multitf import atr14, fib_levels_from_range, swing_range

    try:
        direction_ok = not isinstance(direction, bool) \
            and isinstance(direction, (int, np.integer)) \
            and int(direction) in (1, -1) \
            and not isinstance(swing_n, bool) \
            and isinstance(swing_n, (int, np.integer)) \
            and 1 <= int(swing_n) <= 1000
    except Exception:  # noqa: BLE001 - lying int subclass
        direction_ok = False
    if not isinstance(frame, pd.DataFrame) or len(frame) < 20 \
            or not direction_ok \
            or not isinstance(tf, str) \
            or frame.columns.duplicated().any() or any(
                c not in frame.columns
                or frame[c].dtype.kind not in "fiu"
                for c in ("open", "high", "low", "close")):
        return None
    direction = int(direction)
    swing_n = int(swing_n)
    if isinstance(frame.index, pd.DatetimeIndex):
        # Chronological, duplicate-free (keep-last): a reversed
        # frame read history as the pullback happening now,
        # and re-delivered bars double-counted touches.  NaT
        # has no honest order.
        if frame.index.hasnans:
            return None
        if not frame.index.is_monotonic_increasing:
            frame = frame.sort_index(kind="stable")
        if not frame.index.is_unique:
            frame = frame[~frame.index.duplicated(keep="last")]
        if len(frame) < 20:
            return None
    rng = swing_range(frame, swing_n)
    if rng is None:
        return None
    hi, lo = rng
    levels = dict(fib_levels_from_range(hi, lo))
    flip_level = levels.get(0.5)
    if flip_level is None:
        return None
    atr = atr14(frame)
    if atr is None or not _finite(atr) or atr <= 0 \
            or not _finite(flip_level):
        return None
    _o, _h, _l, closes = (frame[c].to_numpy(dtype=float)
                          for c in ("open", "high", "low", "close"))
    _valid = (np.isfinite(_o) & np.isfinite(_h) & np.isfinite(_l)
              & np.isfinite(closes) & (_o > 0) & (_h > 0)
              & (_l > 0) & (closes > 0)
              & (_h >= np.maximum(_o, closes))
              & (_l <= np.minimum(_o, closes)))
    # The flip, in order: a close on the far side, then a close
    # through to the near side.  For a LONG flip the level was
    # resistance (closes below it) and is now support (closes
    # above it); for a SHORT flip the mirror.
    broke_idx = None
    seen_far = False
    for i, close in enumerate(closes):
        if not _valid[i]:
            continue
        if direction > 0:
            if close < flip_level:
                seen_far = True
            elif close > flip_level and seen_far:
                broke_idx = i
                break
        else:
            if close > flip_level:
                seen_far = True
            elif close < flip_level and seen_far:
                broke_idx = i
                break
    if broke_idx is None:
        return None
    # The last close must still be on the near side — the
    # pullback is happening now; a close back through means
    # the flip already failed.
    if not _valid[-1]:
        return None
    last_close = float(closes[-1])
    if direction > 0 and last_close < flip_level:
        return None
    if direction < 0 and last_close > flip_level:
        return None
    # Touches since the breakout: bars that dipped into the
    # band around the level (a test of it).
    band_top = flip_level + 0.5 * atr
    band_bottom = flip_level - 0.5 * atr
    if not _valid_geometry(flip_level, band_top, band_bottom):
        return None
    touches = 0
    for j in range(broke_idx, len(frame)):
        if not _valid[j]:
            continue
        low_j = float(_l[j])
        high_j = float(_h[j])
        if low_j <= band_top and high_j >= band_bottom:
            touches += 1
    ote = [levels.get(0.618), levels.get(0.786)]
    side = "support" if direction > 0 else "resistance"
    return {
        "kind": "fib_flip",
        "tf": tf,
        "side": side,
        "level": float(flip_level),
        "top": float(band_top),
        "bottom": float(band_bottom),
        "proximal": float(band_top if direction > 0 else band_bottom),
        "distal": float(band_bottom if direction > 0 else band_top),
        "status": "active",
        "touches": int(touches),
        "atr": float(atr),
        "fib_frac": 0.5,
        "ote_band": [float(v) for v in ote if v is not None],
        "swing_high": float(hi),
        "swing_low": float(lo),
    }
