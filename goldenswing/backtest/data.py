"""XAUUSD H1 data via GC=F (COMEX front-month gold futures) on yfinance.

Fetches 2 years of hourly bars once and caches them as CSV under the
repo's ``data/`` directory (git-ignored).  GC=F is a futures proxy for
spot XAUUSD — spreads/rolls differ slightly from a spot feed.

When the cache is absent and yfinance is unavailable (or the fetch
fails), the loader falls back to the vendored OANDA spot feed
(``data/OANDA_XAU_USD_H1_20241001_20261012.csv``, shipped with the
repo) — same shape, recorded in ``df.attrs["feed"]``.  The vendored
feed is NEVER written into the GCF cache path: spot bars must not
be mislabelled as futures.
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
from pathlib import Path

import numpy as np
import pandas as pd

from ..intelligence.data import sound_bars

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE = REPO_ROOT / "data" / "GCF_H1_2y.csv"
#: Vendored OANDA spot H1 feed, shipped with the repo (2024-10-01 ->
#: 2026-10-11).  The fallback when the GC=F cache is absent and
#: yfinance cannot fetch — the GC=F cache is a git-ignored fetch
#: artifact that never ships, so a fresh checkout has no cache.
VENDORED_OANDA_H1 = REPO_ROOT / "data" / "OANDA_XAU_USD_H1_20241001_20261012.csv"

OHLCV = ["open", "high", "low", "close", "volume"]

#: Magnitude caps mirroring intelligence.data.sound_bars: a finite
#: 1e308 price/volume is corrupt data, not a measurement.
_MAX_PRICE = 1e7
_MAX_VOLUME = 1e15
_EPOCH_FLOOR = pd.Timestamp("1980-01-01", tz="UTC")
_TIME_CEIL = pd.Timestamp("2100-12-31", tz="UTC")
_NUMERIC_STR = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


def _strict_numeric(series: pd.Series) -> pd.Series:
    """Float series where corrupt = NaN. Only a real numeric dtype
    or numeric scalar is a measurement: bool (True -> $1 bar),
    string ("100" -> price), complex and oversized ints are absent,
    never coerced into bars (the sound_bars doctrine, applied
    BEFORE conversion instead of after it)."""
    kind = getattr(series.dtype, "kind", "O")
    if kind in "fiu":
        return pd.to_numeric(series, errors="coerce").astype(float)
    if kind in "bc":
        return pd.Series(np.nan, index=series.index, dtype=float)

    def _one(v):
        if isinstance(v, (bool, np.bool_, str, complex,
                          np.complexfloating)) or v is None:
            return np.nan
        try:
            return float(v)
        except (TypeError, ValueError, OverflowError):
            return np.nan

    return series.map(_one).astype(float)


def _strict_times(index) -> pd.DatetimeIndex:
    """Timestamps from datetimes / datetime strings only. Numeric
    index values (RangeIndex, epoch-ns ints) and bools are NOT
    times — pd.to_datetime would fabricate 1970/2026 bars from
    them; they parse to NaT (absent) instead."""
    if isinstance(index, pd.DatetimeIndex):
        idx = index
        return idx.tz_localize("UTC") if idx.tz is None \
            else idx.tz_convert("UTC")
    masked = []
    for v in index:
        if (isinstance(v, (pd.Timestamp, _dt.datetime, _dt.date))
                and not isinstance(v, bool)) or (
                isinstance(v, str) and v.strip()
                and not _NUMERIC_STR.match(v.strip())):
            masked.append(v)
        else:
            masked.append(None)
    return pd.DatetimeIndex(
        pd.to_datetime(pd.Series(masked, dtype=object),
                       utc=True, errors="coerce", format="mixed"))


def clean_bars(df) -> pd.DataFrame:
    """One loader gate for every bar source in this module family.

    Corrupt bar = absent: non-datetime/NaT stamps dropped, sorted,
    deduplicated (keep last), OHLC numeric and geometrically
    possible (``sound_bars``), volume invalid -> 0.0 (unmeasured,
    never a reason to lose a sound price bar, never inf/negative).
    Missing OHLC columns or a non-frame read is an absent frame,
    never a wrong-shaped frame handed downstream."""
    empty = pd.DataFrame(columns=OHLCV)
    if not isinstance(df, pd.DataFrame) or not len(df) \
            or df.columns.duplicated().any():
        return empty
    lowered = [str(c).lower() for c in df.columns]
    if len(set(lowered)) != len(lowered):
        return empty  # case-variant duplicates are ambiguous
    cols = dict(zip(lowered, df.columns))
    if any(c not in cols for c in OHLCV[:4]):
        return empty
    out = pd.DataFrame({c: df[cols[c]] for c in OHLCV[:4]})
    out["volume"] = df[cols["volume"]] if "volume" in cols else 0.0
    out.index = _strict_times(df.index)
    out = out[out.index.notna()].sort_index()
    out = out[~out.index.duplicated(keep="last")]
    for c in OHLCV:
        out[c] = _strict_numeric(out[c])
    vol = out["volume"]
    out["volume"] = vol.where(vol.map(
        lambda v: pd.notna(v) and abs(v) != float("inf") and v >= 0), 0.0)
    return sound_bars(out)[OHLCV] if len(out) else empty


def _clean_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Loader seam: only geometrically possible bars on a real clock.

    The cache path used to return the CSV verbatim — unsorted,
    duplicated, inf/negative/inverted bars and all — while the fetch
    path only dropped NaNs.  Corrupt bar = absent (finite positive
    OHLC, body inside [low, high]); duplicate stamps keep the last
    read; the clock is UTC, sorted.  Clean frames pass through with
    identical values.  Raises ValueError when the shape is unusable
    so callers fall back instead of simulating on junk."""
    cols = ["open", "high", "low", "close"]
    if not isinstance(df, pd.DataFrame) \
            or any(c not in df.columns for c in cols) \
            or df.columns.duplicated().any():
        raise ValueError("frame lacks usable OHLC columns")
    out = df.copy()
    out.index = _strict_times(out.index)
    out = out[out.index.notna()
              & (out.index >= _EPOCH_FLOOR)
              & (out.index <= _TIME_CEIL)]
    for c in cols + (["volume"] if "volume" in out.columns else []):
        out[c] = _strict_numeric(out[c])
    o, h, l, cl = (out[c].to_numpy(dtype=float) for c in cols)
    ok = (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
          & np.isfinite(cl) & (o > 0) & (h > 0) & (l > 0) & (cl > 0)
          & (o <= _MAX_PRICE) & (h <= _MAX_PRICE)
          & (l <= _MAX_PRICE) & (cl <= _MAX_PRICE)
          & (h >= np.maximum(o, cl)) & (l <= np.minimum(o, cl)))
    out = out[ok]
    if "volume" in out.columns:
        vol = out["volume"].to_numpy(dtype=float)
        out["volume"] = np.where(
            np.isfinite(vol) & (vol >= 0) & (vol <= _MAX_VOLUME),
            vol, np.nan)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    keep = cols + (["volume"] if "volume" in out.columns else [])
    return out[keep]


