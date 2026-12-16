"""Coverage blind spots: session x playbook absence, classified.

The coverage-depth ship measured presence per session and
participation per playbook, but never the matrix between them:
which playbooks never fire in which session, and whether that
absence is structural (the playbook's own definition restricts
its entry session) or statistical (the setup did not form).
These tests pin the matrix fold, the classification, the
replay candidate matrix, and the missed counterfactual split.
"""
import os
from pathlib import Path

import pytest

from goldenswing.execution.coverage_depth import (
    STRUCTURAL_SESSION_GATES,
    blind_spots_from_matrix,
    candidate_matrix,
    measure_records,
    render_lines,
)

REGISTERED = [("alpha", "h1_roster"),
              ("killzone_open", "h1_roster"),
              ("session_asia_sweep", "session_range"),
              ("qm_d1", "native"),
              ("epsilon", "auction_value")]

BAR_SHARE = {"asia": 0.282, "london": 0.215, "overlap": 0.178,
             "newyork": 0.212, "off": 0.113}


def _rec(playbook, session, outcome="no_setup", decision=None):
    return {"type": "evaluation", "kind": "playbook_eval",
            "playbook": playbook, "outcome": outcome,
            "decision": decision, "reason_code": None,
            "ts": "2026-12-11 10:00:00+00:00",
            "session": {"evaluation": {"session": session,
                                       "killzone": None},
                        "candidate_bar": None}}


def _ordered():
    return {"result": "ordered", "order_result": "filled"}


def _records():
    recs = []
    # alpha fires in asia, evaluated-but-never-fires in london,
    # never evaluated anywhere else.
    recs += [_rec("alpha", "asia", "candidate_emitted",
                  _ordered())] * 2
    recs += [_rec("alpha", "london")] * 3
    # killzone_open evaluated in asia (never fires — structural)
    # and fires in london.
    recs += [_rec("killzone_open", "asia")] * 2
    recs += [_rec("killzone_open", "london",
                  "candidate_emitted", _ordered())]
    # epsilon never evaluated at all: never_called, not blind.
    return recs


def test_blind_spots_classified():
    report = measure_records(_records(), registered=REGISTERED)
    blind = {(b["playbook"], b["session"]): b
             for b in report["blind_spots"]}
    # alpha in london: evaluated, never fired, fires elsewhere.
    a = blind[("alpha", "london")]
    assert a["kind"] == "fire_blind"
    assert a["class"] == "statistical"
    assert a["candidates_elsewhere"] == 2
    # alpha in overlap: never evaluated there.
    assert blind[("alpha", "overlap")]["kind"] == "presence_blind"
    # killzone_open in asia: OPEN_SESSIONS includes asia, so a
    # fire-blind there is statistical; off-hours is structural.
    k = blind[("killzone_open", "asia")]
    assert k["kind"] == "fire_blind"
    assert k["class"] == "statistical"
    off = blind[("killzone_open", "off")]
    assert off["class"] == "structural"
    assert "OPEN_SESSIONS" in off["mechanism"]
    # epsilon: no evaluations anywhere -> not a blind spot.
    assert not any(b["playbook"] == "epsilon"
                   for b in report["blind_spots"])
    # alpha asia is present and firing: no row.
    assert ("alpha", "asia") not in blind


def test_structural_gate_table_covers_session_family():
    for name in ("session_opening_breakout",
                 "session_opening_failure",
                 "session_drive_reversal", "session_asia_sweep"):
        gate = STRUCTURAL_SESSION_GATES[name]
        assert gate["allowed"] == ("london", "overlap", "newyork")
        assert "ENTRY_SESSIONS" in gate["mechanism"]
    assert STRUCTURAL_SESSION_GATES["killzone_open"]["allowed"] \
        == ("asia", "london", "overlap", "newyork")
    # qm_d1's asia label is a daily-clock artifact, named as such.
    assert "labelling artifact" in \
        STRUCTURAL_SESSION_GATES["qm_d1"]["mechanism"]


