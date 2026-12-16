"""Journal5 slice B: degenerate fail-closed audit round 5.

Reporting / coverage / modes-report shapes not covered by prior
rounds: exact re-emits reconciling across every read path,
respelled duplicates, zero-vs-missing collapse, aliasing into
caches/state, forged-but-internally-inconsistent summaries,
empty evidence dressed as clean, and markup/formula labels.
"""
from types import SimpleNamespace as NS

from goldenswing.execution import coverage_report as C
from goldenswing.execution import reporting as R
from goldenswing.modes import report as M


class _J:
    def __init__(self, rows):
        self.rows = rows
        self.path = "x"

    def iter_records(self):
        yield from self.rows


def _pair():
    return [
        {"type": "open", "alert_id": "a1", "ticket": 1,
         "playbook": "pb", "direction": 1, "entry": 100.0,
         "ts": "2026-12-11T10:00:00+00:00"},
        {"type": "close", "alert_id": "a1", "ticket": 1,
         "exit": 110.0, "r_net": 2.0, "pnl_money": 20.0,
         "reason": "tp", "ts": "2026-12-12T10:00:00+00:00"},
    ]


def _t(**kw):
    base = {"alert_id": "a", "ticket": 1,
            "closed_ts": "2026-12-12T10:00:00Z",
            "opened_ts": "2026-12-11T10:00:00Z",
            "playbook": "pb", "direction": 1, "entry": 100,
            "exit": 110, "r_net": 2, "pnl_money": 20,
            "reason": "tp"}
    base.update(kw)
    return base


# ---------------------------------------------------------- reporting

def test_exact_reemit_reconciles_every_read_path():
    rows = _pair() + [dict(r) for r in _pair()]
    assert len(R.iter_paper_trades(_J(rows))) == 1
    book = R.paper_book_stats(_J(rows))["book"]
    assert book["trades"] == 1 and book["total_r"] == 2.0
    assert book["total_pnl"] == 20.0
    bundle = R.report_bundle(_J(rows), "2026-12-12")
    assert len(bundle["todays"]) == 1
    assert len(bundle["recent"]) == 1
    assert bundle["book"]["trades"] == 1
    # A fresh open after the close at a NEW stamp is a new trade.
    fresh = _pair() + [dict(_pair()[0],
                            ts="2026-12-12T11:00:00+00:00"),
                       dict(_pair()[1],
                            ts="2026-12-12T12:00:00+00:00")]
    assert R.paper_book_stats(_J(fresh))["book"]["trades"] == 2


def test_respelled_duplicate_grades_once_zero_vs_missing_distinct():
    respelled = _t(ticket="1",
                   closed_ts="2026-12-12T12:00:00+02:00",
                   opened_ts="2026-12-11T05:00:00-05:00",
                   entry=100.0, exit=110.0, r_net=2.0,
                   pnl_money=20.0)
    assert R._stats([_t(), respelled])["trades"] == 1
    zero = _t(r_net=0, pnl_money=0)
    missing = _t()
    del missing["r_net"], missing["pnl_money"]
    s = R._stats([zero, missing])
    assert s["trades"] == 2 and s["r_unknown"] == 1
    assert s["pnl_unknown"] == 1


def test_aliased_and_lying_rows_grade_once_consistently():
    noid = {"playbook": "pb", "r_net": 1.0, "pnl_money": 5.0}
    assert R._stats([noid, noid])["trades"] == 1

    class Lying(dict):
        def __init__(self):
            super().__init__(alert_id="a", r_net=1.0,
                             pnl_money=10.0)
            self.n = 0

        def get(self, key, default=None):
            if key == "r_net":
                self.n += 1
                return 1.0 if self.n % 2 else -100.0
            return super().get(key, default)

    s = R._stats([Lying()])
    assert s["total_r"] == 1.0 and s["win_rate"] == 100.0


def test_chronological_sort_across_timezone_spellings():
    early = _t(alert_id="early",
               closed_ts="2026-12-12T01:00:00+02:00")  # 23:00Z prev
    late = _t(alert_id="late", closed_ts="2026-12-12T00:30:00Z")
    rows = [dict(_pair()[0], alert_id="early"),
            {"type": "close", "alert_id": "early", "ticket": 1,
             "exit": 110.0, "r_net": 1.0, "pnl_money": 1.0,
             "ts": early["closed_ts"]},
            dict(_pair()[0], alert_id="late"),
            {"type": "close", "alert_id": "late", "ticket": 1,
             "exit": 110.0, "r_net": 1.0, "pnl_money": 1.0,
             "ts": late["closed_ts"]}]
    got = [t["alert_id"] for t in R.iter_paper_trades(_J(rows))]
    assert got == ["early", "late"]
    assert R.recent_trades(_J(rows), 1)[0]["alert_id"] == "late"


