"""Census round8 slice C — counts/stale/acceptance, beyond 7c.

NEW shapes: count claims respelled with a plus sign, decimal,
underscore grouping, non-ASCII decimal digits, ordinal suffix
or markdown wrappers; claims after the noun ("playbooks: 31")
or as a singular adjective ("31-playbook roster"); a roster-
scale claim in a current surface that is neither a banned
historical count nor the registry; a test counter that counts
duplicate defs and plain-class methods pytest never collects
while missing subdir / ``*_test.py`` files pytest does;
provider-token / long-hex / email secret shapes on both render
surfaces; a census table trusting a 250 percentile, negative
ratio, inverted OTE/block ranges and a claimed direction that
contradicts the recorded one; breadth rows that forge pf /
halves / n=0 totals, aliased duplicate rows, ``--out=-`` and
a missing input file tracebacking; deadcensus rows forging
pf/total/halves or inventing variants/shapes.  Scratch only.
"""
from __future__ import annotations

import pandas as pd
import pytest

MARK = "ZQXMARKER"


def _stale():
    import test_stale_numbers as st

    return st


def _readme():
    from pathlib import Path

    return (Path(__file__).resolve().parents[1]
            / "README.md").read_text()


# ------------------------------------------------------ stale guard
@pytest.mark.parametrize("plant", [
    "\nRegistry: +31 playbooks, all live.\n",
    "\nRegistry: 31.0 playbooks, all live.\n",
    "\nRegistry: 3_1 playbooks, all live.\n",
    "\nRegistry: \u0663\u0661 playbooks, all live.\n",
    "\nRegistry: **31** playbooks, all live.\n",
    "\nRegistry: (31) playbooks, all live.\n",
    "\nRegistry: 31st playbooks, all live.\n",
    "\nPlaybooks: 31, all live.\n",
    "\nPlaybooks (31) are all live.\n",
    "\nA 31-playbook roster, all live.\n",
    "\nRegistry: +139 playbooks, all live.\n",
    "\nRegistry: 139.0 playbooks, all live.\n",
])
def test_respelled_or_postnoun_registry_claim_caught(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES), plant


@pytest.mark.parametrize("plant", [
    "\nRegistry: **139** playbooks, all live.\n",
    "\nRegistry: (139) playbooks, all live.\n",
    "\nPlaybooks: 139, all live.\n",
    "\nA 139-playbook roster, all live.\n",
])
def test_honest_wrapped_registry_claim_passes(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES) == [], plant


@pytest.mark.parametrize("line", [
    "100 playbooks are live",
    "125 playbooks are live",
    "playbooks: 31",
    "31-playbook roster",
    "+31 playbooks are live",
    "31.0 playbooks are live",
])
def test_stale_surface_roster_scale_claim_caught(tmp_path, line):
    st = _stale()
    p = tmp_path / "surface.md"
    p.write_text(line + "\n")
    assert st._stale_count_hits([p], tmp_path), line


@pytest.mark.parametrize("line", [
    "3 playbooks carry a measured number",
    "139 playbooks are live",
    "the 14 registered pattern playbooks",
])
def test_stale_surface_honest_claim_passes(tmp_path, line):
    st = _stale()
    p = tmp_path / "surface.md"
    p.write_text(line + "\n")
    assert st._stale_count_hits([p], tmp_path) == [], line


def test_registry_list_duplicate_padded_to_full_length():
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    text = _readme().replace(
        "sweep_reversal, fvg_midline,",
        "sweep_reversal, sweep_reversal,", 1)
    assert text != _readme()
    assert st._readme_registry_errors(text, PLAYBOOK_NAMES)


def test_test_counter_matches_pytest_collection(tmp_path):
    st = _stale()
    (tmp_path / "test_a.py").write_text(
        "import unittest\n"
        "def test_x():\n    pass\n"
        "def test_x():\n    pass\n"
        "class Foo:\n    def test_y(self):\n        pass\n"
        "class TestBar:\n"
        "    def test_z(self):\n        pass\n"
        "    def test_z(self):\n        pass\n"
        "class PlainTests(unittest.TestCase):\n"
        "    def test_u(self):\n        pass\n"
        "async def test_w():\n    pass\n"
        "def _f():\n    pass\n"
        "test_v = _f\n"
        "def test_v():\n    pass\n")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "test_b.py").write_text(
        "def test_sub():\n    pass\n")
    (tmp_path / "thing_test.py").write_text(
        "def test_suffix():\n    pass\n")
    funcs, files = st._count_test_functions(tmp_path)
    assert (funcs, files) == (7, 3)


