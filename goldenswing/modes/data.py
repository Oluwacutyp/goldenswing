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
from pathlib import Path

import pandas as pd

from ..backtest.data import PEER_SYMBOLS, REPO_ROOT, clean_bars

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


def _numeric_ohlcv(df: pd.DataFrame) -> bool:
    """OHLCV columns are real numeric dtypes: bool/string columns
    would be coerced by clean_bars into fabricated prices."""
    cols = {str(c).lower(): c for c in df.columns}
    return all(c in cols and df[cols[c]].dtype.kind in "fiu"
               for c in ("open", "high", "low", "close")) and all(
        df[cols[c]].dtype.kind in "fiu"
        for c in ("volume",) if c in cols)


def fetch_intraday(symbol: str, interval: str, period: str,
                   cache_path: Path) -> pd.DataFrame | None:
    """Fetch one symbol at one interval; None on any failure (modes
    degrade the same way the RS peers do — missing data is data)."""
    try:
        if not all(isinstance(v, str) and v.strip()
                   for v in (symbol, interval, period)):
            return None
        cache_path = Path(cache_path)
        if cache_path.is_symlink() or cache_path.is_dir():
            return None
        import yfinance as yf

        raw = yf.download(symbol, period=period, interval=interval,
                          auto_adjust=False, progress=False, threads=False)
        if raw is None or len(raw) == 0:
            return None
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)
        raw = raw.rename(columns=str.lower)
        if not _numeric_ohlcv(raw):
            return None
        df = _no_future(clean_bars(raw))
        if len(df) == 0:
            return None
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        if cache_path.is_symlink():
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
            if cache_path.is_symlink():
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


def _load_cached(cache_path: Path) -> pd.DataFrame | None:
    if cache_path.is_symlink() or not cache_path.is_file():
        return None
    try:
        raw = pd.read_csv(cache_path, index_col=0)
        if not _numeric_ohlcv(raw):
            return None
        df = _no_future(clean_bars(raw))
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
    if not all(isinstance(v, str) and v.strip()
               for v in (symbol, interval, period)):
        raise ValueError(
            f"symbol/interval/period must be non-empty str, got "
            f"{(symbol, interval, period)!r}")
    if not isinstance(tag, str) or not tag or tag != _safe_tag(tag):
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
        df = _load_cached(cache_path)
        if df is not None:
            return df
    return fetch_intraday(symbol, interval, period, cache_path)


def _tag(symbol: str, interval: str, period: str) -> str:
    sym = {"GC=F": "GCF", "SI=F": "SILVER", "DX-Y.NYB": "DOLLAR"}.get(
        symbol, _safe_tag(symbol))
    return _safe_tag(f"{sym}_{str(interval).upper()}_{period}")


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
        peers[name] = load_intraday(symbol, interval, period,
                                    _tag(symbol, interval, period),
                                    refresh=refresh)
    return gold, peers
