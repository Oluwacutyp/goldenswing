"""News lane audit: degenerate inputs / stale events.

Probe-confirmed on base: one bad row poisoned the whole fetch,
naive/garbage clocks raised, NaN/future cache timestamps served
stale low-impact events forever, a minor event masked an extreme
one, a failed fetch re-hammered the network on every call, and
inf/inf preprint geometry read exempt.
"""
import json
import math
import time
from datetime import datetime, timezone

from goldenswing.live.news import NewsCalendar, preprint_action


def _utc(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


NOW = _utc(2026, 10, 15, 12, 0)


def _ff(title, when, impact="High"):
    # country is part of the real FF row shape; a row without
    # it is absent data (feed3), never defaulted to USD.
    return {"title": title, "country": "USD",
            "date": when.isoformat(), "impact": impact}


def _cal(data, **kw):
    return NewsCalendar(fetcher=lambda u, t: data,
                        clock=lambda: NOW, **kw)


def test_bad_row_does_not_poison_fetch():
    cal = _cal([_ff("CPI", _utc(2026, 10, 15, 13, 30)), "junk",
                None, {"title": "x"},
                _ff("GDP", _utc(2026, 10, 15, 14, 0))])
    assert [e.title for e in cal.events()] == ["CPI", "GDP"]


def test_impact_whitespace_and_title_none_and_dupes():
    row = _ff(None, _utc(2026, 10, 15, 13, 30), impact=" High ")
    cal = _cal([row, dict(row)])
    events = cal.events()
    assert len(events) == 1
    assert events[0].title == ""  # never the string "None"
    assert cal.execution_state(_utc(2026, 10, 15, 13, 30)).paused


def test_naive_and_garbage_now_never_raise():
    cal = _cal([_ff("CPI", _utc(2026, 10, 15, 13, 30))])
    # Naive now reads as UTC (the tick-clock convention).
    st = cal.execution_state(datetime(2026, 10, 15, 13, 30))
    assert st.paused and st.regime == "EXTREME_NEWS"
    for bad in ("x", 123, object()):
        assert cal.execution_state(bad).regime in (
            "NORMAL", "HIGH_VOL_NEWS", "EXTREME_NEWS", "UNKNOWN")
    for bad_clock in (lambda: None, lambda: "x",
                      lambda: datetime(2026, 10, 15, 13, 30)):
        c = NewsCalendar(
            fetcher=lambda u, t: [_ff("CPI",
                                      _utc(2026, 10, 15, 13, 30))],
            clock=bad_clock)
        assert c.execution_state().regime in (
            "NORMAL", "HIGH_VOL_NEWS", "EXTREME_NEWS", "UNKNOWN")
        assert c.next_event() is None or c.next_event()[1] is not None
        c.reaction_state()


def test_overflow_event_time_rejected():
    cal = _cal([{"title": "CPI", "country": "USD",
                 "date": "9999-12-31T23:59:00+00:00",
                 "impact": "High"},
                _ff("GDP", _utc(2026, 10, 15, 13, 30))])
    assert [e.title for e in cal.events()] == ["GDP"]
    assert cal.execution_state(NOW).paused is False


def test_cache_degenerate_ts_and_low_impact_never_served(tmp_path):
    for ts in (float("nan"), float("inf"), time.time() + 10 * 86400,
               "banana", None, True):
        path = tmp_path / "c.json"
        path.write_text(json.dumps({"ts": ts, "events": [
            {"title": "Old Low", "country": "USD",
             "time": _utc(2026, 10, 15, 13, 30).isoformat(),
             "impact": "low"}]}))
        cal = NewsCalendar(
            cache_path=path,
            fetcher=lambda u, t: [_ff("CPI",
                                      _utc(2026, 10, 15, 13, 30))],
            clock=lambda: NOW)
        assert [e.title for e in cal.events()] == ["CPI"], ts


def test_cache_bad_rows_skipped_not_fatal(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"ts": time.time(), "events": [
        "junk", {"title": "Low", "country": "USD",
                 "impact": "low",
                 "time": _utc(2026, 10, 15, 13, 30).isoformat()},
        {"title": "CPI", "country": "USD", "impact": "high",
         "time": _utc(2026, 10, 15, 13, 30).isoformat()}]}))
    cal = NewsCalendar(
        cache_path=path,
        fetcher=lambda u, t: (_ for _ in ()).throw(
            ConnectionError("down")),
        clock=lambda: NOW)
    assert [e.title for e in cal.events()] == ["CPI"]


def test_degenerate_ttl_falls_back_to_default(tmp_path):
    for ttl in (float("nan"), float("inf"), -1, "x", None):
        path = tmp_path / "c.json"
        path.write_text(json.dumps({
            "ts": time.time() - 999999,
            "events": [{"title": "Stale", "country": "USD",
                        "impact": "high",
                        "time": _utc(2026, 10, 15, 13,
                                     30).isoformat()}]}))
        cal = NewsCalendar(cache_path=path, cache_ttl_sec=ttl,
                           fetcher=lambda u, t: [],
                           clock=lambda: NOW)
        # Stale disk cache not served; empty fetch -> fallback
        # (no NFP in range on 2026-10-15) -> no events.
        assert cal.events() == [], ttl


def test_minor_event_does_not_mask_extreme():
    cal = _cal([_ff("Retail Sales", _utc(2026, 10, 15, 13, 20)),
                _ff("CPI", _utc(2026, 10, 15, 13, 30))])
    st = cal.execution_state(_utc(2026, 10, 15, 13, 20))
    assert st.paused and st.regime == "EXTREME_NEWS"
    assert st.event_title == "CPI"
    nxt = cal.next_extreme_event(_utc(2026, 10, 15, 12, 50))
    assert nxt is not None and nxt[0].title == "CPI"


def test_failed_fetch_retry_is_bounded():
    calls = []

    def boom(u, t):
        calls.append(1)
        raise ConnectionError("down")

    cal = NewsCalendar(fetcher=boom, clock=lambda: NOW)
    for _ in range(5):
        cal.execution_state()
    assert len(calls) == 1  # no per-tick network hammer
    # feed4: retry_sec=0 is floored; no per-tick hammer opt-in.
    cal0 = NewsCalendar(fetcher=boom, clock=lambda: NOW,
                        retry_sec=0)
    cal0.events()
    cal0.events()
    assert len(calls) == 2


def test_stale_calendar_refetched_not_served_forever():
    # Fetched calendar whose every event is fully past (window +
    # reaction over) is last week's calendar: refetch, and if the
    # refetch is equally stale, fall back rather than serve it.
    calls = []
    stale = [_ff("CPI", _utc(2026, 10, 12, 13, 30))]

    def fetch(u, t):
        calls.append(1)
        return stale

    cal = NewsCalendar(fetcher=fetch, clock=lambda: NOW)
    assert cal.events() == []  # no NFP in range; stale dropped
    assert cal.next_event() is None
    cal.events()
    assert len(calls) == 1  # bounded retry still applies


def test_preprint_degenerate_geometry_secures():
    for sd, er in ((math.inf, math.inf), (math.nan, 10.0),
                   (100.0, math.nan), ("x", 10.0), (100.0, "x"),
                   (100.0, -5.0), (100.0, 0.0)):
        assert preprint_action(style_family="swing",
                               stop_distance=sd,
                               event_range=er) == "secure", (sd, er)
    assert preprint_action(style_family="swing",
                           stop_distance=100.0,
                           event_range=40.0) == "exempt"
    assert preprint_action(style_family="intraday",
                           stop_distance=100.0,
                           event_range=40.0) == "secure"
