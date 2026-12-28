"""Witness32: pruned union diagnostics resolved
on every return with adjacent trust, plus
cross-field coherence trust naming; warning
True carries dimension, assuring False
downgrades unknown unkeyed, junk/blocked void."""
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import publish_journal as journal  # noqa: E402

KEY = b"k" * 40
ALLOW = "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_REQUIRE_GATES"
VOID = ("not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
TRUSTS = (
    "pruned_segment_union_undecidable_trust",
    "pruned_segment_union_overlap_trust",
    "pruned_segment_union_coherence_trust",
    "lag_basis_pruned_coherence_trust",
    "stream_lag_pruned_coherence_trust",
    "restore_scope_bound_alarm_coherence_trust",
    "append_gate_implication_coherence_trust",
    "status_generation_coherence_trust")
COHERENCE = TRUSTS[2:]


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None,
           extra=5):
    if keyed:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    for i in range(extra):
        journal.publish_files(
            d, [(f"{chr(98 + i)}.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return pre, post, st, tx


def _forge(st, **edit):
    fake = dict(st, **edit)
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake[k] for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake


def _union(st, tx, names):
    fake = copy.deepcopy(st)
    fake["seen_name_hashes"] = \
        st["seen_name_hashes"][-1:]
    fake["pruned_segments"] = [
        {"upto_seq": tx.seq + 1,
         "entries": [{"name_hashes":
                      journal.name_hashes(["x.json"])}
                     for _ in range(tx.seq + 1)]},
        {"upto_seq": st["seq"] - 1,
         "name_hashes": journal.name_hashes(names)}]
    return _forge(fake)


def test_union_seen_path_not_applicable(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert info["pruned_segment_union_"
                "undecidable"] is None
    assert info["pruned_segment_union_"
                "overlap"] is None
    for k in TRUSTS[:2]:
        assert "not_applicable" in info[k], k
    for k in COHERENCE:
        assert info[k].startswith(
            "coherent_named_"), k
    assert "operator_config" in info[
        "append_gate_implication_coherence_trust"]


def test_union_overlap_warning_dimension(tmp_path):
    pre, post, st, tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _union(st, tx, ["a.json"]),
        keyed=False, authenticated=False)
    assert info["pruned_segment_union_"
                "overlap"] is True
    assert info["pruned_segment_overlap"] is True
    assert info["pruned_segment_union_"
                "overlap_trust"].startswith(
                    "unkeyed_consistency")
    # Decidable False downgrades unknown unkeyed.
    assert info["pruned_segment_union_"
                "undecidable"] is None
    assert "missing_or_junk" in info[
        "pruned_segment_union_undecidable_trust"]
    for k in COHERENCE:
        assert info[k].startswith(
            "coherent_named_"), k


def test_union_no_overlap_false_downgrades(
        tmp_path, monkeypatch):
    pre, post, st, tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _union(st, tx, ["z.json"]),
        keyed=False, authenticated=False)
    assert info["pruned_segment_union_"
                "overlap"] is None
    assert info["pruned_segment_union_"
                "undecidable"] is None
    for k in TRUSTS[:2]:
        assert "missing_or_junk" in info[k], k
    # Coherence still evaluated, never missing.
    for k in COHERENCE[:3]:
        assert info[k].startswith(
            "coherent_named_"), k
    # Opt-in earns: False values land named opt-in.
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _union(st, tx, ["z.json"]),
        keyed=False, authenticated=False)
    assert info["pruned_segment_union_"
                "overlap"] is False
    assert info["pruned_segment_union_"
                "undecidable"] is False
    for k in TRUSTS[:2]:
        assert "operator_opt_in" in info[k], k


def test_union_undecidable_straddle(
        tmp_path, monkeypatch):
    pre, post, st, tx = _setup(tmp_path)
    fake = copy.deepcopy(st)
    fake["seen_name_hashes"] = \
        st["seen_name_hashes"][-1:]
    fake["pruned_segments"] = [{
        "upto_seq": tx.seq + 1,
        "name_hashes": journal.name_hashes(
            ["a.json"])}]
    alarms, _r, info = \
        journal.anchor_record_seq_check(
            pre, post, _forge(fake), keyed=False,
            authenticated=False)
    assert info["pruned_segment_union_"
                "undecidable"] is True
    assert info["pruned_segment_union_"
                "undecidable_trust"].startswith(
                    "unkeyed_consistency")
    assert info["stream_seq_lag"] is None
    for k in COHERENCE[:3]:
        assert info[k].startswith(
            "coherent_named_"), k
    # Armed (opt-in earns generation):
    # undecidable refuses, trust survives.
    monkeypatch.setenv(ALLOW, "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _forge(fake), keyed=False,
            authenticated=False,
            require_current=True,
            require_external_anchor=False)
    assert refusal and "undecidable" in refusal
    assert info["pruned_segment_union_"
                "undecidable"] is True


def test_union_keyed_false_lands_hmac(
        tmp_path, monkeypatch):
    pre, post, st, tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    fake = _union(st, tx, ["z.json"])
    fake["status_generation"] = journal.\
        _status_generation_value(
            fake, journal._journal_key(KEY)[0])
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake,
        keyed=True, authenticated=True)
    assert info["pruned_segment_union_"
                "overlap"] is False
    assert info["pruned_segment_union_"
                "undecidable"] is False
    for k in TRUSTS[:2]:
        assert info[k] == "hmac_keyed_generation", k
    assert info["status_generation_coherence_"
                "trust"] == (
                    "coherent_named_"
                    "hmac_keyed_generation")


