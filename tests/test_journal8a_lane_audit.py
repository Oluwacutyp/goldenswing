"""Journal round8 slice A: degenerate / fail-closed audit.

New shapes beyond round7: homoglyph/leet/encoded identities,
secret leakage into journal/audit records, counter forgeries,
ancestor-directory swaps, timestamp type degenerates, error
message identifier leakage, unbounded batch/snapshot budgets.
Scratch only: every path lives under tmp_path.
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
from typing import ClassVar

import pytest

from goldenswing.engine import journal as J
from goldenswing.engine.journal import (
    CorruptionError,
    DeterministicJournal,
    FencedAuthority,
    FencingError,
    IdempotencyConflict,
    encode_frame,
    fencing_token,
    payload_hash,
)
from goldenswing.execution import journal_audit as JA
from goldenswing.live import journal_lock as JL
from goldenswing.live.journal_lock import (
    append_journal_record,
    call_with_timeout,
    journal_transaction,
)

SECRET = b"journal8a-secret"
CYR_E = "\u0435"   # Cyrillic small ie, displays as Latin e
CYR_S = "\u0455"   # Cyrillic dze, displays as Latin s
CYR_A = "\u0430"   # Cyrillic a


def _auth(leader="leader"):
    return FencedAuthority(1, 1, leader, 1, SECRET)


def _app(j, data, key=None, leader="leader", epoch=1, term=1):
    return j.append(
        epoch=epoch, term=term, leader_id=leader, token_version=1,
        token=fencing_token(SECRET, epoch, term, leader, 1),
        data=data, idempotency_key=key)


def _journal(tmp_path, name="j.bin"):
    return DeterministicJournal(str(tmp_path / name), _auth())


# ---------------------------------------------------------- engine identity

def test_homoglyph_idempotency_key_refused(tmp_path):
    j = _journal(tmp_path)
    assert _app(j, {"x": 1}, key="key")["seq"] == 1
    with pytest.raises(TypeError):
        _app(j, {"x": 1}, key=f"k{CYR_E}y")
    assert j.head == 1


def test_leet_and_encoded_keys_cannot_shadow_committed_key(tmp_path):
    j = _journal(tmp_path)
    _app(j, {"x": 1}, key="key")
    # Leet respelling of a committed key is a conflict, never a
    # second frame minting a lookalike identity.
    with pytest.raises(IdempotencyConflict):
        _app(j, {"x": 1}, key="k3y")
    with pytest.raises(TypeError):
        _app(j, {"x": 1}, key="%6bey")
    with pytest.raises(TypeError):
        _app(j, {"x": 1}, key="&#107;ey")
    assert j.head == 1


def test_homoglyph_leader_refused(tmp_path):
    with pytest.raises(TypeError):
        FencedAuthority(1, 1, f"l{CYR_E}ader", 1, SECRET)
    with pytest.raises(TypeError):
        fencing_token(SECRET, 1, 1, f"l{CYR_E}ader", 1)
    with pytest.raises(TypeError):
        FencedAuthority(1, 1, "%6ceader", 1, SECRET)


def test_whitespace_leader_future_term_is_fencing_error(tmp_path):
    j = _journal(tmp_path)
    with pytest.raises(FencingError):
        j.append(epoch=1, term=2, leader_id=" leader",
                 token_version=1, token="x", data={})
    with pytest.raises(FencingError):
        j.append(epoch=1, term=2, leader_id="",
                 token_version=1, token="x", data={})


def test_identity_length_caps(tmp_path):
    j = _journal(tmp_path)
    with pytest.raises(TypeError):
        _app(j, {"x": 1}, key="k" * 513)
    with pytest.raises(TypeError):
        FencedAuthority(1, 1, "l" * 257, 1, SECRET)
    assert j.head == 0


def test_payload_homoglyph_and_respelled_duplicate_keys_refused(tmp_path):
    j = _journal(tmp_path)
    with pytest.raises(TypeError):
        _app(j, {"seq": 1, f"{CYR_S}eq": 2})
    with pytest.raises(TypeError):
        _app(j, {"key": 1, "k3y": 2})
    with pytest.raises(TypeError):
        _app(j, {"key": 1, "%6bey": 2})
    with pytest.raises(TypeError):
        _app(j, {f"s{CYR_E}cret_note": 1})
    assert j.head == 0


def test_engine_secret_named_data_redacted_before_durability(tmp_path):
    j = _journal(tmp_path)
    meta = _app(j, {"api_key": "sk-live-123", "token_version": 3,
                    "nested": {"passw0rd": "hunter2",
                               "note": "Bearer abc.def.ghi"},
                    "plain": "visible"}, key="s1")
    assert meta["data"]["api_key"] == "[redacted]"
    assert meta["data"]["token_version"] == 3
    assert meta["data"]["nested"]["passw0rd"] == "[redacted]"
    assert meta["data"]["nested"]["note"] == "[redacted]"
    assert meta["data"]["plain"] == "visible"
    raw = (tmp_path / "j.bin").read_bytes()
    assert b"sk-live-123" not in raw
    assert b"hunter2" not in raw
    assert b"abc.def.ghi" not in raw
    # Replay with a rotated secret value still replays the
    # redacted committed frame instead of conflicting.
    again = _app(j, {"api_key": "sk-live-999", "token_version": 3,
                     "nested": {"passw0rd": "other",
                                "note": "Bearer abc.def.ghi"},
                     "plain": "visible"}, key="s1")
    assert again["replayed"] is True and j.head == 1


def test_batch_and_snapshot_budgets(tmp_path):
    j = _journal(tmp_path)
    item = {"epoch": 1, "term": 1, "leader_id": "leader",
            "token_version": 1,
            "token": fencing_token(SECRET, 1, 1, "leader", 1),
            "data": {"x": 1}}
    with pytest.raises((TypeError, ValueError)):
        j.append_batch([dict(item) for _ in range(10001)])
    assert j.head == 0
    # Node budget refuses before materializing the JSON blob.
    with pytest.raises(TypeError):
        _app(j, {"x": [None] * 5_000_000})
    assert j.head == 0


def test_verify_fresh_empty_journal_is_clean(tmp_path):
    j = _journal(tmp_path)
    assert j.head == 0
    assert j.verify() is True


def test_forged_frame_nested_noncanonical_keys_corrupt(tmp_path):
    # Nested NFD key: snapshot NFC-normalizes it, so a hash over
    # the normalized form verified a frame this journal never
    # writes and remapped the key on load.
    data = {"a": {"cafe\u0301": 1}}
    payload = json.dumps(
        {"data": data, "payload_hash": payload_hash(data)},
        sort_keys=True, separators=(",", ":")).encode()
    p = tmp_path / "forged.bin"
    p.write_bytes(encode_frame(1, 1, 1, 1, payload, b"\x00" * 32))
    with pytest.raises(CorruptionError):
        DeterministicJournal(str(p), _auth())
    # Nested homoglyph key, hash honestly over its own data.
    data2 = {"a": {f"s{CYR_E}q": 1}}
    payload2 = json.dumps(
        {"data": data2,
         "payload_hash": J.hashlib.sha256(json.dumps(
             data2, sort_keys=True,
             separators=(",", ":")).encode()).hexdigest()},
        sort_keys=True, separators=(",", ":")).encode()
    p.write_bytes(encode_frame(1, 1, 1, 1, payload2, b"\x00" * 32))
    with pytest.raises(CorruptionError):
        DeterministicJournal(str(p), _auth())


def test_error_messages_do_not_echo_long_identifiers(tmp_path):
    j = _journal(tmp_path)
    key = "k" * 400
    _app(j, {"x": 1}, key=key)
    with pytest.raises(IdempotencyConflict) as exc:
        _app(j, {"x": 2}, key=key)
    assert len(str(exc.value)) < 200
    assert exc.value.key == key


def test_ancestor_dir_swap_after_init_refused(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    j = DeterministicJournal(str(sub / "j.bin"), _auth())
    _app(j, {"x": 1}, key="a")
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "j.bin").write_bytes((sub / "j.bin").read_bytes())
    os.rename(sub, tmp_path / "sub_real")
    os.symlink(victim, sub)
    before = (victim / "j.bin").read_bytes()
    with pytest.raises(CorruptionError):
        _app(j, {"x": 2}, key="b")
    assert (victim / "j.bin").read_bytes() == before


# ---------------------------------------------------------- audit

def test_audit_facts_redact_secrets_and_respellings():
    class Sig:
        live_context: ClassVar = {
            "api_key": "sk-live-999", "api-k3y": "sk-live-888",
            "password": "hunter2", f"s{CYR_E}cret": "shh",
            "fencing_token": "deadbeef", "token_version": 3,
            "note": "Bearer abc.def.ghi", "plain": "visible",
            "gap_idx": 1, f"gap_idx_t{CYR_S}": "forged",
            f"g{CYR_A}p_idx": 2,
        }
    facts = JA.detector_facts(Sig())
    blob = json.dumps(facts)
    for leaked in ("sk-live-999", "sk-live-888", "hunter2",
                   "deadbeef", "abc.def.ghi", "forged"):
        assert leaked not in blob
    assert facts["token_version"] == 3
    assert facts["plain"] == "visible"
    assert facts["gap_idx"] == 1
    assert not any(CYR_A in k or CYR_S in k or CYR_E in k
                   for k in facts)


def test_trigger_block_homoglyph_identities_not_displayed_live():
    block = JA.trigger_decision_block(
        route=f"trig{CYR_E}r_path", source=f"live_cl{CYR_A}se",
        reason_code=f"path.trigg{CYR_E}r",
        detector_facts={"secret": "shh", "x": 1})
    assert block["route"] is None
    assert block["source"] is None
    assert block["reason_code"] is None
    assert block["source_is_live_decision"] is False
    assert "shh" not in json.dumps(block)
    assert block["detector_facts"]["x"] == 1


def test_freshness_timestamp_degenerates():
    bar = "2026-01-01 11:58:00"
    # Padded string: truncation dropped the +02:00 offset and
    # read a future bar as 60s fresh.
    assert JA.freshness_seconds(
        "2026-01-01T12:00:00" + " " * 200 + "+02:00",
        bar, "M1") is None
    # Fullwidth-digit respelling is not an ISO timestamp.
    assert JA.freshness_seconds(
        "\uff12\uff10\uff12\uff16-\uff10\uff11-\uff10\uff11 "
        "\uff11\uff12:\uff10\uff10", bar, "M1") is None
    # Control-char separator forgery.
    assert JA.freshness_seconds(
        "2026-01-01\x0012:00:00", bar, "M1") is None
    # Arbitrary objects are not timestamps, however printable.
    class Evil:
        def __str__(self):
            return "2026-01-01 12:00:00"
    assert JA.freshness_seconds(Evil(), bar, "M1") is None
    assert JA.freshness_seconds(bar, Evil(), "M1") is None


def test_freshness_flipping_tzinfo_snapshotted_once():
    calls = [0]

    class Flip(datetime.tzinfo):
        def utcoffset(self, dt):
            calls[0] += 1
            return datetime.timedelta(
                hours=0 if calls[0] == 1 else 12)

        def dst(self, dt):
            return datetime.timedelta(0)

    now = datetime.datetime(2026, 1, 1, 12, 0, tzinfo=Flip())
    assert JA.freshness_seconds(
        now, "2026-01-01 11:58:00", "M1") == 60.0


# ---------------------------------------------------------- journal_lock

@pytest.mark.parametrize("bad_key", [
    f"{CYR_S}eq", "s3q", "53q", "%73eq", "seq:", "&#115;eq",
    "\\u0073eq", "s e q",
])
def test_respelled_seq_keys_refused(tmp_path, bad_key):
    p = str(tmp_path / "j.jsonl")
    with pytest.raises(TypeError):
        append_journal_record(p, {bad_key: 999, "a": 1})
    assert append_journal_record(p, {"a": 1}) == 1


def test_lock_record_secrets_redacted_and_keys_checked(tmp_path):
    p = str(tmp_path / "j.jsonl")
    append_journal_record(p, {
        "api_key": "sk-live-1", "token_version": 3,
        "nested": {"passw0rd": "hunter2",
                   "note": "Bearer abc.def.ghi"},
        "plain": "visible"})
    raw = pathlib.Path(p).read_text(encoding="utf-8")
    for leaked in ("sk-live-1", "hunter2", "abc.def.ghi"):
        assert leaked not in raw
    rec = json.loads(raw)
    assert rec["token_version"] == 3
    assert rec["plain"] == "visible"
    assert rec["seq"] == 1
    with pytest.raises(TypeError):
        append_journal_record(p, {f"s{CYR_E}cret_note": 1})
    with pytest.raises(TypeError):
        append_journal_record(p, {"key": 1, "k3y": 2})


def test_lock_set_serialization_deterministic(tmp_path):
    p = str(tmp_path / "j.jsonl")
    append_journal_record(
        p, {"s": {"banana", "apple", "cherry", "date"}})
    rec = json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    assert rec["s"] == ["apple", "banana", "cherry", "date"]


def test_counter_forgery_existing_seq_refused(tmp_path):
    p = tmp_path / "j.jsonl"
    p.write_text('{"seq": 5, "x": 1}\n', encoding="utf-8")
    with pytest.raises(OSError):
        append_journal_record(str(p), {"x": 2})
    assert p.read_text(encoding="utf-8") == '{"seq": 5, "x": 1}\n'
    p.write_text('{"seq": 1}\n{"seq": 1}\n', encoding="utf-8")
    with pytest.raises(OSError):
        append_journal_record(str(p), {"x": 2})


def test_skip_state_forgery_cannot_suppress_alert(tmp_path):
    p = str(tmp_path / "j.jsonl")
    sp = JL._skip_state_path(p)
    pathlib.Path(sp).write_text(json.dumps({
        "consecutive_contention_skips": 2,
        "total_contention_skips": 1,
        "alerted_for_streak": True,
        "last_skip_ts": "x\nFORGED LOG LINE"}), encoding="utf-8")
    state = JL._load_skip_state(sp)
    assert "last_skip_ts" not in state
    assert state["total_contention_skips"] >= \
        state["consecutive_contention_skips"]
    alerts = []
    JL._record_contention_skip(p, 3, alerts.append)
    assert len(alerts) == 1


def test_cr_only_journal_not_wiped_by_repair(tmp_path):
    p = tmp_path / "j.jsonl"
    content = b'{"seq": 1}\r{"seq": 2}\r'
    p.write_bytes(content)
    with pytest.raises(OSError), journal_transaction(str(p)):
        pass
    assert p.read_bytes() == content


def test_ancestor_swap_during_transaction_entry_refused(
        tmp_path, monkeypatch):
    sub = tmp_path / "sub"
    sub.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    real_makedirs = os.makedirs

    def swapping_makedirs(path, exist_ok=False):
        if pathlib.Path(path) == sub and sub.is_dir() \
                and not sub.is_symlink():
            os.rename(sub, tmp_path / "sub_real")
            os.symlink(victim, sub)
        return real_makedirs(path, exist_ok=exist_ok)

    monkeypatch.setattr(os, "makedirs", swapping_makedirs)
    with pytest.raises(OSError), journal_transaction(str(sub / "j.jsonl")):
        pass
    assert list(victim.iterdir()) == []


def test_call_with_timeout_homoglyph_label_refused():
    with pytest.raises(ValueError):
        call_with_timeout(lambda: 1, 1.0, label=f"watchd{CYR_A}g")


# ---------------------------------------------------------- honest path

def test_composed_honest_path(tmp_path):
    j = _journal(tmp_path)
    assert _app(j, {"x": 1, "nested": {"y": [1, 2]}}, key="k1")["seq"] == 1
    assert _app(j, {"x": 1, "nested": {"y": [1, 2]}},
                key="k1")["replayed"] is True
    assert _app(j, {"x": 2}, key="k2")["seq"] == 2
    assert j.verify() is True
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == 2 and j2.verify() is True

    p = str(tmp_path / "live.jsonl")
    assert append_journal_record(p, {"type": "open"}) == 1
    with journal_transaction(p):
        assert append_journal_record(p, {"type": "close"}) == 2
    lines = pathlib.Path(p).read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["seq"] for x in lines] == [1, 2]

    assert JA.freshness_seconds(
        "2026-01-01 12:00:00", "2026-01-01 11:58:00", "M1") == 60.0
    assert JA.is_live_decision_source("live_close") is True
    block = JA.trigger_decision_block(
        route="scheduled_scan", source="warmup_scan",
        reason_code="path.trigger_not_fired",
        detector_facts={"gap_idx": 3})
    assert block["route"] == "scheduled_scan"
    assert block["source_is_live_decision"] is False
    assert block["detector_facts"] == {"gap_idx": 3}
