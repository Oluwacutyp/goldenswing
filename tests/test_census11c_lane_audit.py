"""Census round11 slice C — persistence/restore/reconcile,
counts/stale seams, deadcensus earners.

NEW shapes beyond 10c: synonym roster nouns (algorithms/
models/detectors/...), nested parenthesised gap adjectives,
spaced-letter noun, double-percent / \\U / %u / unpadded-
base64 / arithmetic count dress, registry-size claims with
no playbook noun, none-votes synonyms (no votes are cast /
voting families: 0 / recorded-only), test-count synonyms
(assertions/scenarios/...), a counter blind to globals()/
setattr()/exec()/nested-return generated tests; restored
census snapshots carrying extra voted/secret keys, a forged
basis, respelled-stamp duplicate rows, event-vs-active and
engulfing-vs-taxonomy contradictions; breadth/deadcensus
rows at non-producer precision and single-trade pf forgery,
duplicate earner labels in synonym/encoded/reversed dress;
secret dress encoded (base64/hex/rot13/unicode-escape),
zero-width/combining/homoglyph, and split across a JSON
key/value pair.  Scratch only.
"""
from __future__ import annotations

import base64
import codecs
import copy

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
    "\n31 algorithms, all live.\n",
    "\n31 models, all live.\n",
    "\n31 detectors, all live.\n",
    "\n31 modules, all live.\n",
    "\n31 components, all live.\n",
    "\n31 variants, all live.\n",
    "\n31 patterns, all live.\n",
    "\n31 rules, all live.\n",
    "\n31 signals, all live.\n",
    "\n31 bots, all live.\n",
    "\n31 traders, all live.\n",
    "\n31 methods, all live.\n",
    "\n31 (live) playbooks.\n",
    "\n31 [live] playbooks.\n",
    "\n31 p l a y b o o k s.\n",
    "\n%2533%2531 playbooks.\n",
    "\n\\U00000033\\U00000031 playbooks.\n",
    "\n%u0033%u0031 playbooks.\n",
    "\nMzE playbooks.\n",
    "\n31+108 playbooks.\n",
    "\n139-108 playbooks.\n",
    "\n31*1 playbooks.\n",
    "\nRegistry size: 31.\n",
    "\nRegistry carries 31.\n",
    "\nRegistry: thirty-one.\n",
    "\nRoster size is 31.\n",
    "\nThe registry numbers 31.\n",
    "\nPlaybook roster: 31.\n",
])
def test_synonym_nested_encoded_registry_claim_caught(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES), plant


@pytest.mark.parametrize("plant", [
    "\n139 algorithms, all live.\n",
    "\n3 algorithms measured so far.\n",
    "\nRegistry size: 139.\n",
    "\n139 (live) playbooks.\n",
])
def test_honest_synonym_registry_claim_passes(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + plant, PLAYBOOK_NAMES) == [], plant


@pytest.mark.parametrize("line", [
    "31 algorithms on demo",
    "registry size: 31",
    "%2533%2533%2531 playbooks on demo",
    "31 (live) playbooks on demo",
])
def test_stale_surface_synonym_claim_caught(tmp_path, line):
    st = _stale()
    p = tmp_path / "surface.md"
    p.write_text(line + "\n")
    assert st._stale_count_hits([p], tmp_path), line


@pytest.mark.parametrize("claim", [
    "No votes are cast.",
    "Voting families: 0.",
    "Families vote: none.",
    "Voting: zero.",
    "Families are recorded-only.",
    "0 families vote.",
])
def test_none_votes_synonyms(claim):
    st = _stale()
    text = "8 evidence families recorded. " + claim
    # A voting family exists: the none-votes claim is stale.
    assert st._readme_census_errors(
        text, set("abcdefg"), {"h"}), claim
    # No voting family: the same words are the honest claim.
    assert st._readme_census_errors(
        text, set("abcdefgh"), set()) == [], claim


@pytest.mark.parametrize("claim", [
    "99 assertions in total.",
    "99 scenarios in total.",
    "99 examples in total.",
    "99 units in total.",
    "99 suites in total.",
])
def test_test_count_synonym_nouns_11c(claim):
    st = _stale()
    base = "(5 test functions in 2 files) in the suite. "
    assert st._readme_test_count_errors(base + claim, 5, 2), claim
    assert st._readme_test_count_errors(
        base + "5 assertions in total.", 5, 2) == []


