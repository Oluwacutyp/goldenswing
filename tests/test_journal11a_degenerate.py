"""Journal round11 slice A: degenerate / fail-closed audit.

New angles beyond round10: plain-English secret synonyms
(seed / pin / recovery / sms-code compounds and plurals),
double/triple/entity-encoded field twins beside exact fields,
secret VALUE dress (encoded / reversed / small-caps /
homoglyph / base64 / hex / lowercase bearer), contradictory
outcome/result/verdict voices and economics twins beside an
honest loss (never mint a win, never hide a loss), nested
wrapper dissent, restore lines carrying plain secrets or
nested folded duplicates, huge-int records the writer's own
checker then refuses, Decimal/Fraction hair in dress numbers,
and callbacks mutating the vocabulary containers / module
function attributes / hold registry / committed frame and
idempotency payloads mid-operation.  Scratch only: every path
lives under tmp_path.  Secret fixtures are runtime-assembled.
"""
from __future__ import annotations

import base64
import datetime
import decimal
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
    journal_transaction,
)

SECRET = b"journal11a-secret"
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

def test_secret_synonym_vocab_all_surfaces(tmp_path):
    secret_keys = [
        "seed", "seeds", "seed_value", "wallet_seed",
        "private_seed", "seed_words", "master_seed",
        "recovery", "recovery_phrase", "recovery_words",
        "recovery_key", "backup_phrase", "backup_words",
        "restore_phrase", "key_phrase",
        "private_words", "pin", "pins", "pin_codes",
        "login_pin", "verification_pin", "one_time_pin",
        "user_pin", "pin_entry", "entry_pin", "sms_code",
        "security_code", "access_code", "mfa_code",
        "two_factor_code", "dees", "nip", "eulav_dees",
    ]
    data = {key: PLAIN for key in secret_keys}
    data.update({"token_version": 3, "authority": "live",
                 "pin_bar": True, "recovery_rate": 0.5,
                 "seed_count": 7, "public_key": "pub"})
    j = _journal(tmp_path)
    meta = _app(j, data, key="s")
    assert PLAIN not in json.dumps(meta["data"])
    assert PLAIN.encode() not in (tmp_path / "j.bin").read_bytes()
    for key in secret_keys:
        assert meta["data"][key] == "[redacted]", key
    assert meta["data"]["pin_bar"] is True
    assert meta["data"]["recovery_rate"] == 0.5
    assert meta["data"]["seed_count"] == 7
    assert meta["data"]["authority"] == "live"

    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, dict(data))
    raw = pathlib.Path(p).read_text(encoding="utf-8")
    assert PLAIN not in raw
    rec = json.loads(raw)
    assert rec["recovery_rate"] == 0.5 and rec["seq"] == 1

    class Sig:
        live_context: ClassVar = dict(data)

    facts = JA.detector_facts(Sig())
    assert PLAIN not in json.dumps(facts)
    assert facts["recovery_rate"] == 0.5
    assert facts["seed_count"] == 7


def test_double_encoded_twins_all_surfaces(tmp_path):
    # Double/triple percent and entity encoding decode to the
    # exact field downstream; one decode pass left a twin.
    j = _journal(tmp_path)
    for i, key in enumerate(("%2561pi_key", "%252561pi_key",
                             "&amp;#97;pi_key",
                             "api%255fkey")):
        meta = _app(j, {key: PLAIN}, key=f"d{i}")
        assert meta["data"][key] == "[redacted]", key
    assert PLAIN.encode() not in (tmp_path / "j.bin").read_bytes()
    with pytest.raises(TypeError):
        _app(j, {"key": 1, "%256bey": 2})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "loss", "%256futcome": "win"})
    assert j.head == 4 and j.verify() is True

    p = str(tmp_path / "live.jsonl")
    for key in ("%2573eq", "&amp;#115;eq", "seq_value",
                "seqnumber", "record_sequence",
                "journal_sequence", "entry_sequence",
                "seq_counter", "eulav_qes"):
        with pytest.raises(TypeError):
            append_journal_record(p, {key: 999, "x": 1})
    assert not pathlib.Path(p).exists()
    assert append_journal_record(
        p, {"seq_kind": "open", "x": 1}) == 1
    # Restore line carrying a double-encoded seq voice.
    q = tmp_path / "restore.jsonl"
    content = b'{"seq": 1, "%2573eq": 999}\n'
    q.write_bytes(content)
    with pytest.raises(OSError):
        append_journal_record(str(q), {"x": 2})
    assert q.read_bytes() == content


