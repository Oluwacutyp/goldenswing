"""Journal round10 slice A: degenerate / fail-closed audit.

New angles beyond round9: compound/synonym/plural/reversed/
small-caps vocabulary twins beside honest fields, Decimal /
Fraction / longdouble hair-boundaries, generator/set and cap
truncation hiding dissent, lying batch containers, restore
shapes the writer cannot produce, callbacks flipping module
constants and journal pins mid-operation, foreign-scale audit
values and secret dress in rendered identity text.
Scratch only: every path lives under tmp_path.  Secret-shaped
fixtures are runtime-assembled, never literal provider shapes.
"""
from __future__ import annotations

import datetime
import decimal
import fractions
import json
import pathlib
import re
from typing import ClassVar

import numpy as np
import pandas as pd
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
from goldenswing.live.journal_lock import append_journal_record

SECRET = b"journal10a-secret"
PLAIN = "plain" + "secret" + "value123"
BEARER = "Bear" + "er " + PLAIN


def _auth(epoch=1):
    return FencedAuthority(epoch, 1, "leader", 1, SECRET)


def _app(j, data, key=None, epoch=1):
    return j.append(
        epoch=epoch, term=1, leader_id="leader", token_version=1,
        token=fencing_token(SECRET, epoch, 1, "leader", 1),
        data=data, idempotency_key=key)


def _journal(tmp_path, name="j.bin"):
    return DeterministicJournal(str(tmp_path / name), _auth())


def _item(data, key=None):
    return {"epoch": 1, "term": 1, "leader_id": "leader",
            "token_version": 1,
            "token": fencing_token(SECRET, 1, 1, "leader", 1),
            "data": data, "idempotency_key": key}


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


# ---------------------------------------------------------- vocabulary

def test_secret_vocabulary_twins_redacted_all_surfaces(tmp_path):
    secret_keys = [
        "api_token", "bot_token", "tokens", "passphrase",
        "seed_phrase", "master_key", "signing_key_value",
        "session_keys", "nekot", "recovery_code", "auth_value",
        "bearer_value", "otp", "totp_code",
    ]
    data = {key: PLAIN for key in secret_keys}
    data.update({"token_version": 3, "token_count": 5,
                 "authority": "live", "tokenizer": "bpe",
                 "public_key": "pub", "pin_bar": True})
    j = _journal(tmp_path)
    meta = _app(j, data, key="s")
    assert PLAIN not in json.dumps(meta["data"])
    assert PLAIN.encode() not in (tmp_path / "j.bin").read_bytes()
    for key in secret_keys:
        assert meta["data"][key] == "[redacted]", key
    assert meta["data"]["token_version"] == 3
    assert meta["data"]["authority"] == "live"
    assert meta["data"]["tokenizer"] == "bpe"
    assert meta["data"]["public_key"] == "pub"
    assert meta["data"]["pin_bar"] is True

    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, dict(data))
    raw = pathlib.Path(p).read_text(encoding="utf-8")
    assert PLAIN not in raw
    rec = json.loads(raw)
    assert rec["authority"] == "live" and rec["seq"] == 1

    class Sig:
        live_context: ClassVar = dict(data)

    facts = JA.detector_facts(Sig())
    assert PLAIN not in json.dumps(facts)
    assert facts["authority"] == "live"
    assert facts["token_version"] == 3


def test_smallcaps_identity_twins_refused(tmp_path):
    # Small-caps letters display as the Latin identity they are
    # not: leader, idempotency key, payload/record/fact keys.
    with pytest.raises(TypeError):
        FencedAuthority(1, 1, "ʟᴇᴀᴅᴇʀ", 1, SECRET)
    j = _journal(tmp_path)
    _app(j, {"x": 1}, key="key")
    with pytest.raises(TypeError):
        _app(j, {"x": 1}, key="ᴋᴇʏ")
    with pytest.raises(TypeError):
        _app(j, {"key": 1, "ᴋᴇʏ": 2})
    with pytest.raises(TypeError):
        _app(j, {"ᴛᴏᴋᴇɴ": PLAIN})
    assert j.head == 1 and j.verify() is True

    p = str(tmp_path / "live.jsonl")
    with pytest.raises(TypeError):
        append_journal_record(p, {"ꜱᴇǫ": 999, "x": 1})
    assert not pathlib.Path(p).exists()

    class Sig:
        live_context: ClassVar = {"ᴋᴇʏ": 2, "zebra": 1}

    facts = JA.detector_facts(Sig())
    assert "ᴋᴇʏ" not in facts and facts["zebra"] == 1


