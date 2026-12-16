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

import os
import re
import tempfile
from datetime import timedelta
from pathlib import Path

import pandas as pd

from ..backtest.data import (
    PEER_SYMBOLS,
    REPO_ROOT,
    _read_cache_csv,
    clean_bars,
)

GOLD_SYMBOL = "GC=F"


def _no_future(df: pd.DataFrame) -> pd.DataFrame:
    """Drop bars stamped after now — a future-stamped bar in a
    backtest frame is lookahead however it got there (vendor clock
    skew, poisoned cache)."""
    if not len(df) or not isinstance(df.index, pd.DatetimeIndex):
        return df
    if df.index.tz is None or df.index.hasnans:
        # A naive clock is absent, never localized by guess.
        return df.iloc[0:0]
    now = pd.Timestamp.now(tz="UTC")
    return df[df.index <= now]


def _safe_tag(tag) -> str:
    """Cache-file name only: a tag/symbol carrying path separators
    ("../../evil") must never write outside the data dir."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", str(tag))
    return cleaned.strip("._") or "cache"


_TZ_SUFFIX = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$")
_INTERVAL_RE = re.compile(r"^(\d+)(m|h|d)$")


def _has_tz_clock(index) -> bool:
    """Every stamp carries an explicit timezone.  clean_bars
    localizes a naive DatetimeIndex to UTC, so checking only
    AFTER clean_bars (the old _no_future composition) served
    naive cache/fetch stamps as UTC bars — a fabricated clock.
    The raw index is judged here, before any cleaning."""
    if isinstance(index, pd.DatetimeIndex):
        return index.tz is not None and not index.hasnans
    try:
        stamps = list(index)
    except TypeError:
        return False
    return bool(stamps) and all(
        isinstance(v, str) and _TZ_SUFFIX.search(v.strip())
        for v in stamps)


def _drop_forming(df: pd.DataFrame, interval: str) -> pd.DataFrame:
    """Drop the still-forming bar: a bar stamped at its start is
    lookahead until start + interval has passed — its close is
    not a close yet.  An interval whose length cannot be known
    has no honest forming-bar boundary: absent frame."""
    m = _INTERVAL_RE.match(interval) if isinstance(interval, str) \
        else None
    if m is None or not len(df):
        return df.iloc[0:0]
    unit = {"m": "minutes", "h": "hours", "d": "days"}[m.group(2)]
    step = timedelta(**{unit: int(m.group(1))})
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


_INTERVAL_VOCAB = re.compile(r"^[1-9][0-9]*(?:m|h|d)$")
_PERIOD_VOCAB = re.compile(r"^(?:[1-9][0-9]*(?:d|mo|y)|ytd|max)$")


def _identity_ok(symbol, interval, period) -> bool:
    """Exact identity vocabulary: padded/respelled tokens
    (" GC=F", "15M", "60D", "0m") name a different fetch than
    the cache tag claims (modes6a)."""
    return (type(symbol) is str and bool(symbol)
            and symbol == symbol.strip()
            and all(ch.isprintable() and not ch.isspace()
                    for ch in symbol)
            and type(interval) is str
            and bool(_INTERVAL_VOCAB.match(interval))
            and type(period) is str
            and bool(_PERIOD_VOCAB.match(period)))


def _numeric_ohlcv(df: pd.DataFrame) -> bool:
    """OHLCV columns are real numeric dtypes: bool/string columns
    would be coerced by clean_bars into fabricated prices.
    Duplicate/respelled headers (open + Open) are ambiguous —
    which column is the price is not ours to guess."""
    names = [(str.__str__(c).lower() if isinstance(c, str) else None)
             for c in df.columns]
    if len(set(names)) != len(names):
        return False
    cols = {str.__str__(c).lower(): c for c in df.columns
            if isinstance(c, str)}
    return all(c in cols and df[cols[c]].dtype.kind in "fiu"
               for c in ("open", "high", "low", "close")) and all(
        df[cols[c]].dtype.kind in "fiu"
        for c in ("volume",) if c in cols)


def _spacing_proves_interval(df: pd.DataFrame,
                             interval: str) -> bool:
    """Bar spacing proves the requested interval: median step
    is the interval step, no finer prints, stamps on the
    epoch grid. D1 bars in a 15m cache/fetch are a
    granularity mismatch served as requested."""
    m = _INTERVAL_RE.match(interval) if type(interval) is str \
        else None
    if m is None or len(df) < 2 \
            or not isinstance(df.index, pd.DatetimeIndex):
        return False
    minutes = int(m.group(1)) * {"m": 1, "h": 60, "d": 1440}[
        m.group(2)]
    if minutes <= 0:
        return False
    if minutes <= 60:
        epoch_s = df.index.asi8 // 1_000_000_000
        if (epoch_s % (minutes * 60) != 0).any():
            return False
    diffs = df.index.to_series().diff().dropna() \
        .dt.total_seconds() / 60.0
    if (diffs < 0.9 * minutes).any():
        return False
    if len(df) < 10:
        return bool(diffs.min() <= 1.1 * minutes)
    return bool(0.9 * minutes < diffs.median() < 1.1 * minutes)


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
        if raw is None or len(raw) == 0:
            return None
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)
        raw = raw.rename(columns=str.lower)
        if not _numeric_ohlcv(raw) or not _has_tz_clock(raw.index):
            return None
        df = _drop_forming(_no_future(clean_bars(raw)), interval)
        if len(df) == 0 or not _spacing_proves_interval(
                df, interval):
            return None  # wrong-granularity fetch, never cached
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
            os.close(fd)
            df.to_csv(tmp)
            if _has_symlink_ancestor(cache_path):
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
                 interval: str | None = None) -> pd.DataFrame | None:
    cache_path = Path(cache_path)
    if _has_symlink_ancestor(cache_path) \
            or not cache_path.is_file():
        return None
    try:
        raw = _read_cache_csv(cache_path)
        if not _numeric_ohlcv(raw) or not _has_tz_clock(raw.index):
            return None
        df = _no_future(clean_bars(raw))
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
                f"refresh must be bool, got {refresh!r}")
    if not _identity_ok(symbol, interval, period):
        raise ValueError(
            f"symbol/interval/period must be exact identity "
            f"tokens, got {(symbol, interval, period)!r}")
    if type(tag) is not str or not tag or tag != _safe_tag(tag):
        # Sanitizing here would alias distinct tags ("a/b", "a_b")
        # onto one cache file — one symbol reading another's bars.
        raise ValueError(f"cache tag must be a safe token, got {tag!r}")
    if tag != _tag(symbol, interval, period):
        # Cache identity: the tag must name THIS symbol/interval/
        # period — a peer reading gold's cache file is wrong bars
        # under a right-looking name.
        raise ValueError(
            f"cache tag {tag!r} does not identify "
            f"{symbol!r}/{interval!r}/{period!r} "
            f"(expected {_tag(symbol, interval, period)!r})")
    cache_path = REPO_ROOT / "data" / f"{tag}.csv"
    if not refresh:
        df = _load_cached(cache_path, interval)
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
            f"symbol/interval/period must be non-empty str, got "
            f"{(symbol, interval, period)!r}")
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
                f"refresh must be bool, got {refresh!r}")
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
        # while every RS read is absent (modes6a).
        if peer is not None and len(peer) and len(gold) \
                and isinstance(peer.index, pd.DatetimeIndex) \
                and isinstance(gold.index, pd.DatetimeIndex) \
                and (peer.index[-1] < gold.index[0]
                     or peer.index[0] > gold.index[-1]):
            peer = None
        peers[name] = peer
    return gold, peers
