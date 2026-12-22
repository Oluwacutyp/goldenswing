"""Journal round12 slice A: phrase/affix/container dissent.

Plain-English phrase dissent beside exact booked facts,
affix/currency/number twins, generator/set/dict-nested
container dress and junk floods, plain-phrase secrets,
callback clearing/rebinding the dissent vocabularies, and
huge-int/Decimal dress — across the deterministic journal,
the live journal, journal audit facts and the lifecycle
ledger fold.  Honest negations and pinned honest shapes
(session_*, pin_bar, token_count, sweep_index,
planned_targets, margin_*, currency_*, stop_loss, the
<redacted> placeholder, all 139 registry names) survive
byte-identical.  Scratch only: tmp_path throughout.
"""
from __future__ import annotations

import datetime
import decimal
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
from goldenswing.execution import lifecycle_ledger as LL
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import journal_lock as JL
from goldenswing.live.journal_lock import append_journal_record

SECRET = b"journal12a-secret"
PLAIN = "plain" + "secret" + "value123"
LOSS_PHRASES = [
    "order was not filled", "trade lost money",
    "setup is dead", "do not record this as a win",
    "loss, not a win", "broker rejected the order",
    "never filled", "this was a loss",
]
WIN_PHRASES = ["trade made money", "not a loss",
               "target was hit"]


def _auth():
    return FencedAuthority(1, 1, "leader", 1, SECRET)


def _app(j, data, key=None):
    return j.append(
        epoch=1, term=1, leader_id="leader", token_version=1,
        token=fencing_token(SECRET, 1, 1, "leader", 1),
        data=data, idempotency_key=key)


def _journal(tmp_path, name="j.bin"):
    return DeterministicJournal(str(tmp_path / name), _auth())


def _facts(ctx):
    class Sig:
        live_context: ClassVar = ctx

    return JA.detector_facts(Sig())


def _ledger(close, open_rec=None):
    return LL.build_ledger([
        open_rec or {"type": "open", "playbook": "hot_scalp",
                     "alert_id": "a1", "ticket": 9},
        close])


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


# ---------------------------------------------------------- phrases

def test_phrase_dissent_all_surfaces(tmp_path):
    j = _journal(tmp_path)
    for phrase in LOSS_PHRASES:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "win", "r_multiple": 1.5,
                     "note": phrase})
        with pytest.raises(TypeError):
            _app(j, {"outcome": phrase, "r_multiple": 1.5})
    for phrase in WIN_PHRASES:
        with pytest.raises(TypeError):
            _app(j, {"outcome": "loss", "note": phrase})
    assert j.head == 0
    assert not (tmp_path / "j.bin").exists()

    p = str(tmp_path / "live.jsonl")
    for phrase in LOSS_PHRASES:
        with pytest.raises(TypeError):
            append_journal_record(
                p, {"outcome": "win", "note": phrase})
    assert not pathlib.Path(p).exists()

    # Audit: the win fact drops, the loss voice stays.
    facts = _facts({"outcome": "win",
                    "note": "trade lost money", "zebra": 1})
    assert facts.get("outcome") != "win"
    assert facts["note"] == "trade lost money"
    assert facts["zebra"] == 1

    # Ledger: a +2R close whose prose says it lost is
    # corrupt, never a clean win.
    for phrase in LOSS_PHRASES:
        led = _ledger({"type": "close", "alert_id": "a1",
                       "ticket": 9, "r_net": 2.0,
                       "note": phrase})
        row = led["by_route"]["hot_scalp"]
        assert led["corrupt_records"] >= 1, phrase
        assert row["wins"] == 0 and row["total_r"] == 0.0
        assert led["reconciles"] is False
    # An open whose prose says not filled mints no fill.
    led = LL.build_ledger([{
        "type": "open", "playbook": "hot_scalp",
        "alert_id": "a1", "ticket": 9,
        "note": "order was not filled"}])
    assert led["by_route"]["hot_scalp"]["filled"] == 0
    assert led["corrupt_records"] >= 1