def test_index_rows_are_copies_not_cache_aliases():
    cached = [_t()]

    class Idx:
        path = "x"
        index_ready = True

        def refresh_index(self):
            pass

        def index_closed_truncated(self):
            return False

        def index_closed_trades(self):
            return cached

        def index_open_positions(self):
            return cached

    out = R.iter_paper_trades(Idx())
    out[0]["r_net"] = 999
    R.open_positions(Idx())[0]["r_net"] = 888
    assert cached[0]["r_net"] == 2


def test_forged_book_inconsistent_beyond_trades_and_total_r():
    stats = {
        "per_playbook": {"pb": {
            "trades": 2, "win_rate": 50, "total_r": 0.0,
            "avg_r": 0.0, "pf": 1.0, "total_pnl": 0.0,
            "r_unknown": 0, "pnl_unknown": 0}},
        "book": {"trades": 2, "win_rate": 100, "total_r": 0.0,
                 "avg_r": 0.0, "pf": float("inf"),
                 "total_pnl": 9999.0, "r_unknown": 0,
                 "pnl_unknown": 0},
        "open_count": 0}
    text = R.render_report_markdown(stats, [])
    assert "inconsistent" in text and "9999" not in text


def test_duplicate_respelled_playbook_rows_not_phantom():
    row = {"trades": 1, "win_rate": 100, "total_r": 1.0,
           "avg_r": 1.0, "pf": float("inf"), "total_pnl": 10.0}
    stats = {"per_playbook": {"pb": dict(row), "pb \n": dict(row)},
             "book": {"trades": 2, "win_rate": 100,
                      "total_r": 2.0, "avg_r": 1.0,
                      "pf": float("inf"), "total_pnl": 20.0},
             "open_count": 0}
    text = R.render_report_markdown(stats, [])
    assert text.count("| pb |") == 1
    assert "inconsistent" in text


def test_measured_oos_zero_trades_and_duplicates_withheld():
    row = {"playbook": "pb", "variant": "v", "oos_trades": 0,
           "oos_return_pct": 50.0, "oos_pf": float("inf"),
           "status": "PASS", "source": "x"}
    text = R.render_report_markdown(
        {"per_playbook": {}, "book": {"trades": 0},
         "open_count": 0}, [dict(row), dict(row)])
    assert text.count("**pb**") == 1
    assert "+50.00%" not in text and "∞" not in text


def test_pf_infinity_only_when_every_known_r_is_a_win():
    s = R._stats([_t(alert_id="a", r_net=1.0),
                  _t(alert_id="b", r_net=0.0)])
    assert s["win_rate"] == 50.0 and s["pf"] is None
    recap = R.render_recap_markdown(
        [_t(alert_id="a", r_net=1.0), _t(alert_id="b", r_net=0.0)],
        title="t", window_label="w")
    assert "PF: ∞" not in recap
    assert R._stats([_t(r_net=1.0)])["pf"] == float("inf")


def test_formula_and_markup_labels_neutralised():
    assert not R._md("=HYPERLINK(evil)").startswith("=")
    assert not R._md("@SUM(A1)").startswith("@")
    out = M._md("[x](http://e) `c` <i> *b*")
    assert "[x](" not in out and "`" not in out and "<i>" not in out
    assert not M._md("=2+5").startswith("=")


# ---------------------------------------------------------- coverage

def _gap(key="k", ts="2026-12-12T01:00:00+00:00"):
    return {"type": "coverage_gap", "config_key": key,
            "label": "gap",
            "configuration": {"kind": "state", "tf": "H1"},
            "first_seen_ts": "2026-12-12T00:00:00+00:00",
            "ts": ts}


def test_coverage_respelled_key_one_episode_and_no_resurrection():
    state = C.new_state()
    C.cycle(state=state, records=[_gap(), _gap("k \n")],
            now="2026-12-12T02:00:00+00:00")
    assert state["episodes_total"] == 1
    assert len(state["episodes"]) == 1
    C.cycle(state=state, records=[],
            now="2026-12-12T03:00:00+00:00",
            situation={"per_tf": {}, "relationships": []})
    assert state["closed_total"] == 1
    # Exact re-emit of the same record is not a new episode.
    C.cycle(state=state, records=[_gap()],
            now="2026-12-12T04:00:00+00:00")
    assert state["episodes_total"] == 1
    assert next(iter(state["episodes"].values()))["status"] == "closed"
    # A genuinely re-fired gap (new stamp) is a new episode.
    C.cycle(state=state,
            records=[_gap(ts="2026-12-12T05:00:00+00:00")],
            now="2026-12-12T05:00:00+00:00")
    assert state["episodes_total"] == 2


