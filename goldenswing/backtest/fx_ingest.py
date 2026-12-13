"""FX history ingest — one canonical frame shape for every lawful source.

The owner's currency-pairs method (playbooks/owner_method.py) is
symbol-agnostic and measured on gold; the pairs version needs
per-pair M5/M15/H1/H4 history with spread.  Whichever archive route
the owner picks (his MT5 box export, HistData, Dukascopy, OANDA
practice, an API), the bars land here first and leave in ONE shape:

- index: tz-aware UTC bar-open timestamps, strictly increasing
- columns: open/high/low/close (bid, the MT5 convention), volume,
  spread_price (ask-bid in PRICE units, NaN when the source does
  not report spread — never 0, which would fake a free trade),
  source_bars (lower bars composed into this bar; resample only)

Spread discipline (the 10x point lesson, execution/risk.py): MT5
reports spread in POINTS, and a point is per-symbol (gold 0.001,
EURUSD 0.00001, USDJPY 0.001).  Points are converted to price only
with an explicitly supplied, measured point for that symbol.
Without one, spread_price stays NaN and the raw points ride along
in spread_points for later conversion — never assumed.

Timezone discipline: HistData stamps fixed EST (UTC-5, no DST);
MT5 export CSVs from /export_all are already UTC; Dukascopy is UTC.
Each loader states its conversion; nothing guesses.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

#: The seven majors the pairs method needs first, then the crosses
#: that come free/cheap on the same routes.
MAJORS = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD",
          "NZDUSD", "USDCHF")
CROSSES = ("EURGBP", "EURJPY", "GBPJPY", "EURCHF", "AUDJPY",
           "EURAUD", "GBPCHF", "CADJPY")

TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30,
              "H1": 60, "H4": 240, "D1": 1440}
_RESAMPLE_RULE = {"M5": "5min", "M15": "15min", "H1": "1h",
                  "H4": "4h", "D1": "1D"}

CANONICAL_COLUMNS = ["open", "high", "low", "close", "volume",
                     "spread_price"]


def normalize_symbol(raw: str) -> tuple[str, str]:
    """(canonical, broker) — EUR/USD, EUR_USD, eurusd -> EURUSD;
    an Exness-style suffix (EURUSDm) is kept as the broker name and
    stripped for the canonical pair.  Only a single trailing letter
    after a known 6-letter pair is treated as a suffix."""
    if not isinstance(raw, str):
        raise TypeError(f"not an FX pair symbol: {raw!r}")
    broker = raw.strip()
    s = re.sub(r"[^A-Za-z]", "", broker).upper()
    if len(s) == 7 and s[:6] in MAJORS + CROSSES:
        return s[:6], broker
    if len(s) == 6:
        return s, broker
    raise ValueError(f"not an FX pair symbol: {raw!r}")


def _canonical(df: pd.DataFrame) -> pd.DataFrame:
    """The canonical gate: corrupt bar = absent.

    Non-datetime/NaT stamps dropped, sorted, deduplicated (keep
    last); OHLC numeric, finite, positive, geometrically possible;
    volume invalid -> 0.0; spread_price finite positive or NaN
    (unknown — never 0, negative or inf, which would fake or
    explode trade cost); spread_points finite non-negative or NaN.
    Extra columns (source_bars) ride along."""
    if not isinstance(df, pd.DataFrame) or not len(df):
        out = pd.DataFrame(columns=CANONICAL_COLUMNS)
        out.index = pd.DatetimeIndex([], tz="UTC")
        return out
    df = df.copy()
    df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    df = df[df.index.notna()].sort_index()
    df = df[~df.index.duplicated(keep="last")]
    for col in CANONICAL_COLUMNS:
        if col not in df.columns:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors="coerce")
    ok = df[["open", "high", "low", "close"]].notna().all(axis=1)
    for c in ("open", "high", "low", "close"):
        ok &= df[c].map(math.isfinite) & (df[c] > 0)
    ok &= df["high"] >= df["low"]
    ok &= df["open"].between(df["low"], df["high"])
    ok &= df["close"].between(df["low"], df["high"])
    df = df[ok]
    vol = df["volume"]
    df["volume"] = vol.where(
        vol.map(lambda v: pd.notna(v) and math.isfinite(v) and v >= 0),
        0.0)
    sp = df["spread_price"]
    df["spread_price"] = sp.where(
        sp.map(lambda v: pd.notna(v) and math.isfinite(v) and v > 0))
    if "spread_points" in df.columns:
        pts = pd.to_numeric(df["spread_points"], errors="coerce")
        df["spread_points"] = pts.where(
            pts.map(lambda v: pd.notna(v) and math.isfinite(v)
                    and v >= 0))
    return df


# ------------------------------------------------------------ loaders
def load_mt5_export_csv(path, *,
                        point: float | None = None) -> pd.DataFrame:
    """One /export_all CSV (time,open,high,low,close,volume,
    real_volume,spread; UTC; spread in points).

    ``point`` is the symbol's measured point size (from the
    broker's symbol_info on the box).  With it, spread_price =
    spread_points * point; without it, spread_price is NaN and
    spread_points is preserved — conversion is never assumed."""
    if point is not None and (isinstance(point, bool)
                               or not isinstance(point, (int, float))
                               or not math.isfinite(point) or point <= 0):
        raise ValueError(f"point must be finite and positive: {point!r}")
    raw = pd.read_csv(path)
    df = raw.set_index(pd.to_datetime(raw["time"], utc=True,
                                      errors="coerce"))
    out = pd.DataFrame({
        c: pd.to_numeric(df[c], errors="coerce")
        for c in ("open", "high", "low", "close", "volume")
    }, index=df.index)
    if "spread" in df.columns:
        pts = pd.to_numeric(df["spread"], errors="coerce")
        out["spread_points"] = pts
        # 0 points is the feed's "not reported" convention.
        out["spread_price"] = (pts.where(pts > 0) * point
                               if point is not None else np.nan)
    return _canonical(out)


def load_histdata_m1(path: str | Path) -> pd.DataFrame:
    """HistData generic ASCII M1: ``YYYYMMDD HHMMSS;O;H;L;C;V``,
    timestamps fixed EST (UTC-5 year-round, no DST) per HistData's
    FAQ — converted to UTC here.  No spread in M1 files:
    spread_price is NaN, honestly unknown."""
    raw = pd.read_csv(
        path, sep=";", header=None,
        names=["ts", "open", "high", "low", "close", "volume"],
        dtype={"ts": str})
    ts = pd.to_datetime(raw["ts"], format="%Y%m%d %H%M%S",
                        errors="coerce")
    idx = (ts + pd.Timedelta(hours=5)).dt.tz_localize("UTC")
    out = raw[["open", "high", "low", "close", "volume"]].copy()
    out.index = pd.DatetimeIndex(idx)
    out["spread_price"] = np.nan
    return _canonical(out)


def bars_from_ticks(ticks: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Bid/ask ticks (UTC index, bid/ask columns — HistData tick
    files, TrueFX, Dukascopy tick export) -> bid OHLC bars with
    the median tick spread per bar in price units."""
    if tf not in _RESAMPLE_RULE and tf != "M1":
        raise ValueError(f"cannot build {tf} bars from ticks here")
    rule = _RESAMPLE_RULE.get(tf, "1min")
    if not isinstance(ticks, pd.DataFrame) \
            or not isinstance(ticks.index, pd.DatetimeIndex) \
            or "bid" not in ticks.columns or "ask" not in ticks.columns:
        raise ValueError("ticks need a DatetimeIndex and bid/ask columns")
    t = ticks.copy()
    if t.index.tz is None:
        t.index = t.index.tz_localize("UTC")
    t = t[t.index.notna()].sort_index()
    for c in ("bid", "ask"):
        t[c] = pd.to_numeric(t[c], errors="coerce")
    # Corrupt tick = absent: a sound bid builds the bar; the spread
    # term additionally needs a sound ask at/above the bid.
    t = t[t["bid"].map(lambda v: pd.notna(v) and math.isfinite(v)
                       and v > 0)]
    spread = (t["ask"] - t["bid"]).where(
        t["ask"].map(lambda v: pd.notna(v) and math.isfinite(v)
                     and v > 0) & (t["ask"] >= t["bid"]))
    grouped = t["bid"].resample(rule, origin="start_day")
    out = pd.DataFrame({
        "open": grouped.first(), "high": grouped.max(),
        "low": grouped.min(), "close": grouped.last(),
        "volume": grouped.count().astype(float),
        "spread_price": spread.resample(
            rule, origin="start_day").median(),
    }).dropna(subset=["open"])
    return _canonical(out)