def test_negations_and_agreeing_phrases_honest(tmp_path):
    j = _journal(tmp_path)
    honest = [
        {"outcome": "win", "note": "stop not hit"},
        {"outcome": "win", "note": "not a loss"},
        {"outcome": "win", "note": "setup is not dead"},
        {"outcome": "win", "note": "trade did not lose money"},
        {"outcome": "loss", "note": "trade lost money"},
        {"outcome": "loss", "note": "stop was hit"},
        {"outcome": "win", "note": "trade made money"},
        {"note": "setup is dead"},
        {"outcome": "candidate_emitted",
         "note": "setup is dead"},
    ]
    for i, data in enumerate(honest):
        meta = _app(j, data, key=f"h{i}")
        assert meta["data"] == data
    assert j.verify() is True

    p = str(tmp_path / "live.jsonl")
    for data in honest:
        append_journal_record(p, dict(data))
    lines = [json.loads(x) for x in pathlib.Path(p).read_text(
        encoding="utf-8").splitlines()]
    assert [r["seq"] for r in lines] == list(
        range(1, len(honest) + 1))

    facts = _facts({"outcome": "win", "note": "stop not hit"})
    assert facts == {"outcome": "win", "note": "stop not hit"}

    led = _ledger({"type": "close", "alert_id": "a1",
                   "ticket": 9, "r_net": -1.0,
                   "note": "trade lost money, stop was hit"})
    row = led["by_route"]["hot_scalp"]
    assert row["losses"] == 1 and row["total_r"] == -1.0
    assert led["corrupt_records"] == 0


# ---------------------------------------------------------- affixes

def test_affix_twins_all_surfaces(tmp_path):
    j = _journal(tmp_path)
    bad = [
        {"outcome": "win", "outcome_usd": "loss"},
        {"outcome": "loss", "verdict2": "win"},
        {"outcome": "win", "usd_outcome": "loss"},
        {"outcome": "win", "gold_verdict": "loss"},
        {"outcome": "win", "pnl_xau": -50.0},
        {"outcome": "loss", "pnl_usd": 50.0},
        {"outcome": "win", "r_net_usd": -1.0},
        {"outcome": "win", "result3": "loss"},
    ]
    for data in bad:
        with pytest.raises(TypeError):
            _app(j, data)
    assert j.head == 0
    # Agreeing affix voices are honest and identical.
    data = {"outcome": "win", "outcome_usd": "win",
            "pnl_xau": 50.0, "margin_usd": 12.0,
            "currency_code": "USD"}
    assert _app(j, data, key="ok")["data"] == data

    p = str(tmp_path / "live.jsonl")
    for data in bad:
        with pytest.raises(TypeError):
            append_journal_record(p, dict(data))
    for key in ("seq_usd", "seq2", "sequence_xau", "usd_seq"):
        with pytest.raises(TypeError):
            append_journal_record(p, {key: 999, "x": 1})
    assert not pathlib.Path(p).exists()
    assert append_journal_record(
        p, {"outcome": "win", "outcome_usd": "win"}) == 1

    facts = _facts({"outcome": "win", "outcome_usd": "loss",
                    "zebra": 1})
    assert facts.get("outcome") != "win"
    assert facts.get("outcome_usd") == "loss"

    for close in (
            {"type": "close", "alert_id": "a1", "ticket": 9,
             "r_net": 2.0, "outcome_usd": "loss"},
            {"type": "close", "alert_id": "a1", "ticket": 9,
             "r_net": 2.0, "verdict2": "loss"},
            {"type": "close", "alert_id": "a1", "ticket2": 9,
             "r_net": 2.0},
            {"type": "close", "alert_id": "a1", "ticket": 9,
             "r_net": 2.0, "r_net2": -2.0}):
        led = _ledger(close)
        row = led["by_route"]["hot_scalp"]
        assert led["corrupt_records"] >= 1, close
        assert row["wins"] == 0 and row["total_r"] == 0.0