# --------------------------------------------------------- renders
_SECRET_SHAPES = [
    f"sk-proj-{MARK}0123456789abcdefghij",
    f"ghp_{MARK}0123456789abcdefghij",
    f"github_pat_11{MARK}0123456789abcdefghij",
    f"xoxb-123456789012-{MARK}",
    f"glpat-{MARK}0123456789ab",
    f"npm_{MARK}0123456789abcdefghij",
    f"hf_{MARK}0123456789abcdefghij",
    "deadbeef" * 4 + MARK.lower() + "01234567",
    f"owner-{MARK.lower()}@example.com",
    "123e4567-e89b-12d3-a456-426614174000",
]


@pytest.mark.parametrize("shape", _SECRET_SHAPES)
def test_evidence_secret_provider_shapes_not_rendered(shape):
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )

    model = {"groups": [{"code": "plain", "playbooks": [
        {"name": "pb", "route": "r", "detector": shape,
         "authority": "a", "notes": ""}]}], "census": []}
    page = render_evidence_section(model)
    assert MARK not in page and shape not in page, shape


@pytest.mark.parametrize("shape", _SECRET_SHAPES)
def test_assessment_secret_provider_shapes_not_rendered(shape):
    from goldenswing.execution.assessment_render import (
        render_assessment,
    )

    rec = {"playbook": "pb", "instrument": "XAUUSD",
           "assessment": {"verdict": "watch",
                          "reason_text": shape}}
    out = render_assessment(rec)
    assert MARK not in out and shape not in out, shape


def test_assessment_census_claimed_numbers_validated():
    from goldenswing.execution.assessment_render import (
        _census_table,
    )

    rec = {"evidence": {"census": {
        "status": "recorded", "frame": "H1", "bar_ts": "t",
        "relative_strength": {
            "status": "recorded",
            "dollar": {"trend": "up", "percentile": 250,
                       "ratio": -3}},
        "premium_discount": {
            "status": "recorded", "zone": "premium",
            "allowed_direction": -1, "detail": "longs only",
            "ote_low": 4400, "ote_high": 4300},
        "breaker_blocks": {
            "status": "recorded", "count": 2,
            "freshest": [{"kind": "b", "bottom": 4400,
                          "top": 4300, "bar_ts": "t"}]},
        "candles": {"engulfing": {"direction": 1},
                    "taxonomy": []},
        "chart_patterns": {"active": []}}}}
    out = "\n".join(_census_table(rec))
    assert "250" not in out
    assert "ratio -3" not in out
    assert "longs only" not in out
    assert "shorts only" in out
    assert "4,400.00\u20134,300.00" not in out


def test_coverage_homoglyph_duplicate_disagreement_unknown():
    from goldenswing.execution.assessment_render import (
        _coverage_line,
    )

    line = _coverage_line({
        "premium_discount": "integrated \u2014 recorded",
        "premium_disc\u043eunt": "not_recorded \u2014 gone"})
    assert "premium/discount yes" not in line, line
    assert "premium/discount unknown" in line, line


# ------------------------------------------------------------ breadth
@pytest.mark.parametrize("row", [
    {"n": 0, "n1": 0, "n2": 0, "exp": 999, "total": 999,
     "pf": -5},
    {"n": 10, "n1": 10, "n2": 0, "exp": 0, "total": 0,
     "h1": 5, "h2": None, "pf": 0},
    {"n": 10, "n1": 5, "n2": 5, "exp": 1, "total": 10,
     "h1": 1, "h2": 1, "pf": 0},
    {"n": 10, "n1": 5, "n2": 5, "exp": -1, "total": -10,
     "h1": -1, "h2": -1, "pf": 99},
    {"n": 10, "n1": 5, "n2": 5, "exp": 1, "total": 10,
     "h1": 1, "h2": 1, "pf": None, "extra": float("nan")},
])
def test_breadth_row_forged_acceptance_refused(row):
    import breadth_replay as br

    if "extra" in row:
        # pf=None with a positive total is honest (no losses);
        # the forged part must not ride along either way.
        assert br._row_sound(
            {k: v for k, v in row.items() if k != "extra"})
        return
    assert not br._row_sound(row), row


