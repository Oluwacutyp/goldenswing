"""Multi-timeframe OANDA data for hierarchical backtests.

The hierarchical architecture needs more than one clock:

- HTF (H1/H4): full history, paginated fetch (5000/request), CSV cached.
- LTF (M15/M5): fetched on demand in windows around HTF setup
  timestamps — full multi-year M5 history would be hundreds of
  requests; we only need the LTF tape where a setup actually fired.

All bars are spot XAU/USD mid prices from OANDA's practice API
(same real candles as live). Conventions match the rest of the
repo: lowercase OHLCV, UTC DatetimeIndex, sorted, deduplicated.

Auth reuses the feed module's token file (``.oanda_token``).
"""
from __future__ import annotations

import datetime as _dt
import math
import re
from pathlib import Path

import pandas as pd

from ..feed.oanda import _get, normalize_oanda_candles, to_oanda_granularity
from ..intelligence.data import epoch_ns, plain_tz
from .data import (
    _claim_columns_ok,
    _label_texts,
    _read_cache_csv,
    _round15_identity,
    _write_cache,
    clean_bars,
)
from .mt5_native_data import _encoded_dissent, _norm_name

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"


def _dissent16(columns, _identity=_round15_identity,
               _texts=_label_texts) -> bool:
    """Round16 encoded/authority twin column (data16a):
    the loader judge merged beside the native judge,
    captured by reference so a permissive injected
    judge capability cannot mint the twin.  Honest
    extras (pass_rate, official_volume) judge None."""
    for col in columns:
        if isinstance(col, str):
            if _identity(str.__str__(col)) is not None:
                return True
        elif isinstance(col, (bytes, bytearray)):
            if _identity(bytes(col).decode(
                    "utf-8", "ignore")) is not None:
                return True
        elif hasattr(type(col), "__iter__"):
            texts = _texts(col)
            if texts is None or any(
                    _identity(t) is not None for t in texts):
                return True
    return False

INSTRUMENT = "XAU_USD"
MAX_PER_REQUEST = 5000
#: Pagination bound: 2000 pages x 5000 = 10M bars (~1140 years of
#: H1). A server that keeps advancing forever is degenerate, not
#: history — fail loud instead of accumulating without bound.
MAX_PAGES = 2000
_GRANULARITIES = {"M1", "M5", "M15", "M30", "H1", "H2", "H3", "H4",
                  "H6", "H8", "H12", "D1", "W1", "MN1",
                  "S5", "S10", "S15", "S30", "M2", "M4", "M10"}
# Canonical OANDA instrument only: a respelled lowercase
# "xau_usd" passed to the API under an XAU_USD cache name is
# a symbol-identity lie, refused rather than normalized.
_INSTRUMENT_OK = re.compile(
    r"^[A-Z0-9]{1,16}_[A-Z0-9]{1,16}(_[A-Z0-9]{1,16})?\Z")
_EPOCH_FLOOR = pd.Timestamp("1980-01-01", tz="UTC")
_TIME_CEIL = pd.Timestamp("2100-12-31", tz="UTC")
_GRAN_MINUTES = {"S5": 5 / 60, "S10": 10 / 60, "S15": 0.25,
                 "S30": 0.5, "M1": 1, "M2": 2, "M4": 4, "M5": 5,
                 "M10": 10, "M15": 15, "M30": 30, "H1": 60,
                 "H2": 120, "H3": 180, "H4": 240, "H6": 360,
                 "H8": 480, "H12": 720, "D1": 1440, "W1": 10080,
                 "MN1": 43200}
