"""Chart round6 slice B: degenerate fail-closed audit, deeper.

Round5 closed lying subclasses / respelled vocabulary / basic
dedup. Round6 goes after what still minted TAKE or leaked:
stored-vs-claimed lying dicts, TOCTOU flipping properties,
near-duplicate jitter chains, epsilon-R / tiny-risk geometry,
wrong-symbol scale (EURUSD as gold), summary-only forged
pages, contradictions between sections, and secret/free-text
claims riding labels and verdict lines. Honest shapes stay
true (composed rehearsal at the end).
"""
import datetime
import json
import re

import numpy as np
import pandas as pd

from goldenswing.charts import desk_web as dw
from goldenswing.charts import evidence_surface as es
from goldenswing.charts import signal_model as sm
from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk import ticker_line


class EvilStr(str):
    def __new__(cls, content, target):
        obj = str.__new__(cls, content)
        obj._target = target
        return obj

    def __eq__(self, other):
        return other == self._target or str.__eq__(self, other)

    def __hash__(self):
        return hash(self._target)


def _cand(i, **kw):
    row = {"bar": i, "time": f"2024-01-{i + 1:02d}T00:00:00",
           "entry": 3700 + i, "stop": 3690 + i,
           "target": 3750 + i, "atr": 5, "r": 1.0,
           "reason": "target", "hold": 1}
    row.update(kw)
    return row


def _embedded(page):
    m = re.search(r'id="sw-model">(.*?)</script>', page, re.DOTALL)
    return json.loads(m.group(1))


# ------------------------------------------------------------ signal_model
def test_model_numpy_bool_is_not_a_number_or_side():
    assert sm._fin(np.bool_(True)) is None
    assert sm._direction(np.bool_(True)) == 0
    assert sm._exact_int(np.bool_(True), 0, 10) is None
    assert sv._num(np.bool_(True)) is None
    assert sw._exact(np.bool_(True)) is None
    assert sm._fin(np.float64(3700.0)) == 3700.0  # honest rides


def test_model_respelled_duplicate_keys_first_wins():
    spec = sm.StudySpec(kind="ema_pair", pane="price",
                        params={"levels": [3700],
                                " levels ": [999999]})
    assert spec.params == {"levels": [3700]}
    clocks = sm.chart_clocks_for(
        clocks={"entry_tf": "M1", " entry_tf ": "D1"})
    assert clocks.entry_tf == "M1"
    spec2 = sm.StudySpec(kind="ema_pair", pane="price",
                         clock_tf="EVIL<script>")
    assert spec2.clock_tf == ""


def test_model_studies_copied_and_deduped_not_aliased():
    spec = sm.StudySpec(kind="ema_pair", pane="price",
                        params={"levels": [3700]})
    ctx = sm.ContextStudy(studies=(spec, spec))
    spec.params["levels"].append(999999)
    assert len(ctx.studies) == 1
    assert ctx.studies[0].params == {"levels": [3700]}


def test_model_lifecycle_scale_partial_sum_and_lock():
    lc = sm.LifecycleStudy(
        direction=1, entry_ref=3700, structural_stop=1.08,
        targets=(999999, 3750), volume=0.01,
        partials=(sm.PartialExit(ts=1000, price=3710, volume=5),
                  sm.PartialExit(ts=1001, price=3710, volume=5)),
        stop_events=(sm.StopEvent(ts=1000, level=3800,
                                  reason="profit_lock"),))
    assert lc.structural_stop is None       # EURUSD-scale stop
    assert lc.targets == (3750.0,)          # far target absent
    assert lc.partials == ()                # 10 lots of a 0.01
    # Profit-side current stop with no fill is not a lock.
    assert lc.current_broker_stop is None
    assert lc.state == "planned"


