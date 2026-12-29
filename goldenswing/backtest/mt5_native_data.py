"""Native per-timeframe data loader for the MT5 full-engine backtest.

OWNER RULE (2026-10-16): no resampling. Every timeframe's bars must
come from that timeframe's own file — MT5 ``copy_rates`` output for
that TF, or that vendor's own per-TF file (OANDA's H4 file is OANDA's
own H4 bars, NOT H1 bars aggregated by us) — or be aggregated from
the MT5 tick stream (flagged ``built_from_ticks``). A timeframe with
no file AND no ticks is MISSING, and loading raises
:class:`MissingNativeData` with auto-fetch diagnostics. There is no
manual CSV step: the backtest fetches from the running MT5 terminal
itself. This module contains no resampling call of any kind.

Why this matters: resampling H1 -> H4/D1/W1/MN1 fabricates TF
structure. Real H4/D1 bars have their own opens/closes (broker
session boundaries, Sunday candles, gaps) that H1 aggregation does
not reproduce. A backtest on resampled HTF is a backtest of a
simplified model, not of the engine.

Tick provenance: MT5 ticks are a SINGLE stream (``copy_ticks_range``),
not one stream per TF. TF bars are MT5's own per-TF ``copy_rates``.
``load_native_ticks`` reads an MT5 tick CSV when present; otherwise
it raises. ``ticks_from_m1`` is a labelled APPROXIMATION (M1
OHLC -> 4 ticks) for smoke runs only — it must be opted into
explicitly and is always flagged ``ticks: m1_proxy`` in any report.
It is never presented as real MT5 ticks.

Tick-aggregation fallback (2026-10-16): the terminal often has no
cached bars for a window (M1 3y is ~1M bars; manual history
download did not fix it and H1 STILL came back empty), even though it
HAS the tick stream. When ANY TF's bars are missing but ticks are
present, ``build_bars_from_ticks`` aggregates the tick stream
itself into that TF's OHLC bars (open = first bid, high = max bid,
low = min bid, close = last bid, per bucket). This is NOT
resampling from H1: it aggregates the finest-grained source
(ticks — the same stream MT5 itself builds bars from), never a
coarser bar series. The provenance flags every such TF as
``built_from_ticks``. If ticks are missing too, loading still
blocks. HTF buckets are aligned to the broker server timezone
when the terminal reports an offset (``server_utc_offset_hours``);
without an offset they fall back to UTC buckets, flagged the same
way — the provenance never hides which TFs were tick-built.
"""
from __future__ import annotations

import base64 as _base64
import binascii as _binascii
import datetime as _dt
import functools as _functools
import html
import math
import os
import re
import stat
import unicodedata
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType as _MappingProxy

import numpy as np
import pandas as pd

from ..intelligence.data import epoch_ns, plain_tz, redact_secrets

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"

#: Timeframes the full-engine backtest requires, finest first for the
#: tick proxy. M30 is an MT5 timeframe (the live feed serves it); it
#: has no per-TF file in the repo either.
REQUIRED_TFS = ("MN1", "W1", "D1", "H4", "H1", "M30", "M15", "M5", "M1")

#: Gap that splits a TF into segments (per TF, in bar units is wrong
#: across TFs — use wall-clock multiples of the TF length).
GAP_MULTIPLE = 3.0

#: TF length in minutes (MN1 approximated as 43200 = 30d).
TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60,
              "H4": 240, "D1": 1440, "W1": 10080, "MN1": 43200}

#: Default broker symbol for native files. The owner's terminal
#: is Exness, where gold is listed as ``XAUUSDm`` — plain ``XAUUSD``
#: does not exist there. ``--symbol`` overrides; the loader takes
#: the same symbol so fetch cache and loader never disagree.
DEFAULT_SYMBOL = "XAUUSDm"

#: EVERY timeframe may be aggregated from the MT5 tick stream
#: when the terminal has no cached bars for it. Ticks are the
#: source truth and they contain the session boundaries; blocking
#: on missing native HTF history (the owner tried manual history
#: download and H1 still came back empty) was the bug, not missing data.
#: Tick-built TFs are always flagged ``built_from_ticks`` in the
#: provenance — never hidden.
BUILDABLE_FROM_TICKS = ("M1", "M5", "M15", "M30",
                        "H1", "H4", "D1", "W1", "MN1")

#: Bars/ticks stamped before this are epoch fabrications (an
#: integer/epoch-seconds value coerced to a timestamp), never
#: market history — absent, not 1970 data.
_EPOCH_FLOOR = pd.Timestamp("1980-01-01", tz="UTC")
#: Magnitude/clock caps mirroring intelligence.data.sound_bars.
_MAX_PRICE = 1e7
_MIN_PRICE = 1e-7
_MAX_VOLUME = 1e15
_TIME_CEIL = pd.Timestamp("2100-12-31", tz="UTC")
_NUMERIC_STR = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
#: A broker symbol is a plain name (XAUUSDm, EURUSD, US30, XAUUSD.)
#: — never a path or a glob. Separators/metachars would let the
#: candidate patterns load another symbol's files or escape the
#: data directory.
_SYMBOL_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._#+-]*$")
#: Ingest bounds (data8b): native bar CSVs are tens of MB; tick
#: CSVs are larger but still bounded before parsing.
_MAX_BAR_CSV_BYTES = 256 * 1024 * 1024
_MAX_TICK_CSV_BYTES = 1024 * 1024 * 1024
_MAX_FRAME_ROWS = 20_000_000


def _validate_symbol(symbol: str) -> str:
    # Exact plain str: a lying subclass whose __format__
    # traverses ("../planted") must never reach a glob pattern.
    if type(symbol) is not str or not _SYMBOL_OK.match(symbol) \
            or ".." in symbol:
        raise ValueError("not a plain broker symbol")
    return symbol


def _pin_machinery():
    """Snapshot module vocab/code/defaults before an
    external callback (container label, frame copy
    probe, __fspath__): a callback rebinding
    _respelled_dup / _norm_name / _CLAIM_NORMS mid-load
    must not change the gates the bars are judged by,
    or the next load (data16b; fx_ingest parity).
    Entry state is pinned, so a caller's own
    monkeypatch before the call still stands."""
    pinned = {}
    for name, value in list(globals().items()):
        if name.startswith("__"):
            continue
        if type(value) in (dict, list, set):
            pinned[name] = (value, type(value)(value))
        else:
            pinned[name] = value
    fns = {}
    for value in pinned.values():
        # Only the (container, snapshot) pin pair unwraps;
        # a plain tuple global (empty phrase list, data18)
        # is a value, never a pin pair.
        if type(value) is tuple and len(value) == 2 \
                and type(value[1]) in (dict, list, set) \
                and type(value[0]) is type(value[1]):
            value = value[0]
        if callable(value) \
                and getattr(value, "__module__", None) == __name__ \
                and hasattr(value, "__code__"):
            fns[id(value)] = (value, value.__code__,
                              value.__defaults__,
                              value.__kwdefaults__)
    return pinned, fns


def _restore_machinery(pin) -> None:
    pinned, fns = pin
    g = globals()
    for name in list(g):
        if name not in pinned and not name.startswith("__"):
            del g[name]
    for name, value in pinned.items():
        if type(value) is tuple and len(value) == 2 \
                and type(value[1]) in (dict, list, set) \
                and type(value[0]) is type(value[1]):
            original, snapshot = value
            # Unmutated container keeps its identity;
            # a rebound/mutated one is restored from
            # the pinned snapshot.
            if g.get(name) is not original \
                    or original != snapshot:
                g[name] = type(snapshot)(snapshot)
        else:
            g[name] = value
    for fn, code, defaults, kwdefaults in fns.values():
        fn.__code__ = code
        fn.__defaults__ = defaults
        fn.__kwdefaults__ = kwdefaults


def _judge_gated(fn):
    """Entry gate (data16b): a permissive injected
    _judge capability cannot mint a twin — the pinned
    entry judge always judges — and machinery a
    callback rebinds mid-load is restored before the
    next load."""
    @_functools.wraps(fn)
    def wrapper(*args, **kwargs):
        pin = _pin_machinery()
        try:
            if "_judge" in fn.__code__.co_varnames:
                kwargs["_judge"] = globals()[
                    "_encoded_dissent"]
            return fn(*args, **kwargs)
        finally:
            _restore_machinery(pin)
    return wrapper

_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u043a": "k", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03c1": "p",
    "\u03c4": "t", "\u03bd": "v", "\u03ba": "k", "\u03c7": "x",
    "\u0131": "i", "\u017f": "s", "\u2113": "l", "\u0585": "o",
    "\u03b9": "i", "\u03c5": "u",
})


_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "8": "b", "@": "a", "$": "s", "!": "i",
    "|": "i", "+": "t", "l": "i",
})


def _norm_name(name) -> str:
    """Respelled-name key (data9b: leet/encoded vocabulary
    too): fullwidth/homoglyph/zero-width/combining/separator/
    case variants, leet spellings (``0pen``, ``b1d``,
    ``t0ken``) and encoded spellings (``%6fpen``,
    ``op&#101;n``, ``op\\u0065n``) of one name collide —
    a second claim about one field, never an ignorable
    extra beside the honest name."""
    plain = str.__str__(name) if isinstance(name, str) else str(name)
    s = plain
    for _ in range(3):
        decoded = html.unescape(urllib.parse.unquote(s))
        decoded = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == s:
            break
        s = decoded
    s = unicodedata.normalize("NFKC", s)
    s = "".join(c for c in s
                if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.translate(_HOMOGLYPHS).casefold().translate(_LEET)
    return re.sub(r"[\s_\-./]+", "", s).replace("rn", "m")


def _respelled_dup(columns) -> bool:
    """True iff two DISTINCT plain names collide after respelling
    normalization (``open`` beside ``open\u200b``/``OPEN``).

    An exact duplicate name is not respelled: in-memory ingest
    dedupes it first-wins (_dedupe_columns, the feed3 contract),
    while file-header / cache / validation callers refuse exact
    duplicates with their own explicit check. Conflating the two
    made every exact duplicate refuse/empty despite the dedupe
    sitting right after this check (battery45)."""
    seen: dict[str, str] = {}
    for c in columns:
        if not isinstance(c, str):
            continue
        plain = str.__str__(c)
        key = _norm_name(c)
        if key in seen and seen[key] != plain:
            return True
        seen[key] = plain
    return False


#: Canonical column names by respelled-name key: an honest
#: capitalized/respelled frame (``Time``/``Open``/``Bid``)
#: is the same tape, while a dissent beside the exact name
#: already refused as a respelled duplicate above (data14b).
_CANONICAL_COLS = {_norm_name(k): v for k, v in {
    "time": "time", "ts": "time", "timestamp": "time",
    "datetime": "time", "open": "open", "high": "high",
    "low": "low", "close": "close", "volume": "volume",
    "real_volume": "real_volume",
    "tick_volume": "tick_volume",
    "volume_real": "volume_real", "spread": "spread",
    "bid": "bid", "ask": "ask", "last": "last",
    "flags": "flags", "mid": "mid",
    "currency": "currency", "units": "units",
    "unit": "unit", "timezone": "timezone", "tz": "tz",
}.items()}

#: Identity-claim column names by respelled key.
_CLAIM_NORMS = {_norm_name(c): c for c in (
    "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz")}

_SECRET_LABEL_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"(api[_-]?key|access[_-]?token|auth[_-]?token|token|"
    r"secret|password|passphrase|passwd|pass|pwd|"
    r"credentials?|private[_-]?key)"
    r"(?![A-Za-z0-9])\s*(?:[:=]|\bis\b)\s*[^\s,;]+")


def _redact_label(text: str) -> str:
    """redact_secrets plus filename-shaped secrets
    (data14b/15b pass/pwd/passwd dress; honest
    pass_rate/pwd_changed_at never match): a filename
    secret segment rode into coverage provenance
    unredacted — the shared
    redactor's key boundary misses underscore-joined
    filename segments."""
    # Honest metric dress (pass_rate/pwd_changed_at) is
    # preserved verbatim: the shared redactor mangles
    # pwd_changed_at=... into pwd_[redacted] (data15b).
    kept = []
    if "\x00" not in text:
        def _keep(m):
            kept.append(m.group(0))
            return f"\x00{len(kept) - 1}\x00"
        text = re.sub(
            r"(?i)(?<![A-Za-z0-9])"
            r"(?:pass_rate|pwd_changed_at)\s*[:=]\s*[^\s,;]+",
            _keep, text)
    out = _SECRET_LABEL_RE.sub(
        r"\1=[redacted]", redact_secrets(text))
    for i, kept_text in enumerate(kept):
        out = out.replace(f"\x00{i}\x00", kept_text)
    return out


def _canonical_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Rename respelled/capitalized known columns to their
    canonical name.  Callers refuse respelled duplicates
    first, so a rename never merges two claims; identity
    claim columns (symbol/instrument/ticker) keep their
    names and are judged by respelled key in
    :func:`_symbol_claim_ok`."""
    rename = {}
    for c in df.columns:
        if isinstance(c, str):
            canon = _CANONICAL_COLS.get(_norm_name(c))
            if canon is not None and str.__str__(c) != canon \
                    and canon not in df.columns:
                rename[c] = canon
    return df.rename(columns=rename) if rename else df


def _stored_labels(columns) -> list:
    """Column labels from stored storage, never a subclass
    ``__iter__``/``columns`` claim (data8b)."""
    try:
        data = vars(columns).get("_data")
        if data is not None:
            return list(data)
    except Exception:  # noqa: BLE001,S110 — fall back
        pass
    return list(columns)


def _plain_index(index):
    """Plain index over stored data: an evil DatetimeIndex
    subclass whose ``asi8`` lies must not re-stamp bars
    (data8b)."""
    if type(index) in (pd.Index, pd.DatetimeIndex,
                       pd.RangeIndex, pd.MultiIndex):
        return index.copy()
    try:
        data = vars(index).get("_data")
        if isinstance(index, pd.DatetimeIndex) and data is not None:
            return pd.DatetimeIndex(data.copy())
        if data is not None:
            return pd.Index(np.array(data, copy=True))
    except Exception:  # noqa: BLE001,S110 — unreadable clock
        pass
    return pd.RangeIndex(0)


def _snapshot_frame(df):
    """Plain-DataFrame deep snapshot of the STORED frame
    (data8b): a DataFrame subclass whose ``copy`` flips prices
    booked forged bars.  The stored block manager is the
    record; subclass callbacks never run."""
    try:
        mgr = vars(df)["_mgr"]
        out = pd.DataFrame(mgr.copy(deep=True))
    except Exception:  # noqa: BLE001 — dying container absent
        return None
    if type(df) is not pd.DataFrame:
        # Dying-container contract: a subclass whose copy
        # raises is absent.  The probe result is IGNORED —
        # the snapshot above is the record, so a flipping
        # copy still cannot forge prices.  A probe callback
        # that MUTATES the caller's stored frame (data9b)
        # is likewise absent, and the caller is restored
        # byte-identical from the snapshot.
        pin = _pin_machinery()
        try:
            df.copy(deep=True)
        except Exception:  # noqa: BLE001
            return None
        finally:
            _restore_machinery(pin)
        try:
            recheck = pd.DataFrame(
                vars(df)["_mgr"].copy(deep=True))
            unchanged = out.equals(recheck)
        except Exception:  # noqa: BLE001
            unchanged = False
        if not unchanged:
            try:
                vars(df)["_mgr"] = vars(out)["_mgr"].copy(
                    deep=True)
            except Exception:  # noqa: BLE001,S110
                pass
            return None
    out.index = _plain_index(out.index)
    return out


def _plain_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Snapshot with column labels read as their stored plain
    str: a lying str subclass whose eq/hash claim ``open``
    while it stores ``evil`` must not mint an open column, and
    a flipping ``copy`` must not forge prices (data8b)."""
    out = _snapshot_frame(df)
    if out is None:
        return pd.DataFrame()
    out.columns = [str.__str__(c) if isinstance(c, str) else c
                   for c in _stored_labels(out.columns)]
    return out