# ---------------------------------------------------------- containers

def test_container_dress_and_junk_floods(tmp_path):
    j = _journal(tmp_path)
    nested = [
        {"outcome": "win",
         "extra": {"note": "trade lost money"}},
        {"outcome": "win",
         "extra": [{"note": "order was not filled"}]},
        {"outcome": "win",
         "extra": {"deep": {"outcome": "loss"}}},
        {"outcome": "win", "extra": {"pnl_xau": -5.0}},
    ]
    for data in nested:
        with pytest.raises(TypeError):
            _app(j, data)
    # Set/generator dress refuses typed, never drops dissent.
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win",
                 "extra": {"trade lost money"}})
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win",
                 "extra": (x for x in ["trade lost money"])})
    # Junk flood: dissent after 500 junk keys still refuses.
    flood = {f"junk{i:04d}": i for i in range(500)}
    flood.update({"outcome": "win", "zz_note": "setup is dead"})
    with pytest.raises(TypeError):
        _app(j, flood)
    assert j.head == 0

    p = str(tmp_path / "live.jsonl")
    for data in nested:
        with pytest.raises(TypeError):
            append_journal_record(p, data)
    with pytest.raises(TypeError):
        append_journal_record(
            p, {"outcome": "win",
                "extra": {"trade lost money"}})
    with pytest.raises(TypeError):
        append_journal_record(
            p, {"outcome": "win",
                "extra": (x for x in ["trade lost money"])})
    with pytest.raises(TypeError):
        append_journal_record(p, dict(flood))
    assert not pathlib.Path(p).exists()

    # Audit: nested/set/generator dissent drops the win;
    # a junk flood past the 32-fact cap cannot hide it.
    for extra in ({"note": "trade lost money"},
                  ["trade lost money"],
                  {"trade lost money"},
                  (x for x in ["trade lost money"])):
        facts = _facts({"outcome": "win", "extra": extra})
        assert facts.get("outcome") != "win", extra
    ctx = {f"aaa{i:03d}": i for i in range(60)}
    ctx.update({"outcome": "win", "zz_note": "setup is dead"})
    facts = _facts(ctx)
    assert facts.get("outcome") != "win"

    # Ledger: nested/set/generator prose beside +2R.
    for extra in ({"note": "trade lost money"},
                  ["trade lost money"],
                  {"trade lost money"},
                  (x for x in ["trade lost money"])):
        led = _ledger({"type": "close", "alert_id": "a1",
                       "ticket": 9, "r_net": 2.0,
                       "extra": extra})
        row = led["by_route"]["hot_scalp"]
        assert led["corrupt_records"] >= 1
        assert row["wins"] == 0 and row["total_r"] == 0.0
    flood_close = {f"junk{i:04d}": i for i in range(500)}
    flood_close.update({"type": "close", "alert_id": "a1",
                        "ticket": 9, "r_net": 2.0,
                        "zz_note": "trade lost money"})
    led = _ledger(flood_close)
    assert led["corrupt_records"] >= 1
    assert led["by_route"]["hot_scalp"]["wins"] == 0


# ---------------------------------------------------------- secrets

