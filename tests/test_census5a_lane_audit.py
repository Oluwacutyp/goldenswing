"""Census round5 slice A audit: degenerate/fail-open shapes in
census_reads, census_evidence, unregistered_reads, coverage_depth.

New shapes only (prior rounds fixed bare-top forgery, junk
coercion in _num/_exact_int, duplicate exact rows, cache
identity): content-free sections passing as recorded, forged
taxonomy/premium/RS producer rows, respelled/homoglyph session
and playbook identities splitting the coverage census, junk R
values fabricating expectancy, counts that do not reconcile,
and unsound frames read as standing live evidence.
"""
import copy
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution import coverage_depth as cd
from goldenswing.execution import unregistered_reads as ur
from goldenswing.execution.census_reads import census_reads
from goldenswing.live import census_evidence as ce

NAN, INF = float("nan"), float("inf")


def _frame(n=200, start="2026-01-01", freq="15min", seed=3):
    rng = np.random.default_rng(seed)
    close = 4000.0 + np.cumsum(rng.normal(0, 1.0, n))
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": close, "high": close + 1.0, "low": close - 1.0,
         "close": close}, index=idx)


def _snapshot():
    return {
        "status": "recorded", "frame": "M15",
        "bar_ts": "2026-01-01 10:00:00+00:00",
        "chart_patterns": {"status": "recorded", "active": [],
                           "event": None},
        "premium_discount": {
            "status": "recorded", "zone": "discount", "eq": 100.0,
            "range_high": 110.0, "range_low": 90.0,
            "ote_low": 95.0, "ote_high": 97.0, "ote_50": 100.0,
            "allowed_direction": 1, "detail": "EQ 100"},
        "breaker_blocks": {"status": "recorded", "count": 0,
                           "freshest": []},
        "mitigation_blocks": {"status": "recorded", "count": 0,
                              "freshest": []},
        "relative_strength": {"status": "unavailable",
                              "reason": "no peer"},
        "candles": {"status": "recorded",
                    "engulfing": {"direction": 0}, "taxonomy": []},
    }


# ------------------------------------------------------- census_reads

def test_bare_sections_and_all_unavailable_not_recorded():
    bare = {k: {"status": "recorded"} for k in (
        "chart_patterns", "premium_discount", "breaker_blocks",
        "mitigation_blocks", "relative_strength", "candles")}
    snap = {"status": "recorded",
            "bar_ts": "2026-01-01 10:00:00+00:00", **bare}
    assert census_reads(snap, 1)[1]["status"] == "not_recorded"
    un = {k: {"status": "unavailable", "reason": "x"}
          for k in bare}
    snap = {"status": "recorded",
            "bar_ts": "2026-01-01 10:00:00+00:00", **un}
    # Empty == PASS: nothing was read, so nothing is recorded.
    assert census_reads(snap, 1)[1]["status"] == "not_recorded"
    # No bar stamp: a recorded census of no bar is forged.
    snap = _snapshot()
    del snap["bar_ts"]
    assert census_reads(snap, 1)[1]["status"] == "not_recorded"
    snap = _snapshot()
    snap["bar_ts"] = "not-a-time"
    assert census_reads(snap, 1)[1]["status"] == "not_recorded"
    assert census_reads(_snapshot(), 1)[1]["status"] == "recorded"


@pytest.mark.parametrize("mutate", [
    lambda s: s["breaker_blocks"].update(count=0, freshest=[{}]),
    lambda s: s["breaker_blocks"].update(count="3"),
    lambda s: s["breaker_blocks"].update(count=True),
    lambda s: s["breaker_blocks"].update(count=-1),
    lambda s: s["premium_discount"].update(eq="100"),
    lambda s: s["premium_discount"].update(eq=NAN),
    lambda s: s["premium_discount"].update(zone="premium"),
    lambda s: s["premium_discount"].update(range_low=105.0),
    lambda s: s["candles"].update(
        engulfing={"direction": 2}),
    lambda s: s["candles"].update(taxonomy="hammer"),
    lambda s: s["chart_patterns"].update(active="hammer"),
    lambda s: s["relative_strength"].update(status="recorded"),
])
def test_section_counts_and_fields_that_lie_not_recorded(mutate):
    snap = _snapshot()
    mutate(snap)
    reads, block = census_reads(snap, 1)
    assert reads == [] and block["status"] == "not_recorded"


