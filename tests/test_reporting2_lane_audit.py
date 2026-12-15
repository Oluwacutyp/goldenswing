"""Reporting lane 2: reporting/status/coverage degenerate paths
never crash, fabricate, or render nan/inf as numbers."""
import math
from datetime import date, datetime, timezone

import pytest

from goldenswing.execution import coverage_report as C
from goldenswing.execution import reporting as R
from goldenswing.live import status as S

NAN = float("nan")
INF = float("inf")


def _t(r=1.0, pnl=10.0, d=1, pb="x"):
    return {"r_net": r, "pnl_money": pnl, "direction": d,
            "playbook": pb,
            "closed_ts": "2026-12-12T01:00:00+00:00",
            "reason": "tp"}


def test_stats_junk_rows_and_pf_undefined():
    assert R._stats(None) == {"trades": 0}
    s = R._stats([None, "x", {"r_net": True, "pnl_money": True},
                  {"r_net": "2.5", "pnl_money": "10"}])
    assert s["trades"] == 2 and s["r_unknown"] == 2
    # journal4b: all-unknown PnL total is undefined, not $0
    assert s["pnl_unknown"] == 2 and s["total_pnl"] is None
    assert s["pf"] is None  # no wins, no losses: undefined
    assert R._stats([_t(0.0, 0.0)])["pf"] is None
    assert R._stats([_t(1.0)])["pf"] == INF  # wins, no losses


def test_renderers_total_on_junk():
    text = R.render_report_markdown(
        {"per_playbook": {"x|evil\n# H": {
            "trades": 1, "win_rate": NAN, "total_r": INF,
            "avg_r": "x", "pf": NAN, "total_pnl": None}},
         "book": {"trades": 1, "win_rate": "x", "total_r": 1,
                  "avg_r": 1, "pf": 1, "total_pnl": 1},
         "open_count": "x"},
        [{"playbook": "y", "oos_trades": "x"}],
        [_t(1.0, d=1.9), None])
    assert "+nan" not in text.lower() and "nanr" not in text.lower()
    assert "+inf" not in text.lower()
    assert "x\\|evil # H" in text and "FLAT?" in text
    assert "n/a" in text  # unknown OOS return, never +0.0R
    assert R.render_report_markdown(None, None)
    recap = R.render_recap_markdown(
        [None, _t(1.0, d=True)], title="t\n# evil",
        window_label="w")
    assert "Trades: 1" in recap and "FLAT?" in recap
    assert "\n# evil" not in recap
    assert "(no closed trades" in R.render_recap_markdown(
        None, title="t", window_label="w")


def test_journal_paths_total():
    class J:
        pass

    assert R.iter_paper_trades(J()) == []
    assert R.open_positions(J()) == []
    assert R.trade_book_scan(J(), None) == ([], [], 0)
    assert R.recent_trades(J(), True) == []
    assert R.recent_trades(J(), 1.9) == []
    assert R._scan(J(), recent_n=-1)["recent"] == []
    assert R.recap_trades(
        J(), since="junk", until=datetime.now(timezone.utc)) == []
    assert R.recap_trades(
        J(), since=datetime(2026, 1, 2),
        until=datetime(2026, 1, 1)) == []


def test_measured_oos_bad_utf8(tmp_path):
    p = tmp_path / "m.json"
    p.write_bytes(b"\xff\xfe{")
    assert R.load_measured_oos(p) == []
    assert R.load_measured_oos(tmp_path) == []
    assert R.load_measured_oos(12345) == []


def test_day_junk_loud_and_period_exact():
    with pytest.raises(ValueError):
        R.monthly_target_progress(None, "2026-12-12", target=100)
    with pytest.raises(ValueError):
        R.build_daily_recap(None, None)
    with pytest.raises(ValueError):
        R.recap_for_period(None, "monthly")


def test_image_stats_losses_and_vitals_exact(monkeypatch):
    monkeypatch.setattr(
        R, "recap_trades",
        lambda j, since, until: [_t(NAN, 5.0), _t(0.0, 0.0),
                                 _t(-1.0, -5.0)])
    out = R.daily_recap_image_stats(
        None, date(2026, 12, 12),
        vitals={"ok": "false", "equity": 100.0,
                "halted": "false"},
        open_count=2.9)
    assert out["wins"] == 0 and out["losses"] == 1
    assert out["r_unknown"] == 1
    assert out["equity"] is None and out["halted"] is False
    assert out["open_positions"] is None
    out = R.daily_recap_image_stats(
        None, date(2026, 12, 12),
        vitals={"ok": True, "equity": 100.0, "halted": True},
        open_count=2)
    assert out["equity"] == 100.0 and out["halted"] is True
    assert out["open_positions"] == 2


