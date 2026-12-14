"""Web3 slice A audit: junk must degrade named, never lie or crash."""
import json
import math
import urllib.request
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

HUGE = 10 ** 400
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def _frame(n=40, start="2026-12-01", freq="1h"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    close = [3700.0 + i for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [10.0] * n}, index=idx)


def _cands(r=2.0, n=12, reason="target"):
    return [{"bar": i, "time": f"2026-12-{i + 1:02d}", "entry": 3700,
             "stop": 3690, "target": 3720, "atr": 5, "r": r,
             "reason": reason, "hold": 3} for i in range(n)]


# --- freshness: future / garbage / missing is never LIVE 0s ----------
def test_status_unknown_last_bar_is_stale_named():
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import compute_status
    for last in (None, "garbage", (NOW + timedelta(hours=2)).isoformat(),
                 123, ""):
        out = compute_status(server_time="", market_open=True,
                             last_bars={"H1": last}, now=NOW)
        row = out["tfs"]["H1"]
        assert row["stale"] is True, last
        assert row["last_bar"] is None, last
        assert row["age_s"] is None, last
    closed = compute_status(server_time="", market_open=False,
                            last_bars={}, now=NOW)
    assert closed["tfs"]["H1"]["stale"] is False  # closed is not a breach
    page = build_terminal_page()
    assert "age unknown" in page
    # The unknown branch must precede any age rounding (null
    # rounded to LIVE 0s before).
    assert page.index("age unknown") < page.index("Math.round(s.age_s)")


# --- session levels: real shape is high/low + label_high/label_low ---
def test_signal_page_draws_session_level_shape():
    from goldenswing.charts.signal_web import build_signal_web_page
    page = build_signal_web_page({"session_levels": [
        {"label_high": "Friday H", "high": 3750.0,
         "label_low": "Friday L", "low": 3650.0}]})
    assert "label_high" in page and "label_low" in page
    seg = page[page.index("MODEL.session_levels"):]
    seg = seg[:seg.index("fitContent")]
    assert "l.price" not in seg and "l.label)" not in seg
    assert "l.high" in seg and "l.low" in seg


# --- RSI aligned to cleaned, deduped bars -----------------------------
def test_rsi_aligned_to_cleaned_bars_signal_and_reader():
    from goldenswing.charts.reader_page import build_reader_chart_model
    from goldenswing.charts.signal_web import _chart_tf_model
    frame = _frame(40)
    frame.iloc[20, frame.columns.get_loc("close")] = float("nan")
    frame = pd.concat([frame, frame.iloc[[39]]])  # duplicate last bar
    chart = _chart_tf_model(frame, tf="H1")
    bar_times = [b["time"] for b in chart["bars"]]
    assert bar_times == sorted(set(bar_times))
    rsi_times = [p["time"] for p in chart["rsi"]]
    assert rsi_times and set(rsi_times) <= set(bar_times)
    assert rsi_times == sorted(set(rsi_times))
    assert rsi_times[-1] == bar_times[-1]
    model = build_reader_chart_model(
        frames={"H1": frame}, reads={}, entry_clock="H1")
    bar_times = [b["time"] for b in model["bars"]]
    rsi_times = [p["time"] for p in model["rsi"]]
    assert rsi_times and set(rsi_times) <= set(bar_times)
    assert rsi_times == sorted(set(rsi_times))


# --- session spans / structure indices share cleaned coordinates ------
def test_session_spans_aligned_to_cleaned_rows():
    from goldenswing.charts.terminal_server import bars_to_rows, session_spans
    # 07:00-09:59 UTC is the London killzone: one span over the
    # whole window. A corrupt middle bar + duplicate last bar
    # must shrink the span to the drawn rows (pre-fix it ran to
    # the raw frame's end, past the last drawn candle).
    frame = _frame(180, start="2026-12-01 07:00", freq="1min")
    frame.iloc[90, frame.columns.get_loc("close")] = float("nan")
    frame = pd.concat([frame, frame.iloc[[179]]])
    rows = bars_to_rows(frame)
    spans = session_spans(frame)
    assert len(rows) == 179
    assert spans == [[0, 179]]


class _Provider:
    def __init__(self, frame, studies=None):
        self._frame, self._studies = frame, studies

    def frames(self, tf):
        return self._frame if tf == "H1" else None

    def studies(self):
        return self._studies

    def status(self):
        return {"server_time": NOW.isoformat(), "market_open": True,
                "tfs": {"H1": "garbage"}}


