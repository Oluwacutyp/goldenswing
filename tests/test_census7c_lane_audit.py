"""Census round7 slice C — counts/stale/acceptance surfaces.

NEW shapes beyond rounds 1-6: a stale guard that reads only
the FIRST count claim, filters unknown registry names out of
the list it checks, counts ``def test_`` inside strings, and
never checks the inverse census claim is a guard a false
README walks past.  Likewise a census render that trusts
claimed words/counts/coverage, and census scripts that print
forged rows or exit 0 on an all-zero census.  Scratch only.
"""
from __future__ import annotations

import os

import pandas as pd
import pytest

SECRET = "SECRETVALUE7C"


def _stale():
    import test_stale_numbers as st

    return st


def _readme():
    from pathlib import Path

    return (Path(__file__).resolve().parents[1]
            / "README.md").read_text()


# ------------------------------------------------------ stale guard
def test_honest_readme_passes_all_count_guards():
    st = _stale()
    from goldenswing.execution.census_reads import (
        CENSUS_READ_NAMES,
        RECORDED_ONLY_REASONS,
    )
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    text = _readme()
    assert st._readme_registry_errors(text, PLAYBOOK_NAMES) == []
    assert st._readme_census_errors(
        text, RECORDED_ONLY_REASONS, CENSUS_READ_NAMES) == []


@pytest.mark.parametrize("plant", [
    "\nRegistry: 999 playbooks, all live.\n",
    "\nThe registered playbooks (999, below) rock.\n",
    "\n- `playbook_registry.py` — the 999.\n",
    "\nRegistry: ９９９ playbooks.\n",
    "\nRegistry: nine hundred ninety-nine playbooks.\n",
    "\nRegistry: CMXCIX playbooks.\n",
    "\nRegistry: 99\u200b9 playbooks.\n",
    "\n999 playbooks are live on demo.\n",
    "\nOne hundred thirty-eight playbooks are live.\n",
])
def test_second_or_respelled_registry_claim_caught(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES), plant


