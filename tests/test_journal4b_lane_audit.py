"""Journal round4 slice B: reporting/recap/stats/rendering
degenerate inputs fail closed — no fabricated 0R/PF/winrate,
no overflow crash or 300-digit lie, no markdown injection,
no duplicate double-count, empty never reads as success."""
import math
from datetime import date
from types import SimpleNamespace

import evaluation_report as E
import range_promotion_report as P

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts.study_page import build_bento_model
from goldenswing.execution import coverage_report as C
from goldenswing.execution import reporting as R
from goldenswing.modes import report as M

NAN = float("nan")
INF = float("inf")
HUGE = 10 ** 400


def _t(r=1.0, pnl=10.0, d=1, pb="x"):
    return {"r_net": r, "pnl_money": pnl, "direction": d,
            "playbook": pb, "closed_ts": "2026-12-12T01:00:00+00:00",
            "reason": "tp"}


class _J:
    path = "x"

    def __init__(self, rows):
        self.rows = rows

    def iter_records(self):
        yield from self.rows


def _journal(r=1.0, pnl=10.0):
    return _J([
        {"type": "open", "alert_id": "1", "playbook": "x",
         "direction": 1, "entry": 2, "stop": 1,
         "ts": "2026-12-12T01:00:00+00:00"},
        {"type": "close", "alert_id": "1", "r_net": r,
         "pnl_money": pnl, "ts": "2026-12-12T02:00:00+00:00",
         "reason": "tp", "exit": 3}])


# ---------------------------------------------------------- core stats

def test_finite_huge_int_and_pf_division_overflow():
    assert R._finite(HUGE) is None
    assert R._finite(True) is None and R._finite("1") is None
    s = R._stats([_t(1e308, 1.0), _t(-1e-308, -1.0)])
    assert s["pf"] is None  # division overflow is not infinity
    assert R._pf_fmt(-1.0) == "n/a"
    assert R._pf_fmt(1e308) == "n/a"
    assert R._pf_fmt(INF) == "∞"  # wins, no losses: legit


def test_all_unknown_totals_are_none_not_zero():
    s = R._stats([_t(None, None), _t(NAN, "x")])
    assert s["total_r"] is None and s["total_pnl"] is None
    assert s["win_rate"] is None and s["avg_r"] is None
    assert s["pf"] is None
    agg = R._Agg()
    agg.add(_t(None, None))
    assert agg.stats()["total_r"] is None
    assert agg.stats()["total_pnl"] is None
    # A known breakeven IS a real zero.
    z = R._stats([_t(0.0, 0.0)])
    assert z["total_r"] == 0.0 and z["total_pnl"] == 0.0


def test_recap_overflow_and_unknown_never_crash_or_fabricate():
    text = R.render_recap_markdown(
        [_t(1e308, 1e308), _t(1e308, 1e308)],
        title="t", window_label="w")
    assert "n/a" in text and "inf" not in text.lower()
    assert len(text) < 4000
    text = R.render_recap_markdown(
        [_t(None, None)], title="t", window_label="w")
    assert "+0.00R" not in text and "PnL: +0.00" not in text
    assert "n/a" in text


def test_report_render_rejects_wrong_side_and_absurd_stats():
    text = R.render_report_markdown(
        {"per_playbook": {"x": {"trades": -5, "win_rate": 9999,
                                "total_r": 1e308, "avg_r": -1,
                                "pf": -2, "total_pnl": 1}},
         "book": {"trades": -1, "r_unknown": -3, "pnl_unknown": HUGE},
         "open_count": -7},
        [{"playbook": "y", "oos_trades": -2, "oos_pf": -1,
          "oos_return_pct": 1e308}])
    assert "-5" not in text and "9999" not in text
    assert "Open positions: unknown" in text
    assert len(text) < 4000 and "inf" not in text.lower()


def test_md_injection_and_length_capped():
    out = R._md("[x](http://e) `c` \u2028# H \x1b[31m *b* <i>"
                + "A" * 5000)
    assert "\u2028" not in out and "\x1b" not in out
    assert "[x](" not in out and "`" not in out
    assert "<i>" not in out and len(out) <= 220
    assert R._side(1.0) == "FLAT?" and R._side(True) == "FLAT?"
    assert R._side(1) == "LONG" and R._side(-1) == "SHORT"


def test_parse_ts_date_only_is_unknown():
    assert R._parse_ts("2026-12-12") is None
    assert R._parse_ts(HUGE) is None
    assert R._parse_ts("2026-12-12T01:00:00+00:00") is not None