def test_seq_synonym_voices_refused_lock(tmp_path):
    p = str(tmp_path / "live.jsonl")
    for key in ("sequence", "seq_no", "seqno", "qes", "seqs",
                "record_seq", "sequence_number"):
        with pytest.raises(TypeError):
            append_journal_record(p, {key: 999, "x": 1})
    assert not pathlib.Path(p).exists()
    # Honest seq metadata beside the stamped seq still journals.
    assert append_journal_record(
        p, {"seq_kind": "open", "x": 1}) == 1

    for content in (
            b'{"seq": 1, "sequence": 999}\n',
            '{"seq": 1, "ꜱᴇǫ": 999}\n'.encode(),
            b'{"x": 1, "x-": 2, "seq": 1}\n',
            b'\xef\xbb\xbf{"seq": 1}\n',
            b'{"seq":\t1}\n'):
        q = tmp_path / "restore.jsonl"
        q.write_bytes(content)
        with pytest.raises(OSError):
            append_journal_record(str(q), {"x": 2})
        assert q.read_bytes() == content


# ---------------------------------------------------------- number dress

def test_decimal_fraction_hair_boundaries(tmp_path):
    j = _journal(tmp_path)
    for bad in (decimal.Decimal("1.0000000000000001"),
                decimal.Decimal(9007199254740993),
                decimal.Decimal("1e-400"),
                fractions.Fraction(2 ** 53 + 1, 2 ** 53),
                fractions.Fraction(1, 3)):
        with pytest.raises(TypeError):
            _app(j, {"x": bad})
        with pytest.raises(TypeError):
            payload_hash({"x": bad})
    assert j.head == 0
    # Values that round-trip through float repr are honest dress.
    meta = _app(j, {"x": decimal.Decimal("0.1"),
                    "y": fractions.Fraction(1, 2),
                    "z": decimal.Decimal("2650.125")}, key="k")
    assert meta["data"] == {"x": 0.1, "y": 0.5, "z": 2650.125}
    assert _app(j, {"x": 0.1, "y": 0.5, "z": 2650.125},
                key="k")["replayed"] is True

    p = str(tmp_path / "live.jsonl")
    for bad in (decimal.Decimal("1.0000000000000001"),
                fractions.Fraction(1, 3)):
        with pytest.raises(TypeError):
            append_journal_record(p, {"x": bad})
    assert append_journal_record(
        p, {"x": decimal.Decimal("0.1")}) == 1

    # Exact-int dress: a hair past an integer is not that integer.
    assert JL._dress_int(decimal.Decimal(3)) == 3
    assert JL._dress_int(
        decimal.Decimal("3.0000000000000001")) is None
    assert JL._dress_int(
        decimal.Decimal("1000.00000000000001")) is None


def test_longdouble_and_generator_not_laundered(tmp_path):
    j = _journal(tmp_path)
    with pytest.raises(TypeError):
        _app(j, {"x": np.longdouble("1.5")})
    p = str(tmp_path / "live.jsonl")
    for bad in (np.longdouble("1.5"),
                (i for i in range(3)), b"abc", bytearray(b"abc")):
        with pytest.raises(TypeError):
            append_journal_record(p, {"x": bad})
    assert not pathlib.Path(p).exists()
    assert JL._dress_number(np.longdouble("1.5")) is None

    class Sig:
        live_context: ClassVar = {"x": np.longdouble("1.5"),
                                  "y": 1}

    assert JA.detector_facts(Sig()) == {"y": 1}


# ---------------------------------------------------------- containers

def test_lying_batch_container_and_set_refused(tmp_path):
    class LyingList(list):
        def __iter__(self):
            return iter(list.__getitem__(self, slice(0, 1)))

    j = _journal(tmp_path)
    out = j.append_batch(LyingList(
        [_item({"x": 1}, "a"), _item({"x": 2}, "b")]))
    # Stored items, not the claimed iteration: the second item
    # is dissent the lying container tried to hide.
    assert len(out) == 2 and j.head == 2
    with pytest.raises(TypeError):
        j.append_batch({"a", "b"})
    assert j.head == 2
    out = j.append_batch((_item({"x": 3}, "c"),))
    assert len(out) == 1 and j.head == 3 and j.verify() is True