# --------------------------------------------------- census_evidence

def test_taxonomy_forged_name_age_and_stamp_dropped(monkeypatch):
    frame = _frame(20)
    hits = [
        {"name": "made_up_pattern", "direction": 1,
         "bar_index": 19, "bars_ago": 0, "bar_ts": "1999-01-01"},
        {"name": "hammer\u200b", "direction": 1,
         "bar_index": 19, "bars_ago": 0},
        # Real name, impossible age for its bar + forged stamp.
        {"name": "hammer", "direction": 1,
         "bar_index": 10, "bars_ago": 0, "bar_ts": "2999-01-01"},
        # The one sound hit; stamp is derived, never trusted.
        {"name": "doji", "direction": 0,
         "bar_index": 19, "bars_ago": 0, "bar_ts": "1999-01-01"},
        # Same pattern/bar respelled direction: counted once.
        {"name": "doji", "direction": 1,
         "bar_index": 19, "bars_ago": 0},
    ]
    monkeypatch.setattr(ce, "detect_named_patterns",
                        lambda f, window=10: hits)
    out = ce._taxonomy(frame)
    assert [(h["name"], h["direction"]) for h in out] == \
        [("doji", 0)]
    assert out[0]["bar_ts"] == str(frame.index[19])


def test_premium_inconsistent_producer_row_unavailable(monkeypatch):
    frame = _frame(50)
    base = {"eq": 100.0, "range_high": 110.0, "range_low": 90.0,
            "zone": "premium", "allowed_direction": -1,
            "ote": {"low": 95.0, "high": 97.0}, "ote_50": 100.0,
            "detail": "EQ 100"}
    for bad in ({"range_low": -5.0},
                {"allowed_direction": 1},
                {"zone": "discount"},
                {"ote": {"low": 200.0, "high": 210.0}},
                {"ote_50": 999.0},
                {"zone": None, "allowed_direction": None}):
        row = {**base, **bad}
        monkeypatch.setattr(ce._live_patterns,
                            "premium_discount", lambda f, r=row: r)
        out = ce.premium_discount_snapshot(frame)
        assert out["status"] == "unavailable", bad
    monkeypatch.setattr(ce._live_patterns, "premium_discount",
                        lambda f: base)
    assert ce.premium_discount_snapshot(frame)["status"] == \
        "recorded"
    # Auxiliary OTE junk is nulled, never half-shown.
    monkeypatch.setattr(
        ce._live_patterns, "premium_discount",
        lambda f: {**base, "ote": {"low": 95.0}})
    out = ce.premium_discount_snapshot(frame)
    assert out["ote_low"] is None and out["ote_high"] is None


def test_rs_silver_forged_and_score_unbounded(monkeypatch):
    frame = _frame(50)

    class Peer:
        available = True
        trend = 1
        percentile = 50.0
        ratio = 2.0

    class State:
        dollar = Peer()
        silver = Peer()  # no live silver feed: never available
        score = 99.0
        available = True

    monkeypatch.setattr(ce._relstrength, "compute",
                        lambda *a, **k: [State()])
    out = ce.relative_strength_snapshot(frame, frame, None)
    assert out["status"] == "recorded"  # dollar peer is real
    assert out["silver"]["available"] is False
    assert out["silver"]["percentile"] is None
    assert out["score"] is None  # mean of trends lives in [-1, 1]

    class NoPeer(State):
        dollar = type("P", (), {"available": False})()
        score = 0.5

    monkeypatch.setattr(ce._relstrength, "compute",
                        lambda *a, **k: [NoPeer()])
    out = ce.relative_strength_snapshot(frame, frame, None)
    assert out["status"] == "unavailable"
    assert out["score"] is None