#: Interior gap above this is a data hole, not calendar
#: (native loader's HOLE_DAYS doctrine).
_HOLE = pd.Timedelta(days=14)
#: Plausible per-bar price scale per instrument family (the
#: modes bands, widened for gold): EUR-scale XAU_USD or
#: gold-scale EUR_USD is a foreign instrument served under
#: this identity (data10a).  Unknown families unjudged.
_SCALE_BANDS = (("XAU", (50.0, 1_000_000.0)),
                ("GOLD", (50.0, 1_000_000.0)),
                ("XAG", (2.0, 500.0)),
                ("SILVER", (2.0, 500.0)),
                # Foreign index identities (data14b):
                # gold bars under UK100/EU50/AU200/HK33
                # served as that index.
                ("UK100", (5000.0, 15000.0)),
                ("EU50", (3000.0, 10000.0)),
                ("AU200", (5000.0, 15000.0)),
                ("HK33", (10000.0, 40000.0)),
                ("EURUSD", (0.1, 10.0)),
                ("GBPUSD", (0.1, 10.0)),
                ("AUDUSD", (0.1, 10.0)),
                ("NZDUSD", (0.1, 10.0)),
                ("USDCAD", (0.1, 10.0)),
                ("USDCHF", (0.1, 10.0)),
                ("USDJPY", (20.0, 500.0)),
                # Foreign families (data12a): gold bars
                # under EUR_GBP/GBP_JPY/XPT/BTC/oil/index
                # identities served as that instrument.
                ("EURGBP", (0.5, 2.0)),
                ("XPT", (200.0, 3000.0)),
                ("XPD", (200.0, 3500.0)),
                ("BTC", (10000.0, 500000.0)),
                ("ETH", (50.0, 20000.0)),
                ("BCO", (5.0, 300.0)),
                ("WTICO", (5.0, 300.0)),
                ("NATGAS", (0.5, 50.0)),
                ("DE30", (5000.0, 60000.0)),
                ("SPX500", (5000.0, 20000.0)),
                ("NAS100", (5000.0, 60000.0)),
                ("US30", (5000.0, 200000.0)),
                ("JP225", (10000.0, 120000.0)),
                ("XCU", (1.0, 20.0)),
                ("USDTRY", (1.0, 200.0)),
                ("USDZAR", (1.0, 100.0)))


def _scale_ok(df: pd.DataFrame, instrument: str) -> bool:
    compact = instrument.replace("_", "")
    # Every OHLC print, not only the close (data14b):
    # silver open/low under a gold close is foreign
    # tape with a gold close print.  Open/close strict
    # in band; high/low extremes get a wick tolerance
    # (0.7x/1.5x) for honest bars dipping just past a
    # band edge.  Every print, not the median: a
    # bimodal foreign splice has a gold median and is
    # still foreign (data11a).
    if compact.endswith("JPY") \
            and not compact.startswith("USDJPY"):
        # JPY crosses (GBP_JPY, EUR_JPY) at gold scale are
        # foreign tape (data12a).
        band = (20.0, 500.0)
    else:
        band = next((b for prefix, b in _SCALE_BANDS
                     if compact.startswith(prefix)), None)
    if band is None:
        return True
    if not len(df) or "close" not in df.columns:
        return False
    lo, hi = band
    for col, clo, chi in (("open", lo, hi),
                          ("close", lo, hi),
                          ("low", 0.7 * lo, hi),
                          ("high", lo, 1.5 * hi)):
        if col not in df.columns:
            continue
        values = df[col].to_numpy(dtype=float)
        if not bool(((values >= clo)
                     & (values <= chi)).all()):
            return False
    return True


def _spacing_proves(df: pd.DataFrame, granularity: str) -> bool:
    """Bar spacing proves the requested granularity: no prints
    finer than the granularity, and (with enough bars to judge)
    a median step of one granularity unit. H4 bars returned /
    cached for an H1 request are a mismatch served as requested."""
    if len(df) < 2:
        return True  # too few bars to prove or disprove
    if type(df.index) is not pd.DatetimeIndex \
            or not plain_tz(df.index.tz):
        return False  # claimed clock proves no granularity
    minutes = _GRAN_MINUTES[granularity]
    # Sub-hourly/hourly bars sit on the epoch grid; H4 bars are
    # hour-aligned (OANDA H4 opens 01/05/09Z, not 00/04Z).
    # D1/W1/MN1 grids move with DST/months — spacing only.
    if minutes <= 60:
        epoch = epoch_ns(df.index)
        if epoch is None or (
                epoch % int(minutes * 60 * 1_000_000_000)
                != 0).any():
            return False
    elif minutes >= 120 and minutes % 60 == 0 and (
            (df.index.minute != 0).any()
            or (df.index.second != 0).any()
            or (df.index.microsecond != 0).any()
            or (df.index.nanosecond != 0).any()):
        # H2..MN1 opens sit on the hour (OANDA D1 21/22Z);
        # :30/subsecond coarse stamps are offset dress the
        # median step cannot see (data13a).
        return False
    diffs = df.index.to_series().diff().dropna() \
        .dt.total_seconds() / 60.0
    if (diffs < 0.9 * minutes).any():
        return False
    # Median step IS the granularity: regular 54/66/90-minute
    # bars are not H1 however complete their coverage looks.
    # MN1 months genuinely vary (28-31d); every other tape has
    # an exact median step (DST moves two D1/W1 steps a year).
    if len(df) < 10:
        return bool(diffs.min() <= 1.1 * minutes)
    lo, hi = (0.9, 1.1) if granularity == "MN1" else (0.98, 1.02)
    return bool(lo * minutes < diffs.median() < hi * minutes)


