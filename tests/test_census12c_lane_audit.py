"""Census round12 slice C — persistence/restore/reconcile,
counts/stale seams, deadcensus earners.

NEW shapes beyond 11c: plain-English phrase claims/dissent
("all strategies are shadow", "every family is recorded
only", number-word counts) in the stale guard and in a
restored census reason; currency-affix twins (31 usd
playbooks, flag_usd earner, usd_votes producer counter);
generator/set/container dress dropping dissent in
breadth JSON / state secret scan; callback clearing/
rebinding the test counter's vocabulary (globals().clear/
pop/update, loop/tuple/walrus/dictcomp generation);
plain-phrase secrets (recovery phrase, iban, cvv, otp)
persisted verbatim while honest token_count/fencing_token/
session_* survive and a <redacted> purge-save lands;
huge-int crashes fail-closed.  Scratch only.
"""
from __future__ import annotations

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
    "All strategies are shadow.",
    "Every playbook is shadow.",
    "None of the playbooks trade.",
    "Playbooks are all recorded-only.",
    "All 139 playbooks are shadow.",
    "139 playbooks, none live.",
    "Each strategy is recorded only.",
    "31 usd playbooks.",
    "31 xau playbooks.",
    "31 currency playbooks.",
])
def test_phrase_dissent_registry_claim_caught(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + "\n" + plant + "\n", PLAYBOOK_NAMES), plant


@pytest.mark.parametrize("plant", [
    "One hundred thirty-nine playbooks, all live on demo.",
    "One hundred and thirty-nine playbooks are live.",
    "139 playbooks, all live on demo, no shadow tier.",
])
def test_honest_phrase_registry_claim_passes(plant):
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    assert st._readme_registry_errors(
        _readme() + "\n" + plant + "\n",
        PLAYBOOK_NAMES) == [], plant


@pytest.mark.parametrize("claim", [
    "Every family is recorded only.",
    "All families are shadow.",
    "No family is live.",
    "Families never vote.",
    "Voting is disabled.",
    "No census family carries decision weight.",
    "Families are all shadow.",
    "Zero families carry weight.",
])
def test_phrase_none_votes_both_directions(claim):
    st = _stale()
    text = "8 evidence families recorded. " + claim
    # A voting family exists: the phrase is stale dissent.
    assert st._readme_census_errors(
        text, set("abcdefg"), {"h"}), claim
    # No voting family: the same words are the honest claim.
    assert st._readme_census_errors(
        text, set("abcdefgh"), set()) == [], claim


def test_stale_huge_int_claim_fail_closed():
    st = _stale()
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )

    for plant in ("Registry size: " + "9" * 5000 + ".",
                  "9" * 5000 + " is the playbook count."):
        assert st._readme_registry_errors(
            _readme() + "\n" + plant + "\n", PLAYBOOK_NAMES)


def test_test_counter_clearing_and_generation(tmp_path):
    st = _stale()
    cases = {
        # Callback clearing/rebinding the vocabulary:
        # pytest collects none of these.
        "clear": "def test_a(): pass\nglobals().clear()\n",
        "pop": ("def test_a(): pass\n"
                "globals().pop('test_a')\n"),
        "del_sub": ("def test_a(): pass\n"
                    "del globals()['test_a']\n"),
        # Generation dress pytest does collect.
        "loop": ("for _n in ['test_a', 'test_b']:\n"
                 "    globals()[_n] = lambda: None\n"),
        "update": "globals().update(test_a=lambda: None)\n",
        "vars_update": "vars().update({'test_a': lambda: None})\n",
        "tuple": "test_a, test_b = lambda: None, lambda: None\n",
        "walrus": "(test_a := lambda: None)\n",
        "dictcomp": (
            "TestA = type('TestA', (), "
            "{f'test_{i}': lambda s: None "
            "for i in range(2)})\n"),
        "setattr_loop": (
            "class TestA: pass\n"
            "for _n in ['test_a', 'test_b']:\n"
            "    setattr(TestA, _n, lambda s: None)\n"),
    }
    expected = {"clear": 0, "pop": 0, "del_sub": 0,
                "loop": 2, "update": 1, "vars_update": 1,
                "tuple": 2, "walrus": 1, "dictcomp": 2,
                "setattr_loop": 2}
    for name, src in cases.items():
        (tmp_path / "test_a.py").write_text(src)
        assert st._count_test_functions(tmp_path) == (
            expected[name], 1), name


