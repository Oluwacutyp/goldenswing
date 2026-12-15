"""Feed degenerate round 4, slice B: news calendar coverage /
unknown state / fetch lock / vocabulary / naive timestamps,
friday-close holiday early closes, macro-news footprint,
patterns.news_pause fail-closed, trading_day_close_ns.

Probe shape on base dc915f5: a partial / future-only /
stale+future-junk calendar was accepted, cached 24h and disk
persisted; an empty/unknown calendar read NORMAL quiet; the
fetch held the lock (reads blocked) with an unbounded
resp.read; impact/country vocabulary drift silently dropped
rows and a zero-high payload read as a quiet week; naive event
timestamps were assumed UTC; friday-close ignored holiday
early closes and degenerate clocks read False; detect_macro_news
accepted NaN atr/volume, scanned the whole frame on a
naive/garbage news_ts and crashed on a string atr;
patterns.news_pause read paused=False on None/exception;
trading_day_close_ns double-added 17h on tz-aware keys;
retry_sec=0 / tiny TTL had no floor and an extreme-row flood
was served as a calendar.
"""
from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution.entry_gates import is_friday_close
from goldenswing.live import news as news_mod
from goldenswing.live.footprints import detect_macro_news
from goldenswing.live.news import NewsCalendar, _clean_events
from goldenswing.live.patterns import news_pause
from goldenswing.reader.session_timeframes import trading_day_close_ns

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)  # Thursday


def _row(title, when, country="USD", impact="High"):
    return {"title": title, "country": country, "impact": impact,
            "date": when.isoformat() if isinstance(when, datetime)
            else when}


def _cal(data, now=NOW, **kw):
    return NewsCalendar(fetcher=lambda u, t: data,
                        clock=lambda: now, **kw)


def _full_week_rows():
    """A real FF-shaped payload: rows Mon-Fri, mixed impact /
    country, one USD high print Thursday."""
    rows = []
    monday = datetime(2026, 10, 12, 0, 0, tzinfo=timezone.utc)
    for d in range(5):
        for i, hour in enumerate((1, 6, 11, 14, 18, 21)):
            rows.append(_row(
                f"Print {d}-{i}",
                monday + timedelta(days=d, hours=hour),
                country=("EUR", "GBP", "JPY", "USD")[i % 4],
                impact=("Low", "Medium", "Low", "Medium")[i % 4]))
    rows.append(_row("CPI m/m", NOW + timedelta(hours=1, minutes=30)))
    return rows


# ------------------------------------------------------- 1. coverage
def test_future_only_calendar_is_not_covering(tmp_path):
    path = tmp_path / "news.json"
    calls = []

    def fetch(u, t):
        calls.append(1)
        return [_row("CPI m/m", NOW + timedelta(days=5))]

    cal = NewsCalendar(cache_path=path, fetcher=fetch,
                       clock=lambda: NOW)
    # Next week's slice says nothing about this week: failed
    # fetch -> fallback (no NFP in range) + UNKNOWN, never
    # accepted, never disk-persisted, retry bounded.
    assert cal.events() == []
    st = cal.execution_state()
    assert st.regime == "UNKNOWN" and st.degraded is True
    assert not path.exists()
    cal.events()
    assert len(calls) == 1


def test_stale_plus_future_junk_is_not_covering(tmp_path):
    path = tmp_path / "news.json"
    cal = _cal([_row("CPI m/m", NOW - timedelta(days=10)),
                _row("GDP q/q", NOW + timedelta(days=15))],
               cache_path=path)
    assert cal.events() == []
    assert cal.execution_state().regime == "UNKNOWN"
    assert not path.exists()


