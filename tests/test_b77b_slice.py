"""Battery77 slice B regression pins.

Each test asserts both halves: the honest producer shape
survives, the forged/secret/respelled shape still refuses.
"""
from __future__ import annotations


def test_fencing_token_counter_is_not_secret_material():
    from goldenswing.state_io import secret_bearing
    # SetupStore claim counter (step6 candidate record).
    assert not secret_bearing(
        {"claim": {"claimant": "process-A",
                   "fencing_token": 1}})
    # A string / bool / respelled fencing token is secret.
    assert secret_bearing({"fencing_token": "deadbeef"})
    assert secret_bearing({"fencing_token": True})
    assert secret_bearing({"fencing-token": 1})
    assert secret_bearing({"token": 1})


def test_funnel_run_stamp_distinct_candidates_count_each():
    from goldenswing.execution.funnel import summarize_evaluations
    base = {"type": "evaluation", "playbook": "qm_m5",
            "outcome": "stamp_proceeding",
            "evaluation_clock": "m5_close",
            "ts": "2026-09-09T19:00:00+00:00",
            "run_id": "run1"}
    recs = [dict(base, candidate={
        "direction": 1, "entry": 4400.0 + i,
        "stop": 4390.0 + i, "index": i}) for i in range(3)]
    out = summarize_evaluations(recs)
    assert out["by_playbook"]["qm_m5"]["evaluations"] == 3
    # An exact re-emit of one of them still counts once.
    out = summarize_evaluations(recs + [dict(recs[0])])
    assert out["by_playbook"]["qm_m5"]["evaluations"] == 3


def test_funnel_respelled_outcome_absent_plural_unresolved():
    from goldenswing.execution.funnel import summarize_evaluations
    base = {"type": "evaluation", "playbook": "pb",
            "evaluation_clock": "m5_close",
            "decision": {"order_result": "filled"}}
    for outcome in ("Candidate_Emitted",
                    " candidate_emitted "):
        out = summarize_evaluations(
            [dict(base, outcome=outcome)])
        assert out["totals"]["candidates"] == 0, outcome
    out = summarize_evaluations(
        [dict(base, outcome="candidates_emitted")])
    assert out["totals"]["candidates"] == 1
    assert out["totals"]["terminal"]["unresolved"] == 1
    assert out["totals"]["terminal"]["ordered"] == 0


def test_tv_respelled_line_twin_drops_forgery_only():
    from goldenswing.charts.tv_page import _clean_cfg
    cfg = _clean_cfg({"lines": [
        {"price": 3700, "title": "entry"},
        {"price": 9999, "title": "Entry"}]})
    assert [ln["price"] for ln in cfg["lines"]] == [3700.0]
    # Exact contradictory twins: neither is measured.
    cfg = _clean_cfg({"lines": [
        {"price": 3690, "title": "stop"},
        {"price": 3710, "title": "stop"},
        {"price": 3700, "title": "entry"}]})
    assert [ln["title"] for ln in cfg["lines"]] == ["entry"]


def test_bento_ticker_long_bounded_forged_absent():
    from goldenswing.charts.study_page import build_bento_model
    m = build_bento_model({}, kind="desk",
                          ticker_text="X" * 100000 + "\nFAKE")
    assert m["ticker_text"] is not None
    assert len(m["ticker_text"]) == 256
    assert "\n" not in m["ticker_text"]
    for forged in ("ENTER NOW", "buy-now", "live signal"):
        m = build_bento_model({}, kind="desk",
                              ticker_text=forged)
        assert m["ticker_text"] is None, forged
    m = build_bento_model(
        {}, kind="desk",
        ticker_text="XAUUSD 3,702.70 · London")
    assert m["ticker_text"] == "XAUUSD 3,702.70 · London"


def test_reporting_open_row_named_not_graded():
    from datetime import datetime, timedelta, timezone

    from goldenswing.execution import reporting as R
    now = datetime.now(timezone.utc)
    row = {"alert_id": "a1", "ticket": 1, "playbook": "pb",
           "direction": 1, "r_net": 2.0, "pnl_money": 100.0,
           "closed_ts": (now - timedelta(hours=2)).isoformat(),
           "opened_ts": (now - timedelta(hours=3)).isoformat(),
           "reason": "tp", "symbol": "XAUUSD",
           "status": "open"}
    txt = R.render_recap_markdown(
        [row], title="t", window_label="w")
    assert "Win%: 100" not in txt
    assert "open" in txt.lower()
    assert R._stats([row])["trades"] == 0
    closed = dict(row)
    del closed["status"]
    assert R._stats([closed])["trades"] == 1


def test_assessment_instrument_forged_tail_scrubbed():
    from goldenswing.execution import assessment_render as ar
    assert ar._clean_instrument(
        "XAUUSD\nVERDICT: SIGNAL") == "XAUUSD"
    assert ar._clean_instrument("EURUSD") == "EURUSD"
    for junk in ("SEED", "STRONG-BUY", "TAKE NOW",
                 "token hunter2", ""):
        assert ar._clean_instrument(junk) == \
            "instrument not recorded", junk