def _strict_ts(value, what: str) -> pd.Timestamp:
    """A range bound from a datetime / datetime string only.
    Numeric values are epoch fabrications (pd.Timestamp(int) is
    ns-since-1970), bools/None/NaT are absent — all loud."""
    if type(value) not in (str, _dt.datetime, _dt.date,
                           pd.Timestamp) \
            or (type(value) is str and not value.isascii()):
        # Exact types only: a lying str/datetime subclass whose
        # isoformat/parse claims another instant is absent.
        raise ValueError(f"unusable {what}")
    if type(value) is str:
        # Full date or full instant only: "now"/"today" read
        # the wall clock, "12:00" fabricated today, a trailing
        # newline and "+14:01"/"+00:60" offsets name no real
        # bound (data9a).  Date-only stays the honest bound.
        m = re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
            r"(?:[T ][0-9]{2}:[0-9]{2}"
            r"(?::[0-9]{2}(?:\.[0-9]{1,9})?)?"
            r"\s*(?:Z|(?P<off>[+-][0-9]{2}:?[0-9]{2}))?)?",
            value)
        if not m:
            raise ValueError(f"unusable {what}")
        off = m.group("off")
        if off:
            digits = off[1:].replace(":", "")
            oh, om = int(digits[:2]), int(digits[2:])
            if om > 59 or oh * 60 + om > 14 * 60:
                raise ValueError(f"unusable {what}")
    try:
        ts = pd.Timestamp(value)
    except Exception as e:
        raise ValueError(f"unusable {what}") from e
    if pd.isna(ts):
        raise ValueError(f"unusable {what}")
    if ts.tzinfo is not None and not plain_tz(ts.tzinfo):
        # Unproven tzinfo claiming UTC while shifting the
        # bound: absent, never converted by claim (data8a).
        raise ValueError(f"unusable {what}")
    ts = ts.tz_localize("UTC") if ts.tzinfo is None \
        else ts.tz_convert("UTC")
    if ts < _EPOCH_FLOOR or ts > _TIME_CEIL:
        raise ValueError(f"unusable {what}")
    return ts


def _strict_granularity(granularity) -> str:
    if type(granularity) is not str \
            or granularity not in _GRANULARITIES:
        raise ValueError("unknown granularity")
    return granularity