def test_partial_week_slice_is_not_covering():
    # Full-shaped payload (30 rows) that ends Wednesday while
    # now is Thursday: the Thu/Fri slice (a possible NFP) is
    # missing — partial, however fresh its last row is.
    rows = [r for r in _full_week_rows()
            if r["date"] < "2026-10-15"]
    # Pad to a full-shaped slice (a real Mon-Wed FF slice
    # carries dozens of rows) ending Wednesday evening.
    wed = datetime(2026, 10, 14, 0, 0, tzinfo=timezone.utc)
    rows += [_row(f"Wed Print {i}", wed + timedelta(hours=i),
                  country="EUR", impact="Low") for i in range(8)]
    rows.append(_row("Retail Sales m/m",
                     NOW - timedelta(hours=22, minutes=30)))
    cal = _cal(rows)
    assert cal.events() == []
    assert cal.execution_state().regime == "UNKNOWN"


def test_full_week_payload_is_covering_and_quiet_is_normal():
    cal = _cal(_full_week_rows())
    assert [e.title for e in cal.events()] == ["CPI m/m"]
    st = cal.execution_state(NOW - timedelta(hours=2))
    assert (st.paused, st.regime, st.degraded) == \
        (False, "NORMAL", False)
    assert cal.execution_state(
        NOW + timedelta(hours=1, minutes=30)).paused is True


def test_poisoned_disk_cache_is_not_served(tmp_path):
    path = tmp_path / "news.json"
    path.write_text(json.dumps({
        "ts": time.time(),
        "events": [{"title": "CPI m/m", "country": "USD",
                    "impact": "high",
                    "time": (NOW + timedelta(days=6)).isoformat()}]}))
    cal = NewsCalendar(
        cache_path=path,
        fetcher=lambda u, t: (_ for _ in ()).throw(
            ConnectionError("down")),
        clock=lambda: NOW)
    assert cal.events() == []
    assert cal.execution_state().regime == "UNKNOWN"


# -------------------------------------------------------- 2. unknown
def test_empty_calendar_reads_unknown_not_normal_quiet():
    cal = _cal([])
    st = cal.execution_state()
    assert st.paused is False  # compat: unknown is not a window
    assert st.regime == "UNKNOWN" and st.degraded is True
    assert st.calendar_status == "UNKNOWN"
    assert cal.next_extreme_event() is None
    # next_extreme honesty: None here means UNKNOWN, and the
    # status surface says so distinctly from a known-quiet week.
    status = cal.calendar_status()
    assert status["degraded"] is True
    assert status["status"] == "UNKNOWN"


def test_fallback_nfp_is_degraded_but_still_pauses():
    # 2026-11-06 is the first Friday of November 2026.
    now = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
    cal = NewsCalendar(
        fetcher=lambda u, t: (_ for _ in ()).throw(
            ConnectionError("down")),
        clock=lambda: now)
    st = cal.execution_state(now)
    assert (st.paused, st.regime, st.degraded) == \
        (False, "UNKNOWN", True)
    nxt = cal.next_extreme_event(now)
    assert nxt is not None and nxt[0].title == "NFP"
    assert cal.calendar_status()["degraded"] is True
    inside = cal.execution_state(
        datetime(2026, 11, 6, 13, 30, tzinfo=timezone.utc))
    assert inside.paused is True
    assert inside.regime == "EXTREME_NEWS"
    assert inside.degraded is True


def test_known_quiet_week_is_normal_not_degraded():
    cal = _cal([_row("CPI m/m", NOW + timedelta(days=1))])
    st = cal.execution_state()
    assert (st.paused, st.regime, st.degraded) == \
        (False, "NORMAL", False)
    assert cal.calendar_status()["status"] == "OK"


# ------------------------------------------------- 3. lock / resp cap
def _run_bounded(fn, timeout=3.0):
    box = {}
    thread = threading.Thread(
        target=lambda: box.setdefault("out", fn()), daemon=True)
    thread.start()
    thread.join(timeout)
    return thread, box


def test_fetch_does_not_block_concurrent_reads():
    started = threading.Event()
    release = threading.Event()

    def fetch(u, t):
        started.set()
        release.wait(10)
        return [_row("CPI m/m", NOW + timedelta(hours=1))]

    cal = NewsCalendar(fetcher=fetch, clock=lambda: NOW)
    first, first_box = _run_bounded(cal.events)
    try:
        assert started.wait(3)
        # A concurrent read serves fallback/UNKNOWN at once —
        # it must not queue behind the network fetch's lock.
        second, second_box = _run_bounded(cal.execution_state)
        second.join(3)
        assert not second.is_alive(), "read blocked behind fetch"
        assert second_box["out"].regime == "UNKNOWN"
    finally:
        release.set()
    first.join(3)
    assert [e.title for e in first_box["out"]] == ["CPI m/m"]


