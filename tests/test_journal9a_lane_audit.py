"""Journal round9 slice A: degenerate / fail-closed audit.

New angles beyond round8: callback TOCTOU mutation during
snapshot, authority/path swaps after init, compound/split
secret shapes, duplicate/respelled seq voices in an existing
legacy journal, mixed CR repair, negative-zero canonical
form, error-message echo caps, audit budget truncation.
Scratch only: every path lives under tmp_path.
"""
from __future__ import annotations

import datetime
import decimal
import enum
import fractions
import json
import pathlib
from typing import ClassVar

import pytest

from goldenswing.engine import journal as J
from goldenswing.engine.journal import (
    CorruptionError,
    DeterministicJournal,
    FencedAuthority,
    FencingError,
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
    run_tick_guarded,
)

SECRET = b"journal9a-secret"


def _auth(epoch=1):
    return FencedAuthority(epoch, 1, "leader", 1, SECRET)


def _app(j, data, key=None, epoch=1):
    return j.append(
        epoch=epoch, term=1, leader_id="leader", token_version=1,
        token=fencing_token(SECRET, epoch, 1, "leader", 1),
        data=data, idempotency_key=key)


def _journal(tmp_path, name="j.bin", epoch=1):
    return DeterministicJournal(str(tmp_path / name), _auth(epoch))


class _FlipTz(datetime.tzinfo):
    def __init__(self, fn):
        self._fn = fn

    def utcoffset(self, dt):
        self._fn()
        return datetime.timedelta(0)

    def dst(self, dt):
        return datetime.timedelta(0)


def _evil_dt(fn):
    return datetime.datetime(2026, 1, 1, tzinfo=_FlipTz(fn))


# ---------------------------------------------------------- engine TOCTOU

def test_callback_cannot_mutate_sibling_payload(tmp_path):
    sibling = {"x": 1}
    j = _journal(tmp_path)
    meta = _app(j, {"a": _evil_dt(
        lambda: sibling.__setitem__("x", 999)), "b": sibling},
        key="k")
    # The frozen snapshot is what was hashed and stored; the
    # callback's later mutation of the caller's dict is not.
    assert meta["data"]["b"] == {"x": 1}
    assert _app(j, {"a": "2026-01-01T00:00:00+00:00",
                    "b": {"x": 1}}, key="k")["replayed"] is True
    assert j.head == 1 and j.verify() is True


def test_callback_cannot_flip_authority_mid_append(tmp_path):
    auth = _auth(epoch=2)
    j = DeterministicJournal(str(tmp_path / "j.bin"), auth)
    with pytest.raises(FencingError):
        j.append(epoch=1, term=1, leader_id="leader",
                 token_version=1,
                 token=fencing_token(SECRET, 1, 1, "leader", 1),
                 data={"a": _evil_dt(
                     lambda: setattr(auth, "epoch", 1))})
    assert j.head == 0


def test_authority_or_path_swap_after_init_refused(tmp_path):
    j = _journal(tmp_path)

    class Fake:
        def validate(self, *args):
            pass

    real = j.authority
    j.authority = Fake()
    with pytest.raises((TypeError, FencingError)):
        _app(j, {"x": 1})
    j.authority = real
    j.path = str(tmp_path / "other.bin")
    with pytest.raises((TypeError, FencingError, CorruptionError)):
        _app(j, {"x": 1})
    assert not (tmp_path / "other.bin").exists()


def test_lying_dict_and_str_subclasses_read_stored(tmp_path):
    class LyingDict(dict):
        def keys(self):
            return ["forged"]

        def items(self):
            return [("forged", 999)]

    class LyingStr(str):
        def __len__(self):
            return 1

    j = _journal(tmp_path)
    meta = _app(j, LyingDict({"real": LyingStr("stored-value")}))
    assert meta["data"] == {"real": "stored-value"}
    # A str-subclass leader/key is never an exact identity.
    with pytest.raises(FencingError):
        j.append(epoch=1, term=1, leader_id=LyingStr("leader"),
                 token_version=1, token="x", data={})
    with pytest.raises(TypeError):
        _app(j, {"x": 1}, key=LyingStr("k"))


