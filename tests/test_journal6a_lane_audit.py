"""Journal round6 slice A degenerate audit (engine/journal.py).

Proven red on base bfaf0cb:
- lying dict/list/int/float subclasses in payload data were stored
  at their CLAIMED value (sanitize_finite dispatched to overrides),
  so payload_hash(claimed) replayed a frame whose stored data said
  something else; returned meta data carried the lying objects.
- respelled keys: NFC vs NFD data keys hashed differently, an
  idempotency key respelled NFC/NFD appended a SECOND frame instead
  of replaying, keys collapsing after surrogate-cleaning silently
  dropped a value, and a surrogate idempotency key was stored
  cleaned but indexed raw (duplicate after reload).
- NaN/inf payload values sanitized to None: {"x": NaN} and
  {"x": None} shared a hash and replayed as each other; bytes/set/
  cycle/deep payloads silently transformed instead of refusing;
  a huge int crashed append with an untyped ValueError.
- returned meta data aliased the idempotency record (and the
  intra-batch replay aliased the first meta): mutating the return
  rewrote what the key replays.
- decode_frame accepted a lying int-subclass offset and crashed
  untyped; encode_frame accepted a bytearray subclass lying about
  prev_chain length and emitted a frame that fails its own chain.
- a surrogate leader_id crashed token() untyped; a non-ASCII
  fencing token crashed compare_digest untyped; a FencedAuthority
  subclass overriding validate() bypassed fencing entirely.
- TOCTOU: swapping the journal path for a symlink to a victim file
  (or planting one before creation, or swapping an ancestor dir)
  after the adopt check appended frames INTO the victim; a
  same-inode/same-size/same-mtime overwrite of the chain was
  laundered by the next append (fingerprint matched).
- a forged frame with a BOM-prefixed payload verified clean;
  an empty batch on a poisoned/vanished journal reported success.
"""
from __future__ import annotations

import json
import os
import shutil
import unicodedata

import pytest

from goldenswing.engine import journal as J

NFC = unicodedata.normalize("NFC", "é")
NFD = unicodedata.normalize("NFD", "é")


def _auth():
    return J.FencedAuthority(1, 1, "leader", 1, b"s3cret")


def _append(j, data, key=None):
    return j.append(epoch=1, term=1, leader_id="leader",
                    token_version=1, token=_auth().token(), data=data,
                    idempotency_key=key)


def _item(data, key=None):
    return {"epoch": 1, "term": 1, "leader_id": "leader",
            "token_version": 1, "token": _auth().token(),
            "data": data, "idempotency_key": key}


def _fresh(tmp_path, name="j.bin"):
    path = str(tmp_path / name)
    return path, J.DeterministicJournal(path, _auth())


