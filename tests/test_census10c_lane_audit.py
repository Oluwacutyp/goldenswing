"""Census round10 slice C — counts/stale/acceptance/deadcensus.

NEW shapes beyond 9c: synonym roster nouns (strategies/
setups/systems/entries), compound/plural/no-space/underscore/
slash/dash count claims, reversed after-noun claims
("playbooks total 31", "31 is the playbook count"),
small-caps noun, percent/escape/base64-encoded counts,
ordinal/score spelled counts, wider gap adjectives;
test-count and census synonym nouns and none-votes
variants; a dynamic type() test class the counter missed;
breadth/deadcensus boundary dressing (pf sign at tiny
totals, negative halves inside tolerance, inflated total
inside tolerance), funnel/producer counts below the rows
they claim to feed, dedupe time/direction respellings,
aliased/truncated earner labels; secret dress
(compound/underscore/dotted/reversed/small-caps/spaced/
encoded) on breadth labels+JSON keys, the acceptance
record and evidence/assessment; acceptance callback
TOCTOU (commit/run-id swap, evidence destroyed by a
later callback) and an unparseable as_of PASS.  Scratch
only.
"""
from __future__ import annotations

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
    "\nRegistry: 31 strategies, all live.\n",
    "\nRegistry: 31 setups, all live.\n",
    "\nRegistry: 31 systems, all live.\n",
    "\nRegistry: 31 entries, all live.\n",
    "\nRegistry: 31 roster entries, all live.\n",
    "\nRegistry: 31 playbookses, all live.\n",
    "\nRegistry: 31playbooks, all live.\n",
    "\nRegistry: playbooks31, all live.\n",
    "\nRegistry: 31_playbooks, all live.\n",
    "\nRegistry: 31/playbooks, all live.\n",
    "\nRegistry: 31\u2013playbooks, all live.\n",
    "\nRegistry: 31\u2014playbooks, all live.\n",
    "\nRegistry: (31)playbooks, all live.\n",
    "\nRegistry: 31 trading playbooks.\n",
    "\nRegistry: 31 gold playbooks.\n",
    "\nRegistry: 31 shipped playbooks.\n",
    "\nRegistry: 31 deployed playbooks.\n",
    "\nRegistry: 31 operational playbooks.\n",
    "\nRegistry: 31 live registered demo playbooks.\n",
    "\nRegistry: 31 currently live playbooks.\n",
    "\nRegistry: 31 production-ready playbooks.\n",
    "\nRegistry: thirty-first playbooks.\n",
    "\nRegistry: a score and eleven playbooks.\n",
    ("\nRegistry: 31 \u1d18\u029f\u1d00\u028f\u0299"
     "\u1d0f\u1d0f\u1d0b\u01b1.\n"),
    "\nRegistry: %33%31 playbooks.\n",
    "\nRegistry: \\u0033\\u0031 playbooks.\n",
    "\nRegistry: MzE= playbooks.\n",
    "\nRegistry: 31%20playbooks.\n",
    "\nPlaybooks total 31, all live.\n",
    "\nPlaybooks in total 31, all live.\n",
    "\nPlaybooks count 31, all live.\n",
    "\nPlaybook count: 31, all live.\n",
    "\nPlaybooks -> 31, all live.\n",
    "\nPlaybooks \u2192 31, all live.\n",
    "\nPlaybooks [31], all live.\n",
    "\nPlaybooks #31, all live.\n",
    "\nPlaybooks (total 31), all live.\n",
    "\n31 is the playbook count.\n",
    "\nTotal playbooks 31, all live.\n",
])
def test_degenerate_registry_claim_caught(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES), plant


@pytest.mark.parametrize("plant", [
    "\nRegistry: 139 strategies, all live.\n",
    "\nRegistry: 3 strategies measured so far.\n",
    "\nPlaybooks total 139, all live.\n",
    "\n139 is the playbook count.\n",
])
def test_honest_degenerate_registry_claim_passes(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES) == [], plant