def _get(server, path):
    req = urllib.request.Request(server.url.rstrip("/") + path)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read())


def test_frames_structure_indices_and_studies_junk_degrade():
    from goldenswing.charts.terminal_server import TerminalServer
    frame = _frame(120)
    frame.iloc[60, frame.columns.get_loc("close")] = float("nan")
    frame = pd.concat([frame, frame.iloc[[119]]])
    studies = {"signal": ["x"], "signal_time": {"a": 1},
               "zone": "junk", "nearby": "junk",
               "fib": {"levels": "junk", "range": "x", "ote": [1]}}
    server = TerminalServer(_Provider(frame, studies), port=0)
    server.start()
    try:
        code, payload = _get(server, "/api/frames?tf=H1&overlays=all")
        assert code == 200
        n = len(payload["bars"])
        for start, end in payload["sessions"]:
            assert 0 <= start < end <= n
        structure = payload["structure"]
        for group in ("swings", "breaks", "liquidity", "fvgs"):
            for item in structure[group]:
                for key in ("bar", "created_bar", "mitigated_bar"):
                    if item.get(key) is not None:
                        assert 0 <= item[key] < n, (group, item)
        path = structure.get("expected_path")
        if path:
            for point in path["points"]:
                if point.get("bar") is not None:
                    assert 0 <= point["bar"] < n
        # Studies junk degrades to a drawable shape, never raw junk.
        clean = payload["studies"]
        assert clean is None or (
            isinstance(clean.get("nearby"), list)
            and (clean.get("zone") is None
                 or isinstance(clean.get("zone"), dict))
            and (clean.get("fib") is None
                 or isinstance(clean.get("fib"), dict)))
        code, status = _get(server, "/api/status")
        assert code == 200
        assert status["tfs"]["H1"]["stale"] is True
        assert status["tfs"]["H1"]["last_bar"] is None
    finally:
        server.stop()


def test_terminal_js_guards_studies_and_structure_shapes():
    from goldenswing.charts.terminal import build_terminal_page
    page = build_terminal_page()
    assert "arr(studies.nearby)" in page
    assert "arr(structure.session_levels)" in page


# --- signal verdict: unknown reason / absurd / string R ---------------
@pytest.mark.parametrize("rows", [
    _cands(reason="banana"), _cands(reason=None),
    _cands(r=1e9), _cands(r=-1e9), _cands(r="2.0"),
    _cands(r=True), _cands(r=HUGE),
])
def test_signal_verdict_junk_rows_never_take(rows):
    from goldenswing.charts.signal_web import build_signal_web_model
    model = build_signal_web_model(frames={}, candidates=rows)
    assert model["verdict"] == "HOLD"
    assert model["summary"]["n"] == 0
    assert "excluded" in model["verdict_line"]
    pf = model["summary"]["profit_factor"]
    assert pf is None or math.isfinite(pf)


def test_signal_all_winners_pf_is_not_inf():
    from goldenswing.charts.signal_web import (
        build_signal_web_model,
        build_signal_web_page,
    )
    model = build_signal_web_model(frames={}, candidates=_cands())
    assert model["verdict"] == "TAKE"
    pf = model["summary"]["profit_factor"]
    assert pf is None or math.isfinite(pf)
    assert "∞" not in build_signal_web_page(model)


def test_signal_count_capped():
    from goldenswing.charts.signal_web import (
        _count,
        build_signal_web_model,
        build_signal_web_page,
    )
    assert _count(HUGE) <= 10_000_000
    assert _count(1e18) <= 10_000_000
    model = build_signal_web_model(frames={}, candidates=_cands(n=3000))
    page = build_signal_web_page(model)
    assert page.count('data-code="target"') <= 2001


# --- desk contradiction -------------------------------------------------
def test_desk_contradiction_named_not_dressed_as_fact():
    from goldenswing.charts.desk_web import render_desk_web
    page = render_desk_web({
        "closed": 0, "expectancy": 1.5, "evaluated": 2, "proposed": 9,
        "participation_rate": 0.5,
        "by_playbook": {"x": {"closed": 3, "expectancy": 1.0,
                              "win_rate": 1.0}}})
    assert "contradict" in page.lower()
    assert "No closed trades yet" not in page
    assert "Desk expectancy +1.500R" not in page


