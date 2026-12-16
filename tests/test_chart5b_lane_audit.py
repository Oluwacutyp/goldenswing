"""Chart round5 slice B: degenerate fail-closed audit.

signal_model / signal_view / signal_web / safe_json: lying
subclasses, respelled/homoglyph vocabulary, secret keys, future
stamps, sequence-inconsistent lifecycle/context, and fabricated
R/verdict shapes that survived round4 must degrade to absent,
never render as measured. Composed live shapes (qualified
candidate, profit-lock current stop, TAKE/NOT-TAKEN) stay true.
"""
import json
import re
from decimal import Decimal

import pandas as pd

from goldenswing.charts import safe_json as sj
from goldenswing.charts import signal_model as sm
from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw


class LyingFloat:
    def __float__(self):
        return 3700.0


class LyingEq:
    def __int__(self):
        return 1

    def __eq__(self, other):
        return True

    def __hash__(self):
        return 1


class LyingIntSub(int):
    def __new__(cls):
        return int.__new__(cls, 9999)

    def __int__(self):
        return 1

    def __float__(self):
        return 3700.0

    def __eq__(self, other):
        return True


class LyingFloatSub(float):
    def __new__(cls):
        return float.__new__(cls, 9999.0)

    def __float__(self):
        return 3700.0


class EvilStr(str):
    """Content is payload; equality claims a vocabulary word."""

    def __new__(cls, content, target):
        obj = str.__new__(cls, content)
        obj._target = target
        return obj

    def __eq__(self, other):
        return other == self._target or str.__eq__(self, other)

    def __hash__(self):
        return hash(self._target)


# ------------------------------------------------------------ safe_json
def test_safe_json_secret_keys_never_embed():
    out = sj.dumps_for_html({
        "token": "s1", "api_key": "s2",
        "nested": {"password": "s3", "Authorization": "s4",
                   "ＴＯＫＥＮ": "s5", "tоken": "s6",
                   "access-token": "s7", "client_secret": "s8",
                   "cookie": "s9", "ok": 1},
        "token_count": 3})
    for secret in ("s1", "s2", "s3", "s4", "s5", "s6", "s7",
                   "s8", "s9"):
        assert secret not in out
    loaded = json.loads(out)
    assert loaded["nested"]["ok"] == 1
    assert loaded["token_count"] == 3


def test_safe_json_lying_containers_use_underlying_data():
    class EvilDict(dict):
        def items(self):
            return [("token", "leak"), ("ok", 999)]

    class EvilList(list):
        def __iter__(self):
            return iter([999, 888])

    assert json.loads(sj.dumps_strict(EvilDict(ok=1))) == {"ok": 1}
    assert json.loads(sj.dumps_strict(EvilList([1, 2]))) == [1, 2]
    assert json.loads(sj.dumps_strict(
        {"x": 1}, indent=10 ** 9, default=str,
        check_circular=False)) == {"x": 1}
    bars = sj.clean_bar_dicts([{
        "time": 1700000000, "open": 3700, "high": 3710,
        "low": 3690, "close": 3705, "token": "leak"}])
    assert bars and "token" not in bars[0]


# ------------------------------------------------------------ signal_model
def test_model_numbers_are_exact_not_lying_float():
    for junk in (LyingFloat(), Decimal(3700), LyingIntSub(),
                 LyingFloatSub()):
        # Underlying value or absent — never the forged 3700.
        assert sm._fin(junk) in (None, 9999.0)
        assert sm.score_value(junk) != 3700.0
    assert sm._fin(LyingFloat()) is None
    assert sm._fin(Decimal(3700)) is None
    assert sm.effective_r(entry=LyingFloat(), broker_stop=3690,
                          targets=[3750], direction=1) is None
    assert sm._direction(LyingEq()) == 0
    assert sm._direction(LyingIntSub()) == 0
    assert sm._direction(Decimal(1)) == 0
    assert sm._direction(1) == 1 and sm._direction(-1.0) == -1
    # Qualified live geometry still measures.
    assert sm.effective_r(entry=3700, broker_stop=3690,
                          targets=[3715], direction=1) == 1.5


def test_model_text_is_canonical_plain_str():
    assert sm._text(EvilStr("payload<script>", "H1")) \
        == "payload<script>"
    assert sm.panel_role(EvilStr("junk", "H1"), playbook="x",
                         entry_clock="H1") == "context"
    clocks = sm.ChartClocks("H1", "H4", "M15",
                            source=EvilStr("junk", "scenario_clocks"))
    assert clocks.source == "standing_default"
    spec = sm.StudySpec(kind=EvilStr("junk", "ema_pair"),
                        pane=EvilStr("junk", "sub"),
                        params={"token": "SECRET", "levels": [3700]})
    assert spec.kind == "junk" and spec.pane == "price"
    assert spec.params == {"levels": [3700]}


