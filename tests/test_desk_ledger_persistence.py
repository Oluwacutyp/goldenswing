"""Desk ledger persistence (2026-12-12): coverage survives restart,
missed review runs live and its verdicts survive too."""
from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    TradeLifecycle,
)


def _proposal(**kw):
    base = {"playbook": "qm_m15", "direction": 1, "entry": 3700.0,
            "stop": 3690.0, "tp1": 3716.0,
            "invalidation": "close beyond 3691"}
    base.update(kw)
    return DeskProposal(**base)


def test_ledger_survives_restart(tmp_path):
    path = tmp_path / "desk_ledger.jsonl"
    desk = ConsolidatedDesk(ledger_path=path)
    decision = desk.evaluate(_proposal())
    lc = TradeLifecycle(decision)
    lc.advance("setup"); lc.advance("confirmed")
    lc.advance("closed", r=1.5)
    desk.evaluate(_proposal(playbook="hot_scalp", invalidation=""))
    before = desk.ledger.stats()
    assert before["evaluated"] == 2 and before["closed"] == 1

    # Restart: a fresh desk on the same ledger file.
    desk2 = ConsolidatedDesk(ledger_path=path)
    after = desk2.ledger.stats()
    assert after["evaluated"] == 2
    assert after["proposed"] == 1 and after["rejected"] == 1
    assert after["closed"] == 1
    assert after["expectancy"] == 1.5
    assert after["by_playbook"]["qm_m15"]["closed"] == 1
    assert len(desk2.ledger.rejected()) == 1


def test_review_verdict_survives_restart(tmp_path):
    path = tmp_path / "desk_ledger.jsonl"
    desk = ConsolidatedDesk(ledger_path=path)
    desk.evaluate(_proposal(invalidation=""))
    reviews = desk.ledger.review_missed_bars(
        [(1e12, 3717.0, 3695.0)])  # TP1 touched, stop not
    assert [r.verdict for r in reviews] == ["MISSED"]

    desk2 = ConsolidatedDesk(ledger_path=path)
    assert desk2.ledger.stats()["missed"] == 1
    # Already reviewed: never re-judged after restart.
    assert desk2.ledger.review_missed_bars(
        [(1e12, 3701.0, 3680.0)]) == []


def test_review_bars_only_after_entry_and_unresolved_stays_pending(
        tmp_path):
    desk = ConsolidatedDesk(ledger_path=tmp_path / "l.jsonl")
    entry = desk.ledger.record(_proposal(), "REJECT", "x", "LOW")
    entry.ts = 1000.0
    # Bar before the opportunity touching stop: ignored.
    # Bar after, neither level: unresolved, stays pending.
    assert desk.ledger.review_missed_bars(
        [(500.0, 3701.0, 3680.0), (2000.0, 3710.0, 3695.0)]) == []
    assert desk.ledger.stats()["missed"] == 0
    assert desk.ledger.stats()["justified"] == 0
    # Later bar hits stop first: JUSTIFIED.
    reviews = desk.ledger.review_missed_bars([(3000.0, 3710.0, 3689.0)])
    assert [r.verdict for r in reviews] == ["JUSTIFIED"]


def test_torn_last_line_tolerated(tmp_path):
    path = tmp_path / "desk_ledger.jsonl"
    desk = ConsolidatedDesk(ledger_path=path)
    desk.evaluate(_proposal())
    with path.open("a") as fh:
        fh.write('{"type": "desk_ledger_entry", "playb')  # crash mid-write
    desk2 = ConsolidatedDesk(ledger_path=path)
    assert desk2.ledger.stats()["evaluated"] == 1
    assert desk2.ledger.restore_bad_lines == 1