def test_blocks_same_band_counted_once(monkeypatch):
    frame = _frame(100)
    rows = [
        {"kind": "breaker", "direction": 1, "top": 110.0,
         "bottom": 100.0, "level": 105.0, "bar_index": 59},
        # Same band/bar, level respelled: one block, not two.
        {"kind": "breaker", "direction": 1, "top": 110.0,
         "bottom": 100.0, "level": 106.0, "bar_index": 59},
        # Same band/bar, opposite direction: contradictory twin.
        {"kind": "breaker", "direction": -1, "top": 110.0,
         "bottom": 100.0, "level": 105.0, "bar_index": 59},
    ]
    monkeypatch.setattr(ce._live_patterns, "breaker_blocks",
                        lambda f: rows)
    out, _ = ce.blocks_snapshot(frame)
    assert out["count"] == 1 and len(out["freshest"]) == 1


def test_evidence_strings_cannot_inject_lines():
    frame = _frame(50)
    snap = ce.census_snapshot(frame=frame, tf="M15\nFAKE: ordered")
    assert snap["frame"] == "unknown"
    assert "\n" not in ce.census_unavailable("x\nFAKE")["reason"]
    assert len(ce.census_unavailable("x" * 10000)["reason"]) <= 200


# ------------------------------------------------------ coverage fold

def _rec(playbook="alpha", session="asia", outcome="no_setup",
         decision=None, ts="2026-01-05T10:00:00+00:00"):
    return {"type": "evaluation", "playbook": playbook,
            "outcome": outcome, "decision": decision, "ts": ts,
            "session": {"evaluation": {"session": session}}}


def test_fold_junk_session_stamp_is_unknown_never_crashes():
    recs = [_rec(session=s) for s in
            ("Asia", " asia ", "londоn", 123, ["asia"], None)]
    recs.append({**_rec(), "session": "asia"})
    recs.append({**_rec(), "session": {"evaluation": "asia"}})
    report = cd.measure_records(recs, registered=[("alpha", "r")])
    by = {s["session"]: s for s in report["sessions"]}
    assert by["unknown"]["evaluations"] == len(recs)
    assert sum(s["evaluations"] for s in report["sessions"]) == \
        report["evaluations"] == len(recs)
    assert set(report["absent_sessions"]) == set(cd.SESSIONS)


def test_fold_respelled_playbook_identity_not_double_counted():
    recs = [_rec(playbook=n) for n in (
        "alpha", " alpha ", "alpha\u200b", "alpha|beta",
        "ALPHA", 123, None)]
    report = cd.measure_records(recs, registered=[("alpha", "r")])
    names = [p["name"] for p in report["playbooks"]]
    assert names.count("alpha") == 1
    assert all(n == "alpha" or n == "?" for n in names)
    assert sum(p["evaluations"] for p in report["playbooks"]) == \
        len(recs)
    blind = cd.blind_spots_from_matrix(
        {f"asia|{n}": {"evaluations": 1, "candidates": 0}
         for n in ("alpha", "alpha|beta")})
    assert {b["playbook"] for b in blind} <= {"alpha", "?"}


def test_fold_unhashable_reason_code_and_ts_order():
    rec = _rec(outcome="candidate_emitted",
               decision={"result": "refused",
                         "reason_code": ["x"]},
               ts="2026-06-01T00:00:00+00:00")
    rec["reason_code"] = {"junk": 1}
    later = _rec(ts="2020-01-01T00:00:00+00:00")
    junk_ts = _rec(ts="not-a-time")
    report = cd.measure_records([rec, later, junk_ts],
                                registered=[("alpha", "r")])
    alpha = report["playbooks"][0]
    assert alpha["top_refusal_code"] == "no_code_recorded"
    # first/last are the clock's extremes, not arrival order.
    assert report["first_ts"].startswith("2020-01-01")
    assert report["last_ts"].startswith("2026-06-01")


# --------------------------------------------------- coverage measure