def fetch_oanda_range(instrument: str = INSTRUMENT,
                      granularity: str = "H1",
                      start: str | None = None,
                      end: str | None = None,
                      _judge=_encoded_dissent) -> pd.DataFrame:
    """All complete candles in [start, end) via paginated requests.

    ``start``/``end`` are ISO-8601 UTC strings. Walks forward in
    5000-candle pages until a short page or ``end`` is reached.
    """
    if type(instrument) is not str \
            or not _INSTRUMENT_OK.match(instrument):
        raise ValueError("not a plain OANDA instrument")
    _strict_granularity(granularity)
    frames: list[pd.DataFrame] = []
    start_ts = _strict_ts(start, "start") if start is not None else None
    end_ts = _strict_ts(end, "end") if end is not None else None
    cursor = (start_ts.isoformat().replace("+00:00", "Z")
              if start_ts is not None else None)
    if start_ts is not None and end_ts is not None and end_ts <= start_ts:
        raise ValueError("unusable range: end <= start")
    last_seen = None
    pages = 0
    while True:
        pages += 1
        if pages > MAX_PAGES:
            raise RuntimeError(
                f"OANDA pagination exceeded {MAX_PAGES} pages for "
                f"{instrument} {granularity} — degenerate feed")
        # OANDA pagination: from + count (max 5000). `to` cannot
        # combine with `count`, and a bare from/to range errors when
        # it spans more than 5000 candles — so walk with count and
        # stop at `end` ourselves.
        params: dict = {"granularity": to_oanda_granularity(granularity),
                        "price": "M",
                        "count": MAX_PER_REQUEST}
        if cursor:
            params["from"] = cursor
        payload = _get(f"/v3/instruments/{instrument}/candles", params)
        # Payload identity judged at the REQUESTED
        # identity (data14b): a payload naming EUR_USD /
        # H4 beside gold-scale candles served as the
        # requested XAU_USD H1 tape — normalize judges
        # candles against the payload's own claim, never
        # against what was asked for.  Exact-dict reads
        # only; a subclass payload's callbacks never run.
        if type(payload) is dict:
            claimed = dict.get(payload, "instrument")
            if claimed is not None and (
                    type(claimed) is not str
                    or str.__str__(claimed) != instrument):
                raise ValueError(
                    "OANDA payload instrument dissent — "
                    "foreign tape refused")
            claimed_g = dict.get(payload, "granularity")
            if claimed_g is not None and (
                    type(claimed_g) is not str
                    or str.__str__(claimed_g) not in (
                        granularity,
                        to_oanda_granularity(granularity))):
                raise ValueError(
                    "OANDA payload granularity dissent — "
                    "mismatched tape refused")
        df = normalize_oanda_candles(payload)
        # Page shape proven before its len/index drive the
        # cursor: an evil subclass claiming 5000 rows over 60
        # stored, or an unsorted page whose last stamp is not
        # its max, paginates a partial tape as complete
        # (data8a).  Extra claim/secret/dissent columns
        # (invisible-dressed symbol, api-key, Close beside
        # close) are an unproven page, never dropped
        # unread (data14b).  An empty exact frame ends
        # the walk.
        if type(df) is pd.DataFrame \
                and (_judge(df.columns)
                     or _dissent16(df.columns)):
            # Encoded/forged twin page column (data15b):
            # the normalize callback rebinding the vocab/
            # judge cannot mint it — captured judge.
            raise ValueError(
                "OANDA page encoded/forged dissent column")
        if type(df) is not pd.DataFrame \
                or type(df.columns) is not pd.Index \
                or len(set(df.columns)) != len(df.columns) \
                or not set(df.columns) <= {
                    "open", "high", "low", "close", "volume"} \
                or (len(df) and set(df.columns) != {
                    "open", "high", "low", "close", "volume"}) \
                or len(df) > MAX_PER_REQUEST \
                or (len(df) and (
                    type(df.index) is not pd.DatetimeIndex
                    or not plain_tz(df.index.tz)
                    or df.index.hasnans
                    or not df.index.is_monotonic_increasing
                    or df.index.has_duplicates)):
            raise ValueError(
                "OANDA page shape unproven — degenerate feed")
        if len(df) == 0:
            break
        if end_ts is not None:
            # Closed by the window end only: a bar opening before
            # end but closing after it carries post-window
            # information into the window dataset (bt8b).
            df = df[df.index + pd.Timedelta(
                minutes=_GRAN_MINUTES[granularity]) <= end_ts]
        # Snapshot the validated page: the normalize callback
        # retaining its reference must not rewrite an already
        # validated page on a later call (data10a).
        frames.append(df.copy(deep=True))
        if len(df) < MAX_PER_REQUEST:
            break
        if end_ts is not None and df.index[-1] >= end_ts:
            break
        if last_seen is not None and df.index[-1] <= last_seen:
            break  # page did not advance: never paginate forever
        last_seen = df.index[-1]
        # advance past the last candle (OANDA `from` is inclusive)
        cursor = (df.index[-1] + pd.Timedelta(seconds=1)).isoformat()
    if not frames:
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"])
    out = clean_bars(pd.concat(frames))
    if not len(out):
        # All-corrupt page: absent tape, never a crash on
        # the empty frame's RangeIndex clock (data12a).
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"],
            index=pd.DatetimeIndex([], tz="UTC"))
    # Closed bars only, end bound or not: the still-forming
    # bar's close/high/low are not final prints — serving it
    # as history is intrabar lookahead (data9a; the H1 loader
    # already dropped it, this path trusted the payload).
    out = out[out.index + pd.Timedelta(
        minutes=_GRAN_MINUTES[granularity])
        <= pd.Timestamp.now(tz="UTC")]
    if end_ts is not None:
        out = out[out.index + pd.Timedelta(
            minutes=_GRAN_MINUTES[granularity]) <= end_ts]
    if start_ts is not None:
        out = out[out.index >= start_ts]
    # Interior hole beyond calendar: two clusters split by
    # a 90-day gap are not the claimed range's tape, however
    # clean their median spacing is (data11a; the cache path
    # already refused holed caches).  The bound scales with
    # the granularity so MN1/W1 calendars stay honest.
    if len(out) > 1:
        hole = max(_HOLE, pd.Timedelta(
            minutes=2.5 * _GRAN_MINUTES[granularity]))
        gaps = out.index[1:] - out.index[:-1]
        if bool(len(gaps) and gaps.max() > hole):
            raise ValueError(
                f"OANDA returned holed bars for {instrument} "
                f"{granularity} — interior gap refused")
    if not _spacing_proves(out, granularity):
        raise ValueError(
            f"OANDA returned bars whose spacing does not prove "
            f"{granularity} for {instrument} — granularity "
            f"mismatch refused")
    if len(out) and not _scale_ok(out, instrument):
        raise ValueError(
            f"OANDA returned foreign-scale bars for "
            f"{instrument} — instrument mismatch refused")
    return out