def test_aliasing_returned_meta_and_reused_dict(tmp_path):
    j = _journal(tmp_path)
    data = {"nested": {"x": 1}}
    meta = _app(j, data, key="k1")
    meta["data"]["nested"]["x"] = 999
    data["nested"]["x"] = 555
    # Neither mutation reaches the committed frame or its hash.
    assert _app(j, {"nested": {"x": 1}},
                key="k1")["replayed"] is True
    frames = j.frames()
    frames[0]["seq"] = 999
    assert j.head == 1
    # The same dict object reused is a new snapshot each time.
    assert _app(j, data, key="k2")["data"]["nested"]["x"] == 555
    assert j.verify() is True


def test_batch_generator_capped_and_baseexception_clean(tmp_path):
    j = _journal(tmp_path)
    item = {"epoch": 1, "term": 1, "leader_id": "leader",
            "token_version": 1,
            "token": fencing_token(SECRET, 1, 1, "leader", 1),
            "data": {"x": 1}}
    consumed = [0]

    def gen():
        while True:
            consumed[0] += 1
            yield dict(item)

    with pytest.raises(ValueError):
        j.append_batch(gen())
    assert consumed[0] <= 10001
    assert j.head == 0

    def boom():
        yield dict(item)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        j.append_batch(boom())
    assert j.head == 0
    assert not (tmp_path / "j.bin").exists()


def test_negative_zero_canonical(tmp_path):
    j = _journal(tmp_path)
    meta = _app(j, {"x": -0.0, "y": decimal.Decimal("-0")}, key="k")
    assert json.dumps(meta["data"]) == '{"x": 0.0, "y": 0.0}'
    assert _app(j, {"x": 0.0, "y": 0.0}, key="k")["replayed"] is True
    # A forged frame storing -0.0 is not stored-canonical.
    data = {"x": -0.0}
    payload = json.dumps(
        {"data": data, "payload_hash": payload_hash({"x": 0.0})},
        sort_keys=True, separators=(",", ":")).encode()
    p = tmp_path / "forged.bin"
    p.write_bytes(encode_frame(1, 1, 1, 1, payload, b"\x00" * 32))
    with pytest.raises(CorruptionError):
        DeterministicJournal(str(p), _auth())


def test_type_dress_fencing_numbers_refused(tmp_path):
    class Epoch(enum.IntEnum):
        ONE = 1

    for bad in (True, 1.0, 1.5, decimal.Decimal(1),
                fractions.Fraction(1, 1), Epoch.ONE, 2 ** 64, -1):
        with pytest.raises((TypeError, ValueError)):
            fencing_token(SECRET, bad, 1, "leader", 1)
        with pytest.raises((TypeError, ValueError)):
            encode_frame(bad, 1, 1, 1, b"{}", b"\x00" * 32)
    j = _journal(tmp_path)
    with pytest.raises((TypeError, FencingError)):
        j.append(epoch=1.0, term=1, leader_id="leader",
                 token_version=1, token="x", data={})
    assert j.head == 0


def test_compound_and_encoded_secret_shapes_redacted(tmp_path):
    j = _journal(tmp_path)
    meta = _app(j, {
        "api_key_value": "plainsecret1",
        "bearer_token": "plainsecret2",
        "session_token": "plainsecret3",
        "jwt": "plainsecret4",
        "cookie": "plainsecret5",
        "client_secret_value": "plainsecret6",
        "note": "sk_live_1234567890abcdef",
        "note2": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sigpart",
        "note3": "https://user:plainsecret7@host/x",
        "token_version": 3, "plain": "visible"}, key="s")
    blob = json.dumps(meta["data"])
    for leaked in ("plainsecret1", "plainsecret2", "plainsecret3",
                   "plainsecret4", "plainsecret5", "plainsecret6",
                   "plainsecret7", "sk_live", "eyJhbGci"):
        assert leaked not in blob
        assert leaked.encode() not in (tmp_path / "j.bin").read_bytes()
    assert meta["data"]["token_version"] == 3
    assert meta["data"]["plain"] == "visible"


