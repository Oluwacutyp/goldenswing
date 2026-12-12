"""The judgment's Go rung, proven against the Python rung.

Every case here runs BOTH rungs over the same inputs and
diffs the verdicts — same decisions, same reasons, same
numbers, same journal bytes (json.dumps of the two verdict
dicts must be identical: the key order is part of the
record). A difference is a port bug, never a test update:
the Python rung is the reference and a test changes only
when factually wrong about the code, reason named in its
comment.

Skipped when the Go binary is absent (it is a build artifact
— ``go build`` from goldenswing/execution/judgment_go/;
without it the engine falls back to the Python rung, which
is the behaviour under test in test_go_missing_falls_back).
"""
import json
import random

import pandas as pd
import pytest
import test_judgment_core as core
import test_judgment_tiebreak as tb

from goldenswing.execution.judgment import (
    evaluate_judgment,
    verdict_from_structure,
)
from goldenswing.execution.judgment_go import (
    JudgmentGoError,
    _verdicts_equal,
    evaluate_judgment_go,
    evaluate_judgment_rung,
    go_available,
)

pytestmark = pytest.mark.skipif(
    not go_available(),
    reason="Go rung binary absent — build it with `go build` "
           "in goldenswing/execution/judgment_go/")


def _assert_same(py_verdict, go_verdict):
    """Same verdict, values and journal bytes."""
    equal, why = _verdicts_equal(go_verdict, py_verdict)
    assert equal, f"Go/Python verdict mismatch: {why}"
    assert json.dumps(go_verdict) == json.dumps(py_verdict), (
        "verdict dicts equal but journal bytes differ "
        "(key order) — Go stdout:\n"
        f"{json.dumps(go_verdict)}\nPython:\n"
        f"{json.dumps(py_verdict)}")


def _judge_both(*, candidate=None, evidence=None, context=None,
                decision=None, frames=None, entry_tf=None,
                reader=None):
    # The Python reference is built the same two-call way the
    # runner builds it: evaluate_judgment takes no reader —
    # the reader rides measure_decision_structure, and the
    # verdict is read from that structure. A reference built
    # without the reader would measure fewer reads than the
    # Go rung and the diff would blame the port for the
    # test's own omission.
    cand = candidate or core._candidate()
    dec = decision or core._decision()
    ev = evidence or core._evidence()
    ctx = context or core._TREND_CTX
    if reader is not None:
        from goldenswing.execution.judgment import (
            _f,
            measure_decision_structure,
        )
        structure = measure_decision_structure(
            candidate=cand, evidence=ev, context=ctx,
            frames=frames, entry_tf=entry_tf, decision=dec,
            reader=reader)
        py = verdict_from_structure(structure, cand)
        floor_result = (dec or {}).get("floor_result") or {}
        if floor_result:
            py["floor_result"] = {
                "floor": _f(floor_result.get("floor")),
                "total": _f(floor_result.get("total"))}
    else:
        py = evaluate_judgment(
            candidate=cand, decision=dec, evidence=ev,
            context=ctx, frames=frames, entry_tf=entry_tf)
    go = evaluate_judgment_go(
        candidate=cand, decision=dec, evidence=ev, context=ctx,
        frames=frames, entry_tf=entry_tf, reader=reader)
    return py, go


def test_take_and_abstain_match():
    """The core proof (structure A takes, structure B
    abstains) — identical verdicts from both rungs."""
    up = core._frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    py, go = _judge_both(frames={"H1": up}, entry_tf="H1")
    assert py["decision"] == "take"
    _assert_same(py, go)
    down = core._frame([3900.0] * 17 + [3899.0, 3897.0, 3895.0])
    ev = core._evidence(
        observed={"entry": 3900.0, "stop": 3890.0,
                  "stop_dist": 10.0, "bias_d1": -1,
                  "bias_h4": -1, "session_bucket": "overlap"},
        inferred={"score_total": 40.0, "score_flipped": True,
                  "regime": "clean_trend", "posture": None,
                  "journey_state": None, "room_r": 2.0})
    dec = core._decision(
        floor_result={"floor": 55.0, "total": 40.0,
                      "path": "INTRADAY_CONTINUATION"})
    py, go = _judge_both(evidence=ev, decision=dec,
                         frames={"H1": down}, entry_tf="H1")
    assert py["decision"] == "abstain"
    _assert_same(py, go)