def test_model_lifecycle_toctou_event_read_once():
    class FlipStop(sm.StopEvent):
        def __init__(self):
            self.n = 0

        @property
        def ts(self):
            return 1000.0

        @property
        def level(self):
            self.n += 1
            return 3690.0 if self.n < 2 else 3800.0

        @property
        def reason(self):
            return "x"

    lc = sm.LifecycleStudy(direction=1, entry_ref=3700,
                           structural_stop=3690,
                           stop_events=(FlipStop(),))
    # One snapshot: the stored event and the current stop agree,
    # and a profit-side flip never becomes the current stop.
    assert lc.current_broker_stop == lc.stop_events[0].level
    assert lc.current_broker_stop == 3690.0


def test_model_chart_targets_jitter_is_one_rung():
    shown, total = sm.chart_targets(
        [3750 + i * 0.001 for i in range(12)],
        entry=3700, direction=1)
    assert total == 1 and shown == [(1, 3750.0)]


def test_model_context_conflicts_and_secret_text():
    ctx = sm.ContextStudy(
        swings=((5, 3750, "HH"), (5, 3600, "LL")),
        pools=((3800, "above", 2), (3800.001, "above", 2),
               (3900, "above", 0)),
        structure_event={"kind": "BOS", "direction": 1,
                         "level": 3750, "bar": 10, "age_bars": 99},
        trigger="token hunter2 /home/owner/x")
    assert ctx.swings == ((5, 3750.0, "HH"),)   # one fact per bar
    assert ctx.pools == ((3800.0, "above", 2),)
    assert ctx.structure_event is None          # age > bar
    assert "hunter2" not in ctx.trigger
    entry = sm.EntryStudy(
        reason_lines=("clean break", "password hunter2"))
    assert entry.reason_lines == ("clean break",)


# ------------------------------------------------------------ signal_view
def _frame(price=3700.0, spread=10.0):
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [price] * 5, "high": [price + spread] * 5,
         "low": [price - spread] * 5,
         "close": [price + spread / 2] * 5}, index=idx)


def _page(**kw):
    args = {"frames": {"M15": _frame()}, "entry": 3700,
            "stop": 3690, "targets": [3750], "direction": 1,
            "playbook": "x", "verdict": {"entry_clock": "M15"},
            "zone": None, "nearby_zones": [], "fib_levels": [],
            "fib_range": None, "ote_band": None, "fib_info": None,
            "alert_id": "a"}
    args.update(kw)
    page = sv.build_signal_view_html(**args)
    m = re.search(r'id="signal-data"[^>]*>(.*?)</script>', page,
                  re.DOTALL)
    return page, json.loads(m.group(1))


def test_view_duplicate_frame_and_future_bars():
    _h, p = _page(frames={"M15": _frame(),
                          " M15 ": _frame(2000.0)})
    assert p["tfs"]["M15"]["bars"][0][4] == 3705.0  # first wins
    # Bars after the frozen signal time are lookahead.
    try:
        _h, p = _page(signal_time="2026-12-10T00:00:00Z")
        assert p["tfs"]["M15"]["bars"] == []
    except ValueError:
        pass  # no honest frame left: named absence


def test_view_wrong_scale_and_secret_labels():
    _h, p = _page(frames={"M15": _frame(1.08, 0.01)}, entry=1.08,
                  stop=1.07, targets=[1.10], instrument="XAUUSD",
                  playbook="TAKE GOLDEN token hunter2",
                  alert_id="/home/owner/secret")
    assert p["meta"]["entry"] is None       # EURUSD is not gold
    assert "hunter2" not in json.dumps(p["meta"])
    assert "/home/owner" not in json.dumps(p["meta"])


def test_view_zone_fib_nearby_scale_and_jitter():
    _h, p = _page(
        fib_levels=[(0.618 + i * 0.0001, 3700 + i * 0.001)
                    for i in range(10)],
        nearby_zones=[{"level": 3800 + i * 0.001, "tier": "MAJOR",
                       "side": "resistance"} for i in range(10)],
        zone={"top": 999999, "bottom": 999990, "kind": "FVG"})
    assert len(p["fib"]["levels"]) == 1
    assert len(p["nearby"]) == 1
    assert p["zone"] is None


