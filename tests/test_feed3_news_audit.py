"""Feed degenerate round 3, slice A: news / finite / market_hours.

Probe-proven on base bf8c6ba: the 12/day density cap evicted a
later real EXTREME CPI behind 12 junk high rows (execution_state
NORMAL at the print); float(10**400) OverflowError crashed
NewsCalendar/preprint_action through finite_or; a missing/garbage
``country`` defaulted to USD so a foreign print paused gold; a
date-only string fabricated a midnight event; a generator fetcher
silently yielded an empty calendar and epoch-int dates dropped;
EXTREME substring matching fired on "CPIndex"/"Scpi"/
"Rate Decisionx"; trading_*_window raised on degenerate days.
"""
import json
import math
from datetime import date, datetime, timedelta, timezone

from goldenswing.finite import clamp_finite, finite_or, sanitize_finite
from goldenswing.live.market_hours import (
    trading_day,
    trading_day_window,
    trading_month_window,
    trading_week_window,
)
from goldenswing.live.news import (
    NewsCalendar,
    _clean_events,
    _is_extreme,
    preprint_action,
)

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
HUGE = 10 ** 400


def _row(title, when, country="USD", impact="High"):
    return {"title": title, "country": country, "impact": impact,
            "date": when.isoformat() if isinstance(when, datetime)
            else when}


def _cal(data, now=NOW, **kw):
    return NewsCalendar(fetcher=lambda u, t: data,
                        clock=lambda: now, **kw)


# ------------------------------------------------------------ 1. cap
def test_density_cap_never_evicts_extreme():
    day = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    junk = [_row(f"Junk Print {i}", day + timedelta(hours=i))
            for i in range(12)]
    cpi = _row("CPI m/m", day + timedelta(hours=13, minutes=30))
    cal = _cal(junk + [cpi])
    titles = [e.title for e in cal.events()]
    assert "CPI m/m" in titles
    # intel8a: cap = corrupt ceiling (20/day); the old 12 cap
    # evicted a real 13th print inside an accepted payload.
    assert len(titles) == 13
    st = cal.execution_state(day + timedelta(hours=13, minutes=30))
    assert st.paused and st.regime == "EXTREME_NEWS"


def test_density_cap_still_caps_non_extreme_flood():
    day = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    rows = [_row(f"Junk {i}", day + timedelta(minutes=30 * i))
            for i in range(30)]
    events = _clean_events(rows, NOW)
    assert len(events) == 20  # intel8a: cap = corrupt ceiling


# --------------------------------------------------------- 2. finite
def test_finite_absorbs_huge_int_overflow():
    assert finite_or(HUGE, -1.0) == -1.0
    assert finite_or(-HUGE, -1.0) == -1.0
    assert clamp_finite(HUGE, 0.0, 1.0, 0.25) == 0.25
    # Degenerate bounds/default never raise either.
    assert clamp_finite(0.5, -HUGE, HUGE, 0.0) == 0.5
    assert finite_or(None, HUGE) == 0.0


def test_finite_refuses_bool_keeps_numeric_str():
    # A bool is never a measurement (cache-ts doctrine); a numeric
    # string from config/JSON still parses.
    assert finite_or(True, -1.0) == -1.0
    assert finite_or(False, -1.0) == -1.0
    assert clamp_finite(True, 0.0, 1.0, 0.25) == 0.25
    assert finite_or(b"1.5", -1.0) == -1.0
    assert finite_or("1.5", -1.0) == 1.5


def test_news_huge_int_ttl_and_preprint_never_raise():
    cal = NewsCalendar(cache_ttl_sec=HUGE, retry_sec=HUGE,
                       fetcher=lambda u, t: [],
                       clock=lambda: NOW)
    assert cal.cache_ttl_sec > 0
    assert cal.events() == [] or cal.events()
    assert preprint_action(style_family="swing",
                           stop_distance=HUGE,
                           event_range=10.0) == "secure"
    assert preprint_action(style_family="swing",
                           stop_distance=100.0,
                           event_range=HUGE) == "secure"


def test_sanitize_huge_int_stays_json_safe():
    assert sanitize_finite({"x": HUGE}) == {"x": HUGE}
    json.dumps(sanitize_finite({"x": HUGE}))


# -------------------------------------------------------- 3. country
def test_missing_or_garbage_country_row_absent():
    when = NOW + timedelta(hours=2)
    for country in (None, 123, "", "  ", True, ["USD"], {"c": 1}):
        row = _row("CPI m/m", when, country=country)
        assert _clean_events([row], NOW) == [], country
    row = _row("CPI m/m", when)
    del row["country"]
    assert _clean_events([row], NOW) == []
    # Real USD (any case/padding) still pauses; foreign never does.
    assert len(_clean_events(
        [_row("CPI m/m", when, country=" usd ")], NOW)) == 1
    assert _clean_events(
        [_row("CPI y/y", when, country="GBP")], NOW) == []