def test_stale_while_revalidate_serves_last_known():
    payloads = [[_row("CPI m/m", NOW + timedelta(hours=1))]]
    started = threading.Event()
    release = threading.Event()

    def fetch(u, t):
        if payloads:
            return payloads.pop()
        started.set()
        release.wait(10)
        return [_row("GDP q/q", NOW + timedelta(hours=2))]

    cal = NewsCalendar(fetcher=fetch, clock=lambda: NOW)
    assert [e.title for e in cal.events()] == ["CPI m/m"]
    cal._cached_mono -= cal.cache_ttl_sec + 10  # expire in-memory
    cal._last_attempt_mono -= cal.cache_ttl_sec + 10
    try:
        thread, box = _run_bounded(cal.events)
        thread.join(3)
        assert not thread.is_alive(), "revalidate blocked the read"
        # Last known calendar served while revalidation runs.
        assert [e.title for e in box["out"]] == ["CPI m/m"]
        assert started.wait(3)
    finally:
        release.set()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if [e.title for e in cal.events()] == ["GDP q/q"]:
            break
        time.sleep(0.02)
    assert [e.title for e in cal.events()] == ["GDP q/q"]


def test_default_fetch_caps_response_size(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, size=-1):
            seen["size"] = size
            return b"x" * (size if size and size > 0 else 10_000_000)

    monkeypatch.setattr(news_mod.urllib.request, "urlopen",
                        lambda req, timeout=None: Resp())
    with pytest.raises(ValueError):
        NewsCalendar._default_fetch("https://example.invalid", 10)
    assert 0 < seen["size"] <= 2_000_001


# ------------------------------------------------------ 4. vocabulary
def test_impact_and_country_vocabulary_drift_normalizes():
    when = NOW + timedelta(hours=1)
    rows = [
        _row("CPI m/m", when, country="U.S.", impact="High Impact"),
        _row("GDP q/q", when + timedelta(hours=1), country="USA",
             impact="high-impact"),
        _row("Retail Sales m/m", when + timedelta(hours=2),
             country="US", impact="H\u200bigh"),
        _row("C\u200bPI y/y", when + timedelta(hours=3),
             country="\ufeffusd", impact=" HIGH "),
        _row("Bank Holiday", when + timedelta(hours=4),
             impact="Holiday"),
        _row("Foreign CPI", when + timedelta(hours=5),
             country="GBP", impact="High Impact"),
    ]
    events = _clean_events(rows, NOW)
    assert [e.title for e in events] == [
        "CPI m/m", "GDP q/q", "Retail Sales m/m", "CPI y/y"]
    assert all(e.country == "USD" for e in events)
    cal = _cal(rows)
    st = cal.execution_state(when)
    assert st.paused and st.regime == "EXTREME_NEWS"


def test_zero_high_rows_in_full_payload_degrades_loudly():
    rows = [r for r in _full_week_rows()
            if r["title"] != "CPI m/m"]
    assert rows  # non-empty payload, zero USD high rows
    cal = _cal(rows)
    assert cal.events() == []
    st = cal.execution_state()
    assert st.regime == "UNKNOWN" and st.degraded is True
    assert "zero" in st.detail.lower()


