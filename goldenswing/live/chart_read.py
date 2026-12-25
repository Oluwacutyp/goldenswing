"""Per-timeframe chart read — one read object per TF (Paul reader, slice 2).

Each timeframe gets its own chart read, analyzed on its own chart:
bias from swing structure, phase, swings + HL/LH trendline points,
fib retracement levels (0 through the 1.2 extension) from the last
swing range, zones on that TF, POC / value area, and the reaction at
the candidate's level — all measured with the repo's own tools
(``live.multitf``, ``live.displacement``, ``live.volume_profile``),
never rebuilt beside them.

A TF with insufficient bars, or a missing frame, yields ``None``
(absent) — never a fabricated read.  The verdict already applies
the same rule to a missing bias; the reader extends it to every
per-TF read.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..charts.safe_json import exact_number, redact_secret_text
from ..finite import sanitize_finite
from .displacement import measure_reaction
from .multitf import (
    OTE_BAND,
    atr14,
    evaluate_bias_detail,
    fib_levels_from_range,
    find_swings,
    swing_range,
    zones_by_side,
)
from .volume_profile import volume_profile

#: Timeframes the reader analyzes, slowest -> fastest.  M1 is
#: read and votes like every other clock (the surface shows it);
#: urgency/velocity context is measured elsewhere.
READER_TFS: tuple[str, ...] = (
    "D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3", "M1")

#: POC profile span: ~10 trading days on every clock.  A fixed
#: 200-bar window profiled ~10 months on D1 (a stale level the
#: confluence POC piece could never meet) and 200 minutes on M1
#: (POC trivially at price, the piece firing on noise).  Bounded
#: [20, 3000] bars for profile cost on the fastest clocks.
_TF_MINUTES = {"D1": 1440, "H4": 240, "H2": 120, "H1": 60,
               "M30": 30, "M15": 15, "M5": 5, "M3": 3, "M1": 1}


def poc_window_bars(tf: str) -> int:
    """Bars spanning ~10 trading days on ``tf`` (bounded).
    A junk timeframe is a named refusal, never a guessed H1
    window profiling the wrong span as if it were measured."""
    if not isinstance(tf, str) or tf not in _TF_MINUTES:
        raise ValueError(f"unknown reader timeframe {tf!r}")
    minutes = _TF_MINUTES[tf]
    return max(20, min(3000, int(10 * 1440 / minutes)))

#: Minimum closed bars for a chart read: swings need two confirmed
#: pairs per side (swing_n=3) and the reaction needs 2 bars.
MIN_BARS = 20

#: The flip fraction: a level that was resistance-turned-support
#: (or the reverse) at the fib 0.5 / OTE confluence.
FLIP_FRACTION = 0.5


#: Magnitude bounds: a finite-but-absurd print is corrupt, not
#: a measurement (fib/POC arithmetic on 1e308 / 1e-300 prices
#: fabricates levels from overflow/underflow).
MAX_PRICE = 1e7
MIN_PRICE = 1e-9
MAX_VOLUME = 1e15
_MAX_BARS = 1_000_000


def _seq(value, cap):
    if isinstance(value, list):
        return list.__getitem__(value, slice(None, cap))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None, cap)))
    return []


def _get(mapping, key, default=None):
    return dict.get(mapping, key, default) \
        if isinstance(mapping, dict) else default


def _plain(value):
    return str.__str__(value) if isinstance(value, str) else None


def _price(value) -> float | None:
    v = exact_number(value)
    return v if v is not None and MIN_PRICE <= v <= MAX_PRICE \
        else None


def _direction(value) -> int:
    if isinstance(value, bool):
        return 0
    v = exact_number(value)
    return int(v) if v in (1.0, -1.0) else 0


def _exact_count(value, lo: int, hi: int) -> int | None:
    if isinstance(value, bool):
        return None
    v = exact_number(value)
    if v is None or v != int(v):
        return None
    return int(v) if lo <= int(v) <= hi else None


def _snapshot_frame(frame):
    """A plain, writable, frozen copy of the bars, or None.

    Validation and measurement must see ONE frame: a subclass
    whose ``__getitem__``/``columns``/``__len__`` lies or flips
    after validation, a caller mutating bars mid-read, and
    pandas Copy-on-Write read-only backing arrays (owner live
    2026-12-17: "assignment destination is read-only") all break
    that if downstream tools re-read the caller's frame.  So the
    bars are extracted ONCE into copied float arrays, validated
    as extracted, and rebuilt as a plain DataFrame — downstream
    measures exactly what was validated, the caller is never
    mutated, and no read-only array reaches an assignment.

    Closed bars the reader may measure: a real DataFrame, OHLC
    present once each as real numeric dtypes (string/bool/
    complex/object/float16 columns are corrupt, not prices
    float() coerces into existence), finite in-magnitude,
    geometrically possible on EVERY bar, volume (when present)
    finite non-negative.  A datetime clock must be ordered,
    unique, NaT-free and in [2000, 2100] — reversed/duplicated/
    ancient clocks measure structure backwards or twice.  A
    naive or range index still reads (structure is order-based)
    but carries NO clock: ``last_bar_time`` stays absent rather
    than fabricating UTC/1970.  One corrupt bar poisons
    swings/fib/POC alike — the read is absent, never a bias
    measured through corruption."""
    try:
        if not isinstance(frame, pd.DataFrame):
            return None
        n = len(frame)
        if not n or n > _MAX_BARS:
            return None
        labels = list(frame.columns[:256])
        if len(labels) > 64 or len(frame.dtypes) != len(labels):
            # A columns property lying about the stored width
            # (hidden duplicate close) is a forged frame:
            # dtypes is built from the stored blocks and its
            # length cannot agree with the lie.
            return None
        exact = [c for c in labels if type(c) is str]
        if len(exact) != len(set(exact)):
            return None  # a duplicated column is two prices
        cols = ("open", "high", "low", "close")
        if any(c not in exact for c in cols):
            return None
        data = {}
        for c in exact:
            required = c in cols or c == "volume"
            try:
                series = frame[c]
                if not isinstance(series, pd.Series):
                    if required:
                        return None
                    continue
                dtype = series.dtype
                if dtype.kind not in "fiu" \
                        or (dtype.kind == "f"
                            and dtype.itemsize < 4):
                    if required:
                        return None
                    continue
                arr = np.array(series.to_numpy(dtype=float),
                               dtype=float, copy=True)
            except Exception:  # noqa: BLE001 — unmeasurable
                if required:
                    return None
                continue
            if arr.shape != (n,):
                if required:
                    return None
                continue
            if not required and not bool(np.isfinite(arr).all()):
                continue  # junk extra column: dropped, not read
            data[c] = arr
        idx = frame.index
        if isinstance(idx, pd.DatetimeIndex):
            stamps = np.array(idx.asi8, dtype=np.int64, copy=True)
            if len(stamps) != n \
                    or bool((stamps == np.iinfo(np.int64).min).any()) \
                    or (n > 1 and not bool((np.diff(stamps) > 0).all())):
                return None
            plain_idx = pd.DatetimeIndex(stamps, tz=idx.tz)
            if plain_idx.year.min() < 2000 \
                    or plain_idx.year.max() > 2100:
                return None
            if idx.tz is not None:
                # Evil tz (chart13b): utcoffset must be
                # stable across calls and a real zone's.
                _wall = plain_idx[0].replace(tzinfo=None)
                _offsets = [idx.tz.utcoffset(_wall),
                            idx.tz.utcoffset(_wall)]
                if _offsets[0] is None \
                        or _offsets[0] != _offsets[1] \
                        or abs(_offsets[0].total_seconds()) \
                        > 14 * 3600:
                    return None
        elif idx.dtype.kind in "fiu":
            stamps = np.array(idx.to_numpy(dtype=float),
                              dtype=float, copy=True)
            if len(stamps) != n \
                    or not bool(np.isfinite(stamps).all()) \
                    or (n > 1 and not bool((np.diff(stamps) > 0).all())):
                return None
            plain_idx = pd.Index(stamps)
        else:
            return None  # string/object/bool clock: fabricated order
    except Exception:  # noqa: BLE001 — a forged frame object
        # (raising __len__/columns/index) is absent, never a crash
        return None
    o, h, lo, c = (data["open"], data["high"], data["low"],
                   data["close"])
    if not all(bool(np.isfinite(a).all())
               and bool((a >= MIN_PRICE).all())
               and bool((a <= MAX_PRICE).all())
               for a in (o, h, lo, c)):
        return None
    if "volume" in data:
        v = data["volume"]
        if not bool(np.isfinite(v).all()) \
                or bool((v < 0).any()) \
                or bool((v > MAX_VOLUME).any()):
            return None
    if not bool((h >= lo).all()
                and (h >= o).all() and (h >= c).all()
                and (lo <= o).all() and (lo <= c).all()
                and (h <= lo * 100).all()):
        return None
    return pd.DataFrame(data, index=plain_idx)


def _frame_ok(frame) -> bool:
    return _snapshot_frame(frame) is not None


def _clean_pairs(value, cap: int = 200) -> list:
    """[(bar_index, price)] sanitized: exact indices, real
    prices, sorted by index, duplicates collapsed, capped."""
    if not isinstance(value, (list, tuple)):
        return []
    by_index = {}
    poisoned = set()
    for item in _seq(value, 100000)[-10000:]:
        item = _seq(item, 2)
        if len(item) != 2:
            continue
        i = _exact_count(item[0], 0, 10**7)
        price = _price(item[1])
        if i is None or price is None or i in poisoned:
            continue
        if i in by_index and by_index[i] != price:
            # Conflicting duplicates at one index: neither
            # read is the swing (chart8c; last-wins drew the
            # forged twin).
            poisoned.add(i)
            del by_index[i]
            continue
        by_index[i] = price
    return [(i, by_index[i]) for i in sorted(by_index)][-cap:]


def _clean_trendline(value):
    # Order is semantic (earlier swing -> later swing): a
    # reversed trendline is junk, never sorted into validity.
    value = _seq(value, 2)
    if len(value) != 2:
        return None
    pairs = []
    for item in value:
        item = _seq(item, 2)
        if len(item) != 2:
            return None
        i = _exact_count(item[0], 0, 10**7)
        price = _price(item[1])
        if i is None or price is None:
            return None
        pairs.append((i, price))
    if pairs[0][0] >= pairs[1][0]:
        return None
    return (pairs[0], pairs[1])


def _clean_fib(value) -> list:
    if not isinstance(value, (list, tuple)):
        return []
    by_frac = {}
    poisoned = set()
    for item in _seq(value, 256):
        item = _seq(item, 2)
        if len(item) != 2:
            continue
        frac = exact_number(item[0])
        price = _price(item[1])
        if frac is None or not 0.0 <= frac <= 1.2 \
                or price is None or frac in poisoned:
            continue
        if frac in by_frac and by_frac[frac] != price:
            # Conflicting duplicate frac rows (reader14c):
            # neither twin is the level.
            poisoned.add(frac)
            del by_frac[frac]
            continue
        by_frac[frac] = price
    return [(f, by_frac[f]) for f in sorted(by_frac)][:32]


def _clean_price_pair(value):
    value = _seq(value, 2)
    if len(value) != 2:
        return None
    a, b = _price(value[0]), _price(value[1])
    return (a, b) if a is not None and b is not None else None


def _clean_zones(value) -> list:
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for z in _seq(value, 64):
        if not isinstance(z, dict) \
                or _get(z, "kind") not in ("support", "resistance"):
            continue
        # Duplicate-key twin (chart13b): an evil-hash second
        # "kind"/"level" hides from dict.get while claiming
        # the opposite zone; two reads of one field is no
        # zone at all.
        _names = [str.__str__(k) for k, _v in dict.items(z)
                  if isinstance(k, str)]
        if len(_names) != len(set(_names)):
            continue
        level = _price(_get(z, "level"))
        top, bottom = _price(_get(z, "top")), _price(_get(z, "bottom"))
        index = _exact_count(_get(z, "index"), 0, 10**7)
        if level is None or top is None or bottom is None \
                or index is None or not bottom <= level <= top \
                or top > bottom * 1.25:
            continue
        out.append({"kind": _plain(_get(z, "kind")), "level": level, "top": top,
                    "bottom": bottom, "index": index})
    # One level claimed as both support and resistance (or
    # with two geometries) is no zone at all (chart8c).
    _by_level = {}
    for z in out:
        _by_level.setdefault(z["level"], []).append(z)
    out = [z for z in out if len({
        (x["kind"], x["top"], x["bottom"])
        for x in _by_level[z["level"]]}) == 1]
    # Identical duplicates collapse to one zone.
    _seen = set()
    deduped = []
    for z in out:
        _key = (z["kind"], z["level"], z["top"], z["bottom"],
                z["index"])
        if _key not in _seen:
            _seen.add(_key)
            deduped.append(z)
    return deduped[:10]



# Respelled secret/claim scrub (chart8c): leet (t0ken=, T4KE),
# homoglyph/fullwidth, zero-width-threaded, percent-encoded and
# hex/base64 claim words rode free-text labels into page JSON
# while the exact spellings were redacted.  Fold every token
# before judging it; honest identifiers (live_scalp, hot_scalp)
# compact to a longer word and stay.
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x",
    "\u0561": "a", "\u0562": "b", "\u0563": "g",
    "\u0564": "d", "\u0565": "e", "\u0566": "z",
    "\u056b": "i", "\u056c": "l", "\u056f": "k",
    "\u0570": "h", "\u0574": "m", "\u0575": "y",
    "\u0576": "n", "\u0578": "n", "\u057a": "p",
    "\u057c": "r", "\u057e": "v", "\u057f": "t",
    "\u0580": "r", "\u0581": "c", "\u0582": "u",
    "\u0583": "p", "\u0585": "o", "\u0586": "f",
    "\u057d": "u", "\u056e": "c", "\u0573": "j",
    "\u057b": "j", "\u0584": "q",
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a",
    "\u13b3": "w", "\u13bb": "h", "\u13cc": "s",
    "\u13cd": "s", "\u13d2": "r", "\u13d6": "t",
    "\u13de": "l",
    "\u1401": "e", "\u1405": "a", "\u140c": "l",
    "\u1410": "o", "\u141f": "t", "\u1426": "b",
    "\u1429": "p", "\u1438": "k", "\u144e": "n",
    "\u1455": "c", "\u146d": "d", "\u1483": "s",
    "\u1490": "y", "\u14aa": "m", "\u14c7": "n",
    "\u14d0": "o", "\u1505": "w", "\u1515": "w",
    "\u1526": "x", "\u1546": "z",
    "\u0251": "a", "\u0252": "a", "\u0254": "o",
    "\u0259": "e", "\u025b": "e", "\u0261": "g",
    "\u0269": "i", "\u0275": "o", "\u0280": "r",
    "\u0282": "s", "\u0283": "s", "\u0288": "t",
    "\u028a": "u", "\u028c": "v", "\u0299": "b",
    "\u029c": "h", "\u029f": "l", "\u01a5": "p",
    "\u2c80": "a", "\u2c81": "a", "\u2c82": "b",
    "\u2c83": "b", "\u2c88": "e", "\u2c89": "e",
    "\u2c8e": "h", "\u2c8f": "h", "\u2c92": "i",
    "\u2c93": "i", "\u2c94": "k", "\u2c95": "k",
    "\u2c98": "m", "\u2c99": "m", "\u2c9a": "n",
    "\u2c9b": "n", "\u2c9e": "o", "\u2c9f": "o",
    "\u2ca0": "p", "\u2ca1": "p", "\u2ca2": "p",
    "\u2ca3": "p", "\u2ca4": "c", "\u2ca5": "c",
    "\u2ca6": "t", "\u2ca7": "t", "\u2ca8": "y",
    "\u2ca9": "y", "\u2cac": "x", "\u2cad": "x",
    "\u2cb0": "w", "\u2cb1": "w",
    "\u00f8": "o", "\u00e6": "ae", "\u0153": "oe",
    "\u00f0": "d", "\u00fe": "p", "\u0142": "l",
    "\u0111": "d", "\u0127": "h", "\u0167": "t",
    "\u0192": "f", "\u017f": "s"})
_SMALLCAPS10 = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u0493": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\u01eb": "q", "\u0280": "r", "\ua731": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z"})
_CLAIM_WORDS = frozenset({
    "take", "live", "executed", "guaranteed", "golden",
    # synonym/plural/compound/reversed dress (chart10a)
    "signals", "buys", "sells", "takes", "passes", "takenow",
    "enternow", "executenow", "exitnow", "golong", "goshort",
    "takeprofit", "livefeed", "ekat", "evil", "langis",
    "execute", "enter",
    "opentrade", "closetrade", "strongbuy", "strongsell",
    "marketbuy", "marketsell", "tradenow", "openlong",
    "openshort", "enterlong", "entershort", "placeorder",
    "instantbuy", "instantsell", "buysignal", "sellsignal",
    "winner", "allclear", "freshdata", "guaranteedwin",
    "profitlocked"})
_SECRET_WORDS = frozenset({
    "token", "password", "passwd", "pwd", "secret", "bearer",
    "apikey", "privatekey", "auth", "credential", "credentials",
    "cookie", "cookies", "authorization", "pin", "otp", "totp",
    "mnemonic", "passphrase", "seedphrase",
    # compound/session/plural secret dress (chart10a)
    "tokens", "passwords", "passwordis", "secrets", "apikeys",
    "sessionid", "jwt", "privatekeys", "refreshtoken",
    "refreshtokens", "accesstoken", "csrf", "xsrf",
    "passcode", "passcodes", "pincode", "recoverycode",
    "recoverycodes", "backupcode", "backupcodes", "authcode",
    "verificationcode", "secretkey", "signingkey", "masterkey",
    "encryptionkey", "accesskey", "accesskeys", "onetimecode",
    "privateseed", "walletseed"})
_REVOKED11 = frozenset({
    "revoked", "revocation", "expired", "expiry", "withdrawn",
    "retracted", "void", "voided", "superseded", "cancelled",
    "canceled", "invalidated", "stale", "unproven"})
_CLAIM_PAIRS11 = frozenset({
    ("open", "trade"), ("open", "long"), ("open", "short"),
    ("close", "trade"), ("close", "position"),
    ("place", "order"), ("place", "trade"),
    ("strong", "buy"), ("strong", "sell"),
    ("market", "buy"), ("market", "sell"),
    ("trade", "now"), ("enter", "long"), ("enter", "short"),
    ("buy", "signal"), ("sell", "signal"),
    ("instant", "buy"), ("instant", "sell"),
    ("go", "buy"), ("go", "sell"),
    ("long", "position"), ("short", "position"),
    ("immediate", "buy"), ("immediate", "sell"),
    ("action", "buy"), ("action", "sell"),
    ("verdict", "buy"), ("verdict", "sell"),
    ("decision", "buy"), ("decision", "sell"),
    ("recommendation", "buy"), ("recommendation", "sell"),
    ("fresh", "live"), ("fresh", "data"), ("all", "clear"),
    ("guaranteed", "win"), ("guaranteed", "profit"),
    ("profit", "locked"), ("win", "guaranteed"),
    ("fresh", "win"), ("fresh", "winner")})
_SECRET_PAIRS11 = frozenset({
    ("pin", "code"), ("seed", "phrase"), ("pass", "phrase"),
    ("recovery", "code"), ("recovery", "codes"),
    ("backup", "code"), ("backup", "codes"),
    ("secret", "key"), ("signing", "key"), ("master", "key"),
    ("encryption", "key"), ("access", "key"),
    ("verification", "code"), ("auth", "code"),
    ("otp", "code"), ("totp", "code"),
    ("mnemonic", "phrase"), ("private", "seed"),
    ("wallet", "seed"), ("onetime", "code"),
    ("one", "time"), ("2fa", "code"),
    ("recovery", "phrase"), ("backup", "phrase"),
    ("card", "number"), ("sort", "code"),
    ("routing", "number"), ("account", "number"),
    ("security", "answer"), ("security", "question"),
    ("maiden", "name"), ("mother", "maiden"),
    ("ssh", "key"), ("private", "key"),
    ("client", "secret"), ("webhook", "secret")})
_LEET = {"0": "o", "3": "e", "4": "a", "5": "s", "7": "t",
         "@": "a", "$": "s"}


_SMALLCAPS_SNAP = tuple(_SMALLCAPS10.items())
_HOMO_SNAP = tuple(_HOMOGLYPHS.items())
_LEET_SNAP = tuple(_LEET.items())


def _fold_variants(tok: str, _small=_SMALLCAPS_SNAP,
                   _homo=_HOMO_SNAP,
                   _leet=_LEET_SNAP) -> set:
    import unicodedata as _ud
    base = _ud.normalize("NFKC", tok).translate(
        dict(_small)).casefold().translate(dict(_homo))
    base = "".join(c for c in _ud.normalize("NFKD", base)
                   if not _ud.combining(c))
    compact = re.sub(r"[^a-z0-9@$]", "", base)
    out = set()
    for one in ("i", "l"):
        out.add(compact.translate(str.maketrans(
            {**dict(_leet), "1": one})))
    return out


def _encoded_claim(tok: str,
                   _vocab=_CLAIM_WORDS | _SECRET_WORDS) -> bool:
    """Hex/base64 token decoding (layer by layer, chart11a
    triple-encoded dress) to a claim/secret word."""
    import base64 as _b64
    import codecs as _codecs
    _plain_tok = tok.strip(",;()[]{}<>\"'")
    if re.fullmatch(r"[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){2,}",
                    _plain_tok):
        _plain_tok = _plain_tok.replace(":", "")
    for _variant in (_codecs.encode(_plain_tok, "rot_13"),
                     "".join(chr(219 - ord(c))
                             if "a" <= c <= "z" else c
                             for c in _plain_tok.casefold())):
        # Split assignments (reader14c): rot13 "gbxra=<value>"
        # decodes to "token=<value>" — the label is a part,
        # never the whole compacted token.
        _parts = [p for p in re.split(
            r"[^A-Za-z0-9]+", _variant) if p]
        if _fold_variants(_variant) & _vocab or any(
                _fold_variants(part) & _vocab
                for part in _parts):
            return True
    frontier = [_plain_tok]
    seen = set()
    for _ in range(5):
        nxt_frontier = []
        for core in frontier:
            if not core or core in seen or len(core) > 4096:
                continue
            seen.add(core)
            decoded = []
            if len(core) >= 8 and len(core) % 2 == 0 \
                    and re.fullmatch(r"[0-9a-fA-F]+", core):
                try:
                    decoded.append(bytes.fromhex(core).decode(
                        "ascii", "ignore"))
                except ValueError:
                    decoded.append("")
            if len(core) >= 8 and re.fullmatch(
                    r"[A-Z2-7]+={0,6}", core):
                try:
                    decoded.append(_b64.b32decode(
                        core + "=" * (-len(core) % 8)).decode(
                        "ascii", "ignore"))
                except Exception:  # noqa: BLE001
                    decoded.append("")
            if len(core) >= 6 and re.fullmatch(
                    r"[A-Za-z0-9+/]+={0,2}", core):
                try:
                    decoded.append(_b64.b64decode(
                        core + "=" * (-len(core) % 4),
                        validate=False).decode(
                        "ascii", "ignore"))
                except Exception:  # noqa: BLE001
                    decoded.append("")
            for text in decoded:
                folds = set()
                for part in re.split(r"[^A-Za-z0-9]+", text):
                    if part:
                        folds |= _fold_variants(part)
                if folds & _vocab or folds & {
                        "pin", "seed", "recovery"}:
                    return True
                nxt_frontier.append(text.strip())
                nxt_frontier.extend(
                    t for t in re.split(r"[^A-Za-z0-9+/=]+", text)
                    if len(t) >= 8)
        frontier = nxt_frontier
        if not frontier:
            break
    return False

def _scrub_claims(clean: str, _claim=_CLAIM_WORDS,
                  _secret=_SECRET_WORDS,
                  _revoked=_REVOKED11,
                  _cpairs=_CLAIM_PAIRS11,
                  _spairs=_SECRET_PAIRS11) -> str:
    import unicodedata as _ud
    from urllib.parse import unquote as _unquote
    clean = _ud.normalize("NFKC", clean).translate(_HOMOGLYPHS)
    clean = "".join(c for c in clean
                    if _ud.category(c) != "Cf")
    # Angle brackets are markup, not label text: a script tag
    # in a label is injection at every HTML seam downstream.
    clean = clean.replace("<", "").replace(">", "")
    toks = clean.split(" ")
    _measured_dead = bool(
        {f for t in toks for f in _fold_variants(t)} & _revoked)
    out = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        if not tok:
            i += 1
            continue
        # Morse / spaced-hex claim or secret (chart13b):
        # "- .- -.- ." and "74 61 6b 65" are TAKE spelled
        # in an alphabet the token scan never read.
        _morse = {".-": "a", "-...": "b", "-.-.": "c",
                  "-..": "d", ".": "e", "..-.": "f",
                  "--.": "g", "....": "h", "..": "i",
                  ".---": "j", "-.-": "k", ".-..": "l",
                  "--": "m", "-.": "n", "---": "o",
                  ".--.": "p", "--.-": "q", ".-.": "r",
                  "...": "s", "-": "t", "..-": "u",
                  "...-": "v", ".--": "w", "-..-": "x",
                  "-.--": "y", "--..": "z"}
        if tok in _morse:
            j = i
            letters = []
            while j < len(toks) and toks[j] in _morse:
                letters.append(_morse[toks[j]])
                j += 1
            word = "".join(letters)
            if word in _claim or word in _secret or word in {
                    "refused", "halted", "dead"}:
                if word in _secret:
                    out.append("[redacted]")
                i = j if word in _claim else len(toks)
                continue
        if re.fullmatch(r"[0-9a-fA-F]{2}", tok):
            j = i
            raw = []
            while j < len(toks) and re.fullmatch(
                    r"[0-9a-fA-F]{2}", toks[j]):
                raw.append(toks[j])
                j += 1
            if len(raw) >= 3:
                try:
                    word = bytes.fromhex(
                        "".join(raw)).decode(
                        "ascii", "ignore").casefold()
                except ValueError:
                    word = ""
                if word in _claim or word in _secret or word in {
                        "refused", "halted", "dead"}:
                    if word in _secret:
                        out.append("[redacted]")
                    i = j if word in _claim else len(toks)
                    continue
        # Split-letter claim: "t a k e" / "l i v e".
        if len(tok) == 1 and tok.isalpha():
            j = i
            letters = []
            while j < len(toks) and len(toks[j]) == 1 \
                    and toks[j].isalpha():
                letters.append(toks[j].casefold())
                j += 1
            if "".join(letters) in _claim:
                i = j
                continue
        core = tok
        for _ in range(6):  # entity/escape/percent dress (11a)
            import html as _html
            _dec = _html.unescape(_unquote(core))
            _dec = re.sub(r"\\u([0-9a-fA-F]{4})",
                          lambda m: chr(int(m.group(1), 16)),
                          _dec)
            _dec = re.sub(r"\\x([0-9a-fA-F]{2})",
                          lambda m: chr(int(m.group(1), 16)),
                          _dec)
            if _dec == core:
                break
            core = _dec
        core = core.strip(",;()[]{}<>\"'")
        folds = _fold_variants(core)
        if folds == {"measured"} and _measured_dead:
            i += 1
            continue
        if i + 1 < len(toks) and toks[i + 1]:
            _nh = _fold_variants(re.split(
                r"[:=]", toks[i + 1], maxsplit=1)[0])
            _pairs = {(a, b) for a in folds for b in _nh}
            if _pairs & _cpairs:
                i += 2
                if i < len(toks) and _fold_variants(
                        toks[i]) == {"now"}:
                    i += 1
                continue
            if _pairs & _spairs:
                # The whole tail is the secret (chart13b:
                # "recovery phrase alpha bravo <tail>"
                # redacted only alpha).  The label stands,
                # nothing after it does.
                _head = 3 if ("one", "time") in _pairs \
                    and i + 2 < len(toks) and _fold_variants(
                        toks[i + 2]) == {"code"} else 2
                out.extend(
                    re.split(r"[:=]", t, maxsplit=1)[0]
                    for t in toks[i:i + _head])
                if i + _head < len(toks):
                    out.append("[redacted]")
                i = len(toks)
                continue
            if folds & {"seed", "recovery"} and (
                    len(toks[i + 1]) >= 8 and any(
                        c.isdigit() for c in toks[i + 1])
                    or _nh & {"is", "are", "was"}):
                out.append(tok)
                out.append("[redacted]")
                i = len(toks)
                continue
        # Mirror/chat/owner id (chart13b): the bare mirror
        # number and labelled ids are identity disclosure.
        if core == "8858363750" or (
                folds & {"mirror", "chat", "owner", "session"}
                and i + 1 < len(toks) and (
                    _fold_variants(toks[i + 1]) & {
                        "id", "number", "no"}
                    or toks[i + 1].strip(
                        ",;()[]{}<>\"'").isdigit())):
            out.append(tok if folds & {
                "mirror", "chat", "owner", "session"}
                else "[redacted]")
            if folds & {"mirror", "chat", "owner", "session"}:
                out.append("[redacted]")
            i = len(toks)
            continue
        if _encoded_claim(core, _vocab=_SECRET_WORDS):
            out.append("[redacted]")
            i = len(toks)
            continue
        if folds & _claim or _encoded_claim(core):
            i += 1
            continue
        # Provider-token shapes are credentials with no key
        # word beside them (chart9c): ghp_/sk-/xoxb-/telegram
        # bot/AKIA values rode labels verbatim.
        if re.match(r"(?i)(?:gh[pousr]_|github_pat_|"
                    r"sk-(?:ant-)?|xox[baprs]-)"
                    r"[A-Za-z0-9_-]{4,}$", core) or re.match(
                    r"[0-9]{6,}:[A-Za-z0-9_-]{15,}$", core) \
                or re.match(r"AKIA[0-9A-Z]{12,}$", core):
            out.append("[redacted]")
            i += 1
            continue
        # Score dressing in free text (chart9c): "Score 9999"
        # printed an unearned score beside the chart; a real
        # score is 0-100 and stays.
        if folds == {"score"} and i + 1 < len(toks):
            _nxt = toks[i + 1].strip(",;()[]{}<>\"'")
            try:
                _sv = float(_nxt)
            except ValueError:
                _sv = None
            if _sv is not None and not 0 <= _sv <= 100:
                out.append(tok.rstrip(":="))
                i += 2
                continue
        # Claim phrases / auth scheme / split api key (10a):
        # "enter now", "go long", "Basic <credential>",
        # "api key is <v>" -- honest "basic structure" and
        # "buying pressure" carry no such value/phrase.
        if i + 1 < len(toks) and toks[i + 1]:
            _nf = _fold_variants(toks[i + 1])
            if (_nf == {"now"} and folds & {
                    "enter", "execute", "go", "long", "short",
                    "buying", "selling", "buy", "sell", "take"}) \
                    or (folds == {"go"}
                        and _nf & {"long", "short"}) \
                    or (folds == {"take"} and _nf == {"profit"}) \
                    or (folds == {"live"} and _nf == {"feed"}):
                i += 2
                continue
            if folds & {"basic", "digest", "negotiate"}:
                _v = toks[i + 1].strip(",;()[]{}<>\"'")
                if len(_v) >= 8 and (
                        any(c.isdigit() for c in _v)
                        or len(_v) >= 16):
                    out.append(tok)
                    out.append("[redacted]")
                    i += 2
                    continue
            if folds == {"api"} and _nf == {"key"}:
                out.append("[redacted]")
                i = len(toks)
                continue
        # Adjacent halves: "ta ke", "pass word" (+ its value).
        if i + 1 < len(toks) and toks[i + 1]:
            _nkey = re.split(r"[:=]", toks[i + 1],
                             maxsplit=1)[0]
            pair = {a + b for a in folds
                    for b in _fold_variants(_nkey)}
            if pair & _claim:
                i += 2
                continue
            if pair & _secret:
                out.append("[redacted]")
                i = len(toks)
                continue
        if "=" in core or ":" in core:
            key = re.split(r"[:=]", core, maxsplit=1)[0]
            key_folds = _fold_variants(key)
            parts = {p for part in re.split(r"[_-]", key)
                     for p in _fold_variants(part)}
            if key_folds == {"score"}:
                _val = re.split(r"[:=]", core, maxsplit=1)[1]
                try:
                    _sv = float(_val.strip(",;()[]{}<>\"'"))
                except ValueError:
                    _sv = None
                if _sv is not None and not 0 <= _sv <= 100:
                    out.append("score")
                    i += 1
                    continue
            if (key_folds | parts) & _secret or key_folds & {
                    "pin", "seed", "recovery", "2fa"} \
                    or parts & {"pin", "seed", "recovery"}:
                out.append("[redacted]")
                i += 1
                # "Authorization: Basic <v>" / "Cookie: sid=<v>"
                # / "secret: <v>": an empty value after the
                # separator means the credential is the NEXT
                # token(s) — scheme/cookie-pair/is forms carry
                # it one token further (chart9c).
                _val = re.split(r"[:=]", core, maxsplit=1)[1]
                if not _val.strip(",;()[]{}<>\"'") \
                        and i < len(toks) and toks[i]:
                    _nf = _fold_variants(toks[i])
                    i += 1
                    if (_nf & {"basic", "bearer", "digest",
                               "negotiate", "is", "was"}
                            or "=" in toks[i - 1]) \
                            and i < len(toks) and toks[i]:
                        i += 1
                continue
        if folds & _secret:
            # "token <value>" / respelled bearer: the value
            # and everything after it is disclosure
            # (chart13b tail), whatever spelling the key
            # wore.  Honest followers are analysis: a pin
            # bar and a token count stand.
            if i + 1 < len(toks) and (
                    (folds == {"pin"} and _fold_variants(
                        toks[i + 1]) == {"bar"})
                    or (folds == {"token"} and _fold_variants(
                        toks[i + 1]) == {"count"})):
                out.append(tok)
                i += 1
                continue
            out.append(tok if tok.casefold() in folds
                       else "[redacted]")
            if i + 1 < len(toks) and toks[i + 1]:
                out.append("[redacted]")
                i = len(toks)
            else:
                i += 1
            continue
        # Glued bearer/secret prefix ("Bearer<value>" after a
        # zero-width joiner is stripped above).
        if any(f.startswith("bearer") and len(f) > 6
               for f in folds) or any(
                f.startswith(("token", "password", "secret"))
                and len(f) > len(w) + 3
                and any(c.isdigit() for c in f)
                for f in folds
                for w in ("token", "password", "secret")
                if f.startswith(w)):
            out.append("[redacted]")
            i += 1
            continue
        out.append(tok)
        i += 1
    return " ".join(out)


_DISSENT_PHRASES13 = (
    ("order", "was", "not", "filled"),
    ("broker", "rejected", "it"),
    ("setup", "is", "dead"),
    ("do", "not", "resolve"),
    ("divergence", "still", "open"),
    ("needs", "human", "review"),
    ("halted", "for", "drawdown"),
    ("do", "not", "trade"),
    ("not", "qualified"), ("not", "eligible"))
_DISSENT_WORDS13 = frozenset({
    "refused", "halted", "vetoed", "ineligible",
    "unqualified"})


def _decoded_texts(text: str) -> list:
    """Whole-text encoded readings (chart13b): rot13,
    atbash, morse, spaced hex, base32/base64/hex."""
    import base64 as _b64
    import codecs as _codecs
    out = [_codecs.encode(text, "rot_13"),
           "".join(chr(219 - ord(c)) if "a" <= c <= "z"
                   else c for c in text.casefold())]
    _morse = {".-": "a", "-...": "b", "-.-.": "c",
              "-..": "d", ".": "e", "..-.": "f", "--.": "g",
              "....": "h", "..": "i", ".---": "j", "-.-": "k",
              ".-..": "l", "--": "m", "-.": "n", "---": "o",
              ".--.": "p", "--.-": "q", ".-.": "r",
              "...": "s", "-": "t", "..-": "u", "...-": "v",
              ".--": "w", "-..-": "x", "-.--": "y",
              "--..": "z"}
    toks = text.split()
    if toks and all(t in _morse for t in toks):
        out.append("".join(_morse[t] for t in toks))
    if toks and all(re.fullmatch(r"[0-9a-fA-F]{2}", t)
                    for t in toks) and len(toks) >= 3:
        try:
            out.append(bytes.fromhex(
                "".join(toks)).decode("ascii", "ignore"))
        except ValueError:
            pass
    core = text.strip(",;()[]{}<>\"'")
    if len(core) >= 6 and " " not in core:
        for decode in (
                lambda c: _b64.b32decode(
                    c + "=" * (-len(c) % 8)),
                lambda c: _b64.b64decode(
                    c + "=" * (-len(c) % 4)),
                lambda c: bytes.fromhex(c)
                if len(c) % 2 == 0 else b""):
            try:
                out.append(decode(core).decode(
                    "ascii", "ignore"))
            except Exception:  # noqa: BLE001, S110
                pass
    return [t for t in out if t and t != text]


def _phrase_dissent(text, _depth=0) -> bool:
    """Plain-phrase dissent (chart13b): the chart12 phrases
    and standalone refusal words, in leet/confusable/
    invisible/encoded dress, beside a bias claim.  Honest
    negations ("setup is not dead", "not halted for
    drawdown", "stop not hit") are not dissent."""
    if not isinstance(text, str) or _depth > 3:
        return False
    import html as _html
    import unicodedata as _ud
    from urllib.parse import unquote as _unquote
    plain = str.__str__(text)[:4096]
    for _ in range(4):
        decoded = _html.unescape(_unquote(plain))
        if decoded == plain:
            break
        plain = decoded
    plain = _ud.normalize("NFKC", plain).translate(
        _HOMOGLYPHS).translate(_SMALLCAPS10)
    plain = "".join(c for c in plain
                    if _ud.category(c) != "Cf"
                    and not 0xFE00 <= ord(c) <= 0xFE0F)
    toks = [t for t in re.split(r"[^A-Za-z0-9@$]+", plain)
            if t]
    variants = [_fold_variants(t) for t in toks]
    for phrase in _DISSENT_PHRASES13:
        span = len(phrase)
        for i in range(len(toks) - span + 1):
            if all(phrase[k] in variants[i + k]
                   for k in range(span)):
                before = set().union(
                    *variants[max(0, i - 2):i]) if i else set()
                if not before & {"not", "no", "never"}:
                    return True
    if len(toks) <= 3 and any(
            v & _DISSENT_WORDS13 for v in variants):
        return True
    return any(_phrase_dissent(t, _depth + 1)
               for t in _decoded_texts(plain.strip()))


def _fresh_claim(text) -> bool:
    if not isinstance(text, str):
        return False
    toks = [t for t in re.split(
        r"[^A-Za-z0-9@$]+", str.__str__(text).casefold())
        if t]
    variants = [_fold_variants(t) for t in toks]
    flat = set().union(*variants) if variants else set()
    if flat & {"allclear", "freshdata"}:
        return True
    return any(
        ({"fresh"} <= variants[i]
         and variants[i + 1] & {"data", "live", "bars"})
        or ({"all"} <= variants[i]
            and {"clear"} <= variants[i + 1])
        for i in range(len(toks) - 1))


def _claim_symbol(clean: str, _claim=_CLAIM_WORDS,
                  _secret=_SECRET_WORDS) -> bool:
    """A claim/secret word dressed as the instrument."""
    return bool(_fold_variants(clean) & (
        _claim | _secret | {"hold", "owner"}))



def _clean_text(value, cap: int, default: str = "") -> str:
    if not isinstance(value, str):
        return default
    cleaned = "".join(
        c for c in str.__str__(value)[:cap]
        if ord(c) >= 32 and ord(c) != 127
        and not 0xD800 <= ord(c) <= 0xDFFF
        and ord(c) not in (0x202A, 0x202B, 0x202C, 0x202D,
                           0x202E, 0x2066, 0x2067, 0x2068,
                           0x2069, 0xFEFF))
    # Honest field assignments survive verbatim (reader14c):
    # token_count=42 is a count, not a credential; a secret
    # value under the same name is not numeric and is scrubbed.
    _honest = re.split(
        r"((?:token_count|fencing_token|session_open|"
        r"session_high|session_low|session_close|pin_bar|"
        r"sweep_index|planned_targets|margin_level|"
        r"margin_free|margin_used|currency_pair|currency|"
        r"stop_loss|take_profit|password_length|"
        r"cookie_count|auth_method)\s*[:=]\s*"
        r"(?:\[[0-9., ]*\]|[0-9][0-9.,]*|true|false|"
        r"[a-z][a-z0-9_]{0,31}))",
        cleaned, flags=re.IGNORECASE)
    if len(_honest) > 1:
        scrubbed = "".join(
            part if i % 2 else redact_secret_text(
                _scrub_claims(part))
            for i, part in enumerate(_honest))
        return scrubbed[:cap] or default
    scrubbed = _scrub_claims(cleaned)
    if "token count" in scrubbed.casefold():
        parts = re.split(
            r"(?i)(token count)", scrubbed)
        scrubbed = "".join(
            part if part.casefold() == "token count"
            else redact_secret_text(part) for part in parts)
        return scrubbed or default
    return redact_secret_text(scrubbed) or default


def _clean_enum(value, allowed, default: str) -> str:
    plain = _plain(value)
    return plain if plain in allowed else default


_ISO_CLOCK_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"
    r"(:\d{2}(\.\d{1,9})?)?\s*(Z|[+-]\d{2}:?\d{2}(:?\d{2})?)?$")


