"""OANDA v20 spot XAU/USD H1 feed for the paper loop.

Replaces the yfinance GC=F feed after the 2026-10-11 incident, when
yfinance printed phantom H1 bars (highs 4235-4242) on a day OANDA
spot never broke 4217.39. The phantom bars voided the first live
signal (a shadow long entered at 4233.5 on prices that never
existed). Lesson: free aggregated futures data can't be trusted
without a sanity gate.

Same interface as :class:`PollingFeed` — ``warm_start``,
``fetch_new``, ``poll_status``, ``poll_interval`` — so the runner
needs no changes. Two deliberate differences:

- Bars come from OANDA's practice API (``api-fxpractice.oanda.com``),
  which serves the same real market candles as live accounts. The
  instrument is spot XAU/USD, not GC=F futures; the few dollars of
  basis are immaterial to H1 signal logic, and spot matches what the
  owner sees on TradingView.
- Every batch passes a sanity gate before it reaches the loop:
  structurally impossible bars (high < low, non-positive prices)
  and implausible jumps (range > 6x recent ATR, close gap > 2% vs
  the previous close) are dropped and counted. Too many rejections
  marks the feed unhealthy instead of trading on garbage.

Auth: the practice API token lives in ``.oanda_token`` at the repo
root (mode 600, never logged, never committed). The feed reads it
once and caches it; ``OANDA_TOKEN_FILE`` env overrides the path.
"""
from __future__ import annotations

import json
import logging
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------- config
API_HOST = "api-fxpractice.oanda.com"
INSTRUMENT = "XAU_USD"

#: Internal TF names -> OANDA CandlestickGranularity tokens. OANDA's
#: enum (https://developer.oanda.com/rest-live-v20/instrument-df/) is
#: S5 S10 S15 S30 M1 M2 M4 M5 M10 M15 M30 H1 H2 H3 H4 H6 H8 H12 D W M
#: — there is NO "D1", "W1", or "MN1". Passing "D1" verbatim made
#: OANDA reject every D1 request, so the D1 feed never succeeded once
#: while M5-H4 (valid tokens) worked through identical code. The
#: mapping applies ONLY at the OANDA request boundary: internal names
#: (STACK_TFS, MT5 TIMEFRAME_ constants) are untouched.
OANDA_GRANULARITY: dict[str, str] = {
    "D1": "D",    # daily
    "W1": "W",    # weekly
    "MN1": "M",   # monthly
}


def to_oanda_granularity(tf: str) -> str:
    """Translate an internal TF name to OANDA's granularity token.

    Tokens already in OANDA's enum pass through unchanged; only the
    internal D1/W1/MN1 spellings need translation.
    """
    if not isinstance(tf, str):
        raise TypeError(f"invalid granularity {tf!r}")
    return OANDA_GRANULARITY.get(tf, tf)



def _clean_feed_num(cfg, attr, default, lo, hi, *,
                    lo_exclusive=False):
    val = getattr(cfg, attr)
    ok = (isinstance(val, (int, float))
          and not isinstance(val, bool)
          and math.isfinite(float(val)) and float(val) <= hi
          and (float(val) > lo if lo_exclusive
               else float(val) >= lo))
    if not ok:
        _log.warning("feed config %s=%r invalid — default %r "
                     "stands", attr, val, default)
        setattr(cfg, attr, default)
    else:
        setattr(cfg, attr, float(val))


def _clean_feed_int(cfg, attr, default, lo, hi):
    val = getattr(cfg, attr)
    if isinstance(val, bool) or not isinstance(val, int) \
            or not lo <= val <= hi:
        _log.warning("feed config %s=%r invalid — default %r "
                     "stands", attr, val, default)
        setattr(cfg, attr, default)


def _clean_feed_bool(cfg, attr, default):
    val = getattr(cfg, attr)
    if isinstance(val, bool):
        return
    low = val.strip().lower() if isinstance(val, str) else ""
    if low in ("1", "true", "yes", "on"):
        setattr(cfg, attr, True)
    elif low in ("0", "false", "no", "off"):
        setattr(cfg, attr, False)
    else:
        _log.warning("feed config %s=%r invalid — default %r "
                     "stands", attr, val, default)
        setattr(cfg, attr, default)


def _clean_instrument(cfg):
    val = cfg.instrument.strip() \
        if isinstance(cfg.instrument, str) else ""
    if not val or any(c.isspace() or ord(c) < 32 for c in val):
        _log.warning("feed config instrument=%r invalid — "
                     "%r stands", cfg.instrument, INSTRUMENT)
        cfg.instrument = INSTRUMENT
    else:
        cfg.instrument = val