# --------------------------------------------------- 5. naive stamps
def test_naive_event_timestamp_is_et_never_utc():
    # 08:30 ET in October (EDT, UTC-4) is 12:30 UTC — the FF
    # print time.  Assuming UTC paused four hours early.
    rows = [_row("CPI m/m", "2026-10-15 08:30:00"),
            _row("GDP q/q", datetime(2026, 10, 15, 10, 0)),
            _row("Retail Sales m/m", "2026-10-15T14:30:00+00:00")]
    events = _clean_events(rows, NOW)
    by_title = {e.title: e.time for e in events}
    assert by_title["CPI m/m"] == datetime(
        2026, 10, 15, 12, 30, tzinfo=timezone.utc)
    assert by_title["GDP q/q"] == datetime(
        2026, 10, 15, 14, 0, tzinfo=timezone.utc)
    assert by_title["Retail Sales m/m"] == datetime(
        2026, 10, 15, 14, 30, tzinfo=timezone.utc)


# ------------------------------------------- 6. friday / early close
def test_friday_close_holiday_early_closes():
    # Dec 24 2026 (Thu) session closes 14:00 ET: the two-hour
    # buffer starts 12:00 ET = 17:00Z, not at Friday's 15:00.
    assert is_friday_close(datetime(
        2026, 12, 24, 16, 59, tzinfo=timezone.utc)) is False
    assert is_friday_close(datetime(
        2026, 12, 24, 17, 0, tzinfo=timezone.utc)) is True
    # Jul 3 2026 (Fri, Independence Day observed) closes
    # 13:00 ET: buffer from 11:00 ET = 15:00Z.
    assert is_friday_close(datetime(
        2026, 7, 3, 14, 59, tzinfo=timezone.utc)) is False
    assert is_friday_close(datetime(
        2026, 7, 3, 15, 0, tzinfo=timezone.utc)) is True
    # Good Friday 2026-04-03: no session at all — closed all
    # day; the eve (Thu) takes the Friday cutoff 15:00 ET.
    assert is_friday_close(datetime(
        2026, 4, 3, 14, 0, tzinfo=timezone.utc)) is True
    assert is_friday_close(datetime(
        2026, 4, 2, 18, 59, tzinfo=timezone.utc)) is False
    assert is_friday_close(datetime(
        2026, 4, 2, 19, 0, tzinfo=timezone.utc)) is True
    # Ordinary Friday / Thursday unchanged.
    assert is_friday_close(datetime(
        2026, 1, 9, 20, 0, tzinfo=timezone.utc)) is True
    assert is_friday_close(datetime(
        2026, 1, 8, 20, 0, tzinfo=timezone.utc)) is False


def test_friday_close_degenerate_clock_fails_closed():
    for bad in (None, "friday", 123, pd.NaT,
                datetime(9999, 12, 31, 23, 59,
                         tzinfo=timezone.utc)):
        assert is_friday_close(bad) is True, bad


# ------------------------------------------------- 7. macro footprint
def _macro_frame(spike_volume=400.0):
    idx = pd.date_range("2026-10-15 10:00", periods=6, freq="h",
                        tz="UTC")
    rows = [(100.0, 102.0, 99.0, 101.0, 100.0)] * 5
    rows.append((101.0, 141.0, 100.0, 140.0, spike_volume))
    return pd.DataFrame(
        rows, index=idx,
        columns=["open", "high", "low", "close", "volume"])


def test_macro_news_degenerate_atr_and_volume_fail_closed():
    frame = _macro_frame()
    assert detect_macro_news(frame, atr=10.0, news=True)["present"]
    for bad_atr in (math.nan, math.inf, -math.inf, "10", None,
                    True, 0.0, -1.0):
        out = detect_macro_news(frame, atr=bad_atr, news=True)
        assert out["present"] is False, bad_atr
    nan_vol = _macro_frame(spike_volume=math.nan)
    assert detect_macro_news(
        nan_vol, atr=10.0, news=True)["present"] is False
    assert detect_macro_news(
        frame, atr=10.0, news="false")["present"] is False


def test_macro_news_ts_naive_or_garbage_never_scans_frame():
    frame = _macro_frame()
    spike_ts = frame.index[-1]
    assert detect_macro_news(
        frame, atr=10.0, news=True, news_ts=spike_ts)["present"]
    for bad_ts in ("junk", pd.Timestamp("2026-10-15 15:00"),
                   datetime(2026, 10, 15, 15, 0), 12345, object()):
        out = detect_macro_news(
            frame, atr=10.0, news=True, news_ts=bad_ts)
        assert out["present"] is False, bad_ts
    # A news stamp days before the frame must not claim a
    # later unrelated spike as the macro bar.
    old = spike_ts - timedelta(days=3)
    assert detect_macro_news(
        frame, atr=10.0, news=True, news_ts=old)["present"] is False