def test_render_blind_spot_line_collapsed():
    report = measure_records(_records(), registered=REGISTERED)
    text = "\n".join(render_lines(report))
    assert "blind spots (evaluated, never fired there)" in text
    # alpha is the statistical london blind spot; killzone_open's
    # asia absence is statistical too (asia is an open session),
    # so it is named as a gap.
    assert "London — alpha" in text
    assert "Asia — killzone_open" in text


def test_candidate_matrix_cells_and_blind():
    rows = []
    # alpha: 40 candidates, all london/overlap — asia zero,
    # off near-zero is impossible (zero), newyork zero.
    for i in range(30):
        rows.append({"playbook": "alpha",
                     "time": "2026-01-08 08:00:00+00:00",
                     "r": 1.0, "reason": "target"})
    for i in range(10):
        rows.append({"playbook": "alpha",
                     "time": "2026-01-08 13:00:00+00:00",
                     "r": -1.0, "reason": "stop"})
    # beta: 40 candidates spread by bar share, 1 in off-hours
    # (expected ~4.5, near-zero threshold max(2, 1.13)=2 -> 1 is
    # near-zero), rest in asia.
    for i in range(39):
        rows.append({"playbook": "beta",
                     "time": "2026-01-08 01:00:00+00:00",
                     "r": 0.5, "reason": "target"})
    rows.append({"playbook": "beta",
                 "time": "2026-01-08 22:00:00+00:00",
                 "r": 0.0, "reason": "open"})
    m = candidate_matrix(
        rows, registered=[("alpha", "h1_roster"),
                          ("beta", "h1_roster"),
                          ("gamma", "native")],
        bar_share=BAR_SHARE)
    by_sess = {s["session"]: s for s in m["sessions"]}
    assert by_sess["london"]["candidates"] == 30
    assert by_sess["london"]["expectancy"] == 1.0
    assert by_sess["asia"]["candidates"] == 39
    # open row counts as candidate, not earnings.
    assert by_sess["off"]["candidates"] == 1
    assert by_sess["off"]["finished"] == 0
    assert by_sess["off"]["expectancy"] is None
    blind = {(b["playbook"], b["session"]): b
             for b in m["blind_spots"]}
    assert blind[("alpha", "asia")]["kind"] == "zero"
    assert blind[("alpha", "asia")]["class"] == "statistical"
    assert blind[("beta", "off")]["kind"] == "near_zero"
    # gamma never fired anywhere: no blind rows.
    assert not any(b["playbook"] == "gamma"
                   for b in m["blind_spots"])
    fam = {f["route"]: f for f in m["families"]}
    assert fam["h1_roster"]["cells"]["asia"]["candidates"] == 39


def test_missed_counterfactual_r_by_session():
    missed = [
        {"playbook": "alpha", "reason_code": "desk.reject",
         "avoidability": "avoidable",
         "missed_at": "2026-12-11T03:00:00+00:00",
         "counterfactual": {"realized_r": 1.5,
                            "outcome": "tp1_hit"}},
        {"playbook": "alpha", "reason_code": "risk.geometry",
         "avoidability": "correct_refusal",
         "missed_at": "2026-12-11T04:00:00+00:00",
         "counterfactual": {"realized_r": 2.0,
                            "outcome": "tp1_hit"}},
        {"playbook": "beta", "reason_code": "desk.reject",
         "avoidability": "unavoidable",
         "missed_at": "2026-12-11T22:00:00+00:00",
         "counterfactual": {"realized_r": -1.24,
                            "outcome": "stop_hit"}},
    ]
    report = measure_records(_records(), registered=REGISTERED,
                             missed=missed)
    by = {r["session"]: r for r in report["missed"]["by_session"]}
    # Asia: both counterfactuals counted in the R total, only
    # the avoidable one in the avoidable cost.
    assert by["asia"]["counterfactual_n"] == 2
    assert by["asia"]["counterfactual_r"] == pytest.approx(3.5)
    assert by["asia"]["avoidable_cost_r"] == pytest.approx(1.5)
    assert by["asia"]["counterfactual_outcomes"] == {"tp1_hit": 2}
    assert by["off"]["counterfactual_r"] == pytest.approx(-1.24)