def test_build_report_file_traversal(tmp_path):
    from goldenswing.execution.learning import TradeJournal
    j = TradeJournal(tmp_path / "j.jsonl")
    path = R.build_report_file(
        j, out_dir=tmp_path / "reports",
        measured_oos=[], name="../../evil.md")
    assert path.parent == tmp_path / "reports"
    assert path.name == "evil.md" and path.exists()
    assert not (tmp_path / "evil.md").exists()


def test_status_helpers_absent():
    for junk in (NAN, INF, True, "5", [1], None):
        assert S._v(junk) == "n/a"
        assert S._money(junk) == "n/a"
        assert S._r(junk) == "n/a"
    assert S._money(-2.5) == "-$2.50"
    assert S._r(1.25) == "+1.2R" or S._r(1.25) == "+1.3R"


def test_status_snapshot_and_renders_total():
    snap = S.build_snapshot(
        trade="junk", narrative={"narrative": "hello",
                                 "entry": "junk",
                                 "management": "junk"},
        feed=[1], nearest_zones="junk")
    assert snap["narrative_log"] == []
    text = S.format_trade_status({
        "trade": {"direction": True, "targets": [100.0],
                  "risk_pct": "x"},
        "margin": {"equity": NAN},
        "nearest_zones": ["junk", {"level": NAN}],
        "entry_zone": "junk", "opposing": "junk",
        "sandwich": {"present": "false"},
        "current": "junk", "management": "junk",
        "min_lot": {"decision": "skip"}})
    assert " nan" not in text.lower()
    assert "Trade: n/a" in text
    assert S.format_trade_status("junk")
    desk = S.format_trade_desk({
        "trade": {"direction": 1, "lots": NAN,
                  "entry_price": INF, "targets": "123"},
        "current": {"price": NAN, "pnl_r": INF},
        "management": {"tp1": NAN, "next_action": "hold"}})
    assert desk is not None
    assert "nan" not in desk.lower()
    assert "inf" not in desk.lower()
    assert "TP1" not in desk
    assert S.format_trade_desk(
        {"trade": {"direction": 1.9}}) is None
    assert S.format_trade_desk("junk") is None


def test_coverage_classify_total():
    assert C.classify_gap("junk", "junk")[0] == C.CLASS_UNWATCHED
    cls, _ = C.classify_gap(
        {"tf": "H1"},
        {"data_quality": {"missing": "H1: feed"},
         "per_tf": {"H1": {"readiness": "ready"}}})
    assert cls == C.CLASS_DELIBERATE_DATA
    cls, _ = C.classify_gap(
        {"tf": "H1"},
        {"data_quality": "junk", "per_tf": "junk",
         "activity": {"news_blackout": "false"}})
    assert cls == C.CLASS_UNWATCHED


def test_coverage_cycle_and_render_total():
    with pytest.raises(TypeError):
        C.cycle(state="junk", records=[])
    state = C.new_state()
    out = C.cycle(
        state=state,
        records=[None, "x",
                 {"type": "coverage_gap", "config_key": 123},
                 {"type": "coverage_gap", "config_key": "k1",
                  "configuration": "junk",
                  "first_seen_ts": "2030-01-01T00:00:00+00:00"}],
        now="2026-12-12T00:00:00+00:00",
        situation="junk", live="junk", damaged_lines=0)
    assert out is not None
    # journal4b: junk damage count fails closed, folds nothing
    assert C.cycle(state=C.new_state(), records=[],
                   damaged_lines="x") is None
    assert out["open_by_class"][C.CLASS_UNWATCHED] == 1
    assert out["open_gaps"][0]["age_hours"] is None
    lines = C.render_lines(state)
    assert any("age unmeasured" in line for line in lines)
    assert C.render_lines("junk")
    assert C.render_lines({"last_snapshot": {
        "coverage": "junk", "open_gaps": ["junk"],
        "open_by_class": "junk"}, "damaged_cycles": "x"})
    snap = C.evaluate_records([None, {"type": "coverage_gap",
                                      "ts": 123}])
    assert snap["open_gaps"] == []
    assert math.isfinite(snap["episodes_total"])