def test_breadth_show_aliased_duplicate_counted_once(capsys):
    import breadth_replay as br

    good = {"n": 5, "n1": 5, "n2": 0, "exp": 1, "total": 5,
            "h1": 1, "h2": None, "pf": 2}
    br.show("T", [("flag", good), ("Flag", good),
                  ("\uff46\uff4c\uff41\uff47", good)])
    out = capsys.readouterr().out
    assert out.count("n=   5") == 1, out
    assert out.count("duplicate") == 2, out


def test_breadth_out_dash_refused_before_load(monkeypatch):
    import breadth_replay as br

    called = []
    monkeypatch.setattr(
        br, "load", lambda tf: called.append(tf) or [])
    assert br.main(["--out=-"]) == 2
    assert called == []


def test_breadth_missing_input_is_inconclusive(
        tmp_path, monkeypatch):
    import breadth_replay as br

    def _boom(tf):
        raise FileNotFoundError(tf)

    monkeypatch.setattr(br, "load", _boom)
    out = tmp_path / "r.json"
    assert br.main(["--out", str(out)]) == 3
    assert not out.exists()


def test_candle_marginal_jitter_duplicate_counted_once():
    from types import SimpleNamespace

    from goldenswing.playbooks.strategy_breadth import (
        candle_marginal,
    )

    rows = [(pd.Timestamp("2026-01-01")
             + pd.Timedelta(minutes=15 * i),
             100, 100.5, 99.5, 100) for i in range(120)]
    rows[31] = (rows[31][0], 100.2, 100.7, 99.2, 100.6)
    df = pd.DataFrame(rows, columns=["time", "open", "high",
                                     "low", "close"])
    trig = SimpleNamespace(index=30, direction=1, stop=99.0,
                           kind="x")
    alias = SimpleNamespace(index=30, direction=1, stop=99.01,
                            kind="x_alias")
    _by_fam, any_conf, _same, _all = candle_marginal(
        df, [trig, alias])
    assert len(any_conf) == 1, any_conf


# ---------------------------------------------------------- deadcensus
def _dc_honest(dc):
    return {name: {"_setups": 10,
                   "solo": {"n": 5, "exp": 0.1, "total": 0.5,
                            "pf": 1.5, "h1": 0.1, "h2": 0.1,
                            "nonfinite": 0, "censored": 0}}
            for name in dc._declared_shapes()}


@pytest.mark.parametrize("mutate", [
    lambda r: r["solo"].update(pf=-9),
    lambda r: r["solo"].update(total=-9999),
    lambda r: r["solo"].update(h1=float("nan")),
    lambda r: r["solo"].update(pf=0),
    lambda r: r.update(bogus_variant={"n": 5, "exp": 9}),
    lambda r: r.pop("solo"),
])
def test_deadcensus_forged_row_refused(mutate):
    import deadcensus_variants as dc

    report = _dc_honest(dc)
    assert dc._report_errors(report) == []
    mutate(report["ifvg_m15"])
    assert dc._report_errors(report)


def test_deadcensus_unknown_shape_and_zero_setup_rows():
    import deadcensus_variants as dc

    report = _dc_honest(dc)
    report["invented_shape"] = {"_setups": 5,
                                "solo": {"n": 5, "exp": 9}}
    assert dc._report_errors(report)
    report = _dc_honest(dc)
    report["ifvg_m15"] = {"_setups": 0}
    assert dc._report_errors(report)


def test_deadcensus_dedupe_jitter_rows_counted_once():
    import deadcensus_variants as dc

    rows = [("t1", 1, 90.0, 100.0), ("t1", 1, 90.01, 100.0),
            ("t2", -1, 110.0, 100.0)]
    assert dc._dedupe_rows(rows) == [rows[0], rows[2]]


# ------------------------------------------------------------ composed
def test_composed_honest_counts_and_render_still_pass():
    st = _stale()
    from goldenswing.charts.evidence_surface import (
        evidence_surface_model,
        render_evidence_section,
    )
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme(), PLAYBOOK_NAMES) == []
    page = render_evidence_section(evidence_surface_model())
    assert f"{len(PLAYBOOK_NAMES)} playbooks" in page