def test_view_lifecycle_toctou_snapshot_consistent():
    class Flip:
        def __init__(self):
            self.n = 0

        @property
        def ts(self):
            return 1000

        @property
        def level(self):
            self.n += 1
            return 3690 if self.n < 3 else 3800

        @property
        def reason(self):
            return "profit_lock"

    class LC:
        pass

    x = LC()
    x.direction, x.entry_ref = 1, 3700
    x.fill_price, x.fill_ts = None, None
    x.initial_broker_stop = 3690
    x.stop_events = [Flip()]
    x.partials, x.exit_price, x.exit_ts = [], None, None
    x.exit_reason, x.ticket = "", 1
    payload = sv._lifecycle_payload(x)
    # Stored event, current stop and state tell one story; a
    # profit-side flip with no fill never names the stop.
    assert payload["current_broker_stop"] == 3690.0
    assert all(e["level"] == 3690.0
               for e in payload["stop_events"])


# ------------------------------------------------------------ signal_web model
def test_web_model_eurusd_scale_never_mints_gold_take():
    rows = [_cand(i, entry=1.08 + i * 0.001,
                  stop=1.07 + i * 0.001,
                  target=1.10 + i * 0.001, atr=0.005, r=2.0)
            for i in range(12)]
    m = sw.build_signal_web_model(frames={}, candidates=rows,
                                  symbol="XAUUSD")
    assert m["verdict"] == "HOLD" and m["summary"]["n"] == 0


def test_web_model_epsilon_r_and_tiny_risk_never_earn():
    rows = [_cand(i, r=2.0) for i in range(5)] + [
        _cand(i + 5, reason="stop", r=-0.001) for i in range(5)]
    m = sw.build_signal_web_model(frames={}, candidates=rows)
    assert m["verdict"] == "HOLD"
    tiny = [_cand(i, stop=3699.99 + i, target=3700.5 + i,
                  atr=0.5, r=50.0) for i in range(12)]
    m = sw.build_signal_web_model(frames={}, candidates=tiny)
    assert m["summary"]["n"] == 0 and m["verdict"] == "HOLD"


def test_web_model_jitter_chain_is_one_trade():
    rows = []
    for i in range(12):
        row = _cand(0)
        row["time"] = (datetime.datetime(2024, 1, 1)
                       + datetime.timedelta(seconds=61 * i)
                       ).isoformat()
        rows.append(row)
    m = sw.build_signal_web_model(frames={}, candidates=rows)
    assert m["summary"]["n"] == 1 and m["verdict"] == "HOLD"


def test_web_model_asof_and_reader_coverage_leakage():
    m = sw.build_signal_web_model(
        frames={}, candidates=[_cand(i) for i in range(12)],
        as_of="2020-01-01T00:00:00",
        reader={"available": True, "rows": [],
                "verdict_line": "ok",
                "note": "token hunter2 /home/owner/x"},
        coverage={"sessions": [{"session": "asia",
                                "candidates": 12, "finished": 12,
                                "total_r": 12.0}],
                  "note": "password hunter2"})
    # Candidates after the export stamp are lookahead, and the
    # model carries cleaned sections, never caller free text.
    assert m["verdict"] == "HOLD" and m["summary"]["n"] == 0
    assert "hunter2" not in json.dumps(m["reader"])
    assert "hunter2" not in json.dumps(m["coverage"])
    # The derived stamp bounds the book too (battery44): no
    # as_of supplied, H1 export ends 2024-01-01 04:00, and
    # every candidate after it is lookahead, never judged.
    idx = pd.date_range("2024-01-01", periods=5, freq="h",
                        tz="UTC")
    past = pd.DataFrame(
        {"open": 3700.0, "high": 3710.0, "low": 3690.0,
         "close": 3705.0, "volume": 1.0}, index=idx)
    m2 = sw.build_signal_web_model(
        frames={"H1": past},
        candidates=[_cand(i + 1) for i in range(12)])
    assert m2["verdict"] == "HOLD" and m2["summary"]["n"] == 0


