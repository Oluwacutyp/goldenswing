"""Journal5 slice A degenerate audit: NEW fail-open shapes.

Headlines (all proven red on base 9f8a41a):
- a LONGER forged DeterministicJournal chain swapped in under a
  live handle was adopted wholesale (only same-head divergence /
  regression were poison); the next append laundered it.
- a forged frame whose data carried 1e999 (JSON number overflow
  to inf, bypassing parse_constant) plus an unsigned extra field
  verified clean; deep nesting crashed with RecursionError.
- lying int/str subclasses passed fencing (range/__eq__ lies).
- anchor: append chained onto a forged-signature tail, journal
  range gaps and backdated epochs verified clean, unsigned extra
  fields / unknown signers verified clean, FIFO log hung verify.
- journal_audit: a bar a year in the future read freshness 0.0
  ("just now"); a lying str subclass read as a live source.
- compact: timezone offsets decided the drop day in local time,
  not UTC; deep nesting crashed; all-dropped wrote an empty
  "journal" as success.
"""
from __future__ import annotations

import json
import os
import threading
from typing import ClassVar

import compact_journal as CJ
import pytest

from goldenswing.engine import journal as J
from goldenswing.execution import journal_audit as JA
from goldenswing.live import anchor as A
from goldenswing.live import journal_lock as JL


def _auth():
    return J.FencedAuthority(1, 1, "leader", 1, b"s3cret")


def _append(j, data, key=None):
    a = _auth()
    return j.append(epoch=1, term=1, leader_id="leader",
                    token_version=1, token=a.token(), data=data,
                    idempotency_key=key)


def _run_bounded(fn, seconds=5):
    """Run fn in a daemon thread; return (finished, result)."""
    box = {}

    def target():
        try:
            box["result"] = fn()
        except BaseException as exc:  # noqa: BLE001 - test probe
            box["error"] = exc

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds)
    return not t.is_alive(), box


# ---------------------------------------------------------------- journal
def test_longer_forged_chain_swap_is_poison_not_adopted(tmp_path):
    path = str(tmp_path / "j.bin")
    j = J.DeterministicJournal(path, _auth())
    _append(j, {"x": 1}, "k1")
    forged = str(tmp_path / "forged.bin")
    fj = J.DeterministicJournal(forged, _auth())
    for i in range(3):
        _append(fj, {"evil": i}, f"e{i}")
    os.replace(forged, path)
    with pytest.raises(J.CorruptionError):
        _append(j, {"y": 2})
    # Poison is sticky: a second attempt must not adopt either.
    with pytest.raises(J.CorruptionError):
        _append(j, {"y": 3})
    assert j.head == 1