# --- study direction 0 / NaN score --------------------------------------
def test_study_direction_zero_flat_and_nan_score_dash():
    from goldenswing.charts.study_page import build_chart_page, mt5_verdict_lines
    cfg = {"width": 1200, "height": 1500, "style": "signal",
           "bars": [], "ledger": [],
           "header": {"direction": 0, "score_value": float("nan"),
                      "instrument": "XAUUSD", "entry": 3700.0,
                      "stop": 3690.0, "zone": [3695.0, 3705.0],
                      "targets": [3720.0], "atr": 5.0,
                      "kind": "qm", "timestamp": "2026-12-14"}}
    page = build_chart_page(cfg)
    assert "FLAT" in page and "SHORT" not in page
    assert "score —" in page and "score nan" not in page.lower()
    lines = mt5_verdict_lines(
        direction=0, instrument="XAUUSD", playbook="qm",
        shown_score="Score nan", verdict=None, bias_d1=0, bias_h4=0,
        trigger="?", clock="M15", entry=3700.0, stop=3690.0,
        broker_stop=None, fill_price=None, targets=[3720.0])
    assert lines[0].startswith("FLAT")
    assert "nan" not in " ".join(lines).lower()


# --- clean_bar: impossible / string / huge / bool times, extras --------
def test_clean_bar_dicts_reject_impossible_and_junk():
    from goldenswing.charts.safe_json import clean_bar_dicts
    good = {"time": 1767225600, "open": 100, "high": 110, "low": 90,
            "close": 105, "volume": 3, "evil": {"x": 1}}
    bad = [
        {**good, "time": 1767229200, "high": 101},   # high < close
        {**good, "time": 1767232800, "low": 104},    # low > open? no: >close? low 104 <105 but >open 100
        {**good, "time": "1767225600"},
        {**good, "time": "garbage"},
        {**good, "time": HUGE},
        {**good, "time": True},
        {**good, "time": 1767225600.5},
        {**good, "time": -5},
        {**good, "time": 1767236400, "open": "100"},
        {**good, "time": 1767240000, "close": HUGE},
    ]
    out = clean_bar_dicts([good, *bad])
    assert len(out) == 1
    assert set(out[0]) <= {"time", "open", "high", "low", "close",
                           "volume"}


def test_clean_bar_rows_reject_junk_and_strip_extras():
    from goldenswing.charts.safe_json import clean_bar_rows
    good = ["2026-12-01T00:00:00+00:00", 100, 110, 90, 105, 3,
            "extra", {"evil": 1}]
    bad = [
        ["2026-12-01T01:00:00+00:00", 100, 101, 90, 105],
        ["garbage", 100, 110, 90, 105],
        [HUGE, 100, 110, 90, 105],
        [True, 100, 110, 90, 105],
        ["2026-12-01T02:00:00+00:00", "100", 110, 90, 105],
    ]
    out = clean_bar_rows([good, *bad])
    assert len(out) == 1
    assert len(out[0]) == 6


# --- OverflowError on huge ints in _num / _fmt / _price ----------------
def test_huge_ints_never_overflow_formatters():
    from goldenswing.charts import reader_page, signal_web, study_page, tv_page
    assert signal_web._num(HUGE) == 0.0
    assert signal_web._fmt(HUGE) == "0.00"
    assert study_page._fmt(HUGE) == "—"
    assert study_page._fmt("3700") == "—"
    assert tv_page._fmt(HUGE) == "—"
    assert tv_page._fmt(float("nan")) == "—"
    assert reader_page._price(HUGE) is None
    assert reader_page._price(1e308) is None
    assert reader_page._price("3700") is None


# --- unhashable state / session -----------------------------------------
def test_unhashable_state_and_session_do_not_crash():
    from goldenswing.charts.reader_page import _reader_html
    from goldenswing.charts.signal_web import build_signal_web_page
    model = {
        "reader": {"available": True, "verdict_line": "v",
                   "rows": [{"tf": "H1", "state": ["agree"],
                             "bias_word": "long"}]},
        "coverage": {"verdict_line": "c", "absent_sessions": [[]],
                     "sessions": [{"session": [], "plain": "x",
                                   "present": True, "candidates": 1,
                                   "finished": 1, "total_r": 1.0,
                                   "expectancy": 1.0}]},
        "groups": [{"code": [], "title": "t", "meaning": "m",
                    "count": 1, "total_r": 1.0, "candidates": []}],
    }
    assert build_signal_web_page(model)
    assert _reader_html(model["reader"])