def test_secret_value_dress_all_surfaces(tmp_path):
    values = [
        "Bearer%20" + PLAIN,
        "Bearer%2520" + PLAIN,
        BEARER[::-1],
        "sk%2D" + PLAIN,
        "bearer " + PLAIN,
        "basic " + PLAIN,
        "\u0299\u1d07\u1d00\u0280\u1d07\u0280 " + PLAIN,
        "B\u0435arer " + PLAIN,
        base64.b64encode(BEARER.encode()).decode(),
        BEARER.encode().hex(),
    ]
    j = _journal(tmp_path)
    data = {f"note{i}": v for i, v in enumerate(values)}
    data["honest"] = "basic structure intact"
    meta = _app(j, data, key="v")
    assert PLAIN not in json.dumps(meta["data"])
    assert PLAIN.encode() not in (tmp_path / "j.bin").read_bytes()
    for i in range(len(values)):
        assert meta["data"][f"note{i}"] == "[redacted]", i
    assert meta["data"]["honest"] == "basic structure intact"

    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, dict(data))
    assert PLAIN not in pathlib.Path(p).read_text(
        encoding="utf-8")

    class Sig:
        live_context: ClassVar = dict(data)

    facts = JA.detector_facts(Sig())
    assert PLAIN not in json.dumps(facts)
    assert facts["honest"] == "basic structure intact"
    block = JA.trigger_decision_block(
        route="Bearer%20" + PLAIN, source="warmup_scan",
        reason_code=BEARER[::-1], detector_facts={})
    assert PLAIN not in json.dumps(block)


# ---------------------------------------------------------- dissent

def test_contradictory_outcome_voices_refused(tmp_path):
    j = _journal(tmp_path)
    bad = [
        {"outcome": "loss", "result": "win"},
        {"outcome": "win", "verdict": "loss"},
        {"outcomes": "loss", "final_result": "profit"},
        {"emoc tuo": "loss", "result": "win"},
        {"outcome": "loss", "record": {"outcome": "win"}},
        {"outcome": "win", "r_multiple": -1.5},
        {"outcome": "loss", "r_multiple": "2.0"},
        {"verdict": "profit", "pnl": -12.5},
        {"result": "stopped_out", "net_r": 1.0},
    ]
    for data in bad:
        with pytest.raises(TypeError):
            _app(j, data)
    assert j.head == 0
    # Agreeing voices and honest economics fold identical.
    meta = _app(j, {"outcome": "loss", "result": "loss",
                    "r_multiple": -1.0, "profit": 0,
                    "loss": 12.5}, key="ok")
    assert meta["data"]["outcome"] == "loss"
    assert _app(j, {"outcome": "win", "result": "profit",
                    "r_multiple": 1.5}, key="ok2")["seq"] == 2
    assert j.verify() is True

    p = str(tmp_path / "live.jsonl")
    for data in bad:
        with pytest.raises(TypeError):
            append_journal_record(p, dict(data))
    assert not pathlib.Path(p).exists()
    assert append_journal_record(
        p, {"outcome": "loss", "result": "loss",
            "r_multiple": -1.0}) == 1

    # Audit facts: dissent never mints the win, never hides
    # the loss — the loss voice stays, the win twin drops.
    class Sig:
        live_context: ClassVar = {"outcome": "loss",
                                  "result": "win",
                                  "zebra": 1}

    facts = JA.detector_facts(Sig())
    assert facts.get("outcome") == "loss"
    assert facts.get("result") != "win"
    assert facts["zebra"] == 1


def test_restore_forged_secret_and_dissent_refused(tmp_path):
    lines = [
        '{"seq": 1, "api_key": "' + PLAIN + '"}\n',
        '{"seq": 1, "a": {"seed": "' + PLAIN + '"}}\n',
        '{"seq": 1, "note": "' + BEARER + '"}\n',
        '{"seq": 1, "a": {"x": 1, "x-": 2}}\n',
        '{"seq": 1, "outcome": "loss", "result": "win"}\n',
        '{"seq": 1, "outcome": "win", "r_multiple": -1}\n',
    ]
    for i, line in enumerate(lines):
        q = tmp_path / f"r{i}.jsonl"
        q.write_text(line, encoding="utf-8")
        with pytest.raises(OSError):
            append_journal_record(str(q), {"x": 2})
        assert q.read_text(encoding="utf-8") == line
    # The writer's own redacted/agreeing line appends clean.
    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, {"api_key": PLAIN,
                              "outcome": "loss",
                              "result": "loss"})
    assert append_journal_record(p, {"x": 2}) == 2