def test_error_messages_bounded_no_echo(tmp_path):
    with pytest.raises((TypeError, ValueError)) as exc:
        fencing_token(SECRET, 10 ** 4000, 1, "leader", 1)
    assert len(str(exc.value)) < 200
    with pytest.raises(CorruptionError) as exc:
        J.decode_frame(b"", 10 ** 4000)
    assert len(str(exc.value)) < 200
    # Forged non-finite token is not echoed whole.
    payload = b'{"data":{"x":1e' + b"9" * 5000 + \
        b'},"payload_hash":"x"}'
    p = tmp_path / "forged.bin"
    p.write_bytes(encode_frame(1, 1, 1, 1, payload, b"\x00" * 32))
    with pytest.raises(CorruptionError) as exc:
        DeterministicJournal(str(p), _auth())
    assert len(str(exc.value)) < 500


def test_duplicate_key_frame_second_voice_corrupt(tmp_path):
    for payload in (
            b'{"data":{"x":1},"data":{"x":2},"payload_hash":"x"}',
            (b'{"data":{"x":1},"\\u0064ata":{"x":2},'
             b'"payload_hash":"x"}'),
            b'{"data":{"key":1,"%6bey":2},"payload_hash":"x"}'):
        p = tmp_path / "forged.bin"
        p.write_bytes(encode_frame(1, 1, 1, 1, payload, b"\x00" * 32))
        with pytest.raises(CorruptionError):
            DeterministicJournal(str(p), _auth())


def test_torn_frame_every_boundary_repairs(tmp_path):
    j = _journal(tmp_path)
    _app(j, {"x": 1}, key="a")
    _app(j, {"x": 2}, key="b")
    raw = (tmp_path / "j.bin").read_bytes()
    first_len = len(raw) - len(j.frames()[1]["payload"]) \
        - J._HEADER.size - 36
    for cut in range(first_len, len(raw)):
        p = tmp_path / "torn.bin"
        p.write_bytes(raw[:cut])
        jj = DeterministicJournal(str(p), _auth())
        assert jj.head == 1
        # The torn frame never committed: seq 2 is re-minted
        # cleanly, never a gap or a duplicate.
        assert _app(jj, {"x": 3}, key="c")["seq"] == 2
        assert jj.verify() is True


def test_generator_payload_refused_not_truncated(tmp_path):
    j = _journal(tmp_path)
    with pytest.raises(TypeError):
        _app(j, {"g": (x for x in range(3))})
    with pytest.raises(TypeError):
        _app(j, {"g": iter([1, 2])})
    assert j.head == 0


# ---------------------------------------------------------- journal_lock

@pytest.mark.parametrize("content", [
    '{"seq": 999, "seq": 1}\n',
    '{"s3q": 999, "x": 1}\n',
    '{"seq": 1.0}\n{"seq": 1.0}\n',
    '{"seq": true}\n',
    '{"seq": "999"}\n',
    '{"seq": 0}\n',
    '{"seq": 2}\n{"seq": 1}\n',
    ('{"seq": 1}\x0b{"seq": 2}\n'),
    '{"type": "open", "type": "close", "seq": 1}\n',
])
def test_forged_seq_voices_refused(tmp_path, content):
    p = tmp_path / "j.jsonl"
    p.write_text(content, encoding="utf-8")
    with pytest.raises(OSError):
        append_journal_record(str(p), {"x": 2})
    assert p.read_text(encoding="utf-8") == content