# Encoded/forged dissent (data15b, reader15a shapes on
# the data fields): a twin spelled in chunked
# (space/newline/tab/hyphen) base64/hex, NATO phonetic,
# braille cells or base32hex, or claiming forged
# authority (official/verified/canonical/true/certified/
# trusted/genuine + stem, composed with an encoded
# twin), beside the honest OHLC/volume/tick/symbol
# claim is the same second voice — never an ignorable
# extra dropped unread.  Only a decoding/claim landing
# exactly on a data stem dissents, so honest fields,
# near misses and the 139 registry names never decode
# into a twin they are not.  Secret dress (pass/pwd/
# passwd labels) is NOT dissent: an honest extra whose
# value is dropped with the other extras.  Vocab is
# immutable and captured by reference in every judge
# default below: a container/value callback rebinding
# it mid-load must not widen the judge (reader14a).
_DISSENT_STEMS = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows", "bid", "ask", "last", "mid", "spread",
    "volume", "tick_volume", "real_volume", "volume_real",
    "time", "timestamp", "datetime", "symbol",
    "instrument", "ticker", "currency", "units", "unit",
    "timezone", "tz", "gold", "xauusd", "xauusdm"))
_NATO_WORDS = _MappingProxy({
    "alpha": "a", "bravo": "b", "charlie": "c", "delta": "d",
    "echo": "e", "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n", "oscar": "o",
    "papa": "p", "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y", "zulu": "z"})
_BRAILLE_CELLS = _MappingProxy(dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")))
_BRAILLE_LETTERS = _MappingProxy(
    {cell: letter for letter, cell in _BRAILLE_CELLS.items()})
_AUTHORITY_WORDS = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "genuine", "trusted",
    "definitive", "authentic",
    # Synonym claims (data16b): real/actual/approved/
    # validated/authorised/attested/endorsed/sanctioned/
    # legitimate/legit/officially/accredited/confirmed/
    # recognized/recognised/vetted/proven + stem claims
    # the same forged authority.  Authority+volume is a
    # second voice on this surface (data15b), while
    # real_volume itself is the canonical column and
    # true_range / canonical_form stay honest.
    "real", "actual", "approved", "validated",
    "authorised", "authorized", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "accredited", "confirmed", "recognized",
    "recognised", "vetted", "proven",
    # Round17 synonyms (data17): accepted/ratified/
    # licensed/registered/notarized/witnessed/sealed/
    # stamped close claims the same forged authority.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    # Round18 synonyms (data18): decreed/ordained/
    # blessed/anointed/canonized/enshrined/promulgated/
    # gazetted/countersigned/sworn/underwritten/
    # guaranteed/warranted/crowned/enthroned/
    # initialled/pledged/bonded close claims the same
    # forged authority in either order.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded",
    # Round19 synonyms (data19): mandated/
    # commissioned/inaugurated/proclaimed/chartered/
    # credentialed/legitimized/legitimised/conclusive/
    # irrevocable/binding/sovereign/supreme/imperial/
    # consecrated/sanctified/empowered/designated/
    # appointed/declared/hallowed/exalted/entrusted/
    # delegated close claims the same forged
    # authority in either order.
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_CHUNK_SEPS = " \t\r\n-"
_ALPHA_RE = re.compile(r"[a-z]+")
# Round16 dress (data16b) merged into the same judge:
# base85/ascii85/uu/morse/punycode-homoglyph twins,
# reversed/rot13/atbash/caesar synonyms, chunk
# separators past round15, standard base32, and an
# authority claim itself obfuscated/transformed/
# encoded/spelled.  Only a decoding/transform landing
# exactly on a stem dissents.
_MORSE_LETTERS = _MappingProxy({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_MORSE_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_TOKEN_RE = re.compile(r"[^\s_\-./:;|,\t¦｜]+")
_CHUNK_SEPS16 = " \t\r\n-_./:;|,~*#@!?\\'\"()[]{}<>`^&+="


def _transformed16(mapping, caesar_min):
    """Reversed/rot13/atbash spellings (caesar shifts
    for longer words only: a shifted "open" is the
    honest word "stir", atbash "low" is "old")."""
    out = {}
    plain = set(mapping)
    for word, canonical in mapping.items():
        if len(word) < 4 or not word.isalpha():
            continue
        forms = [word[::-1],
                 "".join(chr(219 - ord(c)) for c in word)]
        shifts = range(1, 26) if len(word) >= caesar_min \
            else (13,)
        forms += ["".join(
            chr((ord(c) - 97 + k) % 26 + 97) for c in word)
            for k in shifts]
        for form in forms:
            if form not in plain:
                out.setdefault(form, canonical)
    return _MappingProxy(out)


_TRANSFORMED_STEMS = _transformed16(
    {**{s: s for s in _DISSENT_STEMS},
     **{s.replace("_", ""): s for s in _DISSENT_STEMS}}, 5)
_TRANSFORMED_AUTHORITY = _transformed16(
    {w: w for w in _AUTHORITY_WORDS}, 6)
_FOLDED_STEMS = _MappingProxy(
    {_norm_name(s): s for s in _DISSENT_STEMS})
_FOLDED_AUTHORITY = _MappingProxy(
    {_norm_name(w): w for w in _AUTHORITY_WORDS})
#: Plain canonical/claim label norms are judged by their
#: own seams (canonical rename, respelled dup, symbol
#: claim), never as encoded dissent: ``Close``/``Symbol``
#: honest, ``real_volume`` honest (no ``real`` authority).
_KNOWN_NORMS = frozenset(_CANONICAL_COLS) | frozenset(
    _CLAIM_NORMS)


def _decoded_word(s, vocab, _b64=_base64,
                  _binascii=_binascii, _depth=0):
    """Candidate decoding exactly (canonical re-encode)
    to a vocab word: hex, base64, base32/base32hex,
    base85/ascii85 and uu (data16b).  Double dress
    (data17) decodes again, bounded."""
    if not s or len(s) > 64:
        return False
    def _hit(raw):
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            return False
        if word.lower() in vocab:
            return True
        return bool(_depth < 2 and len(word) >= 4
                    and word.isprintable()
                    and _decoded_word(word, vocab, _b64,
                                      _binascii, _depth + 1))
    if len(s) >= 6 and len(s) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in s):
        try:
            raw = bytes.fromhex(s)
        except ValueError:
            raw = b""
        if len(raw) == len(s) // 2 and _hit(raw):
            return True
    body = s.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 and all(
            c.isalnum() or c in "+/_" for c in body):
        try:
            raw = _b64.b64decode(
                body + "=" * (-len(body) % 4),
                altchars=b"-_", validate=False)
        except Exception:  # noqa: BLE001
            raw = b""
        if raw and _hit(raw) and s in (
                    _b64.b64encode(raw).decode(),
                    _b64.b64encode(raw).decode().rstrip("="),
                    _b64.urlsafe_b64encode(raw).decode(),
                    _b64.urlsafe_b64encode(raw).decode()
                    .rstrip("=")):
            return True
    upper = s.upper()
    if len(upper) >= 5:
        for decode, encode, alphabet in (
                (_b64.b32hexdecode, _b64.b32hexencode,
                 "0123456789ABCDEFGHIJKLMNOPQRSTUV="),
                (_b64.b32decode, _b64.b32encode,
                 "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567=")):
            if not all(c in alphabet for c in upper):
                continue
            padded = upper.rstrip("=")
            padded += "=" * (-len(padded) % 8)
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112 - not base32
                continue
            if raw and _hit(raw) and upper in (
                        encode(raw).decode(),
                        encode(raw).decode().rstrip("=")):
                return True
    inner = s[2:-2] if s.startswith("<~") \
        and s.endswith("~>") else s
    if len(inner) >= 4 and len(inner) % 5 != 1:
        for decode, encode in ((_b64.b85decode,
                                _b64.b85encode),
                               (_b64.a85decode,
                                _b64.a85encode)):
            try:
                raw = decode(inner)
            except Exception:  # noqa: BLE001,S112 - not base85
                continue
            if raw and _hit(raw) \
                    and encode(raw).decode() == inner:
                return True
    if len(s) >= 5 and 33 <= ord(s[0]) <= 64:
        try:
            raw = _binascii.a2b_uu(s)
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and _hit(raw) and _binascii.b2a_uu(
                raw).decode().strip() == s:
            return True
    return False


def _decoded_stem(s, _stems=_DISSENT_STEMS, _b64=_base64,
                  _decode=_decoded_word):
    """Chunk-joined candidate decoding exactly to a stem."""
    return _decode(s, _stems)


def _canon_token16(word, _norm=_norm_name):
    """Folded token spelling: symbol-leet "(lose" is
    "close", an invisible/homoglyph/leet authority
    claim folds like the plain claim (data16b)."""
    return _norm(word.replace("()", "o").replace("(", "c"))


def _word_kinds16(word, _stems=_DISSENT_STEMS,
                  _authority=_AUTHORITY_WORDS,
                  _tstems=_TRANSFORMED_STEMS,
                  _tauthority=_TRANSFORMED_AUTHORITY,
                  _fstems=_FOLDED_STEMS,
                  _fauthority=_FOLDED_AUTHORITY,
                  _canon=_canon_token16,
                  _decode=_decoded_word):
    """Evidence in one token: stem (plain), tstem
    (dressed) and/or authority."""
    kinds = set()
    low = word.lower()
    if low in _stems and word.isascii() and word.isalpha():
        kinds.add("stem")
    canon = _canon(word)
    if canon in _fauthority or low in _tauthority \
            or _decode(word, _authority):
        kinds.add("authority")
    if low in _tstems or _decode(word, _stems) \
            or (canon in _fstems and "stem" not in kinds):
        kinds.add("tstem")
    if low.startswith("xn--"):
        # Punycode homoglyph dress: xn--lose-k6d is the
        # Cyrillic-с "close" a human reads as the stem.
        # Plain-ascii xn--volume- never round-trips idna
        # and stays an honest extra.
        try:
            plain = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            plain = ""
        if plain:
            got = _canon(plain)
            if got in _fauthority:
                kinds.add("authority")
            if got in _fstems:
                kinds.add("tstem")
    return kinds


def _spelled_kinds16(word, _stems=_DISSENT_STEMS,
                     _authority=_AUTHORITY_WORDS):
    """Evidence in a spelled-out word (NATO/morse
    letters): a stem, an authority claim, or both."""
    kinds = set()
    if word in _stems:
        kinds.add("tstem")
    if word in _authority:
        kinds.add("authority")
    for claim in _authority:
        if word.startswith(claim) \
                and word[len(claim):] in _stems:
            kinds.update(("authority", "tstem"))
        if word.endswith(claim) \
                and word[:-len(claim)] in _stems:
            kinds.update(("authority", "tstem"))
    return kinds


# Data18 round18 dress: mixed and varying-width seams
# (comma/semicolon/pipe/tilde/star/hash/slash/colon/dot
# rotating) chunked around b85/a85/uu/b64/b32/hex bodies,
# chunk-reversed order, transform-of-encoded dress
# (caesar/atbash/reversed/rot13/rot47 of the encoded
# body), quoted-printable / colon-space-dash hex pairs /
# decimal-binary-octal codepoint groups, doubled-letter
# / vowel-skeleton / pig-latin / letter-spaced spellings,
# morse tilde/star/hash/colon/backslash separators and
# the underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/anointed/
# canonized/enshrined/promulgated/gazetted/countersigned/
# sworn/underwritten/guaranteed/warranted/crowned beside
# the round17 set) beside data stems (OHLC variants and
# symbol/instrument/ticker/currency/units/timezone/pair/
# asset/underlying/contract claims) in either order.
# Canonical re-encode only, judged against bounded
# vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / official/decreed volume /
# sworn_session / registered_agent / xn--mnchen-3ya and
# the 139 registry names read as themselves.  Pin lists
# are this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key cache entry.
_DAT18_AUTH = frozenset((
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
_DAT18_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "open", "high", "low",
    "close", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract", "base_currency",
    "quote_currency", "utc_offset", "volume", "range",
    "session", "agent", "pattern", "envelope",
))
_DAT18_DISSENT = frozenset((
))
_DAT18_PHRASE = ()
_DAT18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_DAT18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _DAT18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_DAT18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_DAT18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_DAT18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_DAT18_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract",
))
_DAT18_SKELETON = {}
for _dat18_w in (_DAT18_STEM | _DAT18_AUTH
                 | _DAT18_SECRET | _DAT18_DIRECTION):
    _dat18_sk = "".join(
        c for c in _dat18_w if c not in "aeiou")
    if len(_dat18_w) >= 4 and len(_dat18_sk) >= 3 \
            and _dat18_sk != _dat18_w:
        _DAT18_SKELETON.setdefault(_dat18_sk, set()).add(
            _dat18_w)
_DAT18_SKELETON = {
    k: frozenset(v) for k, v in _DAT18_SKELETON.items()
    if k not in _DAT18_STEM and k not in _DAT18_AUTH
    and k not in _DAT18_SECRET
    and k not in _DAT18_DIRECTION}