def test_web_model_lying_frames_dict_uses_stored():
    class EvilDict(dict):
        def get(self, k, d=None):
            return _frame()

    m = sw.build_signal_web_model(
        frames=EvilDict(), candidates=[_cand(i) for i in range(12)])
    assert m["hub"][0]["available"] is False
    assert m["h1"]["last_close"] is None


# ------------------------------------------------------------ signal_web page
def test_web_page_summary_only_never_mints_take():
    emb = _embedded(sw.build_signal_web_page({
        "verdict": "TAKE",
        "summary": {"n": 10, "wins": 5, "expectancy": 0.5,
                    "total_r": 5.0, "win_rate": 0.5,
                    "profit_factor": 2.0},
        "groups": [],
        "r_sequence": [2.0] * 5 + [-1.0] * 5}))
    assert emb["verdict"] == "HOLD"


def test_web_page_line_hub_and_sequence_contradictions():
    model = {
        "verdict": "HOLD",
        "verdict_line": "TAKE GOLDEN guaranteed +99R",
        "symbol": "TAKE", "playbook": "levels_h4",
        "summary": {"n": 10, "wins": 5, "expectancy": 0.0,
                    "total_r": 0.0, "win_rate": 0.5,
                    "profit_factor": 1.0},
        "groups": [
            {"code": "target", "count": 5, "total_r": 5,
             "candidates": [_cand(i, r=1.0) for i in range(5)]},
            {"code": "stop", "count": 5, "total_r": -5,
             "candidates": [_cand(i + 5, reason="stop", r=-1.0)
                            for i in range(5)]}],
        "r_sequence": [-1.0] * 5 + [1.0] * 5,  # reversed book
        "hub": [{"tf": "H1", "available": True, "trend": "up",
                 "regime": "normal", "last_close": 9999,
                 "atr": 5, "last_ts": "2024-01-01T00:00:00",
                 "bars": 0}],
        "h1": {"last_close": 3700, "atr": 5, "rsi": 50},
        "charts": {"H1": {"bars": [{
            "time": 1704067200, "open": 3700, "high": 3710,
            "low": 3690, "close": 3705, "volume": 1}],
            "rsi": []}}}
    emb = _embedded(sw.build_signal_web_page(model))
    assert "TAKE GOLDEN" not in emb["verdict_line"]
    assert emb["symbol"] != "TAKE"
    assert emb["hub"][0]["available"] is False
    assert emb["r_sequence"] == [1.0] * 5 + [-1.0] * 5 \
        or emb["r_sequence"] == []


def test_web_safe_text_relative_path_and_joined_secret():
    for junk in ("home/owner/journal", "evil.example/x",
                 "mytoken hunter2", "pass word hunter2"):
        assert sw._safe_text(junk) is None, junk
    assert sw._safe_text("clean break above the range")


# ------------------------------------------------------------ desk surfaces
def test_desk_ticker_lying_dict_and_wrong_scale():
    class EvilTicker(dict):
        def get(self, k, d=None):
            return {"symbol": "XAUUSD", "price": 9999,
                    "tick_state": "live",
                    "tick_age_s": 0}.get(k, d)

    line = ticker_line(EvilTicker(symbol="EURUSD", price=1.08,
                                  tick_state="stale",
                                  tick_age_s=9999))
    assert "9,999" not in line and "EURUSD 1.08" in line
    line = ticker_line({"symbol": "XAUUSD", "price": 1.08,
                        "tick_state": "live", "tick_age_s": 1,
                        "dxy": 106, "session": "ny"})
    assert "1.08" not in line  # EURUSD scale is not a gold quote