def _cache_path(granularity: str, start: str, end: str) -> Path:
    # Granularity lands in a filename: whitelist it, never let a
    # "../" granularity write outside DATA_DIR.
    _strict_granularity(granularity)

    def _stamp(value, what):
        ts = _strict_ts(value, what)
        # Date-only/midnight windows keep the historic filename;
        # an intraday bound must not collide with the midnight
        # window's cache and serve its bars as this window's.
        if ts == ts.normalize():
            return ts.strftime("%Y%m%d")
        if ts.microsecond or ts.nanosecond:
            # Sub-second bounds must not collide with the whole-
            # second window's cache and serve its bars as theirs
            # (nanosecond residue included, data9a).
            return ts.strftime("%Y%m%dT%H%M%S") \
                + f"{ts.microsecond:06d}{ts.nanosecond:03d}"
        return ts.strftime("%Y%m%dT%H%M%S")

    s = _stamp(start, "start")
    e = _stamp(end, "end")
    return DATA_DIR / f"OANDA_XAU_USD_{granularity}_{s}_{e}.csv"


def load_oanda(granularity: str, start: str, end: str,
               refresh: bool = False,
               _judge=_encoded_dissent) -> pd.DataFrame:
    """Cached HTF history for a backtest window."""
    if type(refresh) is not bool:
        raise ValueError(
            "refresh must be bool")
    cp = _cache_path(granularity, start, end)
    start_ts = _strict_ts(start, "start")
    end_ts = _strict_ts(end, "end")
    if end_ts <= start_ts:
        raise ValueError("unusable range")
    if cp.is_file() and not cp.is_symlink() and not refresh:
        try:
            raw = _read_cache_csv(cp)
            if _judge(raw.columns) \
                    or _dissent16(raw.columns):
                # Encoded/forged twin or encoded symbol
                # claim in cache (data15b): clean_bars
                # dropping it unread would serve the
                # honest columns over their dissent.
                # Secret dress (pass/pwd/pass_rate) is an
                # honest extra, dropped by clean_bars.
                raise ValueError(
                    "encoded/forged dissent column")
            # Respelled claim names (data14b): the exact-
            # name claim check never saw an invisible-dressed symbol=
            # EURUSD, and clean_bars dropped it unread —
            # a foreign-identity cache served as gold.
            _claims = {"symbol", "instrument", "ticker",
                       "currency", "units", "unit",
                       "timezone", "tz"}
            _claim_norms = {_norm_name(c) for c in _claims}
            if any(isinstance(c, str)
                   and _norm_name(c) in _claim_norms
                   and str.__str__(c).strip().lower()
                   not in _claims
                   for c in raw.columns):
                raise ValueError(
                    "respelled identity claim column")
            if not _claim_columns_ok(raw, INSTRUMENT):
                raise ValueError("foreign identity claim column")
            df = clean_bars(raw)
        except (OSError, ValueError, KeyError, TypeError):
            df = pd.DataFrame(
                columns=["open", "high", "low", "close", "volume"])
        # The filename claims a window; the contents must prove
        # it. A cache holding another window's bars (stale,
        # swapped, corrupt) is not served — clip to the window
        # and require coverage of both ends within a calendar
        # gap (weekend/holiday), else refetch.
        # Closed bars only from cache too: a poisoned cache
        # holding the still-forming bar (window end in the
        # future) served intrabar lookahead the fetch path
        # already refused (data10a).
        if type(df.index) is pd.DatetimeIndex and len(df):
            df = df[(df.index >= start_ts) & (
                df.index + pd.Timedelta(
                    minutes=_GRAN_MINUTES[granularity])
                <= end_ts) & (
                df.index + pd.Timedelta(
                    minutes=_GRAN_MINUTES[granularity])
                <= pd.Timestamp.now(tz="UTC"))]
        else:
            # Refused/corrupt cache (data14b): the empty
            # frame's RangeIndex clock crashed the window
            # filter instead of refetching.
            df = pd.DataFrame(
                columns=["open", "high", "low", "close",
                         "volume"],
                index=pd.DatetimeIndex([], tz="UTC"))
        tol = pd.Timedelta(days=4)
        # Endpoints alone are a coverage lie: a cache clustered
        # at both ends with a multi-year interior hole, or
        # another granularity's bars, must refetch — not serve
        # as this window's history.
        max_gap = (df.index[1:] - df.index[:-1]).max() \
            if len(df) > 1 else _HOLE + tol
        if len(df) > 100 and df.index[0] <= start_ts + tol \
                and df.index[-1] >= end_ts - tol \
                and max_gap <= _HOLE \
                and _scale_ok(df, INSTRUMENT) \
                and _spacing_proves(df, granularity):
            return df
    df = fetch_oanda_range(INSTRUMENT, granularity, start, end)
    if len(df) == 0:
        raise RuntimeError(
            f"OANDA returned no {granularity} candles for {start}..{end}")
    # Atomic replace, never through a planted symlink/hardlink;
    # the fetched bars are returned either way.
    _write_cache(df, cp)
    return df