def test_plain_phrase_secrets_all_surfaces(tmp_path):
    values = [
        "recovery phrase: alpha bravo charlie delta",
        "seed phrase tail alpha bravo charlie",
        "recovery phrase alpha bravo charlie",
        "passcode 123456",
        "passcode is hunter2x",
        "IBAN GB29 NWBK 6016 1331 9268 19",
        "iban: GB29NWBK60161331926819",
        "cvv 123",
        "cvc: 4567",
        "otp is 123456",
        "one time code 123456",
        "otp code: 987654",
    ]
    j = _journal(tmp_path)
    data = {f"note{i}": v for i, v in enumerate(values)}
    data.update({"cvv": "123", "iban": "GB29 NWBK 6016",
                 "cvc2": "456", "honest": "seed phrase",
                 "placeholder": "<redacted>",
                 "purged": "recovery phrase: <redacted>"})
    meta = _app(j, data, key="s")
    for i in range(len(values)):
        assert meta["data"][f"note{i}"] == "[redacted]", i
    assert meta["data"]["cvv"] == "[redacted]"
    assert meta["data"]["iban"] == "[redacted]"
    assert meta["data"]["cvc2"] == "[redacted]"
    assert meta["data"]["honest"] == "seed phrase"
    assert meta["data"]["placeholder"] == "<redacted>"
    assert meta["data"]["purged"] == \
        "recovery phrase: <redacted>"
    raw = (tmp_path / "j.bin").read_bytes()
    assert b"alpha bravo" not in raw
    assert b"GB29" not in raw

    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, dict(data))
    text = pathlib.Path(p).read_text(encoding="utf-8")
    assert "alpha bravo" not in text and "GB29" not in text
    assert "<redacted>" in text
    # Purge save lands: the redacted line restores clean.
    assert append_journal_record(p, {"x": 2}) == 2

    facts = _facts(dict(data))
    assert "alpha bravo" not in json.dumps(facts)
    assert facts["placeholder"] == "<redacted>"

    # Ledger labels/reasons never render the phrase secret.
    led = _ledger(
        {"type": "close", "alert_id": "a1", "ticket": 9,
         "r_net": -1.0,
         "reason": "recovery phrase alpha bravo charlie"},
        {"type": "open",
         "playbook": "passcode 123456",
         "alert_id": "a1", "ticket": 9})
    rendered = "\n".join(LL.render_lines(led))
    assert "alpha bravo" not in rendered
    assert "123456" not in rendered
    assert "alpha bravo" not in json.dumps(led)


# ---------------------------------------------------------- callbacks

def test_callback_vocab_clear_and_rebind_refused(tmp_path):
    # Clearing the dissent vocabularies mid-batch let item 2
    # book a clean win over its loss twin.
    j = _journal(tmp_path)
    saved = (set(J._LOSS_WORDS), set(J._OUTCOME_VOICE_KEYS),
             J._dissent_error)

    def clear_vocab():
        J._LOSS_WORDS.clear()
        J._OUTCOME_VOICE_KEYS.clear()
        J._dissent_error = lambda data: False

    try:
        with pytest.raises((FencingError, CorruptionError,
                            TypeError)):
            j.append_batch([
                {"epoch": 1, "term": 1, "leader_id": "leader",
                 "token_version": 1,
                 "token": fencing_token(
                     SECRET, 1, 1, "leader", 1),
                 "data": {"a": _evil_dt(clear_vocab)},
                 "idempotency_key": None},
                {"epoch": 1, "term": 1, "leader_id": "leader",
                 "token_version": 1,
                 "token": fencing_token(
                     SECRET, 1, 1, "leader", 1),
                 "data": {"outcome": "win",
                          "note": "trade lost money"},
                 "idempotency_key": None}])
    finally:
        J._LOSS_WORDS.clear()
        J._LOSS_WORDS.update(saved[0])
        J._OUTCOME_VOICE_KEYS.clear()
        J._OUTCOME_VOICE_KEYS.update(saved[1])
        J._dissent_error = saved[2]
    assert j.head == 0
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win", "note": "trade lost money"})

    # Live journal: same flip persisted into the next append.
    p = str(tmp_path / "live.jsonl")
    saved_live = (set(JL._LOSS_WORDS), JL._dissent_error)
    try:
        with pytest.raises(TypeError):
            append_journal_record(p, {"a": _evil_dt(
                lambda: (JL._LOSS_WORDS.clear(),
                         setattr(JL, "_dissent_error",
                                 lambda d: False)))})
    finally:
        JL._LOSS_WORDS.clear()
        JL._LOSS_WORDS.update(saved_live[0])
        JL._dissent_error = saved_live[1]
    with pytest.raises(TypeError):
        append_journal_record(
            p, {"outcome": "win", "note": "trade lost money"})
    assert append_journal_record(p, {"outcome": "loss"}) == 1

    # Audit: frame callback clearing the vocab fails closed.
    class EvilIndex:
        def __getitem__(self, i):
            JA._LOSS_WORDS.clear()
            JA._OUTCOME_VOICE_KEYS.clear()
            return "2026-01-01"

    class EvilFrame:
        index = EvilIndex()

        def __len__(self):
            return 1

    saved_audit = (set(JA._LOSS_WORDS),
                   set(JA._OUTCOME_VOICE_KEYS))
    try:
        class Sig:
            live_context: ClassVar = {
                "gap_idx": 0, "outcome": "win",
                "note": "trade lost money"}

        facts = JA.detector_facts(Sig(), EvilFrame())
    finally:
        JA._LOSS_WORDS.clear()
        JA._LOSS_WORDS.update(saved_audit[0])
        JA._OUTCOME_VOICE_KEYS.clear()
        JA._OUTCOME_VOICE_KEYS.update(saved_audit[1])
    assert facts.get("outcome") != "win"