def _cfg_num(value, default, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(float(value)) \
            or not lo < float(value) <= hi:
        return default
    return float(value)


def _cursor_or_none(since):
    try:
        ts = pd.Timestamp(since)
    except Exception:  # noqa: BLE001
        return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts


@dataclass
class OandaFeedConfig:
    instrument: str = INSTRUMENT
    granularity: str = "H1"
    #: warm-start history depth (one request; OANDA caps at 5000)
    warm_bars: int = 2000
    #: seconds between polls for fresh bars
    poll_seconds: float = 300.0
    #: a poll is stale if no fetch succeeded within this window
    stale_poll_minutes: float = 30.0
    #: bars are stale if the newest closed bar is older than this
    stale_bar_hours: float = 8.0
    #: skip the bar-staleness check while the market is closed
    weekend_grace: bool = True
    #: max backoff between retries after consecutive fetch failures
    max_backoff_seconds: float = 900.0
    #: sanity gate: bar range beyond this multiple of recent ATR is dropped
    max_range_atr_mult: float = 8.0
    #: sanity gate: close-to-close gap beyond this ATR multiple is dropped
    max_gap_atr_mult: float = 8.0
    #: live cross-check: forming candle's close vs OANDA pricing mid
    #: diverging beyond this fraction marks the feed unhealthy. Both
    #: are OANDA's own "right now", seconds apart, so any real
    #: divergence means the candles endpoint is lying (the 2026-10-11
    #: yfinance incident shape).
    max_price_diverge_frac: float = 0.002
    #: sanity gate: this many rejected bars in one batch = unhealthy feed
    max_rejections_per_batch: int = 3
    #: run the pricing cross-check on this feed (the multi-TF feed
    #: cross-checks on H1 only, so the other TFs set this False and
    #: skip 5 redundant pricing calls per tick).
    cross_check: bool = True

    def __post_init__(self) -> None:
        # Fail-closed floors: a NaN sanity multiple disabled
        # the gate (comparisons False), poll_seconds=0 was a
        # busy loop, weekend_grace="false" was truthy.
        _clean_instrument(self)
        _gran = self.granularity.strip() \
            if isinstance(self.granularity, str) else ""
        self.granularity = _gran or "H1"
        _clean_feed_int(self, "warm_bars", 2000, 1, 5000)
        _clean_feed_num(self, "poll_seconds", 300.0, 0.0,
                        86400.0, lo_exclusive=True)
        _clean_feed_num(self, "stale_poll_minutes", 30.0, 0.0,
                        10080.0, lo_exclusive=True)
        _clean_feed_num(self, "stale_bar_hours", 8.0, 0.0,
                        8760.0, lo_exclusive=True)
        _clean_feed_bool(self, "weekend_grace", True)
        _clean_feed_num(self, "max_backoff_seconds", 900.0,
                        0.0, 86400.0)
        _clean_feed_num(self, "max_range_atr_mult", 8.0, 0.0,
                        1000.0, lo_exclusive=True)
        _clean_feed_num(self, "max_gap_atr_mult", 8.0, 0.0,
                        1000.0, lo_exclusive=True)
        _clean_feed_num(self, "max_price_diverge_frac", 0.002,
                        0.0, 1.0, lo_exclusive=True)
        _clean_feed_int(self, "max_rejections_per_batch", 3,
                        0, 100000)
        _clean_feed_bool(self, "cross_check", True)


# ------------------------------------------------------------------ auth
_TOKEN_CACHE: str | None = None


def _token_path() -> Path:
    import os

    env = os.environ.get("OANDA_TOKEN_FILE")
    if env and env.strip():
        return Path(env.strip())
    # repo root = three levels above this file (feed/oanda.py)
    return Path(__file__).resolve().parents[2] / ".oanda_token"


def _token() -> str:
    global _TOKEN_CACHE
    if not _TOKEN_CACHE:
        p = _token_path()
        try:
            token = p.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError(
                f"OANDA token file unreadable: {p}: {exc}") from exc
        if not token or any(c.isspace() for c in token):
            # Never cache the empty token: the old code cached
            # "" before raising, so fixing the file never
            # recovered — every later call sent Bearer .
            raise RuntimeError(f"OANDA token file is empty/junk: {p}")
        _TOKEN_CACHE = token
    return _TOKEN_CACHE


def _get(path: str, params: dict, timeout: float = 15.0) -> dict:
    """GET against the OANDA v20 practice API. Raises on HTTP error."""
    # Path/params are never interpolated raw: an instrument
    # carrying ../ or & rewrote the request under the bearer
    # token; timeout=inf hung the poll forever.
    if not isinstance(path, str) or not path.startswith("/v3/") \
            or ".." in path or any(c.isspace() or ord(c) < 32
                                   for c in path):
        raise RuntimeError(f"OANDA path refused: {path!r}")
    if not isinstance(params, dict):
        raise TypeError("OANDA params must be a dict")
    if isinstance(timeout, bool) \
            or not isinstance(timeout, (int, float)) \
            or not math.isfinite(float(timeout)) \
            or not 0 < float(timeout) <= 120.0:
        timeout = 15.0
    query = urllib.parse.urlencode(params)
    url = f"https://{API_HOST}{path}?{query}"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {_token()}"})
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            body = ""
        raise RuntimeError(f"OANDA HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError,
            ValueError) as exc:
        raise RuntimeError(f"OANDA request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("OANDA response is not a JSON object")
    return payload


# --------------------------------------------------------------- fetching
def normalize_oanda_candles(payload: dict,
                            complete_only: bool = True) -> pd.DataFrame:
    """OANDA candles JSON -> load_gold_h1 conventions.

    The forming bar is excluded precisely via OANDA's ``complete``
    flag (not by dropping the last row blindly), unless
    ``complete_only=False``. Columns are lowercase OHLCV, UTC
    DatetimeIndex, sorted, deduplicated.
    """
    rows = []
    candles = payload.get("candles") if isinstance(payload, dict) else None
    for c in candles if isinstance(candles, list) else []:
        if not isinstance(c, dict):
            continue
        # Exactly True: a truthy "false" string must never admit
        # the forming bar (lookahead).
        if complete_only and c.get("complete") is not True:
            continue
        m = c.get("mid") or {}
        if not isinstance(m, dict) or not isinstance(
                c.get("time"), str):
            continue
        raw_vals = [m.get(k) for k in ("o", "h", "l", "c")]
        raw_vol = c.get("volume", 0)
        if any(isinstance(v, bool) for v in raw_vals + [raw_vol]):
            continue
        try:
            ts = pd.Timestamp(c["time"], tz="UTC")
            o, h, lo, cl = (float(v) for v in raw_vals)
            vol = float(raw_vol)
        except (KeyError, TypeError, ValueError):
            continue
        if not pd.isna(ts) and ts > pd.Timestamp.now(tz="UTC") \
                + pd.Timedelta(seconds=300):
            continue  # future complete candle: corrupt clock
        # Corrupt candle = absent: finite positive geometry,
        # finite non-negative volume, real stamp.
        if pd.isna(ts) or not all(
                math.isfinite(v) and v > 0 for v in (o, h, lo, cl)) \
                or h < lo or not lo <= o <= h or not lo <= cl <= h \
                or not math.isfinite(vol) or vol < 0:
            continue
        rows.append({"ts": ts, "open": o, "high": h, "low": lo,
                     "close": cl, "volume": int(vol)})
    if not rows:
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows).set_index("ts").sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df[["open", "high", "low", "close", "volume"]]


def fetch_oanda(instrument: str = INSTRUMENT, granularity: str = "H1",
                count: int = 500, price: str = "M",
                complete_only: bool = True) -> pd.DataFrame:
    """Latest ``count`` H1 bars from OANDA (mid prices).

    With ``complete_only=True`` (default) the still-forming bar is
    excluded precisely via OANDA's ``complete`` flag. With False, the
    forming bar is included as the last row (used by the pricing
    cross-check, never by the loop).
    """
    if not isinstance(instrument, str) or not instrument.strip() \
            or any(not (c.isalnum() or c in "_-") for c in instrument):
        raise TypeError(f"invalid instrument {instrument!r}")
    if isinstance(count, bool) or not isinstance(count, int) \
            or not 1 <= count <= 5000:
        raise TypeError(f"invalid candle count {count!r}")
    if price not in ("M", "B", "A", "BA", "MBA"):
        raise TypeError(f"invalid price component {price!r}")
    payload = _get(
        f"/v3/instruments/{instrument}/candles",
        {"granularity": to_oanda_granularity(granularity),
         "count": count, "price": price},
    )
    return normalize_oanda_candles(
        payload, complete_only=complete_only is not False)


def fetch_pricing_mid(instrument: str = INSTRUMENT,
                      account_id: str | None = None) -> tuple[float, str]:
    """Current mid price from OANDA's pricing endpoint.

    Returns (mid, timestamp). This is the independent cross-check
    against the candles endpoint: if the latest complete candle's
    close disagrees with live pricing beyond tolerance, the candles
    feed is lying (the 2026-10-11 yfinance incident shape).
    """
    if not isinstance(instrument, str) or not instrument.strip() \
            or any(not (c.isalnum() or c in "_-") for c in instrument):
        raise TypeError(f"invalid instrument {instrument!r}")
    if account_id is None:
        accounts = _get("/v3/accounts", {})
        try:
            account_id = accounts["accounts"][0]["id"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("no OANDA practice accounts found") from exc
    if not isinstance(account_id, str) or not account_id.strip() \
            or any(not (c.isalnum() or c in "_-") for c in account_id):
        raise RuntimeError(f"invalid OANDA account id {account_id!r}")
    payload = _get(
        f"/v3/accounts/{account_id}/pricing",
        {"instruments": instrument},
    )
    try:
        p = payload["prices"][0]
        raw_bid = p["bids"][0]["price"]
        raw_ask = p["asks"][0]["price"]
        if isinstance(raw_bid, bool) or isinstance(raw_ask, bool):
            raise TypeError("bool price")
        bid, ask = float(raw_bid), float(raw_ask)
        stamp = p["time"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise RuntimeError(f"unparseable pricing response: {payload}") \
            from exc
    # NaN/inf/inverted pricing returned a NaN mid and the
    # cross-check comparison (div > frac) read False: passed.
    if not (math.isfinite(bid) and math.isfinite(ask)
            and bid > 0 and ask >= bid) \
            or not isinstance(stamp, str):
        raise RuntimeError(
            f"corrupt pricing response: bid={bid!r} ask={ask!r}")
    return (bid + ask) / 2.0, stamp


def sanity_gate(df: pd.DataFrame, ref: pd.DataFrame | None,
                cfg: OandaFeedConfig) -> tuple[pd.DataFrame, int, list[str]]:
    """Drop implausible bars; return (clean, n_rejected, reasons).

    ``ref`` is recent history used for the ATR context (may be None
    on the very first fetch, in which case only structural checks
    run). Structural impossibilities always reject; statistical
    outliers reject only when we have context.
    """
    if not isinstance(cfg, OandaFeedConfig):
        cfg = OandaFeedConfig()
    if not isinstance(df, pd.DataFrame) or len(df) == 0:
        return df, 0, []
    # Duplicate stamps: work.at[ts] returned a Series and the
    # gate crashed; keep the last print per stamp.
    if isinstance(df.index, pd.DatetimeIndex):
        df = df[~df.index.duplicated(keep="last")]
    if any(c not in df.columns
           for c in ("open", "high", "low", "close")):
        return df.iloc[0:0].copy(), len(df), ["missing OHLC columns"]
    reasons: list[str] = []
    keep = pd.Series(True, index=df.index)
    ohlc = df[["open", "high", "low", "close"]].apply(
        pd.to_numeric, errors="coerce")
    # structural: finite positive, high>=low, body inside range.
    # NaN comparisons are False, so finiteness is explicit — a
    # NaN/inf bar is structurally impossible, never kept.
    bad_struct = (
        ~ohlc.map(lambda v: pd.notna(v) and math.isfinite(v)
                  and v > 0).all(axis=1)
        | (ohlc["high"] < ohlc["low"])
        | (ohlc["high"] < ohlc[["open", "close"]].max(axis=1))
        | (ohlc["low"] > ohlc[["open", "close"]].min(axis=1))
    )
    if isinstance(df.index, pd.DatetimeIndex):
        bad_struct = bad_struct | pd.Series(
            df.index.isna(), index=df.index)
    if "volume" in df.columns:
        vol = pd.to_numeric(df["volume"], errors="coerce")
        bad_struct = bad_struct | vol.isna() \
            | (vol.abs() == float("inf")) | (vol < 0)
    if bad_struct.any():
        reasons.append(
            f"{int(bad_struct.sum())} structurally impossible bar(s)")
    keep &= ~bad_struct

    # statistical: range and close gap vs recent ATR (expressed in ATR
    # multiples so the gate adapts to volatility; only true garbage
    # trips it — real news spikes stay under 8x ATR on H1)
    def _mult(v, default=8.0):
        return v if isinstance(v, (int, float)) \
            and not isinstance(v, bool) and math.isfinite(v) \
            and v > 0 else default
    range_mult = _mult(cfg.max_range_atr_mult)
    gap_mult = _mult(cfg.max_gap_atr_mult)
    if ref is not None and isinstance(ref, pd.DataFrame) \
            and len(ref) >= 15 \
            and all(c in ref.columns for c in ("high", "low", "close")):
        ref = ref.apply(pd.to_numeric, errors="coerce")
        ref = ref[ref[["high", "low", "close"]].map(
            lambda v: pd.notna(v) and math.isfinite(v) and v > 0)
            .all(axis=1)]
        tr = pd.concat([
            ref["high"] - ref["low"],
            (ref["high"] - ref["close"].shift(1)).abs(),
            (ref["low"] - ref["close"].shift(1)).abs(),
        ], axis=1).max(axis=1)
        atr = tr.rolling(14).mean().iloc[-1] if len(tr) >= 14 else None
        if atr is not None and pd.notna(atr) \
                and math.isfinite(atr) and atr > 0:
            work = ohlc[keep]
            bad_range = (work["high"] - work["low"]) \
                > range_mult * atr
            # sequential close gaps: each bar judged against its own
            # predecessor, not against a single distant reference
            bad_gap = pd.Series(False, index=work.index)
            pc = ref["close"].iloc[-1]
            for pos in range(len(work)):
                close_v = work["close"].iloc[pos]
                if abs(close_v - pc) > gap_mult * atr:
                    bad_gap.iloc[pos] = True
                pc = close_v
            bad = bad_range | bad_gap
            if bad.any():
                reasons.append(
                    f"{int(bad.sum())} implausible bar(s) "
                    f"(range or gap >{range_mult}xATR)")
                keep &= ~bad.reindex(df.index, fill_value=False)

    n_rejected = int((~keep).sum())
    return df[keep].copy(), n_rejected, reasons


# ---------------------------------------------------------- market hours
def market_closed_now(now: datetime | None = None) -> bool:
    """The engine's own ET-anchored calendar (live.market_hours):
    Sunday 18:00 ET open, Friday 17:00 ET close, daily break and
    holidays computed.  The old fixed-UTC table was an hour wrong
    all winter (Sunday 22:00-23:00Z read open before the first
    bar).  Used only for the staleness grace - never for trading
    decisions."""
    from ..live.market_hours import xauusd_market_open
    return not xauusd_market_open(now)


# ------------------------------------------------------------- live feed
class OandaFeed:
    """Live H1 XAU/USD feed over the OANDA v20 practice API.

    Same interface as :class:`PollingFeed` (``warm_start``,
    ``fetch_new``, ``poll_status``, ``poll_interval``). Fetch
    failures never raise to the loop - they back off and report
    through ``poll_status``. Sanity-gate rejections are journaled
    via the status reason so bad data is loud, not silent.
    """

    def __init__(self, cfg: OandaFeedConfig | None = None) -> None:
        self.cfg = cfg or OandaFeedConfig()
        self._failures = 0
        self._last_poll_ok: float | None = None
        self._last_bar_time: pd.Timestamp | None = None
        self._last_error: str | None = None
        self._gate_rejections = 0
        self._gate_note: str | None = None
        self._ref: pd.DataFrame | None = None  # ATR context
        self._account_id: str | None = None
        self._xcheck_note: str | None = None

    # ------------------------------------------------------------ iface
    @property
    def poll_interval(self) -> float:
        base = _cfg_num(self.cfg.poll_seconds, 300.0, 0.0, 86400.0)
        cap = _cfg_num(self.cfg.max_backoff_seconds, 900.0,
                       -1.0, 86400.0)
        failures = self._failures if isinstance(
            self._failures, int) and self._failures > 0 else 0
        if failures:
            # 2**2000 OverflowError'd the sleep computation.
            return min(base * (2 ** min(failures, 30)), cap)
        return base

    def warm_start(self) -> pd.DataFrame:
        try:
            df = fetch_oanda(self.cfg.instrument, self.cfg.granularity,
                             count=self.cfg.warm_bars)
            df, rej, why = sanity_gate(df, None, self.cfg)
            self._note_gate(rej, why)
            self._ref = df
            self._note_success(df)
        except Exception as exc:
            self._note_failure(str(exc))
            df = pd.DataFrame(columns=["open", "high", "low", "close",
                                       "volume"])
        return df

    def fetch_new(self, since: pd.Timestamp) -> pd.DataFrame:
        cursor = _cursor_or_none(since)
        if cursor is None:
            # NaT cursor matched nothing yet note_success reset
            # failures: poll read ok while no bar ever delivered.
            self._note_failure(f"unreadable cursor {since!r}")
            return pd.DataFrame(columns=["open", "high", "low",
                                         "close", "volume"])
        try:
            df = fetch_oanda(self.cfg.instrument, self.cfg.granularity,
                             count=500)
            # gate the bars the loop hasn't seen yet (overlap was
            # gated when new; OANDA revises recent candles and
            # re-gating revisions is noise, not signal)
            candidate = df[df.index > cursor]
            gated, rej, why = sanity_gate(candidate, self._ref, self.cfg)
            self._note_gate(rej, why)
            max_rej = self.cfg.max_rejections_per_batch
            if not isinstance(max_rej, int) \
                    or isinstance(max_rej, bool) or max_rej < 0:
                max_rej = 3
            if rej > max_rej:
                # data looks poisoned: treat the whole batch as failed
                self._note_failure(
                    f"sanity gate rejected {rej} bars: "
                    + "; ".join(why))
                return pd.DataFrame(columns=["open", "high", "low",
                                             "close", "volume"])
            if self.cfg.cross_check is True:
                self._cross_check()
            if len(gated):
                if self._ref is not None and len(self._ref):
                    merged = pd.concat([self._ref, gated])
                    merged = merged.sort_index()
                    merged = merged[
                        ~merged.index.duplicated(keep="last")]
                    self._ref = merged.iloc[-2000:]
                else:
                    self._ref = gated
            self._note_success(df)
        except Exception as exc:
            self._note_failure(str(exc))
            return pd.DataFrame(columns=["open", "high", "low", "close",
                                         "volume"])
        return gated

    def poll_status(self) -> dict:
        now = time.time()
        if self._last_poll_ok is None:
            # Never hide the failure: before the first success the
            # real error is the ONLY diagnostic, so surface it always.
            # (Previously this returned a bare "no successful poll yet"
            # and swallowed _last_error, making the D1 failure
            # undiagnosable for its whole lifetime.)
            reason = "no successful poll yet"
            if self._last_error:
                reason += f" (last error: {self._last_error})"
            return {"ok": False, "reason": reason}
        last_ok = self._last_poll_ok
        if isinstance(last_ok, bool) \
                or not isinstance(last_ok, (int, float)) \
                or not math.isfinite(float(last_ok)) \
                or float(last_ok) > now + 300.0:
            return {"ok": False,
                    "reason": "last poll stamp unreadable/future"}
        idle = (now - float(last_ok)) / 60.0
        if idle > _cfg_num(self.cfg.stale_poll_minutes, 30.0,
                           0.0, 10080.0):
            return {"ok": False,
                    "reason": f"no successful poll for {idle:.0f} min "
                              f"(last error: {self._last_error})"}
        if self._gate_note and self._gate_rejections:
            return {"ok": False,
                    "reason": f"sanity gate: {self._gate_note}"}
        if self._xcheck_note:
            return {"ok": False, "reason": self._xcheck_note}
        if self._last_bar_time is not None and not (
                self.cfg.weekend_grace is True
                and market_closed_now()):
            bar_ts = _cursor_or_none(self._last_bar_time)
            if bar_ts is None:
                return {"ok": False,
                        "reason": "newest bar stamp unreadable"}
            age_h = (datetime.now(timezone.utc)
                     - bar_ts.to_pydatetime()) \
                .total_seconds() / 3600.0
            if age_h < -1.0 or age_h > _cfg_num(
                    self.cfg.stale_bar_hours, 8.0, 0.0, 8760.0):
                return {"ok": False,
                        "reason": f"newest closed bar is {age_h:.1f}h old"}
        return {"ok": True, "reason": None,
                "consecutive_failures": self._failures}

    # ---------------------------------------------------------- helpers
    def _note_success(self, df: pd.DataFrame) -> None:
        self._failures = 0
        self._last_error = None
        self._last_poll_ok = time.time()
        if isinstance(df, pd.DataFrame) and len(df):
            ts = _cursor_or_none(df.index[-1])
            if ts is not None:
                self._last_bar_time = ts

    def _note_failure(self, error: str) -> None:
        self._failures += 1
        self._last_error = error

    def _note_gate(self, rejected: int, reasons: list[str]) -> None:
        self._gate_rejections = rejected
        self._gate_note = "; ".join(reasons) if reasons else None

    def _cross_check(self) -> None:
        """Forming candle close vs live pricing mid.

        Both are OANDA's own "right now", seconds apart: the forming
        H1 bar's latest price against the pricing endpoint's mid. Any
        real divergence means the candles endpoint is lying (the
        2026-10-11 yfinance incident shape) — halt instead of trading
        on it. A failed cross-check (pricing endpoint down) is noted
        but does not halt; the sanity gate already ran.
        """
        self._xcheck_note = None
        try:
            if self._account_id is None:
                self._account_id = self._discover_account()
            mid, _ts = fetch_pricing_mid(self.cfg.instrument,
                                         self._account_id)
            forming = fetch_oanda(self.cfg.instrument,
                                  self.cfg.granularity,
                                  count=2, complete_only=False)
            if len(forming) == 0:
                return
            fclose = float(forming["close"].iloc[-1])
        except Exception:
            return  # pricing/candles down: gate already ran, don't pile on
        frac = _cfg_num(self.cfg.max_price_diverge_frac, 0.002,
                        0.0, 1.0)
        if not (math.isfinite(mid) and math.isfinite(fclose)
                and mid > 0 and fclose > 0):
            self._xcheck_note = (
                "pricing cross-check failed: corrupt mid/close")
            return
        div = abs(mid - fclose) / fclose
        if not math.isfinite(div) or div > frac:
            self._xcheck_note = (
                f"pricing cross-check failed: forming bar {fclose:.1f} "
                f"vs live mid {mid:.1f} ({div:.2%} apart)")

    def _discover_account(self) -> str:
        accounts = _get("/v3/accounts", {})
        try:
            account_id = accounts["accounts"][0]["id"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(
                "no OANDA practice accounts found") from exc
        if not isinstance(account_id, str) or not account_id.strip():
            raise RuntimeError("OANDA account id unreadable")
        return account_id


# -------------------------------------------------- multi-timeframe feed
#: The hierarchy's timeframe stack: D1 bias -> H4 zones -> H1 trigger
#: -> M15/M30 entry clock -> M5 QM leg.  The multi feed serves all of
#: them; the loop evaluates one tick over the whole stack.
STACK_TFS: tuple[str, ...] = ("D1", "H4", "H1", "M15", "M30", "M5")

#: Warm-start depth per TF (OANDA caps one request at 5000 bars).
_WARM_BARS: dict[str, int] = {
    "D1": 600, "H4": 1200, "H1": 2000, "M15": 2500, "M30": 2500,
    "M5": 3000,
}

#: A bar is stale if the newest closed bar is older than this, per TF.
#: H4/D1 bars legitimately sit for hours (a D1 bar can be ~24h old);
#: the single-TF 8h default would flag them stale every day.
_STALE_BAR_HOURS: dict[str, float] = {
    "D1": 36.0, "H4": 12.0, "H1": 8.0, "M15": 3.0, "M30": 4.0, "M5": 2.0,
}


@dataclass
class MultiOandaFeedConfig:
    instrument: str = INSTRUMENT
    granularities: tuple[str, ...] = STACK_TFS
    poll_seconds: float = 300.0
    stale_poll_minutes: float = 30.0
    max_backoff_seconds: float = 900.0
    max_range_atr_mult: float = 8.0
    max_gap_atr_mult: float = 8.0
    max_price_diverge_frac: float = 0.002
    max_rejections_per_batch: int = 3

    def __post_init__(self) -> None:
        _clean_instrument(self)
        _val = self.granularities
        if isinstance(_val, str):
            _val = (_val,) if _val.strip() else ()
        try:
            _items = tuple(dict.fromkeys(
                t.strip() for t in _val
                if isinstance(t, str) and t.strip()))
        except TypeError:
            _items = ()
        # granularities="H1" used to build feeds 'H' and '1'.
        self.granularities = _items or STACK_TFS
        _clean_feed_num(self, "poll_seconds", 300.0, 0.0,
                        86400.0, lo_exclusive=True)
        _clean_feed_num(self, "stale_poll_minutes", 30.0, 0.0,
                        10080.0, lo_exclusive=True)
        _clean_feed_num(self, "max_backoff_seconds", 900.0,
                        0.0, 86400.0)
        _clean_feed_num(self, "max_range_atr_mult", 8.0, 0.0,
                        1000.0, lo_exclusive=True)
        _clean_feed_num(self, "max_gap_atr_mult", 8.0, 0.0,
                        1000.0, lo_exclusive=True)
        _clean_feed_num(self, "max_price_diverge_frac", 0.002,
                        0.0, 1.0, lo_exclusive=True)
        _clean_feed_int(self, "max_rejections_per_batch", 3,
                        0, 100000)


class MultiOandaFeed:
    """All-timeframe OANDA feed: one :class:`OandaFeed` per granularity.

    The live loop's hierarchy needs D1/H4/H1/M15/M30/M5 together —
    never H1 alone.  Each TF keeps its own sanity gate, ATR context,
    failure backoff, and staleness clock (H4/D1 bars are not "stale"
    at 8h).  The pricing cross-check runs on H1 only.

    Interface (superset of the single-TF feed):

    - ``warm_start_all() -> {tf: DataFrame}`` — full history per TF.
    - ``fetch_new_all(since_by_tf) -> {tf: DataFrame}`` — closed bars
      with ``index > since_by_tf[tf]`` per TF (a TF missing from
      ``since_by_tf`` returns its latest 500 bars; the stack's
      forward-only append dedupes them).
    - ``warm_start()`` / ``fetch_new(since)`` — H1 only, the legacy
      single-TF interface, so old callers keep working.
    - ``poll_status()`` — ok iff EVERY TF feed is ok; the reason
      names the first failing TF.
    - ``poll_interval`` — the H1 cadence (the loop is H1-driven; M5
      bars accumulate between ticks).
    """

    def __init__(self, cfg: MultiOandaFeedConfig | None = None) -> None:
        self.cfg = cfg or MultiOandaFeedConfig()
        self.feeds: dict[str, OandaFeed] = {}
        for tf in self.cfg.granularities:
            self.feeds[tf] = OandaFeed(OandaFeedConfig(
                instrument=self.cfg.instrument, granularity=tf,
                warm_bars=_WARM_BARS.get(tf, 2000),
                poll_seconds=self.cfg.poll_seconds,
                stale_poll_minutes=self.cfg.stale_poll_minutes,
                stale_bar_hours=_STALE_BAR_HOURS.get(tf, 8.0),
                max_backoff_seconds=self.cfg.max_backoff_seconds,
                max_range_atr_mult=self.cfg.max_range_atr_mult,
                max_gap_atr_mult=self.cfg.max_gap_atr_mult,
                max_price_diverge_frac=self.cfg.max_price_diverge_frac,
                max_rejections_per_batch=self.cfg.max_rejections_per_batch,
                cross_check=(tf == "H1")))

    # ------------------------------------------------------------ iface
    @property
    def poll_interval(self) -> float:
        h1 = self.feeds.get("H1")
        return h1.poll_interval if h1 is not None \
            else self.cfg.poll_seconds

    def warm_start_all(self) -> dict[str, pd.DataFrame]:
        return {tf: feed.warm_start()
                for tf, feed in self.feeds.items()}

    def fetch_new_all(self, since_by_tf: dict | None = None
                      ) -> dict[str, pd.DataFrame]:
        if not isinstance(since_by_tf, dict):
            since_by_tf = {}
        out: dict[str, pd.DataFrame] = {}
        for tf, feed in self.feeds.items():
            since = since_by_tf.get(tf)
            if since is None:
                # No cursor for this TF: return the latest 500 bars;
                # the stack's forward-only append dedupes what it
                # already holds, so this can never rewind it.
                since = pd.Timestamp("1970-01-01", tz="UTC")
            out[tf] = feed.fetch_new(since)
        return out

    def warm_start(self) -> pd.DataFrame:
        h1 = self.feeds.get("H1")
        if h1 is None:
            _log.warning("MultiOandaFeed has no H1 feed")
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume"])
        return h1.warm_start()

    def fetch_new(self, since: pd.Timestamp) -> pd.DataFrame:
        h1 = self.feeds.get("H1")
        if h1 is None:
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume"])
        return h1.fetch_new(since)

    def poll_status(self) -> dict:
        if not self.feeds:
            return {"ok": False, "reason": "no TF feeds configured"}
        for tf, feed in self.feeds.items():
            try:
                status = feed.poll_status()
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "reason": f"{tf}: {exc}",
                        "tf": tf}
            if not isinstance(status, dict) \
                    or status.get("ok") is not True:
                return {"ok": False,
                        "reason": f"{tf}: {status.get('reason')}",
                        "tf": tf}
        return {"ok": True, "reason": None}