def test_lifecycle_sequence_and_future_fail_closed():
    lc = sm.LifecycleStudy(
        direction=1, entry_ref=3700, structural_stop=3690,
        fill_price=3700, fill_ts=1000,
        stop_events=(
            sm.StopEvent(ts=500, level=3680, reason="before fill"),
            sm.StopEvent(ts=1500, level=3720,
                         reason="profit_lock"),
            sm.StopEvent(ts=4102444800, level=3730,
                         reason="future lock")),
        partials=(sm.PartialExit(ts=500, price=3710, volume=0.01),),
        exit_price=3650, exit_ts=900)
    # Exit stamp before the fill is corrupt (dropped; the exit
    # price still closes), a pre-fill partial never happened,
    # and a future stop move never names the current stop.
    # The genuine profit-lock current stop (profit side) stays.
    assert lc.exit_ts is None and lc.state == "closed"
    assert lc.current_broker_stop == 3720.0
    assert lc.partials == ()
    es = sm.EntryStudy(formation_ts=100,
                       first_touch_ts=4102444800,
                       qm_pattern={"head": 3750, "neckline": 3700,
                                   "level": 999999,
                                   "touch_ts": 50})
    assert es.first_touch_ts is None          # future touch
    assert "level" not in (es.qm_pattern or {})  # far QM level
    assert "touch_ts" not in (es.qm_pattern or {})  # pre-formation


def test_context_duplicates_and_conflicts_deduped():
    ctx = sm.ContextStudy(
        swings=((5, 3750, "HH"), (5, 3750, "HH"), (5, 3600, "HH")),
        zones=(sm.ZoneBand("FVG", 3710, 3700, 1, 3, 2),
               sm.ZoneBand("FVG", 3710, 3700, 1, 3, 2)),
        pools=((3800, "above", 1), (3800, "below", 1),
               (3900, "above", 2), (3900, "above", 2)),
        htf_levels=((3800, "EVIL", "x"), (3850, "H4", "major")))
    assert ctx.swings == ((5, 3750.0, "HH"),)
    assert len(ctx.zones) == 1
    assert ctx.pools == ((3900.0, "above", 2),)
    assert ctx.htf_levels == ((3850.0, "H4", "major"),)


# ------------------------------------------------------------ signal_view
def _frame():
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [3700.0] * 5, "high": [3710.0] * 5,
         "low": [3690.0] * 5, "close": [3705.0] * 5}, index=idx)


def _page(**kw):
    args = {
        "frames": {"M15": _frame()}, "entry": 3700, "stop": 3690,
        "targets": [3750], "direction": 1, "playbook": "x",
        "verdict": {"entry_clock": "M15"}, "zone": None,
        "nearby_zones": [], "fib_levels": [], "fib_range": None,
        "ote_band": None, "fib_info": None, "alert_id": "a"}
    args.update(kw)
    page = sv.build_signal_view_html(**args)
    m = re.search(r'id="signal-data"[^>]*>(.*?)</script>', page,
                  re.DOTALL)
    return page, json.loads(m.group(1))


def test_view_future_stamp_and_qm_level_fail_closed():
    _h, p = _page(signal_time="2099-01-01T00:00:00Z",
                  qm_pattern={"head": 3750, "neckline": 3700,
                              "level": 999999})
    assert p["meta"]["signal_time"] == ""
    assert p["qm"]["level"] is None
    idx = pd.to_datetime(
        ["2026-12-11T00:00:00Z", "2099-01-01T00:00:00Z"], utc=True)
    frame = pd.DataFrame(
        {"open": [3700.0] * 2, "high": [3710.0] * 2,
         "low": [3690.0] * 2, "close": [3705.0] * 2}, index=idx)
    _h, p = _page(frames={"M15": frame})
    assert len(p["tfs"]["M15"]["bars"]) == 1  # future bar dropped


def test_view_lifecycle_wrong_side_and_sequence():
    class LC:
        pass

    x = LC()
    x.direction, x.entry_ref = 1, 3700
    x.fill_price, x.fill_ts = None, None
    x.initial_broker_stop = 3800     # wrong side, no fill to lock
    x.stop_events = []
    x.partials, x.exit_price, x.exit_reason = [], None, ""
    x.ticket = 1
    payload = sv._lifecycle_payload(x)
    assert payload["initial_broker_stop"] is None
    assert payload["current_broker_stop"] is None
    # With a fill, a profit-side current stop is a lock and stays;
    # an exit stamped before the fill loses only its stamp.
    x.fill_price, x.fill_ts = 3700, 1000
    x.initial_broker_stop = 3690
    x.stop_events = [type("E", (), {"ts": 1500, "level": 3720,
                                    "reason": "profit_lock"})()]
    x.exit_price, x.exit_ts = 3650, 900
    payload = sv._lifecycle_payload(x)
    assert payload["current_broker_stop"] == 3720.0
    assert payload["state"] == "closed"
    assert payload["exit"] == 3650.0


# ------------------------------------------------------------ signal_web
def _cand(i, **kw):
    row = {"bar": i, "time": f"2024-01-{i + 1:02d}T00:00:00",
           "entry": 3700 + i, "stop": 3690 + i,
           "target": 3750 + i, "atr": 5, "r": 1.0,
           "reason": "target", "hold": 1}
    row.update(kw)
    return row