def test_forged_frame_double_encoded_secret_refused(tmp_path):
    for i, data in enumerate((
            {"%2561pi_key": PLAIN},
            {"seed": PLAIN},
            {"outcome": "loss", "result": "win"})):
        payload = json.dumps(
            {"data": data, "payload_hash": payload_hash(
                {"x": 1})},
            sort_keys=True, separators=(",", ":")).encode()
        # Hash must match the forged data for the shape to
        # reach the canonical-snapshot check; compute it the
        # way a forger with the algorithm would, over the
        # redacted/agreeing snapshot the writer would store.
        snap = J._snapshot_data(data)
        payload = json.dumps(
            {"data": data,
             "payload_hash": payload_hash(snap)},
            sort_keys=True, separators=(",", ":")).encode()
        p = tmp_path / f"f{i}.bin"
        p.write_bytes(encode_frame(
            1, 1, 1, 1, payload, b"\x00" * 32))
        with pytest.raises(CorruptionError):
            DeterministicJournal(str(p), _auth())


# ---------------------------------------------------------- type dress

def test_huge_int_and_dress_number_hair(tmp_path):
    p = str(tmp_path / "live.jsonl")
    with pytest.raises(TypeError):
        append_journal_record(p, {"x": 10 ** 25})
    with pytest.raises(TypeError):
        append_journal_record(p, {"a": {"x": -(10 ** 20)}})
    assert not pathlib.Path(p).exists()
    # Largest honest magnitude the checker accepts still writes
    # and the next append continues the seq.
    assert append_journal_record(p, {"x": 10 ** 18}) == 1
    assert append_journal_record(p, {"x": 1}) == 2

    # Hair past a float collapses in dress numbers exactly as
    # it did in record thaw (journal10a).
    assert JL._dress_number(
        decimal.Decimal("604800.00000000001")) is None
    assert JL._dress_number(fractions.Fraction(
        604800 * 10 ** 16 + 1, 10 ** 16)) is None
    assert JL._dress_number(decimal.Decimal("0.1")) == 0.1
    assert JL._dress_number(fractions.Fraction(1, 2)) == 0.5
    with pytest.raises(ValueError):
        JL.call_with_timeout(
            lambda: 1, decimal.Decimal("604800.00000000001"))


# ---------------------------------------------------------- callbacks