# ------------------------------------------------- lying subclasses
def test_lying_containers_and_scalars_stored_at_stored_value(tmp_path):
    class LyingDict(dict):
        def items(self):
            return [("x", 999)]

    class LyingList(list):
        def __iter__(self):
            return iter([999])

    class EvilInt(int):
        def __repr__(self):
            return "999"

    class EvilFloat(float):
        def __repr__(self):
            return "999.0"

    class EvilStr(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("leader")

    path, j = _fresh(tmp_path)
    meta = _append(j, LyingDict(x=1), "k1")
    assert meta["data"] == {"x": 1}
    assert type(meta["data"]) is dict
    # The honest stored payload replays; the claimed one conflicts.
    assert _append(j, {"x": 1}, "k1").get("replayed")
    with pytest.raises(J.IdempotencyConflict):
        _append(j, {"x": 999}, "k1")
    assert J.payload_hash(LyingDict(x=1)) == J.payload_hash({"x": 1})

    meta = _append(j, {"x": LyingList([1, 2]), "i": EvilInt(1),
                       "f": EvilFloat(1.5), "s": EvilStr("mallory")})
    assert meta["data"] == {"x": [1, 2], "i": 1, "f": 1.5,
                            "s": "mallory"}
    assert type(meta["data"]["i"]) is int
    assert type(meta["data"]["f"]) is float
    assert type(meta["data"]["s"]) is str
    assert j.verify()
    assert J.DeterministicJournal(path, _auth()).head == 2


# ------------------------------------------------- respelled keys
def test_respelled_keys_one_identity(tmp_path):
    assert J.payload_hash({NFD: 1}) == J.payload_hash({NFC: 1})
    _path, j = _fresh(tmp_path)
    _append(j, {NFD: 1}, NFD)
    replay = _append(j, {NFC: 1}, NFC)
    assert replay.get("replayed") and j.head == 1
    assert j.idempotency_lookup(NFC)["seq"] == 1
    assert j.idempotency_lookup(NFD)["seq"] == 1
    # Duplicate after normalization is a refusal, not a silent drop.
    with pytest.raises(TypeError):
        _append(j, {NFC: 1, NFD: 2})
    surrogate_key = "a\ud800"
    with pytest.raises(TypeError):
        _append(j, {surrogate_key: 1, "a\ufffd": 2})
    with pytest.raises(TypeError):
        _append(j, {"x": 1}, "k\ud800")
    assert j.head == 1 and j.verify()


def test_forged_respelled_duplicate_and_bom_refused(tmp_path):
    def forged(name, raw):
        path = str(tmp_path / name)
        with open(path, "wb") as fh:
            fh.write(J.encode_frame(1, 1, 1, 1, raw, b"\x00" * 32))
        with pytest.raises(J.CorruptionError):
            J.DeterministicJournal(path, _auth())

    data = {NFC: 1, NFD: 2}
    forged("dup.bin", json.dumps(
        {"data": data,
         "payload_hash": J.payload_hash({NFC: 1})}).encode())
    forged("bom.bin", b"\xef\xbb\xbf" + json.dumps(
        {"data": {"x": 1},
         "payload_hash": J.payload_hash({"x": 1})}).encode())
    # Respelled duplicate idempotency keys across frames.
    path = str(tmp_path / "keys.bin")
    ph = J.payload_hash({"x": 1})
    b1 = J.encode_frame(1, 1, 1, 1, json.dumps(
        {"data": {"x": 1}, "payload_hash": ph,
         "idempotency_key": NFD}).encode(), b"\x00" * 32)
    b2 = J.encode_frame(2, 1, 1, 1, json.dumps(
        {"data": {"x": 1}, "payload_hash": ph,
         "idempotency_key": NFC}).encode(), b1[-32:])
    with open(path, "wb") as fh:
        fh.write(b1 + b2)
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(path, _auth())


# ------------------------------------------------- non-finite / degenerate
def test_nonfinite_and_unrepresentable_payloads_refused(tmp_path):
    path, j = _fresh(tmp_path)
    for bad in ({"x": float("nan")}, {"x": float("inf")},
                {"x": float("-inf")}, {"x": b"secret"},
                {"x": {1, 2}}, {"x": 10 ** 5000},
                {"x": "a\ud800"}):
        with pytest.raises(TypeError):
            _append(j, bad)
        with pytest.raises(TypeError):
            J.payload_hash(bad)
    cycle = {"x": 1}
    cycle["self"] = cycle
    with pytest.raises(TypeError):
        _append(j, cycle)
    deep = cur = {}
    for _ in range(80):
        cur["a"] = {}
        cur = cur["a"]
    with pytest.raises(TypeError):
        _append(j, deep)
    assert j.head == 0
    assert not os.path.exists(path) or os.path.getsize(path) == 0
    # NaN no longer replays as None.
    _append(j, {"x": None}, "k")
    with pytest.raises(TypeError):
        _append(j, {"x": float("nan")}, "k")
    assert j.head == 1 and j.verify()


# ------------------------------------------------- aliasing
def test_returned_meta_does_not_alias_idempotency(tmp_path):
    _path, j = _fresh(tmp_path)
    meta = _append(j, {"x": {"y": 1}}, "k")
    meta["data"]["x"]["y"] = 999
    assert j.idempotency_lookup("k")["payload"]["data"] == \
        {"x": {"y": 1}}
    batch = j.append_batch([_item({"z": 1}, "k2"),
                            _item({"z": 1}, "k2")])
    batch[1]["data"]["z"] = 777
    assert batch[0]["data"] == {"z": 1}
    assert j.idempotency_lookup("k2")["payload"]["data"] == {"z": 1}


# ------------------------------------------------- frame codec / fencing
def test_codec_and_fencing_degenerate_typed(tmp_path):
    class EvilOffset(int):
        def __add__(self, other):
            return 0

    blob = J.encode_frame(1, 1, 1, 1, b"{}", b"\x00" * 32)
    with pytest.raises(J.CorruptionError):
        J.decode_frame(blob, EvilOffset(0))

    class LyingBA(bytearray):
        def __len__(self):
            return 32

    with pytest.raises((TypeError, ValueError)):
        J.encode_frame(1, 1, 1, 1, b"{}", LyingBA(b"\x00" * 5))

    with pytest.raises((TypeError, ValueError)):
        J.FencedAuthority(1, 1, "lead\ud800er", 1, b"s")
    with pytest.raises((TypeError, ValueError)):
        J.fencing_token(b"s", 1, 1, "lead\ud800er", 1)
    auth = _auth()
    with pytest.raises(J.FencingError):
        auth.validate(1, 1, "leader", 1, "é" * 64)
    with pytest.raises(J.FencingError):
        auth.validate(1, 1, "lead\ud800er", 1, auth.token())

    class LaxAuth(J.FencedAuthority):
        def validate(self, *args):
            return None

    with pytest.raises(TypeError):
        J.DeterministicJournal(str(tmp_path / "lax.bin"),
                               LaxAuth(1, 1, "leader", 1, b"s"))


# ------------------------------------------------- path TOCTOU / laundering
def test_swap_to_victim_symlink_during_append_refused(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"VICTIM " * 20)
    path, j = _fresh(tmp_path)
    _append(j, {"x": 1})
    real_validate = j.authority.validate

    def swap(*args):
        os.unlink(path)
        os.symlink(victim, path)
        return real_validate(*args)

    j.authority.validate = swap
    with pytest.raises(J.CorruptionError):
        _append(j, {"y": 2})
    assert victim.read_bytes() == b"VICTIM " * 20


def test_planted_symlink_before_creation_refused(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"VICTIM " * 20)
    path, j = _fresh(tmp_path)
    real_validate = j.authority.validate

    def plant(*args):
        os.symlink(victim, path)
        return real_validate(*args)

    j.authority.validate = plant
    with pytest.raises(J.CorruptionError):
        _append(j, {"x": 1})
    assert victim.read_bytes() == b"VICTIM " * 20


def test_ancestor_dir_swap_before_creation_refused(tmp_path):
    dir_a = tmp_path / "dirA"
    dir_b = tmp_path / "dirB"
    dir_a.mkdir()
    dir_b.mkdir()
    j = J.DeterministicJournal(str(dir_a / "j.bin"), _auth())
    shutil.rmtree(dir_a)
    os.symlink(dir_b, dir_a)
    with pytest.raises(J.CorruptionError):
        _append(j, {"x": 1})
    assert os.listdir(dir_b) == []


def test_same_inode_same_size_same_mtime_overwrite_not_laundered(
        tmp_path):
    path, j = _fresh(tmp_path)
    _append(j, {"x": 1}, "k1")
    st = os.stat(path)
    forged_path, fj = _fresh(tmp_path, "forged.bin")
    _append(fj, {"x": 2}, "k1")
    with open(forged_path, "rb") as fh:
        forged = fh.read()
    assert len(forged) == st.st_size
    with open(path, "r+b") as fh:  # same inode, same size
        fh.write(forged)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    with pytest.raises(J.CorruptionError):
        _append(j, {"y": 3})
    assert j.head == 1
    with pytest.raises(J.CorruptionError):  # poison is sticky
        _append(j, {"y": 4})


def test_empty_batch_on_vanished_journal_refused(tmp_path):
    path, j = _fresh(tmp_path)
    _append(j, {"x": 1})
    os.unlink(path)
    with pytest.raises(J.CorruptionError):
        j.append_batch([])


# ------------------------------------------------- composed rehearsal
def test_composed_append_verify_tamper_refuse(tmp_path):
    path, j = _fresh(tmp_path)
    metas = j.append_batch([_item({"n": 1}, "a"), _item({"n": 2}, "b"),
                            _item({"n": 1}, "a")])
    assert [m["seq"] for m in metas] == [1, 2, 1]
    assert metas[2].get("replayed")
    assert j.verify() and j.head == 2
    # Torn tail recovers to the last valid frame.
    with open(path, "ab") as fh:
        fh.write(b"GSJ1partial")
    j2 = J.DeterministicJournal(path, _auth())
    assert j2.head == 2 and j2.verify()
    _append(j2, {"n": 3}, "c")
    assert j2.verify() and j2.head == 3
    # Tamper a committed payload byte: verify fails, reload refuses.
    with open(path, "r+b") as fh:
        fh.seek(60)
        fh.write(b"9")
    assert not j2.verify()
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(path, _auth())
