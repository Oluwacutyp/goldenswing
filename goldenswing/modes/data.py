"""Intraday data for the sub-hourly modes (yfinance, cached).

yfinance caps intraday history hard: 15m and 5m bars are limited to
the last ~60 days.  The scalp modes therefore run on a much smaller
sample than the swing mode's 2 years — MODES.md states the actual bar
counts and date ranges, and the verdicts are labelled accordingly.

Peers (silver SI=F, dollar DX-Y.NYB) are fetched at the SAME interval
as gold, so the feature layer's causal peer alignment (bar-end as-of,
see features/common.py) holds exactly: a peer bar is eligible only
once it has fully closed, and on a matched grid it closes at the same
instant as the gold bar it aligns to.
"""
from __future__ import annotations

import base64 as _b64
import codecs as _codecs
import html as _html
import os
import re
import stat
import tempfile
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote as _unquote

import pandas as pd

from ..backtest.data import (
    _BAR_SYNONYMS,
    PEER_SYMBOLS,
    REPO_ROOT,
    _claim_columns_ok,
    _read_cache_csv,
    clean_bars,
)
from ..intelligence.data import (
    epoch_ns,
    plain_numeric_dtype,
    plain_tz,
)

GOLD_SYMBOL = "GC=F"


def _no_future(df: pd.DataFrame) -> pd.DataFrame:
    """Drop bars stamped after now — a future-stamped bar in a
    backtest frame is lookahead however it got there (vendor clock
    skew, poisoned cache)."""
    if not len(df):
        return df
    if type(df.index) is not pd.DatetimeIndex:
        return df.iloc[0:0]
    if not plain_tz(df.index.tz) or df.index.hasnans:
        # A naive clock is absent, never localized by guess.
        return df.iloc[0:0]
    now = pd.Timestamp.now(tz="UTC")
    return df[df.index <= now]