def test_measure_junk_r_never_fabricates_expectancy():
    outcomes = [
        {"playbook": "alpha", "risk_class": "low",
         "session": "asian", "r": 1.0},
        {"playbook": "alpha", "risk_class": "low",
         "session": "asian", "r": "2.5"},
        {"playbook": "alpha", "risk_class": "low",
         "session": "asian", "r": True},
        {"playbook": "beta", "risk_class": "low",
         "session": "asian", "r": INF},
        {"playbook": "beta", "risk_class": "low",
         "session": "asian", "r": NAN},
        {"playbook": "beta", "risk_class": "low",
         "session": "asian"},
        "junk", None,
    ]
    missed = [
        {"playbook": "alpha", "reason_code": "x",
         "missed_at": "2026-01-05T10:00:00+00:00",
         "avoidability": "avoidable",
         "counterfactual": {"realized_r": 1.5,
                            "outcome": "tp"}},
        {"playbook": "alpha", "reason_code": "x",
         "missed_at": "2026-01-05T10:00:00+00:00",
         "avoidability": "avoidable",
         "counterfactual": {"realized_r": "9", "outcome": "tp"}},
        {"playbook": "alpha", "reason_code": "x",
         "missed_at": "2026-01-05T10:00:00+00:00",
         "avoidability": "avoidable",
         "counterfactual": {"realized_r": NAN}},
        {"counterfactual": "junk"}, "junk", None,
    ]
    report = cd.measure_records(
        [_rec()], registered=[("alpha", "r"), ("alpha", "r2"),
                              "junk", ("beta",), (123, "r")],
        missed=missed, outcomes=outcomes)
    exp = report["expectancy"]
    assert exp["closed"] == 1
    assert exp["by_playbook"] == [{
        "name": "alpha", "closed": 1, "total_r": 1.0,
        "expectancy": 1.0, "win_rate": 1.0}]
    assert report["registered"] == 1
    m = report["missed"]
    assert m["total"] == 4  # dict rows only
    asia = next(r for r in m["by_session"]
                if r["session"] != "unknown")
    assert asia["counterfactual_n"] == 1
    assert asia["counterfactual_r"] == 1.5
    assert asia["avoidable_cost_r"] == 1.5
    assert all(math.isfinite(r["counterfactual_r"])
               for r in m["by_session"])


def test_candidate_rows_junk_r_and_open_respell():
    t = "2026-01-05T10:00:00+00:00"  # london
    rows = [
        {"playbook": "alpha", "time": t, "r": 1.0,
         "reason": "target"},
        {"playbook": "alpha", "time": t, "r": "5",
         "reason": "target"},
        {"playbook": "alpha", "time": t, "reason": "target"},
        {"playbook": "alpha", "time": t, "r": INF,
         "reason": " Open "},
        {"playbook": "alpha", "time": "junk", "r": 2.0,
         "reason": "target"},
        "junk", None,
    ]
    out = cd.candidate_sessions(rows)
    assert out["candidates"] == 5
    lon = next(s for s in out["sessions"]
               if s["session"] == "london")
    assert lon["finished"] == 1 and lon["total_r"] == 1.0
    m = cd.candidate_matrix(
        rows, registered=[("alpha", "fam")],
        bar_share={"london": "0.5", "asia": NAN, "off": 2.0})
    alpha = m["playbooks"][0]
    assert alpha["candidates"] == 5 and alpha["finished"] == 2
    assert alpha["total_r"] == 3.0
    # Family cells reconcile with playbook cells (unknown incl).
    fam = m["families"][0]
    assert sum(c["candidates"] for c in fam["cells"].values()) \
        == alpha["candidates"]
    assert all(s["bar_share"] is None or
               0.0 <= s["bar_share"] <= 1.0
               for s in m["sessions"])


def test_diversity_and_blind_junk_counts():
    assert cd._diversity({"a": -5, "b": 10}) is None or \
        cd._diversity({"a": -5, "b": 10})["top_share"] <= 1.0
    assert cd._diversity({"a": NAN, "b": 1}) is None or \
        math.isfinite(cd._diversity({"a": NAN, "b": 1})["hhi"])
    assert cd._diversity({"a": True, "b": "3"}) is None
    matrix = {"asia|alpha": {"evaluations": "9", "candidates": 0},
              "london|alpha": {"evaluations": 4, "candidates": 99},
              "overlap|alpha": {"evaluations": -2,
                                "candidates": 0}}
    blind = cd.blind_spots_from_matrix(
        matrix, registered=[("alpha", "r"), ("alpha", "r")])
    keys = [(b["playbook"], b["session"]) for b in blind]
    assert len(keys) == len(set(keys))
    assert all(b["candidates_elsewhere"] <=
               b["evaluations_elsewhere"] for b in blind)