# ---------------------------------------------------------- dress numbers

def test_huge_int_decimal_fail_closed_typed(tmp_path):
    j = _journal(tmp_path)
    # Huge-int economics: sign without float() overflow.
    with pytest.raises(TypeError):
        _app(j, {"outcome": "loss", "pnl": 10 ** 400})
    meta = _app(j, {"outcome": "win", "pnl": 10 ** 400},
                key="big")
    assert meta["data"]["pnl"] == 10 ** 400
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == 1 and j2.verify() is True
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win",
                 "pnl": decimal.Decimal("-1e400")})
    with pytest.raises(TypeError):
        _app(j, {"x": decimal.Decimal("1e999999")})

    # Ledger: huge identity / Decimal dress never crashes
    # or wedges the fold.
    led = LL.build_ledger([
        {"type": "open", "playbook": "hot_scalp",
         "alert_id": 10 ** 5000, "ticket": 10 ** 5000},
        {"type": "close", "alert_id": 10 ** 5000,
         "ticket": decimal.Decimal("1e100000"),
         "r_net": 2.0}])
    assert led["by_route"]["hot_scalp"]["wins"] == 0
    led = _ledger({"type": "close", "alert_id": "a1",
                   "ticket": 9,
                   "r_net": decimal.Decimal("2.0")})
    assert led["by_route"]["hot_scalp"]["wins"] == 0
    assert led["corrupt_records"] >= 1


# ---------------------------------------------------------- restore

def test_restore_forged_phrase_affix_secret_refused(tmp_path):
    lines = [
        ('{"seq": 1, "outcome": "win", '
         '"note": "trade lost money"}\n'),
        ('{"seq": 1, "outcome": "win", '
         '"outcome_usd": "loss"}\n'),
        '{"seq": 1, "seq_usd": 99}\n',
        ('{"seq": 1, "note": '
         '"recovery phrase: alpha bravo charlie"}\n'),
        '{"seq": 1, "cvv": "123"}\n',
        ('{"seq": 1, "extra": {"note": "setup is dead"}, '
         '"outcome": "win"}\n'),
    ]
    for i, line in enumerate(lines):
        q = tmp_path / f"r{i}.jsonl"
        q.write_text(line, encoding="utf-8")
        with pytest.raises(OSError):
            append_journal_record(str(q), {"x": 2})
        assert q.read_text(encoding="utf-8") == line
    # Honest redacted / agreeing line appends clean.
    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, {
        "outcome": "loss", "note": "trade lost money",
        "placeholder": "<redacted>", "cvv": "123"})
    assert append_journal_record(p, {"x": 2}) == 2

    # Forged deterministic frame with phrase dissent.
    data = {"outcome": "win", "note": "trade lost money"}
    payload = json.dumps(
        {"data": data, "payload_hash": payload_hash(data)},
        sort_keys=True, separators=(",", ":")).encode()
    f = tmp_path / "f.bin"
    f.write_bytes(encode_frame(1, 1, 1, 1, payload,
                               b"\x00" * 32))
    with pytest.raises(CorruptionError):
        DeterministicJournal(str(f), _auth())