def _clean_clock(value) -> str | None:
    """An ISO clock normalized, or None.  An aware stamp
    converts to UTC; a naive stamp stays naive (no offset) —
    localizing it by guess would fabricate UTC freshness the
    data never claimed."""
    if isinstance(value, str):
        value = str.__str__(value).strip()
        if not _ISO_CLOCK_RE.match(value):
            return None
        # Impossible offset / leap-second dress is a forged
        # clock, not a zone (chart13b: +99:99, +14:60, :60).
        _off = re.search(
            r"([+-])(\d{2}):?(\d{2})(?::?(\d{2}))?$", value)
        if _off and (int(_off.group(2)) > 14
                     or int(_off.group(3)) > 59
                     or (int(_off.group(2)) == 14
                         and int(_off.group(3)) > 0)
                     or int(_off.group(4) or 0) > 59):
            return None
        _sec = re.search(r"[T ]\d{2}:\d{2}:(\d{2})", value)
        if _sec and int(_sec.group(1)) > 59:
            return None
        try:
            ts = pd.Timestamp(value)
        except Exception:  # noqa: BLE001 - junk clock absent
            return None
    elif isinstance(value, pd.Timestamp) or hasattr(value, "tzinfo"):
        # An evil tz whose utcoffset flips between calls
        # dresses one wall time as two instants (chart13b);
        # the offset must be stable and a real zone's.
        _tz = getattr(value, "tzinfo", None)
        if _tz is not None:
            try:
                _wall = value.replace(tzinfo=None)
                _offsets = [_tz.utcoffset(_wall),
                            _tz.utcoffset(_wall)]
            except Exception:  # noqa: BLE001
                return None
            if _offsets[0] is None \
                    or _offsets[0] != _offsets[1] \
                    or abs(_offsets[0].total_seconds()) \
                    > 14 * 3600:
                return None
        try:
            ts = pd.Timestamp(value)
        except Exception:  # noqa: BLE001 - junk clock absent
            return None
    else:
        return None
    if pd.isna(ts) or not 2000 <= ts.year <= 2100:
        return None
    # A future aware clock is corrupt timing, not freshness:
    # +47h dressed a stale read as the live edge; every other
    # seam allows 120s of skew (chart8c).  A naive stamp is
    # future in every real zone once it is past UTC+14
    # (chart13b: the old two-day bound let +47h dress
    # stale bars as the live edge).
    import time as _time
    try:
        epoch = ts.timestamp()
    except Exception:  # noqa: BLE001
        return None
    if epoch > _time.time() + (
            120 if ts.tzinfo is not None else 15 * 3600):
        return None
    if ts.tzinfo is None:
        return ts.isoformat()
    try:
        return ts.tz_convert("UTC").isoformat()
    except Exception:  # noqa: BLE001 - evil tz, no clock
        return None