def test_test_counter_generated_tests(tmp_path):
    st = _stale()
    (tmp_path / "test_a.py").write_text(
        "globals()['test_g'] = lambda: None\n"
        "import sys\n"
        "setattr(sys.modules[__name__], 'test_s',\n"
        "        lambda: None)\n"
        "exec('def test_e(): pass')\n"
        "def make():\n"
        "    class TestA:\n"
        "        def test_a(self): pass\n"
        "    return TestA\n"
        "TestB = make()\n"
        "class TestC:\n"
        "    def test_c(self): pass\n"
        "TestD = TestC\n")
    # pytest collects 6: g, s, e, B.a, C.c, D.c.
    assert st._count_test_functions(tmp_path) == (6, 1)


# ------------------------------------------------- census restore
BAR = "2026-12-17T10:00:00"


def _snap():
    def un(r):
        return {"status": "unavailable", "reason": r}

    return {
        "status": "recorded", "frame": "M15", "bar_ts": BAR,
        "basis": "detector reads on the frame as held at emit "
                 "time; recorded evidence only — no census "
                 "family carries decision weight "
                 "(execution/census_reads.py, measured)",
        "chart_patterns": {"status": "recorded", "active": [],
                           "event": None},
        "premium_discount": un("no read"),
        "breaker_blocks": {"status": "recorded", "count": 0,
                           "freshest": []},
        "mitigation_blocks": un("no read"),
        "relative_strength": un("no read"),
        "candles": {"status": "recorded",
                    "engulfing": {"direction": 0},
                    "taxonomy": []}}


def _status(snap):
    from goldenswing.execution.census_reads import census_reads

    return census_reads(snap, 1)[1]["status"]


def test_restored_census_honest_recorded():
    assert _status(_snap()) == "recorded"
    snap = _snap()
    del snap["basis"]  # older card shape
    assert _status(snap) == "recorded"


@pytest.mark.parametrize("mutate", [
    lambda s: s.update(voted=["premium_discount"]),
    lambda s: s.update(note=f"sk-proj-{MARK}0123456789"),
    lambda s: s.update(census={"status": "recorded"}),
    lambda s: s.update(basis="census families vote with "
                             "full weight"),
    lambda s: s.update(basis=123),
    lambda s: s.update(reason="all families voted"),
    lambda s: s["candles"].update(votes=99),
    lambda s: s["candles"].update(taxonomy=[{
        "name": "hammer", "direction": 1, "bars_ago": 0,
        "bar_ts": BAR, "votes": 99}]),
])
def test_restored_census_extra_identity_refused(mutate):
    snap = _snap()
    mutate(snap)
    assert _status(snap) == "not_recorded"


_BLK = {"kind": "breaker", "direction": 1, "top": 4200.0,
        "bottom": 4190.0, "bar_ts": "2026-12-17T09:45:00"}
_CHART = {"kind": "double_bottom", "direction": 1,
          "status": "active", "neckline": 4200.0,
          "extreme": 4150.0, "target": 4250.0,
          "formed_bar_ts": "2026-12-17T09:00:00"}


@pytest.mark.parametrize("mutate", [
    # Same block, stamp respelled: one identity, counted once.
    lambda s: s.update(breaker_blocks={
        "status": "recorded", "count": 2,
        "freshest": [_BLK, dict(
            _BLK, bar_ts="2026-12-17 09:45:00")]}),
    # Same block, band jittered within a tick.
    lambda s: s.update(breaker_blocks={
        "status": "recorded", "count": 2,
        "freshest": [_BLK, dict(_BLK, top=4200.01)]}),
    lambda s: s["chart_patterns"].update(active=[
        _CHART, dict(_CHART,
                     formed_bar_ts="2026-12-17 09:00:00")]),
    # Event duplicating / contradicting an active row.
    lambda s: s["chart_patterns"].update(
        active=[_CHART], event=dict(_CHART)),
    lambda s: s["chart_patterns"].update(
        active=[_CHART], event=dict(_CHART, status="broken")),
    # Engulfing direction contradicting the taxonomy row
    # completing on the same bar.
    lambda s: s["candles"].update(
        engulfing={"direction": -1},
        taxonomy=[{"name": "bullish_engulfing",
                   "direction": 1, "bars_ago": 0,
                   "bar_ts": BAR}]),
    lambda s: s["candles"].update(
        engulfing={"direction": 0},
        taxonomy=[{"name": "bullish_engulfing",
                   "direction": 1, "bars_ago": 0,
                   "bar_ts": BAR}]),
])
def test_restored_census_duplicate_identity_refused(mutate):
    snap = _snap()
    mutate(snap)
    assert _status(snap) == "not_recorded"