def test_union_trust_junk_and_blocked_void(
        tmp_path, monkeypatch):
    pre, post, st, tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _union(st, tx, ["a.json"]),
            keyed=True, authenticated=True)
    assert refusal
    for k in TRUSTS:
        assert info[k] == VOID, k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN")
    for bad in ("x", "", [], 0):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(_union(st, tx, ["a.json"]),
                       blocked=bad),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k] == VOID, (k, bad)


def test_coherence_early_and_junk_status(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    for status in ("junk", None):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status)
        assert refusal
        for k in TRUSTS:
            assert info[k], k
            assert info[k] != "hmac_keyed_generation"
        assert info["pruned_segment_union_"
                    "undecidable"] is None
        assert "missing_or_junk" in info[
            "pruned_segment_union_coherence_trust"]
    # Junk scope: bound coherence missing named,
    # never coherent-dressed.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, restore_scope="clean_external"),
        keyed=False, authenticated=False)
    assert "missing_or_junk" in info[
        "restore_scope_bound_alarm_coherence_trust"]


def test_coherence_breaker_regressions(
        tmp_path, monkeypatch):
    pre, post, st, tx = _setup(tmp_path)
    # Append implication: domain armed implies
    # witness armed, coherence config-named.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert info["require_append_witness"] is True
    assert info["append_gate_implication_"
                "coherence_trust"].startswith(
                    "coherent_named_operator_config")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN")
    # Forged hmac auth claim without keyed
    # generation: display claims, coherence
    # never hmac-dressed.
    fake = _forge(
        st, status_generation_auth="hmac-sha256",
        status_generation_window=journal.
        _GEN_WINDOW_KEYED)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    assert info["status_generation_keyed"] is False
    assert "hmac_keyed_generation" not in info[
        "status_generation_coherence_trust"] or \
        info["status_generation_coherence_"
             "trust"].startswith("coherent_named_"
                                 "unkeyed")
    # Evil/subclass blocked never crashes, voids.
    class BS(str):
        def __bool__(self):
            raise RuntimeError("boom")
    for bad in (BS("x"), BS("")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, {"blocked": bad})
        for k in TRUSTS:
            assert info[k] == VOID, k
    # Union overlap under max_seq_lag refusal
    # (opt-in earns generation):
    # trust/coherence survive the refusal return.
    monkeypatch.setenv(ALLOW, "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _union(st, tx, ["a.json"]),
            keyed=False, authenticated=False,
            max_seq_lag=5,
            require_external_anchor=False)
    assert refusal and "undecidable" in refusal
    assert info["pruned_segment_union_"
                "overlap"] is True
    assert info["pruned_segment_union_"
                "coherence_trust"].startswith(
                    "coherent_named_")

    # Breaker: union overlap landing before an
    # unknown reads incoherent named, never
    # coherent, refusal unchanged.
    fake = _union(st, tx, ["a.json"])
    fake["seen_name_hashes"] = [["junk"]]
    fake = _forge(fake)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    assert info["pruned_segment_union_"
                "overlap"] is True
    assert info["pruned_segment_overlap"] is None
    for k in COHERENCE[:3]:
        assert "incoherent_named" in info[k], k