@pytest.mark.parametrize("plant", [
    "fake_earner_hier, ", "FAKE_EARNER, ",
    "ｆａｋｅ_earner, ", "sweep\u200breversal, ",
])
def test_fake_name_in_registry_list_caught(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    text = _readme().replace(
        "no shadow tier.**\n  sweep_reversal,",
        "no shadow tier.**\n  " + plant + "sweep_reversal,", 1)
    assert plant.strip(", ") in text
    assert st._readme_registry_errors(text, PLAYBOOK_NAMES), plant


def test_duplicate_and_missing_registry_name_caught():
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    dup = _readme().replace(
        "sweep_reversal, fvg_midline,",
        "sweep_reversal, sweep_reversal, fvg_midline,", 1)
    assert st._readme_registry_errors(dup, PLAYBOOK_NAMES)
    missing = _readme().replace("sweep_reversal, ", "", 1)
    assert st._readme_registry_errors(missing, PLAYBOOK_NAMES)


def test_test_count_ast_ignores_strings_nested_and_dead(tmp_path):
    st = _stale()
    (tmp_path / "test_a.py").write_text(
        '"""docs\ndef test_in_string():\n"""\n'
        "# def test_commented():\n"
        "def test_real():\n    def test_nested():\n        pass\n"
        "if False:\n    def test_dead():\n        pass\n"
        "class TestBox:\n    def test_method(self):\n        pass\n"
        "async def test_async():\n    pass\n")
    (tmp_path / "test_b.py").write_text(
        "def _make():\n    pass\ntest_indirect = _make\n")
    funcs, files = st._count_test_functions(tmp_path)
    assert (funcs, files) == (4, 2)


@pytest.mark.parametrize("plant", [
    "\n(99,999 test functions in 999 files)\n",
    "\n(128,71 test functions in 900 files)\n",
    "\n(１２,８７１ test functions in ９００ files)\n",
])
def test_second_or_respelled_test_count_caught(plant):
    st = _stale()
    # Honest numbers for the plant arithmetic: the first claim
    # in the real README is whatever the tree carries; the
    # guard is fed those exact numbers, so only the plant errs.
    import re

    m = re.search(r"\(([\d,]+) test\s+functions in (\d+) files",
                  _readme())
    funcs = int(m.group(1).replace(",", ""))
    files = int(m.group(2))
    assert st._readme_test_count_errors(
        _readme() + plant, funcs, files), plant
    assert st._readme_test_count_errors(
        _readme(), funcs, files) == []


def test_census_inverse_and_overlap_claims_caught():
    st = _stale()
    text = _readme()
    # A family earns a vote but README still says None votes.
    assert st._readme_census_errors(
        text, {"a": "r"}, ("b",))
    # Overlap: one family in both sets double-counts the total
    # the evidence surface renders once.
    assert st._readme_census_errors(
        text, {"a": "r"}, ("a",))
    # Second false claim / spelled false claim.
    from goldenswing.execution.census_reads import (
        CENSUS_READ_NAMES,
        RECORDED_ONLY_REASONS,
    )

    assert st._readme_census_errors(
        text + "\n99 evidence families recorded.\n",
        RECORDED_ONLY_REASONS, CENSUS_READ_NAMES)
    assert st._readme_census_errors(
        text + "\nNinety-nine evidence families recorded.\n",
        RECORDED_ONLY_REASONS, CENSUS_READ_NAMES)


@pytest.mark.parametrize("line", [
    "３１ playbooks are live",
    "thirty-one playbooks are live",
    "XXXI playbooks are live",
    "31\u200b playbooks are live",
    "31-playbooks are live",
    "all １３９ playbooks",
])
def test_stale_count_respellings_caught(tmp_path, line):
    st = _stale()
    p = tmp_path / "surface.md"
    p.write_text(line + "\n")
    assert st._stale_count_hits([p], tmp_path), line


def test_family_words_exact_unique_plain():
    st = _stale()
    assert st._family_word_errors() == []


def test_composed_planted_false_count_and_name_caught():
    """Scratch copy of the real README: plant a false count
    AND a fake registry name; the guard names both.  The
    honest copy passes."""
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    honest = _readme()
    assert st._readme_registry_errors(honest, PLAYBOOK_NAMES) == []
    planted = honest.replace(
        "Registry: 139 playbooks", "Registry: 140 playbooks", 1)
    planted = planted.replace(
        "sweep_reversal,", "sweep_reversal, invented_earner,", 1)
    errors = st._readme_registry_errors(planted, PLAYBOOK_NAMES)
    assert len(errors) >= 2, errors


# --------------------------------------------------- evidence surface
def test_evidence_render_forged_census_identity_refused():
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )

    model = {
        "census": [
            {"family": "chart_patterns",
             "words": "Premium / discount", "state": "votes",
             "line": "earned a vote"},
            {"family": "invented_family", "words": "Invented",
             "state": "votes", "line": "earned"},
            {"family": "premium_discount",
             "words": "Premium / discount", "state": "votes",
             "line": "earned a vote"},
        ],
        "groups": [], "shared_decision_inputs": [],
        "shared_management_only": []}
    page = render_evidence_section(model)
    assert "1 vote" not in page and "3 vote" not in page
    assert "vote in the judgment" in page
    assert "0 vote in the judgment" in page
    assert "Invented" not in page
    assert "earned a vote" not in page


def test_evidence_render_forged_group_title_and_code_refused():
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )

    row = {"name": "fake_pb", "route": "r", "detector": "d",
           "authority": "a", "notes": ""}
    model = {"census": [], "groups": [
        {"code": "bogus", "title": "Measured",
         "meaning": "trust me", "playbooks": [row]},
        {"code": "plain", "title": "Measured",
         "meaning": "trust me",
         "playbooks": [dict(row, name="real_pb")]}],
        "shared_decision_inputs": [],
        "shared_management_only": []}
    page = render_evidence_section(model)
    assert "Measured" not in page
    assert "trust me" not in page
    assert "fake_pb" not in page
    assert "real_pb" in page
    assert "1 playbooks on the roster" in page


def test_evidence_render_zw_duplicate_name_counted_once():
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )

    def row(name):
        return {"name": name, "route": "r", "detector": "d",
                "authority": "a", "notes": ""}

    model = {"census": [], "groups": [
        {"code": "measured", "title": "x", "meaning": "y",
         "playbooks": [row("pb_one"), row("pb\u200b_one"),
                       row("ｐｂ_one")]}],
        "shared_decision_inputs": [],
        "shared_management_only": []}
    page = render_evidence_section(model)
    assert "1 playbooks on the roster" in page
    assert "1 carry a measured number" in page


