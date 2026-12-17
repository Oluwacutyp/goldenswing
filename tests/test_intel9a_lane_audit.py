"""Intel degenerate round9 slice A: news/macrotrend/dxy/funding.

Probe shape on base 6103f74: leet/dotted/encoded news vocabulary
(H1gh, C.P.I., CP1, U5D, &#72;igh), aliased field names
(currency_code/impact_level/release_time), list-wrapped fields,
CET/UTC+0/US-format stamps and Decimal epochs dropped a CPI row
inside a covering payload; duplicated low rows aliased as a
full-week raw span and a forged disk-cache span minted NORMAL/OK;
next_event/reaction_state raised into the caller.  MacroTrend
minted a Golden Swing from a stale MN1, 250 copies of one bar,
bool/string closes, and a hand-forged result object.  DXY paid
its bonus to a lying __float__, measured period=0 as the whole
frame, correlated negative/duplicate-timestamp closes, and read
available=True with no measured correlation.  Funding minted
colour from at_level="false", direction=1.9, duplicated event
keys, NaN ATR, and 8 copies of one absorption bar; NaN direction
raised.  Honest controls must still pass throughout.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import numpy as np
import pandas as pd

from goldenswing.live import funding as funding_mod
from goldenswing.live.dxy import DXYState, DXYTracker, dxy_bonus, dxy_correlation
from goldenswing.live.funding import (
    FundingEvent,
    FundingReport,
    detect_funding_events,
    smt_funding_event,
)
from goldenswing.live.macrotrend import MacroTrendResult, compute_macrotrend, ema_bias
from goldenswing.live.news import NewsCalendar, _clean_events, _is_extreme, _parse_time

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)  # Thursday


def _row(title, when, country="USD", impact="High"):
    return {"title": title, "country": country, "impact": impact,
            "date": when.isoformat() if isinstance(when, datetime)
            else when}


def _cal(data, now=NOW, **kw):
    return NewsCalendar(fetcher=lambda u, t: data,
                        clock=lambda: now, **kw)


def _covering_with(cpi_row):
    return [_row("GDP q/q", NOW + timedelta(days=1)), cpi_row]


# ------------------------------------------------------------- news
def test_leet_dotted_encoded_vocabulary_pauses():
    for title in ("C.P.I. m/m", "CP1 m/m", "CPl m/m",
                  "Non_Farm_Employment_Change", "Rate/Decision",
                  "&#67;PI m/m", "%43%50%49 m/m",
                  "Non-Farm Employment Changes"):
        assert _is_extreme(title), title
    assert not _is_extreme("CPIndex")
    assert not _is_extreme("Core PCE Price Index")
    for impact in ("H1gh", "(High)", "[High]", "*High*", "🔴",
                   "red folder", "3.0", "high/impact", "&#72;igh",
                   Decimal(3), Fraction(3, 1), np.int64(3)):
        ev = _clean_events([_row("CPI", NOW, impact=impact)], NOW)
        assert len(ev) == 1, impact
    for country in ("U5D", "🇺🇸", Decimal(840), "840.0"):
        ev = _clean_events([_row("CPI", NOW, country=country)], NOW)
        assert len(ev) == 1, country
    rows = _covering_with(_row("C.P.I. m/m", NOW, country="U5D",
                               impact="H1gh"))
    st = _cal(rows).execution_state()
    assert st.paused and st.regime == "EXTREME_NEWS"


def test_aliased_keys_and_wrapped_fields_pause():
    rows = _covering_with(
        {"event_name": "CPI m/m", "currency_code": "USD",
         "impact_level": "High", "release_time": NOW.isoformat()})
    assert _cal(rows).execution_state().paused
    rows = _covering_with(
        {"title": ["CPI m/m"], "country": "USD",
         "impact": ["High"], "date": [NOW.isoformat()]})
    assert _cal(rows).execution_state().paused
    rows = _covering_with(
        {"title": "CPI m/m", "country": "USD", "impact": "High",
         "date": {"$date": NOW.isoformat()}})
    assert _cal(rows).execution_state().paused
    # Nested-list and generator-wrapper payload shapes.
    payload = [[_row("CPI m/m", NOW)]]
    assert _cal(payload).execution_state().paused
    assert _cal({"events": iter([_row("CPI m/m", NOW)])}
                ).execution_state().paused


def test_more_stamp_vocabularies_parse_to_the_print():
    cases = {
        "2026-10-15 14:00 CET": (2026, 10, 15, 13, 0),
        "2026-10-15 14:00 CEST": (2026, 10, 15, 12, 0),
        "2026-10-15 12:00 UTC+0": (2026, 10, 15, 12, 0),
        "2026-10-15 08:00 UTC-4": (2026, 10, 15, 12, 0),
        "Oct 15, 2026 8:00 AM": (2026, 10, 15, 12, 0),  # naive ET
        "2026/10/15 08:00": (2026, 10, 15, 12, 0),
        "10-15-2026 08:00": (2026, 10, 15, 12, 0),
    }
    for text, want in cases.items():
        assert _parse_time(text) == datetime(
            *want, tzinfo=timezone.utc), text
    epoch = int(NOW.timestamp())
    assert _parse_time(Decimal(epoch)) == NOW
    assert _parse_time(Fraction(epoch, 1)) == NOW
    assert _parse_time(np.int64(epoch)) == NOW


def test_duplicated_rows_do_not_alias_a_full_week():
    # 2 distinct low prints copied 10x + a Sunday GDP: raw span
    # Mon..Fri is aliased, not a known week hiding a CPI.
    mon = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)
    fri = datetime(2026, 10, 16, 10, 0, tzinfo=timezone.utc)
    rows = []
    for _ in range(10):
        rows.append(_row("Low A", mon, country="EUR",
                         impact="Low"))
        rows.append(_row("Low B", fri, country="EUR",
                         impact="Low"))
    rows.append(_row("GDP q/q", NOW + timedelta(days=3)))
    st = _cal(rows).execution_state()
    assert st.regime == "UNKNOWN" and st.degraded


def test_forged_cache_span_never_mints_clear(tmp_path):
    # Claimed raw span Mon..Fri, but the only event sits Sunday,
    # outside the claimed span: incoherent evidence, not coverage.
    path = tmp_path / "news.json"
    path.write_text(json.dumps({
        "ts": time.time(),
        "events": [{"title": "GDP q/q",
                    "time": (NOW + timedelta(days=3)).isoformat(),
                    "impact": "high", "country": "USD"}],
        "raw_rows": 100,
        "raw_min": "2026-10-12T10:00:00+00:00",
        "raw_max": "2026-10-16T10:00:00+00:00"}))
    cal = NewsCalendar(
        cache_path=path, clock=lambda: NOW,
        fetcher=lambda u, t: (_ for _ in ()).throw(
            ConnectionError("down")))
    st = cal.execution_state()
    assert st.regime == "UNKNOWN" and st.degraded


def test_news_read_surfaces_never_raise_and_title_secrets_redact():
    cal = _cal([_row("CPI m/m", NOW)])
    cal._serve = lambda now: (_ for _ in ()).throw(
        RuntimeError("boom"))
    assert cal.next_event() is None
    assert cal.next_extreme_event() is None
    assert cal.reaction_state() is None
    assert cal.calendar_status()["status"] == "UNKNOWN"
    evil = "CPI sk_live_1234567890abcdef\U000e0041\U000e0042"
    ev = _clean_events([_row(evil, NOW)], NOW)
    assert len(ev) == 1 and _is_extreme(ev[0].title)
    assert "sk_live" not in ev[0].title
    assert "\U000e0041" not in ev[0].title


# --------------------------------------------------------- macrotrend
def _frame(closes, start="2026-01-01", freq="D", col="close"):
    idx = pd.date_range(start, periods=len(closes), freq=freq,
                        tz="UTC")
    return pd.DataFrame({col: list(closes)}, index=idx)


def _rising(n=250, **kw):
    return _frame(np.linspace(100, 200, n), **kw)


def test_macro_aliasing_and_type_dress_never_vote():
    idx = pd.date_range("2026-01-01", periods=250, freq="D",
                        tz="UTC")
    one_bar = pd.DataFrame(
        {"close": list(np.linspace(100, 200, 250))},
        index=[idx[0]] * 250)
    assert ema_bias(one_bar) == 0  # one sample aliased as many
    assert ema_bias(_frame([100.0] * 249 + [True])) == 0
    assert ema_bias(_frame(
        [str(v) for v in np.linspace(100, 200, 250)])) == 0
    # Rows shuffled: the newest bar is the read, not the last row.
    assert ema_bias(_rising().iloc[::-1]) == 1
    # Honest respelled column still votes.
    assert ema_bias(_rising(col="Close")) == 1
    assert ema_bias(_rising()) == 1


def test_macro_stale_tf_and_forged_result_never_mint_golden():
    r = compute_macrotrend({
        "D1": _rising(), "W1": _rising(),
        "MN1": _rising(start="2020-01-01")})
    assert r.golden_swing is False and r.mn1_ema == 0
    # Respelled mapping keys are the same honest frames.
    r2 = compute_macrotrend({"d1": _rising(), " w1 ": _rising(),
                             "mn1": _rising()})
    assert r2.golden_swing is True
    forged = MacroTrendResult(
        golden_swing=True, alignment_label="Golden_Swing\x1b[31m",
        alignment_level=99.0)
    assert forged.golden_swing is False
    assert forged.alignment_level == 1.0
    assert "\x1b" not in forged.describe()
    assert "99" not in forged.describe()


# ---------------------------------------------------------------- dxy
def _osc(n=60, mirror=False, start="2026-01-01"):
    rets = np.sin(np.arange(n) / 3.0) * 0.01
    if mirror:
        rets = -rets
    closes = 100.0 * np.cumprod(1.0 + rets)
    idx = pd.date_range(start, periods=n, freq="h", tz="UTC")
    return pd.DataFrame({"close": closes}, index=idx)


def test_dxy_bonus_and_correlation_type_dress():
    class Lying:
        def __float__(self):
            return -0.9

    assert dxy_bonus(Lying())[0] == 0.0
    assert dxy_bonus(Decimal("-0.9"))[0] == 0.5
    assert dxy_bonus(Fraction(-9, 10))[0] == 0.5
    gold, dxy = _osc(), _osc(mirror=True)
    assert dxy_correlation(gold, dxy)[0] == pytest_approx_neg()
    for bad_period in (0, -5, True, "50", float("nan")):
        corr, status = dxy_correlation(gold, dxy, period=bad_period)
        assert corr == 0.0 and "period" in status, bad_period
    neg = gold.copy()
    neg["close"] = -neg["close"]
    assert dxy_correlation(neg, dxy)[0] == 0.0
    dup_g = pd.DataFrame(
        {"close": list(np.linspace(100, 110, 60))},
        index=[gold.index[0]] * 60)
    dup_d = pd.DataFrame(
        {"close": list(np.linspace(110, 100, 60))},
        index=[gold.index[0]] * 60)
    assert dxy_correlation(dup_g, dup_d)[0] == 0.0
    assert dxy_correlation(
        gold.rename(columns={"close": "Close"}), dxy)[0] < -0.9


def pytest_approx_neg():
    import pytest
    return pytest.approx(-1.0, abs=0.05)


class _Feed:
    def __init__(self, df):
        self._df = df

    def bars_for(self, symbol, tf, count):
        return self._df


def test_dxy_incoherent_state_and_stale_tracker_unavailable():
    forged = DXYState(corr=None, available=True,
                      status="x\x1b[31m[evil](http://e.example)")
    assert forged.available is False
    assert "\x1b" not in forged.describe()
    assert "[" not in forged.describe()
    big_dxy = _osc(300, mirror=True)
    state = DXYTracker(_Feed(big_dxy)).refresh(None)
    assert state.available is False  # no gold, no measured corr
    # DXY ends ~9d before gold ends: overlap is stale evidence.
    gold_later = _osc(300, start="2026-01-10")
    state = DXYTracker(_Feed(big_dxy)).refresh(gold_later)
    assert state.available is False
    assert "stale" in state.status
    # Honest aligned tracker still measures.
    state = DXYTracker(_Feed(big_dxy)).refresh(_osc(300))
    assert state.available is True and state.corr < -0.9


# ------------------------------------------------------------- funding
def test_smt_funding_type_dress_and_injection():
    ev = SimpleNamespace(
        direction=1, kind="smt\x1b[31m",
        detail="[x](http://evil.example) sk_live_abcdef " + "A" * 5000)
    assert smt_funding_event(
        ev, playbook="v_reversal", direction=1,
        at_level="false") is None
    assert smt_funding_event(
        ev, playbook="v_reversal", direction=float("nan"),
        at_level=True) is None
    assert smt_funding_event(
        ev, playbook="v_reversal", direction=1.9,
        at_level=True) is None
    assert smt_funding_event(
        ev, playbook="v_reversal", direction=True,
        at_level=True) is None
    honest = smt_funding_event(
        ev, playbook="V-Reversal", direction=1, at_level=True)
    assert honest is not None and honest.colour == 5.0
    assert "\x1b" not in honest.kind
    assert "[" not in honest.detail
    assert "sk_live" not in honest.detail
    assert len(honest.detail) <= 200


def test_funding_colour_aliasing_and_forged_events():
    rep = FundingReport(events=[
        FundingEvent("sweep", 5.0, key="sweep:1")] * 4)
    assert rep.colour == 5.0  # one sample aliased as many
    assert rep.to_dict()["colour_total"] == 5.0
    assert len(rep.to_dict()["events"]) == 1
    forged = FundingEvent("x\x1b[31m", float("nan"),
                          invalidation=float("inf"),
                          detail="[y](http://evil.example)")
    out = forged.to_dict()
    assert out["colour"] == 0.0 and out["invalidation"] is None
    assert "\x1b" not in out["kind"] and "[" not in out["detail"]
    huge = FundingEvent("sweep", 1e9, key="sweep:2")
    assert huge.to_dict()["colour"] <= 25.0
    junk = FundingReport(events=["junk", None,
                                 FundingEvent("sweep", 5.0,
                                              key="sweep:3")])
    assert junk.colour == 5.0


def _absorption_bars(distinct=True):
    idx = pd.date_range("2026-01-01", periods=8, freq="h",
                        tz="UTC")
    if not distinct:
        idx = [idx[0]] * 8
    return pd.DataFrame(
        {"open": [100.0] * 8, "high": [101.0] * 8,
         "low": [90.0] * 8, "close": [100.0] * 8}, index=idx)


def test_funding_detect_degenerate_inputs_never_mint_or_raise():
    zone = {"top": 95.0, "bottom": 92.0}
    dup = detect_funding_events(
        _absorption_bars(distinct=False), direction=1, atr=1.0,
        zone=zone)
    assert dup.events == []  # one bar aliased as 8 pushes
    honest = detect_funding_events(
        _absorption_bars(), direction=1, atr=1.0, zone=zone)
    assert [e.kind for e in honest.events] == ["absorption"]
    for kw in ({"direction": 0, "atr": 1.0},
               {"direction": float("nan"), "atr": 1.0},
               {"direction": True, "atr": 1.0},
               {"direction": 1, "atr": float("nan")},
               {"direction": 1, "atr": float("inf")},
               {"direction": 1, "atr": "5"},
               {"direction": 1, "atr": True}):
        rep = detect_funding_events(
            _absorption_bars(), zone=zone, **kw)
        assert rep.events == [] and rep.colour == 0.0, kw
    inverted = detect_funding_events(
        _absorption_bars(), direction=1, atr=1.0,
        zone={"top": 92.0, "bottom": 95.0})
    assert inverted.events == []
    assert funding_mod.ABSORPTION_COLOUR == 4.0


# ---------------------------------------------------- composed rehearsal
def test_composed_degenerate_payloads_never_mint_clear_or_vote():
    # News: full-week-shaped payload, CPI respelled every new way.
    rows = []
    monday = datetime(2026, 10, 12, tzinfo=timezone.utc)
    for d in range(5):
        for i, hour in enumerate((1, 6, 11, 14, 18, 21)):
            rows.append(_row(
                f"Print {d}-{i}",
                monday + timedelta(days=d, hours=hour),
                country=("EUR", "GBP", "JPY", "USD")[i % 4],
                impact=("Low", "Medium")[i % 2]))
    rows.append({"event_name": "C.P.I. m/m",
                 "currency_code": "U5D", "impact_level": "H1gh",
                 "release_time": NOW.isoformat()})
    cal = _cal(rows)
    st = cal.execution_state()
    assert st.paused and st.regime == "EXTREME_NEWS"
    assert not st.degraded and st.calendar_status == "OK"
    # Macro/DXY/funding degenerate reads mint no vote/bonus/colour.
    macro = compute_macrotrend({
        "D1": _rising(), "W1": _rising(),
        "MN1": _rising(start="2020-01-01")})
    assert macro.golden_swing is False
    assert dxy_bonus(object())[0] == 0.0
    rep = detect_funding_events(
        _absorption_bars(distinct=False), direction=1,
        atr=float("nan"), zone={"top": 95.0, "bottom": 92.0})
    assert rep.colour == 0.0 and rep.events == []
    # Honest composed controls still pass.
    assert compute_macrotrend(
        {"D1": _rising(), "W1": _rising(),
         "MN1": _rising()}).golden_swing is True
    assert dxy_bonus(-0.9)[0] == 0.5