def _load_oanda_h1() -> pd.DataFrame:
    """The vendored OANDA spot H1 feed, in the loader's shape:
    lowercase OHLC + volume, UTC DatetimeIndex, sorted."""
    df = pd.read_csv(VENDORED_OANDA_H1)
    df.index = pd.to_datetime(df["ts"], utc=True)
    df = df.drop(columns=["ts"])
    df.columns = [str(c).lower() for c in df.columns]
    df = clean_bars(df)
    df.attrs["feed"] = "oanda_vendored"
    return df


def fetch_gold_h1(cache_path: Path = DEFAULT_CACHE) -> pd.DataFrame:
    import yfinance as yf

    raw = yf.download(
        "GC=F", period="2y", interval="1h",
        auto_adjust=False, progress=False, threads=False,
    )
    if raw is None or len(raw) == 0:
        raise RuntimeError("yfinance returned no GC=F data")
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    df = clean_bars(raw.rename(columns=str.lower))
    if not len(df):
        raise RuntimeError("yfinance returned no sound GC=F bars")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(cache_path)
    return df


def load_gold_h1(cache_path: Path = DEFAULT_CACHE,
                 refresh: bool = False) -> pd.DataFrame:
    """Gold H1, preferring the GC=F cache, then a yfinance fetch,
    then the vendored OANDA spot feed.

    The GC=F cache is a git-ignored fetch artifact that never
    ships, and yfinance is not installed in every environment —
    so a fresh checkout has neither, and the loader used to die
    on ModuleNotFoundError.  The vendored OANDA feed is the
    fallback: same shape, and the feed used is recorded in
    ``df.attrs["feed"]`` ("gcf_cache" | "gcf_yfinance" |
    "oanda_vendored") so a caller can tell spot bars from
    futures bars.  The OANDA data is never written into the GCF
    cache path."""
    if cache_path.exists() and not refresh:
        # A corrupt/wrong-shaped cache is not data: clean_bars
        # drops corrupt bars and an absent-shaped cache falls
        # through to fetch/fallback instead of being served.
        try:
            df = clean_bars(pd.read_csv(cache_path, index_col=0))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("GC=F cache unusable (%s); refetching", exc)
            df = pd.DataFrame(columns=OHLCV)
        if len(df) > 1000:
            df.attrs["feed"] = "gcf_cache"
            return df
    try:
        df = fetch_gold_h1(cache_path)
    except Exception as exc:  # yfinance missing, or the fetch failed
        logger.warning(
            "GC=F fetch failed (%s); falling back to the vendored "
            "OANDA H1 feed", exc)
        if not VENDORED_OANDA_H1.exists():
            raise RuntimeError(
                "no GC=F cache, yfinance fetch failed, and the "
                "vendored OANDA H1 feed is missing") from exc
        return _load_oanda_h1()
    df.attrs["feed"] = "gcf_yfinance"
    return df