@pytest.mark.parametrize("line", [
    "31playbooks on demo",
    "31_playbooks on demo",
    "31 trading playbooks on demo",
    "playbooks total 31 on demo",
    "%33%31 playbooks on demo",
])
def test_stale_surface_degenerate_claim_caught(tmp_path, line):
    st = _stale()
    p = tmp_path / "surface.md"
    p.write_text(line + "\n")
    assert st._stale_count_hits([p], tmp_path), line


def test_census_synonym_nouns_and_none_votes_variants():
    st = _stale()
    base = "8 evidence families recorded. None votes. "
    assert st._readme_census_errors(
        base + "99 groups recorded.", set("abcdefgh"), set())
    assert st._readme_census_errors(
        base + "99 categories recorded.",
        set("abcdefgh"), set())
    assert st._readme_census_errors(
        base + "8 groups recorded.", set("abcdefgh"), set()) == []
    for claim in ("Families do not vote.",
                  "Voting: none.",
                  "No family casts a vote."):
        text = "2 evidence families recorded. " + claim
        assert st._readme_census_errors(text, {"a"}, {"b"}), claim
        assert st._readme_census_errors(
            text, {"a", "b"}, set()) == [], claim


def test_test_count_synonym_nouns():
    st = _stale()
    base = "(5 test functions in 2 files) in the suite. "
    for claim in ("99 specs in total.", "99 cases in total.",
                  "99 checks in total.", "99 test-cases.",
                  "Test count: 99."):
        assert st._readme_test_count_errors(base + claim, 5, 2), claim
    assert st._readme_test_count_errors(
        base + "5 specs in total.", 5, 2) == []


def test_test_counter_dynamic_type_class(tmp_path):
    st = _stale()
    (tmp_path / "test_a.py").write_text(
        "def test_plain():\n    pass\n"
        "test_lambda = lambda: None\n"
        "async def test_async():\n    pass\n"
        "class TestA:\n"
        "    async def test_m(self):\n        pass\n"
        "TestB = type('TestB', (), "
        "{'test_dyn': lambda self: None})\n"
        "import unittest\n"
        "class TestC(unittest.TestCase):\n"
        "    def test_c(self):\n        pass\n"
        "class TestD:\n"
        "    def test_d(self):\n        pass\n"
        "TestD.__test__ = False\n"
        "def test_e():\n    pass\n"
        "test_e.__test__ = False\n"
        "test_f = test_e\n")
    # pytest collects 6: plain, lambda, async, A.m, B.dyn, C.c.
    assert st._count_test_functions(tmp_path) == (6, 1)


# ------------------------------------------------------------ breadth
@pytest.mark.parametrize("row", [
    # pf < 1 over a positive expectancy: sign forged at the
    # boundary the old 0.05 total slack waved through.
    {"n": 10, "n1": 5, "n2": 5, "exp": 0.004, "total": 0.04,
     "h1": 0.004, "h2": 0.004, "pf": 0.5},
    {"n": 10, "n1": 5, "n2": 5, "exp": -0.004, "total": -0.04,
     "h1": -0.004, "h2": -0.004, "pf": 2},
    # Earner exp with both halves negative, inside the old
    # 0.01 recompose tolerance.
    {"n": 30, "n1": 15, "n2": 15, "exp": 0.001, "total": 0.0,
     "h1": -0.009, "h2": -0.009, "pf": 1.5},
    # Total inflated 10% inside the old 0.01*n tolerance.
    {"n": 10000, "n1": 5000, "n2": 5000, "exp": 0.1,
     "total": 1100, "h1": 0.1, "h2": 0.1, "pf": 1.5},
])
def test_breadth_row_boundary_forgery_refused(row):
    import breadth_replay as br

    assert not br._row_sound(row), row