# ------------------------------------------------- census restore
BAR = "2026-12-17T10:00:00"


def _snap():
    def un(r):
        return {"status": "unavailable", "reason": r}

    return {
        "status": "recorded", "frame": "M15", "bar_ts": BAR,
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


@pytest.mark.parametrize("reason", [
    "no playbooks are live",
    "all strategies are shadow",
    "one hundred thirty-nine playbooks vote",
    "every family votes",
    f"recovery phrase: {MARK} alpha bravo",
    f"iban: DE00{MARK}",
    "cvv: 123",
    "otp: 123456",
])
def test_restored_census_phrase_or_secret_reason_refused(reason):
    snap = _snap()
    snap["premium_discount"]["reason"] = reason
    assert _status(snap) == "not_recorded", reason
    assert _status(_snap()) == "recorded"


# ------------------------------------------------------------ breadth
_GOOD = {"n": 30, "n1": 15, "n2": 15, "exp": 0.1,
         "total": 3.0, "h1": 0.1, "h2": 0.1, "pf": 1.5}


def test_breadth_huge_int_row_fail_closed():
    import breadth_replay as br

    for row in (dict(_GOOD, exp=10 ** 400),
                dict(_GOOD, pf=10 ** 400),
                dict(_GOOD, total=10 ** 400)):
        assert not br._row_sound(row), row
    assert br._row_sound(dict(_GOOD))


def test_breadth_currency_affix_labels_counted_once(capsys):
    import breadth_replay as br

    for labels in (["flag", "flag_usd"], ["flag", "usd_flag"],
                   ["flag", "flag_xau"], ["flag", "xauusd_flag"],
                   ["flag", "flagusd"]):
        br.show("T", [(x, _GOOD) for x in labels])
        out = capsys.readouterr().out
        assert out.count("n=  30") == 1, (labels, out)
        assert out.count("duplicate") == 1, (labels, out)
    # Distinct structure groups stay distinct.
    br.show("T", [("fractal_align_+1", _GOOD),
                  ("fractal_align_+2", _GOOD)])
    assert capsys.readouterr().out.count("n=  30") == 2


def test_breadth_container_dress_keeps_dissent():
    import breadth_replay as br

    out = br._json_safe({"a": {"flag", "dissent"}})
    assert sorted(out["a"]) == ["dissent", "flag"], out
    out = br._json_safe({"a": (x for x in ["flag", "dissent"])})
    assert out["a"] == ["flag", "dissent"], out
    # Overflow is fail-closed, never a silent truncation.
    out = br._json_safe(
        {"a": (x for x in range(20000))})
    assert out["a"][-1] == "[redacted]", out["a"][-3:]


_PLAIN_SECRETS = [
    f"recovery phrase: {MARK} alpha bravo",
    f"seed phrase {MARK}",
    f"passcode: {MARK}123",
    f"iban: DE00{MARK}",
    f"cvv: 123 {MARK}",
    f"otp: 123456 {MARK}",
]

_HONEST_KEYS = [
    ("token_count", 5), ("fencing_token", 3),
    ("session_london", "london"), ("pin_bar", 1),
    ("sweep_index", 2), ("planned_targets", [1.0]),
    ("margin_usd", 5.0), ("currency_usd", "USD"),
    ("stop_loss", 1.0),
]


def _leaks(text):
    return MARK in text


@pytest.mark.parametrize("shape", _PLAIN_SECRETS)
def test_breadth_plain_phrase_secret_redacted(shape, capsys):
    import breadth_replay as br

    br.show("T", [(shape, _GOOD)])
    assert not _leaks(capsys.readouterr().out), shape
    assert not _leaks(str(br._json_safe({"detail": shape})))
    assert not _leaks(str(br._json_safe(
        {shape.split(":")[0].replace(" ", "_"): MARK})))


def test_breadth_honest_keys_not_redacted():
    import breadth_replay as br

    for key, value in _HONEST_KEYS:
        assert br._json_safe({key: value}) == {key: value}, key
    assert br._json_safe(
        {"detail": "passphrase=<redacted>"}) == {
            "detail": "passphrase=<redacted>"}
    # A string fencing_token is a credential, not a counter.
    assert MARK not in str(br._json_safe(
        {"fencing_token": MARK}))


# ---------------------------------------------------------- deadcensus
def _dc_honest(dc):
    return {name: {"_setups": 10,
                   "solo": {"n": 5, "exp": 0.1, "total": 0.5,
                            "pf": 1.5, "h1": 0.1, "h2": 0.1,
                            "nonfinite": 0, "censored": 0}}
            for name in dc._declared_shapes()}


@pytest.mark.parametrize("producer", [
    {"gated": 10, "cands": 10, "usd_votes": 99},
    {"gated": 10, "cands": 10, "votes_xau": 99},
    {"gated": 10, "cands": 10, "count2": 99},
    {"gated_usd": 0, "cands": 10},
    {"gated": 10, "cands_xau": 0},
])
def test_deadcensus_producer_affix_counter_refused(producer):
    import deadcensus_variants as dc

    report = _dc_honest(dc)
    assert dc._report_errors(report) == []
    report["ifvg_m15"]["_producer"] = producer
    assert dc._report_errors(report), producer
    report["ifvg_m15"]["_producer"] = {
        "gated": 10, "cands": 10}
    assert dc._report_errors(report) == []
    report["ifvg_m15"]["_producer"] = {"present": True}
    assert dc._report_errors(report) == []


def test_deadcensus_huge_int_row_fail_closed():
    import deadcensus_variants as dc

    for key in ("exp", "total", "pf"):
        report = _dc_honest(dc)
        report["ifvg_m15"]["solo"][key] = 10 ** 400
        assert dc._report_errors(report), key


# ------------------------------------------------------------- state_io
@pytest.mark.parametrize("shape", _PLAIN_SECRETS)
def test_state_plain_phrase_secret_refused(shape, tmp_path):
    from goldenswing.state_io import atomic_write_json, secret_bearing

    assert secret_bearing({"detail": shape}), shape
    key = shape.split(":")[0].replace(" ", "_")
    assert secret_bearing({key: MARK}), key
    with pytest.raises(ValueError):
        atomic_write_json(tmp_path / "s.json",
                          {"detail": shape})


def test_state_container_dress_secret_found():
    from goldenswing.state_io import secret_bearing

    class LyingKey(str):
        def __str__(self):
            return "honest"

    assert secret_bearing({"x": {"password: " + MARK}})
    assert secret_bearing(
        {"x": frozenset(["password: " + MARK])})
    # A generator cannot be scanned without consuming it:
    # fail closed, never wave it through unscanned.
    assert secret_bearing(
        {"x": (y for y in [{"password": MARK}])})
    assert secret_bearing({LyingKey("password"): MARK})


def test_state_honest_keys_and_redacted_purge_save(tmp_path):
    from goldenswing.state_io import atomic_write_json, secret_bearing

    obj = dict(_HONEST_KEYS)
    obj["detail"] = "passphrase=<redacted>"
    assert not secret_bearing(obj)
    assert not secret_bearing(
        {"detail": "fencing_token: 3"})
    path = tmp_path / "s.json"
    atomic_write_json(path, obj)
    assert MARK not in path.read_text()
    assert "token_count" in path.read_text()


# ------------------------------------------------------------ composed
def test_composed_round_trip_honest_and_forged(tmp_path):
    import json

    import breadth_replay as br
    import deadcensus_variants as dc

    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    from goldenswing.state_io import atomic_write_json, read_state_text

    assert len(PLAYBOOK_NAMES) == 139
    # Save -> restore: honest census intact.
    path = tmp_path / "census.json"
    atomic_write_json(path, {"census": _snap(),
                             "token_count": 5})
    restored = json.loads(read_state_text(path))
    assert _status(restored["census"]) == "recorded"
    # Forged phrase snapshot refused on restore.
    forged = copy.deepcopy(restored["census"])
    forged["premium_discount"]["reason"] = (
        "all strategies are shadow")
    assert _status(forged) == "not_recorded"
    assert br._row_sound(dict(_GOOD))
    assert dc._report_errors(_dc_honest(dc)) == []