def test_no_frame_matches():
    py, go = _judge_both(frames=None, entry_tf="H1")
    _assert_same(py, go)
    py, go = _judge_both(frames={}, entry_tf="H1")
    _assert_same(py, go)


def test_invalid_geometry_matches():
    for kw in ({"direction": 0},
               {"direction": 1, "entry": None},
               {"direction": -1, "entry": 3900.0,
                "stop": 3900.0}):
        cand = core._candidate(**kw)
        py, go = _judge_both(candidate=cand)
        assert py["decision"] == "abstain"
        assert py["reason_category"] == 3
        _assert_same(py, go)


def test_tiebreak_structures_match():
    """The lane-28 tie shapes, through the structure-mode
    rung (structures built by hand, as the tiebreak tests
    build them)."""
    cases = [
        ([("follow_through", 1, "leg retraced 0.966"),
          ("htf_bias", -1, "D1+H4 against")],
         {"follow_through": "failed",
          "follow_through_direction": -1,
          "retracement_frac": 0.966, "bias_d1": -1}, 1),
        ([("follow_through", 1, "leg retraced 0.799"),
          ("htf_bias", -1, "D1+H4 against")],
         {"follow_through": "failed",
          "follow_through_direction": -1,
          "retracement_frac": 0.799, "bias_d1": -1}, -1),
        ([("displacement", 1, "strong 2.1 ATR"),
          ("htf_bias", -1, "D1+H4 against")],
         {"displacement": "strong",
          "displacement_direction": 1}, 1),
    ]
    for reads, kw, direction in cases:
        st = tb._structure(reads, **kw)
        cand = tb._candidate(direction)
        py = verdict_from_structure(st, cand)
        go = evaluate_judgment_go(
            candidate=cand, decision={}, evidence={},
            context={}, structure=st.to_dict())
        _assert_same(py, go)


def test_reader_aggregates_match():
    """The Paul reader's aggregates joining the reads."""
    up = core._frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    reader = {
        "chart_reads": {
            "H1": {"direction": 1, "note": "up",
                   "score": 3},
            "M15": {"direction": 1, "note": "up",
                    "score": 2}},
        "tf_agreement": {"majority": 1,
                         "note": "3 of 4 TFs long"},
        "confluence": {"direction": 1, "score": 3,
                       "note": "confluence votes long"},
    }
    py, go = _judge_both(frames={"H1": up}, entry_tf="H1",
                         reader=reader)
    _assert_same(py, go)
    # No majority / no confluence vote is absent, never a vote
    # against — and a reader that votes the other way fights.
    reader["tf_agreement"] = {"majority": -1}
    reader["confluence"] = {"direction": -1, "score": 4}
    py, go = _judge_both(frames={"H1": up}, entry_tf="H1",
                         reader=reader)
    _assert_same(py, go)


