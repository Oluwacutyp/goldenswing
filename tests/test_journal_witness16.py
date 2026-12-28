"""Witness16: armed stale policy gates generation."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import publish_journal as journal  # noqa: E402

KEY = b"k" * 40


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())


def _setup(tmp_path):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return pre, post, st


def _fake(st):
    return dict(st, alarms=st["alarms"] + ["injected"])


def test_require_current_fabricated_refuses(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _fake(st), keyed=True,
            authenticated=True, require_current=True)
    assert refusal and "generation" in refusal, refusal
    assert info["status_generation_verified"] is False
    assert info["status_generation_gate"].startswith(
        "armed_stale")


def test_max_seq_lag_fabricated_refuses(tmp_path):
    pre, post, st = _setup(tmp_path)
    for lag in (0, 5, 1000000):
        _a, refusal, _i = \
            journal.anchor_record_seq_check(
                pre, post, _fake(st), keyed=True,
                authenticated=True, max_seq_lag=lag)
        assert refusal and "generation" in refusal, \
            (lag, refusal)


def test_env_armed_fabricated_refuses(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT", "1")
    _a, refusal, _i = \
        journal.anchor_record_seq_check(
            pre, post, _fake(st), keyed=True,
            authenticated=True)
    assert refusal and "generation" in refusal, refusal
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG", "3")
    _a, refusal, _i = \
        journal.anchor_record_seq_check(
            pre, post, _fake(st), keyed=True,
            authenticated=True)
    assert refusal and "generation" in refusal, refusal


def test_veto_one_knob_other_still_gates(tmp_path):
    pre, post, st = _setup(tmp_path)
    # require_current veto does not swallow lag knob.
    _a, refusal, _i = \
        journal.anchor_record_seq_check(
            pre, post, _fake(st), keyed=True,
            authenticated=True, require_current=False,
            max_seq_lag=5)
    assert refusal and "generation" in refusal, refusal
    # Lag disarm does not swallow require_current.
    _a, refusal, _i = \
        journal.anchor_record_seq_check(
            pre, post, _fake(st), keyed=True,
            authenticated=True, require_current=True,
            max_seq_lag=False)
    assert refusal and "generation" in refusal, refusal


def test_alarm_only_named_not_gated(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _fake(st), keyed=True,
        authenticated=True)
    assert info["status_generation_verified"] is False
    assert info["status_generation_gate"].startswith(
        "alarm_only_named_not_gated")
    # Explicit full disarm is alarm-only too.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _fake(st), keyed=True,
        authenticated=True, require_current=False,
        max_seq_lag=False)
    assert info["status_generation_gate"].startswith(
        "alarm_only_named_not_gated")


def test_genuine_armed_not_generation_refused(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    assert journal._status_generation_ok(st)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True, max_seq_lag=5)
    assert refusal is None or \
        "generation" not in refusal, refusal
    assert info["status_generation_verified"] is True


def test_junk_policy_still_refuses_first(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, refusal, _i = \
        journal.anchor_record_seq_check(
            pre, post, _fake(st), keyed=True,
            authenticated=True, max_seq_lag="5")
    assert refusal and "junk" in refusal, refusal


def test_missing_status_armed_refuses(tmp_path):
    pre, post, _st = _setup(tmp_path)
    for status in (None, {}, {"seq": None,
                               "head": None}):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status, keyed=True,
                authenticated=True,
                require_current=True)
        assert refusal, status
        assert info[
            "status_generation_verified"] is False


def test_breaker_gate_naming_ext_append_junk(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _fake(st), keyed=True,
            authenticated=True,
            require_external_anchor=True)
    assert refusal  # scope or generation, never earn
    assert info["status_generation_gate"].startswith(
        "armed_stale")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _fake(st), keyed=True,
        authenticated=True)
    assert info["status_generation_gate"].startswith(
        "armed_stale")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _fake(st), keyed=True,
            authenticated=True, max_seq_lag="5")
    assert refusal and "junk" in refusal
    assert info["status_generation_gate"].startswith(
        "junk_require_knob")


def test_breaker_consumer_veto_not_rearmed(
        tmp_path, monkeypatch):
    # Consumers resolve policy once; passing the
    # resolved lag veto as False must not re-read
    # env lag in seq-check (breaker finding 1).
    for name in ("gate_evaluation.py",
                 "measure_context_maps.py",
                 "vertical_slice.py"):
        src = (ROOT / "scripts" / name).read_text()
        assert "max_seq_lag=_pol[1]," not in src, name
        assert "else False" in src, name
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT", "1")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG", "0")
    pol = journal._stale_policy(False, False)
    assert pol[2] == "alarm" and pol[4] is None
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _fake(st), keyed=True,
        authenticated=True, require_current=pol[0],
        max_seq_lag=(pol[1] if pol[1] is not None
                     else False))
    assert info["stale_policy"] == "alarm"
    assert info["status_generation_gate"].startswith(
        "alarm_only")


def test_breaker_recompute_named_not_authenticity(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = dict(st, alarms=[])
    fake["status_generation"] = \
        journal._status_generation_value(fake)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True, max_seq_lag=5)
    # Witness17: sha recompute over keyed status
    # refuses; window names unkeyed forgery.
    assert info["status_generation_verified"] is False
    # Witness19: claimed window, unverified.
    assert "unverified_named" in \
        info["status_generation_window"]