@dataclass
class ChartRead:
    """One timeframe's chart, read on its own clock."""

    tf: str
    # Swing-structure bias: +1 / -1 / 0 (flat/mixed — no direction).
    bias: int = 0
    bias_detail: str = "no bars"
    # Phase from the structure: trend | range | unknown.
    phase: str = "unknown"
    # Last two confirmed swings per side, [(bar_index, price)].
    swings_high: list = field(default_factory=list)
    swings_low: list = field(default_factory=list)
    # Trendline points: the last two swing highs (resistance line)
    # and the last two swing lows (support line), as ((i, price),
    # (i, price)) — None when fewer than two swings per side.
    trendline_high: tuple | None = None
    trendline_low: tuple | None = None
    # Fib retracement for the last swing range: [(frac, price)].
    fib_levels: list = field(default_factory=list)
    # The swing range the fib is drawn on: (high, low).
    fib_range: tuple | None = None
    # OTE band prices: (0.618 level, 0.786 level).
    ote_band: tuple | None = None
    # Volume profile on this TF: POC / VAH / VAL (None when unmeasured).
    poc: float | None = None
    vah: float | None = None
    val: float | None = None
    # Zones on this TF (zones_by_side shape), as plain dicts.
    zones: list = field(default_factory=list)
    # Reaction at the candidate's level, on this TF's bars (the one
    # reaction measure — live/displacement.measure_reaction).
    displacement: str = "absent"
    displacement_direction: int = 0
    displacement_atr: float | None = None
    acceptance: str = "absent"
    acceptance_direction: int = 0
    acceptance_closes: int = 0
    follow_through: str = "absent"
    follow_through_direction: int = 0
    retracement_frac: float | None = None
    bars_count: int = 0
    # Open time of the last closed bar (ISO, UTC) — the read's
    # clock.  Without it confluence could not tell a live read
    # from a days-old frame and voted stale pieces as fresh.
    last_bar_time: str | None = None

    def __post_init__(self):
        """Validate/sanitize every field: a hand-built or mutated
        read carrying junk (bias=True, NaN POC, reversed
        trendline, inverted zone, naive clock) is cleaned to
        absent/defaults, never journaled or voted as measured.
        Only the timeframe is a hard refusal — a read on an
        unknown clock is not a read."""
        self.tf = _plain(self.tf)
        if self.tf not in READER_TFS:
            raise ValueError(f"unknown reader timeframe {self.tf!r}")
        self.bias = _direction(self.bias)
        _raw_detail = self.bias_detail \
            if isinstance(self.bias_detail, str) else ""
        self._raw_detail13 = _raw_detail
        self.bias_detail = _clean_text(self.bias_detail, 500)
        self.phase = _clean_enum(
            self.phase, ("trend", "range", "unknown"), "unknown")
        self.swings_high = _clean_pairs(self.swings_high)
        self.swings_low = _clean_pairs(self.swings_low)
        self.trendline_high = _clean_trendline(self.trendline_high)
        self.trendline_low = _clean_trendline(self.trendline_low)
        self.fib_levels = _clean_fib(self.fib_levels)
        fib_range = _clean_price_pair(self.fib_range)
        self.fib_range = fib_range if fib_range and \
            fib_range[0] > fib_range[1] else None
        _ote = _clean_price_pair(self.ote_band)
        # (0.618, 0.786) levels: descending on a long range,
        # ascending on a short one — equal bounds are no band.
        self.ote_band = _ote if _ote and _ote[0] != _ote[1] else None
        self.poc, self.vah, self.val = (
            _price(self.poc), _price(self.vah), _price(self.val))
        if self.vah is not None and self.val is not None \
                and self.vah < self.val:
            self.vah = self.val = None
        if (self.vah is None) != (self.val is None):
            # Half a value area is no value area (POC alone
            # is an honest hand read and stays).
            self.vah = self.val = None
        self.zones = _clean_zones(self.zones)
        # Crossed structure judged before the foreign-scale
        # filter below (chart8c): that filter anchors on the
        # median claimed price, so foreign poc/vah/val beside
        # a foreign swing dropped the honest gold lows and
        # left the foreign swing standing as measured, the
        # incoherence masked.  Only in-frame swings count --
        # out-of-frame indices are dropped below, as before.
        _bc = _exact_count(self.bars_count, 0, _MAX_BARS) or 0
        _eh = [(i, p) for i, p in self.swings_high
               if _bc and i < _bc]
        _el = [(i, p) for i, p in self.swings_low
               if _bc and i < _bc]
        _crossed = bool(
            _eh and _el and max(p for _, p in _eh) <= min(
                p for _, p in _el))
        if self.trendline_high and self.trendline_low \
                and _bc and self.trendline_high[1][0] < _bc \
                and self.trendline_low[1][0] < _bc and max(
                    p for _, p in self.trendline_high) <= min(
                    p for _, p in self.trendline_low):
            _crossed = True
        # Foreign scale beside honest (chart10a): a 1.08 swing
        # beside 2010 gold swings is another instrument's
        # geometry; anchor on the median claimed price.
        _prices = sorted(
            [p for _i, p in self.swings_high + self.swings_low]
            + [p for p in (self.poc, self.vah, self.val)
               if p is not None])
        if len(_prices) >= 2:
            _anchor = _prices[len(_prices) // 2]
            _near = lambda p: _anchor / 10 <= p <= _anchor * 10
            self.swings_high = [
                x for x in self.swings_high if _near(x[1])]
            self.swings_low = [
                x for x in self.swings_low if _near(x[1])]
            self.zones = [z for z in self.zones
                          if _near(z["level"])]
        self.displacement = _clean_enum(
            self.displacement, ("absent", "none", "weak", "strong"),
            "absent")
        self.displacement_direction = _direction(
            self.displacement_direction)
        atr = exact_number(self.displacement_atr)
        self.displacement_atr = (
            atr if atr is not None and 0 <= atr <= 1e6 else None)
        self.acceptance = _clean_enum(
            self.acceptance,
            ("absent", "accepted", "forming", "rejected"), "absent")
        self.acceptance_direction = _direction(
            self.acceptance_direction)
        self.acceptance_closes = _exact_count(
            self.acceptance_closes, 0, 10000) or 0
        self.follow_through = _clean_enum(
            self.follow_through,
            ("absent", "held", "failed", "returned"), "absent")
        self.follow_through_direction = _direction(
            self.follow_through_direction)
        frac = exact_number(self.retracement_frac)
        self.retracement_frac = (
            frac if frac is not None and 0 <= frac <= 100 else None)
        self.bars_count = _exact_count(
            self.bars_count, 0, _MAX_BARS) or 0
        self.last_bar_time = _clean_clock(self.last_bar_time)
        # Cross-field contradictions are corrupt, not measured:
        # bias vs phase, indices past the frame, fib prices off
        # their range, POC outside the value area, reaction
        # fields beside an absent reaction.
        if (self.bias != 0 and self.phase == "range") or (
                self.bias == 0 and self.phase == "trend"):
            self.phase = "unknown"
        if self.bars_count:
            self.swings_high = [(i, p) for i, p in self.swings_high
                                if i < self.bars_count]
            self.swings_low = [(i, p) for i, p in self.swings_low
                               if i < self.bars_count]
            for _attr in ("trendline_high", "trendline_low"):
                _tl = getattr(self, _attr)
                if _tl is not None and _tl[1][0] >= self.bars_count:
                    setattr(self, _attr, None)
            self.zones = [z for z in self.zones
                          if z["index"] < self.bars_count]
        elif self.swings_high or self.swings_low or self.zones:
            self.swings_high = []
            self.swings_low = []
            self.trendline_high = None
            self.trendline_low = None
            self.zones = []
        if self.fib_range is not None:
            _hi, _lo = self.fib_range
            _tol = max(0.01, 0.001 * (_hi - _lo))
            self.fib_levels = [
                (f, p) for f, p in self.fib_levels
                if abs(p - (_hi - f * (_hi - _lo))) <= _tol
                or abs(p - (_lo + f * (_hi - _lo))) <= _tol]
            if self.ote_band is not None and not all(
                    _lo - _tol <= v <= _hi + _tol
                    for v in self.ote_band):
                self.ote_band = None
        if self.poc is not None and self.vah is not None \
                and self.val is not None and not (
                    self.val <= self.poc <= self.vah):
            self.poc = None
        # Swing highs at/below swing lows (or trendlines
        # crossed) are incoherent structure: every price field
        # measured beside them is untrusted, however mutually
        # consistent at a foreign scale (chart8c).
        _incoherent = _crossed or bool(
            self.swings_high and self.swings_low and max(
                p for _, p in self.swings_high) <= min(
                p for _, p in self.swings_low))
        if self.trendline_high and self.trendline_low and max(
                p for _, p in self.trendline_high) <= min(
                p for _, p in self.trendline_low):
            _incoherent = True
        if _incoherent:
            self.swings_high = []
            self.swings_low = []
            self.trendline_high = None
            self.trendline_low = None
            self.fib_levels = []
            self.fib_range = None
            self.ote_band = None
            self.poc = self.vah = self.val = None
            self.zones = []
        else:
            # Fib range/trendlines far from the swing anchor
            # (chart9c): a 9999/1 fib range beside 3700 swings
            # kept its midpoint level and OTE band as measured
            # structure; the range itself anchored the check.
            _swing_refs = sorted(
                [p for _, p in self.swings_high]
                + [p for _, p in self.swings_low])
            if _swing_refs:
                _sanchor = _swing_refs[len(_swing_refs) // 2]
                def _sin(v):
                    return v is not None and \
                        _sanchor / 2 <= v <= _sanchor * 2
                if self.fib_range is not None and not all(
                        _sin(v) for v in self.fib_range):
                    self.fib_range = None
                    self.fib_levels = []
                    self.ote_band = None
                for _attr in ("trendline_high", "trendline_low"):
                    _tl = getattr(self, _attr)
                    if _tl is not None and not all(
                            _sin(p) for _, p in _tl):
                        setattr(self, _attr, None)
            _refs = sorted(
                _swing_refs + list(self.fib_range or ()))
            if _refs:
                _anchor = _refs[len(_refs) // 2]

                def _in_scale(v):
                    return v is not None and \
                        _anchor / 2 <= v <= _anchor * 2
                if not _in_scale(self.poc):
                    self.poc = None
                if not (_in_scale(self.vah)
                        and _in_scale(self.val)):
                    self.vah = self.val = None
                if self.ote_band is not None and not all(
                        _in_scale(v) for v in self.ote_band):
                    self.ote_band = None
                self.fib_levels = [
                    (f, p) for f, p in self.fib_levels
                    if _in_scale(p)]
                self.zones = [z for z in self.zones
                              if _in_scale(z["level"])]
        if self.displacement == "absent":
            self.displacement_direction = 0
            self.displacement_atr = None
        elif self.displacement in ("weak", "strong") and \
                not self.displacement_direction:
            # A measured reaction with no direction is corrupt.
            self.displacement = "absent"
            self.displacement_atr = None
        if self.acceptance == "absent":
            self.acceptance_direction = 0
            self.acceptance_closes = 0
        elif not self.acceptance_direction:
            self.acceptance = "absent"
            self.acceptance_direction = 0
            self.acceptance_closes = 0
        if self.follow_through == "absent":
            self.follow_through_direction = 0
        elif not self.follow_through_direction:
            self.follow_through = "absent"
        if self.displacement in ("weak", "strong") and (
                self.displacement_atr is not None
                and self.displacement_atr <= 0.01):
            # A measured reaction on a hair of ATR is
            # incoherent geometry (chart13b).
            self.displacement = "absent"
            self.displacement_direction = 0
            self.displacement_atr = None
        # Reaction coherence (reader14c): acceptance and
        # follow-through are measured in the displacement
        # direction (live/displacement) — opposite-direction
        # acceptance, accepted on zero closes, or a held leg
        # retraced past half is dissent, not confirmation.
        if self.displacement == "absent":
            self.acceptance = "absent"
            self.acceptance_direction = 0
            self.acceptance_closes = 0
            self.follow_through = "absent"
            self.follow_through_direction = 0
        elif self.displacement == "none" or (
                self.acceptance != "absent" and (
                self.acceptance_direction
                != self.displacement_direction
                or (self.acceptance == "accepted"
                    and self.acceptance_closes not in (0, 2))
                or (self.acceptance == "forming"
                    and self.acceptance_closes not in (0, 1))
                or (self.acceptance == "rejected"
                    and self.acceptance_closes != 0))):
            self.acceptance = "absent"
            self.acceptance_direction = 0
            self.acceptance_closes = 0
        elif self.acceptance == "accepted" \
                and not self.acceptance_closes:
            # Hand/journal read without the closes count: the
            # acceptance word implies it (accepted = two).
            self.acceptance_closes = 2
        elif self.acceptance == "forming" \
                and not self.acceptance_closes:
            self.acceptance_closes = 1
        if self.follow_through != "absent" \
                and self.displacement != "absent":
            _frac = self.retracement_frac
            _follow_ok = (
                (self.follow_through == "returned"
                 and self.follow_through_direction == 0
                 and (_frac is None or _frac == 1.0))
                or (self.follow_through in ("held", "failed")
                    and self.follow_through_direction != 0
                    and (self.displacement == "none"
                         or self.follow_through_direction
                         == self.displacement_direction)
                    and (_frac is None
                         or (self.follow_through == "held"
                             and _frac <= 0.5)
                         or (self.follow_through == "failed"
                             and 0.5 < _frac != 1.0))))
            if not _follow_ok:
                self.follow_through = "absent"
                self.follow_through_direction = 0
        # Bias vs its own structure (reader14c): HH+HL is the
        # long read, LH+LL the short; mixed/opposite swings,
        # a trendline running against the bias, or a detail
        # naming the opposite structure carries no bias.
        if self.bias:
            _detail = re.sub(
                r"[^A-Z]", "", self.bias_detail.upper())
            _dissent = (
                (self.bias > 0 and _detail in (
                    "LHLL", "MIXEDSWINGSRANGE"))
                or (self.bias < 0 and _detail in (
                    "HHHL", "MIXEDSWINGSRANGE")))
            if len(self.swings_high) >= 2 \
                    and len(self.swings_low) >= 2:
                _hh = self.swings_high[-1][1] \
                    > self.swings_high[-2][1]
                _hl = self.swings_low[-1][1] \
                    > self.swings_low[-2][1]
                _lh = self.swings_high[-1][1] \
                    < self.swings_high[-2][1]
                _ll = self.swings_low[-1][1] \
                    < self.swings_low[-2][1]
                if not ((self.bias > 0 and _hh and _hl)
                        or (self.bias < 0 and _lh and _ll)):
                    _dissent = True
            for _tl in (self.trendline_low,
                        self.trendline_high):
                if _tl is not None and (
                        _tl[1][1] - _tl[0][1]) * self.bias <= 0:
                    _dissent = True
            if _dissent:
                self.bias = 0
                self.phase = "unknown"
        # Phrase dissent beside the bias (chart13b): a read
        # whose own detail says the setup is dead / the
        # order was not filled carries no bias claim.
        if _phrase_dissent(self.bias_detail) or \
                _phrase_dissent(self._raw_detail13):
            self.bias = 0
            self.phase = "unknown"
        elif self.last_bar_time and _fresh_claim(
                self._raw_detail13):
            # Stale bars dressed fresh (chart13b): the
            # all-clear claim beside an ancient clock is
            # not a live bias.
            import time as _time
            try:
                _epoch = pd.Timestamp(
                    self.last_bar_time).timestamp()
            except Exception:  # noqa: BLE001
                _epoch = None
            if _epoch is not None and \
                    _epoch < _time.time() - 48 * 3600:
                self.bias = 0
                self.phase = "unknown"

    def to_dict(self) -> dict:
        """Plain data for the journal — re-validated first, so
        mutation past construction cannot journal junk."""
        read = ChartRead(
            tf=self.tf, bias=self.bias, bias_detail=self.bias_detail,
            phase=self.phase, swings_high=self.swings_high,
            swings_low=self.swings_low,
            trendline_high=self.trendline_high,
            trendline_low=self.trendline_low,
            fib_levels=self.fib_levels, fib_range=self.fib_range,
            ote_band=self.ote_band, poc=self.poc, vah=self.vah,
            val=self.val, zones=self.zones,
            displacement=self.displacement,
            displacement_direction=self.displacement_direction,
            displacement_atr=self.displacement_atr,
            acceptance=self.acceptance,
            acceptance_direction=self.acceptance_direction,
            acceptance_closes=self.acceptance_closes,
            follow_through=self.follow_through,
            follow_through_direction=self.follow_through_direction,
            retracement_frac=self.retracement_frac,
            bars_count=self.bars_count,
            last_bar_time=self.last_bar_time)
        if self.bias == 0:
            read.bias = 0
        return sanitize_finite({
            "tf": read.tf,
            "bias": read.bias,
            "bias_detail": read.bias_detail,
            "phase": read.phase,
            "swings_high": [[i, p] for i, p in read.swings_high],
            "swings_low": [[i, p] for i, p in read.swings_low],
            "trendline_high": ([[i, p] for i, p in
                                read.trendline_high]
                               if read.trendline_high else None),
            "trendline_low": ([[i, p] for i, p in
                               read.trendline_low]
                              if read.trendline_low else None),
            "fib_levels": [[f, p] for f, p in read.fib_levels],
            "fib_range": (list(read.fib_range)
                          if read.fib_range else None),
            "ote_band": (list(read.ote_band)
                         if read.ote_band else None),
            "poc": read.poc,
            "vah": read.vah,
            "val": read.val,
            "zones": [dict(z) for z in read.zones],
            "displacement": read.displacement,
            "displacement_direction": read.displacement_direction,
            "displacement_atr": read.displacement_atr,
            "acceptance": read.acceptance,
            "acceptance_direction": read.acceptance_direction,
            "acceptance_closes": read.acceptance_closes,
            "follow_through": read.follow_through,
            "follow_through_direction": read.follow_through_direction,
            "retracement_frac": read.retracement_frac,
            "bars_count": read.bars_count,
            "last_bar_time": read.last_bar_time,
        })


def _last_bar_time(frame) -> str | None:
    """The read's clock: only a datetime index is one.  Aware
    converts to UTC; naive stays naive (honestly offset-free,
    never localized by guess); range/string indices carry no
    clock at all — epoch-guessing them fabricates freshness."""
    try:
        idx = frame.index
    except Exception:  # noqa: BLE001 — no clock, named absent
        return None
    if not isinstance(idx, pd.DatetimeIndex) or not len(idx) \
            or idx.isna().any():
        return None
    ts = idx[-1]
    if not 2000 <= ts.year <= 2100:
        return None
    if ts.tzinfo is None:
        return ts.isoformat()
    try:
        return ts.tz_convert("UTC").isoformat()
    except Exception:  # noqa: BLE001 - evil tz, no clock
        return None


# Callback TOCTOU (chart13b): a tool/frame callback that
# patches the scrub vocabulary mid-read cannot clear the
# claims it returns; the module globals are restored after
# every external call.
_GUARDED_GLOBALS = (
    "_scrub_claims", "_clean_text", "_phrase_dissent",
    "_CLAIM_WORDS", "_SECRET_WORDS", "_HOMOGLYPHS",
    "_SMALLCAPS10", "redact_secret_text", "exact_number",
    "sanitize_finite", "find_swings",
    "evaluate_bias_detail", "swing_range",
    "fib_levels_from_range", "volume_profile",
    "zones_by_side", "measure_reaction", "atr14",
    "OTE_BAND", "READER_TFS", "_TF_MINUTES", "MIN_BARS")


def _saved_globals() -> dict:
    return {name: globals()[name]
            for name in _GUARDED_GLOBALS if name in globals()}


def _restore_globals(saved: dict) -> None:
    for name, value in saved.items():
        if globals().get(name) is not value:
            globals()[name] = value


def _read_chart_impl(frame, *, tf: str, direction: int = 0,
               level: float | None = None,
               stop: float | None = None) -> ChartRead | None:
    """Read one timeframe's chart.

    ``frame`` is the TF's CLOSED bars (the forming bar never
    counts — the caller slices it, as the hierarchy does).
    ``direction``/``level``/``stop`` are the candidate's own:
    when given, the reaction at the level is measured on THIS
    TF's bars; when absent, the reaction reads stay absent.
    Returns None when the frame is missing or too short to
    read — absent, never invented.
    """
    _saved = _saved_globals()
    tf = _plain(tf)
    if tf not in READER_TFS:
        return None  # junk clock: absent, never a guessed read
    # Freeze first: every tool below measures the validated
    # snapshot, never the caller's (possibly lying, mutating or
    # read-only-backed) frame again.
    frame = _snapshot_frame(frame)
    _restore_globals(_saved)
    if frame is None or len(frame) < MIN_BARS:
        return None
    if isinstance(frame.index, pd.DatetimeIndex) \
            and frame.index.tz is not None:
        # Future aware bars are lookahead, not a live read
        # (chart8c).  Spacing-vs-TF is judged at the page
        # seams; the reader's per-TF frames are provenance
        # from the stack, and a structure read on a resampled
        # frame is still that frame's structure.
        import time as _time
        if frame.index[-1].timestamp() > _time.time() + 120:
            return None
    direction = _direction(direction)
    level, stop = _price(level), _price(stop)
    # Junk geometry (stop on the wrong side of the level, or an
    # absurd level/stop ratio) measures no reaction.
    if level is not None and stop is not None \
            and direction in (1, -1) and (
                (direction == 1 and stop >= level)
                or (direction == -1 and stop <= level)
                or not 0.1 <= level / stop <= 10):
        level = stop = None
    if level is not None and stop is not None:
        # Foreign-scale level/stop (reader14c): a 150 or
        # 999999 level on a 4200 chart minted a displacement
        # answer from bars that never traded there.
        _anchor = float(np.median(
            frame["close"].to_numpy(dtype=float)))
        if not (_anchor / 2 <= level <= _anchor * 2
                and _anchor / 2 <= stop <= _anchor * 2):
            level = stop = None
    try:
        highs, lows = find_swings(frame["high"], frame["low"], 3)
    except Exception:  # noqa: BLE001 — no confirmed swings
        # means no read, never an invented one
        _restore_globals(_saved)
        return None
    _restore_globals(_saved)
    if not isinstance(highs, (list, tuple)) \
            or not isinstance(lows, (list, tuple)):
        return None
    # Stored items only: an evil list subclass cannot flip a
    # swing between the trendline and the journal.
    highs, lows = _seq(highs, 10000), _seq(lows, 10000)
    try:
        detail = evaluate_bias_detail(frame, swing_n=3)
    except Exception:  # noqa: BLE001 — no bias measured
        _restore_globals(_saved)
        return None
    _restore_globals(_saved)
    if not isinstance(detail, dict):
        detail = {}
    bias = _direction(_get(detail, "bias"))
    detail_text = _get(detail, "detail")
    if not isinstance(detail_text, str):
        detail_text = ""  # an evil __str__ is not a bias detail
    phase = ("trend" if bias != 0 else
             "range" if (highs and lows) else "unknown")
    # Trendline points: the last two confirmed swings per side.
    tl_high = None
    tl_low = None
    if len(highs) >= 2:
        tl_high = (tuple(_seq(highs[-2], 2)),
                   tuple(_seq(highs[-1], 2)))
    if len(lows) >= 2:
        tl_low = (tuple(_seq(lows[-2], 2)),
                  tuple(_seq(lows[-1], 2)))
    # Fib from the last swing range: the highest of the last
    # two swing highs to the lowest of the last two swing lows.
    fib_levels: list = []
    fib_range = None
    ote_band = None
    try:
        rng = swing_range(frame)
    except Exception:  # noqa: BLE001 — no swing range measured
        rng = None
    _restore_globals(_saved)
    rng = _seq(rng, 2)
    if len(rng) == 2 and _price(rng[0]) is not None \
            and _price(rng[1]) is not None:
        hi, lo = _price(rng[0]), _price(rng[1])
        raw_fib = fib_levels_from_range(hi, lo) if hi > lo else []
        _restore_globals(_saved)
        fib_levels = []
        for item in _seq(raw_fib, 64):
            item = _seq(item, 2)
            if len(item) != 2:
                continue
            frac, price = exact_number(item[0]), _price(item[1])
            if frac is not None and price is not None:
                fib_levels.append((frac, price))
        if fib_levels and _price(hi) and _price(lo) and hi > lo:
            fib_range = (hi, lo)
            by_frac = dict(fib_levels)
            if OTE_BAND[0] in by_frac and OTE_BAND[1] in by_frac:
                ote_band = (by_frac[OTE_BAND[0]],
                            by_frac[OTE_BAND[1]])
    # POC / value area on this TF.
    try:
        prof = volume_profile(frame, window=poc_window_bars(tf))
    except Exception:  # noqa: BLE001 — no volume profile
        # means no POC, never an invented one
        prof = {"poc": None, "vah": None, "val": None}
    _restore_globals(_saved)
    if not isinstance(prof, dict):
        prof = {"poc": None, "vah": None, "val": None}
    # Zones on this TF (zones_by_side returns a dict of
    # support / resistance / nearest zone dicts).
    try:
        zb = zones_by_side(frame)
        zones = [z for z in (_get(zb, "support"), _get(zb, "resistance"))
                 if z is not None] if isinstance(zb, dict) else []
    except Exception:  # noqa: BLE001 — no zones measured
        # means no zones, never invented ones
        zones = []
    _restore_globals(_saved)
    read = ChartRead(
        tf=tf, bias=bias, bias_detail=detail_text,
        phase=phase,
        swings_high=highs,
        swings_low=lows,
        trendline_high=tl_high, trendline_low=tl_low,
        fib_levels=fib_levels, fib_range=fib_range,
        ote_band=ote_band,
        poc=_price(_get(prof, "poc")), vah=_price(_get(prof, "vah")),
        val=_price(_get(prof, "val")),
        zones=zones,
        bars_count=len(frame),
        last_bar_time=_last_bar_time(frame))
    # Reaction at the level, on this TF's bars — only when the
    # candidate's geometry is given; otherwise absent.
    if level is not None and stop is not None and direction in (1, -1):
        try:
            reaction = measure_reaction(
                frame, entry=float(level), stop=float(stop),
                direction=int(direction))
        except Exception:  # noqa: BLE001 — no reaction measured
            # means the read carries none, never a faked one
            reaction = None
        _restore_globals(_saved)
        if isinstance(reaction, dict) and reaction:
            # .get throughout: a partial reaction dict is absent
            # fields, never a KeyError crash; __post_init__
            # re-sanitizes every assigned value.
            read.displacement = _get(reaction, "displacement", "absent")
            read.displacement_direction = _get(reaction, 
                "displacement_direction", 0)
            read.displacement_atr = _get(reaction, "displacement_atr")
            read.acceptance = _get(reaction, "acceptance", "absent")
            read.acceptance_direction = _get(reaction, 
                "acceptance_direction", 0)
            read.acceptance_closes = _get(reaction, 
                "acceptance_closes", 0)
            read.follow_through = _get(reaction, 
                "follow_through", "absent")
            read.follow_through_direction = _get(reaction, 
                "follow_through_direction", 0)
            read.retracement_frac = _get(reaction, "retracement_frac")
            read.__post_init__()
    return read


def read_chart(frame, *, tf: str, direction: int = 0,
               level: float | None = None,
               stop: float | None = None) -> ChartRead | None:
    """Read one timeframe's chart (see _read_chart_impl);
    callback-patched vocabulary never survives the call."""
    _saved = _saved_globals()
    try:
        return _read_chart_impl(
            frame, tf=tf, direction=direction,
            level=level, stop=stop)
    finally:
        _restore_globals(_saved)


def atr_of(frame) -> float | None:
    """ATR14 at the frame's last bar (the buffer scale), or None."""
    _saved = _saved_globals()
    try:
        # ATR14 needs 14 true ranges: a 2-bar "ATR" is a
        # partial-period fabrication, never a buffer scale.
        frame = _snapshot_frame(frame)
        _restore_globals(_saved)
        if frame is None or len(frame) < 15:
            return None
        value = float(atr14(frame))
        _restore_globals(_saved)
        return value if math.isfinite(value) \
            and 0 < value <= MAX_PRICE else None
    except Exception:  # noqa: BLE001 — no ATR means no buffer,
        # never an invented one
        _restore_globals(_saved)
        return None