def test_lying_int_and_str_subclasses_fail_fencing():
    class EvilInt(int):
        def __le__(self, other):
            return True

        def __ge__(self, other):
            return True

        def __lt__(self, other):
            return False

    with pytest.raises((TypeError, ValueError)):
        J.FencedAuthority(EvilInt(2 ** 70), 1, "leader", 1, b"s")
    with pytest.raises((TypeError, ValueError)):
        J.fencing_token(b"s", EvilInt(2 ** 70), 1, "leader", 1)
    with pytest.raises((TypeError, ValueError)):
        J.encode_frame(EvilInt(2 ** 70), 1, 1, 1, b"{}",
                       b"\x00" * 32)

    class EvilStr(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("leader")

    auth = _auth()
    evil_token = J.fencing_token(b"s3cret", 1, 1, "mallory", 1)
    with pytest.raises((TypeError, J.FencingError)):
        auth.validate(1, 1, EvilStr("mallory"), 1, evil_token)


def _forged_frame(tmp_path, payload: bytes):
    path = str(tmp_path / "f.bin")
    blob = J.encode_frame(1, 1, 1, 1, payload, b"\x00" * 32)
    with open(path, "wb") as fh:
        fh.write(blob)
    return path


def test_forged_frame_overflow_number_and_extra_field(tmp_path):
    ph = J.payload_hash({"x": None})
    raw = ('{"data":{"x":1e999},"payload_hash":"' + ph +
           '","admin":true}').encode()
    path = _forged_frame(tmp_path, raw)
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(path, _auth())


def test_forged_frame_extra_field_alone(tmp_path):
    ph = J.payload_hash({"x": 1})
    raw = ('{"data":{"x":1},"payload_hash":"' + ph +
           '","admin":true}').encode()
    path = _forged_frame(tmp_path, raw)
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(path, _auth())


def test_forged_frame_deep_nesting_is_corruption_not_crash(tmp_path):
    deep = (b'{"data":{"a":' + b"[" * 1500 + b"]" * 1500 +
            b'},"payload_hash":"' + b"0" * 64 + b'"}')
    path = _forged_frame(tmp_path, deep)
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(path, _auth())


def test_deep_nested_payload_hash_typed_error():
    deep = cur = {}
    for _ in range(300):
        cur["a"] = {}
        cur = cur["a"]
    with pytest.raises((TypeError, ValueError)):
        J.payload_hash(deep)


def test_fifo_journal_path_refused_not_hung(tmp_path):
    path = str(tmp_path / "fifo.bin")
    os.mkfifo(path)
    finished, box = _run_bounded(
        lambda: J.DeterministicJournal(path, _auth()))
    assert finished, "FIFO journal path hung the open"
    assert isinstance(box.get("error"), (OSError, J.JournalError))


def test_hardlink_alias_shares_append_lock(tmp_path):
    path = str(tmp_path / "d1.bin")
    j = J.DeterministicJournal(path, _auth())
    _append(j, {"a": 1})
    alias = str(tmp_path / "d2.bin")
    os.link(path, alias)
    assert J._lock_for_path(path) is J._lock_for_path(alias)


# ---------------------------------------------------------------- anchor
def test_anchor_append_refuses_forged_prev(tmp_path):
    path = tmp_path / "a.jsonl"
    store = A.AnchorStore(str(path))
    store.append_epoch(["aa" * 32])
    rec = json.loads(path.read_text())
    rec["signatures"] = {"signer-1": "00" * 32,
                         "signer-2": "00" * 32}
    path.write_text(json.dumps(rec) + "\n")
    with pytest.raises((TypeError, ValueError)):
        A.AnchorStore(str(path)).append_epoch(["bb" * 32])
    assert len(path.read_text().strip().splitlines()) == 1


def test_anchor_range_gap_fails_verify_and_append(tmp_path):
    path = tmp_path / "a.jsonl"
    store = A.AnchorStore(str(path))
    store.append_epoch(["aa" * 32], journal_from=1, journal_to=1)
    with pytest.raises((TypeError, ValueError)):
        store.append_epoch(["bb" * 32], journal_from=50,
                           journal_to=50)
    # A hand-built gapped log (validly signed) still fails verify.
    store2 = A.AnchorStore(str(tmp_path / "b.jsonl"))
    store2.append_epoch(["aa" * 32], journal_from=1, journal_to=1)
    rec = json.loads((tmp_path / "b.jsonl").read_text())
    # Re-sign a second epoch claiming 50-50 via a fresh store
    # whose first epoch is the gap start, then splice lines.
    store3 = A.AnchorStore(str(tmp_path / "c.jsonl"))
    store3.append_epoch(["bb" * 32], journal_from=50, journal_to=50)
    gap_rec = json.loads((tmp_path / "c.jsonl").read_text())
    gap_rec["anchor_seq"] = 2
    gap_rec["prev_epoch_root"] = rec["epoch_root"]
    gap_rec["epoch_root"] = A.chain_epoch_root(
        rec["epoch_root"], gap_rec["merkle_root"])
    gap_rec["signatures"] = store2.signer.sign(
        A._signing_message(gap_rec))
    with open(tmp_path / "b.jsonl", "a") as fh:
        fh.write(json.dumps(gap_rec) + "\n")
    ok, _reason = A.AnchorStore(
        str(tmp_path / "b.jsonl")).verify_chain()
    assert ok is False


def test_anchor_extra_field_and_unknown_signer_fail_verify(tmp_path):
    path = tmp_path / "a.jsonl"
    store = A.AnchorStore(str(path))
    store.append_epoch(["aa" * 32])
    rec = json.loads(path.read_text())
    rec["admin"] = True
    rec["signatures"]["signer-9"] = "00" * 32
    path.write_text(json.dumps(rec) + "\n")
    ok, _reason = A.AnchorStore(str(path)).verify_chain()
    assert ok is False


def test_anchor_backdated_epoch_refused(tmp_path):
    store = A.AnchorStore(str(tmp_path / "a.jsonl"))
    store.append_epoch(["aa" * 32],
                       timestamp="2026-01-02T00:00:00+00:00")
    with pytest.raises((TypeError, ValueError)):
        store.append_epoch(["bb" * 32],
                           timestamp="2020-01-01T00:00:00+00:00")


def test_anchor_signer_cap_and_control_ids():
    with pytest.raises((TypeError, ValueError)):
        A.ThresholdSigner(n=100000, m=1)
    with pytest.raises((TypeError, ValueError)):
        A.ThresholdSigner(signer_ids=("a\x1b[31m", "b", "c"))
    with pytest.raises((TypeError, ValueError)):
        A.leaf_hash(1, "aa" * 32, "2026-01-01\x00junk")


def test_anchor_fifo_verify_false_not_hung(tmp_path):
    path = str(tmp_path / "fifo.jsonl")
    os.mkfifo(path)
    finished, box = _run_bounded(
        lambda: A.AnchorStore(path).verify_chain())
    assert finished, "FIFO anchor log hung verify_chain"
    assert box.get("result", (False,))[0] is False


def test_anchor_publisher_refuses_empty_record_and_fifo(tmp_path):
    pub = A.AnchorPublisher(str(tmp_path / "pub"))
    with pytest.raises((TypeError, ValueError)):
        pub.publish({})
    with pytest.raises((TypeError, ValueError)):
        pub.publish({"anchor_seq": "1", "epoch_root": "zz"})
    out_dir = tmp_path / "pub" / "local"
    out_dir.mkdir(parents=True, exist_ok=True)
    fifo = out_dir / "epochs.jsonl"
    if not fifo.exists():
        os.mkfifo(fifo)
    rec = {"anchor_seq": 1, "epoch_root": "aa" * 32}
    finished, box = _run_bounded(lambda: pub.publish(rec))
    assert finished, "FIFO epochs file hung publish"
    assert isinstance(box.get("error"), (OSError, ValueError))


# ---------------------------------------------------------- journal_audit
def test_freshness_future_bar_is_none_not_zero():
    import pandas as pd

    now = pd.Timestamp("2026-01-01T00:00:00Z")
    assert JA.freshness_seconds(
        now, pd.Timestamp("2027-01-01T00:00:00Z"), "M1") is None
    # Bar still forming (close within one period ahead): 0.0.
    assert JA.freshness_seconds(
        now, pd.Timestamp("2025-12-31T23:59:30Z"), "M1") == 0.0


def test_lying_source_str_is_not_live():
    class EvilStr(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("live_close")

    assert JA.is_live_decision_source(EvilStr("warmup_scan")) is False
    block = JA.trigger_decision_block(
        route="r", source=EvilStr("warmup_scan"), reason_code=None,
        detector_facts={"x": float("nan"), "k" * 5000: 1,
                        "nested": {"a": 1}, "ok": 2})
    assert block["source_is_live_decision"] is False
    assert block["source"] == "warmup_scan"
    assert block["detector_facts"] == {"x": None, "ok": 2}


def test_detector_facts_control_and_huge_key():
    class Sig:
        live_context: ClassVar = {
            "k" * 5000: "v", "note": "a\nb\x1b[31m", "good": 1}

    facts = JA.detector_facts(Sig())
    assert "k" * 5000 not in facts
    assert facts["good"] == 1
    assert "\n" not in facts["note"] and "\x1b" not in facts["note"]


# ----------------------------------------------------------- journal_lock
def test_huge_int_record_creates_no_journal(tmp_path):
    path = str(tmp_path / "y.jsonl")
    record = {"x": 10 ** 5000}
    with pytest.raises((TypeError, ValueError)):
        JL.append_journal_record(path, record)
    assert not os.path.exists(path)
    assert "seq" not in record


def test_deep_record_typed_error(tmp_path):
    deep = cur = {}
    for _ in range(300):
        cur["a"] = {}
        cur = cur["a"]
    with pytest.raises((TypeError, ValueError)):
        JL.append_journal_record(str(tmp_path / "d.jsonl"), deep)


def test_fifo_lock_path_clear_refusal(tmp_path):
    journal = str(tmp_path / "z.jsonl")
    os.mkfifo(journal + ".lock")
    with pytest.raises(OSError, match="not a regular file"), \
            JL.journal_transaction(journal, blocking=False):
        pass


def test_symlink_lock_path_refused(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("keep")
    journal = str(tmp_path / "z.jsonl")
    os.symlink(str(target), journal + ".lock")
    with pytest.raises(OSError), \
            JL.journal_transaction(journal, blocking=False):
        pass
    assert target.read_text() == "keep"


def test_skip_count_huge_is_reset(tmp_path):
    path = str(tmp_path / "s.skips.json")
    with open(path, "w") as fh:
        json.dump({"consecutive_contention_skips": 10 ** 100,
                   "total_contention_skips": 10 ** 100}, fh)
    state = JL._load_skip_state(path)
    assert state["consecutive_contention_skips"] <= 10 ** 9
    assert state["total_contention_skips"] <= 10 ** 9


def test_tick_policy_caps_and_blocking_type(tmp_path):
    path = str(tmp_path / "t.jsonl")
    with pytest.raises((TypeError, ValueError)):
        JL.run_tick_guarded(path, lambda p: 1, retry_delay_s=1e308)
    with pytest.raises((TypeError, ValueError)):
        JL.run_tick_guarded(path, lambda p: 1,
                            retry_attempts=10 ** 9)
    with pytest.raises((TypeError, ValueError)), \
            JL.journal_transaction(path, blocking="yes"):
        pass


# ---------------------------------------------------------------- compact
def test_compact_timezone_decides_utc_day():
    # 2020-01-02T00:30+14:00 is 2020-01-01 UTC: older than cutoff.
    line = json.dumps({"type": "book_judgment",
                       "ts": "2020-01-02T00:30:00+14:00"}).encode()
    assert CJ._is_droppable(line, "2020-01-02") is True
    # 2020-01-01T23:30-12:00 is 2020-01-02 UTC: not older, keep.
    line = json.dumps({"type": "book_judgment",
                       "ts": "2020-01-01T23:30:00-12:00"}).encode()
    assert CJ._is_droppable(line, "2020-01-02") is False


def test_compact_deep_line_kept_not_crash():
    line = (b'{"type":"book_judgment","ts":"2020-01-01","x":'
            + b"[" * 1500 + b"]" * 1500 + b"}")
    assert CJ._is_droppable(line, "2026-01-01") is False


def test_compact_all_dropped_refuses_empty_result(tmp_path):
    src = tmp_path / "c.jsonl"
    dst = tmp_path / "c.out.jsonl"
    src.write_text(json.dumps(
        {"type": "book_judgment", "ts": "2020-01-01"}) + "\n")
    rc = CJ.main([str(src), str(dst), "--cutoff", "2026-01-01"])
    assert rc == 2
    assert not dst.exists()


# ------------------------------------------------------------- rehearsal
def test_composed_write_crash_recover_audit_compact(tmp_path):
    # Deterministic journal: write, torn tail, recover, verify.
    path = str(tmp_path / "j.bin")
    j = J.DeterministicJournal(path, _auth())
    _append(j, {"n": 1}, "a")
    _append(j, {"n": 2}, "b")
    with open(path, "ab") as fh:
        fh.write(b"GSJ1partial-torn-frame")
    j2 = J.DeterministicJournal(path, _auth())
    assert j2.head == 2 and j2.verify() is True
    _append(j2, {"n": 3}, "c")
    assert j2.verify() is True
    # Anchor the head; chain verifies.
    store = A.AnchorStore(str(tmp_path / "anchors.jsonl"))
    store.append_epoch([j2.head_chain_hex], journal_from=3,
                       journal_to=3)
    ok, _reason = store.verify_chain()
    assert ok is True
    # JSONL side: append, torn tail, recover, compact, keep trades.
    jpath = str(tmp_path / "mt5.jsonl")
    assert JL.append_journal_record(
        jpath, {"type": "open", "ts": "2026-01-01"}) == 1
    with open(jpath, "a") as fh:
        fh.write('{"type":"open","ts":"2026-01-0')  # torn, no \n
    assert JL.append_journal_record(
        jpath, {"type": "book_judgment",
                "ts": "2020-01-01"}) == 2
    dst = str(tmp_path / "compact.jsonl")
    assert CJ.main([jpath, dst, "--cutoff", "2026-01-01"]) == 0
    with open(dst) as fh:
        kept = [json.loads(line) for line in fh if line.strip()]
    assert [r["type"] for r in kept] == ["open", "compaction_pad"]
    assert kept[1]["seq"] == 2  # pad holds dropped seq; next append is 3
    # Corrupt a middle byte: never reads clean again.
    with open(path, "rb") as fh:
        raw = bytearray(fh.read())
    raw[len(raw) // 2] ^= 0xFF
    with open(path, "wb") as fh:
        fh.write(bytes(raw))
    assert j2.verify() is False
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(path, _auth())