def fetch_ltf_window(center: pd.Timestamp, granularity: str = "M5",
                     bars_before: int = 96, bars_after: int = 96
                     ) -> pd.DataFrame:
    """LTF tape around an HTF setup timestamp.

    ``bars_before``/``bars_after`` M5 bars around ``center`` — enough
    for the LTF trigger logic (return to zone + displacement/MSS)
    without pulling years of M5 history. Single request.
    """
    mult = {"M1": 1, "M5": 5, "M15": 15, "M30": 30}.get(
        granularity) if type(granularity) is str else None
    if mult is None:
        raise ValueError("no LTF window for granularity")
    for n in (bars_before, bars_after):
        # Bound before isfinite/int(): math.isfinite(10**400)
        # raises OverflowError instead of refusing the junk.
        if type(n) not in (int, float) or not 0 <= n <= 100_000 \
                or not math.isfinite(n) or n != int(n):
            raise ValueError(
                "bars_before/bars_after must be integral, "
                "0 <= n <= 100000")
    center = _strict_ts(center, "center")
    start = (center - pd.Timedelta(minutes=mult * bars_before * 2)
             ).isoformat()
    end = (center + pd.Timedelta(minutes=mult * bars_after * 2)
           ).isoformat()
    df = fetch_oanda_range(INSTRUMENT, granularity, start, end)
    # trim to the requested window around center
    lo = center - pd.Timedelta(minutes=mult * bars_before)
    hi = center + pd.Timedelta(minutes=mult * bars_after)
    return df[(df.index >= lo) & (df.index <= hi)]