def test_blind_spots_from_empty_matrix():
    assert blind_spots_from_matrix({}, registered=REGISTERED) == []


EXPORT = Path(os.environ.get(
    "GS_EXPORT_DIR",
    "/home/hatch/workspace/gs-mt5-export-20261211"))


@pytest.mark.skipif(not EXPORT.exists(),
                    reason="real export not on this box")
def test_real_structural_asia_absence():
    """Real data: the three structural families on the Dec-11
    export.  Pins the measured blind spots — killzone_open,
    the session_range family and the auction family construct
    zero Asia candidates, each classified structural with its
    mechanism, while killzone_open fires London/overlap."""
    from goldenswing.charts.signal_web import load_export_frames
    from goldenswing.playbooks.auction_value import AuctionValueRejectionPlaybook
    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.killzone_open import KillzoneOpenPlaybook
    from goldenswing.playbooks.session_range import SessionAsiaSweepPlaybook
    frames = load_export_frames(EXPORT)

    def rows_of(pb, trig_tf):
        trig = frames[trig_tf]
        ctx = EngineContext(df=trig, states=[], years=1.0,
                            instrument="XAUUSD")
        return [{"playbook": pb.name,
                 "time": str(trig.index[c.outcome.entry_index]),
                 "r": float(c.outcome.r_net),
                 "reason": c.outcome.exit_reason}
                for c in pb.candidates(ctx)]

    sweep = SessionAsiaSweepPlaybook()
    sweep.set_formation(frames["H1"], "H1")
    sweep.set_formation_tf("M15")
    auction = AuctionValueRejectionPlaybook()
    auction.set_formation(frames["H1"], "H1")
    rows = (rows_of(KillzoneOpenPlaybook(), "H1")
            + rows_of(sweep, "M15")
            + rows_of(auction, "M15"))
    m = candidate_matrix(
        rows,
        registered=[("killzone_open", "h1_roster"),
                    ("session_asia_sweep", "session_range"),
                    ("auction_value_rejection", "auction_value")],
        bar_share=BAR_SHARE)
    by_name = {p["name"]: p for p in m["playbooks"]}
    kz = by_name["killzone_open"]["cells"]
    # Killzone opens every session now (asia/london/overlap/
    # newyork drives, session lane 2026-12-12) — Asia is its
    # busiest cell, off-hours stays structurally empty.
    # Asia 82 -> 80 (battery30): the export's exact duplicate
    # month-boundary bars minted 2 phantom candidates and the
    # duplicated clock zeroed sweep/auction outcomes in the
    # harness; load_export_frames now dedupes keep-last.
    # Asia 80 -> 82 (geo5, 360658a): the killzone engine's
    # gap-epoch reset + restored-arm coherence legitimately
    # shifted the candidate set (+4 new Asia, -2 removed, no
    # duplicate stamps, all sane geometry; verified by
    # diffing candidate lists across the geo5 boundary).
    assert kz["asia"]["candidates"] == 82
    assert kz["london"]["candidates"] == 30
    assert kz["overlap"]["candidates"] == 55
    assert kz["newyork"]["candidates"] == 22
    assert kz["off"]["candidates"] == 0
    for name in ("session_asia_sweep",
                 "auction_value_rejection"):
        assert by_name[name]["cells"]["asia"]["candidates"] == 0
        assert by_name[name]["candidates"] > 0
    blind = {(b["playbook"], b["session"]): b
             for b in m["blind_spots"]}
    for name in ("session_asia_sweep",
                 "auction_value_rejection"):
        row = blind[(name, "asia")]
        assert row["kind"] == "zero"
        assert row["class"] == "structural"
        assert row["mechanism"]