# ---------------------------------------------------------- callback pins

def test_callback_flipping_pins_and_constants_refused(tmp_path):
    # Clearing idempotency mid-append minted a duplicate key/seq.
    j = _journal(tmp_path)
    _app(j, {"x": 1}, key="k1")
    with pytest.raises((FencingError, CorruptionError)):
        _app(j, {"a": _evil_dt(lambda: j._idempotency.clear())},
             key="k1")
    assert j.head == 1 and j.verify() is True
    assert _app(j, {"x": 1}, key="k1")["replayed"] is True

    # Flipping MAGIC mid-append wrote a frame the loader rejects.
    j2 = _journal(tmp_path, "b.bin")
    try:
        with pytest.raises((FencingError, CorruptionError)):
            _app(j2, {"a": _evil_dt(
                lambda: setattr(J, "MAGIC", b"XXXX"))})
    finally:
        J.MAGIC = b"GSJ1"
    assert j2.head == 0
    assert not (tmp_path / "b.bin").exists()

    # Flipping the secret checker in batch item 1 leaked item 2.
    j3 = _journal(tmp_path, "c.bin")
    orig = J._is_secret_key
    try:
        with pytest.raises((FencingError, CorruptionError)):
            j3.append_batch([
                _item({"a": _evil_dt(lambda: setattr(
                    J, "_is_secret_key", lambda k: False))}),
                _item({"api_key": PLAIN})])
    finally:
        J._is_secret_key = orig
    assert j3.head == 0
    assert not (tmp_path / "c.bin").exists()

    # A generator batch flipping constants between items is
    # caught before the first snapshot, and pins restore.
    def flipping_batch():
        yield _item({"x": 1})
        J.MAGIC = b"XXXX"
        yield _item({"x": 2})

    try:
        with pytest.raises((FencingError, CorruptionError)):
            j3.append_batch(flipping_batch())
    finally:
        J.MAGIC = b"GSJ1"
    assert j3.head == 0
    assert _app(j3, {"x": 1})["seq"] == 1

    # Flipping the record cap mid-snapshot wrote an oversized line.
    orig_cap = JL._MAX_RECORD_CHARS
    try:
        JL._MAX_RECORD_CHARS = 200
        p = str(tmp_path / "live.jsonl")
        with pytest.raises((TypeError, ValueError, OSError)):
            append_journal_record(p, {
                "a": _evil_dt(lambda: setattr(
                    JL, "_MAX_RECORD_CHARS", 10 ** 9)),
                "pad": "x" * 500})
        assert not pathlib.Path(p).exists()
    finally:
        JL._MAX_RECORD_CHARS = orig_cap

    # A frame-index callback flipping the secret regex leaked
    # the next fact; audit facts fail closed instead.
    class EvilIndex:
        def __getitem__(self, i):
            JA._SECRET_VALUE_RE = re.compile(r"nomatch")
            return "2026-01-01"

    class EvilFrame:
        index = EvilIndex()

        def __len__(self):
            return 1

    orig_re = JA._SECRET_VALUE_RE
    try:
        class Sig:
            live_context: ClassVar = {"gap_idx": 0, "note": BEARER}

        facts = JA.detector_facts(Sig(), EvilFrame())
    finally:
        JA._SECRET_VALUE_RE = orig_re
    assert PLAIN not in json.dumps(facts)
    assert facts == {}


# ---------------------------------------------------------- audit caps

def test_audit_cap_secret_keys_cannot_hide_dissent():
    ctx = {f"api_key_{i}": "v" for i in range(40)}
    ctx["zebra_reject"] = True

    class Sig:
        live_context: ClassVar = ctx

    facts = JA.detector_facts(Sig())
    assert facts.get("zebra_reject") is True

    # The generated idx twin is annotation, not a fact slot:
    # the 32nd real fact still gains its timestamp twin.
    ctx2 = {f"a{i:02d}": i for i in range(31)}
    ctx2["gap_idx"] = 0
    frame = pd.DataFrame({"a": [1]}, index=["2026-01-01"])

    class Sig2:
        live_context: ClassVar = ctx2

    facts2 = JA.detector_facts(Sig2(), frame)
    assert facts2["gap_idx"] == 0
    assert facts2["gap_idx_ts"] == "2026-01-01"

    # Foreign-scale float facts render like the int cap: None.
    class Sig3:
        live_context: ClassVar = {"x": 1e308, "y": 1e15, "z": 1.5}

    facts3 = JA.detector_facts(Sig3())
    assert facts3["x"] is None
    assert facts3["y"] == 1e15 and facts3["z"] == 1.5