def test_index_junk_falls_back_not_empty_success():
    class BadIndex:
        path = "x"
        index_ready = True

        def refresh_index(self):
            pass

        def iter_records(self):
            yield from _journal().rows

    j = BadIndex()  # index methods missing entirely
    assert len(R.iter_paper_trades(j)) == 1
    assert R.open_positions(j) == []
    closed, _opens, bad = R.trade_book_scan(j, "2026-12-12")
    assert len(closed) == 1 and bad == 0


def test_monthly_and_image_unknown_pnl_not_zero():
    prog = R.monthly_target_progress(
        _journal(None, None), date(2026, 12, 12), target=100)
    assert prog["month_pnl"] is None and prog["month_pct"] is None
    # Empty month is a real zero.
    prog = R.monthly_target_progress(
        _J([]), date(2026, 12, 12), target=100)
    assert prog["month_pnl"] == 0.0 and prog["month_pct"] == 0.0
    # Junk / non-positive target never fabricates a 0 target line.
    for bad in (NAN, INF, -5, 0, "x", True, HUGE):
        prog = R.monthly_target_progress(
            _journal(), date(2026, 12, 12), target=bad)
        assert prog["month_pct"] is None
    text = R.build_daily_recap(
        _journal(1.0, 1e308), date(2026, 12, 12),
        monthly_target=1e-308)
    assert "inf" not in text.lower() and len(text) < 4000


def test_daily_image_stats_unknown_and_vitals_sanitized():
    stats = R.daily_recap_image_stats(
        _journal(None, None), date(2026, 12, 12),
        vitals={"ok": True, "equity": 100.0, "balance": NAN,
                "currency": "USD\n# evil", "drawdown_pct": 5.0,
                "limit_pct": 99.0, "halted": True,
                "halt_reason": "x\n# evil"},
        open_count=10 ** 30)
    assert stats["pnl"] is None and stats["r_net"] is None
    assert stats["open_positions"] is None
    assert stats["drawdown_pct"] is None
    assert stats["drawdown_limit"] == 0.15
    assert "\n" not in stats["currency"]
    assert "\n" not in stats["halt_reason"]
    empty = R.daily_recap_image_stats(_J([]), date(2026, 12, 12))
    assert empty["pnl"] == 0.0 and empty["win_rate"] is None


def test_summary_duplicate_records_count_once():
    close = {"type": "close", "alert_id": "1",
             "ts": "2026-12-12T15:00:00+00:00",
             "pnl_money": 10.0, "r_net": 1.0}
    open_ = {"type": "open", "alert_id": "1",
             "ts": "2026-12-12T14:00:00+00:00"}
    text = build_daily_summary(
        day="2026-12-12", records=[open_, dict(open_), close,
                                   dict(close)])
    assert "Net: +10.00" in text and "Trades closed: 1" in text
    assert "Opened: 1" in text
    # Distinct ids with identical money both count.
    other = dict(close, alert_id="2")
    text = build_daily_summary(day="2026-12-12",
                               records=[close, other])
    assert "Trades closed: 2" in text


# ---------------------------------------------------------- modes report

def test_modes_book_row_unknown_not_zero():
    row = M._book_row("x|evil\n# H",
                      {"trades": -3, "win_rate": NAN, "pf": None,
                       "return_pct": 1e308, "max_dd_pct": -5,
                       "sharpe": "x", "avg_r": True,
                       "avg_hold": -1})
    assert "n/a" in row and "0.00" not in row
    assert "\n" not in row and "x|evil" not in row
    assert len(row) < 500
    assert M._num({"a": HUGE}, "a") is None
    good = M._book_row("ok", {"trades": 10, "win_rate": 50.0,
                              "pf": 1.5, "return_pct": 2.0,
                              "max_dd_pct": 3.0, "sharpe": 1.0,
                              "avg_r": 0.1, "avg_hold": 5})
    assert "| ok | 10 | 50.0 | 1.50 |" in good


def test_modes_sections_total_on_junk():
    mode = SimpleNamespace(name="m\n# evil", interval="H1",
                           killzone_only="yes", allowed_kinds={1, "a"},
                           min_displacement=NAN, exit_style="x",
                           horizon=-1, cost_per_oz=INF)
    run = SimpleNamespace(
        mode=mode, bars=-5, start="s\n# e", end="e", years=NAN,
        peers_available={"DXY\n# e": "yes"}, n_scanned=-1,
        n_filtered=2, n_simulated=5, book={}, book_zero_cost=None,
        shadow=None, shadow60={"n": -2, "avg_r": INF},
        cost_r_mean=NAN, cost_r_median="x", cost_r_p90=1e308,
        exit_mix={"tp\n# e": 9999.0, "sl": NAN})
    text = "\n".join(M._mode_section(run))
    assert "\n# evil" not in text and "nan" not in text.lower()
    assert "inf" not in text.lower() and len(text) < 4000
    cell = SimpleNamespace(n=-1, win_rate=9999.0, avg_r=NAN)
    routing = SimpleNamespace(
        n_signals_off=-1, n_signals_on="x", start="s", end="e",
        table=SimpleNamespace(min_n="x", cap=NAN, muted="junk"),
        cells={(ph, pb): cell for ph in M.PHASE_GROUPS
               for pb in M.PLAYBOOKS},
        off_book60={}, on_book60={}, off_book50={}, on_book50={},
        off_shadow60=None, on_shadow60={})
    text = "\n".join(M._routing_section(routing))
    assert "9999" not in text and "nan" not in text.lower()


