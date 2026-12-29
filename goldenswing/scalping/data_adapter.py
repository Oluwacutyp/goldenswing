"""Real/public data adapter for the one-setup scalping replay.

Sources, in honesty order:
  1. Local CSV in the repo's OANDA shape (ts,open,high,low,close,
     volume) or generic time/open/high/low/close headers.
  2. Yahoo Finance public chart API (no key). Spot symbols
     XAUUSD / US30 are NOT on Yahoo (404, checked 2026-12-29), so
     the labelled proxies are GC=F (COMEX gold futures, XAUUSD
     proxy) and YM=F (CBOT Dow futures, US30 proxy). Proxy is
     named in every report; never relabelled as spot.
  3. Synthetic bars, only when explicitly requested and always
     labelled synthetic. Synthetic results prove plumbing, never
     edge.

5m bias bars are aggregated from the same real 1m series
(closed buckets only) so bias and trigger share one clock and
one instrument. Replay stays paper only: live_allowed=False,
forecast gate untouched, no order path, no profit claim.
"""
from __future__ import annotations

import csv
import json
import math
import random
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Sequence

from .one_setup import Bar, Guardrails, ReplayResult, ScalpConfig, replay

live_allowed = False

# Yahoo symbol -> (desk name, honesty label)
PROXIES = {
    "XAUUSD": ("GC=F", "GC=F COMEX gold futures (XAUUSD proxy, not spot)"),
    "US30": ("YM=F", "YM=F CBOT Dow futures (US30 proxy, not spot)"),
}


@dataclass(frozen=True)
class SymbolReport:
    symbol: str
    source: str            # exact source label, proxy/synthetic named
    bars_1m: int
    bars_5m: int
    first: Optional[datetime]
    last: Optional[datetime]
    result: ReplayResult
    live_allowed: bool = False

    def summary(self) -> str:
        r = self.result
        head = (f"{self.symbol} [{self.source}] 1m={self.bars_1m} "
                f"5m={self.bars_5m} {self.first}..{self.last}")
        if not r.sample:
            return head + " | sample=0, no claim made (paper only)"
        return (head + f" | sample={r.sample} "
                f"winrate={r.winrate:.1%} avgR={r.avg_r:+.3f} "
                f"totalR={r.total_r:+.2f} maxDD={r.max_drawdown_r:.2f}R "
                f"(paper only, live_allowed=False, no profit claim)")


def _parse_ts(raw: str) -> datetime:
    raw = raw.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(raw)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load_csv(path) -> tuple:
    """Load OHLC bars from CSV. Bad rows are skipped and counted
    in the returned bars only if geometry is valid; rows are
    sorted by time, duplicates by timestamp dropped (first wins)."""
    rows = []
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        fields = {f.lower(): f for f in (reader.fieldnames or [])}
        tkey = next((fields[k] for k in
                     ("ts", "time", "timestamp", "date", "datetime")
                     if k in fields), None)
        if tkey is None or not all(k in fields for k in
                                   ("open", "high", "low", "close")):
            raise ValueError(f"unrecognised CSV header: {reader.fieldnames}")
        for row in reader:
            try:
                bar = Bar(_parse_ts(row[tkey]),
                          float(row[fields["open"]]),
                          float(row[fields["high"]]),
                          float(row[fields["low"]]),
                          float(row[fields["close"]]))
            except (ValueError, TypeError, KeyError):
                continue
            rows.append(bar)
    rows.sort(key=lambda b: b.time)
    seen, out = set(), []
    for b in rows:
        if b.time not in seen:
            seen.add(b.time)
            out.append(b)
    return tuple(out)


def aggregate(bars: Sequence[Bar], minutes: int = 5) -> tuple:
    """Aggregate 1m bars into closed N-minute buckets aligned to
    the epoch. A bucket is emitted only when its last constituent
    minute is present, so a still-forming bucket never leaks
    into bias. Bucket time = bucket close time (start+minutes),
    matching replay()'s 'bias closed by trigger time' rule."""
    if minutes < 1:
        raise ValueError("minutes must be >= 1")
    buckets: dict = {}
    for b in bars:
        epoch = int(b.time.timestamp())
        start = epoch - (epoch % (minutes * 60))
        buckets.setdefault(start, []).append(b)
    out = []
    for start in sorted(buckets):
        group = sorted(buckets[start], key=lambda b: b.time)
        last_minute = start + (minutes - 1) * 60
        if int(group[-1].time.timestamp()) < last_minute:
            continue  # bucket not closed yet
        out.append(Bar(
            datetime.fromtimestamp(start + minutes * 60, timezone.utc),
            group[0].open,
            max(b.high for b in group),
            min(b.low for b in group),
            group[-1].close))
    return tuple(out)