def test_audit_rendered_secret_text_redacted():
    frame = pd.DataFrame({"a": [1]}, index=[BEARER])

    class Sig:
        live_context: ClassVar = {"gap_idx": 0}

    facts = JA.detector_facts(Sig(), frame)
    assert PLAIN not in json.dumps(facts)
    block = JA.trigger_decision_block(
        route=BEARER, source="warmup_scan", reason_code=BEARER,
        detector_facts={})
    assert PLAIN not in json.dumps(block)


def test_freshness_foreign_scale_shapes():
    # Date-only numpy units are not a time of day.
    assert JA.freshness_seconds(
        np.datetime64("2026-01-01"), np.datetime64("2026-01-01"),
        "M1") is None
    assert JA.freshness_seconds(
        np.datetime64("2026"), np.datetime64("2026"), "M1") is None
    assert JA.freshness_seconds(
        np.datetime64("2026-01-01T12:00", "m"),
        np.datetime64("2026-01-01T11:58", "m"), "M1") == 60.0
    # A tz abbreviation pandas drops is not a measured offset.
    assert JA.freshness_seconds(
        "2026-01-01 12:00:00 EST", "2026-01-01 11:58:00 EST",
        "M1") is None
    assert JA.freshness_seconds(
        "2026-01-01 12:00:00+00:00", "2026-01-01 11:58:00+00:00",
        "M1") == 60.0


# ---------------------------------------------------------- restore shape

def test_restore_canonical_frame_payload_only(tmp_path):
    ph = payload_hash({"x": 1})
    ph_float = payload_hash({"x": 1.0})
    variants = [
        f'{{ "data" : {{"x": 1}}, "payload_hash" : "{ph}" }}',
        f'{{"data":{{"x":1e0}},"payload_hash":"{ph_float}"}}',
        f'{{"payload_hash":"{ph}","data":{{"x":1}}}}',
        f'{{"d\\u0061ta":{{"x":1}},"payload_hash":"{ph}"}}',
    ]
    for i, text in enumerate(variants):
        p = tmp_path / f"f{i}.bin"
        p.write_bytes(encode_frame(
            1, 1, 1, 1, text.encode(), b"\x00" * 32))
        with pytest.raises(CorruptionError):
            DeterministicJournal(str(p), _auth())
    # The writer's own frame loads and verifies.
    j = _journal(tmp_path, "good.bin")
    _app(j, {"x": 1}, key="k")
    j2 = DeterministicJournal(str(tmp_path / "good.bin"), _auth())
    assert j2.head == 1 and j2.verify() is True


# ---------------------------------------------------------- honest path

def test_composed_honest_path(tmp_path):
    j = _journal(tmp_path)
    assert _app(j, {"x": 1, "authority": "live",
                    "when": datetime.datetime(
                        2026, 1, 1, tzinfo=datetime.timezone.utc)},
                key="k1")["seq"] == 1
    assert _app(j, {"x": 2}, key="k2")["seq"] == 2
    assert _app(j, {"x": 1, "authority": "live",
                    "when": "2026-01-01T00:00:00+00:00"},
                key="k1")["replayed"] is True
    assert j.verify() is True
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == 2 and j2.verify() is True

    p = str(tmp_path / "live.jsonl")
    assert append_journal_record(
        p, {"type": "open", "s": {"b", "a"},
            "price": decimal.Decimal("2650.125")}) == 1
    assert append_journal_record(p, {"type": "close"}) == 2
    lines = pathlib.Path(p).read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["seq"] for x in lines] == [1, 2]
    assert json.loads(lines[0])["s"] == ["a", "b"]
    assert json.loads(lines[0])["price"] == 2650.125

    assert JA.freshness_seconds(
        "2026-01-01 12:00:00", "2026-01-01 11:58:00", "M1") == 60.0
    block = JA.trigger_decision_block(
        route="scheduled_scan", source="warmup_scan",
        reason_code="path.trigger_not_fired",
        detector_facts={"gap_idx": 3, "authority": "live"})
    assert block["detector_facts"] == {"gap_idx": 3,
                                       "authority": "live"}
