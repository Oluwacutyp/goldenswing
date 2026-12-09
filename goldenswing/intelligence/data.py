"""Real-data loaders for the vertical slice.

Sources (all real, no fabricated bars):
- H1 / M15 / M5: repo OANDA XAUUSD CSVs (``data/OANDA_XAU_USD_*.csv``).
- M1: Dukascopy bid M1 (``xauusd_bid_m1_YYYY_MM.csv``), UTC, one file
  per calendar month.  M1 is NEVER manufactured from M5/M15/H1
  (charter §3.3, blueprint §4.2).
- H4: aggregated from CLOSED H1 bars only (H4 is composed of H1
  bars; aggregation from complete lower bars is the charter's own
  rule, §3.3).  Never from a higher timeframe.

Closed-bar rule (no lookahead): a bar opening at ``t`` with duration
``d`` is closed iff ``t + d <= as_of``.  ``load_frames`` returns only
closed bars for every timeframe.
"""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

TF_MINUTES = {"H4": 240, "H1": 60, "M30": 30, "M15": 15, "M5": 5, "M1": 1}
SLICE_TFS = ("H4", "H1", "M15", "M5", "M1")


def default_m1_dir() -> Path:
    """Where real Dukascopy bid M1 lives.

    Env ``GS_M1_DATA_DIR`` wins; otherwise the repo's ``data/m1``
    (one ``xauusd_bid_m1_YYYY_MM.csv`` per month).  If it is empty,
    ``_load_m1`` fails with a clear message naming how to get the
    data — M1 is never manufactured from a higher timeframe.
    """
    env = os.environ.get("GS_M1_DATA_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data" / "m1"


def to_utc(ts) -> pd.Timestamp:
    """Normalize a timestamp to UTC (naive -> localize, aware -> convert)."""
    ts = pd.Timestamp(ts)
    if ts.tzinfo is None:
        return ts.tz_localize("UTC")
    return ts.tz_convert("UTC")

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def _closed(frame: pd.DataFrame, as_of: pd.Timestamp, tf: str) -> pd.DataFrame:
    """Only bars closed by ``as_of``."""
    minutes = TF_MINUTES[tf]
    cutoff = as_of - pd.Timedelta(minutes=minutes)
    return frame[frame.index <= cutoff].copy()


def _load_oanda(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["ts"])
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    df = df.set_index("ts").sort_index()
    return df[["open", "high", "low", "close", "volume"]]


def _load_m1(m1_dir: Path, start: pd.Timestamp,
             end: pd.Timestamp) -> pd.DataFrame:
    """Real Dukascopy bid M1 bars in [start, end].  One CSV per month;
    timestamps are epoch milliseconds, UTC."""
    frames: list[pd.DataFrame] = []
    month = pd.Timestamp(start.year, start.month, 1, tz="UTC")
    last = pd.Timestamp(end.year, end.month, 1, tz="UTC")
    while month <= last:
        path = m1_dir / f"xauusd_bid_m1_{month.year}_{month.month:02d}.csv"
        if path.exists():
            d = pd.read_csv(path)
            d["ts"] = pd.to_datetime(d["timestamp"], unit="ms", utc=True)
            d = d.set_index("ts").sort_index()
            frames.append(d[["open", "high", "low", "close"]])
        month += pd.DateOffset(months=1)
    if not frames:
        raise FileNotFoundError(
            f"no M1 data in {m1_dir} for {start}..{end} — "
            "M1 is real Dukascopy bid M1 (xauusd_bid_m1_YYYY_MM.csv, "
            "one file per month); point GS_M1_DATA_DIR at a directory "
            "holding those files, or place them in data/m1/")
    out = pd.concat(frames).sort_index()
    out = out[(out.index >= start) & (out.index <= end)]
    out["volume"] = 0  # Dukascopy bid file carries no volume
    return out[["open", "high", "low", "close", "volume"]]


def _h4_from_h1(h1_closed: pd.DataFrame) -> pd.DataFrame:
    """H4 bars from closed H1 bars, aligned to UTC day start."""
    h4 = h1_closed.resample("4h", origin="start_day").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last",
         "volume": "sum"})
    return h4.dropna(subset=["open", "high", "low", "close"])


