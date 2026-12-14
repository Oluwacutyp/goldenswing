"""Evidence map surface: renders from the real map, on the page."""
import html

from goldenswing.charts.evidence_surface import (
    CENSUS_VOTE_LINES,
    STATES,
    evidence_surface_model,
    render_evidence_section,
)
from goldenswing.execution.census_reads import RECORDED_ONLY_REASONS
from goldenswing.execution.evidence_map import (
    CENSUS_DECISION,
    CENSUS_EVIDENCE_ONLY,
    PLAYBOOK_EVIDENCE,
)


def test_model_covers_every_playbook_exactly_once():
    m = evidence_surface_model()
    names = [p["name"] for g in m["groups"] for p in g["playbooks"]]
    assert sorted(names) == sorted(PLAYBOOK_EVIDENCE)
    assert m["total"] == len(PLAYBOOK_EVIDENCE) == 129  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # SMC-depth +1 bpr; hierarchy2 +4, deadcensus merge +3 = 77  # Paul setups lane +4 additive = 129
    for g in m["groups"]:
        assert g["code"] in STATES
        assert g["count"] == len(g["playbooks"]) > 0
        assert g["title"] and g["meaning"]


def test_census_rows_are_the_measured_ones():
    m = evidence_surface_model()
    assert set(CENSUS_VOTE_LINES) == set(CENSUS_DECISION)
    assert set(RECORDED_ONLY_REASONS) == set(CENSUS_EVIDENCE_ONLY)
    by_family = {c["family"]: c for c in m["census"]}
    assert set(by_family) == (set(CENSUS_DECISION)
                              | set(CENSUS_EVIDENCE_ONLY))
    for fam in CENSUS_EVIDENCE_ONLY:
        assert by_family[fam]["state"] == "recorded_only"
        # The measured reason rides verbatim, never paraphrased.
        assert RECORDED_ONLY_REASONS[fam] in by_family[fam]["line"]
    for fam in CENSUS_DECISION:
        assert by_family[fam]["state"] == "votes"


def test_states_match_the_map_notes():
    m = evidence_surface_model()
    state = {p["name"]: g["code"]
             for g in m["groups"] for p in g["playbooks"]}
    assert state["fvg_limit"] == "does_not_reproduce"
    assert state["fvg_edge_m15"] == "measured"
    assert state["levels_qm"] == "measured"
    # Route-fixed and re-measured: no longer unvalidated.
    assert state["levels_h4_sup_buy"] == "measured"
    assert "+1.549" in PLAYBOOK_EVIDENCE["levels_h4_sup_buy"]["notes"]
    # Measured 2026-12-12 qmlevels lane: no longer unvalidated.
    assert state["qm_m15"] == "measured"
    assert state["qm_m15_daily"] == "measured"
    assert state["qm_d1"] == "uncertain"


def test_section_renders_verdict_first_with_reasons():
    m = evidence_surface_model()
    page = render_evidence_section(m)
    assert page.startswith('<p class="reader-verdict">')
    assert "129 playbooks" in page  # qmlevels lane +3  # Paul setups lane +4 additive = 129
    assert "recorded only" in page
    for fam in CENSUS_EVIDENCE_ONLY:
        assert html.escape(RECORDED_ONLY_REASONS[fam]) in page, fam
    for name in PLAYBOOK_EVIDENCE:
        assert name in page, name
    # Every state code is explained in plain words next to it.
    for g in m["groups"]:
        assert html.escape(g["meaning"]) in page


def test_signal_web_page_carries_the_section():
    from goldenswing.charts.signal_web import (
        build_signal_web_model,
        build_signal_web_page,
    )
    model = build_signal_web_model(frames={}, candidates=[])
    assert model["evidence"]["total"] == 129  # qmlevels lane +3 qm hier earners = 112; families lane +1 = 109;  # SMC-depth +1 bpr; hierarchy2 +4, deadcensus merge +3 = 77  # Paul setups lane +4 additive = 129
    page = build_signal_web_page(model)
    assert "What carries weight" in page
    assert "%%EVIDENCE_SECTION%%" not in page
    # Plain words on the surface (codes ride only in the JSON).
    assert "Chart patterns" in page
    assert "Recorded only is a deliberate" in page
    assert "levels_h4_sup_buy" in page