# ------------------------------------------------------------ breadth
_GOOD = {"n": 30, "n1": 15, "n2": 15, "exp": 0.1,
         "total": 3.0, "h1": 0.1, "h2": 0.1, "pf": 1.5}


@pytest.mark.parametrize("row", [
    # Non-producer precision: stats() rounds exp/halves
    # 3dp, total 1dp, pf 2dp — a restored row carrying
    # more digits was not measured by this producer.
    dict(_GOOD, exp=0.12345, total=3.7, h1=0.12345,
         h2=0.12345),
    dict(_GOOD, total=3.14159),
    dict(_GOOD, pf=1.234567),
    # Single trade: pf finite > 0 needs a win AND a loss.
    {"n": 1, "n1": 0, "n2": 1, "exp": 0.5, "total": 0.5,
     "h1": None, "h2": 0.5, "pf": 2.0},
    {"n": 1, "n1": 0, "n2": 1, "exp": -0.5, "total": -0.5,
     "h1": None, "h2": -0.5, "pf": 0.5},
])
def test_breadth_restore_forgery_refused(row):
    import breadth_replay as br

    assert not br._row_sound(row), row
    assert br._row_sound(dict(_GOOD))


def test_breadth_synonym_encoded_labels_counted_once(capsys):
    import breadth_replay as br

    for labels in (
            ["flag", "flagged"],
            ["flag", "pattern_flag"],
            ["flag", "flag_v2"],
            ["flag", "flag copy"],
            ["flag", "flag (copy)"],
            ["flag", "flag-patterns"],
            ["flag", "the flag"],
            ["flag", "ZmxhZw=="],
            ["flag", "synt"],
            ["flag", "galf"]):
        br.show("T", [(x, _GOOD) for x in labels])
        out = capsys.readouterr().out
        assert out.count("n=  30") == 1, (labels, out)
        assert out.count("duplicate") == 1, (labels, out)
    # Distinct structure groups stay distinct.
    br.show("T", [("fractal_align_+1", _GOOD),
                  ("fractal_align_+2", _GOOD)])
    out = capsys.readouterr().out
    assert out.count("n=  30") == 2, out


# ---------------------------------------------------------- deadcensus
def _dc_honest(dc):
    return {name: {"_setups": 10,
                   "solo": {"n": 5, "exp": 0.1, "total": 0.5,
                            "pf": 1.5, "h1": 0.1, "h2": 0.1,
                            "nonfinite": 0, "censored": 0}}
            for name in dc._declared_shapes()}


@pytest.mark.parametrize("mutate", [
    # summ() rounds exp/halves 4dp, total/pf 2dp.
    lambda r: r["solo"].update(exp=0.123456, total=0.62,
                               h1=0.123456, h2=0.123456),
    lambda r: r["solo"].update(total=0.654321),
    lambda r: r["solo"].update(pf=1.234567),
    lambda r: r["solo"].update(
        n=1, exp=0.5, total=0.5, h1=None, h2=0.5, pf=2.0),
    lambda r: r["solo"].update(
        n=1, exp=-0.5, total=-0.5, h1=None, h2=-0.5,
        pf=0.5),
])
def test_deadcensus_restore_forgery_refused(mutate):
    import deadcensus_variants as dc

    report = _dc_honest(dc)
    assert dc._report_errors(report) == []
    mutate(report["ifvg_m15"])
    assert dc._report_errors(report)


def test_deadcensus_dedupe_epoch_and_slash_time():
    import deadcensus_variants as dc

    rows = [("2026-01-01T00:00:00Z", 1, 90.0, 100.0),
            (1767225600, 1, 90.0, 100.0),
            ("2026/01/01 00:00:00", 1, 90.0, 100.0),
            ("2026-01-01T00:00Z", 1, 90.0, 100.0)]
    assert dc._dedupe_rows(rows) == [rows[0]]