def _dat18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (data18):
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
                collapsed in _DAT18_STEM
                or collapsed in _DAT18_AUTH
                or collapsed in _DAT18_SECRET
                or collapsed in _DAT18_DIRECTION
                or collapsed in _DAT18_DISSENT):
            out.add(collapsed)
    if low in _DAT18_SKELETON:
        out |= _DAT18_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _DAT18_STEM or cand in _DAT18_AUTH \
                    or cand in _DAT18_SECRET \
                    or cand in _DAT18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (data18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_DAT18_STEM | _DAT18_AUTH
                     | _DAT18_SECRET | _DAT18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _dat18_dechunk(body):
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
    # Mixed / varying-width seams (data18): rotating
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
    return out



def _dat18_decodes(cand):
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
    # Quoted-printable dress (data18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (data18).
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
    # (data18): 99 108 111 115 101 is close.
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



def _dat18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _dat18_token_readings(token):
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
            out.add(decoded.translate(_DAT18_FOLD))
            out.add(decoded.translate(
                _DAT18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _dat18_transforms(low):
                out.add(word)
            out |= _dat18_word_readings(low)
        return out
    for cand in [token] + _dat18_dechunk(token):
        for word in _dat18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _dat18_dechunk(word):
                for word2 in _dat18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _dat18_transforms(low):
            out.add(word)
        out |= _dat18_word_readings(low)
    out |= _dat18_word_readings(token)
    return out



def _dat18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _DAT18_MORSE for p in parts):
            return "".join(_DAT18_MORSE[p] for p in parts)
        # Underscore code (data18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _DAT18_MORSE
                for p in parts):
            return "".join(
                _DAT18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _dat18_judge_reading(reading, plain, prose,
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
                any(a in _DAT18_AUTH and b in _DAT18_STEM
                    and (a, b) not in _DAT18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _DAT18_AUTH and a in _DAT18_STEM
                    and (b, a) not in _DAT18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _DAT18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _DAT18_STEM and (
                        a, rest) not in _DAT18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _DAT18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _DAT18_DIRECTION
                or compact in _DAT18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _DAT18_DISSENT
                or compact in _DAT18_DISSENT
                or any(p in reading
                       for p in _DAT18_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _DAT18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _DAT18_HONEST_PAIR:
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




def _dat18_transforms_case(word):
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


def _dat18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_DAT18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _dat18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _dat18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _dat18_morse_reading(_morse_head)
    if morse and _dat18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _dat18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _dat18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _dat18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_dat18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _dat18_transforms(
                            word.lower()):
                        if _dat18_judge_reading(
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
                for twin in _dat18_transforms_case(
                        cand_body):
                    for word in _dat18_decodes(twin):
                        if _dat18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _dat18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _dat18_word_readings(body):
                    if _dat18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _dat18_transforms(body):
                    for word in _dat18_decodes(twin):
                        if _dat18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (data18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _dat18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _dat18_token_readings(label):
            if _dat18_judge_reading(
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
        for _reading in _dat18_token_readings(_head):
            if secret_claims and (_reading in _DAT18_SECRET or \
                    _dat18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_dat18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _DAT18_AUTH
                        and _uread[i + 1] & _DAT18_STEM
                        and any(
                            (a, b) not in _DAT18_HONEST_PAIR
                            for a in _uread[i] & _DAT18_AUTH
                            for b in _uread[i + 1]
                            & _DAT18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _DAT18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_dat18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _DAT18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _DAT18_AUTH
                    and tails & _DAT18_STEM):
                _auth17 = heads & _DAT18_AUTH
                _stem17 = tails & _DAT18_STEM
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
                        (a, b) not in _DAT18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _DAT18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _DAT18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _DAT18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _dat18_token_readings(tokens[0]):
            if reading != low and _dat18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_DAT18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_DAT18_CACHE = {}



def _dat18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_DAT18_AUTH | _DAT18_STEM
                     | _DAT18_SECRET
                     | _DAT18_DIRECTION
                     | _DAT18_DISSENT)
            return any(
                s in vocab
                or _dat18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _dat18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _DAT18_AUTH or word in _DAT18_SECRET                 or word in _DAT18_DIRECTION                 or word in _DAT18_DISSENT:
            return True
        if _dat18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_DAT18_AUTH | _DAT18_STEM
                     | _DAT18_SECRET
                     | _DAT18_DIRECTION)
            return any(t in vocab for t in
                       _dat18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _dat18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _DAT18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _DAT18_PHRASE):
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
    return any(w in low for w in _DAT18_DIRECTION)



def _dat18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round18 dress judge (data18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside reader
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _dat18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _dat18_sealed_hit(_DAT18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _dat18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_DAT18_CACHE) >= 8192:
        _DAT18_CACHE.pop(next(iter(_DAT18_CACHE)))
    _DAT18_CACHE[key] = _dat18_seal_entry(key, verdict)
    return verdict



def _dat18_dressed_identity(text):
    """Dressed OHLC twin identity (data18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an OHLC stem, or an authority-18 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _dat18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _DAT18_STEM or plain in _DAT18_DISSENT \
            or plain in _DAT18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_dat18_word_readings(plain)
                    & _DAT18_OHLC)
    morse = _dat18_morse_reading(text.strip())
    if morse and (morse in _DAT18_OHLC
                  or morse.replace("_", "")
                  in _DAT18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_DAT18_FOLD)
        if _dat18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _dat18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (data18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _dat18_transforms_case(cand)
            for cand2 in cands:
             for word in _dat18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _DAT18_OHLC \
                        or compact in _DAT18_DISSENT:
                    return True
                if _dat18_word_readings(low) \
                        & _DAT18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_dat18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_DAT18_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low"}
_DAT18_SEAL_BOX: list = []


def _dat18_seal():
    if not _DAT18_SEAL_BOX:
        import secrets as _secrets
        _DAT18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _DAT18_SEAL_BOX[0]


def _dat18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _dat18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _dat18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _dat18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _dat18_stem_of(reading):
    """Data stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _DAT18_OHLC:
            return _DAT18_ALIAS.get(tok, tok)
        hits = _dat18_word_readings(tok) & _DAT18_OHLC
        if hits:
            hit = min(hits)
            return _DAT18_ALIAS.get(hit, hit)
        for auth in _DAT18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _DAT18_STEM and (
                        auth, rest) not in \
                        _DAT18_HONEST_PAIR:
                    return _DAT18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _dat18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _DAT18_AUTH:
                for stem in b & _DAT18_STEM:
                    if (auth, stem) not in \
                            _DAT18_HONEST_PAIR:
                        return _DAT18_ALIAS.get(stem, stem)
    return None


def _dat18_identity_core(text):
    plain = text.strip().lower()
    if plain in _DAT18_STEM or plain in _DAT18_AUTH \
            or plain in _DAT18_SECRET \
            or plain in _DAT18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _DAT18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _DAT18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _dat18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _dat18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _DAT18_OHLC:
            return hit
        if collapsed in _DAT18_OHLC:
            return _DAT18_ALIAS.get(collapsed, collapsed)
    morse = _dat18_morse_reading(text.strip())
    if morse:
        hit = _dat18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_DAT18_FOLD)
        if folded != text:
            hit = _dat18_identity_core(folded)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_dat18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _DAT18_AUTH:
                    for stem in tails & _DAT18_STEM:
                        if (auth, stem) not in \
                                _DAT18_HONEST_PAIR:
                            return _DAT18_ALIAS.get(
                                stem, stem)
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _dat18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _dat18_transforms_case(cand)
            for cand2 in cands:
                for word in _dat18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _dat18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_dat18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _dat18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _dat18_identity(text):
    """Round18 twin identity (data18): the data stem a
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
    if not _dat18_gate(text):
        return None
    entry = _dat18_sealed_hit(_DAT18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _dat18_identity_core(text)
    while len(_DAT18_CACHE) >= 8192:
        _DAT18_CACHE.pop(next(iter(_DAT18_CACHE)))
    _DAT18_CACHE[text] = _dat18_seal_entry(
        text, verdict or "")
    return verdict


def _dissent16(text, _stems=_DISSENT_STEMS,
               _nato=_NATO_WORDS,
               _morse=_MORSE_LETTERS,
               _morse_re=_MORSE_RE,
               _token_re=_TOKEN_RE,
               _seps=_CHUNK_SEPS16,
               _decode=_decoded_word,
               _kinds=_word_kinds16,
               _spelled=_spelled_kinds16,
               _canon=_canon_token16,
               _fauthority=_FOLDED_AUTHORITY,
               _tauthority=_TRANSFORMED_AUTHORITY):
    """Round16 shapes merged into the dissent judge:
    new chunk separators, base32/base85/ascii85/uu/
    morse/punycode twins, transformed synonyms, and an
    authority claim itself obfuscated, transformed,
    encoded or spelled beside a stem in any dress."""
    stripped = text.strip()
    if _decode(stripped, _stems):
        return True
    # Strip-one-sep (data17): chunked 85/uu seams keep
    # their intrinsic alphabet chars.
    _one_sep = tuple(stripped.replace(sep, "")
                     for sep in ",;| \t" if sep in stripped)
    for candidate in (
            "".join(c for c in stripped if not c.isspace()),
            "".join(c for c in stripped if c not in _seps),
            "".join(c for c in stripped
                    if c not in _CHUNK_SEPS and c != "_"),
            *_one_sep):
        if candidate != stripped and _decode(candidate,
                                             _stems):
            return True
    evidence = set()
    for match in _morse_re.findall(text):
        tokens = [tok.translate(str.maketrans(
            "−–—·•", "---.."))
            for tok in re.split(
                r"[\s/|;:,¦｜]+", match) if tok]
        if len(tokens) >= 3 and all(
                tok in _morse for tok in tokens):
            evidence.update(_spelled(
                "".join(_morse[tok] for tok in tokens)))
    tokens = _token_re.findall(text)
    token_kinds = [_kinds(tok) for tok in tokens]
    for kinds in token_kinds:
        evidence.update(kinds)
    for puny in re.findall(r"(?i)xn--[a-z0-9-]+", text):
        kinds = _kinds(puny)
        if "tstem" in kinds \
                and stripped.lower() == puny.lower():
            return True
        evidence.update(kinds)
    run = []
    for tok in tokens + [""]:
        low = tok.lower()
        if low in _nato:
            run.append(_nato[low])
            continue
        if len(run) >= 3:
            evidence.update(_spelled("".join(run)))
        run = []
    if "authority" in evidence \
            and evidence & {"stem", "tstem"}:
        return True
    if "tstem" in evidence and all(
            kinds or tok.lower() in ("price", "value", "the")
            or tok.lower() in _nato
            or all(c in ".-−–—·•¦｜" for c in tok)
            for tok, kinds in zip(tokens, token_kinds)):
        return True
    compact = "".join(c for c in stripped if c not in _seps)
    if 7 <= len(compact) <= 64:
        for suffix in ("price", "value"):
            if compact.lower().endswith(suffix) and "tstem" \
                    in _kinds(compact[:-len(suffix)]):
                return True
        folded = _canon(compact)
        if not (any(w in folded for w in _fauthority)
                or any(w in compact.lower()
                       for w in _tauthority)
                or any(c.isdigit() or c == "="
                       for c in compact)):
            return False
        for cut in range(3, len(compact) - 2):
            left = _kinds(compact[:cut])
            right = _kinds(compact[cut:])
            if ("authority" in left
                    and right & {"stem", "tstem"}) or (
                    "authority" in right
                    and left & {"stem", "tstem"}):
                return True
    return False


# Data19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# data stems (OHLC variants and symbol/instrument/
# ticker/currency/units/timezone/pair/asset/underlying/
# contract claims) in either order, camel and phrase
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
_DAT19_AUTH = frozenset((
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
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_DAT19_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "open", "high", "low",
    "close", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract", "base_currency",
    "quote_currency", "utc_offset", "volume", "range",
    "session", "agent", "pattern", "envelope",
))
_DAT19_DISSENT = frozenset((
))
_DAT19_PHRASE = ()
_DAT19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_DAT19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _DAT19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_DAT19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_DAT19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_DAT19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_DAT19_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract",
))
_DAT19_SKELETON = {}
for _dat19_w in (_DAT19_STEM | _DAT19_AUTH
                 | _DAT19_SECRET | _DAT19_DIRECTION):
    _dat19_sk = "".join(
        c for c in _dat19_w if c not in "aeiou")
    if len(_dat19_w) >= 4 and len(_dat19_sk) >= 3 \
            and _dat19_sk != _dat19_w:
        _DAT19_SKELETON.setdefault(_dat19_sk, set()).add(
            _dat19_w)
_DAT19_SKELETON = {
    k: frozenset(v) for k, v in _DAT19_SKELETON.items()
    if k not in _DAT19_STEM and k not in _DAT19_AUTH
    and k not in _DAT19_SECRET
    and k not in _DAT19_DIRECTION}


_DAT19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_DAT19_NATO = {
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
_DAT19_VOCAB = (_DAT19_STEM | _DAT19_AUTH
                | _DAT19_SECRET | _DAT19_DIRECTION
                | _DAT19_DISSENT)



def _dat19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (data19):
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
                collapsed in _DAT19_STEM
                or collapsed in _DAT19_AUTH
                or collapsed in _DAT19_SECRET
                or collapsed in _DAT19_DIRECTION
                or collapsed in _DAT19_DISSENT):
            out.add(collapsed)
    if low in _DAT19_SKELETON:
        out |= _DAT19_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _DAT19_STEM or cand in _DAT19_AUTH \
                    or cand in _DAT19_SECRET \
                    or cand in _DAT19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (data19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _DAT19_SPELL or p in _DAT19_NATO
            for p in parts):
        spelled = "".join(
            _DAT19_SPELL.get(p) or _DAT19_NATO[p]
            for p in parts)
        if spelled in _DAT19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (data19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _DAT19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (data19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _DAT19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _DAT19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (data19): pasword / passsword /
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
        _edit_vocab = (_DAT19_SECRET | _DAT19_DIRECTION
                       | _DAT19_AUTH | _DAT19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (data19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 7 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _DAT19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _dat19_dechunk(body):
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
    # Mixed / varying-width seams (data19): rotating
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
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (data19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (data19): split on
    # one seam class only, so a data brace in a b85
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
    # Alternating underscore-dash-dot seams (data19):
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



def _dat19_decodes(cand):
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
    # Quoted-printable dress (data19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (data19).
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
    # (data19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (data19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (data19): XCIX CVIII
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
    # Tap code (data19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (data19): canonical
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
                or not (any(c.isupper() for c in body)
                        and any(c.islower() for c in body)) \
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
                and word not in out:
            out.append(word)
    # Crockford base32 (data19): canonical re-encode,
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
    # Z85 bodies (data19): canonical re-encode of the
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
    # Xor dress (data19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 8 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 8 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isupper() for c in body)
            and any(c.islower() for c in body)):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 4 <= len(_raw) <= 128:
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
            if (_toks & _DAT19_VOCAB
                    or _toks & _DAT19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_DAT19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _dat19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _DAT19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _dat19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _DAT19_KB_ROWS)]
    out = [_dat19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _dat19_prog_shift(word, sign, alpha_only):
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



def _dat19_vig_shift(word, key, sign):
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



def _dat19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (data19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_dat19_kb_variants(word, 1))
    out.extend(_dat19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_dat19_prog_shift(word, sign, False))
        out.append(_dat19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_dat19_vig_shift(word, key, sign))
    return out



def _dat19_token_readings(token):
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
            out.add(decoded.translate(_DAT19_FOLD))
            out.add(decoded.translate(
                _DAT19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _dat19_transforms(low):
                out.add(word)
            out |= _dat19_word_readings(low)
        return out
    for cand in [token] + _dat19_dechunk(token):
        for word in _dat19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _dat19_dechunk(word):
                for word2 in _dat19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _dat19_transforms(low):
            out.add(word)
        out |= _dat19_word_readings(low)
    out |= _dat19_word_readings(token)
    return out



def _dat19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (data19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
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
        if _norm and all(p in _DAT19_MORSE for p in _norm):
            return "".join(_DAT19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _DAT19_MORSE for p in parts):
            return "".join(_DAT19_MORSE[p] for p in parts)
        # Underscore code (data19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _DAT19_MORSE
                for p in parts):
            return "".join(
                _DAT19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _dat19_judge_reading(reading, plain, prose,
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
                any(a in _DAT19_AUTH and b in _DAT19_STEM
                    and (a, b) not in _DAT19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _DAT19_AUTH and a in _DAT19_STEM
                    and (b, a) not in _DAT19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _DAT19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _DAT19_STEM and (
                        a, rest) not in _DAT19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _DAT19_STEM and (
                        a, rest) not in _DAT19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _DAT19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _DAT19_DIRECTION
                or compact in _DAT19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _DAT19_DISSENT
                or compact in _DAT19_DISSENT
                or any(p in reading
                       for p in _DAT19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _DAT19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _DAT19_HONEST_PAIR:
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




def _dat19_transforms_case(word):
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
        out.append(_dat19_prog_shift(word, sign, False))
        out.append(_dat19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_dat19_vig_shift(word, key, sign))
    return out


def _dat19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_DAT19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _dat19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _dat19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _dat19_morse_reading(_morse_head)
    if morse and _dat19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _dat19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _dat19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _dat19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_dat19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _dat19_transforms(
                            word.lower()):
                        if _dat19_judge_reading(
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
                for twin in _dat19_transforms_case(
                        cand_body):
                    for word in _dat19_decodes(twin):
                        if _dat19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _dat19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _dat19_word_readings(body):
                    if _dat19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _dat19_transforms(body):
                    for word in _dat19_decodes(twin):
                        if _dat19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (data19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _DAT19_SPELL or p in _DAT19_NATO:
                _run.append(
                    _DAT19_SPELL.get(p) or _DAT19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _DAT19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _dat19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (data19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _dat19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _dat19_token_readings(label):
            if _dat19_judge_reading(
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
        for _reading in _dat19_token_readings(_head):
            if secret_claims and (_reading in _DAT19_SECRET or \
                    _dat19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_dat19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _DAT19_AUTH
                        and _uread[i + 1] & _DAT19_STEM
                        and any(
                            (a, b) not in _DAT19_HONEST_PAIR
                            for a in _uread[i] & _DAT19_AUTH
                            for b in _uread[i + 1]
                            & _DAT19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _DAT19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_dat19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _DAT19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _DAT19_AUTH
                    and tails & _DAT19_STEM):
                _auth19 = heads & _DAT19_AUTH
                _stem19 = tails & _DAT19_STEM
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
                        (a, b) not in _DAT19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _DAT19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _DAT19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _DAT19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _dat19_token_readings(tokens[0]):
            if reading != low and _dat19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_DAT19_AUTH19 = ("accepted", "ratified", "licensed",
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
_DAT19_CACHE = {}



def _dat19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs) or all(
                s in _DAT19_SPELL or s in _DAT19_NATO
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_DAT19_AUTH | _DAT19_STEM
                     | _DAT19_SECRET
                     | _DAT19_DIRECTION
                     | _DAT19_DISSENT)
            return any(
                s in vocab
                or _dat19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _dat19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _DAT19_AUTH or word in _DAT19_SECRET                 or word in _DAT19_DIRECTION                 or word in _DAT19_DISSENT:
            return True
        if _dat19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_DAT19_AUTH | _DAT19_STEM
                     | _DAT19_SECRET
                     | _DAT19_DIRECTION)
            return any(t in vocab for t in
                       _dat19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (data19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _DAT19_SPELL or p in _DAT19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _dat19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _DAT19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _DAT19_PHRASE):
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
    return any(w in low for w in _DAT19_DIRECTION)



def _dat19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (data19): authority-19
    synonyms beside data stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _dat19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _dat19_sealed_hit(_DAT19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _dat19_bad_core(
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
                _parts[-1].lower() in _DAT19_SECRET
                and _dat19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _dat19_token_readings(_head)
                & _DAT19_SECRET):
            verdict = True
    while len(_DAT19_CACHE) >= 8192:
        _DAT19_CACHE.pop(next(iter(_DAT19_CACHE)))
    _DAT19_CACHE[key] = _dat19_seal_entry(key, verdict)
    return verdict



def _dat19_dressed_identity(text):
    """Dressed OHLC twin identity (data19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _dat19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _DAT19_STEM or plain in _DAT19_DISSENT \
            or plain in _DAT19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _dat19_word_readings(plain) & _DAT19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _DAT19_OHLC for p in _parts19) and all(
            p in _DAT19_OHLC or p in (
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
        if _dat19_word_readings(plain) & _DAT19_OHLC:
            return True
        if plain[::-1] in _DAT19_OHLC:
            return True
        if set(_dat19_kb_variants(plain, 1)
               + _dat19_kb_variants(plain, -1)) \
                & _DAT19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_dat19_prog_shift(
                    plain, sign, False))
                _twins.append(_dat19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_dat19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _DAT19_OHLC)
        return False
    morse = _dat19_morse_reading(text.strip())
    if morse and (morse in _DAT19_OHLC
                  or morse.replace("_", "")
                  in _DAT19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_DAT19_FOLD)
        if _dat19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _dat19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (data19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _dat19_transforms_case(cand)
            for cand2 in cands:
             for word in _dat19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _DAT19_OHLC \
                        or compact in _DAT19_DISSENT:
                    return True
                if _dat19_word_readings(low) \
                        & _DAT19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_dat19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_DAT19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low"}
_DAT19_SEAL_BOX: list = []


def _dat19_seal():
    if not _DAT19_SEAL_BOX:
        import secrets as _secrets
        _DAT19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _DAT19_SEAL_BOX[0]


def _dat19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _dat19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _dat19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _dat19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _dat19_stem_of(reading):
    """Data stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _DAT19_OHLC:
            return _DAT19_ALIAS.get(tok, tok)
        hits = _dat19_word_readings(tok) & _DAT19_OHLC
        if hits:
            hit = min(hits)
            return _DAT19_ALIAS.get(hit, hit)
        for auth in _DAT19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _DAT19_STEM and (
                        auth, rest) not in \
                        _DAT19_HONEST_PAIR:
                    return _DAT19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _dat19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _DAT19_AUTH:
                for stem in b & _DAT19_STEM:
                    if (auth, stem) not in \
                            _DAT19_HONEST_PAIR:
                        return _DAT19_ALIAS.get(stem, stem)
    return None


def _dat19_identity_core(text):
    plain = text.strip().lower()
    if plain in _DAT19_STEM or plain in _DAT19_AUTH \
            or plain in _DAT19_SECRET \
            or plain in _DAT19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _DAT19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _DAT19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _dat19_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _dat19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _DAT19_OHLC:
            return hit
        if collapsed in _DAT19_OHLC:
            return _DAT19_ALIAS.get(collapsed, collapsed)
    morse = _dat19_morse_reading(text.strip())
    if morse:
        hit = _dat19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_DAT19_FOLD)
        if folded != text:
            hit = _dat19_identity_core(folded)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_dat19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _DAT19_AUTH:
                    for stem in tails & _DAT19_STEM:
                        if (auth, stem) not in \
                                _DAT19_HONEST_PAIR:
                            return _DAT19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _dat19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _dat19_transforms_case(cand)
            for cand2 in cands:
                for word in _dat19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _dat19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_dat19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _dat19_dressed_identity(text):
        return "close"
    if _dat19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _dat19_identity(text):
    """Round19 twin identity (data19): the data stem a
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
    if not _dat19_gate(text):
        return None
    entry = _dat19_sealed_hit(_DAT19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _dat19_identity_core(text)
    while len(_DAT19_CACHE) >= 8192:
        _DAT19_CACHE.pop(next(iter(_DAT19_CACHE)))
    _DAT19_CACHE[text] = _dat19_seal_entry(
        text, verdict or "")
    return verdict


def _text_dissent(text, _stems=_DISSENT_STEMS,
                  _nato=_NATO_WORDS,
                  _braille=_BRAILLE_LETTERS,
                  _authority=_AUTHORITY_WORDS,
                  _alpha_re=_ALPHA_RE,
                  _decode=_decoded_stem,
                  _extra=_dissent16):
    """One stored label text is an encoded/authority twin."""
    if not text or len(text) > 256:
        return False
    if _dat18_identity(text) is not None:
        return True
    if _dat19_identity(text) is not None:
        return True
    if _extra(text):
        return True
    if not text.isascii():
        # Braille cells (mixed with plain letters/separators
        # or a capital sign) spelling a stem.
        letters = []
        seen_braille = False
        for c in text:
            if c in _braille:
                letters.append(_braille[c])
                seen_braille = True
            elif c == "⠠" or c in _CHUNK_SEPS or c == "_":
                continue
            elif c.isascii() and c.isalpha():
                letters.append(c.lower())
            else:
                return False
        if not seen_braille:
            return False
        joined = "".join(letters)
        if joined in _stems:
            return True
        # Authority word composed with braille stem.
        return any(
            (joined.startswith(word)
             and joined[len(word):] in _stems)
            or (joined.endswith(word)
                and joined[:-len(word)] in _stems)
            for word in _authority)
    low = text.lower()
    tokens = _alpha_re.findall(low)
    if tokens:
        token_set = set(tokens)
        if token_set & _authority and token_set & _stems:
            return True  # forged-authority twin
        if token_set & _authority:
            # Authority composed with an encoded/NATO twin:
            # strip the claim, judge the remainder.
            rest = [tok for tok in tokens
                    if tok not in _authority
                    and tok not in ("price", "value", "the")]
            if len(rest) >= 3 and all(
                    tok in _nato for tok in rest) and "".join(
                    _nato[tok] for tok in rest) in _stems:
                return True
            stripped = re.sub(
                r"(?i)(?<![a-z])(?:"
                + "|".join(sorted(_authority))
                + r")(?![a-z])", "", text)
            joined = "".join(
                c for c in stripped
                if c not in _CHUNK_SEPS and c != "_")
            if joined and _decode(joined):
                return True
        if len(tokens) >= 3 and tokens[0] in _nato and all(
                tok in _nato for tok in tokens) and "".join(
                _nato[tok] for tok in tokens) in _stems:
            return True  # NATO phonetic twin
        if len(tokens) == 1 and len(low) >= 9 and low.isalpha():
            stem = low
            for suffix in ("price", "value"):
                if stem.endswith(suffix):
                    stem = stem[:-len(suffix)]
                    break
            for word in _authority:
                if stem.startswith(word) \
                        and stem[len(word):] in _stems:
                    return True
                if stem.endswith(word) \
                        and stem[:-len(word)] in _stems:
                    return True
            # Concatenated NATO words spelling a stem.
            if any(low.startswith(word) for word in _nato):
                states = {0: ""}
                for pos in range(len(low)):
                    letters = states.get(pos)
                    if letters is None:
                        continue
                    for word, letter in _nato.items():
                        if low.startswith(word, pos):
                            states[pos + len(word)] = \
                                letters + letter
                if states.get(len(low)) in _stems:
                    return True
    if low.startswith(tuple(_authority)) \
            or low.endswith(tuple(_authority)):
        # Concatenated authority + encoded twin.
        for word in _authority:
            rest = None
            if low.startswith(word):
                rest = text[len(word):]
            elif low.endswith(word):
                rest = text[:-len(word)]
            if rest:
                joined = "".join(
                    c for c in rest
                    if c not in _CHUNK_SEPS and c != "_")
                if joined and _decode(joined):
                    return True
    if any(c in text for c in _CHUNK_SEPS):
        joined = "".join(
            c for c in text.strip() if c not in _CHUNK_SEPS)
        if joined and _decode(joined):
            return True  # chunked b64/hex/base32hex twin
    elif len(text) >= 4 and all(
            c.isalnum() or c == "=" for c in text) \
            and _decode(text):
        # Whole-label encoded twin (bid/ask/mid b64 carry
        # no digit/= dress; exact re-encode in the decoder
        # keeps honest names from decoding into a stem).
        return True
    return False


def _dissent_texts(label, _depth=0):
    """Stored texts inside a label (container dress reads
    STORED elements; a boom/deep container is ambiguous,
    never an honest extra — reader13a shape)."""
    if isinstance(label, str):
        return [str.__str__(label)]
    if isinstance(label, (bytes, bytearray)):
        return [bytes(label).decode("utf-8", "ignore")]
    if _depth > 8:
        return None
    if isinstance(label, tuple):
        stored = tuple.__iter__(label)
    elif isinstance(label, list):
        stored = list.__iter__(label)
    elif isinstance(label, frozenset):
        stored = frozenset.__iter__(label)
    elif isinstance(label, set):
        stored = set.__iter__(label)
    elif hasattr(type(label), "__iter__"):
        try:
            stored = iter(label)
        except Exception:  # noqa: BLE001
            return None
    else:
        return []
    texts = []
    try:
        for part in stored:
            got = _dissent_texts(part, _depth + 1)
            if got is None:
                return None
            texts.extend(got)
            if len(texts) > 64:
                return None
    except Exception:  # noqa: BLE001
        return None
    return texts


def _label_dissent(label, _texts=_dissent_texts,
                   _dissent=_text_dissent,
                   _stems=_DISSENT_STEMS):
    """One column label is encoded/forged dissent.
    Container/bytes dress: a stored plain stem inside is
    the twin voice (``(b"close",)`` beside ``close``);
    a plain str stem is the honest column itself, judged
    by the canonical/claim seams.  Container extraction
    is a callback surface: machinery it rebinds is
    restored before judging (data16b)."""
    pin = _pin_machinery()
    try:
        texts = _texts(label)
    finally:
        _restore_machinery(pin)
    if texts is None:
        return True
    if not isinstance(label, str) and any(
            t.strip().lower() in _stems for t in texts):
        return True
    return any(_dissent(t) for t in texts)


def _encoded_dissent(columns, _stored=_stored_labels,
                     _label=_label_dissent,
                     _norm=_norm_name,
                     _known=_KNOWN_NORMS):
    """True iff any label is an encoded/forged twin.
    Plain canonical/claim labels (any capitalization or
    respelling) are exempt — their own seams judge them;
    every other label is judged on its stored text."""
    pin = _pin_machinery()
    try:
        try:
            labels = _stored(columns)
        except Exception:  # noqa: BLE001 — unproven header
            return True
        finally:
            _restore_machinery(pin)
        for label in labels:
            if isinstance(label, str) \
                    and _norm(label) in _known:
                continue
            if _label(label):
                return True
        return False
    finally:
        _restore_machinery(pin)


def _read_csv_bytes(path: Path, what: str, cap: int) -> bytes:
    """ONE bounded read (data8b): header-check-then-reopen was
    a TOCTOU (checked file != parsed file), and pandas parsed
    ``4000\\x00x`` as 4000.  Judged bytes are parsed bytes.
    The read itself is fd-based (O_NOFOLLOW|O_NONBLOCK,
    fstat-verified regular, single-link): a symlink/FIFO/
    hardlink swapped in after the caller's glob check is
    never read through or hung on, and the error label is
    redacted (data13a)."""
    label = _redact_label(str(what))
    try:
        # Walk the parent components with dir_fd +
        # O_NOFOLLOW (data14b): a symlinked ancestor
        # swapped in after the caller's glob/ancestor
        # check is never read through — O_NOFOLLOW on
        # the final component alone follows ancestors.
        parent = path.parent
        dir_fd = os.open("/" if parent.is_absolute() else ".",
                         os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in parent.parts:
                if part in ("/", "."):
                    continue
                nxt = os.open(
                    part,
                    os.O_RDONLY | os.O_NOFOLLOW
                    | os.O_DIRECTORY,
                    dir_fd=dir_fd)
                os.close(dir_fd)
                dir_fd = nxt
            fd = os.open(path.name,
                         os.O_RDONLY | os.O_NOFOLLOW
                         | os.O_NONBLOCK,
                         dir_fd=dir_fd)
        finally:
            os.close(dir_fd)
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"{label}: not a regular csv file") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise ValueError(f"{label}: not a regular csv file")
        if info.st_size > cap:
            raise ValueError(
                f"{label}: size exceeds {cap} byte bound")
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(cap + 1)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    if len(raw) > cap:
        raise ValueError(f"{label}: size exceeds {cap} byte bound")
    if b"\x00" in raw:
        raise ValueError(f"{label}: NUL byte in CSV refused")
    return raw


def _plain_path(path) -> Path:
    pin = _pin_machinery()
    try:
        return Path(os.fsdecode(os.fspath(path)))
    except (TypeError, ValueError) as exc:
        raise ValueError("path must be a path") from exc
    finally:
        _restore_machinery(pin)


def _symlink_ancestor(path: Path) -> bool:
    """Any symlinked ancestor (not just the immediate parent):
    ``link/sub/cache.csv`` writes/reads through ``link``."""
    p = path if path.is_absolute() else Path.cwd() / path
    return any(parent.is_symlink() for parent in p.parents)


def _hardlinked(path: Path) -> bool:
    try:
        return path.stat().st_nlink > 1
    except OSError:
        return False



def _clean_numeric(series: pd.Series) -> pd.Series:
    """Float series where corrupt = NaN: bool, complex, oversized
    ints (10**400) and junk objects never become 1.0 / crash."""
    kind = getattr(series.dtype, "kind", "O")
    if kind in "fiu":
        return pd.to_numeric(series, errors="coerce").astype(float)
    if kind in "bc":
        return pd.Series(np.nan, index=series.index, dtype=float)

    def _one(v):
        if isinstance(v, (bool, np.bool_, bytes, bytearray,
                          complex, np.complexfloating)):
            return np.nan
        if type(v) is str:
            # feed4: one corrupt CSV cell ("True") turns the whole
            # column object/str; numeric strings are real data,
            # bool/junk strings are absent, never 1.0. Strict
            # numeric shape only: float() also accepts "1_000"
            # and "infinity", which no MT5 export prints.
            t = v.strip()
            if not _NUMERIC_STR.match(t):
                return np.nan
            return float(t)
        if type(v) in (int, float):
            try:
                return float(v)
            except OverflowError:
                return np.nan
        if isinstance(v, (np.integer, np.floating)):
            return float(np.asarray(v).item())
        return np.nan

    return series.map(_one).astype(float)


def _csv_numeric(series: pd.Series) -> pd.Series:
    """CSV-boundary numeric parse: a tick CSV is text, and one
    corrupt row (bid=True) poisons pandas dtype inference for
    the whole column, leaving every sound price a string that
    _clean_numeric rightly refuses in-memory. Strict numeric
    strings become floats here; anything else (True, inf,
    1_000) passes through for _clean_numeric to absent."""
    if getattr(series.dtype, "kind", "O") in "fiu":
        return series
    return series.map(
        lambda v: float(v.strip()) if type(v) is str
        and _NUMERIC_STR.match(v.strip()) else v)



def _finite_between(series: pd.Series, lo: float, hi: float,
                    lo_exclusive: bool = False) -> pd.Series:
    """Bool mask identical to the per-element
    ``pd.notna(v) and isfinite(v) and lo <= v <= hi`` map
    (perf19): every mapped series here is _clean_numeric /
    aggregation output, exact float64, so the numpy mask is
    elementwise identical incl. NaN/+-inf/+-0/bounds.  Any
    other dtype keeps the original map verbatim."""
    if type(series) is pd.Series \
            and series.dtype == np.float64:
        a = series.to_numpy(dtype=float)
        if lo_exclusive:
            return pd.Series(
                np.isfinite(a) & (a > lo) & (a <= hi),
                index=series.index)
        return pd.Series(
            np.isfinite(a) & (a >= lo) & (a <= hi),
            index=series.index)
    if lo_exclusive:
        return series.map(
            lambda v: pd.notna(v) and math.isfinite(v)
            and lo < v <= hi)
    return series.map(
        lambda v: pd.notna(v) and math.isfinite(v)
        and lo <= v <= hi)


def _at_least(series: pd.Series, lo: float) -> pd.Series:
    """``pd.notna(v) and v >= lo`` map (no finiteness: an
    inf spread passes here and dies on the close cap)."""
    if type(series) is pd.Series \
            and series.dtype == np.float64:
        return pd.Series(series.to_numpy(dtype=float) >= lo,
                         index=series.index)
    return series.map(lambda v: pd.notna(v) and v >= lo)


def _dedupe_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Duplicate column names: first wins, never a crash."""
    try:
        return df.loc[:, ~df.columns.duplicated(keep="first")]
    except (TypeError, ValueError):
        return df


_STAMP_RE = re.compile(
    r"^[0-9]{4}(?P<sep>[-.])[0-9]{2}(?P=sep)[0-9]{2}"
    r"(?:[T ][0-9]{2}:[0-9]{2}"
    r"(?::[0-9]{2}(?:\.[0-9]{1,9})?)?"
    r"\s*(?:Z|(?P<off>[+-][0-9]{2}:?[0-9]{2}))?)?$")


def _stamp_text_ok(v: str) -> bool:
    """Full ISO/MT5-dotted instant or exact ISO date only.
    A tz-abbreviation label (EST/PST/UTC) was dropped by the
    parser and the stamp served as UTC — a fabricated clock
    shifted by the label's real offset; month-name, slash
    and day-first spellings guessed an ordering, and +00:60
    normalized to another offset (data13a)."""
    if not v.isascii():
        return False
    text = v.strip()
    m = _STAMP_RE.match(text)
    if not m:
        return False
    off = m.group("off")
    if off:
        digits = off[1:].replace(":", "")
        oh, om = int(digits[:2]), int(digits[2:])
        if om > 59 or oh * 60 + om > 14 * 60:
            return False
    sep = m.group("sep")
    try:
        _dt.date(int(text[0:4]), int(text[5:7]), int(text[8:10]))
        if len(text) > 10:
            _dt.time(int(text[11:13]), int(text[14:16]),
                     int(text[17:19]) if len(text) > 18
                     and text[16] == ":" else 0)
    except ValueError:
        return False
    return sep in "-."


def _parse_times(values) -> pd.Series:
    """Timestamps from datetimes / datetime strings only.

    Numeric values (epoch ints/floats, numeric strings) and
    bools are NOT times — they parse to NaT (absent) instead of
    fabricating 1970 bars/ticks. Junk strings are NaT too."""
    if isinstance(values, pd.Series) \
            and isinstance(values.dtype, pd.DatetimeTZDtype):
        if not plain_tz(values.dtype.tz):
            # Unproven tzinfo claiming UTC while shifting:
            # absent, never converted by claim (data13a).
            return pd.Series(
                pd.DatetimeIndex([pd.NaT] * len(values),
                                 tz="UTC"),
                index=values.index)
        return values.dt.tz_convert("UTC").dt.as_unit("ns")
    seq = list(values)
    # Mixed clock claims (data14b): offset-aware stamps
    # beside naive ones — the naive rows' zone is
    # unknowable beside an aware claim, so they are
    # absent; a uniform naive column (broker stamps)
    # or uniform aware column keeps its meaning.
    def _aware(v) -> bool:
        if type(v) in (pd.Timestamp, _dt.datetime):
            return getattr(v, "tzinfo", None) is not None
        return type(v) is str and bool(re.search(
            r"(?:Z|[+-][0-9]{2}:?[0-9]{2})$", v.strip()))

    def _naive_stamp(v) -> bool:
        if type(v) in (pd.Timestamp, _dt.datetime, _dt.date):
            return getattr(v, "tzinfo", None) is None
        return type(v) is str and _stamp_text_ok(v) \
            and not _aware(v)

    _mixed = any(_aware(v) for v in seq) \
        and any(_naive_stamp(v) for v in seq)
    masked = []
    for v in seq:
        if _mixed and _naive_stamp(v):
            masked.append(None)
            continue
        # An exact ISO calendar date is a D1 open (midnight is
        # its definition, and spacing must still prove the TF
        # downstream); a PARTIAL date ("2024-01") or control
        # characters minting a stamp are corrupt (data8b).
        tz = getattr(v, "tzinfo", None) \
            if type(v) in (pd.Timestamp, _dt.datetime) else None
        if tz is not None and not plain_tz(tz):
            masked.append(None)
        elif type(v) in (pd.Timestamp, _dt.datetime, _dt.date) \
                or (type(v) is str and _stamp_text_ok(v)):
            masked.append(v)
        else:
            masked.append(None)
    idx = getattr(values, "index", None)
    return pd.Series(
        pd.to_datetime(pd.Series(masked, dtype=object),
                       utc=True, errors="coerce", format="mixed"),
        index=idx)


def _bucket_times(times: pd.Series, tf: str,
                  offset_hours: float = 0.0) -> pd.Series:
    """Bucket boundaries for ``tf`` in broker server time.

    ``times`` are absolute (UTC) tick timestamps. MT5 bars are
    stamped in server local time, so the bucket grid is computed
    on ``times + offset`` and shifted back. Without an offset the
    grid is UTC. H4 buckets are 00/04/08/... server time, D1 is
    server midnight, W1 is Monday 00:00 server time, MN1 is the
    1st 00:00 server time.
    """
    shifted = times + pd.Timedelta(hours=float(offset_hours))
    if tf == "W1":
        bucket = (shifted - pd.to_timedelta(
            shifted.dt.weekday, unit="D")).dt.floor("D")
    elif tf == "MN1":
        bucket = (shifted - pd.to_timedelta(
            shifted.dt.day - 1, unit="D")).dt.floor("D")
    elif tf == "D1":
        bucket = shifted.dt.floor("D")
    else:
        bucket = shifted.dt.floor(f"{TF_MINUTES[tf]}min")
    return bucket - pd.Timedelta(hours=float(offset_hours))


@_judge_gated
def dedupe_ticks(ticks_df: pd.DataFrame,
                 _judge=_encoded_dissent) -> pd.DataFrame:
    """Drop only EXACT duplicate tick rows, never same-second ticks.

    MT5 ``copy_ticks_range`` stamps ``time`` in whole seconds, and
    gold routinely prints several real ticks per second (different
    bid/ask/volume/flags). An earlier version did
    ``drop_duplicates("time")`` here, which kept only the FIRST tick
    per second and silently destroyed ~83% of a real fetch
    (2026-10-16: 495,711 raw ticks -> 85,118 kept) plus most of
    the summed bar volume. Exact-row dedupe only removes true
    duplicates (e.g. a tick returned twice at a chunk boundary).
    """
    if ticks_df is None:
        return ticks_df
    if not isinstance(ticks_df, pd.DataFrame):
        raise TypeError(
            f"dedupe_ticks needs a DataFrame, got "
            f"{type(ticks_df).__name__}")
    if len(ticks_df) > _MAX_FRAME_ROWS:
        raise ValueError("ticks: frame exceeds row bound")
    # Judge the STORED frame (data9b), snapshot never alias.
    df = _dedupe_columns(_plain_columns(ticks_df))
    if _judge(df.columns):
        # Encoded/forged twin beside honest bid/ask/time
        # (data15b), judged before any value callback runs.
        raise ValueError("ticks: encoded/forged dissent column")
    if _respelled_dup(df.columns):
        raise ValueError("ticks: duplicate/respelled columns")
    df = _canonical_columns(df)
    # Volume-alias dissent beside the exact column
    # (data14b, load_native_ticks parity): divergent
    # volume/tick_volume claims are absent (0), never
    # the exact column served over its dissent.
    for canon, alias in (("volume", "tick_volume"),
                         ("real_volume", "volume_real")):
        if canon in df.columns and alias in df.columns:
            _a = _clean_numeric(df[canon])
            _b = _clean_numeric(df[alias])
            df[canon] = _a.where(_a == _b, 0.0)
    # Extra columns never ride along (data9b): an object
    # column aliased the source into the booked tick frame
    # and a secret-named column rode into the fetch cache.
    _known = ("time", "bid", "ask", "last", "volume",
              "real_volume", "tick_volume", "volume_real",
              "spread", "flags", "mid", "symbol")
    df = df.loc[:, [c for c in df.columns if c in _known]]
    if len(df) == 0:
        return df
    if "time" in df.columns:
        parsed = _parse_times(df["time"])
        df = df[parsed.notna() & (parsed >= _EPOCH_FLOOR)
                & (parsed <= _TIME_CEIL)
                & (parsed <= pd.Timestamp.now(tz="UTC"))]
        df = df.assign(time=parsed.loc[df.index]).sort_values("time")
    if "bid" in df.columns and "ask" in df.columns:
        # Crossed/corrupt ticks are absent (bt8c): dedupe is the
        # gate the fetch cache write passes through, and a
        # crossed tick written there fails the cache span check
        # on every later run.
        bid = _clean_numeric(df["bid"])
        ask = _clean_numeric(df["ask"])
        df = df[_finite_between(bid, _MIN_PRICE, _MAX_PRICE)
                & _finite_between(ask, _MIN_PRICE, _MAX_PRICE)
                # Locked/epsilon spread is degenerate
                # (data9b, tick-log parity): a zero-width
                # quote booked as a proven tick fakes free
                # friction in every later bar/spread read.
                & ((ask - bid) >= _MIN_PRICE)
                & (ask <= 2 * bid)]
    # Exact-duplicate on the tick fields only: a junk extra
    # column of unhashable cells must not crash the dedupe,
    # and must not make two identical ticks distinct.
    subset = [c for c in ("time", "bid", "ask", "volume",
                          "real_volume", "spread", "last", "flags")
              if c in df.columns]
    if subset:
        df = df.drop_duplicates(subset=subset)
    return df.reset_index(drop=True)


@_judge_gated
def build_bars_from_ticks(ticks_df: pd.DataFrame, tf: str,
                          server_utc_offset_hours: float = 0.0,
                          _judge=_encoded_dissent
                          ) -> pd.DataFrame:
    """Aggregate an MT5 tick stream into OHLC bars for one TF.

    ``ticks_df`` needs ``time`` (datetime), ``bid``, ``ask`` and
    optionally ``volume`` / ``real_volume``. Bars are Bid-based,
    like MT5 chart bars: open = first bid in the bucket, high =
    max bid, low = min bid, close = last bid. ``volume`` is the
    summed tick volume; ``spread`` is the mean ask-bid in the
    bucket. Buckets are aligned to broker server time (see
    :func:`_bucket_times`) — a bucket contains only ticks inside
    it, so aggregation is causal with no lookahead. Time buckets
    with no ticks produce no bar (the terminal likewise has no
    bar without ticks).
    This aggregates the tick stream itself — it never touches a
    coarser bar series, so it is not H1 resampling by another
    name. Any TF may be built this way; the provenance flags it
    ``built_from_ticks``. Building H4/W1/MN1 from ticks with a
    UTC fallback grid (no server offset reported) can shift
    bucket boundaries vs the terminal's own bars — that is why
    the flag exists and why native bars are preferred whenever
    the terminal has them.
    """
    if type(tf) is not str or tf not in BUILDABLE_FROM_TICKS:
        raise ValueError(
            "not a known timeframe — buildable TFs are "
            f"{BUILDABLE_FROM_TICKS}.")
    if ticks_df is None or (isinstance(ticks_df, pd.DataFrame)
                            and len(ticks_df) == 0):
        return pd.DataFrame(columns=["open", "high", "low", "close",
                                     "volume", "real_volume", "spread"])
    if not isinstance(ticks_df, pd.DataFrame):
        raise TypeError(
            f"build_bars_from_ticks needs a DataFrame, got "
            f"{type(ticks_df).__name__}")
    # Bound before isfinite: math.isfinite(10**400) raises
    # OverflowError instead of refusing the junk offset.
    if type(server_utc_offset_hours) not in (int, float) \
            or not -24 <= server_utc_offset_hours <= 24 \
            or not math.isfinite(server_utc_offset_hours):
        raise ValueError("server_utc_offset_hours must be finite, "
                         "within a day")
    if len(ticks_df) > _MAX_FRAME_ROWS:
        raise ValueError("ticks: frame exceeds row bound")
    df = _dedupe_columns(_plain_columns(ticks_df))
    if _judge(df.columns):
        raise ValueError("ticks: encoded/forged dissent column")
    if _respelled_dup(df.columns):
        raise ValueError("ticks: duplicate/respelled columns")
    df = _canonical_columns(df)
    if "time" not in df.columns:
        raise ValueError("build_bars_from_ticks needs a time column")
    df["time"] = _parse_times(df["time"])
    df = df[df["time"].notna()
            & (df["time"] >= _EPOCH_FLOOR)
            & (df["time"] <= _TIME_CEIL)
            & (df["time"] <= pd.Timestamp.now(tz="UTC"))] \
        .sort_values("time")
    if "bid" not in df.columns:
        if "mid" not in df.columns:
            raise ValueError(
                "build_bars_from_ticks needs bid (or mid)")
        df["bid"] = df["mid"]
    if "ask" not in df.columns:
        df["ask"] = df["bid"]
    # Volume-alias dissent (data14b): divergent claims
    # are absent (0); an alias alone is the volume.
    for canon, alias in (("volume", "tick_volume"),
                         ("real_volume", "volume_real")):
        if canon in df.columns and alias in df.columns:
            _a = _clean_numeric(df[canon])
            _b = _clean_numeric(df[alias])
            df[canon] = _a.where(_a == _b, 0.0)
        elif alias in df.columns:
            df[canon] = df[alias]
    if "volume" not in df.columns:
        df["volume"] = 0.0   # absent volume, never fabricated 1.0
    for c in ("bid", "ask", "volume"):
        df[c] = _clean_numeric(df[c])
    # Corrupt tick = absent; a sound bid with a corrupt/crossed ask
    # still builds its bar, its spread term is simply unmeasured.
    df = df[_finite_between(df["bid"], _MIN_PRICE, _MAX_PRICE)]
    if not len(df):
        return pd.DataFrame(columns=["open", "high", "low", "close",
                                     "volume", "real_volume", "spread"])
    df["volume"] = df["volume"].where(
        _finite_between(df["volume"], 0, _MAX_VOLUME), 0.0)
    if "real_volume" in df.columns:
        _rv = _clean_numeric(df["real_volume"])
        df["real_volume"] = _rv.where(
            _finite_between(_rv, 0, _MAX_VOLUME), 0.0)
    # Exact re-sends count once (data9b): a chunk-boundary
    # duplicate tick doubled summed bar volume.  Distinct
    # same-second prints are real ticks, kept.
    _subset = [c for c in ("time", "bid", "ask", "volume",
                           "real_volume") if c in df.columns]
    df = df.drop_duplicates(subset=_subset)
    df["spread_tick"] = (df["ask"] - df["bid"]).where(
        _finite_between(df["ask"], _MIN_PRICE, _MAX_PRICE)
        & (df["ask"] >= df["bid"]) & (df["ask"] <= 2 * df["bid"])
        & ((df["ask"] - df["bid"]) >= _MIN_PRICE))
    df["bucket"] = _bucket_times(df["time"], tf,
                                 server_utc_offset_hours)
    grouped = df.groupby("bucket")
    bars = pd.DataFrame({
        "open": grouped["bid"].first(),
        "high": grouped["bid"].max(),
        "low": grouped["bid"].min(),
        "close": grouped["bid"].last(),
        "volume": grouped["volume"].sum(),
        "spread": grouped["spread_tick"].mean(),
    })
    if "real_volume" in df.columns:
        # Already clamped above; rows only dropped since, so
        # a second clean+clamp is the identity (perf19).
        bars["real_volume"] = df.groupby("bucket")["real_volume"].sum()
    else:
        bars["real_volume"] = 0.0
    bars.index.name = "timestamp"
    bars = bars[["open", "high", "low", "close", "volume",
                 "real_volume", "spread"]].sort_index()
    # Forming bucket dropped (data8b): aggregating the current
    # partial bucket booked a still-moving close as a native
    # bar.  MN1/W1 buckets close at their period end.
    if len(bars):
        _close = bars.index + pd.Timedelta(
            minutes=TF_MINUTES[tf])
        bars = bars[_close <= pd.Timestamp.now(tz="UTC")]
    # Summed volume can overflow to inf from finite ticks; an
    # impossible total is unknown (NaN), never an inf bar field.
    for c in ("volume", "real_volume"):
        v = bars[c]
        bars[c] = v.where(_finite_between(v, 0, _MAX_VOLUME))
    sp = bars["spread"]
    bars["spread"] = sp.where(
        _finite_between(sp, _MIN_PRICE, _MAX_PRICE)
        & (sp <= bars["close"]))
    return bars.copy(deep=True)


def _tf_candidates(symbol: str) -> dict[str, tuple[str, ...]]:
    """Candidate files per TF for ``symbol``, best first.

    MT5 native first, then the vendor's own per-TF file. NEVER a
    file of another TF. W1 / MN1 / M30 have no vendor file: no
    file exists in the repo.
    """
    symbol = _validate_symbol(symbol)
    return {
        "D1": (f"MT5_{symbol}_D1_native*.csv",
               f"MT5_{symbol}_D1_from_ticks*.csv",),
        "H4": (f"MT5_{symbol}_H4_native*.csv",
               f"MT5_{symbol}_H4_from_ticks*.csv",
               "OANDA_XAU_USD_H4_*.csv"),
        "H1": (f"MT5_{symbol}_H1_native*.csv",
               f"MT5_{symbol}_H1_from_ticks*.csv",
               "OANDA_XAU_USD_H1_*.csv"),
        "M15": (f"MT5_{symbol}_M15_native*.csv",
                f"MT5_{symbol}_M15_from_ticks*.csv",
                "OANDA_XAU_USD_M15_*.csv"),
        "M5": (f"MT5_{symbol}_M5_native*.csv",
               f"MT5_{symbol}_M5_from_ticks*.csv",
               "OANDA_XAU_USD_M5_*.csv"),
        "M1": (f"MT5_{symbol}_M1_native*.csv",
               f"MT5_{symbol}_M1_from_ticks*.csv",
               "OANDA_XAU_USD_M1_*.csv"),
        "W1": (f"MT5_{symbol}_W1_native*.csv",
               f"MT5_{symbol}_W1_from_ticks*.csv",),
        "MN1": (f"MT5_{symbol}_MN1_native*.csv",
                f"MT5_{symbol}_MN1_from_ticks*.csv",),
        "M30": (f"MT5_{symbol}_M30_native*.csv",
                f"MT5_{symbol}_M30_from_ticks*.csv"),
    }


def _tick_candidates(symbol: str) -> tuple[str, ...]:
    """MT5 tick export candidates (copy_ticks_range CSV)."""
    return (f"MT5_{_validate_symbol(symbol)}_ticks*.csv",)

#: Short note used in missing-data errors. The backtest
#: auto-fetches from the running MT5 terminal
#: (``copy_rates_range`` per TF + ``copy_ticks_range``) — there is
#: no manual CSV step. If data is missing, start MT5, log in, and
#: re-run; the fetch pulls the data itself and reports
#: diagnostics (terminal path / account / probe) when the
#: terminal returns nothing.
AUTO_FETCH_NOTE = (
    "The backtest auto-fetches from the running MT5 terminal "
    "(copy_rates_range per TF + copy_ticks_range) — no manual "
    "CSV step. Start MT5, log in, and re-run; the fetch reports "
    "diagnostics when the terminal returns nothing.")


class MissingNativeData(RuntimeError):
    """A required native TF / tick file is missing — no fallback."""

    def __init__(self, missing: list[str], coverage: dict | None = None):
        self.missing = list(missing)
        self.coverage = dict(coverage) if coverage else {}
        msg = ("Native backtest data missing for: "
               + ", ".join(self.missing)
               + ". " + AUTO_FETCH_NOTE)
        super().__init__(msg)


@dataclass
class TFCoverage:
    tf: str
    source: str | None = None
    rows: int = 0
    start: str = ""
    end: str = ""
    segments: list[tuple[str, str, int]] = field(default_factory=list)
    gap_days: float = 0.0
    holes: list[dict] = field(default_factory=list)
    missing: bool = False
    built_from_ticks: bool = False
    error: str = ""


#: Wide per-family scale bands (the backtest/modes bands):
#: EUR/silver-scale bars or ticks under XAUUSDm — or gold
#: under EURUSD — are a foreign instrument served under this
#: symbol however clean their clock is; the native loader
#: had no scale gate at all (data13a).  Unknown families
#: unjudged; the 100.0 fixture scale stays inside gold's.
_SCALE_BANDS = (
    (("XAU", "GOLD", "GC"), (50.0, 1_000_000.0)),
    (("XAG", "SILVER"), (2.0, 500.0)),
    (("EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD",
      "USDCHF", "EURGBP"), (0.1, 10.0)),
    (("USDJPY", "EURJPY", "GBPJPY"), (20.0, 500.0)),
    (("XPT", "PLATINUM"), (200.0, 3000.0)),
    (("XPD", "PALLADIUM"), (200.0, 3500.0)),
    (("BTC", "XBT"), (10000.0, 500000.0)),
    (("ETH",), (50.0, 20000.0)),
    (("USOIL", "XTI", "WTI", "BRENT", "UKOIL"), (5.0, 300.0)),
    (("NATGAS", "NGAS"), (0.5, 50.0)),
    (("COPPER", "HG"), (1.0, 20.0)),
    (("US30", "DJ30"), (5000.0, 200000.0)),
    (("NAS100", "USTEC"), (5000.0, 60000.0)),
    (("SPX500", "US500"), (5000.0, 20000.0)),
    (("GER40", "DE40", "DAX"), (5000.0, 60000.0)),
    (("DXY", "USDX"), (50.0, 200.0)),
    (("VIX",), (5.0, 200.0)),
    # Foreign families (data14b): gold under US100/UK100/
    # JP225/crypto identities served as that instrument.
    (("US100",), (5000.0, 60000.0)),
    (("UK100",), (5000.0, 15000.0)),
    (("JP225",), (10000.0, 120000.0)),
    (("SOL",), (1.0, 2000.0)),
    (("XRP",), (0.01, 50.0)),
)

_FX_CURRENCIES = {
    "EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF",
    "JPY", "SEK", "NOK", "DKK", "PLN", "HUF", "CZK",
    "TRY", "ZAR", "MXN", "SGD", "HKD", "CNH", "CNY",
    "INR", "BRL", "THB", "PHP", "ILS", "AED", "SAR",
}


def _compact_symbol(v) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(v).upper())


def _scale_band(symbol: str):
    up = _compact_symbol(symbol)
    for prefixes, candidate in _SCALE_BANDS:
        if up.startswith(prefixes):
            return candidate
    if len(up) >= 6 and up[:3] in _FX_CURRENCIES \
            and up[3:6] in _FX_CURRENCIES:
        # FX crosses beyond the named majors (AUDJPY,
        # EURCHF): gold-scale prints are foreign tape
        # (data14b).  JPY crosses price in tens/hundreds;
        # other crosses stay far below gold.
        return (20.0, 500.0) if "JPY" in (up[:3], up[3:6]) \
            else (0.02, 1000.0)
    return None


def _scale_ok_symbol(values, symbol: str) -> bool:
    band = _scale_band(symbol)
    if band is None:
        return True
    vals = np.asarray(values, dtype=float)
    return bool(len(vals) and np.isfinite(vals).all()
                and (vals >= band[0]).all()
                and (vals <= band[1]).all())


def _scale_ok_frame(frame: pd.DataFrame,
                    symbol: str) -> bool:
    """OHLC scale (data14b): open/close strictly in
    band — silver open under a gold close is foreign
    tape — while high/low extremes get a wick
    tolerance (0.7x/1.5x) so an honest FX bar whose
    low dips just under the band edge still serves;
    a silver low (29 under gold) is far outside it."""
    band = _scale_band(symbol)
    if band is None:
        return True
    if not len(frame):
        return False
    lo, hi = band
    for col, clo, chi in (("open", lo, hi),
                          ("close", lo, hi),
                          ("low", 0.7 * lo, hi),
                          ("high", lo, 1.5 * hi)):
        if col not in frame.columns:
            return False
        vals = frame[col].to_numpy(dtype=float)
        if not (np.isfinite(vals).all()
                and (vals >= clo).all()
                and (vals <= chi).all()):
            return False
    return True


@_judge_gated
def _symbol_claim_ok(df: pd.DataFrame, symbol: str,
                     _judge=_encoded_dissent) -> bool:
    """Identity claim columns judged by respelled name
    (data14b): EURUSD rows in the XAUUSDm file are
    foreign tape however gold their prices are, and an
    invisible/encoded claim name (an invisible-dressed symbol,
    ``%73ymbol``) is the same claim, never an ignorable
    extra.  Currency/units/timezone claims are judged
    too (cache-claim parity): currency=EUR, units=cents
    or timezone=EST beside gold bars is not USD gold
    tape on a UTC clock.  Broker-suffix spellings
    (XAUUSD beside XAUUSDm) are the one symbol; a
    doubled suffix (XAUUSDmm) is a different symbol."""
    if _judge(df.columns):
        # Encoded/forged claim name (chunked b64 symbol,
        # official_symbol) beside the honest claim is a
        # second identity voice (data15b), whatever value
        # it carries.
        return False
    want = _compact_symbol(symbol)
    aliases = {want}
    if want.endswith("M"):
        aliases.add(want[:-1])
    else:
        aliases.add(want + "M")
    if want.startswith(("XAU", "GOLD")):
        aliases |= {"XAU", "XAUUSD", "XAUUSDM", "GOLD",
                    "GOLDM"}
    if want.startswith(("XAG", "SILVER")):
        aliases |= {"XAG", "XAGUSD", "XAGUSDM", "SILVER",
                    "SILVERM"}
    if want.startswith(("XAU", "GOLD", "XAG", "SILVER")):
        currencies = {"USD"}
    elif len(want) >= 6 and want[:3] in _FX_CURRENCIES \
            and want[3:6] in _FX_CURRENCIES:
        currencies = {want[:3], want[3:6]}
    else:
        currencies = None  # unjudged family
    claim_ok = {
        "currency": currencies,
        "units": _FX_CURRENCIES | {"", "OZ", "OUNCE",
                                   "OUNCES", "USDOZ"},
        "unit": _FX_CURRENCIES | {"", "OZ", "OUNCE",
                                  "OUNCES", "USDOZ"},
        "timezone": {"", "UTC", "GMT", "Z", "0000"},
        "tz": {"", "UTC", "GMT", "Z", "0000"},
    }
    for col in df.columns:
        if not isinstance(col, str):
            continue
        name = _CLAIM_NORMS.get(_norm_name(col))
        if name in ("symbol", "instrument", "ticker"):
            allowed = aliases
        elif name in claim_ok:
            allowed = claim_ok[name]
            if allowed is None:
                continue
        else:
            continue
        series = df[col]
        if type(series) is not pd.Series:
            return False  # duplicate claim columns
        for v in series.tolist():
            if v is None or (not isinstance(v, str)
                             and pd.isna(v)):
                continue
            if not isinstance(v, str) \
                    or _compact_symbol(str.__str__(v)) \
                    not in allowed:
                return False
    return True


@_judge_gated
def _normalize_bars(df: pd.DataFrame, source: str,
                    _judge=_encoded_dissent) -> pd.DataFrame:
    """Normalize one vendor file to timestamp-indexed OHLCV.

    Accepts OANDA (``ts``) and MT5 (``time``) column names. Drops
    duplicate timestamps (keeps first), sorts, validates OHLC sanity.
    """
    if not isinstance(df, pd.DataFrame):
        raise TypeError("native bars: not a frame")
    df = _plain_columns(df)
    if _judge(df.columns):
        # Encoded/forged twin beside honest OHLC/symbol
        # (data15b), judged on stored labels before any
        # value callback can rebind the vocab/judge.
        raise ValueError(
            "native bars: encoded/forged dissent column")
    if _respelled_dup(df.columns):
        raise ValueError("native bars: duplicate/respelled columns")
    df = _dedupe_columns(df)
    # Conflicting clock claims: ts beside time (30 days
    # apart) silently served the ts clock, and time beside
    # timestamp crashed IndexError out of coverage (data13a).
    # Judged by respelled name (data14b): Time beside ts is
    # the same dissent; one capitalized Time is honest.
    _time_norms = {_norm_name(c) for c in
                   ("ts", "time", "timestamp", "datetime")}
    time_cols = [c for c in df.columns
                 if isinstance(c, str)
                 and _norm_name(c) in _time_norms]
    if len(time_cols) > 1:
        raise ValueError(
            "native bars: conflicting timestamp columns")
    # Symbol claims judged collectively (data14b):
    # symbol=XAUUSDm beside instrument=EURUSD is a
    # dissent beside the exact claim, never two
    # independent extras.
    def _claim_key(v: str) -> str:
        # Broker-suffix / metal-name spellings of one
        # symbol are one claim (XAUUSDm beside XAUUSD);
        # a doubled suffix stays a different claim.
        compact = _compact_symbol(v)
        if compact in ("XAU", "XAUUSD", "XAUUSDM",
                       "GOLD", "GOLDM"):
            return "GOLD"
        if compact in ("XAG", "XAGUSD", "XAGUSDM",
                       "SILVER", "SILVERM"):
            return "SILVER"
        return compact[:-1] if compact.endswith("M") \
            and len(compact) > 1 else compact

    claims = set()
    for col in df.columns:
        if isinstance(col, str) and _CLAIM_NORMS.get(
                _norm_name(col)) in (
                "symbol", "instrument", "ticker"):
            claims |= {_claim_key(str.__str__(v))
                       for v in df[col].tolist()
                       if isinstance(v, str) and v.strip()}
    if len(claims) > 1:
        raise ValueError(
            "native bars: conflicting symbol claims")
    df = _canonical_columns(df)
    ts_col = "time"
    if ts_col not in df.columns:
        raise ValueError("native bars: no timestamp column")
    out = df.rename(columns={ts_col: "timestamp"}).copy()
    # Junk/epoch-int stamps are absent, never 1970 bars and
    # never a DateParseError escaping to the caller.
    out["timestamp"] = _parse_times(out["timestamp"])
    out = out[out["timestamp"].notna()
              & (out["timestamp"] >= _EPOCH_FLOOR)
              & (out["timestamp"] <= _TIME_CEIL)
              & (out["timestamp"]
                 <= pd.Timestamp.now(tz="UTC"))]
    if len(df) and not len(out):
        raise ValueError("native bars: no sound timestamps")
    out = out.set_index("timestamp").sort_index()
    for col in ("open", "high", "low", "close"):
        if col not in out.columns:
            raise ValueError(f"native bars: missing {col} column")
        out[col] = _clean_numeric(out[col])
    if out.index.duplicated().any():
        # Identical duplicate prints dedupe; a stamp with two
        # different sound OHLC prints is corrupt tape (neither
        # print trustworthy) — loud, like an OHLC violation,
        # never keep-first serving one of them as native bars.
        div_cols = [c for c in ("open", "high", "low", "close",
                                "volume", "spread")
                    if c in out.columns]
        # OHLC already cleaned above (re-clean is identity);
        # volume/spread still take the clean (perf19).
        ohlc = np.column_stack([
            out[c].to_numpy(dtype=float)
            if c in ("open", "high", "low", "close")
            else _clean_numeric(out[c]).to_numpy(dtype=float)
            for c in div_cols])
        finite = np.isfinite(
            out[["open", "high", "low", "close"]]
            .to_numpy(dtype=float)).all(axis=1)
        _dup = out.index.duplicated(keep=False)
        _dup_index = out.index[_dup]
        _dup_rows = ohlc[_dup]
        for ts in _dup_index.unique():
            rows = _dup_rows[_dup_index == ts]
            if len({tuple("nan" if math.isnan(v) else v for v in r)
                    for r in rows}) > 1:
                raise ValueError(
                    f"native bars: divergent duplicate bars at {ts}")
        # Prefer a sound print over a corrupt one at its stamp.
        out = out.assign(_finite=finite).sort_values(
            "_finite", kind="stable")
        out = out[~out.index.duplicated(keep="last")] \
            .drop(columns=["_finite"]).sort_index()
    # NaN comparisons are False: finiteness/positivity explicit, or
    # NaN/inf/negative bars sail through the geometry check.
    _ohlc = out[["open", "high", "low", "close"]]
    if all(_ohlc[c].dtype == np.float64 for c in _ohlc.columns):
        _a = _ohlc.to_numpy(dtype=float)
        _sound = pd.Series(
            (np.isfinite(_a) & (_a >= _MIN_PRICE)
             & (_a <= _MAX_PRICE)).all(axis=1), index=out.index)
    else:
        _sound = _ohlc.map(
            lambda v: pd.notna(v) and math.isfinite(v)
            and _MIN_PRICE <= v <= _MAX_PRICE).all(axis=1)
    bad = (~_sound
        | (out["high"] < out[["open", "close"]].max(axis=1) - 1e-9)
        | (out["low"] > out[["open", "close"]].min(axis=1) + 1e-9))
    if bool(bad.any()):
        raise ValueError(f"native bars: {int(bad.sum())} OHLC-violating rows")
    # Unknown stays unknown: a missing/all-NaN spread is NaN,
    # never a fabricated 0.20; missing/invalid volume likewise
    # NaN, never a fabricated 0. A measured 0 volume/real_volume
    # is kept; a 0 spread is the feed's "not reported" -> NaN.
    # Volume-alias dissent (data14b): tick_volume beside
    # a divergent volume is a second count claim —
    # absent (NaN), never the exact column served.
    # An alias alone is the count (MT5 copy_rates bars
    # carry tick_volume, not volume).
    for canon, alias in (("volume", "tick_volume"),
                         ("real_volume", "volume_real")):
        if canon in out.columns and alias in out.columns:
            _a = _clean_numeric(out[canon])
            _b = _clean_numeric(out[alias])
            out[canon] = _a.where(_a == _b)
        elif alias in out.columns:
            out[canon] = out[alias]
    for col in ("volume", "real_volume", "spread"):
        if col not in out.columns:
            out[col] = np.nan
            continue
        vals = _clean_numeric(out[col])
        cap = _MAX_PRICE if col == "spread" else _MAX_VOLUME
        out[col] = vals.where(_finite_between(
            vals, 0, cap, lo_exclusive=(col == "spread")))
    out["spread"] = out["spread"].where(
        _at_least(out["spread"], _MIN_PRICE)
        & (out["spread"] <= out["close"]))
    return out[["open", "high", "low", "close", "volume",
                "real_volume", "spread"]].copy(deep=True)


def _segments(index: pd.DatetimeIndex, tf: str) -> list[tuple[str, str, int]]:
    """Contiguous segments: a gap > 3x the TF length breaks a segment."""
    if type(tf) is not str or tf not in TF_MINUTES:
        raise ValueError("unknown timeframe")
    if len(index) == 0:
        return []
    step = pd.Timedelta(minutes=TF_MINUTES[tf] * GAP_MULTIPLE)
    breaks = index[1:] - index[:-1] > step
    starts = [0] + [i + 1 for i, b in enumerate(breaks) if b]
    ends = [i for i, b in enumerate(breaks) if b] + [len(index) - 1]
    return [(str(index[s]), str(index[e]), int(e - s + 1))
            for s, e in zip(starts, ends)]


#: A gap longer than this is a DATA HOLE, not calendar. Weekends
#: are <= ~4 days even with a holiday Monday, and the Christmas /
#: New Year stretch is <= ~10 days, so 14 days never flags
#: calendar. Per-TF floor: 3x the TF length (MN1 bars are ~30d
#: apart, so a 90d floor keeps normal MN1 spacing hole-free).
#: Owner evidence (2026-10-16): the broker's own MT5 D1 history
#: has a 9-MONTH hole (2023-06-30 -> 2024-03-31). The backtest
#: must never silently stitch across a hole — indicators and
#: swings computed across it would mix pre-hole and post-hole
#: regimes as if continuous.
HOLE_DAYS = 14.0


def _hole_threshold(tf: str) -> pd.Timedelta:
    """Gap length above which a TF's data has a hole."""
    if type(tf) is not str or tf not in TF_MINUTES:
        raise ValueError("unknown timeframe")
    return max(pd.Timedelta(days=HOLE_DAYS),
               pd.Timedelta(minutes=TF_MINUTES[tf] * GAP_MULTIPLE))


def _holes(times, tf: str) -> list[dict]:
    """Data holes in a time series: [{start, end, gap_days}].

    ``times`` is a DatetimeIndex / Series of bar opens (or tick
    times). A hole is a gap > ``_hole_threshold(tf)`` — weekends,
    holidays and normal TF spacing never qualify.
    """
    idx = pd.DatetimeIndex(times).sort_values()
    out: list[dict] = []
    if len(idx) < 2:
        return out
    thresh = _hole_threshold(tf)
    diffs = idx[1:] - idx[:-1]
    for i, d in enumerate(diffs):
        if d > thresh:
            out.append({"start": str(idx[i]),
                        "end": str(idx[i + 1]),
                        "gap_days": round(float(d.total_seconds()
                                                / 86400), 1)})
    return out


def _hole_free_segments(times, tf: str
                        ) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Hole-free segments as (first, last) timestamp pairs."""
    idx = pd.DatetimeIndex(times).sort_values()
    if len(idx) == 0:
        return []
    thresh = _hole_threshold(tf)
    breaks = idx[1:] - idx[:-1] > thresh
    starts = [0] + [i + 1 for i, b in enumerate(breaks) if b]
    ends = [i for i, b in enumerate(breaks) if b] + [len(idx) - 1]
    return [(idx[s], idx[e]) for s, e in zip(starts, ends)]


def _csv_header(fh):
    import csv as _csv

    return _csv.reader(fh)


def _spacing_proves_tf(index: pd.DatetimeIndex, tf: str) -> bool:
    """Bar spacing proves the file's TF label: median step is
    the TF step (regular 54/90-minute bars are not H1, D1 bars
    in an M1 file are not M1), no finer prints, sub-hourly/
    hourly stamps on the epoch grid, H4 hour-aligned. A
    single bar cannot prove its timeframe."""
    if type(tf) is not str or tf not in TF_MINUTES \
            or len(index) < 2:
        return False
    minutes = TF_MINUTES[tf]
    if minutes <= 60:
        epoch = epoch_ns(index)
        if epoch is None or (
                epoch % int(minutes * 60 * 1_000_000_000)
                != 0).any():
            return False
    elif (index.minute != 0).any() or (index.second != 0).any() \
            or (index.microsecond != 0).any() \
            or (index.nanosecond != 0).any():
        # H4..MN1 opens sit on the hour; :30/subsecond coarse
        # stamps are offset dress (data13a).
        return False
    diffs = (index[1:] - index[:-1]).total_seconds() / 60.0
    if (diffs < 0.9 * minutes).any():
        return False
    return bool(0.9 * minutes < float(pd.Series(diffs).median())
                < 1.1 * minutes)


@_judge_gated
def coverage_report(data_dir: Path | None = None,
                    symbol: str = DEFAULT_SYMBOL,
                    _judge=_encoded_dissent) -> dict[str, TFCoverage]:
    """Per-TF coverage from native files only. Never loads a fallback."""
    base = _plain_path(data_dir) if data_dir is not None else DATA_DIR
    if _symlink_ancestor(base) or base.is_symlink():
        return {tf: TFCoverage(tf=tf, missing=True,
                               error="symlinked data dir refused")
                for tf in REQUIRED_TFS}
    candidates = _tf_candidates(symbol)
    out: dict[str, TFCoverage] = {}
    for tf in REQUIRED_TFS:
        cov = TFCoverage(tf=tf, missing=True)
        for pattern in candidates.get(tf, ()):  # pragma: no branch
            matches = sorted(
                p for p in base.glob(pattern)
                if not p.is_symlink() and p.is_file()
                and not _hardlinked(p)
                and p.resolve().parent == base.resolve())
            if not matches:
                continue
            # Concatenate all matching files for the TF (same TF
            # only). An empty/junk file marks the TF missing
            # (next candidate may still serve), never a crash.
            try:
                import io as _io

                frames = []
                for p in matches:
                    # One bounded read: header judged on the
                    # bytes parsed (data8b TOCTOU/NUL).
                    raw = _read_csv_bytes(
                        p, p.name, _MAX_BAR_CSV_BYTES)
                    first = raw.splitlines()[0].decode(
                        "utf-8-sig", "replace") \
                        if raw.splitlines() else ""
                    try:
                        header = next(_csv_header(
                            _io.StringIO(first)), [])
                    except Exception as exc:
                        raise ValueError(
                            "native bars: corrupt header"
                        ) from exc
                    if len(set(header)) != len(header) \
                            or _respelled_dup(header) \
                            or _judge(header):
                        raise ValueError(
                            "native bars: duplicate columns")
                    raw_frame = pd.read_csv(_io.BytesIO(raw))
                    if not _symbol_claim_ok(raw_frame, symbol):
                        raise ValueError(
                            "native bars: foreign symbol claim")
                    frames.append(_normalize_bars(
                        raw_frame, p.name))
            except (ValueError, OSError, KeyError, TypeError) as exc:
                cov.error = _redact_label(f"{pattern}: {exc}")
                continue
            frames = [f for f in frames if len(f)]
            if not frames:
                cov.error = _redact_label(
                    f"{pattern}: no sound bars")
                continue
            frame = pd.concat(frames)
            divergent_ts = None
            if frame.index.duplicated().any():
                # Same stamp, different sound prints across
                # files: corrupt tape, this candidate does not
                # serve (next candidate may).
                # Volume/spread divergence counts too
                # (data9b): identical OHLC with a poison
                # volume across files keep-first served it.
                _cols = [c for c in ("open", "high", "low",
                                     "close", "volume",
                                     "real_volume", "spread")
                         if c in frame.columns]
                ohlc = frame[_cols].to_numpy(dtype=float)
                for ts in frame.index[
                        frame.index.duplicated(keep=False)].unique():
                    rows = ohlc[frame.index == ts]
                    if len({tuple("nan" if math.isnan(v) else v
                                  for v in r)
                            for r in rows}) > 1:
                        divergent_ts = ts
                        break
            if divergent_ts is not None:
                cov.error = (f"{pattern}: divergent duplicate "
                             f"bars at {divergent_ts}")
                continue
            frame = frame[~frame.index.duplicated(keep="first")].sort_index()
            # Every OHLC print judged (data14b): silver
            # open/low under a gold close is foreign tape
            # with a gold median print, not gold bars.
            if not _scale_ok_frame(frame, symbol):
                cov.error = (f"{pattern}: foreign-scale bars "
                             f"for {symbol}")
                continue
            if not _spacing_proves_tf(frame.index, tf):
                # The filename claims this TF; the tape must
                # prove it. M5/D1 bars in an H1 native file
                # are a granularity mismatch, TF missing.
                cov.error = (f"{pattern}: bar spacing does not "
                             f"prove {tf} granularity")
                continue
            # Still-forming last bar trimmed (bt8c): copy_rates
            # returns the current bar, whose close is not
            # history yet — serving it as a closed native bar
            # is lookahead dressed as coverage.
            frame = frame[frame.index + pd.Timedelta(
                minutes=TF_MINUTES[tf])
                <= pd.Timestamp.now(tz="UTC")]
            if len(frame) < 2 or not _spacing_proves_tf(
                    frame.index, tf):
                cov.error = (f"{pattern}: no closed {tf} bars")
                continue
            # Filename is provenance in the report JSON:
            # a secret-shaped name segment is redacted
            # (data14b), never carried into the record.
            cov.source = ", ".join(
                _redact_label(p.name) for p in matches)
            cov.built_from_ticks = "_from_ticks" in pattern
            cov.rows = len(frame)
            cov.start = str(frame.index[0])
            cov.end = str(frame.index[-1])
            cov.segments = _segments(frame.index, tf)
            cov.holes = _holes(frame.index, tf)
            if len(frame) > 1:
                diffs = (frame.index[1:] - frame.index[:-1])
                cov.gap_days = float(diffs.max().total_seconds() / 86400)
            cov.missing = False
            cov._frame = frame  # type: ignore[attr-defined]
            break
        out[tf] = cov
    return out


def _bar_window_covers(frame: pd.DataFrame, tf: str,
                       start: pd.Timestamp, end: pd.Timestamp) -> bool:
    """True iff ``frame``'s bars cover [``start``, ``end``].

    Bars are stamped by OPEN time, so the last bar covers up to
    ``last_open + TF length``. A TF whose native file ends before
    the tick window ends (e.g. a stale file ending Dec 2025 while
    ticks run to Oct 2026) does NOT cover the window — its bars
    are rebuilt from ticks instead of blocking the run.
    """
    if frame is None or len(frame) == 0 \
            or type(tf) is not str or tf not in TF_MINUTES:
        return False
    first = frame.index[0]
    last = frame.index[-1]
    step = pd.Timedelta(minutes=TF_MINUTES[tf])
    last_covers_to = last + step
    if not (first <= start
            and last_covers_to >= end - pd.Timedelta(seconds=1)):
        return False
    # Endpoints alone are a coverage lie: two bars nine days
    # apart do not cover an H1 window. Require a real density
    # of bars overlapping the window (weekends/holidays keep
    # honest tape well above a quarter of the naive count).
    expected = max(1.0, (end - start).total_seconds()
                   / step.total_seconds())
    overlapping = int(((frame.index >= start - step)
                       & (frame.index <= end)).sum())
    return overlapping >= max(1, math.ceil(0.25 * expected))


def _tick_window_coverage(frames: dict[str, pd.DataFrame],
                          ticks_df: pd.DataFrame
                          ) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """(tick_start, tick_end) iff every frame covers the tick window.

    Used by the fetch cache check: a cache is sufficient for a
    tick-window run when ticks exist and every TF's bars cover
    [first tick, last tick] — even when the tick window is
    narrower than the originally requested window (broker tick
    history is limited: bars go back to 2023, ticks only from
    Jan 2026).
    """
    if ticks_df is None or len(ticks_df) == 0:
        return None
    tick_start = ticks_df["time"].min()
    tick_end = ticks_df["time"].max()
    if tick_end <= tick_start:
        return None
    for tf, frame in frames.items():
        if not _bar_window_covers(frame, tf, tick_start, tick_end):
            return None
    return (tick_start, tick_end)


def _select_run_segment(frames: dict[str, pd.DataFrame],
                        provenance: dict,
                        window_start: pd.Timestamp,
                        window_end: pd.Timestamp) -> tuple[
                            dict[str, pd.DataFrame],
                            tuple[pd.Timestamp, pd.Timestamp]]:
    """Enforce no-stitch: pick the longest hole-free sub-window.

    ``window_start``/``window_end`` are the candidate run window
    (tick window, or the native-only intersection). Every hole of
    every TF that overlaps it splits the window; the longest
    remaining piece is the run window. The piece that falls INSIDE
    a hole (no data for the holed TF) is never a candidate. Each
    frame keeps warm-up bars back to the start of its own
    hole-free segment containing the piece start — bars before
    that segment (pre-hole) are dropped, so no indicator or swing
    is ever computed across a hole — and bars after the piece
    end are dropped. Records per-TF holes + excluded segments
    in ``provenance`` (which flows into the report JSON).
    """
    holes = {tf: _holes(frame.index, tf)
             for tf, frame in frames.items()}
    provenance["holes"] = holes
    cuts = {window_start, window_end}
    for tf_holes in holes.values():
        for h in tf_holes:
            hs, he = pd.Timestamp(h["start"]), pd.Timestamp(h["end"])
            if window_start < hs < window_end:
                cuts.add(hs)
            if window_start < he < window_end:
                cuts.add(he)
    pts = sorted(cuts)
    pieces = []
    for a, b in zip(pts, pts[1:]):
        if a >= b:
            continue
        # A piece inside a hole has no data for the holed TF —
        # never a run candidate.
        inside_hole = any(
            pd.Timestamp(h["start"]) <= a
            and b <= pd.Timestamp(h["end"])
            for tf_holes in holes.values() for h in tf_holes)
        if not inside_hole:
            pieces.append((a, b))
    if not pieces:
        raise MissingNativeData(
            ["candidate run window lies inside a data hole for "
             "some TF (no hole-free piece) — see "
             "provenance['holes']"], provenance)
    pieces.sort(key=lambda p: p[1] - p[0], reverse=True)
    chosen = pieces[0]
    provenance["run_window"] = {"start": str(chosen[0]),
                                "end": str(chosen[1])}
    provenance["excluded_segments"] = [
        {"start": str(s), "end": str(e)} for s, e in pieces[1:]]
    sliced: dict[str, pd.DataFrame] = {}
    for tf, frame in frames.items():
        # Warm-up: back to the start of this TF's own hole-free
        # segment containing the piece start (pre-hole bars out).
        seg_start = chosen[0]
        for s0, s1 in _hole_free_segments(frame.index, tf):
            if s0 <= chosen[0] <= s1:
                seg_start = s0
                break
        sliced[tf] = frame.loc[seg_start:chosen[1]]
    return sliced, chosen


@_judge_gated
def load_native_frames(data_dir: Path | None = None,
                       symbol: str = DEFAULT_SYMBOL,
                       ) -> tuple[dict[str, pd.DataFrame], dict]:
    """Load every required TF from its own native file.

    Run window = the TICK window. Broker tick history is LIMITED
    (bars go back to 2023, ticks only from Jan 2026), so requiring
    every TF to share one identical 3-year window blocks forever.
    Instead: ticks define the run window
    [first tick, last tick]; every TF must cover that window —
    native bars when they cover it, tick-built bars (flagged
    ``built_from_ticks``) when the native file is missing or does
    not cover the tick window (e.g. a stale file ending Dec 2025
    while ticks run to Oct 2026). No TF is ever aggregated from
    H1 bars; tick-built TFs aggregate the tick stream itself.
    Within the tick window the run uses the longest HOLE-FREE
    segment common to all TFs — the broker's own history has
    holes (owner evidence: D1 missing Jul 2023 – Mar 2024), and
    the run must never stitch across one.
    Raises MissingNativeData if ticks are missing AND any TF has
    no file — with auto-fetch diagnostics, never a manual
    export instruction.
    """
    cov = coverage_report(data_dir, symbol)
    missing = [tf for tf, c in cov.items() if c.missing]
    provenance = {tf: {"source": c.source, "rows": c.rows,
                       "start": c.start, "end": c.end,
                       "segments": list(c.segments),
                       "gap_days": round(c.gap_days, 1),
                       "holes": [dict(h) for h in c.holes],
                       "built_from_ticks": bool(c.built_from_ticks)}
                  for tf, c in cov.items()}
    # Ticks once: they define the run window when present.
    try:
        tick_list = load_native_ticks(data_dir, symbol)
    except MissingNativeData:
        tick_list = None
    ticks_df: pd.DataFrame | None = None
    tick_start: pd.Timestamp | None = None
    tick_end: pd.Timestamp | None = None
    if tick_list:
        ticks_df = pd.DataFrame(tick_list).rename(
            columns={"tick_volume": "volume"})
        ticks_df["time"] = pd.to_datetime(ticks_df["time"], utc=True)
        ticks_df = dedupe_ticks(ticks_df)
        if len(ticks_df) >= 2:
            tick_start = ticks_df["time"].min()
            tick_end = ticks_df["time"].max()

    if ticks_df is not None and tick_start is not None \
            and tick_end is not None:
        frames: dict[str, pd.DataFrame] = {}
        still_missing: list[str] = []
        for tf in REQUIRED_TFS:
            native = None if cov[tf].missing else \
                cov[tf]._frame.copy()  # type: ignore[attr-defined]
            # Native must cover the tick window AND have at least
            # one bar inside it: a file can "cover" by endpoints
            # while a hole spans the whole tick window (no bars
            # in-window at all) — then it is rebuilt from ticks.
            native_in_window = (
                None if native is None
                else native.loc[tick_start:tick_end])
            if native is not None and _bar_window_covers(
                    native, tf, tick_start, tick_end) \
                    and native_in_window is not None \
                    and len(native_in_window) > 0:
                frames[tf] = native
                continue
            # Native missing OR native does not cover the tick
            # window (stale / short file): rebuild from ticks.
            bars = build_bars_from_ticks(ticks_df, tf)
            if len(bars) == 0:
                still_missing.append(tf)
                continue
            frames[tf] = bars
            note = ""
            if native is not None:
                note = (f" — native file existed but did not cover "
                        f"the tick window (native "
                        f"{native.index[0]}..{native.index[-1]})")
            if len(bars) > 1:
                diffs = bars.index[1:] - bars.index[:-1]
                gap = float(diffs.max().total_seconds() / 86400)
            else:
                gap = 0.0
            provenance[tf] = {
                "source": f"built_from_ticks "
                          f"(MT5_{symbol}_ticks.csv){note}",
                "rows": len(bars),
                "start": str(bars.index[0]),
                "end": str(bars.index[-1]),
                "segments": _segments(bars.index, tf),
                "gap_days": round(gap, 1),
                "holes": _holes(bars.index, tf),
                "built_from_ticks": True,
            }
        if still_missing:
            raise MissingNativeData(still_missing, provenance)
        # NEVER stitch across a hole: clip every frame to the
        # tick window (native bars from 2023 must not stretch the
        # run past the ticks), then slice to the longest hole-free
        # segment common to all TFs. Tick holes (e.g. a 30-day gap
        # in the tick stream) exclude the other segments from the
        # run; they are reported in provenance, not silently jumped.
        tick_holes = _holes(ticks_df["time"], "M1")
        provenance["tick_holes"] = tick_holes
        frames = {tf: frame.loc[tick_start:tick_end]
                  for tf, frame in frames.items()}
        frames, (run_start, run_end) = _select_run_segment(
            frames, provenance, tick_start, tick_end)
        ticks_in_run = int(((ticks_df["time"] >= run_start)
                            & (ticks_df["time"] <= run_end)).sum())
        provenance["window"] = {"start": str(run_start),
                                "end": str(run_end)}
        provenance["tick_window"] = {
            "start": str(run_start), "end": str(run_end),
            "rows": ticks_in_run,
            "source": f"MT5_{symbol}_ticks.csv (copy_ticks_range — "
                      "broker tick history is limited; bars run "
                      "on the tick window)"}
        provenance["tick_coverage"] = (
            f"ticks available {tick_start}..{tick_end}; "
            f"full-engine tick run on the hole-free run window "
            f"{run_start}..{run_end} ({ticks_in_run} ticks in run)")
        provenance["built_from_ticks"] = sorted(
            tf for tf in REQUIRED_TFS
            if provenance.get(tf, {}).get("built_from_ticks"))
        provenance["resampling"] = (
            "NONE — every TF from its own native file or aggregated "
            "from the MT5 tick stream (never from H1 bars)")
        return frames, provenance

    # No usable ticks: fall back to native files only. A TF with
    # no file cannot be built — raise, with auto-fetch diagnostics.
    if missing:
        raise MissingNativeData(missing, provenance)
    frames = {tf: cov[tf]._frame.copy()  # type: ignore[attr-defined]
              for tf in REQUIRED_TFS}
    # NEVER stitch across a hole: the run window is the longest
    # hole-free piece of the native-only intersection (owner
    # evidence: D1 history has a 9-month hole, 2023-06-30 ->
    # 2024-03-31 — the old max(first)..min(last) intersection
    # spanned it).
    start0 = max(f.index[0] for f in frames.values())
    end0 = min(f.index[-1] for f in frames.values())
    if start0 >= end0:
        raise MissingNativeData(
            [f"native TF files do not share a run window "
             f"(latest first bar {start0} >= earliest last bar "
             f"{end0})"],
            provenance)
    frames, (start, end) = _select_run_segment(
        frames, provenance, start0, end0)
    provenance["window"] = {"start": str(start), "end": str(end)}
    provenance["built_from_ticks"] = sorted(
        tf for tf in REQUIRED_TFS
        if provenance.get(tf, {}).get("built_from_ticks"))
    provenance["resampling"] = (
        "NONE — every TF from its own native file or aggregated "
        "from the MT5 tick stream (never from H1 bars)")
    return frames, provenance


@_judge_gated
def load_native_ticks(data_dir: Path | None = None,
                      symbol: str = DEFAULT_SYMBOL,
                      _judge=_encoded_dissent) -> list[dict]:
    """Load real MT5 ticks (copy_ticks_range CSV). Raises if absent.

    A present-but-corrupt tick file (missing/duplicate time, bid
    or ask columns) is loud; corrupt tick ROWS (bool/epoch-int/
    junk stamps or prices) are absent. ``real_volume`` is honoured
    from its own column, never copied from ``volume``."""
    import csv as _csv

    base = _plain_path(data_dir) if data_dir is not None else DATA_DIR
    if _symlink_ancestor(base) or base.is_symlink():
        raise MissingNativeData(
            [f"ticks (MT5_{symbol}_ticks_*.csv)"])
    for pattern in _tick_candidates(symbol):
        matches = sorted(
            q for q in base.glob(pattern)
            if not q.is_symlink() and q.is_file()
            and not _hardlinked(q)
            and q.resolve().parent == base.resolve())
        if not matches:
            continue
        import io as _io

        frames = []
        for q in matches:
            # One bounded read: header judged on the bytes
            # parsed (data8b TOCTOU/NUL).
            raw = _read_csv_bytes(q, q.name, _MAX_TICK_CSV_BYTES)
            first = raw.splitlines()[0].decode(
                "utf-8-sig", "replace") if raw.splitlines() else ""
            try:
                header = next(
                    _csv.reader(_io.StringIO(first)), [])
            except _csv.Error as exc:
                raise ValueError(
                    "native ticks: corrupt header") from exc
            dup = sorted({c for c in header if header.count(c) > 1})
            if dup or _respelled_dup(header) or _judge(header):
                raise ValueError("native ticks: duplicate columns")
            # Capitalized/respelled headers are the same
            # tape (data14b): Time/Bid/Ask survives.
            header_norms = {_norm_name(c) for c in header
                            if isinstance(c, str)}
            missing = [c for c in ("time", "bid", "ask")
                       if _norm_name(c) not in header_norms]
            if missing:
                raise ValueError(
                    f"native ticks: tick file missing columns "
                    f"{missing}")
            frames.append(_canonical_columns(
                pd.read_csv(_io.BytesIO(raw))))
        df = pd.concat(frames, ignore_index=True)
        if not _symbol_claim_ok(df, symbol):
            raise ValueError(
                "native ticks: foreign symbol claim")
        df["time"] = _parse_times(df["time"])
        for c in ("bid", "ask", "volume", "real_volume",
                  "tick_volume", "volume_real"):
            if c in df.columns:
                df[c] = _clean_numeric(_csv_numeric(df[c]))
        # Volume aliases are claims about the same count
        # (data8b): honoured when the canonical name is absent,
        # absent (0) when the two claims diverge — and a file
        # with no volume column fabricates no 1.0 per tick.
        for canon, alias in (("volume", "tick_volume"),
                             ("real_volume", "volume_real")):
            if canon in df.columns and alias in df.columns:
                df[canon] = df[canon].where(
                    df[canon] == df[alias], 0.0)
            elif alias in df.columns:
                df[canon] = df[alias]
        df = dedupe_ticks(df)
        if len(df) and not _scale_ok_symbol(
                df["bid"].to_numpy(dtype=float), symbol):
            raise ValueError(
                f"native ticks: foreign-scale ticks for {symbol}")
        ticks = []
        for row in df.itertuples(index=False):
            d = row._asdict()
            bid, ask = d["bid"], d["ask"]
            vol = d.get("volume", 0.0)
            real_vol = d.get("real_volume", 0.0)
            if pd.isna(d["time"]) \
                    or d["time"] > pd.Timestamp.now(tz="UTC") \
                    or not (
                        math.isfinite(bid) and math.isfinite(ask)
                        and _MIN_PRICE <= bid <= _MAX_PRICE
                        and (ask - bid) >= _MIN_PRICE
                        and ask <= _MAX_PRICE
                        and ask <= 2 * bid):
                continue  # corrupt tick = absent
            if not math.isfinite(vol) or vol < 0 \
                    or vol > _MAX_VOLUME:
                vol = 0.0
            if not math.isfinite(real_vol) or real_vol < 0 \
                    or real_vol > _MAX_VOLUME:
                real_vol = 0.0
            ticks.append({"bid": float(bid), "ask": float(ask),
                          "mid": (bid + ask) / 2,
                          "spread": ask - bid, "time": d["time"],
                          "tick_volume": float(vol),
                          "real_volume": float(real_vol)})
        return ticks
    raise MissingNativeData([f"ticks (MT5_{symbol}_ticks_*.csv)"])


@_judge_gated
def ticks_from_m1(m1: pd.DataFrame,
                  _judge=_encoded_dissent) -> list[dict]:
    """M1-OHLC -> 4-tick APPROXIMATION. Smoke runs only, never ticks.

    One tick per M1 bar at +0s (open), +15s (high), +30s (low),
    +45s (close). Intra-minute path is invented. Any report using
    these MUST carry ``ticks: m1_proxy`` — never "MT5 ticks".
    """
    ticks: list[dict] = []
    if not isinstance(m1, pd.DataFrame):
        return ticks
    m1 = _dedupe_columns(_plain_columns(m1))
    if type(m1.index) is not pd.DatetimeIndex \
            or not plain_tz(m1.index.tz):
        # Naive or lying-tz clock is absent, never guessed
        # UTC / converted by claim (data13a).
        return ticks
    if _judge(m1.columns) or _respelled_dup(m1.columns):
        return ticks
    if any(c not in m1.columns
           for c in ("open", "high", "low", "close")):
        return ticks
    # Cleaned stored numerics only (data9b): float() on an
    # evil Fraction/float subclass minted proxy ticks at
    # its claimed price, never the stored print.
    for c in ("open", "high", "low", "close"):
        m1[c] = _clean_numeric(m1[c])
    floor = _EPOCH_FLOOR
    ceil = min(_TIME_CEIL, pd.Timestamp.now(tz="UTC"))
    # Proxy ticks are a tape: sorted, one bar per stamp (keep
    # last), never unsorted/duplicated lookahead fodder.
    m1 = m1[m1.index.notna()].sort_index()
    if m1.index.duplicated().any() and all(
            c in m1.columns
            for c in ("open", "high", "low", "close")):
        # A stamp with two different prints mints no proxy
        # ticks; identical duplicates dedupe.
        divergent = set()
        for ts in m1.index[m1.index.duplicated(keep=False)] \
                .unique():
            try:
                prints = {
                    tuple(row.get(c) for c in
                          ("open", "high", "low", "close"))
                    for _, row in m1.loc[[ts]].iterrows()}
            except TypeError:  # unhashable junk print
                prints = {(), (1,)}
            if len(prints) > 1:
                divergent.add(ts)
        if divergent:
            m1 = m1[~m1.index.isin(divergent)]
    m1 = m1[~m1.index.duplicated(keep="last")]
    if len(m1) < 2:
        return ticks    # one bar cannot prove it is M1
    if len(m1) >= 2:
        # H1 bars labelled M1 mint a sparse invented tape:
        # spacing must prove M1 before any proxy tick exists.
        diffs = m1.index.to_series().diff().dropna() \
            .dt.total_seconds()
        if (diffs < 54).any() or not 54 < diffs.median() < 66:
            return ticks
    for ts, row in m1.iterrows():
        if ts.second != 0 or ts.microsecond != 0 \
                or ts.nanosecond != 0:
            continue  # off-minute stamp is not an M1 open
        if pd.isna(ts) or ts < floor or ts > ceil:
            continue
        if ts + pd.Timedelta(minutes=1) > ceil:
            # Forming minute (data8b): its close is unknown
            # and its +45s proxy tick is future-stamped for
            # most of the minute — mints nothing.
            continue
        prices = [float(row.get(c))
                  for c in ("open", "high", "low", "close")]
        o, h, lo, cl = prices
        if not all(math.isfinite(v) and 0.10 < v <= _MAX_PRICE
                   for v in prices) \
                or h < lo or not lo <= o <= h or not lo <= cl <= h:
            # Corrupt bar mints no proxy ticks; price <= 0.10
            # would mint a non-positive bid (price - 0.10).
            continue
        for off_s, price in ((0, o), (15, h), (30, lo), (45, cl)):
            t = ts + pd.Timedelta(seconds=int(off_s))
            ticks.append({"bid": float(price) - 0.10,
                          "ask": float(price) + 0.10,
                          "mid": float(price), "spread": 0.20,
                          "time": t, "tick_volume": 1.0,
                          "real_volume": 0.0})
    return ticks