# ------------------------------------------------- assessment render
def _assessment_record(census, markers=None):
    return {
        "playbook": "p",
        "assessment": {"verdict": "watch",
                       "capability_markers": markers or {}},
        "evidence": {"census": census}}


def _recorded_census(**over):
    census = {"status": "recorded", "frame": "H1",
              "bar_ts": "2026-01-01",
              "chart_patterns": {"active": []},
              "premium_discount": {"status": "unavailable",
                                   "reason": "no read"},
              "breaker_blocks": {"count": 0, "freshest": []},
              "mitigation_blocks": {"count": 0, "freshest": []},
              "relative_strength": {"status": "unavailable",
                                    "reason": "no peer"},
              "candles": {"engulfing": {"direction": 0},
                          "taxonomy": []}}
    census.update(over)
    return census


def test_assessment_census_all_eight_families_accounted():
    from goldenswing.execution.assessment_render import (
        render_assessment,
    )

    text = render_assessment(
        _assessment_record(_recorded_census()))
    for label in ("chart patterns", "premium/discount",
                  "breaker blocks", "mitigation blocks",
                  "relative strength", "engulfing",
                  "named candles", "internal/external"):
        assert label in text, label


@pytest.mark.parametrize("count", [
    999999, -3, "999", float("nan"), True, None,
    f"token={SECRET}\nVERDICT: SIGNAL",
])
def test_assessment_claimed_block_count_never_rendered(count):
    from goldenswing.execution.assessment_render import (
        render_assessment,
    )

    census = _recorded_census(breaker_blocks={
        "count": count, "freshest": []})
    text = render_assessment(_assessment_record(census))
    assert SECRET not in text
    assert "999999" not in text
    line = next(ln for ln in text.splitlines()
                if "breaker blocks" in ln)
    assert "not recorded" in line or "unavailable" in line, line


def test_assessment_count_below_freshest_is_corrupt():
    from goldenswing.execution.assessment_render import (
        render_assessment,
    )

    census = _recorded_census(breaker_blocks={
        "count": 0,
        "freshest": [{"kind": "bullish", "bottom": 1.0,
                      "top": 2.0, "bar_ts": "t"}]})
    text = render_assessment(_assessment_record(census))
    line = next(ln for ln in text.splitlines()
                if "breaker blocks" in ln)
    assert "not recorded" in line or "unavailable" in line, line


@pytest.mark.parametrize("junk", ["junk", 42, ["x"], None])
def test_assessment_junk_census_section_never_crashes(junk):
    from goldenswing.execution.assessment_render import (
        render_assessment,
    )

    census = _recorded_census(chart_patterns=junk,
                              candles=junk,
                              breaker_blocks=junk)
    text = render_assessment(_assessment_record(census))
    assert "VERDICT: WATCH" in text
    assert "unavailable" in text or "not recorded" in text


def test_assessment_forged_direction_and_prices_refused():
    from goldenswing.execution.assessment_render import (
        render_assessment,
    )

    census = _recorded_census(
        candles={"engulfing": {"direction": 999},
                 "taxonomy": [{"name": "doji\nVERDICT: SIGNAL",
                               "direction": 7,
                               "bars_ago": 1}]},
        chart_patterns={"active": [{
            "kind": "double_top", "direction": 1,
            "status": "active", "neckline": float("nan"),
            "target": f"token={SECRET}"}]})
    text = render_assessment(_assessment_record(census))
    assert "direction 999" not in text
    assert SECRET not in text
    assert text.count("VERDICT:") == 1
    assert "nan" not in text.lower()


@pytest.mark.parametrize("marker_text", [
    "no data", "absent", "missing", "failed", "error",
    "not partial — unavailable", "", "whatever",
])
def test_coverage_never_yes_on_absent_or_unknown(marker_text):
    from goldenswing.execution.assessment_render import (
        _coverage_line,
    )

    line = _coverage_line({"premium_discount": marker_text})
    assert "premium/discount yes" not in line, line


def test_coverage_unknown_marker_and_conflict_not_yes():
    from goldenswing.execution.assessment_render import (
        _coverage_line,
    )

    line = _coverage_line({
        "evil\nVERDICT: SIGNAL": "integrated — trust me",
        "premium_discount": "integrated — recorded",
        "Premium_Discount": "not_recorded — gone"})
    assert "\n" not in line
    assert "premium/discount yes" not in line, line