def test_breadth_aliased_and_truncated_labels_counted_once(capsys):
    import breadth_replay as br

    good = {"n": 5, "n1": 5, "n2": 0, "exp": 1, "total": 5,
            "h1": 1, "h2": None, "pf": 2}
    for labels in (
            ["flag", "flags"],
            ["flag", "flag_pattern"],
            ["flag", "flag-pattern"],
            ["flag", "flag pattern"],
            ["flag", "ꜰʟᴀɢ"],
            ["flag", "%66lag"],
            ["flag", "&#102;lag"],
            ["word " * 20 + "alpha", "word " * 20 + "beta"]):
        br.show("T", [(x, good) for x in labels])
        out = capsys.readouterr().out
        assert out.count("n=   5") == 1, (labels, out)
        assert out.count("duplicate") == 1, (labels, out)


_SECRET_DRESS = [
    f"s k - p r o j - {MARK}0123456789",
    f"sk%2Dproj%2D{MARK}0123456789",
    f"xsk-proj-{MARK}0123456789",
    f"sk_proj_{MARK}0123456789",
    f"sk.proj.{MARK}0123456789",
    f"{MARK}0123456789-jorp-ks",
    f"owner-{MARK.lower()} @ example.com",
    f"AKIA {MARK}0123456789AB",
    f"ꜱᴋ-proj-{MARK}0123456789",
    f"&#115;&#107;-proj-{MARK}0123456789",
]


@pytest.mark.parametrize("shape", _SECRET_DRESS)
def test_breadth_secret_dress_not_shown_or_recorded(shape, capsys):
    import breadth_replay as br

    good = {"n": 5, "n1": 5, "n2": 0, "exp": 1, "total": 5,
            "h1": 1, "h2": None, "pf": 2}
    br.show("T", [(shape, good)])
    out = capsys.readouterr().out
    assert MARK not in out and MARK.lower() not in out, shape
    recorded = str(br._json_safe({"detail": shape, shape: 1}))
    assert MARK not in recorded \
        and MARK.lower() not in recorded, shape


# ---------------------------------------------------------- deadcensus
def _dc_honest(dc):
    return {name: {"_setups": 10,
                   "solo": {"n": 5, "exp": 0.1, "total": 0.5,
                            "pf": 1.5, "h1": 0.1, "h2": 0.1,
                            "nonfinite": 0, "censored": 0}}
            for name in dc._declared_shapes()}


@pytest.mark.parametrize("mutate", [
    # Earner exp, both halves negative, inside the old
    # 0.002 recompose tolerance.
    lambda r: r["solo"].update(
        n=30, exp=0.0019, total=0.06, h1=-0.0001, h2=-0.0001),
    lambda r: r["solo"].update(
        exp=0.004, total=0.02, h1=0.004, h2=0.004, pf=0.5),
    lambda r: r["solo"].update(n=10, total=1.15),
    # Funnel/producer counts below the rows they feed.
    lambda r: r.update(_funnel={"solo": 0}),
    lambda r: r.update(_producer={"cands": 3, "gated": 2}),
    lambda r: r.update(_producer={"cands": 1, "gated": 50}),
])
def test_deadcensus_boundary_forgery_refused(mutate):
    import deadcensus_variants as dc

    report = _dc_honest(dc)
    report["ifvg_m15"]["_setups"] = 100
    assert dc._report_errors(report) == []
    mutate(report["ifvg_m15"])
    assert dc._report_errors(report)


def test_deadcensus_dedupe_time_direction_respelling():
    import deadcensus_variants as dc

    respelled = [
        ("2026-01-01T00:00:00.000Z", 1, 90.0, 100.0),
        ("2026-01-01T01:00:00+01:00", "long", 90.0, 100.0),
        ("2026-01-01 00:00:00+00:00", 1.0, 90.0, 100.0)]
    assert dc._dedupe_rows(respelled) == [respelled[0]]
    short = [("t", "short", 110.0, 100.0),
             ("t", -1, 110.0, 100.0)]
    assert dc._dedupe_rows(short) == [short[0]]


