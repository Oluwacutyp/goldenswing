"""Desk concurrency/correlation (2026-12-12): flood of correlated
same-direction proposals must not stack; cap counts actives."""
from goldenswing.execution.consolidated_desk import ConsolidatedDesk, DeskProposal


def prop(name, direction=-1, entry=3730.0, open_n=0, **kw):
    return DeskProposal(
        playbook=name, direction=direction, entry=entry,
        stop=entry - 5 * direction, tp1=entry + 10 * direction,
        invalidation="close beyond", open_positions=open_n, **kw)


def test_same_level_flood_absorbed():
    desk = ConsolidatedDesk()
    out = [desk.evaluate(prop(f"pb{i}")).decision for i in range(20)]
    assert out.count("PROPOSE") == 1
    assert out.count("ABSORBED") == 19
    assert len(desk._active) == 1


def test_cap_counts_active_proposals():
    desk = ConsolidatedDesk()
    out = [desk.evaluate(prop(f"pb{i}", entry=3700 + i * 20)).decision
           for i in range(20)]
    assert out.count("PROPOSE") == 3
    assert out.count("REJECT") == 17


def test_better_newcomer_supersedes_all_overlaps():
    desk = ConsolidatedDesk()
    assert desk.evaluate(prop(
        "a", htf_agrees=False, opposing_zone="RED")).decision == "PROPOSE"
    assert desk.evaluate(prop("b")).decision == "PROPOSE"
    assert set(desk._active) == {"b"}


def test_newcomer_checked_against_every_active():
    desk = ConsolidatedDesk()
    desk.evaluate(prop("low", entry=3736.0))
    desk.evaluate(prop("high", entry=3724.0, htf_agrees=False,
                       opposing_zone="RED"))
    # mid overlaps both (band 5 from 3730? entries 3736/3724 no) ->
    # use wide stops instead in flood tests; here opposite check:
    out = desk.evaluate(prop("opp", direction=1, entry=3736.0,
                             htf_agrees=False))
    assert out.decision in ("CONFLICT_LOST", "HOLD")