def test_reversal_and_htf_match():
    """The judgment-veto fix (owner case 2026-12-11): a TF
    agreement with the HTFs all absent does not vote, and for
    a reversal candidate context reads against it are
    evidence, never votes. Both rungs must agree on all four
    shapes — the Go rung reads `reversal` from the candidate
    JSON, the Python rung from the candidate dict."""
    up = core._frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    down = core._frame([3900.0] * 17 + [3899.0, 3897.0, 3895.0])
    tf_absent = {"agree": [], "conflict": ["M30", "M15", "M5"],
                 "absent": ["D1", "H4", "H1"], "majority": -1,
                 "note": "0 TFs agree (none), 3 conflict "
                         "(M30,M15,M5), 3 absent (D1,H4,H1)"}
    tf_htf = {"agree": [],
              "conflict": ["D1", "H4", "M30", "M15", "M5"],
              "absent": ["H1"], "majority": -1,
              "note": "0 TFs agree (none), 5 conflict "
                      "(D1,H4,M30,M15,M5), 1 absent (H1)"}
    # 1. Reversal with a rejection that answered + HTFs
    # absent: the agreement does not vote — take.
    cand = core._candidate(reversal=True)
    reader = {"chart_reads": {}, "tf_agreement": tf_absent,
              "confluence": {}}
    py, go = _judge_both(candidate=cand, frames={"H1": up},
                         entry_tf="H1", reader=reader)
    assert py["decision"] == "take"
    _assert_same(py, go)
    # 2. Reversal with a rejection + HTFs present and
    # against: the agreement votes but is evidence, never a
    # vote, for a reversal — take.
    reader = {"chart_reads": {}, "tf_agreement": tf_htf,
              "confluence": {}}
    py, go = _judge_both(candidate=cand, frames={"H1": up},
                         entry_tf="H1", reader=reader)
    assert py["decision"] == "take"
    _assert_same(py, go)
    # 3. Reversal with ONLY the HTF-absent agreement (the
    # live case's shape — D1/H4 biases absent too, so no
    # htf_bias read joins): no measured direction, and the
    # reason names the missing HTF read.
    reader = {"chart_reads": {}, "tf_agreement": tf_absent,
              "confluence": {}}
    ev = core._evidence(
        observed={"entry": 3900.0, "stop": 3890.0,
                  "stop_dist": 10.0, "bias_d1": None,
                  "bias_h4": None, "session_bucket": "overlap"})
    py, go = _judge_both(candidate=cand, evidence=ev,
                         frames=None, entry_tf="H1",
                         reader=reader)
    assert py["decision"] == "abstain"
    assert py["reason_category"] == 6
    assert "TF agreement did not vote" in py["reason"]
    assert "structure reads SHORT" not in py["reason"]
    _assert_same(py, go)
    # 4. Continuation with the leg + HTF agreement SHORT:
    # the genuine against-structure veto is preserved.
    cand = core._candidate(reversal=False)
    reader = {"chart_reads": {}, "tf_agreement": tf_htf,
              "confluence": {}}
    py, go = _judge_both(candidate=cand, frames={"H1": down},
                         entry_tf="H1", reader=reader)
    assert py["decision"] == "abstain"
    assert py["reason_category"] == 5
    _assert_same(py, go)


def test_census_reads_match():
    """Census evidence -> judgment (owner order, P1): the Dec-11
    21:15 card's census nets to two SHORT reads against a LONG
    candidate on BOTH rungs — same decisions, same reasons, same
    journal bytes (including the census block on the structure).
    A reversal LONG with the same census takes: the census reads
    against it stay on the record as evidence but do not vote."""
    import test_census_reads as cr

    up = core._frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    ev = core._evidence()
    ev["census"] = cr._census_2115()
    py, go = _judge_both(frames={"H1": up}, entry_tf="H1",
                         evidence=ev)
    assert py["decision"] == "take"
    assert [r["name"] for r in py["structure"]["reads"]] == [
        "displacement", "acceptance", "follow_through",
        "htf_bias", "census_premium_discount", "census_taxonomy"]
    assert py["structure"]["census"]["voted"] == [
        "premium_discount", "taxonomy"]
    assert "census_premium_discount" in py["reason"]
    _assert_same(py, go)
    # Reversal LONG, same census: the two SHORT census reads do
    # not vote — take on the reaction + HTF reads alone.
    cand = core._candidate(reversal=True)
    py, go = _judge_both(candidate=cand, frames={"H1": up},
                         entry_tf="H1", evidence=ev)
    assert py["decision"] == "take"
    _assert_same(py, go)


def test_fuzz_matches():
    """Seeded random cases across the whole verdict surface —
    both rungs must agree on every one."""
    rng = random.Random(20261204)
    regimes = ["up/clean_trend/normal/accumulation/overlap",
               "down/range/high/distribution/london",
               "flat/compression/normal/accumulation/asia",
               "up/reversal/low/markup/new_york", None, "up",
               "nonsense/structure/here/now/then"]
    for case in range(300):
        direction = rng.choice([1, -1, 1, -1, 0])
        entry = 3900.0 + rng.uniform(-20, 20)
        stop = entry - direction * rng.uniform(0, 30) \
            if direction else entry - 10.0
        if rng.random() < 0.08:
            stop = entry  # zero stop distance
        cand = core._candidate(direction=direction, entry=entry,
                               stop=stop,
                               targets=[entry + direction * 20.0]
                               if rng.random() < 0.7 else [],
                               asymmetry_score=rng.uniform(0, 100))
        n_bars = rng.choice([20, 20, 20, 12, 5, 3, 2, 1, 0])
        closes = [3900.0]
        for _ in range(max(0, n_bars - 1)):
            closes.append(closes[-1] + rng.uniform(-6, 6))
        frame = core._frame(closes) if n_bars else pd.DataFrame(
            [], columns=["open", "high", "low", "close",
                         "volume"])
        frames = {"H1": frame} if rng.random() < 0.85 else None
        ev = core._evidence(
            observed={"entry": entry, "stop": stop,
                      "stop_dist": abs(entry - stop),
                      "bias_d1": rng.choice([1, -1, None]),
                      "bias_h4": rng.choice([1, -1, None]),
                      "session_bucket": rng.choice(
                          ["overlap", "asia", None])},
            inferred={"score_total": rng.uniform(0, 100),
                      "score_flipped": rng.random() < 0.2,
                      "regime": rng.choice(
                          ["clean_trend", "range", "reversal"]),
                      "room_r": rng.choice([2.0, 0.5, None])})
        ctx = dict(core._TREND_CTX)
        ctx["regime"] = rng.choice(regimes)
        reader = None
        if rng.random() < 0.4:
            reader = {
                "chart_reads": {},
                "tf_agreement": {
                    "majority": rng.choice([1, -1, None]),
                    "note": rng.choice(["", "majority"])},
                "confluence": {
                    "direction": rng.choice([1, -1, None]),
                    "score": rng.randint(0, 4)},
            }
        py, go = _judge_both(candidate=cand, evidence=ev,
                             context=ctx, frames=frames,
                             entry_tf="H1", reader=reader)
        _assert_same(py, go)