def fetch_yahoo_1m(symbol: str, range_: str = "7d",
                   timeout: float = 30.0) -> tuple:
    """Fetch real public 1m bars. Returns (bars, source_label).
    Raises on HTTP/parse failure; caller decides fallback, this
    never silently substitutes synthetic data."""
    desk = symbol.upper()
    yahoo, label = PROXIES.get(desk, (symbol, f"{symbol} (Yahoo)"))
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(yahoo, safe="")
           + f"?interval=1m&range={urllib.parse.quote(range_)}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.load(resp)
    result = payload["chart"]["result"][0]
    stamps = result.get("timestamp") or []
    quote = result["indicators"]["quote"][0]
    bars = []
    for i, ts in enumerate(stamps):
        o, h, l, c = (quote[k][i] for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        try:
            bars.append(Bar(datetime.fromtimestamp(ts, timezone.utc),
                            float(o), float(h), float(l), float(c)))
        except ValueError:
            continue
    bars.sort(key=lambda b: b.time)
    return tuple(bars), f"Yahoo public 1m/{range_} {label}"


def synthetic_1m(n: int = 3000, seed: int = 7,
                 start_price: float = 100.0) -> tuple:
    """Labelled synthetic random-walk 1m bars. Plumbing proof
    only; a synthetic sample says nothing about any market."""
    rng = random.Random(seed)
    t0 = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)
    price, bars = start_price, []
    for i in range(n):
        drift = 0.02 * math.sin(i / 180.0)
        o = price
        c = max(1.0, o + drift + rng.gauss(0, 0.08))
        h = max(o, c) + abs(rng.gauss(0, 0.04))
        l = min(o, c) - abs(rng.gauss(0, 0.04))
        bars.append(Bar(t0 + timedelta(minutes=i), o, h, l, c))
        price = c
    return tuple(bars)


def replay_symbol(symbol: str, bars_1m: Sequence[Bar], source: str,
                  *, spread: float = 0.0, slippage: float = 0.0,
                  cfg: ScalpConfig = ScalpConfig()) -> SymbolReport:
    """5m bias aggregated from the same 1m series, then replay.
    Fresh guardrails per symbol so one symbol's lockout never
    starves the other."""
    bias = aggregate(bars_1m, cfg.bias_timeframe_minutes)
    result = replay(bias, tuple(bars_1m), spread=spread,
                    slippage=slippage, cfg=cfg, guardrails=Guardrails())
    return SymbolReport(symbol, source, len(bars_1m), len(bias),
                        bars_1m[0].time if bars_1m else None,
                        bars_1m[-1].time if bars_1m else None, result)


def default_costs(symbol: str) -> tuple:
    """Conservative paper costs (spread, slippage) in price units.
    Ours, labelled: gold $0.30+$0.10, Dow 3.0+1.0 points."""
    return (0.30, 0.10) if symbol.upper() == "XAUUSD" else (3.0, 1.0)


def run(symbols=("XAUUSD", "US30"), range_: str = "7d",
        allow_synthetic_fallback: bool = False) -> tuple:
    """Fetch + replay each symbol. A failed fetch is reported as
    sample=0 with the error in the source label, never hidden;
    synthetic only if the caller explicitly allows it."""
    reports = []
    for symbol in symbols:
        spread, slippage = default_costs(symbol)
        try:
            bars, source = fetch_yahoo_1m(symbol, range_)
        except Exception as exc:  # named, not swallowed
            if not allow_synthetic_fallback:
                reports.append(SymbolReport(
                    symbol, f"FETCH FAILED: {type(exc).__name__}: {exc}",
                    0, 0, None, None,
                    ReplayResult((), 0, None, None, 0.0, 0.0)))
                continue
            bars = synthetic_1m()
            source = f"SYNTHETIC fallback (fetch failed: {exc})"
        reports.append(replay_symbol(symbol, bars, source,
                                     spread=spread, slippage=slippage))
    return tuple(reports)


if __name__ == "__main__":
    for report in run():
        print(report.summary())
    print("forecast BLOCKED, live_allowed=False, scanner paper only")