# --- frames junk ----------------------------------------------------------
def test_signal_model_frames_junk_degrades():
    from goldenswing.charts.signal_web import build_signal_web_model
    for frames in ("junk", [], {"H1": "junk"}, {"H1": _frame(5)},
                   {"H1": pd.DataFrame({"x": [1, 2, 3]})}):
        model = build_signal_web_model(frames=frames,
                                       candidates=_cands())
        assert model["verdict"] in ("TAKE", "HOLD")
    model = build_signal_web_model(frames={}, candidates="junk")
    assert model["verdict"] == "HOLD" and model["candidate_count"] == 0
    model = build_signal_web_model(frames={}, candidates={"a": 1})
    assert model["candidate_count"] == 0


def test_tv_role_pages_frames_and_lifecycle_junk():
    from goldenswing.charts.tv_page import build_role_pages
    pages = build_role_pages(frames="junk", lifecycle=None)
    assert len(pages) == 3
    pages = build_role_pages(
        frames={"H1": "junk", "M15": _frame(50)}, lifecycle=None)
    assert len(pages) == 3


# --- tv ledger / bars junk ------------------------------------------------
def test_tv_role_page_ledger_bars_junk():
    from goldenswing.charts.tv_page import _bars_json, _split_lines, role_page
    cfg = {"ledger": [123, None, "x" * 5000] * 50,
           "bars": ["junk", {"close": "x"}],
           "header": "junk"}
    page = role_page(cfg, instrument="XAUUSD", playbook="qm",
                     score_line="Score 1", tf_label="H1")
    assert "height:-" not in page
    frame = _frame(5)
    frame["close"] = ["a", "b", "c", "d", "e"]
    assert _bars_json(frame) == []
    inside, tags = _split_lines(
        ["junk", {"price": "x"}, {"price": 100.0},
         {"price": True, "color": "red", "title": "t"}], (0.0, 200.0))
    assert inside == [] and tags == []


# --- study page dims / model junk -----------------------------------------
def test_study_chart_page_dims_and_model_junk():
    from goldenswing.charts.study_page import build_chart_page
    for cfg in ({}, {"width": "x", "height": None},
                {"width": -5, "height": HUGE},
                {"width": True, "height": 10 ** 9,
                 "header": [], "ledger": "abc", "bars": "junk"},
                {"width": 1200, "height": 1000, "style": "signal",
                 "header": {"direction": 1},
                 "ledger": [1, None], "bars": [{"close": 1}]},
                "junk", None):
        page = build_chart_page(cfg)
        assert isinstance(page, str) and page


# --- host guard @ -----------------------------------------------------------
def test_host_guard_at_sign_and_junk_ports():
    from goldenswing.charts.terminal_server import _host_allowed
    for host in ("[::1]@evil.com", "127.0.0.1:8899@evil.com",
                 "localhost@evil.com", "127.0.0.1:abc",
                 "[::1]junk", "127.0.0.1:99999", "evil.com",
                 "127.0.0.1 evil.com", "127.0.0.1/evil"):
        assert _host_allowed(host, "127.0.0.1") is False, host
    for host in ("127.0.0.1", "127.0.0.1:8899", "localhost:8899",
                 "[::1]:8899", "::1"):
        assert _host_allowed(host, "127.0.0.1") is True, host


# --- reader targets cap / price cap / bool ts ------------------------------
def test_reader_targets_cap_price_cap_bool_ts():
    from goldenswing.charts.reader_page import _ts_of, build_reader_chart_model
    model = build_reader_chart_model(
        frames={"H1": _frame(30)}, reads={}, entry_clock="H1",
        entry=3700.0, stop=3690.0, direction=1,
        targets=[3700.0 + i for i in range(100)])
    target_levels = [lv for lv in model["levels"]
                     if lv["label"].startswith("target")]
    assert 0 < len(target_levels) <= 20
    assert _ts_of(True) is None
    assert _ts_of("junk") is None
    assert _ts_of(HUGE) is None
