"""Data adapter: real/public sources labelled, synthetic labelled,
closed-bucket aggregation, paper-only reports. No network in tests."""
import csv
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.scalping.data_adapter import (
    PROXIES, aggregate, default_costs, load_csv, replay_symbol,
    synthetic_1m,
)
from goldenswing.scalping.one_setup import Bar, live_allowed


def _bars(n, start=datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)):
    return tuple(Bar(start + timedelta(minutes=i), 100 + i * 0.1,
                     100.2 + i * 0.1, 99.9 + i * 0.1, 100.1 + i * 0.1)
                 for i in range(n))


def test_proxies_labelled_not_spot():
    assert PROXIES["XAUUSD"][0] == "GC=F"
    assert "proxy, not spot" in PROXIES["XAUUSD"][1]
    assert PROXIES["US30"][0] == "YM=F"
    assert "proxy, not spot" in PROXIES["US30"][1]


def test_aggregate_closed_buckets_only():
    bars = _bars(12)  # 12:00..12:11 -> buckets 12:00, 12:05 closed; 12:10 open
    agg = aggregate(bars, 5)
    assert len(agg) == 2
    assert agg[0].time == datetime(2026, 1, 5, 12, 5, tzinfo=timezone.utc)
    assert agg[0].open == bars[0].open
    assert agg[0].close == bars[4].close
    assert agg[0].high == max(b.high for b in bars[:5])
    assert agg[0].low == min(b.low for b in bars[:5])


def test_aggregate_rejects_bad_minutes():
    with pytest.raises(ValueError):
        aggregate(_bars(5), 0)


def test_load_csv_oanda_shape(tmp_path):
    path = tmp_path / "x.csv"
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ts", "open", "high", "low", "close", "volume"])
        w.writerow(["2026-04-01 00:05:00+00:00", 11, 12, 10, 11.5, 5])
        w.writerow(["2026-04-01 00:00:00+00:00", 10, 11, 9, 10.5, 5])
        w.writerow(["2026-04-01 00:00:00+00:00", 99, 99, 99, 99, 5])  # dup
        w.writerow(["bad", "x", "x", "x", "x", 0])  # skipped
    bars = load_csv(path)
    assert len(bars) == 2
    assert bars[0].close == 10.5  # sorted, first duplicate wins


def test_load_csv_bad_header(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("a,b,c\n1,2,3\n")
    with pytest.raises(ValueError):
        load_csv(path)


def test_synthetic_labelled_and_replay_paper_only():
    bars = synthetic_1m(600, seed=3)
    report = replay_symbol("XAUUSD", bars, "SYNTHETIC test")
    assert report.live_allowed is False
    assert live_allowed is False
    assert "SYNTHETIC" in report.summary()
    assert "paper only" in report.summary()
    assert report.bars_5m == 120


def test_empty_series_no_claim():
    report = replay_symbol("US30", (), "none")
    assert report.result.sample == 0
    assert "no claim" in report.summary()


def test_default_costs_positive():
    for symbol in ("XAUUSD", "US30"):
        spread, slippage = default_costs(symbol)
        assert spread > 0 and slippage > 0
