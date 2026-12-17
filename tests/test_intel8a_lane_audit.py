"""Intel degenerate round8 slice A: news calendar/blackout.

Probe shape on base 4ece841: a CPI row with respelled keys
(Title/Country/Impact/Date), fullwidth impact/country/title,
bytes fields, or a conflicting date+time pair was silently
dropped/shifted inside an otherwise covering payload, minting
NORMAL/OK clear-to-trade at the print; the 12/day density cap
evicted the 13th (real, non-extreme) print; a full-shaped
payload whose raw span was stale-junk-to-Friday read covering;
a last-known calendar whose events ended days ago read
NORMAL/STALE forever; forged/mutated cached events and a NaN
REACTION_MIN raised into the order path; titles carried ANSI /
control / markdown / 100KB payloads verbatim into journals;
duplicate JSON keys silently overrode High with Low; EST/EDT
labels shifted summer/winter prints an hour; ET/RFC2822/leap-
second/fullwidth stamps were dropped.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

from goldenswing.live import news as news_mod
from goldenswing.live.news import (
    NewsCalendar,
    NewsEvent,
    _clean_events,
    _is_extreme,
    _parse_time,
)

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)  # Thursday


def _row(title, when, country="USD", impact="High"):
    return {"title": title, "country": country, "impact": impact,
            "date": when.isoformat() if isinstance(when, datetime)
            else when}


def _cal(data, now=NOW, **kw):
    return NewsCalendar(fetcher=lambda u, t: data,
                        clock=lambda: now, **kw)


def _covering_with(cpi_row):
    """One known future print (covering) + the CPI row under test
    at NOW: on base the CPI row vanished and NOW read NORMAL."""
    return [_row("GDP q/q", NOW + timedelta(days=1)), cpi_row]


# ------------------------------------------------- 1. respelled rows
def test_respelled_keys_never_mint_clear():
    rows = _covering_with(
        {"Title": "CPI m/m", "Country": "USD", "Impact": "High",
         "Date": NOW.isoformat()})
    st = _cal(rows).execution_state()
    assert st.paused and st.regime == "EXTREME_NEWS"
    # Whitespace / underscore / fullwidth key drift, aliases.
    rows = _covering_with(
        {" event ": "CPI m/m", "currency": "USD",
         "ｉｍｐａｃｔ": "High", "date_time": NOW.isoformat()})
    assert _cal(rows).execution_state().paused
    # Conflicting respelled duplicates: High wins over Low,
    # USD wins over GBP (fail-closed, never last-wins clear).
    rows = _covering_with(
        {"title": "CPI m/m", "country": "GBP", "Country": "USD",
         "impact": "Low", "Impact": "High",
         "date": NOW.isoformat()})
    assert _cal(rows).execution_state().paused


def test_fullwidth_and_confusable_vocabulary_pauses():
    rows = _covering_with(_row("ＣＰＩ m/m", NOW, country="ＵＳＤ",
                               impact="Ｈｉｇｈ"))
    st = _cal(rows).execution_state()
    assert st.paused and st.regime == "EXTREME_NEWS"
    for impact in ("High!", "High.", "red", "HIGH\u200e", "Hıgh"):
        ev = _clean_events([_row("CPI", NOW, impact=impact)], NOW)
        assert len(ev) == 1, impact
    for country in ("UЅD", "USD\u200e", "US$", "840"):
        ev = _clean_events([_row("CPI", NOW, country=country)], NOW)
        assert len(ev) == 1, country
    # Bytes fields are the same row, not absent data.
    ev = _clean_events([{"title": b"CPI m/m", "country": b"USD",
                         "impact": b"High",
                         "date": NOW.isoformat().encode()}], NOW)
    assert [e.title for e in ev] == ["CPI m/m"]


def test_extreme_title_respellings_stay_extreme():
    for title in ("Non Farm Employment Change",
                  "Non–Farm Employment Change",
                  "Nonfarm Employment Change", "Rate-Decision",
                  "Consumer Price Index", "Nonfarm Payrolls",
                  "Federal Open Market Committee",
                  "C\u0301PI m/m", "ＣＰＩ y/y"):
        assert _is_extreme(title), title
    # Word-boundary honesty preserved.
    assert not _is_extreme("CPIndex")
    assert not _is_extreme("Core PCE Price Index")


def test_conflicting_date_and_time_pause_both():
    row = _row("CPI m/m", NOW + timedelta(days=1))
    row["time"] = NOW.isoformat()  # date says tomorrow, time NOW
    cal = _cal([row])
    assert cal.execution_state().paused
    assert cal.execution_state(
        NOW + timedelta(days=1)).paused


# ------------------------------------------------- 2. time parsing
def test_time_stamp_drift_parses_to_the_print():
    cases = {
        "2026-10-15 13:30 ET": (2026, 10, 15, 17, 30),
        "2026-10-15 13:30UTC": (2026, 10, 15, 13, 30),
        "2026-10-15 13:30 America/New_York": (2026, 10, 15, 17, 30),
        "10/15/2026 1:30PM": (2026, 10, 15, 17, 30),  # naive = ET
        "15/10/2026 13:30": (2026, 10, 15, 17, 30),  # unambiguous DMY
        "Thu, 15 Oct 2026 13:30 GMT": (2026, 10, 15, 13, 30),
        "2026-10-15T13:30:60Z": (2026, 10, 15, 13, 30, 59),
        "2026-10-15T13:30:00−04:00": (2026, 10, 15, 17, 30),
        "２０２６-１０-１５T１３:３０:００Z": (2026, 10, 15, 13, 30),
        # EST label in July / EDT label in January: the ET wall
        # clock is the truth, the abbrev must not shift the print.
        "2026-07-15 08:30 EST": (2026, 7, 15, 12, 30),
        "2026-01-15 08:30 EDT": (2026, 1, 15, 13, 30),
    }
    for text, want in cases.items():
        got = _parse_time(text)
        assert got == datetime(*want, tzinfo=timezone.utc), text
    # Epoch-seconds as a string is the same instant.
    epoch = int(NOW.timestamp())
    assert _parse_time(str(epoch)) == NOW


def test_dst_ambiguous_and_nonexistent_pause_both_instants():
    # 2026-11-01 01:30 ET happens twice (05:30Z EDT, 06:30Z EST);
    # a print stamped 01:30 must pause both occurrences.
    cal = _cal([_row("CPI m/m", "2026-11-01 01:30:00"),
                _row("GDP q/q", "2026-11-02T13:30:00+00:00")],
               now=datetime(2026, 11, 1, 4, 0, tzinfo=timezone.utc))
    assert cal.execution_state(
        datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)).paused
    assert cal.execution_state(
        datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)).paused


# ------------------------------------------------- 3. coverage/density
def test_density_cap_never_evicts_thirteenth_print():
    day = datetime(2026, 10, 15, 0, 0, tzinfo=timezone.utc)
    rows = [_row(f"Junk {i}", day + timedelta(minutes=45 * i))
            for i in range(12)]
    rows.append(_row("Retail Sales m/m", NOW))
    cal = _cal(rows)
    st = cal.execution_state()
    assert st.paused and st.event_title == "Retail Sales m/m"


def test_stale_raw_span_is_not_covering():
    # 24 low rows spanning 10-days-ago..Friday + one future USD
    # print: raw span proves nothing about THIS week.
    rows = [_row(f"Low {i}",
                 NOW - timedelta(days=10) + timedelta(hours=12 * i),
                 country="EUR", impact="Low") for i in range(24)]
    rows.append(_row("GDP q/q", NOW + timedelta(days=1)))
    cal = _cal(rows)
    st = cal.execution_state()
    assert st.regime == "UNKNOWN" and st.degraded
    # A flood of non-dict junk rows is corrupt, not invisible.
    rows = [_row("GDP q/q", NOW + timedelta(days=1))] \
        + ["junk"] * 2000
    assert _cal(rows).execution_state().regime == "UNKNOWN"
    # Mostly-unparseable full payload = vocabulary drift.
    rows = [_row("GDP q/q", NOW + timedelta(days=1))] + [
        {"title": "CPI", "country": "USD", "impact": "High",
         "date": "whenever"} for _ in range(30)]
    assert _cal(rows).execution_state().regime == "UNKNOWN"


def test_last_known_ended_days_ago_is_unknown_not_normal():
    cal = _cal([_row("CPI m/m", NOW)])
    assert cal.execution_state().paused
    later = NOW + timedelta(days=3)
    st = cal.execution_state(later)
    assert st.regime == "UNKNOWN" and st.degraded
    assert st.calendar_status == "UNKNOWN"


# ------------------------------------------------- 4. forged objects
def test_forged_cached_events_never_raise_or_clear():
    cal = _cal([_row("GDP q/q", NOW + timedelta(days=1))])
    cal.events()
    cal._cached = [NewsEvent("CPI m/m", datetime(2026, 10, 15, 12, 0)),
                   NewsEvent(123, NOW),
                   NewsEvent("FOMC", "tomorrow"),
                   "junk", None]
    cal._cached_mono = time.monotonic()
    st = cal.execution_state()  # naive CPI repaired to a pause
    assert st.paused
    assert cal.next_extreme_event() is not None
    cal.REACTION_MIN = float("nan")
    assert cal.reaction_state(
        NOW + timedelta(minutes=50)) is not None
    # Internal explosion on the gate path pauses, never clears.
    cal2 = _cal([_row("GDP q/q", NOW + timedelta(days=1))])
    cal2._serve = lambda now: (_ for _ in ()).throw(RuntimeError)
    st2 = cal2.execution_state()
    assert st2.paused and st2.degraded


def test_lying_dict_and_str_subclasses_read_as_plain():
    class BoomDict(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")

        def items(self):
            raise RuntimeError("boom")

    class EvilStr(str):
        def translate(self, *a, **k):
            raise RuntimeError("boom")

    row = BoomDict(title=EvilStr("CPI m/m"), country="USD",
                   impact="High", date=NOW.isoformat())
    cal = _cal(_covering_with(row))
    st = cal.execution_state()
    assert st.paused and st.regime == "EXTREME_NEWS"

    class EvilDT(datetime):
        @property
        def tzinfo(self):
            raise RuntimeError("boom")

    cal2 = _cal([_row("CPI m/m", NOW)])
    st2 = cal2.execution_state(EvilDT(2026, 10, 15, 12, 0))
    assert st2.paused


# ------------------------------------------------- 5. injection / JSON
def test_title_injection_is_neutralized_and_capped():
    evil = "CPI \x1b[31m[x](http://evil.example)\x00" + "A" * 100_000
    ev = _clean_events([_row(evil, NOW)], NOW)
    assert len(ev) == 1
    title = ev[0].title
    assert len(title) <= 160
    assert "\x1b" not in title and "\x00" not in title
    assert "[" not in title and "](" not in title
    assert _is_extreme(title)


def test_duplicate_json_keys_and_wrapper_shapes(tmp_path):
    # Duplicate keys: High-then-Low must not silently clear.
    path = tmp_path / "news.json"
    path.write_text(
        '{"ts": ' + repr(time.time())
        + ', "events": [{"title": "CPI m/m",'
        ' "country": "USD", "impact": "High", "impact": "Low",'
        ' "time": "' + NOW.isoformat() + '"}]}')
    cal = NewsCalendar(
        cache_path=path, clock=lambda: NOW,
        fetcher=lambda u, t: (_ for _ in ()).throw(
            ConnectionError("down")))
    assert cal.execution_state().regime == "UNKNOWN"
    # Oversize disk cache is refused, never streamed into memory.
    path.write_text('{"ts": ' + repr(time.time())
                    + ', "events": [], "pad": "'
                    + "x" * 2_000_000 + '"}')
    assert cal.execution_state().regime == "UNKNOWN"
    # Fetcher returning JSON text / a wrapper dict is the same
    # calendar, not blindness.
    payload = json.dumps([_row("CPI m/m", NOW)])
    assert _cal(payload).execution_state().paused
    assert _cal({"events": [_row("CPI m/m", NOW)]}
                ).execution_state().paused


# ------------------------------------------------- 6. composed rehearsal
def test_composed_blackout_rehearsal_degenerate_never_clears():
    # Full-week-shaped payload, CPI respelled every way at once,
    # inside its window: gate refuses EXTREME, preprint/reaction
    # surfaces see it, and no read mints NORMAL/OK.
    rows = []
    monday = datetime(2026, 10, 12, 0, 0, tzinfo=timezone.utc)
    for d in range(5):
        for i, hour in enumerate((1, 6, 11, 14, 18, 21)):
            rows.append(_row(
                f"Print {d}-{i}",
                monday + timedelta(days=d, hours=hour),
                country=("EUR", "GBP", "JPY", "USD")[i % 4],
                impact=("Low", "Medium")[i % 2]))
    rows.append({"Title": "ＣＰＩ m/m", "Currency": "ＵＳＤ",
                 "Impact": "Ｈｉｇｈ", "Date": NOW.isoformat()})
    cal = _cal(rows)
    st = cal.execution_state()
    assert st.paused and st.regime == "EXTREME_NEWS"
    assert not st.degraded and st.calendar_status == "OK"
    nxt = cal.next_extreme_event(NOW - timedelta(minutes=20))
    assert nxt is not None and nxt[1] == 5.0
    assert cal.reaction_state(
        NOW + timedelta(minutes=60)) is not None
    # Degenerate variants of the same week never read NORMAL/OK.
    for bad in ([], None, "junk", 123, [{"bad": "row"}],
                [_row("CPI m/m", NOW - timedelta(days=30))]):
        st = _cal(bad).execution_state()
        assert st.regime != "NORMAL" or st.degraded, bad
    assert news_mod.NEWS_BEFORE_MIN == 15  # window unchanged