def load_frames(as_of: pd.Timestamp, data_dir: Path | str | None = None,
                m1_dir: Path | str | None = None,
                m1_lookback_days: int = 10) -> dict[str, pd.DataFrame]:
    """Load all five slice timeframes as closed-bars-only frames.

    Returns ``{"H4": df, "H1": df, "M15": df, "M5": df, "M1": df}``
    where every bar in every frame closed at or before ``as_of``.
    H4 is derived from closed H1; M1 is real Dukascopy bid M1.
    """
    as_of = to_utc(as_of)
    data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    if m1_dir is None:
        m1_dir = default_m1_dir()
    m1_dir = Path(m1_dir)

    h1 = _closed(_load_oanda(data_dir / "OANDA_XAU_USD_H1_20241001_20261012.csv"),
                 as_of, "H1")
    m15 = _closed(_load_oanda(data_dir / "OANDA_XAU_USD_M15_20241001_20261012.csv"),
                  as_of, "M15")
    m5 = _closed(_load_oanda(data_dir / "OANDA_XAU_USD_M5_20260401_20261012.csv"),
                 as_of, "M5")
    m1_start = as_of - pd.Timedelta(days=m1_lookback_days)
    m1 = _closed(_load_m1(m1_dir, m1_start, as_of), as_of, "M1")
    h4 = _h4_from_h1(h1)

    # Keep a bounded history per timeframe (enough for structure/ATR).
    # H1 is kept long enough to cover the H4 window (300 H4 bars =
    # 1200 H1 bars) so the frames stay consistent.
    keep = {"H4": 300, "H1": 1300, "M15": 800, "M5": 1200, "M1": 8000}
    frames = {"H4": h4.tail(keep["H4"]), "H1": h1.tail(keep["H1"]),
              "M15": m15.tail(keep["M15"]), "M5": m5.tail(keep["M5"]),
              "M1": m1.tail(keep["M1"])}
    for tf, df in frames.items():
        if len(df) == 0:
            raise ValueError(f"no closed {tf} bars at or before {as_of}")
    return frames


def load_forward(as_of: pd.Timestamp, tf: str,
                 hours: float = 8.0,
                 data_dir: Path | str | None = None,
                 m1_dir: Path | str | None = None) -> pd.DataFrame:
    """Bars AFTER ``as_of`` for the forward replay (simulation only).
    These are never used for the decision — the decision reads only
    closed bars at or before ``as_of``.  The replay uses them to
    record what happened to the setup after the decision instant."""
    as_of = to_utc(as_of)
    data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    end = as_of + pd.Timedelta(hours=hours)
    if tf == "M1":
        if m1_dir is None:
            m1_dir = default_m1_dir()
        frame = _load_m1(Path(m1_dir), as_of, end)
    elif tf == "M5":
        frame = _load_oanda(
            data_dir / "OANDA_XAU_USD_M5_20260401_20261012.csv")
    elif tf == "M15":
        frame = _load_oanda(
            data_dir / "OANDA_XAU_USD_M15_20241001_20261012.csv")
    elif tf == "H1":
        frame = _load_oanda(
            data_dir / "OANDA_XAU_USD_H1_20241001_20261012.csv")
    else:
        raise ValueError(f"no forward loader for {tf}")
    return frame[(frame.index > as_of) & (frame.index <= end)].copy()


def feed_snapshot_id(as_of: pd.Timestamp) -> str:
    """One snapshot ID for a bundle: the as_of instant + the data
    versions it was read from."""
    return (f"slice-{to_utc(as_of).strftime('%Y%m%dT%H%M%SZ')}"
            f"-oanda20261012-dukascopy-m1-202610")