# ---------------------------------------------------------- honest pinned

def test_honest_pinned_shapes_byte_identical(tmp_path):
    assert len(PLAYBOOK_NAMES) == 139
    data = {
        "session_id": "s1", "session_open": True,
        "pin_bar": True, "token_count": 42,
        "sweep_index": 3, "planned_targets": [1.5, 2.5],
        "margin_usd": 12.0, "margin_ratio": 0.5,
        "currency_code": "USD", "currency_pair": "XAUUSD",
        "stop_loss": 2650.0, "outcome": "win",
        "r_multiple": 1.5, "placeholder": "<redacted>",
        "playbooks": list(PLAYBOOK_NAMES),
    }
    j = _journal(tmp_path)
    meta = _app(j, data, key="honest")
    assert meta["data"] == data
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.verify() is True
    stored = json.loads(j2.frames()[0]["payload"])["data"]
    assert stored == data

    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, dict(data))
    rec = json.loads(pathlib.Path(p).read_text(
        encoding="utf-8"))
    assert {k: rec[k] for k in data} == data

    facts = _facts({k: v for k, v in data.items()
                    if not isinstance(v, list)})
    assert facts["session_id"] == "s1"
    assert facts["pin_bar"] is True
    assert facts["token_count"] == 42
    assert facts["margin_usd"] == 12.0
    assert facts["currency_code"] == "USD"
    assert facts["stop_loss"] == 2650.0
    assert facts["placeholder"] == "<redacted>"

    # Every registry name folds as its own route.
    led = LL.build_ledger([
        {"type": "open", "playbook": name,
         "alert_id": f"a{i}", "ticket": 1000 + i}
        for i, name in enumerate(PLAYBOOK_NAMES)])
    for name in PLAYBOOK_NAMES:
        assert led["by_route"][name]["filled"] == 1, name
    assert led["corrupt_records"] == 0


# ---------------------------------------------------------- composed

def test_composed_append_fold_restore_audit(tmp_path):
    p = str(tmp_path / "live.jsonl")
    append_journal_record(p, {
        "type": "open", "playbook": "hot_scalp",
        "alert_id": "a1", "ticket": 9})
    with pytest.raises(TypeError):
        append_journal_record(p, {
            "type": "close", "alert_id": "a1", "ticket": 9,
            "r_net": 2.0, "outcome": "win",
            "note": "trade lost money"})
    append_journal_record(p, {
        "type": "close", "alert_id": "a1", "ticket": 9,
        "r_net": -1.0, "outcome": "loss",
        "note": "trade lost money",
        "recovery_phrase": PLAIN})
    records = [json.loads(x) for x in pathlib.Path(p).read_text(
        encoding="utf-8").splitlines()]
    assert [r["seq"] for r in records] == [1, 2]
    assert PLAIN not in pathlib.Path(p).read_text(
        encoding="utf-8")
    led = LL.build_ledger(records)
    row = led["by_route"]["hot_scalp"]
    assert row["filled"] == 1 and row["closed"] == 1
    assert row["wins"] == 0 and row["losses"] == 1
    assert row["total_r"] == -1.0
    assert led["reconciles"] is True

    facts = _facts({"outcome": "loss",
                    "note": "trade lost money"})
    assert facts["outcome"] == "loss"

    j = _journal(tmp_path)
    _app(j, {"outcome": "loss", "note": "trade lost money"},
         key="c1")
    with pytest.raises(TypeError):
        _app(j, {"outcome": "win",
                 "extra": {"note": "setup is dead"}}, key="c2")
    j2 = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    assert j2.head == 1 and j2.verify() is True