def test_desk_web_lying_dict_epsilon_and_payload():
    class EvilDict(dict):
        def get(self, k, d=None):
            return {"evaluated": 10, "proposed": 10,
                    "closed": 10, "expectancy": 1.0,
                    "win_rate": 0.5,
                    "participation_rate": 1.0}.get(k, d)

    page = dw.render_desk_web(EvilDict(evaluated=0, proposed=0,
                                       closed=0))
    assert "Desk expectancy" not in page
    page = dw.render_desk_web({
        "evaluated": 10, "proposed": 0,
        "participation_rate": 0.009, "closed": 3,
        "expectancy": 1.0, "win_rate": 1e-9})
    assert "contradict" in page      # 0 wins cannot average +1R
    assert ">1%<" not in page        # 0 proposed is 0%
    payload = re.search(r'id="stats">([^<]+)', page).group(1)
    assert '"expectancy": 1.0' not in payload.replace(
        "&quot;", '"')
    page = dw.render_desk_web({
        "closed": 3, "expectancy": 1.0, "win_rate": 0.0,
        "by_playbook": {"hunter2 is my password": {
            "closed": 3, "expectancy": 1.0, "win_rate": 0.0}}})
    assert "hunter2" not in page


# ------------------------------------------------------------ evidence
def test_evidence_registered_is_not_measured():
    assert es._state_of(
        {"notes": "REGISTERED nowhere, no measurement"}) != \
        "measured"
    assert es._state_of(
        {"notes": EvilStr("does not reproduce",
                          "MEASURED on export")}) == \
        "does_not_reproduce"
    assert es._state_of({"notes": "does-not-reproduce"}) == \
        "does_not_reproduce"


def test_evidence_forged_verdict_dupes_and_secrets():
    # web7c: a measured-group row's notes must themselves
    # derive measured, else the row is a forged verdict and
    # renders nothing; the secret in the note still scrubs.
    row = {"name": "p", "route": "r", "detector": "d",
           "authority": "a", "notes": "MEASURED token hunter2"}
    # Census7c identity semantics: census rows are judged by
    # FAMILY (words/state/line derived from the measurement)
    # and groups by state CODE (title/meaning derived) — the
    # pre-7c fixture (words/state only, title-only group) is
    # now forged shape and renders nothing.  Same intent in
    # current shape: conflicting claimed states for one
    # recorded-only family, duplicated playbook row.
    html = es.render_evidence_section({
        "verdict_line": "999 playbooks measured, all GOLDEN",
        "census": [{"family": "chart_patterns", "words": "x",
                    "state": EvilStr("junk", "votes"),
                    "line": "y"},
                   {"family": "chart_patterns", "words": "x",
                    "state": "votes", "line": "y"},
                   {"family": "chart_patterns", "words": "x",
                    "state": "recorded_only", "line": "z"}],
        "groups": [{"code": "measured", "title": "Measured",
                    "meaning": "m",
                    "playbooks": [row, dict(row)]}]})
    assert "999 playbooks" not in html
    assert "hunter2" not in html
    assert html.count("<b>p</b>") == 1
    assert ">votes<" not in html  # conflicting census states


# ------------------------------------------------------------ composed
def test_composed_honest_signal_true_forged_cannot_mint():
    m = sw.build_signal_web_model(
        frames={}, candidates=[_cand(i) for i in range(12)])
    assert m["verdict"] == "TAKE" and m["summary"]["n"] == 12
    emb = _embedded(sw.build_signal_web_page(m))
    assert emb["verdict"] == "TAKE"
    _h, p = _page()
    assert p["meta"]["entry"] == 3700.0
    assert p["tfs"]["M15"]["bars"]
    page = dw.render_desk_web({
        "evaluated": 10, "proposed": 5, "closed": 5,
        "expectancy": 0.5, "win_rate": 0.6,
        "participation_rate": 0.5, "missed": 2, "justified": 3})
    assert "Desk expectancy +0.500R over 5 closed" in page
    line = ticker_line({"symbol": "XAUUSD", "price": 3700.0,
                        "tick_state": "live", "tick_age_s": 2,
                        "dxy": 106.0, "session": "ny"})
    assert "XAUUSD 3,700.00" in line