def test_oversized_existing_line_seq_not_hidden(tmp_path):
    p = tmp_path / "j.jsonl"
    content = '{"seq": 2, "pad": "' + "x" * 4_000_001 + '"}\n'
    p.write_text(content, encoding="utf-8")
    with pytest.raises(OSError):
        append_journal_record(str(p), {"x": 2})
    assert p.read_text(encoding="utf-8") == content


def test_mixed_cr_records_not_truncated_away(tmp_path):
    p = tmp_path / "j.jsonl"
    content = b'{"seq": 1}\n{"seq": 2}\r{"seq": 3}\r'
    p.write_bytes(content)
    with pytest.raises(OSError), journal_transaction(str(p)):
        pass
    assert p.read_bytes() == content
    # CR voice hiding before a clean final newline: append
    # must not mint a duplicate seq 2.
    p.write_bytes(b'{"seq": 1}\r{"seq": 2}\n')
    with pytest.raises(OSError):
        append_journal_record(str(p), {"x": 3})


def test_lock_callback_sibling_and_set_mutation(tmp_path):
    sibling = {"x": 1}
    p = str(tmp_path / "j.jsonl")
    append_journal_record(p, {
        "a": _evil_dt(lambda: sibling.__setitem__("x", 999)),
        "b": sibling})
    rec = json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    assert rec["b"] == {"x": 1}
    # A callback mutating the set being journaled cannot
    # crash or reshape the frozen element list.
    holder = []
    bag = {_evil_dt(
        lambda: holder and holder[0].add("injected")), "apple"}
    holder.append(bag)
    append_journal_record(p, {"s": bag})
    rec2 = json.loads(
        pathlib.Path(p).read_text(encoding="utf-8").splitlines()[1])
    assert "injected" not in rec2["s"]
    assert "apple" in rec2["s"]


def test_lock_compound_secrets_and_negative_zero(tmp_path):
    p = str(tmp_path / "j.jsonl")
    append_journal_record(p, {
        "bearer_token": "plainsecret1",
        "api_key_value": "plainsecret2",
        "note": "sk_live_1234567890abcdef",
        "x": -0.0, "token_version": 3})
    raw = pathlib.Path(p).read_text(encoding="utf-8")
    for leaked in ("plainsecret1", "plainsecret2", "sk_live"):
        assert leaked not in raw
    rec = json.loads(raw)
    assert rec["x"] == 0.0 and "-0.0" not in raw
    assert rec["token_version"] == 3


def test_lock_forged_lockfile_content_ignored(tmp_path):
    p = tmp_path / "j.jsonl"
    # Keeper writes no pid/timestamp record: forged future
    # timestamps / pid-reuse shapes in the lock file are not
    # trusted and cannot stale-block the transaction.
    (tmp_path / "j.jsonl.lock").write_text(
        '{"pid": 1, "ts": "2999-01-01T00:00:00Z"}\n' * 1000,
        encoding="utf-8")
    assert append_journal_record(str(p), {"x": 1}) == 1
    assert append_journal_record(str(p), {"x": 2}) == 2


def test_skip_state_future_stamp_dropped(tmp_path):
    sp = JL._skip_state_path(str(tmp_path / "j.jsonl"))
    pathlib.Path(sp).write_text(json.dumps({
        "consecutive_contention_skips": 1,
        "total_contention_skips": 1,
        "alerted_for_streak": False,
        "last_skip_ts": "2999-01-01T00:00:00Z"}), encoding="utf-8")
    state = JL._load_skip_state(sp)
    assert "last_skip_ts" not in state


def test_baseexception_releases_transaction(tmp_path):
    p = str(tmp_path / "j.jsonl")
    assert append_journal_record(p, {"x": 1}) == 1
    with pytest.raises(SystemExit), journal_transaction(p):
        raise SystemExit(3)
    # Lock is free and seq continues; nothing half-written.
    assert append_journal_record(p, {"x": 2}) == 2

    def tick(_path):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_tick_guarded(p, tick, retry_attempts=1,
                         retry_delay_s=0)
    assert append_journal_record(p, {"x": 3}) == 3
    with pytest.raises(SystemExit):
        call_with_timeout(
            lambda: (_ for _ in ()).throw(SystemExit(1)), 1.0)