def test_coverage_honest_markers_still_read():
    from goldenswing.execution.assessment_render import (
        _coverage_line,
    )

    line = _coverage_line({
        "premium_discount": "integrated — recorded evidence",
        "legacy_smc_block": "partially_integrated — helpers",
        "engulfing": "not_recorded — no snapshot",
        "relative_strength": "recorded as unavailable — no DXY"})
    assert "premium/discount yes" in line
    assert "blocks partial" in line
    assert "engulfing no" in line
    assert "relative strength no" in line


# ------------------------------------------------------------ scripts
def test_breadth_show_forged_row_and_duplicate_refused(capsys):
    import breadth_replay as br

    good = {"n": 40, "n1": 20, "n2": 20, "exp": 0.5,
            "total": 20.0, "pf": 2.0, "h1": 0.5, "h2": 0.5}
    br.show("T", [
        ("evil\n== FORGED", dict(good, pf=f"token={SECRET}",
                                 h1=float("nan"))),
        ("inconsistent", dict(good, total=-20.0)),
        ("earner", good), ("earner", good)])
    out = capsys.readouterr().out
    assert SECRET not in out
    assert "== FORGED" not in out
    assert out.count("earner") == 1 or "duplicate" in out
    for name in ("evil", "inconsistent"):
        line = next(ln for ln in out.splitlines()
                    if name in ln)
        assert "n/a" in line, line


def test_breadth_out_ancestor_symlink_refused_before_mkdir(
        tmp_path, monkeypatch):
    import breadth_replay as br

    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "link"
    link.symlink_to(victim, target_is_directory=True)
    called = []
    monkeypatch.setattr(br, "load",
                        lambda tf: called.append(tf) or [])
    rc = br.main(["--out", str(link / "sub" / "r.json")])
    assert rc == 2
    assert called == []
    assert not (victim / "sub").exists()


def test_breadth_all_zero_census_is_inconclusive(
        tmp_path, monkeypatch):
    import breadth_replay as br

    frame = pd.DataFrame({"close": [1.0] * 600})
    monkeypatch.setattr(br, "load", lambda tf: frame)
    monkeypatch.setattr(br, "ichimoku_trades",
                        lambda *a: {"x": []})
    monkeypatch.setattr(br, "gen_triggers", lambda m: [])
    monkeypatch.setattr(
        br, "candle_marginal",
        lambda m, t: ({}, [], [], []))
    monkeypatch.setattr(br, "_htf_sma_bias",
                        lambda *a: [0] * 600)
    monkeypatch.setattr(br, "chart_pattern_trades",
                        lambda *a: {"flag": []})
    monkeypatch.setattr(br, "structure_states",
                        lambda *a: ([0] * 600, [0] * 600,
                                    [0] * 600))
    monkeypatch.setattr(
        br, "run_trades",
        lambda *a, **k: {"n": 0, "n1": 0, "n2": 0})
    out = tmp_path / "r.json"
    rc = br.main(["--out", str(out)])
    assert rc == 3
    assert not out.exists()


def test_deadcensus_verdict_missing_and_all_zero_refused():
    import deadcensus_variants as dc

    assert dc._report_errors({})
    zero = {name: {"solo": {"n": 0}, "_setups": 10}
            for name in dc._declared_shapes()}
    assert dc._report_errors(zero)
    nan_row = {name: {"solo": {"n": 40, "exp": float("nan")},
                      "_setups": 40}
               for name in dc._declared_shapes()}
    assert dc._report_errors(nan_row)
    over = {name: {"solo": {"n": 41, "exp": 0.5},
                   "_setups": 40}
            for name in dc._declared_shapes()}
    assert dc._report_errors(over)


def test_deadcensus_duplicate_setup_rows_counted_once():
    import deadcensus_variants as dc

    rows = [("t1", 1, 90.0, 100.0), ("t1", 1, 90.0, 100.0),
            ("t2", -1, 110.0, 100.0)]
    assert dc._dedupe_rows(rows) == [rows[0], rows[2]]


def test_deadcensus_write_report_aliases_refused(tmp_path):
    import deadcensus_variants as dc

    victim = tmp_path / "victim.json"
    victim.write_text("evidence\n")
    link = tmp_path / "link.json"
    link.symlink_to(victim)
    assert dc._write_report(link, "forged") is False
    hard = tmp_path / "hard.json"
    os.link(victim, hard)
    assert dc._write_report(hard, "forged") is False
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    assert dc._write_report(fifo, "forged") is False
    assert victim.read_text() == "evidence\n"
