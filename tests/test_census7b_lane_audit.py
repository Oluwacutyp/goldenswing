"""Census round7 slice B: census reads/evidence/funnel.

New shapes beyond rounds 1-6: duplicate STORED keys (an evil
str subclass storing "result" beside the real key, hash
diverted so both coexist — the snapshot's last-wins erased a
refusal into an order), generator sections/records read empty
as "no dissent", numpy-bool and forged-numpy-module dress on
count/R/direction fields (a __float__ callback minting a
count), forged census-marker content (invented taxonomy,
zone/allowed contradiction, junk block rows, silver/score
lies, junk bar stamp), forged render class/diversity and
duplicated render rows, mixed tz-naive/aware census stamps,
taxonomy freshness lying against its own bar stamp, evil
tzinfo callbacks, format-char (Cf) line injection, and a
detector exception taking the whole census snapshot down.
Fail-closed throughout: unknown/junk never counts as
agreement, dissent never silently drops.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution import coverage_depth as cd
from goldenswing.execution import evidence_map as em
from goldenswing.execution import funnel as fn
from goldenswing.execution import unregistered_reads as ur
from goldenswing.execution.census_reads import census_reads
from goldenswing.live import census_evidence as ce


class EvilStr(str):
    """Stores one text, hashes elsewhere: two stored copies of
    the same key coexist in one dict."""

    def __hash__(self):
        return 987654321


def _rec(playbook="alpha", outcome="candidate_emitted",
         decision=None, session="asia"):
    return {"type": "evaluation", "playbook": playbook,
            "outcome": outcome, "decision": decision,
            "evaluation_clock": "m5_close",
            "ts": "2026-01-05T10:00:00+00:00",
            "session": {"evaluation": {"session": session}}}


_REFUSED = {"result": "refused", "reason_code": "risk.geometry"}
_ORDERED = {"result": "accepted", "order_result": "filled"}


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


# ------------------------------------------------ duplicate keys

def test_duplicate_stored_key_never_erases_refusal():
    # Both orders: whichever copy the snapshot kept, a second
    # stored "result" makes the verdict ambiguous — never an
    # order, and the refusal-shaped record still counts.
    for dec in (
            {"result": "refused", EvilStr("result"): "accepted",
             "order_result": "filled"},
            {EvilStr("result"): "accepted", "result": "refused",
             "order_result": "filled"}):
        assert fn.decision_bucket(dec) != "ordered"
        out = fn.summarize_evaluations([_rec(decision=dec)])
        slot = out["by_playbook"]["alpha"]
        assert slot["candidates"] == 1
        assert slot["terminal"]["ordered"] == 0
        rep = cd.measure_records([_rec(decision=dec)])
        asia = next(s for s in rep["sessions"]
                    if s["session"] == "asia")
        assert asia["candidates"] == 1
        assert asia["terminal"]["ordered"] == 0
    # Duplicate stored playbook key: identity ambiguous, the
    # record counts under "?" — never under the forged name.
    rec = _rec(decision=dict(_REFUSED))
    rec[EvilStr("playbook")] = "beta"
    out = fn.summarize_evaluations([rec])
    assert "beta" not in out["by_playbook"]
    assert out["by_playbook"]["?"]["candidates"] == 1


def test_evidence_map_duplicate_stored_key_dropped(monkeypatch):
    row = {"route": "real_route", "detector": "d",
           "authority": "a", "notes": "n"}
    forged = dict(row, route="forged_pass")
    monkeypatch.setattr(em, "PLAYBOOK_EVIDENCE", {
        "alpha": dict(row), EvilStr("alpha"): forged,
        "beta": {"route": "beta_route", "detector": "d",
                 EvilStr("detector"): "forged", "authority": "a",
                 "notes": "n"}})
    playbooks = em.evidence_map()["playbooks"]
    assert "alpha" not in playbooks  # ambiguous, never forged
    assert "beta" not in playbooks


# --------------------------------------------------- generators

def test_generator_records_are_read_not_empty():
    recs = [_rec(decision=dict(_ORDERED)),
            _rec(decision=dict(_REFUSED)),
            _rec(outcome="no_setup")]
    out = fn.summarize_evaluations(iter(recs),
                                  registered_names=iter(["alpha",
                                                         "beta"]))
    slot = out["by_playbook"]["alpha"]
    assert slot["evaluations"] == 3
    assert slot["terminal"]["ordered"] == 1
    assert slot["terminal"]["refused"] == 1
    assert out["not_called"] == ["beta"]
    assert len(fn.evaluation_records(iter(recs))) == 3
    rep = cd.measure_records(
        iter(recs), registered=iter([("alpha", "r")]),
        missed=iter([{"playbook": "alpha",
                      "missed_at": "2026-01-05T10:00:00+00:00",
                      "avoidability": "avoidable",
                      "reason_code": "floor.total",
                      "counterfactual": {"realized_r": 1.0,
                                         "outcome": "win"}}]),
        outcomes=iter([{"playbook": "alpha", "r": 1.0,
                        "risk_class": "LOW",
                        "session": "asian"}]))
    assert rep["evaluations"] == 3
    assert rep["missed"]["total"] == 1
    assert rep["expectancy"]["closed"] == 1
    matrix = cd.candidate_matrix(iter([
        {"playbook": "alpha",
         "time": "2026-01-05T10:00:00+00:00", "r": -1.0,
         "reason": "stop"}]))
    assert matrix["candidates"] == 1
    assert matrix["playbooks"][0]["total_r"] == -1.0


def test_raising_generator_keeps_yielded_dissent():
    def gen():
        yield _rec(decision=dict(_REFUSED))
        raise RuntimeError("boom mid-journal")

    out = fn.summarize_evaluations(gen())
    assert out["by_playbook"]["alpha"]["terminal"]["refused"] == 1
    rep = cd.measure_records(gen())
    assert rep["evaluations"] == 1


# ------------------------------------------- numeric dress / evil

def test_numpy_bool_and_forged_module_never_count():
    assert cd._exact_count(np.bool_(True)) is None
    assert cd._sound_r(np.bool_(True)) is None
    assert cd._exact_count(np.int64(3)) == 3
    assert cd._sound_r(np.float64(1.5)) == 1.5

    class Forged:
        __module__ = "numpy"

        def __float__(self):
            return 999.0

    assert cd._stored_number(Forged()) is None
    assert cd._exact_count(Forged()) is None
    # Decimal/Fraction dress is junk everywhere, never coerced.
    for junk in (Decimal(1), Fraction(1, 1)):
        assert cd._sound_r(junk) is None
        assert fn._exact_int(junk) is None
        assert ce._num(junk) is None
    # Outcomes: a numpy-bool R is not a +1R win.
    rep = cd.measure_records(
        [], outcomes=[{"playbook": "alpha", "r": np.bool_(True),
                       "risk_class": "LOW", "session": "asian"}])
    assert rep["expectancy"]["closed"] == 0


def test_lying_numpy_subclass_and_bool_direction():
    class EvilFloat(np.float64):
        __module__ = "numpy"

        def __float__(self):
            return 100.0

    # Stored 999999, claimed 100: not a recorded number.
    assert ce._num(EvilFloat(999999.0)) is None
    assert ce._num(np.float64(100.0)) == 100.0
    assert ce._exact_int(np.int64(1), allowed=(-1, 1)) == 1
    assert ur._exact_index(np.bool_(True), 10) is None
    assert ur._exact_index(np.int64(2), 10) == 2
    with pytest.raises(TypeError):
        ur._dir_word(np.bool_(True))
    assert ur._dir_word(np.int64(-1)) == "short"

    class EvilIndex:
        def __index__(self):
            return 0

    assert ur._exact_index(EvilIndex(), 10) is None


# --------------------------------------------- forged census marks

def _marker_census():
    snap = _snapshot()
    snap["relative_strength"] = {
        "status": "recorded", "frame": "H1",
        "dollar": {"available": True, "trend": 1,
                   "percentile": 50.0, "ratio": 2.0},
        "silver": {"available": False, "trend": None,
                   "percentile": None, "ratio": None},
        "score": 1.0}
    return snap


def _marks(census):
    return fn.assessment_block(
        outcome="no_setup",
        evidence={"census": census})["capability_markers"]


def test_census_markers_forged_content_unavailable():
    assert _marks(_marker_census())[
        "premium_discount"].startswith("recorded —")

    def mutated(fn_mut):
        census = copy.deepcopy(_marker_census())
        fn_mut(census)
        return _marks(census)

    marks = mutated(lambda c: c["candles"].update(taxonomy=[
        {"name": "invented_pass", "direction": 1, "bars_ago": 0}]))
    assert "invented_pass" not in marks[
        "named_candlestick_taxonomy"]
    assert "unavailable" in marks["named_candlestick_taxonomy"]
    marks = mutated(lambda c: c["candles"].update(taxonomy=[
        {"name": "hammer", "direction": -1, "bars_ago": 0}]))
    assert "unavailable" in marks["named_candlestick_taxonomy"]
    marks = mutated(lambda c: c["premium_discount"].update(
        zone="premium"))  # allowed_direction still +1
    assert "unavailable" in marks["premium_discount"]
    marks = mutated(lambda c: c["premium_discount"].update(
        range_high=90.0, range_low=110.0))
    assert "unavailable" in marks["premium_discount"]
    marks = mutated(lambda c: c.update(
        breaker_blocks={"status": "recorded", "count": 3,
                        "freshest": [{}, {}, {}]}))
    assert "unavailable" in marks["legacy_smc_block"]
    marks = mutated(lambda c: c["chart_patterns"].update(
        active=[{"kind": "double_bottom", "direction": -1,
                 "status": "active"}]))
    assert "unavailable" in marks["chart_patterns"]
    marks = mutated(lambda c: c["relative_strength"].update(
        silver={"available": True, "trend": 1,
                "percentile": 1.0, "ratio": 1.0}))
    assert "unavailable" in marks["relative_strength"]
    marks = mutated(lambda c: c["relative_strength"].update(
        score=-1.0))
    assert "unavailable" in marks["relative_strength"]
    # Junk bar stamp / forged frame: no section is recorded.
    for key, value in (("bar_ts", "not-a-time"),
                       ("frame", "PASS")):
        marks = mutated(lambda c, k=key, v=value: c.update(
            {k: v}))
        assert all(not m.startswith("recorded —")
                   and not m.startswith("partially_integrated — "
                                        "breaker")
                   for m in marks.values()), (key, marks)


# ------------------------------------------------- render forgery

def test_render_forged_class_diversity_and_duplicate_rows():
    rep = cd.measure_records(
        [_rec(outcome="no_setup")],
        registered=[("alpha", "r"), ("beta", "r")])
    for row in rep["playbooks"]:
        if row["name"] == "beta":
            row["class"] = "ordered"  # never called, claimed take
    rep["diversity"]["by_family"] = {
        "total": 100, "top": "alpha", "top_share": 0.5,
        "effective_n": 100.0}  # impossible beside a 50% top
    rep["missed"] = {"total": 999, "by_session": [
        {"session": "asia", "total": 2, "avoidable": 1,
         "avoidable_cost_r": 1.0},
        {"session": "asia", "total": 2, "avoidable": 1,
         "avoidable_cost_r": 1.0}]}
    rep["playbooks"].append(dict(rep["playbooks"][0]))
    lines = cd.render_lines(rep)
    joined = "\n".join(lines)
    assert "never called (1 of 2 registered): beta" in joined
    assert "100.0 equal" not in joined
    assert joined.count("missed by session: Asia 2") == 1
    assert "Asia 2 (1 avoidable, +1.00R) · Asia" not in joined


# ------------------------------------------- census stamp identity

def test_census_mixed_tz_and_freshness_identity():
    assert census_reads(_snapshot(), 1)[1]["status"] == "recorded"
    snap = _snapshot()
    snap["candles"]["taxonomy"] = [{
        "name": "hammer", "direction": 1, "bars_ago": 0,
        "bar_index": 99, "bar_ts": "2026-01-01 09:00:00"}]
    # Naive row stamp inside an aware snapshot: unknown zone.
    assert census_reads(snap, 1)[1]["status"] == "not_recorded"
    snap = _snapshot()
    snap["bar_ts"] = "2026-01-01 10:00:00"
    snap["candles"]["taxonomy"] = [{
        "name": "hammer", "direction": 1, "bars_ago": 0,
        "bar_index": 99,
        "bar_ts": "2026-01-01 14:00:00+05:00"}]
    assert census_reads(snap, 1)[1]["status"] == "not_recorded"
    # Freshness identity: bars_ago 0 is the census bar itself;
    # a month-old stamp claiming fresh (or a fresh stamp
    # claiming old) is forged.
    for bars_ago, ts in (
            (0, "2025-12-01 10:00:00+00:00"),
            (3, "2026-01-01 10:00:00+00:00")):
        snap = _snapshot()
        snap["candles"]["taxonomy"] = [{
            "name": "hammer", "direction": 1,
            "bars_ago": bars_ago, "bar_index": 99, "bar_ts": ts}]
        assert census_reads(snap, 1)[1]["status"] \
            == "not_recorded", bars_ago
    for frame in ("PASS", None):
        snap = _snapshot()
        if frame is None:
            del snap["frame"]
        else:
            snap["frame"] = frame
        assert census_reads(snap, 1)[1]["status"] \
            == "not_recorded", frame


def test_evil_tzinfo_and_aware_ts_render():
    from datetime import tzinfo

    class EvilTz(tzinfo):
        def utcoffset(self, dt):
            return timedelta(hours=14)

        def tzname(self, dt):
            return "EVIL"

        def dst(self, dt):
            return timedelta(0)

    evil = datetime(2026, 1, 5, 10, 0, tzinfo=EvilTz())
    assert cd._parse_ts(evil) is None
    assert cd._session_of_ts(evil) == "unknown"
    aware = datetime(2026, 1, 5, 15, 0,
                     tzinfo=timezone(timedelta(hours=5)))
    assert cd._parse_ts(aware) == datetime(2026, 1, 5, 10, 0)
    block = fn.assessment_block(
        outcome="no_setup",
        evidence={"supporting": ["x"],
                  "provenance": {"evaluated_bar_ts": aware}})
    # The offset is part of the stamp's identity: 15:00+05:00
    # must not render as a bare 15:00 (a different bar in UTC).
    stamp = block["evidence_items"][0]["source_bar_ts"]
    assert stamp is not None and "+05:00" in stamp


# ----------------------------------------- producer-side generators

def _frame(n=60):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    close = [4000.0 + i * 0.1 for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": [c + 1 for c in close],
         "low": [c - 1 for c in close], "close": close},
        index=idx)


def test_taxonomy_generator_rows_preserved(monkeypatch):
    frame = _frame()
    hit = {"name": "hammer", "direction": 1,
           "bar_index": len(frame) - 1, "bars_ago": 0}
    monkeypatch.setattr(
        ce, "detect_named_patterns",
        lambda f, window=10: iter([dict(hit)]))
    out = ce._taxonomy(frame)
    assert [h["name"] for h in out] == ["hammer"]


def test_census_snapshot_section_exception_degrades(monkeypatch):
    def boom(frame):
        raise RuntimeError("block detector exploded")

    monkeypatch.setattr(ce, "blocks_snapshot", boom)
    snap = ce.census_snapshot(frame=_frame(), tf="M15")
    assert snap["status"] == "recorded"
    assert snap["breaker_blocks"]["status"] == "unavailable"
    assert snap["mitigation_blocks"]["status"] == "unavailable"
    assert snap["candles"]["status"] == "recorded"


def test_census_section_objects_not_aliased(monkeypatch):
    shared = {"status": "recorded", "active": [], "event": None}
    monkeypatch.setattr(
        ce, "chart_patterns_snapshot", lambda f, cfg: shared)
    monkeypatch.setattr(
        ce, "premium_discount_snapshot", lambda f: shared)
    snap = ce.census_snapshot(frame=_frame(), tf="M15")
    snap["chart_patterns"]["status"] = "mutated"
    assert snap["premium_discount"]["status"] == "recorded"
    assert shared["status"] == "recorded"


# ------------------------------------------------ format-char text

def test_format_chars_never_ride_rendered_text(monkeypatch):
    # U+034F combining grapheme joiner / U+2060 word joiner:
    # printable to str.isprintable, invisible in render.
    for ch in ("\u034f", "\u2060", "\u202e"):
        snap = _snapshot()
        snap["status"] = "junk"
        snap["reason"] = f"ok{ch}PASS"
        _reads, block = census_reads(snap, 1)
        assert ch not in block["reason"]
        block2 = fn.assessment_block(
            outcome="no_setup", reason=f"ok{ch}PASS")
        assert ch not in block2["reason_text"]
    monkeypatch.setattr(em, "PLAYBOOK_EVIDENCE", {
        "alpha": {"route": "r", "detector": "d",
                  "authority": "a", "notes": "ok\u2060PASS"}})
    assert "alpha" not in em.evidence_map()["playbooks"]


# ------------------------------------------------------ composed

def test_composed_mixed_census_totals_agree_dissent_survives():
    dup = {"result": "refused", EvilStr("result"): "accepted",
           "order_result": "filled",
           "reason_code": "risk.geometry"}
    recs = [
        _rec(decision=dict(_ORDERED)),
        _rec(decision=dict(_REFUSED)),
        _rec(decision=dup),
        _rec(playbook="beta", outcome="no_setup"),
        {"type": "evaluation", "playbook": " gamma ",
         "outcome": "candidate_emitted",
         "decision": dict(_ORDERED)},
        "junk", None,
    ]
    funnel = fn.summarize_evaluations(iter(recs))
    coverage = cd.measure_records(iter(recs))
    f_cand = sum(s["candidates"]
                 for s in funnel["by_playbook"].values())
    f_ordered = funnel["totals"]["terminal"]["ordered"]
    f_refused = funnel["totals"]["terminal"]["refused"]
    c_cand = sum(s["candidates"] for s in coverage["sessions"])
    c_ordered = sum(s["terminal"]["ordered"]
                    for s in coverage["sessions"])
    c_refused = sum(s["terminal"]["refused"]
                    for s in coverage["sessions"])
    # Two clean orders (alpha + the respelled playbook under
    # "?"); the plain refusal survives as refused and the
    # duplicate-key refusal as unresolved — neither is an
    # order, neither is dropped.
    assert (f_cand, f_ordered, f_refused) == (4, 2, 1)
    assert funnel["totals"]["terminal"]["unresolved"] == 1
    assert (c_cand, c_ordered, c_refused) == \
        (f_cand, f_ordered, f_refused)
    assert "gamma" not in funnel["by_playbook"]
    marks = _marks(_marker_census())
    assert marks["engulfing"].startswith("recorded —")
    assert census_reads(_snapshot(), 1)[1]["status"] == "recorded"