def test_coverage_returned_record_does_not_alias_state():
    state = C.new_state()
    out = C.cycle(state=state, records=[_gap()],
                  now="2026-12-12T02:00:00+00:00")
    out["open_gaps"][0]["configuration"]["tf"] = "HACK"
    out["open_by_class"]["unwatched"] = 99
    ep = next(iter(state["episodes"].values()))
    assert ep["configuration"]["tf"] == "H1"
    assert state["last_snapshot"]["open_by_class"]["unwatched"] == 1
    assert state["last_journaled"]["open_by_class"][
        "unwatched"] == 1


def test_coverage_empty_evidence_not_clean_and_totals_unknown():
    lines = C.render_lines({"last_snapshot": {
        "coverage": {"covered": 0, "configurations": 0,
                     "uncovered": 0},
        "open_gaps": [],
        "open_by_class": {"unwatched": 0, "deliberate_data": 0,
                          "deliberate_news": 0},
        "closed_total": 0, "episodes_total": 0}})
    assert "0 of 0" not in lines[0]
    assert "unmeasured" in lines[0]
    state = C.new_state()
    state["episodes_total"] = -5
    state["closed_total"] = "junk"
    state["closed_by_class"] = {"unwatched": 999, "evil": 5}
    snap = C._snapshot(state, situation=None, live=None,
                       now_ts=None)
    assert snap["episodes_total"] is None
    assert snap["closed_total"] is None
    assert "evil" not in snap["closed_by_class"]


def test_coverage_impossible_response_and_unknown_tf_basis():
    line = C._response_line({
        "status": "evaluated",
        "detector": {"detector_key": "d"},
        "evaluation": {"evaluated": 10, "hits": 0,
                       "hit_rate": 1.0,
                       "mean_favourable_atr": -5.0,
                       "mean_adverse_atr": 5.0}})
    assert "rate 1.00" not in line
    assert "-5.00 ATR favourable" not in line
    assert "5.00 ATR adverse" not in line
    cls, basis = C.classify_gap({}, {"per_tf": {},
                                     "data_quality": {},
                                     "activity": {}})
    assert cls == C.CLASS_UNWATCHED
    assert "timeframes ready" not in basis
    assert "no timeframe" in basis


# ---------------------------------------------------------- modes report

def test_modes_zero_trade_book_and_shadow_not_measured():
    row = M._book_row("x", {"trades": 0, "win_rate": 100,
                            "pf": 5.0, "return_pct": 50.0,
                            "max_dd_pct": 0.0, "sharpe": 9.0,
                            "avg_r": 2.0, "avg_hold": 3.0})
    assert "100.0" not in row and "+50.00%" not in row
    row = M._book_row("x", {"trades": 5, "win_rate": 0,
                            "pf": 5.0, "avg_r": 2.0})
    assert "5.00" not in row and "+2.000" not in row


def _mode_run(**kw):
    mode = NS(name="m", interval="H1", allowed_kinds=set(),
              cost_per_oz=0.45, horizon=10, min_displacement=1.0,
              exit_style="x", killzone_only=False)
    base = dict(mode=mode,  # noqa: C408 bars=100, years=1.0,
                peers_available={}, start="2024-01-01",
                end="2025-01-01", n_scanned=100, n_filtered=50,
                n_simulated=40, book={}, book_zero_cost={},
                shadow={"n": 0, "win_rate": 100, "avg_r": 2.0,
                        "pf": 5.0},
                shadow60={"n": 0, "avg_r": 2.0},
                cost_r_mean=1.0, cost_r_median=0.5,
                cost_r_p90=1.0, exit_mix={"a": 60.0, "b": 40.0})
    base.update(kw)
    return NS(**base)


def test_modes_section_impossible_counts_mix_and_shadow():
    text = "\n".join(M._mode_section(_mode_run(
        n_scanned=10, n_filtered=999, n_simulated=5,
        exit_mix={"a": 100.0, "b": 100.0, "c": 100.0},
        cost_r_median=5.0, cost_r_p90=1.0)))
    assert "999 after mode" not in text
    assert "inconsistent" in text
    assert "a 100.0%, b 100.0%" not in text
    assert "win 100.0%" not in text and "PF 5.00" not in text
    assert "median 5.000R" not in text


def test_modes_missing_routing_cell_is_unknown_not_zero():
    st = NS(n_signals_off=10, start="a", end="b", table=None,
            cells={}, n_signals_on=10, off_book60={},
            on_book60={}, off_book50={}, on_book50={},
            off_shadow60={}, on_shadow60={})
    text = "\n".join(M._routing_section(st))
    assert "(n=0)" not in text
    assert "n unknown" in text


def test_modes_strict_deep_nesting_is_unknown_not_crash():
    deep = []
    cur = deep
    for _ in range(5000):
        nxt = []
        cur.append(nxt)
        cur = nxt
    out = M._strict(deep)  # must not raise RecursionError
    assert out is not None