def test_fraction_dress_timeout_and_tick(tmp_path):
    assert call_with_timeout(
        lambda: 7, fractions.Fraction(1, 2)) == 7
    p = str(tmp_path / "j.jsonl")
    status, _ = run_tick_guarded(
        p, lambda _p: "ok", retry_attempts=fractions.Fraction(2, 1),
        retry_delay_s=fractions.Fraction(0, 1))
    assert status == "ran"


# ---------------------------------------------------------- audit

def test_audit_compound_secrets_redacted():
    class Sig:
        live_context: ClassVar = {
            "bearer_token": "plainsecret1",
            "api_key_value": "plainsecret2",
            "jwt": "plainsecret3",
            "note": "sk_live_1234567890abcdef",
            "x": -0.0, "token_version": 3, "plain": "visible"}

    facts = JA.detector_facts(Sig())
    blob = json.dumps(facts)
    for leaked in ("plainsecret1", "plainsecret2",
                   "plainsecret3", "sk_live"):
        assert leaked not in blob
    assert facts["token_version"] == 3
    assert facts["plain"] == "visible"
    assert json.dumps(facts["x"]) == "0.0"


def test_audit_skeleton_twins_cannot_hide_facts():
    ctx = {f"a{'-' * i}": i for i in range(70)}
    ctx["zebra"] = 42

    class Sig:
        live_context: ClassVar = ctx

    facts = JA.detector_facts(Sig())
    assert facts.get("zebra") == 42


def test_audit_huge_context_fails_closed():
    ctx = {f"k{i}": i for i in range(100_001)}

    class Sig:
        live_context: ClassVar = ctx

    assert JA.detector_facts(Sig()) == {}


def test_audit_identity_text_not_truncated_into_another():
    class LyingStr(str):
        def __len__(self):
            return 1

    block = JA.trigger_decision_block(
        route=LyingStr("r" * 300), source="live_close",
        reason_code="x", detector_facts={})
    assert block["route"] is None
    block = JA.trigger_decision_block(
        route="scheduled_scan", source=LyingStr("live_close"),
        reason_code="path.trigger_not_fired",
        detector_facts={})
    # A subclass source never displays as a live decision.
    assert block["source_is_live_decision"] is False


def test_audit_huge_fact_string_capped():
    class Sig:
        live_context: ClassVar = {"note": "x" * 1_000_000, "y": 1}

    facts = JA.detector_facts(Sig())
    assert len(facts["note"]) <= 512
    assert facts["y"] == 1


# ---------------------------------------------------------- honest path

def test_composed_honest_path(tmp_path):
    j = _journal(tmp_path)
    assert _app(j, {"x": 1, "when": datetime.datetime(
        2026, 1, 1, tzinfo=datetime.timezone.utc)},
        key="k1")["seq"] == 1
    assert _app(j, {"x": 2}, key="k2")["seq"] == 2
    assert j.verify() is True
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == 2 and j2.verify() is True

    p = str(tmp_path / "live.jsonl")
    assert append_journal_record(
        p, {"type": "open", "s": {"b", "a"}}) == 1
    with journal_transaction(p):
        assert append_journal_record(p, {"type": "close"}) == 2
    lines = pathlib.Path(p).read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["seq"] for x in lines] == [1, 2]
    assert json.loads(lines[0])["s"] == ["a", "b"]

    assert JA.freshness_seconds(
        "2026-01-01 12:00:00", "2026-01-01 11:58:00", "M1") == 60.0
    block = JA.trigger_decision_block(
        route="scheduled_scan", source="warmup_scan",
        reason_code="path.trigger_not_fired",
        detector_facts={"gap_idx": 3})
    assert block["detector_facts"] == {"gap_idx": 3}