# ------------------------------------------------------- 4. date-only
def test_date_only_string_is_absent_not_midnight():
    rows = [_row("CPI m/m", "2026-12-15"),
            _row("CPI m/m", "2026-12-15Z"),
            _row("GDP q/q", "2026-12-15T13:30:00+00:00"),
            # feed4: naive event stamp reads as ET, never UTC.
            _row("Retail Sales m/m", "2026-12-15 14:30:00")]
    events = _clean_events(rows, NOW)
    assert [e.title for e in events] == ["GDP q/q",
                                         "Retail Sales m/m"]
    assert events[1].time == datetime(2026, 12, 15, 19, 30,
                                       tzinfo=timezone.utc)


# ---------------------------------------------- 5. iterable + epoch
def test_fetcher_generator_and_tuple_accepted():
    when = NOW + timedelta(hours=2)
    gen = (_row("CPI m/m", when) for _ in range(1))
    assert [e.title for e in _cal(gen).events()] == ["CPI m/m"]
    assert [e.title for e in _cal(
        (_row("CPI m/m", when),)).events()] == ["CPI m/m"]
    # Wrong-shape containers are absent, never iterated as rows.
    assert _clean_events("CPI", NOW) == []
    assert _clean_events({"title": "CPI"}, NOW) == []
    assert _clean_events(None, NOW) == []
    assert _clean_events(123, NOW) == []


def test_fetcher_iterable_is_bounded_and_raise_keeps_rows():
    when = NOW + timedelta(hours=2)

    def endless():
        i = 0
        while True:
            yield _row(f"Junk {i}", when + timedelta(days=i % 7))
            i += 1

    events = _clean_events(endless(), NOW)  # must terminate
    assert events  # bounded, not empty

    def boom_after_one():
        yield _row("CPI m/m", when)
        raise RuntimeError("stream died")

    assert [e.title for e in _clean_events(boom_after_one(), NOW)] \
        == ["CPI m/m"]


def test_epoch_int_date_accepted_within_sane_range():
    when = NOW + timedelta(hours=2)
    epoch = int(when.timestamp())
    events = _clean_events([_row("CPI m/m", epoch)], NOW)
    assert [e.time for e in events] == [when]
    for bad in (0, -1, epoch * 1000, True, float("nan"),
                float("inf"), HUGE):
        assert _clean_events([_row("CPI m/m", bad)], NOW) == [], bad


# ------------------------------------------------------- 6. extreme
def test_extreme_word_boundary_no_substring_false_positives():
    for title in ("CPIndex", "Scpi", "Rate Decisionx", "xCPI",
                  "FOMCx", "NFPS", "Core PCE Price Index m/m",
                  "Non-Farm Payroll", "Retail Sales m/m"):
        assert not _is_extreme(title), title
    for title in ("CPI", "CPI m/m", "Core CPI m/m", "NFP",
                  "Non-Farm Employment Change",
                  "Federal Funds Rate", "FOMC Statement",
                  "Interest Rate Decision", "Rate Decision"):
        assert _is_extreme(title), title
    assert not _is_extreme(None)
    assert not _is_extreme(123)


def test_core_pce_and_nonfarm_payroll_stay_high_not_extreme():
    when = NOW + timedelta(hours=2)
    for title in ("Core PCE Price Index m/m", "Non-Farm Payroll"):
        cal = _cal([_row(title, when)])
        st = cal.execution_state(when)
        assert st.paused and st.regime == "HIGH_VOL_NEWS", title


# --------------------------------------------------- 7. market hours
def test_trading_windows_degenerate_day_absent_never_raise():
    for fn in (trading_day_window, trading_week_window,
               trading_month_window):
        for bad in (date(1, 1, 1), "2026-12-14", None, 123, True,
                    object()):
            assert fn(bad) is None, (fn.__name__, bad)
    # Overflow edges absent, not raised; a representable edge
    # window is still honest data.
    assert trading_week_window(date(9999, 12, 31)) is None
    assert trading_month_window(date(9999, 12, 31)) is not None
    assert trading_month_window(date(1, 1, 15)) is None
    # trading_day's +6h shift overflowed at the year-9999 edge,
    # breaking _coerce's absent contract (probe slice 2).
    assert trading_day(datetime(9999, 12, 31, 23,
                                tzinfo=timezone.utc)) is None
    assert trading_day(datetime(2026, 12, 14, 23, 30,
                                tzinfo=timezone.utc)) \
        == date(2026, 12, 15)


def test_trading_windows_real_days_unchanged():
    start, end = trading_day_window(date(2026, 12, 14))
    assert start == datetime(2026, 12, 13, 23, 0,
                             tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 14, 23, 0,
                           tzinfo=timezone.utc)
    start, end = trading_week_window(date(2026, 12, 14))
    assert start == datetime(2026, 12, 13, 23, 0,
                             tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 18, 23, 0,
                           tzinfo=timezone.utc)
    start, end = trading_month_window(date(2026, 12, 14))
    assert start == datetime(2026, 11, 30, 23, 0,
                             tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 14, 23, 0,
                           tzinfo=timezone.utc)
    # A datetime coerces to its calendar date, the reporting
    # callers' _coerce_day convention (the argument is a
    # trading-day date, not an instant).
    assert trading_day_window(
        datetime(2026, 12, 14, 23, 30, tzinfo=timezone.utc)) \
        == trading_day_window(date(2026, 12, 14))
    assert math.isfinite(NOW.timestamp())
