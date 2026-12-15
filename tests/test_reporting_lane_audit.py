"""Reporting lane: degenerate inputs never poison aggregates,
render +nanR, crash the report, or leak past mirror scoping."""
import math
from datetime import date

from goldenswing.alerts.commands import fmt_pnl, fmt_progress, fmt_r
from goldenswing.alerts.telegram import mirror_worthy
from goldenswing.execution import reporting as R

NAN = float("nan")
INF = float("inf")


def _t(r=1.0, pnl=10.0, d=1, pb="x"):
    return {"r_net": r, "pnl_money": pnl, "direction": d, "playbook": pb,
                "closed_ts": "2026-12-12T01:00:00+00:00", "reason": "tp"}


def test_stats_exclude_unknown_r():
    s = R._stats([_t(1.0), _t(NAN), _t(INF), _t("x"), {"pnl_money": 1}])
    assert s["trades"] == 5 and s["r_unknown"] == 4
    assert s["total_r"] == 1.0 and s["win_rate"] == 100.0
    assert math.isfinite(s["avg_r"])


def test_recap_never_renders_nan():
    text = R.render_recap_markdown(
        [_t(NAN), _t(1.0), _t(-1.0, d=0)],
        title="x", window_label="y")
    assert "+nan" not in text.lower() and "+inf" not in text.lower()
    assert "R unknown" in text and "FLAT?" in text


def test_recent_trades_nonpositive_n():
    class J:
        path = None

        def iter_records(self):
            yield {"type": "open", "alert_id": "1", "playbook": "x",
                       "direction": 1, "entry": 1, "stop": 0, "ts": "2026-12-12"}
            yield {"type": "close", "alert_id": "1", "r_net": 1,
                       "pnl_money": 1, "ts": "2026-12-12T01:00:00+00:00",
                       "reason": "tp", "exit": 2}

    assert R.recent_trades(J(), 0) == []
    assert R.recent_trades(J(), -3) == []
    assert R.recent_trades(J(), "x") == []
    assert len(R.recent_trades(J(), 1)) == 1


def test_measured_oos_degenerate(tmp_path):
    p = tmp_path / "m.json"
    for payload in ('{"rows": {"a": 1}}', '{"rows": [1, 2]}',
                    '{"rows": [{"oos_pf": "x"}]}'):
        p.write_text(payload)
        rows = R.load_measured_oos(p)
        text = R.render_report_markdown(
            {"per_playbook": {}, "book": {"trades": 0},
             "open_count": 0}, rows)
        assert "Measured out-of-sample" in text


def test_monthly_target_degenerate(monkeypatch):
    monkeypatch.setattr(R, "recap_trades",
                        lambda j, since, until: [_t(1.0, 10.0)])
    for tgt in (NAN, INF, -5, 0, "x", None):
        prog = R.monthly_target_progress(
            None, date(2026, 12, 12), target=tgt)
        assert prog["month_pct"] is None
        # journal4b: junk target is unknown, not a finite 0
        assert prog["monthly_target"] is None


def test_daily_image_stats_vitals_finite(monkeypatch):
    monkeypatch.setattr(R, "recap_trades",
                        lambda j, since, until: [_t(1.0, 10.0)])
    out = R.daily_recap_image_stats(
        None, date(2026, 12, 12),
        vitals={"ok": True, "equity": NAN, "balance": INF,
                    "drawdown_pct": NAN, "limit_pct": NAN},
        open_count=-3)
    assert out["equity"] is None and out["balance"] is None
    assert out["drawdown_pct"] is None
    assert out["drawdown_limit"] == 0.15
    # journal4b: negative count is unknown, not fabricated 0
    assert out["open_positions"] is None


def test_mirror_prefix_boundary():
    assert mirror_worthy("MT5 FILL ticket 1") is True
    assert mirror_worthy("MT5 FILL") is True
    assert mirror_worthy("MT5 FILLX evil") is False
    assert mirror_worthy("📅 daily recap", has_chart=True) is False
    assert mirror_worthy("✅ TAKE — ob LONG") is True
    assert mirror_worthy("✅ TAKEOVER") is False


def test_fmt_degenerate():
    assert "unknown" in fmt_r(NAN) and "unknown" in fmt_r("x")
    assert "unknown" in fmt_pnl(NAN) and "unknown" in fmt_pnl(INF)
    assert fmt_progress(NAN).endswith("0%")
    assert fmt_progress(INF).endswith("0%")


def test_report_bundle_unknown_r_counted(tmp_path):
    from goldenswing.execution.learning import TradeJournal
    j = TradeJournal(tmp_path / "j.jsonl")
    j.append({"type": "open", "alert_id": "1", "playbook": "x",
                  "direction": 1, "entry": 1, "stop": 0,
                  "ts": "2026-12-12T00:00:00+00:00"})
    j.append({"type": "close", "alert_id": "1", "r_net": NAN,
                  "pnl_money": NAN, "ts": "2026-12-12T01:00:00+00:00",
                  "reason": "tp", "exit": 2})
    bundle = R.report_bundle(j, "2026-12-12")
    # journal4b: all-unknown R total is undefined, not 0.0
    assert bundle["book"]["total_r"] is None
    text = R.render_report_markdown(bundle, [], bundle["recent"])
    assert "+nan" not in text.lower()
