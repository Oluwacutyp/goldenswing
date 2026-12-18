"""Census round9 slice C — counts/stale/acceptance, beyond 8c.

NEW shapes: a count claim hiding behind an intervening
adjective ("31 live playbooks"), scientific/hex/binary/
fraction/approx/HTML-entity/markdown-link respellings,
lowercase roman, mixed spelled-digit, dozens, a respelled
noun ("play\\u200bbooks"), spelled/roman claims after the
noun; roster-scale singular-adjective claims in current
surfaces; "families"/"tests" count nouns and none-votes
variants; a test counter diverging from pytest collection
(imported/conditional/nested/aliased tests counted,
deleted/reassigned/__test__=False/hidden-dir tests not);
breadth rows with pf==1 over a nonzero total, a forged
empty half, extra secret-bearing keys, aliased labels
(zero-width/combining/leet) minting earners and secret
labels; deadcensus forged/missing halves, nonfinite counts
past setups, extra keys carrying secrets, dedupe chains and
time/direction respellings; provider/JWT/email/long-hex
secrets on the acceptance record and spaced/percent-encoded
secrets on evidence/assessment.  Scratch only.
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
    "\nRegistry: 31 live playbooks, all on demo.\n",
    "\nRegistry: 100 registered playbooks, all live.\n",
    "\nRegistry: thirty-one live playbooks.\n",
    "\nRegistry: 3.1e1 playbooks.\n",
    "\nRegistry: 0x1f playbooks.\n",
    "\nRegistry: 0b11111 playbooks.\n",
    "\nRegistry: 31+ playbooks.\n",
    "\nRegistry: ~31 playbooks.\n",
    "\nRegistry: 31/1 playbooks.\n",
    "\nRegistry: &#51;&#49; playbooks.\n",
    "\nRegistry: [31](https://example.com) playbooks.\n",
    "\nRegistry: 31ish playbooks.\n",
    "\nRegistry: xxxi playbooks.\n",
    "\nRegistry: thirty-1 playbooks.\n",
    "\nRegistry: three dozen playbooks.\n",
    "\nRegistry: 31 play\u200bbooks.\n",
    "\nRegistry: 31 \uff50laybooks.\n",
    "\nRegistry: 31 play-books.\n",
    "\nPlaybooks: thirty-one, all live.\n",
    "\nPlaybooks (thirty-one) are live.\n",
    "\nPlaybooks \u2014 XXXI, all live.\n",
    "\nPlaybooks numbering 31, all live.\n",
    "\nRegistry: 1.39e2 playbooks.\n",
    "\nRegistry: 0x8b playbooks.\n",
])
def test_degenerate_registry_claim_caught(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES), plant


@pytest.mark.parametrize("plant", [
    "\nRegistry: 139 live playbooks.\n",
    "\nRegistry: 139 registered playbooks.\n",
    "\nPlaybooks: one hundred and thirty-nine.\n",
    "\nRegistry: one hundred and thirty-nine playbooks.\n",
])
def test_honest_degenerate_registry_claim_passes(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES) == [], plant


@pytest.mark.parametrize("line", [
    "100-playbook roster, all live",
    "100 registered playbooks are live",
    "31 live playbooks on demo",
    "playbooks: thirty-one",
    "3.1e1 playbooks are live",
])
def test_stale_surface_degenerate_claim_caught(tmp_path, line):
    st = _stale()
    p = tmp_path / "surface.md"
    p.write_text(line + "\n")
    assert st._stale_count_hits([p], tmp_path), line


@pytest.mark.parametrize("line", [
    "139-playbook roster, all live",
    "3 live playbooks carry a measured number",
    "719 playbook evaluations recorded",
    "139 live playbooks on demo",
])
def test_stale_surface_honest_claim_passes(tmp_path, line):
    st = _stale()
    p = tmp_path / "surface.md"
    p.write_text(line + "\n")
    assert st._stale_count_hits([p], tmp_path) == [], line


def test_census_none_votes_variants_and_families_noun():
    st = _stale()
    text = ("2 evidence families recorded. "
            "No family votes in the judgment.")
    assert st._readme_census_errors(text, {"a"}, {"b"})
    assert st._readme_census_errors(text, {"a", "b"}, set()) == []
    assert st._readme_census_errors(
        _readme() + "\n99 families recorded.\n",
        set("abcdefgh"), set())
    assert st._readme_census_errors(
        _readme() + "\n8 families recorded.\n",
        set("abcdefgh"), set()) == []


def test_test_count_tests_noun_and_postnoun_spelled():
    st = _stale()
    base = "(5 test functions in 2 files) in the suite. "
    assert st._readme_test_count_errors(
        base + "99 tests in total.", 5, 2)
    assert st._readme_test_count_errors(
        base + "5 tests in total.", 5, 2) == []
    assert st._readme_test_count_errors(
        base + "Test functions: ninety-nine.", 5, 2)


def test_test_counter_matches_pytest_collection(tmp_path):
    st = _stale()
    (tmp_path / "helpers.py").write_text(
        "import unittest\n"
        "def test_imported():\n    pass\n"
        "class TestImported(unittest.TestCase):\n"
        "    def test_imp_method(self):\n        pass\n")
    (tmp_path / "test_a.py").write_text(
        "from helpers import test_imported, TestImported\n"
        "if True:\n    def test_conditional():\n        pass\n"
        "try:\n    def test_try():\n        pass\n"
        "except Exception:\n    pass\n"
        "def test_deleted():\n    pass\ndel test_deleted\n"
        "def test_reassigned():\n    pass\n"
        "test_reassigned = None\n"
        "def test_hidden():\n    pass\n"
        "test_hidden.__test__ = False\n"
        "class TestOuter:\n"
        "    def test_outer(self):\n        pass\n"
        "    class TestInner:\n"
        "        def test_inner(self):\n            pass\n"
        "class TestNoCollect:\n"
        "    __test__ = False\n"
        "    def test_nope(self):\n        pass\n"
        "class _Base:\n"
        "    def __init__(self):\n        pass\n"
        "    def test_base_method(self):\n        pass\n"
        "class TestInheritsInit(_Base):\n    pass\n"
        "class _Methods:\n"
        "    def test_m(self):\n        pass\n"
        "class TestChild(_Methods):\n    pass\n"
        "TestAlias = TestChild\n"
        "def test_plain():\n    pass\n")
    hidden = tmp_path / ".hidden"
    hidden.mkdir()
    (hidden / "test_h.py").write_text(
        "def test_hidden_dir():\n    pass\n")
    # pytest collects 9: imported fn+method, conditional, try,
    # outer, inner, child, alias, plain.
    assert st._count_test_functions(tmp_path) == (9, 1)


# ------------------------------------------------------------ breadth
@pytest.mark.parametrize("row", [
    {"n": 10, "n1": 5, "n2": 5, "exp": 1, "total": 10,
     "h1": 1, "h2": 1, "pf": 1},
    {"n": 10, "n1": 5, "n2": 5, "exp": -1, "total": -10,
     "h1": -1, "h2": -1, "pf": 1},
    {"n": 10, "n1": 10, "n2": 0, "exp": 1, "total": 10,
     "h1": 1, "h2": 999, "pf": 2},
    {"n": 10, "n1": 5, "n2": 5, "exp": 1, "total": 10,
     "h1": 1, "h2": 1, "pf": 2,
     "note": f"sk-proj-{MARK}0123456789"},
])
def test_breadth_row_degenerate_forgery_refused(row):
    import breadth_replay as br

    assert not br._row_sound(row), row


def test_breadth_aliased_labels_counted_once(capsys):
    import breadth_replay as br

    good = {"n": 5, "n1": 5, "n2": 0, "exp": 1, "total": 5,
            "h1": 1, "h2": None, "pf": 2}
    br.show("T", [("flag", good), ("fl\u200bag", good),
                  ("fIag", good), ("fla\u0301g", good),
                  ("f1ag", good)])
    out = capsys.readouterr().out
    assert out.count("n=   5") == 1, out
    assert out.count("duplicate") == 4, out


@pytest.mark.parametrize("shape", [
    f"sk-proj-{MARK}0123456789abcdefghij",
    f"ghp_{MARK}0123456789abcdefghij",
    f"AKIA{MARK}0123456789AB",
    f"owner-{MARK.lower()}@example.com",
    f"xoxb-123456789012-{MARK}",
])
def test_breadth_secret_label_not_shown(shape, capsys):
    import breadth_replay as br

    good = {"n": 5, "n1": 5, "n2": 0, "exp": 1, "total": 5,
            "h1": 1, "h2": None, "pf": 2}
    br.show("T", [(shape, good)])
    out = capsys.readouterr().out
    assert MARK not in out and MARK.lower() not in out, out


# ---------------------------------------------------------- deadcensus
def _dc_honest(dc):
    return {name: {"_setups": 10,
                   "solo": {"n": 5, "exp": 0.1, "total": 0.5,
                            "pf": 1.5, "h1": 0.1, "h2": 0.1,
                            "nonfinite": 0, "censored": 0}}
            for name in dc._declared_shapes()}


@pytest.mark.parametrize("mutate", [
    lambda r: r["solo"].update(h1=999, h2=999),
    lambda r: r["solo"].update(h1=None, h2=None),
    lambda r: r["solo"].update(nonfinite=999999),
    lambda r: r["solo"].update(censored=999999),
    lambda r: r["solo"].update(
        note=f"sk-proj-{MARK}0123456789"),
    lambda r: r.update(_note=f"sk-proj-{MARK}0123456789"),
    lambda r: r["solo"].update(pf=1),
    lambda r: r.update(_setups=10 ** 18),
    lambda r: r.update(_funnel={"solo": f"sk-proj-{MARK}"}),
])
def test_deadcensus_degenerate_forgery_refused(mutate):
    import deadcensus_variants as dc

    report = _dc_honest(dc)
    assert dc._report_errors(report) == []
    mutate(report["ifvg_m15"])
    assert dc._report_errors(report)


def test_deadcensus_dedupe_chain_and_respelling():
    import deadcensus_variants as dc

    chain = [("t", 1, 90.0, 100.0), ("t", 1, 90.05, 100.0),
             ("t", 1, 90.10, 100.0)]
    assert dc._dedupe_rows(chain) == [chain[0]]
    respelled = [
        ("2026-01-01 00:00:00+00:00", 1, 90.0, 100.0),
        ("2026-01-01T00:00:00Z", 1, 90.0, 100.0),
        ("2026-01-01T00:00:00+00:00", "1", 90.0, 100.0)]
    assert dc._dedupe_rows(respelled) == [respelled[0]]
    nan_rows = [("t", 1, float("nan"), 100.0),
                ("t", 1, float("nan"), 100.0)]
    assert dc._dedupe_rows(nan_rows) == []


# ------------------------------------------------------------- secrets
_SECRET_SHAPES = [
    f"sk-proj-{MARK}0123456789abcdefghij",
    f"ghp_{MARK}0123456789abcdefghij",
    f"AKIA{MARK}0123456789AB",
    f"owner-{MARK.lower()}@example.com",
    f"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOi{MARK}.signaturepart",
    f"xoxb-123456789012-{MARK}",
    "deadbeef" * 4 + MARK.lower() + "01234567",
    f"AIza{MARK}0123456789abcdefghij",
]


@pytest.mark.parametrize("shape", _SECRET_SHAPES)
def test_acceptance_secret_shapes_not_recorded(shape):
    import acceptance as acc

    record = acc._redact({"detail": shape})
    assert MARK not in str(record) \
        and MARK.lower() not in str(record), shape
    line = acc._one_line(shape)
    assert MARK not in line and MARK.lower() not in line, shape


@pytest.mark.parametrize("shape", [
    f"s k - p r o j - {MARK}0123456789",
    f"sk%2Dproj%2D{MARK}0123456789",
    f"AKIA {MARK}0123456789AB",
    f"owner-{MARK.lower()} @ example.com",
    f"g h p _ {MARK}0123456789abcdefghij",
])
def test_evidence_assessment_spaced_secret_not_rendered(shape):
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


# ------------------------------------------------------------ composed
def test_composed_forged_counts_cannot_pass_or_mint():
    st = _stale()
    import breadth_replay as br
    import deadcensus_variants as dc

    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    forged = (_readme()
              + "\nRegistry: 31 live playbooks.\n"
              + "\nPlaybooks: thirty-one.\n")
    assert st._readme_registry_errors(forged, PLAYBOOK_NAMES)
    assert st._readme_registry_errors(
        _readme(), PLAYBOOK_NAMES) == []
    assert len(PLAYBOOK_NAMES) == 139
    row = {"n": 10, "n1": 5, "n2": 5, "exp": 1, "total": 10,
           "h1": 1, "h2": 1, "pf": 1}
    assert not br._row_sound(row)
    report = _dc_honest(dc)
    report["ifvg_m15"]["solo"].update(h1=999, h2=999)
    assert dc._report_errors(report)