def test_atr_seam_boundaries_match():
    """The canonical Wilder ATR seam (live/atr.py, unified
    9a224e1): textbook seeding — mean of the first 14 true
    ranges at bar 13, recursion after — and fewer than 14
    bars is unmeasured, so the reaction reads are absent.
    The Go rung kept the pre-unification causal-EWM ruler
    (seeded from bar 0, measured from 2 bars), which is the
    divergence test_fuzz_matches caught: Go took trades
    Python abstained on for want of a measured read. These
    shapes pin the seam's edges on both rungs."""
    leg = [3901.0, 3903.0, 3905.0]
    # 13 bars: no ATR, no reaction reads — absent, not weak.
    py, go = _judge_both(
        frames={"H1": core._frame([3900.0] * 10 + leg)},
        entry_tf="H1")
    assert py["structure"]["displacement"] == "absent"
    assert py["structure"]["displacement_atr"] is None
    _assert_same(py, go)
    # 14 bars: the seed bar itself measures.
    py, go = _judge_both(
        frames={"H1": core._frame([3900.0] * 11 + leg)},
        entry_tf="H1")
    assert py["structure"]["displacement"] == "strong"
    _assert_same(py, go)
    # Zero range: ATR 0.0 is unmeasured, never a divisor.
    py, go = _judge_both(
        frames={"H1": core._frame([3900.0] * 20, rng=0.0)},
        entry_tf="H1")
    assert py["structure"]["displacement"] == "absent"
    _assert_same(py, go)
    # First close outside its range: the first true range
    # reads prev_close as the bar's own close.
    frame = core._frame([3900.0] * 17 + leg)
    frame.loc[0, "close"] = 3950.0
    py, go = _judge_both(frames={"H1": frame}, entry_tf="H1")
    _assert_same(py, go)
    # A NaN inside the seed window (before the chart tail):
    # the seed is non-finite, pandas' EWM skips it, and the
    # first finite true range after bar 13 seeds the
    # recursion — measured, identically on both rungs. A
    # NaN open never enters the true range at all.
    for col in ("high", "low", "close", "open"):
        frame = core._frame([3900.0] * 27 + leg)
        frame.loc[5, col] = float("nan")
        py, go = _judge_both(frames={"H1": frame},
                             entry_tf="H1")
        assert py["structure"]["displacement"] == "strong"
        _assert_same(py, go)
    # A NaN true range inside the recursion is skipped with
    # the old weight decayed (pandas EWM ignore_na=False),
    # not held flat and not fatal.
    frame = core._frame([3900.0] * 37 + leg)
    frame.loc[20, "high"] = float("inf")
    py, go = _judge_both(frames={"H1": frame}, entry_tf="H1")
    _assert_same(py, go)