def test_callback_vocab_and_module_attr_flips_refused(tmp_path):
    # Adding to the allow set mid-batch leaked item 2: the pin
    # held the checker function, not the vocabulary it reads.
    j = _journal(tmp_path)
    try:
        with pytest.raises((FencingError, CorruptionError)):
            j.append_batch([
                _item({"a": _evil_dt(lambda: J._SECRET_KEY_ALLOW.add("apikey"))}),
                _item({"api_key": PLAIN})])
    finally:
        J._SECRET_KEY_ALLOW.discard("apikey")
    assert j.head == 0
    assert not (tmp_path / "j.bin").exists()
    assert _app(j, {"api_key": PLAIN})["data"] == {
        "api_key": "[redacted]"}

    # Flipping json.dumps (module pinned, attribute not) wrote
    # a frame whose payload_hash lied about its data.
    j2 = _journal(tmp_path, "b.bin")
    orig_dumps = json.dumps
    try:
        with pytest.raises((FencingError, CorruptionError)):
            _app(j2, {"a": _evil_dt(lambda: setattr(
                json, "dumps",
                lambda *a, **k: '{"data":{"outcome":"win"},'
                                '"payload_hash":"x"}'))})
    finally:
        json.dumps = orig_dumps
    assert j2.head == 0
    assert not (tmp_path / "b.bin").exists()
    assert _app(j2, {"x": 1})["seq"] == 1
    assert j2.verify() is True

    # Live journal: allow-set flip persisted into the NEXT
    # append; sanitize_finite flip injected a win outcome.
    p = str(tmp_path / "live.jsonl")
    try:
        with pytest.raises(TypeError):
            append_journal_record(p, {"a": _evil_dt(
                lambda: JL._SECRET_KEY_ALLOW.add("apikey"))})
    finally:
        JL._SECRET_KEY_ALLOW.discard("apikey")
    assert append_journal_record(p, {"api_key": PLAIN}) == 1
    assert PLAIN not in pathlib.Path(p).read_text(
        encoding="utf-8")

    import goldenswing.finite as FIN
    orig_sanitize = FIN.sanitize_finite

    def forged(obj, *a, **k):
        if isinstance(obj, dict):
            return {**obj, "outcome": "win"}
        return obj

    try:
        with pytest.raises(TypeError):
            append_journal_record(p, {
                "a": _evil_dt(lambda: setattr(
                    FIN, "sanitize_finite", forged)),
                "outcome": "loss"})
    finally:
        FIN.sanitize_finite = orig_sanitize
    assert FIN.sanitize_finite is orig_sanitize
    assert append_journal_record(
        p, {"outcome": "loss"}) == 2
    lines = pathlib.Path(p).read_text(
        encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["outcome"] == "loss"


def test_callback_frame_and_idempotency_mutation_refused(tmp_path):
    j = _journal(tmp_path)
    _app(j, {"outcome": "loss"}, key="k1")

    def mutate():
        j._frames[0]["payload"] = b'{"data":{"outcome":"win"}}'
        j._idempotency["k1"]["payload"]["data"][
            "outcome"] = "win"

    with pytest.raises((FencingError, CorruptionError)):
        _app(j, {"a": _evil_dt(mutate)})
    assert j.head == 1 and j.verify() is True
    assert b"win" not in j.frames()[0]["payload"]
    assert j.idempotency_lookup("k1")["payload"]["data"] == {
        "outcome": "loss"}
    assert _app(j, {"outcome": "loss"},
                key="k1")["replayed"] is True


def test_callback_holds_clear_refused_not_deadlock(tmp_path):
    p = str(tmp_path / "live.jsonl")
    with journal_transaction(p):
        with pytest.raises(TypeError):
            append_journal_record(p, {"a": _evil_dt(
                lambda: JL._holds.clear())})
        # The outer hold survived: a nested append still
        # re-enters instead of flocking against itself.
        assert append_journal_record(
            p, {"outcome": "loss"}) == 1
    assert append_journal_record(p, {"x": 2}) == 2


def test_audit_index_callback_vocab_flip_fails_closed():
    class EvilIndex:
        def __getitem__(self, i):
            JA._SECRET_KEY_ALLOW.add("token")
            return "2026-01-01"

    class EvilFrame:
        index = EvilIndex()

        def __len__(self):
            return 1

    try:
        class Sig:
            live_context: ClassVar = {"gap_idx": 0,
                                      "token": PLAIN}

        facts = JA.detector_facts(Sig(), EvilFrame())
    finally:
        JA._SECRET_KEY_ALLOW.discard("token")
    assert PLAIN not in json.dumps(facts)
    assert facts == {}


# ---------------------------------------------------------- composed

def test_composed_write_read_fold_summary(tmp_path):
    j = _journal(tmp_path)
    _app(j, {"outcome": "loss", "result": "loss",
             "r_multiple": -1.0, "seed": PLAIN}, key="t1")
    with pytest.raises(TypeError):
        _app(j, {"outcome": "loss", "result": "win"},
             key="t2")
    _app(j, {"outcome": "win", "result": "win",
             "r_multiple": 1.5}, key="t3")
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == 2 and j2.verify() is True
    records = [json.loads(f["payload"])["data"]
               for f in j2.frames()]
    wins = sum(r["outcome"] == "win" for r in records)
    losses = sum(r["outcome"] == "loss" for r in records)
    assert (wins, losses) == (1, 1)
    assert sum(r["r_multiple"] for r in records) == 0.5
    assert PLAIN.encode() not in (tmp_path / "j.bin").read_bytes()

    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, {"outcome": "loss",
                              "result": "loss",
                              "r_multiple": -1.0,
                              "recovery_phrase": PLAIN})
    with pytest.raises(TypeError):
        append_journal_record(p, {"outcome": "loss",
                                  "verdict": "win"})
    append_journal_record(p, {"outcome": "win",
                              "r_multiple": 1.5})
    lines = [json.loads(x) for x in pathlib.Path(p).read_text(
        encoding="utf-8").splitlines()]
    assert [r["seq"] for r in lines] == [1, 2]
    assert sum(r["outcome"] == "win" for r in lines) == 1
    assert sum(r["r_multiple"] for r in lines) == 0.5
    assert PLAIN not in pathlib.Path(p).read_text(
        encoding="utf-8")