def load_histdata_ticks(path: str | Path, tf: str = "M5") -> pd.DataFrame:
    """HistData tick ASCII: ``YYYYMMDD HHMMSSmmm,Bid,Ask,Volume``,
    fixed EST -> UTC, then bars_from_ticks (real spread)."""
    raw = pd.read_csv(path, header=None,
                      names=["ts", "bid", "ask", "volume"],
                      dtype={"ts": str})
    ts = pd.to_datetime(raw["ts"], format="%Y%m%d %H%M%S%f",
                        errors="coerce")
    idx = (ts + pd.Timedelta(hours=5)).dt.tz_localize("UTC")
    ticks = raw[["bid", "ask"]].apply(pd.to_numeric, errors="coerce")
    ticks.index = pd.DatetimeIndex(idx)
    return bars_from_ticks(ticks, tf)


def merge_bid_ask_bars(bid: pd.DataFrame,
                       ask: pd.DataFrame) -> pd.DataFrame:
    """Dukascopy-style separate BID and ASK bar frames (same TF,
    UTC) -> canonical bid bars; spread_price is the per-bar
    ask-close minus bid-close (the honest bar-level estimate the
    two-sided archive supports)."""
    bid_c = _canonical(bid)
    ask_c = _canonical(ask)
    joined = bid_c.join(ask_c[["close"]].rename(
        columns={"close": "ask_close"}), how="inner")
    out = joined[["open", "high", "low", "close", "volume"]].copy()
    spread = joined["ask_close"] - joined["close"]
    out["spread_price"] = spread.where(spread > 0)
    return _canonical(out)


