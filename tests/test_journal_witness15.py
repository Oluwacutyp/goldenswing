"""Witness15: status generation covers alarms +
window + exact key set; seq-check verifies
generation under require_external/ancestor and
require_append; armed stale named."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import publish_journal as journal  # noqa: E402

KEY = b"k" * 40
APPEND_ENV = "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH"
RECEIPT_ENV = "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH"
WINDOW = ("hmac_key_holder_authenticity_"
          "unkeyed_recompute_forgery_named")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())


def _setup(tmp_path, monkeypatch):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    log = tmp_path / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log))
    recdir = tmp_path / "c" / "receipts"
    recdir.mkdir(parents=True)
    os.chmod(recdir, 0o700)
    monkeypatch.setenv(RECEIPT_ENV, str(recdir) + "/")
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return d, pre, post, st


def test_alarms_and_exact_key_set_covered(
        tmp_path, monkeypatch):
    _d, _pre, _post, st = _setup(tmp_path,
                                 monkeypatch)
    assert journal._status_generation_ok(st)
    assert st["status_generation_window"] == WINDOW
    assert not journal._status_generation_ok(
        dict(st, alarms=[])) \
        if st["alarms"] else True
    assert not journal._status_generation_ok(
        dict(st, alarms=st["alarms"] + ["injected"]))
    assert not journal._status_generation_ok(
        dict(st, extra_field="earned"))
    assert not journal._status_generation_ok(
        {k: v for k, v in st.items()
         if k != "alarms"})
    assert not journal._status_generation_ok(
        dict(st, status_generation_window="proof"))


def test_require_external_fabricated_refuses(
        tmp_path, monkeypatch):
    _d, pre, post, st = _setup(tmp_path, monkeypatch)
    fake = dict(st, restore_scope="witness_external",
                alarms=[])
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True,
            require_external_anchor=True)
    assert refusal and "generation" in refusal, refusal
    assert info["status_generation_verified"] is False


def test_require_ancestor_fabricated_refuses(
        tmp_path, monkeypatch):
    _d, pre, post, st = _setup(tmp_path, monkeypatch)
    fake = dict(
        st,
        restore_ancestor_placement=(
            "earned_separate_mount_domain"),
        ancestor_placement_attestation=(
            "operator_attested_labels_not_"
            "restore_domain_proof"),
        ancestor_placement_at_seq=1, alarms=[])
    _a, refusal, _i = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True,
            require_ancestor_bound=True)
    assert refusal and "generation" in refusal, refusal


def test_armed_stale_gates_generation(
        tmp_path, monkeypatch):
    _d, pre, post, st = _setup(tmp_path, monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True, max_seq_lag=5)
    # Genuine status: armed refusal, if any, is
    # the weak-scope policy, never generation.
    assert refusal is None or \
        "generation" not in refusal, refusal
    assert info["status_generation_verified"] is True
    assert info["status_generation_window"] == WINDOW
    # Witness16: armed stale policy gates
    # generation; fabricated status refuses on
    # generation, never earns freshness.
    fake = dict(st, alarms=st["alarms"] + ["x"])
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True, max_seq_lag=5)
    assert info["status_generation_verified"] is False
    assert refusal and "generation" in refusal, \
        refusal


def test_recompute_forgery_named_not_proof(
        tmp_path, monkeypatch):
    # Witness17: keyed status -- a forger who
    # recomputes the sha over edited fields now
    # refuses; HMAC generation is key-holder
    # authenticity, unkeyed forgery named.
    _d, _pre, _post, st = _setup(tmp_path,
                                 monkeypatch)
    import hashlib
    import json
    fake = dict(st, alarms=[])
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake[k] for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    assert not journal._status_generation_ok(fake)
    assert fake["status_generation_window"] == WINDOW
    assert "forgery_named" in WINDOW


def test_current_alarms_junk_not_carried(
        tmp_path, monkeypatch):
    _d, pre, post, st = _setup(tmp_path, monkeypatch)
    fake = dict(st, alarms="not-a-list")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    assert info["current_alarms"] == [
        "status_alarms_junk_unverified_named"]
    assert info["status_generation_verified"] is False
    # Witness19: claimed key-holder window over
    # unverified generation names claimed.
    assert info["status_generation_window"] == (
        "claimed_key_holder_window_"
        "generation_unverified_named")


def test_breaker_nested_junk_refuses_not_crashes(
        tmp_path, monkeypatch):
    _d, pre, post, st = _setup(tmp_path, monkeypatch)
    nested = []
    cur = nested
    for _ in range(10000):
        nxt = []
        cur.append(nxt)
        cur = nxt
    fake = dict(st, pruned_segments=nested)
    assert journal._status_generation_ok(fake) is False
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True,
            require_external_anchor=True)
    # Refuses (scope or generation), never crashes.
    assert refusal
    assert info["status_generation_verified"] is False


def test_breaker_current_alarms_capped(
        tmp_path, monkeypatch):
    _d, pre, post, st = _setup(tmp_path, monkeypatch)
    for alarms in (["x"] * 100000, ["y" * 2000000]):
        fake = dict(st, alarms=alarms)
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, fake, keyed=True,
                authenticated=True,
                require_external_anchor=True)
        assert info["current_alarms"] == [
        "status_alarms_junk_unverified_named"]