# ------------------------------------------------------------- RS peers
#: Relative-strength peers: silver futures and the dollar index.
PEER_SYMBOLS = {"silver": "SI=F", "dollar": "DX-Y.NYB"}


def fetch_series_h1(symbol: str, cache_path: Path) -> pd.DataFrame | None:
    """Fetch one symbol's 2y hourly series; None on any failure (the RS
    feature degrades gracefully — a missing peer is data, not an
    error)."""
    try:
        import yfinance as yf

        raw = yf.download(symbol, period="2y", interval="1h",
                          auto_adjust=False, progress=False, threads=False)
        if raw is None or len(raw) == 0:
            return None
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)
        df = clean_bars(raw.rename(columns=str.lower))
        if len(df) == 0:
            return None
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(cache_path)
        return df
    except (ValueError, TypeError, OverflowError, ImportError,
            OSError):
        # yfinance absent is a missing peer, not an error
        # (battery 2026-12-13: confluence path crashed on it).
        return None


def load_peer_h1(name: str, refresh: bool = False) -> pd.DataFrame | None:
    """Load a named RS peer ('silver' | 'dollar') from cache or yfinance.

    Returns None when unavailable — callers must treat that as "RS
    unavailable", never as zeros."""
    symbol = PEER_SYMBOLS.get(name) if isinstance(name, str) else None
    if symbol is None:
        return None  # unknown peer is unavailable data, not a crash
    cache_path = REPO_ROOT / "data" / f"{name.upper()}_H1_2y.csv"
    if cache_path.exists() and not refresh:
        try:
            df = clean_bars(pd.read_csv(cache_path, index_col=0))
            if len(df) > 100:
                return df
        except Exception:
            pass
    return fetch_series_h1(symbol, cache_path)


def load_peers(refresh: bool = False) -> dict:
    """{'silver': df|None, 'dollar': df|None} for the FeatureEngine."""
    return {name: load_peer_h1(name, refresh=refresh)
            for name in PEER_SYMBOLS}