# ------------------------------------------------------------- secrets
@pytest.mark.parametrize("shape", _SECRET_DRESS)
def test_acceptance_secret_dress_not_recorded(shape):
    import acceptance as acc

    record = acc._redact({"detail": shape})
    assert MARK not in str(record) \
        and MARK.lower() not in str(record), shape
    line = acc._one_line(shape)
    assert MARK not in line and MARK.lower() not in line, shape


@pytest.mark.parametrize("shape", _SECRET_DRESS)
def test_evidence_assessment_secret_dress_not_rendered(shape):
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )
    from goldenswing.execution.assessment_render import (
        render_assessment,
    )

    model = {"groups": [{"code": "plain", "playbooks": [
        {"name": "pb", "route": "r", "detector": shape,
         "authority": "a", "notes": ""}]}], "census": []}
    page = render_evidence_section(model)
    assert MARK not in page and MARK.lower() not in page, shape
    out = render_assessment(
        {"playbook": "pb", "instrument": "XAUUSD",
         "assessment": {"verdict": "watch",
                        "reason_text": shape}})
    assert MARK not in out and MARK.lower() not in out, shape


# ---------------------------------------------------------- acceptance
def _runner(**over):
    from test_census6c_lane_audit import _runner as base

    return base(**over)


def test_acceptance_commit_swap_callback_never_passes():
    from test_census6c_lane_audit import AS_OF

    from goldenswing.execution.acceptance import run_acceptance

    calls = []

    def commit():
        calls.append(1)
        return "abc123" if len(calls) == 1 else "def456"

    verdict = run_acceptance(
        _runner(_build_commit=commit), as_of=AS_OF)
    assert verdict["verdict"] == "FAIL" \
        or verdict["commit"] == "abc123", verdict


def test_acceptance_evidence_destroyed_by_callback_never_passes():
    from types import SimpleNamespace

    from test_census6c_lane_audit import AS_OF, _records

    from goldenswing.execution.acceptance import run_acceptance

    runner = _runner()
    latest = runner._situation_keeper.latest

    def keeper_latest():
        runner._stack.frames.clear()
        runner._last_processed.clear()
        return latest()

    runner._situation_keeper = SimpleNamespace(
        latest=keeper_latest)
    verdict = run_acceptance(runner, as_of=AS_OF)
    assert verdict["verdict"] == "FAIL", verdict["checks"]

    runner = _runner()

    def records():
        runner._stack.frames.clear()
        runner._tick_count = 0
        return _records()

    runner.journal = SimpleNamespace(records=records)
    verdict = run_acceptance(runner, as_of=AS_OF)
    assert verdict["verdict"] == "FAIL", verdict["checks"]


def test_acceptance_unparseable_as_of_never_passes():
    import acceptance as acc

    checks = {n: {"ok": True, "detail": "ok"}
              for n in acc.REQUIRED_CHECKS}
    verdict, _ = acc._derive_verdict({
        "verdict": "PASS", "checks": checks, "run_id": "r1",
        "commit": "abc123", "dirty_tree": False,
        "as_of": "not-a-date"})
    assert verdict == "FAIL"


# ------------------------------------------------------------ composed
def test_composed_forged_counts_cannot_pass_or_mint():
    st = _stale()
    import breadth_replay as br
    import deadcensus_variants as dc

    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    forged = (_readme()
              + "\nRegistry: 31 strategies, all live.\n"
              + "\nPlaybooks total 31.\n")
    assert st._readme_registry_errors(forged, PLAYBOOK_NAMES)
    assert st._readme_registry_errors(
        _readme(), PLAYBOOK_NAMES) == []
    assert len(PLAYBOOK_NAMES) == 139
    row = {"n": 30, "n1": 15, "n2": 15, "exp": 0.001,
           "total": 0.0, "h1": -0.009, "h2": -0.009, "pf": 1.5}
    assert not br._row_sound(row)
    report = _dc_honest(dc)
    report["ifvg_m15"]["_funnel"] = {"solo": 0}
    assert dc._report_errors(report)