def _safe_tag(tag) -> str:
    """Cache-file name only: a tag/symbol carrying path separators
    ("../../evil") must never write outside the data dir."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", str(tag))
    return cleaned.strip("._") or "cache"


_INTERVAL_RE = re.compile(r"^([0-9]+)(m|h|d)\Z")


# Full ASCII instant with an in-band offset only: date+tz,
# time-only, fullwidth digits and +99:99/+00:60 respellings
# carried a "tz clock" suffix while naming no instant (data7b).
_STAMP_RE = re.compile(
    r"^(?P<y>[0-9]{4})-(?P<mo>[0-9]{2})-(?P<d>[0-9]{2})"
    r"[T ](?P<h>[0-9]{2}):(?P<mi>[0-9]{2})"
    r"(:(?P<sec>[0-9]{2})(\.[0-9]{1,9})?)?"
    r"\s*(Z|(?P<off>[+-][0-9]{2}:?[0-9]{2}))$")


def _has_tz_clock(index) -> bool:
    """Every stamp carries an explicit timezone.  clean_bars
    localizes a naive DatetimeIndex to UTC, so checking only
    AFTER clean_bars (the old _no_future composition) served
    naive cache/fetch stamps as UTC bars — a fabricated clock.
    The raw index is judged here, before any cleaning."""
    if type(index) is pd.DatetimeIndex:
        return plain_tz(index.tz) and not index.hasnans
    if isinstance(index, pd.DatetimeIndex):
        return False  # subclass clock properties may lie
    try:
        stamps = list(index)
    except TypeError:
        return False
    if not stamps:
        return False
    for v in stamps:
        if not isinstance(v, str):
            return False
        m = _STAMP_RE.match(str.__str__(v).strip())
        if not m:
            return False
        try:
            # Impossible clock dress (99:99, 24:00, Feb 30)
            # carried a tz suffix while naming no instant
            # (feed12b).
            datetime(int(m.group("y")), int(m.group("mo")),
                     int(m.group("d")), int(m.group("h")),
                     int(m.group("mi")),
                     int(m.group("sec") or 0))
        except ValueError:
            return False
        off = m.group("off")
        if off:
            digits = off[1:].replace(":", "")
            oh, om = int(digits[:2]), int(digits[2:])
            # Real civil offsets only: -12h..+14h (feed13b).
            total = oh * 60 + om
            if om > 59 or total > (14 * 60 if off[0] == "+"
                                   else 12 * 60):
                return False
    return True


def _drop_forming(df: pd.DataFrame, interval: str) -> pd.DataFrame:
    """Drop the still-forming bar: a bar stamped at its start is
    lookahead until start + interval has passed — its close is
    not a close yet.  An interval whose length cannot be known
    has no honest forming-bar boundary: absent frame."""
    m = _INTERVAL_RE.match(interval) if type(interval) is str \
        else None
    if m is None or not len(df) \
            or type(df.index) is not pd.DatetimeIndex \
            or not plain_tz(df.index.tz):
        return df.iloc[0:0]
    unit = {"m": "minutes", "h": "hours", "d": "days"}[m.group(2)]
    count = int(m.group(1))
    if count > 31 * 24 * 60:
        # Absurd interval: no honest forming boundary, and
        # timedelta overflow crashed unnamed (data9a).
        return df.iloc[0:0]
    step = timedelta(**{unit: count})
    if step <= timedelta(0):
        return df.iloc[0:0]
    now = pd.Timestamp.now(tz="UTC")
    return df[df.index + step <= now]


def _has_symlink_ancestor(path: Path) -> bool:
    """Any symlink component, not just the immediate parent:
    linkdir/sub/cache.csv redirects the write exactly as
    linkdir/cache.csv does (modes6a)."""
    absolute = path if path.is_absolute() else Path.cwd() / path
    return path.is_symlink() or any(
        p.is_symlink() for p in absolute.parents)


# \Z, not $: "15m\n" matched under $ and split the cache
# identity from the fetch it claimed (data7b).
_INTERVAL_VOCAB = re.compile(r"^[1-9][0-9]*(?:m|h|d)\Z")
_PERIOD_VOCAB = re.compile(r"^(?:[1-9][0-9]*(?:d|mo|y)|ytd|max)\Z")


def _identity_ok(symbol, interval, period) -> bool:
    """Exact identity vocabulary: padded/respelled tokens
    (" GC=F", "15M", "60D", "0m", "15m\n", homoglyph/fullwidth
    symbols) name a different fetch than the cache tag claims
    (modes6a, data7b)."""
    return (type(symbol) is str and bool(symbol)
            and symbol.isascii()
            and symbol == symbol.strip()
            and all(ch.isprintable() and not ch.isspace()
                    for ch in symbol)
            and type(interval) is str
            and bool(_INTERVAL_VOCAB.match(interval))
            and type(period) is str
            and bool(_PERIOD_VOCAB.match(period)))


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u04bb": "h", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    # Armenian / Cherokee / Canadian / IPA twins (feed13b).
    "\u0561": "a", "\u0562": "b", "\u0581": "c", "\u0564": "d",
    "\u0565": "e", "\u0563": "g", "\u0570": "h", "\u056b": "i",
    "\u056f": "k", "\u056c": "l", "\u0574": "m", "\u0576": "n",
    "\u0585": "o", "\u057a": "p", "\u0580": "r", "\u057d": "s",
    "\u057f": "t", "\u0578": "u", "\u057e": "v", "\u056d": "x",
    "\u0575": "y", "\u0566": "z",
    "\u13aa": "a", "\u13cf": "b", "\u13df": "c", "\u13a0": "d",
    "\u13a1": "e", "\u13ac": "e", "\u13bb": "h", "\u13a5": "i", "\u13e6": "k",
    "\u13de": "l", "\u13b7": "m", "\u13c1": "n", "\u13be": "o",
    "\u13e2": "p", "\u13d2": "r", "\u13cd": "s", "\u13d6": "t",
    "\u13a4": "u", "\u13a9": "y",
    "\u140a": "a", "\u1401": "e", "\u1403": "i", "\u1405": "o",
    "\u0251": "a", "\u025b": "e", "\u0259": "e", "\u026a": "i",
    "\u0131": "i", "\u0254": "o", "\u00f8": "o", "\u0275": "o",
    "\u028a": "u", "\u0283": "s", "\u0292": "z", "\u0261": "g",
    "\u0142": "l", "\u014b": "n", "\u028b": "v", "\u028c": "v",
    # Small-capital twins ("ᴏᴘᴇɴ", data11a).
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
})


_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
    "@": "a", "$": "s", "!": "i"})


def _fold_header(name) -> str:
    if isinstance(name, bytes):
        plain = name.decode("utf-8", "replace")
    elif isinstance(name, tuple):
        # Tuple-nested label (data12a), as backtest.data.
        parts = [_fold_header(p) for p in name]
        for part in parts:
            if part in _BAR_SYNONYMS or part in {
                    "open", "hlgh", "low", "close", "volume",
                    "spread", "bld", "ask"}:
                return part
        return "".join(parts)
    elif isinstance(name, str):
        plain = str.__str__(name)
    else:
        plain = ""
    for _ in range(8):
        nxt = _unquote(_html.unescape(plain))
        nxt = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(r"\\x([0-9a-fA-F]{2})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(r"\\U([0-9a-fA-F]{8})",
                     lambda m: chr(int(m.group(1), 16))
                     if int(m.group(1), 16) < 0x110000
                     else m.group(0), nxt)
        nxt = re.sub(r"%u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(
            r"=([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16))
            if chr(int(m.group(1), 16)).isalpha() else m.group(0),
            nxt)
        if nxt == plain:
            break
        plain = nxt
    folded = unicodedata.normalize("NFKD", plain)
    folded = "".join(c for c in folded
                     if unicodedata.category(c)
                     not in ("Cf", "Cc", "Cs", "Mn", "Me")
                     and not unicodedata.combining(c))
    folded = folded.strip().translate(_CONFUSABLES).casefold(
        ).translate(_CONFUSABLES).translate(
        _LEET).replace("i", "l")
    # Separator/quote/bracket dressing is one identity
    # ("o.p.e.n", "'open'", "[open]" beside "open", data10a).
    folded = re.sub(r"[\s_\-./:;|\"'()\[\]{}=]+", "", folded)
    # Encoded twins are one identity too (feed11b): a base64,
    # reversed or rot13 spelling of a bar name beside the plain
    # column is ambiguous tape, never an extra column to ignore.
    _known = {"open", "hlgh", "low", "close", "volume",
              "spread", "bld", "ask"} | set(_BAR_SYNONYMS)
    if folded in _known:
        return folded
    # Wrapper/nested vocabulary (data12a), as backtest.data.
    tokens = [t for t in re.split(r"[^0-9A-Za-z]+", plain) if t]
    if len(tokens) > 1:
        folded_tokens = [_fold_header(t) for t in tokens]
        wrapper = {"data", "bar", "bars", "candle", "candles",
                   "ohlc", "ohlcv", "quote", "payload",
                   "record", "row", "xauusd", "xau", "gold",
                   "usd", "eur", "value", "prlce", "prlnt"}
        canonical = {"open", "hlgh", "low", "close",
                     "volume", "spread", "bld", "ask"}
        identities = [_BAR_SYNONYMS.get(t, t)
                      for t in folded_tokens
                      if (t in _BAR_SYNONYMS or t in canonical)
                      and t != "prlce"]
        if len(identities) == 1 and all(
                t in wrapper or t in _BAR_SYNONYMS
                or t in canonical for t in folded_tokens):
            return identities[0]
    _atbash = folded.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba")) if folded.isalpha() else ""
    for cand in (folded[::-1], _atbash,
                 _codecs.decode(folded, "rot_13")
                 if folded.isalpha() else ""):
        cand = cand.replace("i", "l")
        if cand in _known:
            return cand
    raw = plain.strip()
    if re.fullmatch(r"[0-9a-fA-F]{4,}", raw) \
            and len(raw) % 2 == 0:
        try:
            cand = bytes.fromhex(raw).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            cand = ""
        cand = cand.casefold().replace("i", "l")
        if cand in _known:
            return cand
    if re.fullmatch(r"[A-Z2-7]+={0,6}", raw) and len(raw) >= 7:
        # Base32 twin (feed12b): N5YGK3Q= is "open" beside open.
        # Honest pin_bar/token_count/session_* carry separators
        # or lowercase and never reach this decode.
        try:
            decoded = _b64.b32decode(
                raw + "=" * (-len(raw) % 8)).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            decoded = ""
        if decoded.isalpha():
            cand = decoded.casefold().replace("i", "l")
            if cand in _known:
                return cand
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", raw) \
            and len(raw) >= 4:
        try:
            decoded = _b64.b64decode(
                raw + "=" * (-len(raw) % 4),
                validate=False).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            decoded = ""
        if decoded.isalpha():
            cand = decoded.casefold().replace("i", "l")
            if cand in _known:
                return cand
    return folded


def _numeric_ohlcv(df: pd.DataFrame) -> bool:
    """OHLCV columns are real numeric dtypes: bool/string columns
    would be coerced by clean_bars into fabricated prices.
    Duplicate/respelled headers (open + Open, Cyrillic-"оpen",
    fullwidth) are ambiguous — which column is the price is
    not ours to guess.  A DataFrame subclass whose columns/
    getitem claim sound prices over stored junk is absent."""
    if type(df) is not pd.DataFrame \
            or type(df.columns) is not pd.Index:
        return False
    names = [(str.__str__(c).lower() if isinstance(c, str) else None)
             for c in df.columns]
    if len(set(names)) != len(names):
        return False
    # Synonym/plural/mangled twins are one identity too
    # (data11a, backtest.data._BAR_SYNONYMS).
    folded = [_BAR_SYNONYMS.get(_fold_header(c),
                                _fold_header(c))
              for c in df.columns]
    if len(set(folded)) != len(folded):
        return False
    cols = {str.__str__(c).lower(): c for c in df.columns
            if isinstance(c, str)}
    def _plain_numeric(col) -> bool:
        # Plain numpy numeric only: masked/nullable extension
        # dtypes (Float64 with pd.NA) report kind "f" while
        # dressing absence as a price column (modes7a), and
        # float16/longdouble/category/sparse/custom dress
        # re-prices or claims values (data8a).
        return plain_numeric_dtype(
            df[cols[col]].dtype, nullable=False)

    return all(c in cols and _plain_numeric(c)
               for c in ("open", "high", "low", "close")) and all(
        _plain_numeric(c) for c in ("volume",) if c in cols)


def _spacing_proves_interval(df: pd.DataFrame,
                             interval: str) -> bool:
    """Bar spacing proves the requested interval: median step
    is the interval step, no finer prints, stamps on the
    epoch grid. D1 bars in a 15m cache/fetch are a
    granularity mismatch served as requested."""
    m = _INTERVAL_RE.match(interval) if type(interval) is str \
        else None
    if m is None or len(df) < 2 \
            or type(df.index) is not pd.DatetimeIndex \
            or not plain_tz(df.index.tz):
        return False
    minutes = int(m.group(1)) * {"m": 1, "h": 60, "d": 1440}[
        m.group(2)]
    if minutes <= 0 or minutes > 31 * 24 * 60:
        return False
    if minutes <= 60:
        epoch = epoch_ns(df.index)
        if epoch is None:
            return False
        epoch_s = epoch // 1_000_000_000
        if (epoch_s % (minutes * 60) != 0).any():
            return False
    elif minutes % 60 == 0 and (
            (df.index.minute != 0).any()
            or (df.index.second != 0).any()
            or (df.index.microsecond != 0).any()
            or (df.index.nanosecond != 0).any()):
        # Coarse opens sit on the hour; :30/subsecond daily
        # stamps are offset dress (data13a).
        return False
    diffs = df.index.to_series().diff().dropna() \
        .dt.total_seconds() / 60.0
    if (diffs < 0.9 * minutes).any():
        return False
    # Interior hole beyond calendar: two clusters split by a
    # 30-day gap have the interval median step and are not
    # the claimed window's tape (data10a; MTF hole doctrine).
    if diffs.max() > 14 * 24 * 60:
        return False
    if len(df) < 10:
        return bool(diffs.min() <= 1.1 * minutes)
    return bool(0.9 * minutes < diffs.median() < 1.1 * minutes)


#: Plausible modern price scale per known symbol.  A cache or
#: fetch carrying EURUSD-scale (1.08) or silver-scale (30) bars
#: under GC=F is a foreign instrument served as gold, however
#: clean its spacing/clock are (modes9c).  Unknown symbols carry
#: no scale claim here.
_SYMBOL_SCALE = {"GC=F": (50.0, 1_000_000.0),
                "SI=F": (5.0, 1_000.0),
                "DX-Y.NYB": (20.0, 1_000.0),
                # Foreign families (data12a): gold bars under
                # an FX/oil/index/stock symbol served and
                # cached as that instrument's history.
                "EURUSD=X": (0.1, 10.0), "GBPUSD=X": (0.1, 10.0),
                "AUDUSD=X": (0.1, 10.0), "NZDUSD=X": (0.1, 10.0),
                "USDCAD=X": (0.1, 10.0), "USDCHF=X": (0.1, 10.0),
                "USDJPY=X": (20.0, 500.0), "JPY=X": (20.0, 500.0),
                "EURJPY=X": (20.0, 500.0),
                "GBPJPY=X": (20.0, 500.0),
                "CL=F": (5.0, 300.0), "BZ=F": (5.0, 300.0),
                "NG=F": (0.5, 50.0), "HG=F": (1.0, 20.0),
                "PL=F": (200.0, 3000.0), "PA=F": (200.0, 3500.0),
                "ES=F": (5000.0, 20000.0),
                "NQ=F": (5000.0, 60000.0),
                "YM=F": (5000.0, 200000.0),
                "RTY=F": (500.0, 10000.0),
                "^GSPC": (5000.0, 20000.0),
                "^DJI": (5000.0, 200000.0),
                "^IXIC": (5000.0, 60000.0),
                "^RUT": (500.0, 10000.0), "^TNX": (0.1, 20.0),
                "BTC-USD": (10000.0, 500000.0),
                "ETH-USD": (50.0, 20000.0),
                "SOL-USD": (1.0, 2000.0),
                "XRP-USD": (0.01, 50.0),
                "AAPL": (5.0, 2000.0), "MSFT": (5.0, 2000.0),
                "NVDA": (5.0, 2000.0), "TSLA": (5.0, 2000.0),
                "AMZN": (5.0, 2000.0), "META": (5.0, 2000.0)}


def _scale_ok(df: pd.DataFrame, symbol) -> bool:
    band = _SYMBOL_SCALE.get(symbol) \
        if type(symbol) is str else None
    if band is None:
        return True
    try:
        # Every bar, not the median: a bimodal tape (half EURUSD,
        # half gold) has a gold median and is still a foreign
        # instrument spliced into the mode (modes10b).
        seen = False
        for col in ("open", "high", "low", "close"):
            if col not in df.columns:
                if col == "close":
                    return False
                continue
            values = df[col].to_numpy(dtype=float)
            finite = values[pd.notna(values)]
            if not len(finite):
                return False
            seen = True
            if not bool(((finite >= band[0])
                         & (finite <= band[1])).all()):
                return False
        return seen
    except (TypeError, ValueError, AttributeError, KeyError):
        return False


def fetch_intraday(symbol: str, interval: str, period: str,
                   cache_path: Path) -> pd.DataFrame | None:
    """Fetch one symbol at one interval; None on any failure (modes
    degrade the same way the RS peers do — missing data is data)."""
    try:
        if not _identity_ok(symbol, interval, period):
            return None
        cache_path = Path(cache_path)
        if _has_symlink_ancestor(cache_path) or cache_path.is_dir() \
                or (cache_path.exists()
                    and not cache_path.is_file()):
            # A symlinked ancestor redirects the cache write
            # outside the data dir; a FIFO/device at the cache
            # path is not a cache file to replace (modes6a).
            return None
        import yfinance as yf

        raw = yf.download(symbol, period=period, interval=interval,
                          auto_adjust=False, progress=False, threads=False)
        if raw is None or type(raw) is not pd.DataFrame \
                or len(raw) == 0:
            return None
        if type(raw.columns) is pd.MultiIndex:
            if raw.columns.nlevels != 2:
                return None
            # Ticker level is an identity claim: a foreign
            # ticker's columns at this symbol's scale served
            # as this symbol's fetch (data13a).
            tickers = list(raw.columns.get_level_values(1))
            if not all(type(t) is str for t in tickers) \
                    or set(tickers) != {symbol}:
                return None
            labels = list(raw.columns.get_level_values(0))
        elif type(raw.columns) is pd.Index:
            labels = list(raw.columns)
        else:
            return None  # subclass columns claim their labels
        if not all(isinstance(c, str) for c in labels):
            return None
        raw = raw.copy(deep=True)
        raw.columns = [str.__str__(c).lower() for c in labels]
        if not _numeric_ohlcv(raw) or not _has_tz_clock(raw.index):
            return None
        df = _drop_forming(_no_future(clean_bars(raw)), interval)
        if len(df) <= 100 or not _scale_ok(df, symbol) \
                or not _spacing_proves_interval(df, interval):
            # Wrong-granularity or truncated fetch: a 2-bar
            # frame read "available" and poisoned the cache;
            # the cache path already demands >100 bars (data7b).
            return None
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        if _has_symlink_ancestor(cache_path):
            return None
        # Unpredictable temp + atomic replace: a planted
        # "<cache>.tmp" symlink is never written through, and a
        # partial write never replaces a complete cache.
        fd, tmp = tempfile.mkstemp(dir=cache_path.parent,
                                   prefix=cache_path.name + ".",
                                   suffix=".tmp")
        try:
            # Write through the mkstemp fd, never by reopening
            # the temp name: a symlink swapped onto it between
            # close and to_csv(path) redirected the write onto
            # a victim file and left the cache itself a symlink
            # (data9a; backtest.data fixed this shape in bt8a).
            with os.fdopen(fd, "w", encoding="utf-8",
                           newline="") as fh:
                df.copy(deep=True).to_csv(fh)
                fh.flush()
                written = os.fstat(fh.fileno())
            tmp_stat = os.lstat(tmp)
            if not stat.S_ISREG(tmp_stat.st_mode) \
                    or tmp_stat.st_nlink != 1 \
                    or (tmp_stat.st_dev, tmp_stat.st_ino) != \
                    (written.st_dev, written.st_ino) \
                    or _has_symlink_ancestor(cache_path):
                os.unlink(tmp)
                return None
            os.replace(tmp, cache_path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return df
    except Exception:
        return None


def _load_cached(cache_path: Path,
                 interval: str | None = None,
                 symbol: str | None = None) -> pd.DataFrame | None:
    cache_path = Path(cache_path)
    if _has_symlink_ancestor(cache_path) \
            or not cache_path.is_file():
        return None
    try:
        raw = _read_cache_csv(cache_path)
        if symbol is not None \
                and not _claim_columns_ok(raw, symbol):
            return None
        if not _numeric_ohlcv(raw) or not _has_tz_clock(raw.index):
            return None
        df = _no_future(clean_bars(raw))
        if symbol is not None and not _scale_ok(df, symbol):
            return None  # foreign-scale bars under this symbol
        if interval is not None:
            df = _drop_forming(df, interval)
            if not _spacing_proves_interval(df, interval):
                return None  # cache contents belie its filename
        if len(df) > 100:
            return df
    except Exception:
        pass
    return None


def load_intraday(symbol: str, interval: str, period: str, tag: str,
                  refresh: bool = False) -> pd.DataFrame | None:
    """Load (cache-first) ``symbol`` at ``interval``; ``tag`` names
    the cache file (e.g. GCF_M15_60d)."""
    if not isinstance(refresh, bool):
        # refresh="false" / 1 used to read as no-refresh silently.
        raise ValueError(  # noqa: TRY004 - config refusal shape
                "refresh must be bool")
    if not _identity_ok(symbol, interval, period):
        raise ValueError(
            "symbol/interval/period must be exact identity tokens")
    if type(tag) is not str or not tag or tag != _safe_tag(tag):
        # Sanitizing here would alias distinct tags ("a/b", "a_b")
        # onto one cache file — one symbol reading another's bars.
        raise ValueError("cache tag must be a safe token")
    if tag != _tag(symbol, interval, period):
        # Cache identity: the tag must name THIS symbol/interval/
        # period — a peer reading gold's cache file is wrong bars
        # under a right-looking name.
        raise ValueError(
            "cache tag does not identify symbol/interval/period")
    cache_path = REPO_ROOT / "data" / f"{tag}.csv"
    if not refresh:
        df = _load_cached(cache_path, interval, symbol=symbol)
        if df is not None:
            return df
    return fetch_intraday(symbol, interval, period, cache_path)


_KNOWN_SYMBOLS = {"GC=F": "GCF", "SI=F": "SILVER",
                  "DX-Y.NYB": "DOLLAR"}
_KNOWN_INTERVALS = {"1h": "1H", "15m": "15M", "5m": "5M"}


def _encode_component(text: str) -> str:
    """Injective safe-token encoding: alphanumerics pass, ``_``
    doubles, anything else becomes ``_x<hex>_`` — distinct inputs
    can never sanitize onto one cache file."""
    out = []
    for ch in text:
        if ch.isascii() and ch.isalnum():
            out.append(ch)
        elif ch == "_":
            out.append("__")
        else:
            out.append(f"_x{ord(ch):x}_")
    return "".join(out) or "_empty_"


def _tag(symbol: str, interval: str, period: str) -> str:
    """Cache identity for (symbol, interval, period), injective.

    The legacy readable tag is kept only for the exact known
    triples the modes fetch (GCF_15M_60d ...).  Everything else is
    length-prefixed encoded, because the old sanitizing tag
    aliased distinct identities onto one file: symbol "GCF" read
    GC=F's cache, "SILVER" read SI=F's, interval "15M" read
    "15m"'s, and "GC/F" / "GC_F" (likewise "60/d" / "60_d")
    collided."""
    if not all(type(v) is str and v
               for v in (symbol, interval, period)):
        raise ValueError(
            "symbol/interval/period must be non-empty str")
    if symbol in _KNOWN_SYMBOLS and interval in _KNOWN_INTERVALS \
            and period.isascii() and period.isalnum():
        return (f"{_KNOWN_SYMBOLS[symbol]}_"
                f"{_KNOWN_INTERVALS[interval]}_{period}")
    parts = [_encode_component(v) for v in (symbol, interval, period)]
    return "ENC_" + "_".join(f"{len(part)}-{part}" for part in parts)


def load_mode_universe(interval: str, period: str,
                       refresh: bool = False):
    """(gold_df, peers) for one mode timeframe.

    Gold is mandatory (RuntimeError if unavailable — a mode without
    its instrument is not a mode).  Peers degrade to None, exactly as
    in the swing pipeline.
    """
    if not isinstance(refresh, bool):
        raise ValueError(  # noqa: TRY004 - config refusal shape
                "refresh must be bool")
    gold = load_intraday(GOLD_SYMBOL, interval, period,
                         _tag(GOLD_SYMBOL, interval, period),
                         refresh=refresh)
    if gold is None or len(gold) == 0:
        raise RuntimeError(
            f"gold {interval} data unavailable — mode cannot run")
    peers = {}
    for name, symbol in PEER_SYMBOLS.items():
        peer = load_intraday(symbol, interval, period,
                             _tag(symbol, interval, period),
                             refresh=refresh)
        # A peer frame disjoint from gold's window aligns to
        # nothing; serving it reads "available" in the report
        # while every RS read is absent (modes6a).  A token
        # overlap (one shared bar of hundreds) is the same lie
        # with a fig leaf: at least half of gold's bars must
        # have a peer bar inside gold's window (data7b).
        if peer is gold:
            # The gold frame itself served as its own peer is
            # fabricated RS evidence (modes7a).
            peer = None
        if peer is not None and len(peer) and len(gold) \
                and type(peer.index) is pd.DatetimeIndex \
                and type(gold.index) is pd.DatetimeIndex:
            inside = int(((peer.index >= gold.index[0])
                          & (peer.index <= gold.index[-1])).sum())
            if inside * 2 < len(gold):
                peer = None
        peers[name] = peer
    return gold, peers