# ---------------------------------------------------- 8. news_pause
def test_news_pause_none_and_exception_fail_closed():
    assert news_pause(None, NOW)["paused"] is True

    class Boom:
        def execution_state(self, now=None):
            raise RuntimeError("calendar dead")

    assert news_pause(Boom(), NOW)["paused"] is True

    class Garbage:
        def execution_state(self, now=None):
            return SimpleNamespace(paused="false", regime="NORMAL")

    assert news_pause(Garbage(), NOW)["paused"] is True
    # Unknown/degraded calendar: pause surface fails closed.
    unknown = _cal([])
    out = news_pause(unknown, NOW)
    assert out["paused"] is True and out["regime"] == "UNKNOWN"
    # Known quiet / known window keep their verdicts.
    quiet = _cal([_row("CPI m/m", NOW + timedelta(days=1))])
    assert news_pause(quiet, NOW)["paused"] is False
    inside = _cal([_row("CPI m/m", NOW)])
    out = news_pause(inside, NOW)
    assert out["paused"] is True and out["regime"] == "EXTREME_NEWS"


# ---------------------------------------------- 9. trading day close
def test_trading_day_close_ns_tz_aware_no_double_add():
    # 17:00 ET on the key date: winter 22:00Z, summer 21:00Z,
    # whatever tz the key index carries.
    winter = pd.Timestamp("2026-12-07 22:00", tz="UTC")
    for keys in (pd.DatetimeIndex(["2026-12-07"]),
                 pd.DatetimeIndex(["2026-12-07"], tz="UTC"),
                 pd.DatetimeIndex(["2026-12-07"],
                                  tz="America/New_York"),
                 pd.DatetimeIndex(["2026-12-07 12:00"], tz="UTC")):
        close = pd.Timestamp(trading_day_close_ns(keys)[0], tz="UTC")
        assert close == winter, keys
    summer = pd.DatetimeIndex(["2026-07-07"], tz="UTC")
    assert pd.Timestamp(
        trading_day_close_ns(summer)[0], tz="UTC") == \
        pd.Timestamp("2026-07-07 21:00", tz="UTC")


# ------------------------------------------- 10. floors / flood cap
def test_retry_and_ttl_floors():
    cal = NewsCalendar(retry_sec=0, cache_ttl_sec=1,
                       fetcher=lambda u, t: [], clock=lambda: NOW)
    assert cal.retry_sec >= 60
    assert cal.cache_ttl_sec >= 3600
    calls = []

    def boom(u, t):
        calls.append(1)
        raise ConnectionError("down")

    cal0 = NewsCalendar(fetcher=boom, clock=lambda: NOW,
                        retry_sec=0)
    cal0.events()
    cal0.events()
    assert len(calls) == 1  # retry_sec=0 cannot hammer per read


def test_extreme_row_flood_is_corrupt_payload_fallback(tmp_path):
    path = tmp_path / "news.json"
    titles = ["CPI m/m", "Core CPI m/m", "FOMC Statement",
              "Federal Funds Rate", "Non-Farm Employment Change",
              "NFP", "Rate Decision", "CPI y/y", "Core CPI y/y",
              "FOMC Press Conference"]
    rows = [_row(t, NOW + timedelta(hours=i))
            for i, t in enumerate(titles)]
    cal = _cal(rows, cache_path=path)
    assert cal.events() == []
    assert cal.execution_state().regime == "UNKNOWN"
    assert not path.exists()
    # Same for a plain high-impact flood beyond any real day.
    flood = [_row(f"Junk {i}", NOW + timedelta(minutes=20 * i))
             for i in range(30)]
    cal2 = _cal(flood)
    assert cal2.events() == []
    assert cal2.execution_state().degraded is True