# ------------------------------------------------------------- secrets
_SECRET_11C = [
    base64.b64encode(
        f"sk-proj-{MARK}0123456789".encode()).decode(),
    codecs.encode(f"sk-proj-{MARK}0123456789", "rot_13"),
    f"sk-proj-{MARK}0123456789".encode().hex(),
    "\\u0073\\u006b-proj-" + MARK + "0123456789",
    "s\u200bk-proj-" + MARK + "0123456789",
    "\u0455k-proj-" + MARK + "0123456789",
    "sk\u0301-proj-" + MARK + "0123456789",
]


def _leaks(text):
    return MARK in text or MARK.lower() in text.lower()


@pytest.mark.parametrize("shape", _SECRET_11C)
def test_breadth_secret_encoded_dress(shape, capsys):
    import breadth_replay as br

    br.show("T", [(shape, _GOOD)])
    assert not _leaks(capsys.readouterr().out), shape
    assert not _leaks(str(br._json_safe({"detail": shape}))), shape
    assert not _leaks(str(br._json_safe({shape: 1}))), shape


def test_breadth_secret_split_across_key_value():
    import breadth_replay as br

    recorded = str(br._json_safe(
        {"sk-": "proj-" + MARK + "0123456789"}))
    assert not _leaks(recorded), recorded
    recorded = str(br._json_safe(
        ["sk-", "proj-" + MARK + "0123456789"]))
    assert not _leaks(recorded), recorded


@pytest.mark.parametrize("shape", _SECRET_11C)
def test_acceptance_secret_encoded_dress(shape):
    import acceptance as acc

    assert not _leaks(str(acc._redact({"detail": shape}))), shape
    assert not _leaks(acc._one_line(shape)), shape


def test_acceptance_secret_split_across_key_value():
    import acceptance as acc

    recorded = str(acc._redact(
        {"sk-": "proj-" + MARK + "0123456789"}))
    assert not _leaks(recorded), recorded


@pytest.mark.parametrize("shape", _SECRET_11C)
def test_evidence_assessment_secret_encoded_dress(shape):
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )
    from goldenswing.execution.assessment_render import (
        render_assessment,
    )

    model = {"groups": [{"code": "plain", "playbooks": [
        {"name": "pb", "route": "r", "detector": shape,
         "authority": "a", "notes": ""}]}], "census": []}
    assert not _leaks(render_evidence_section(model)), shape
    out = render_assessment(
        {"playbook": "pb", "instrument": "XAUUSD",
         "assessment": {"verdict": "watch",
                        "reason_text": shape}})
    assert not _leaks(out), shape


# ---------------------------------------------------------- acceptance
def test_acceptance_restore_extra_identity_never_passes():
    import acceptance as acc

    checks = {n: {"ok": True, "detail": "ok"}
              for n in acc.REQUIRED_CHECKS}
    base = {"verdict": "PASS", "checks": checks,
            "run_id": "r1", "commit": "abc123",
            "dirty_tree": False,
            "as_of": "2026-12-17T10:00:00+00:00"}
    assert acc._derive_verdict(copy.deepcopy(base))[0] == "PASS"
    for mutate in (
            lambda d: d["checks"].update(
                extra={"ok": True, "detail": "x"}),
            lambda d: d.update(commit_sha="def456"),
            lambda d: d.update(nested={"verdict": "PASS"}),
            lambda d: d["checks"][
                acc.REQUIRED_CHECKS[0]].update(
                    secret=f"sk-proj-{MARK}0123456789"),
            lambda d: d.update(
                as_of="2000-01-01T00:00:00+00:00")):
        forged = copy.deepcopy(base)
        mutate(forged)
        assert acc._derive_verdict(forged)[0] == "FAIL", forged


# ------------------------------------------------------------ composed
def test_composed_restore_forgery_cannot_mint():
    st = _stale()
    import breadth_replay as br
    import deadcensus_variants as dc

    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    forged = (_readme() + "\n31 algorithms, all live.\n"
              + "\nRegistry size: 31.\n")
    assert st._readme_registry_errors(forged, PLAYBOOK_NAMES)
    assert st._readme_registry_errors(
        _readme(), PLAYBOOK_NAMES) == []
    assert len(PLAYBOOK_NAMES) == 139
    assert _status(_snap()) == "recorded"
    snap = _snap()
    snap["voted"] = ["premium_discount"]
    assert _status(snap) == "not_recorded"
    assert not br._row_sound(dict(_GOOD, pf=1.234567))
    report = _dc_honest(dc)
    report["ifvg_m15"]["solo"]["pf"] = 1.234567
    assert dc._report_errors(report)