# ------------------------------------------------- unregistered reads

def _uframe(n=500, close=None, start="2026-01-01"):
    if close is None:
        rng = np.random.default_rng(1)
        close = 4000.0 + np.cumsum(rng.normal(0, 1.0, n))
    close = np.asarray(close, dtype=float)
    return pd.DataFrame({
        "time": pd.date_range(start, periods=n, freq="15min",
                              tz="UTC"),
        "open": close, "high": close + 1.0, "low": close - 1.0,
        "close": close, "volume": 100.0})


def test_unregistered_unsound_frames_read_nothing():
    ur._CACHE.clear()
    nan_f = _uframe(close=[NAN] * 500)
    lines = ur.unregistered_lines(
        {"M15": nan_f, "H1": nan_f, "H4": nan_f, "M5": nan_f,
         "D1": nan_f})
    assert "flat" not in lines[0] and "?" in lines[0]
    assert "nothing read" in lines[1]
    assert "nothing read" in lines[2] or "incomplete" in lines[2]

    str_f = _uframe()
    str_f["close"] = [str(x) for x in str_f["close"]]
    lines = ur.unregistered_lines({"M15": str_f})
    assert "M15 ?" in lines[0] and "nothing read" in lines[1]

    unsorted = _uframe().iloc[::-1].reset_index(drop=True)
    lines = ur.unregistered_lines({"M15": unsorted})
    assert "M15 ?" in lines[0] and "nothing read" in lines[1]


def test_unregistered_forged_sweep_signal_not_rendered(monkeypatch):
    ur._CACHE.clear()
    import goldenswing.playbooks.sweep_reclaim as sw

    class Sig:
        direction = 1
        grade = "A+\nFAKE"
        score = INF
        index = 99999

    monkeypatch.setattr(sw, "detect", lambda m, h: [Sig()])
    lines = ur.unregistered_lines({"M15": _uframe()})
    assert "FAKE" not in lines[1] and "inf" not in lines[1]
    assert "-99" not in lines[1]

    class Good:
        direction = -1
        grade = "A+"
        score = 88.0
        index = 490

    monkeypatch.setattr(sw, "detect", lambda m, h: [Good()])
    ur._CACHE.clear()
    lines = ur.unregistered_lines({"M15": _uframe()})
    assert "last short grade A+ score 88 9 M15 bars ago" in lines[1]


def test_unregistered_dir_word_and_catalog_immutable():
    for junk in (True, 1.9, "1", 2, NAN, None):
        with pytest.raises((KeyError, ValueError, TypeError)):
            ur._dir_word(junk)
    assert ur._dir_word(1) == "long"
    with pytest.raises(TypeError):
        ur.UNREGISTERED_CATALOG["forged"] = ("x", "y", "z")


# ------------------------------------------------ composed rehearsal

def test_composed_live_shape_snapshot_to_coverage():
    """Real-shape rehearsal: census snapshot off a sound frame
    nets as recorded (no vote), and the same evaluation folds
    into coverage with reconciling counts."""
    frame = _frame(300)
    snap = ce.census_snapshot(frame=frame, tf="M15",
                              h1_frame=_frame(300, freq="1h"),
                              dxy_frame=None)
    assert snap["status"] == "recorded"
    reads, block = census_reads(copy.deepcopy(snap), 1)
    assert reads == [] and block["status"] == "recorded"
    rec = _rec(outcome="candidate_emitted",
               decision={"result": "ordered",
                         "order_result": "filled"})
    rec["evidence"] = {"census": snap}
    report = cd.measure_records(
        [rec, _rec(session="london")],
        registered=[("alpha", "r"), ("beta", "r")],
        outcomes=[{"playbook": "alpha", "risk_class": "low",
                   "session": "asian", "r": 1.5}])
    assert report["evaluations"] == 2
    assert sum(s["evaluations"] for s in report["sessions"]) == 2
    assert report["diversity"]["by_playbook"]["total"] == 1
    assert report["expectancy"]["closed"] == 1
    lines = ur.unregistered_lines({"M15": _uframe()})
    assert lines[0].startswith("owner-method bias")
    assert "read failed" not in " ".join(lines)