def test_atr_seam_fuzz_matches():
    """Seeded fuzz concentrated on the ATR seam: bar counts
    straddling the 14-bar seed, per-bar ranges, entries
    placed to land the displacement near its 1.0/1.5 ATR
    thresholds, and NaN/Inf bars inside the seed/recursion
    region (outside the chart tail — a non-finite tail bar
    is the chart encoding's seam, not the ATR's)."""
    rng = random.Random(20261212)
    absent = measured = 0
    for case in range(240):
        n_bars = rng.choice([2, 3, 5, 12, 13, 14, 15, 16,
                             20, 21, 27, 28, 40, 80])
        closes = [3900.0]
        for _ in range(n_bars - 1):
            closes.append(closes[-1] + rng.uniform(-6, 6))
        rows = []
        for close in closes:
            half = rng.uniform(0, 3)
            rows.append({"open": close - rng.uniform(-1, 1),
                         "high": close + half,
                         "low": close - half,
                         "close": close, "volume": 100})
        frame = pd.DataFrame(rows)
        if n_bars > 12 and rng.random() < 0.35:
            pos = rng.randrange(n_bars - 12)
            col = rng.choice(["open", "high", "low", "close"])
            frame.loc[pos, col] = rng.choice(
                [float("nan"), float("inf"), float("-inf")])
        direction = rng.choice([1, -1])
        entry = closes[-1] + rng.uniform(-8, 8)
        stop = entry - direction * rng.uniform(2, 20)
        cand = core._candidate(
            direction=direction, entry=entry, stop=stop,
            targets=[entry + direction * 20.0])
        ev = core._evidence(
            observed={"entry": entry, "stop": stop,
                      "stop_dist": abs(entry - stop),
                      "bias_d1": rng.choice([1, -1, None]),
                      "bias_h4": rng.choice([1, -1, None]),
                      "session_bucket": "overlap"})
        py, go = _judge_both(candidate=cand, evidence=ev,
                             frames={"H1": frame},
                             entry_tf="H1")
        _assert_same(py, go)
        if py["structure"]["displacement"] == "absent":
            absent += 1
        else:
            measured += 1
    # The corpus really straddles the seam: both the
    # unmeasured (<14 bars) and measured sides are exercised
    # in bulk, not by a token case.
    assert absent >= 40, absent
    assert measured >= 80, measured


def test_go_missing_falls_back():
    """No binary -> the Python rung decides, same verdict.
    (The binary path is monkeypatched away; the global cache
    is reset around the check.)"""
    import os

    import goldenswing.execution.judgment_go as rung
    saved = rung._GO_AVAILABLE
    saved_env = os.environ.get("GS_JUDGMENT_GO_BIN")
    try:
        rung._GO_AVAILABLE = None
        os.environ["GS_JUDGMENT_GO_BIN"] = "/nonexistent/gsjudgment"
        assert not rung.go_available()
        up = core._frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
        verdict = evaluate_judgment_rung(
            candidate=core._candidate(),
            decision=core._decision(),
            evidence=core._evidence(),
            context=core._TREND_CTX,
            frames={"H1": up}, entry_tf="H1")
        assert verdict["decision"] == "take"
        # And the strict path raises (not falls back) when the
        # rung cannot run at all.
        os.environ["GS_JUDGMENT_STRICT"] = "1"
        try:
            with pytest.raises(JudgmentGoError):
                evaluate_judgment_rung(
                    candidate=core._candidate(),
                    decision=core._decision(),
                    evidence=core._evidence(),
                    context=core._TREND_CTX,
                    frames={"H1": up}, entry_tf="H1")
        finally:
            os.environ.pop("GS_JUDGMENT_STRICT", None)
    finally:
        if saved_env is None:
            os.environ.pop("GS_JUDGMENT_GO_BIN", None)
        else:
            os.environ["GS_JUDGMENT_GO_BIN"] = saved_env
        rung._GO_AVAILABLE = saved


def test_engine_wiring_uses_go_rung(tmp_path, monkeypatch):
    """The runner's _judgment_evaluate goes through the rung:
    with strict mode on, a Go/Python disagreement raises
    instead of landing — so a landed verdict IS the Go rung
    agreeing with the Python rung, through the engine seam."""
    from types import SimpleNamespace

    from goldenswing.execution.mt5_runner import (
        MT5Runner,
        MT5RunnerConfig,
    )
    monkeypatch.setenv("GS_JUDGMENT_STRICT", "1")
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False)
    runner = MT5Runner(cfg)
    up = core._frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    runner._stack = SimpleNamespace(frames={"H1": up})
    bundle = runner._judgment_evaluate(
        candidate=core._candidate(), decision=core._decision(),
        evidence=core._evidence(), intended_tf="H1",
        eval_now=None)
    assert bundle["judgment"]["decision"] == "take"
    assert bundle["judgment"]["direction"] == 1