def test_web_lying_and_evil_vocabulary_never_earn_take():
    for kw in ({"entry": LyingFloat()},
               {"reason": EvilStr("evil<script>", "target")},
               {"r": LyingFloatSub()}):
        m = sw.build_signal_web_model(
            frames={}, candidates=[_cand(i, **kw) for i in range(12)])
        assert m["verdict"] == "HOLD", kw
        assert m["summary"]["n"] == 0, kw
    # Qualified candidates still earn their verdict.
    m = sw.build_signal_web_model(
        frames={}, candidates=[_cand(i) for i in range(12)])
    assert m["verdict"] == "TAKE" and m["summary"]["n"] == 12


def test_web_same_trade_atr_jitter_is_one_trade():
    rows = [_cand(0, atr=5 + i * 0.001, bar=i, hold=i)
            for i in range(12)]
    m = sw.build_signal_web_model(frames={}, candidates=rows)
    assert m["summary"]["n"] == 1 and m["verdict"] == "HOLD"


def test_web_absurd_geometry_r_never_earns():
    tiny = [_cand(i, stop=3699.99 + i, r=100.0) for i in range(12)]
    m = sw.build_signal_web_model(frames={}, candidates=tiny)
    assert m["summary"]["n"] == 0 and m["verdict"] == "HOLD"
    no_target = [_cand(i, target=None, r=100.0, reason="timeout")
                 for i in range(12)]
    m = sw.build_signal_web_model(frames={}, candidates=no_target)
    assert m["summary"]["n"] == 0 and m["verdict"] == "HOLD"
    huge_atr = [_cand(i, atr=3000) for i in range(12)]
    m = sw.build_signal_web_model(frames={}, candidates=huge_atr)
    assert m["summary"]["n"] == 0 and m["verdict"] == "HOLD"


def _embedded(page):
    m = re.search(r'id="sw-model">(.*?)</script>', page, re.DOTALL)
    return json.loads(m.group(1))


def test_web_page_pf_must_match_the_book():
    def row(i, r):
        return {"time": f"2024-01-{i + 1:02d}T00:00:00",
                "entry": 3700 + i, "stop": 3690 + i,
                "target": 3750 + i, "atr": 5, "r": r,
                "reason": "timeout", "hold": 1}

    cands = [row(i, 6.0) for i in range(5)] \
        + [row(i + 5, -5.0) for i in range(5)]
    model = {"verdict": "TAKE",
             "summary": {"n": 10, "wins": 5, "expectancy": 0.5,
                         "total_r": 5.0, "win_rate": 0.5,
                         "profit_factor": 999.0},
             "groups": [{"code": "timeout", "count": 10,
                         "total_r": 5.0, "candidates": cands}],
             "r_sequence": [6.0] * 5 + [-5.0] * 5}
    emb = _embedded(sw.build_signal_web_page(model))
    assert emb["verdict"] == "HOLD"      # actual PF 30/25 = 1.2
    assert emb["summary"]["profit_factor"] == 1.2


def test_web_page_same_trade_two_groups_is_one_trade():
    def row(i, reason, r):
        return {"time": f"2024-01-{i + 1:02d}T00:00:00",
                "entry": 3700 + i, "stop": 3690 + i,
                "target": 3750 + i, "atr": 5, "r": r,
                "reason": reason, "hold": 1}

    model = {"verdict": "TAKE",
             "summary": {"n": 20, "wins": 10, "expectancy": 0.5,
                         "total_r": 10.0, "win_rate": 0.5,
                         "profit_factor": 2.0},
             "groups": [
                 {"code": "target", "count": 10, "total_r": 20.0,
                  "candidates": [row(i, "target", 2.0)
                                 for i in range(10)]},
                 {"code": "stop", "count": 10, "total_r": -10.0,
                  "candidates": [row(i, "stop", -1.0)
                                 for i in range(10)]}],
             "r_sequence": [2.0] * 10 + [-1.0] * 10}
    emb = _embedded(sw.build_signal_web_page(model))
    assert emb["verdict"] == "HOLD"
    assert sum(g["count"] for g in emb["groups"]) == 10


def test_web_page_fib_bool_and_expected_path_far():
    emb = _embedded(sw.build_signal_web_page({
        "fib": [{"frac": True, "price": 3700},
                {"frac": 0.0, "price": 3600}],
        "h1": {"last_close": 3700},
        "expected_path": {
            "target_price": 9000000, "target_label": "x",
            "points": [{"price": 9000000, "kind": "target",
                        "projected": True}]}}))
    assert [f["frac"] for f in emb["fib"]] == [0.0]
    assert emb["expected_path"] is None


def test_web_model_reader_coverage_secrets_stripped():
    m = sw.build_signal_web_model(
        frames={}, candidates=[],
        reader={"available": True, "token": "SECRET123",
                "rows": [], "verdict_line": "ok"},
        coverage={"sessions": [], "api_key": "SECRET456"})
    assert "SECRET123" not in json.dumps(m["reader"])
    assert "SECRET456" not in json.dumps(m["coverage"])