# ------------------------------------------------------------ compose
def resample_bars(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Compose M5/M15/H1/H4/D1 from finer canonical bars, aligned
    to UTC day start (the engine's _aggregate convention).
    spread_price is the median of the composed bars; source_bars
    counts them so a thin bar is visible, never hidden."""
    if tf not in _RESAMPLE_RULE:
        raise ValueError(f"no resample rule for {tf!r}")
    rule = _RESAMPLE_RULE[tf]
    df = _canonical(df)
    if len(df) >= 2:
        step_min = df.index.to_series().diff().median() \
            .total_seconds() / 60.0
        if step_min > TF_MINUTES[tf]:
            raise ValueError(
                f"cannot resample {step_min:.0f}min bars down to "
                f"{tf}: finer bars cannot be reconstructed from "
                f"coarser ones")
    g = df.resample(rule, origin="start_day")
    out = pd.DataFrame({
        "open": g["open"].first(), "high": g["high"].max(),
        "low": g["low"].min(), "close": g["close"].last(),
        "volume": g["volume"].sum(),
        "spread_price": g["spread_price"].median(),
        "source_bars": g["close"].count(),
    }).dropna(subset=["open"])
    return _canonical(out)


def compose_method_frames(m1_or_m5: pd.DataFrame,
                          source_tf: str) -> dict[str, pd.DataFrame]:
    """The pairs-method frame set {M5,M15,H1,H4} from one fine
    frame.  M5 source composes upward; M1 source also yields M5."""
    if source_tf not in ("M1", "M5"):
        raise ValueError("method frames compose from M1 or M5 only")
    frames = {}
    if source_tf == "M1":
        frames["M5"] = resample_bars(m1_or_m5, "M5")
    else:
        frames["M5"] = _canonical(m1_or_m5.copy())
    for tf in ("M15", "H1", "H4"):
        frames[tf] = resample_bars(m1_or_m5, tf)
    return frames


# ------------------------------------------------------------ validate
def validate_frame(df: pd.DataFrame, tf: str) -> dict:
    """The acceptance read on any ingested frame: span, bar count,
    duplicates dropped upstream are counted by the caller, OHLC
    invariant breaks, intra-week gaps, bars per trading day, and
    spread coverage.  A frame that fails invariants is named, not
    silently repaired."""
    if tf not in TF_MINUTES:
        raise ValueError(f"unknown tf {tf!r}")
    minutes = TF_MINUTES[tf]
    idx = df.index
    report: dict = {"tf": tf, "bars": len(df)}
    if not isinstance(df, pd.DataFrame) or len(df) == 0:
        report["ok"] = False
        report["why"] = "empty frame"
        return report
    if not isinstance(idx, pd.DatetimeIndex) or idx.isna().any() \
            or any(c not in df.columns
                   for c in ("open", "high", "low", "close")):
        report["ok"] = False
        report["why"] = "no sound clock / OHLC columns"
        report["ohlc_violations"] = len(df)
        return report
    report["first"] = str(idx.min())
    report["last"] = str(idx.max())
    report["span_days"] = round(
        (idx.max() - idx.min()).total_seconds() / 86400.0, 1)
    ohlc = df[["open", "high", "low", "close"]].apply(
        pd.to_numeric, errors="coerce")
    finite_pos = ohlc.map(
        lambda v: pd.notna(v) and math.isfinite(v) and v > 0).all(axis=1)
    bad = int((~finite_pos |
               (ohlc["high"] < ohlc[["open", "close"]].max(axis=1)) |
               (ohlc["low"] > ohlc[["open", "close"]].min(axis=1)) |
               (ohlc["high"] < ohlc["low"])).sum())
    report["duplicate_timestamps"] = int(idx.duplicated().sum())
    report["unsorted"] = bool(not idx.is_monotonic_increasing)
    report["ohlc_violations"] = bad
    diffs = idx.to_series().diff().dt.total_seconds() / 60.0
    # Gaps inside the trading week (weekend gaps are the calendar,
    # not missing data): a gap starting Mon-Thu longer than 2 bars.
    gap_mask = diffs.iloc[1:].to_numpy() > 2 * minutes
    gap_pairs = list(zip(idx[:-1][gap_mask], idx[1:][gap_mask]))
    # The daily rollover break (17:00-18:00 ET = 22:00-23:00Z
    # winter, 21:00-22:00Z summer) and the weekend are the
    # calendar, not missing data: a gap spanning a 17:00 ET
    # boundary or starting Fri/Sat/Sun is not counted.  The old
    # fixed 21:00Z boundary counted every winter break as
    # missing data (dayroll lane 2026-12-13).
    def _spans_daily_break(a, b):
        from zoneinfo import ZoneInfo
        ny = a.tz_convert(ZoneInfo("America/New_York")) \
            if a.tzinfo is not None else a
        boundary = ny.normalize() + pd.Timedelta(hours=17)
        if boundary <= ny:
            boundary += pd.Timedelta(days=1)
        return boundary < (b.tz_convert(boundary.tz)
                           if b.tzinfo is not None else b)
    intraweek = [(a, b) for a, b in gap_pairs
                 if a.weekday() < 4 and not _spans_daily_break(a, b)]
    report["intraweek_gaps_over_2bars"] = len(intraweek)
    # Bars per TRADING day (18:00 ET open): UTC-date grouping
    # split Sunday evening into a stub day and understated
    # the median (dayroll lane).
    from ..live.day_context import trading_day_keys
    per_day = df.groupby(trading_day_keys(idx)).size()
    trading = per_day[per_day > 1]
    report["median_bars_per_trading_day"] = (
        float(trading.median()) if len(trading) else 0.0)
    report["expected_bars_per_day"] = 1440 // minutes
    spread = pd.to_numeric(df.get("spread_price", np.nan),
                             errors="coerce") \
        if "spread_price" in df.columns else pd.Series(
            np.nan, index=df.index, dtype=float)
    known = spread.map(
        lambda v: pd.notna(v) and math.isfinite(v) and v > 0)
    report["spread_coverage_pct"] = round(
        100.0 * float(known.mean()), 1)
    report["median_spread_price"] = (
        float(spread[known].median())
        if known.any() else None)
    report["ok"] = (bad == 0 and len(df) > 0
                    and not report["duplicate_timestamps"]
                    and not report["unsorted"])
    return report


def digits_from_price_strings(prices: list[str]) -> int:
    """Measured quote digits from raw price strings as the source
    printed them (EURUSD '1.08505' -> 5, USDJPY '151.234' -> 3,
    gold '3721.496' -> 3).  Point = 10^-digits.  Measured from the
    artifact, never assumed from the pair name."""
    digits = []
    for p in prices or []:
        if not isinstance(p, str):
            continue
        s = p.strip()
        if "." in s and s.replace(".", "", 1).lstrip("-").isdigit():
            digits.append(len(s.split(".")[1]))
    if not digits:
        raise ValueError("no decimal price strings to measure")
    return max(digits)


# ------------------------------------------------------------ /export_fx
def load_export_fx(path: str | Path) -> tuple[dict, dict]:
    """An /export_fx ZIP (or its extracted directory) ->
    ({canonical_symbol: {tf: canonical frame}}, manifest).

    Spread converts with the manifest's measured point per symbol
    — the export carries it precisely so ingest never assumes a
    pip size.  A symbol/TF the broker had no history for is absent
    from the frames and present in the manifest with count 0: the
    depth answer stays on the record.
    """
    import io
    import json
    import zipfile

    path = Path(path)
    if path.is_dir():
        manifest = json.loads(
            (path / "manifest.json").read_text(encoding="utf-8"))

        def read_csv(name):
            return load_mt5_export_csv(path / name, point=point)
    else:
        zf = zipfile.ZipFile(path)
        manifest = json.loads(zf.read("manifest.json"))

        def read_csv(name):
            return load_mt5_export_csv(
                io.BytesIO(zf.read(name)), point=point)

    frames: dict[str, dict[str, pd.DataFrame]] = {}
    for canonical, entry in manifest["symbols"].items():
        point = entry.get("point")
        broker = entry["broker_symbol"]
        per_tf = {}
        for tf, info in entry["bars"].items():
            if not info["count"]:
                continue
            name = next(
                n for n in _export_fx_member_names(path)
                if n.startswith(f"mt5-{broker}-{tf}-")
                and n.endswith(".csv"))
            per_tf[tf] = read_csv(name)
        if per_tf:
            frames[canonical] = per_tf
    return frames, manifest


def _export_fx_member_names(path: Path) -> list[str]:
    import zipfile

    if path.is_dir():
        return [p.name for p in path.iterdir()]
    with zipfile.ZipFile(path) as zf:
        return zf.namelist()


def to_replay_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Canonical frame -> the owner-method replay shape (``time``
    column + OHLCV, RangeIndex), identical to what the gold replay
    loads from the /export_all CSVs.  The symbol-agnostic method
    framework runs on FX frames through this one adapter; spread
    rides along as ``spread_price`` for simulate()."""
    out = df.reset_index(names="time")
    cols = ["time", "open", "high", "low", "close", "volume"]
    if "spread_price" in out.columns:
        cols.append("spread_price")
    return out[cols].sort_values("time").reset_index(drop=True)