# ---------------------------------------------------------- eval scripts

def test_eval_scripts_bounds_and_junk_snapshot():
    for mod in (E, P):
        assert mod._finite(HUGE) is None
        assert mod._pct(100.0) == "—" and mod._pct(-0.5) == "—"
        # E prints one decimal, P none — both honest.
        assert mod._pct(0.5) in ("50%", "50.0%")
        assert mod._r(1e308) == "—" and mod._r(1.5) == "+1.50R"
        text = mod.render({}, journal="j\n# evil", records=-1,
                          malformed="x")
        assert "unknown" in text.lower()
        assert "\n# evil" not in text
        snap = {"window_start": "w\n# evil", "routes": {}}
        text = mod.render(snap, journal="j", records=3, malformed=0)
        assert "\n# evil" not in text and "unknown" in text.lower()


# ---------------------------------------------------------- coverage

def test_coverage_render_inconsistent_counts_unknown():
    lines = C.render_lines({"last_snapshot": {
        "coverage": {"covered": 99, "configurations": 2,
                     "uncovered": -97},
        "open_by_class": {"unwatched": 5},
        "open_gaps": [{"label": "x\n# evil",
                       "classification": "unwatched",
                       "age_hours": 1e308,
                       "classification_basis": "b\n# forged",
                       "config_key": "k"}],
        "gap_responses": {"k": {"status": "proposed",
                                "detector": {
                                    "detector_key": "d\n# evil"}}},
        "closed_total": 99, "episodes_total": 1}})
    text = "\n".join(lines)
    assert "99 of 2" not in text and "-97" not in text
    assert "# evil" not in text and "# forged" not in text
    assert "unknown" in text.lower() and len(text) < 3000


def test_coverage_response_rate_bounds():
    line = C._response_line({
        "status": "evaluated", "detector": {"detector_key": "d"},
        "evaluation": {"evaluated": 2, "hits": 99, "hit_rate": 50.0,
                       "mean_favourable_atr": 1e308,
                       "mean_adverse_atr": NAN}})
    assert "99/2" not in line and "50.00" not in line
    assert "n/a" in line and len(line) < 500


def test_coverage_cycle_damaged_junk_and_episode_junk():
    state = C.new_state()
    state["episodes"] = {"k": "junk", "z": None}
    out = C.cycle(state=state, records=[
        {"type": "coverage_gap", "config_key": "k",
         "configuration": {}}], damaged_lines="x")
    assert out is None  # junk damage count: fail closed, no fold
    state = C.new_state()
    state["episodes"] = {"k": "junk"}
    out = C.cycle(state=state, records=[
        {"type": "coverage_gap", "config_key": "k",
         "configuration": {}}])
    assert out is not None
    assert state["episodes"]["k"]["status"] == "open"


# ---------------------------------------------------------- bento recap

def test_bento_none_pnl_with_trades_unavailable():
    model = build_bento_model(
        {"day": "2026-12-12\n# evil", "pnl": None, "r_net": None,
         "trades": 3, "wins": 0, "losses": 3, "win_rate": 100.0,
         "currency": "USD\n# evil", "halted": True,
         "halt_reason": "x\n# evil", "drawdown_pct": 5.0,
         "monthly_target": 100.0, "month_pnl": None,
         "month_pct": None, "month_label": "Dec\n# evil"},
        kind="recap")
    assert model["pnl"] is None and model["pnl_text"] == "—"
    assert model["win_rate_text"] is None  # 0W/3L cannot be 100%
    assert "\n" not in model["day"]
    assert "\n" not in model["pnl_sub"]
    assert "\n" not in (model["halt_badge"] or "")
    assert model["drawdown"] is None
    assert model["target"]["unavailable"] is True
    empty = build_bento_model({"pnl": None, "trades": 0},
                              kind="recap")
    assert empty["pnl"] == 0.0  # no closes: real zero
    assert math.isfinite(empty["pnl"])
