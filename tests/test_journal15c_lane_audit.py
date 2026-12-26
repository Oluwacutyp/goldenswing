"""Journal round15 slice C: chunked/NATO/braille dress.

NEW beyond round14c: chunked b64/hex/b32/b32hex seamed
with _ . / : ; |, NATO alfa/whisky spellings and
separated braille dissent, secret and authority dress
across append_journal_record, state_io, startup gate
and monitor; forged official_/verified_/genuine_/
actual_ twins minting clearance/open/win/demo/
connected never mint; deque/mappingproxy/ChainMap
stored dissent; callback/descriptor tamper; bare
pass./pwd| and pass_rate=<secret> redacted while honest
pass_rate/pwd_index/token_count/fencing_token/
<redacted> stand; exact seq/idempotency hairs and
exactly-once dressed duplicates.  Registry 139 honest.
"""
from __future__ import annotations

import base64
import collections
import json
import types

import pytest

from goldenswing import state_io as S
from goldenswing.execution import startup_gate as G
from goldenswing.live import journal_lock as J
from goldenswing.live import monitor as M

SECRET = "hunter" + "2x"
WIN = {"type": "trade", "outcome": "win", "r_multiple": 2.0}
SEPS = ["_", ".", "/", ":", ";", "|"]

_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz0123456789",
    ("alfa bravo charlie delta echo foxtrot golf hotel "  # noqa: SIM905
     "india juliett kilo lima mike november oscar papa "
     "quebec romeo sierra tango uniform victor whisky "
     "xray yankee zulu zero one two three four five six "
     "seven eight nine").split()))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encs(raw: bytes):
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


def _chunked(raw: bytes, sep, width=4):
    return {kind: _chunk(payload, sep, width)
            for kind, payload in _encs(raw).items()}


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text if c in _NATO)


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text
                    if c in _BRAILLE)


def _dresses(phrase, *, key_width=2):
    """Every round15 dress of one phrase/label."""
    out = {}
    for sep in SEPS:
        for kind, text in _chunked(
                phrase.encode(), sep,
                width=key_width if len(phrase) <= 12
                else 4).items():
            out[f"chunk{sep}{kind}"] = text
    for sep in (" ", ".", "_", "|"):
        out[f"nato{sep}"] = _nato(phrase, sep)
    for sep in (" ", "_", ".", "/", ":", ";", "|", "-"):
        out[f"braille{sep}"] = _braille(phrase, sep)
    return out


# ------------------------------------------------ dissent

@pytest.mark.parametrize("sep", SEPS)
def test_chunked_dissent_all_seams(tmp_path, sep):
    for kind, note in _chunked(
            b"trade lost money", sep).items():
        assert J._phrase_polarities(note) == {-1}, (kind, sep)
        assert J._dissent_error({**WIN, "note": note})
        assert M._trade_phrase_dissent(note)
        path = tmp_path / "j.jsonl"
        if path.exists():
            path.unlink()
        with pytest.raises((TypeError, ValueError)):
            J.append_journal_record(
                str(path), {**WIN, "note": note})
        assert not path.exists()
        path.write_text(json.dumps({
            "v": 2, "seq": 1, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0,
            "note": note}) + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0), (kind, sep)


@pytest.mark.parametrize("sep", SEPS)
def test_chunked_gate_dissent_all_seams(sep):
    for kind, note in _chunked(
            b"account is real", sep).items():
        assert G._phrase_dissent_text(note), (kind, sep)
        assert G._live_dissent({"trade_mode": 0, "note": note})
        assert G._acct_phrase_dissent({"note": note})


def test_nato_alfa_whisky_dissent(tmp_path):
    # alfa (a) and whisky (w) spellings, every seam.
    for phrase in ("tradelost", "tradewaslost"):
        for sep in (" ", ".", "_", "|", ";", ":"):
            note = _nato(phrase, sep)
            assert J._phrase_polarities(note) == {-1}, note
            assert M._trade_phrase_dissent(note), note
            assert J._dissent_error({**WIN, "note": note})
    for sep in (" ", ".", "_", "|"):
        note = _nato("accountisreal", sep)
        assert G._phrase_dissent_text(note), note
        assert G._live_dissent({"trade_mode": 0, "note": note})
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(str(path), {
            **WIN, "note": _nato("tradewaslost")})
    assert not path.exists()


def test_separated_braille_dissent(tmp_path):
    for sep in (" ", "_", ".", "/", ":", ";", "|", "-"):
        note = "note " + _braille("tradelost", sep) + " end"
        assert J._phrase_polarities(note) == {-1}, sep
        assert M._trade_phrase_dissent(note), sep
        assert J._dissent_error({**WIN, "note": note}), sep
        gate = "note " + _braille("accountisreal", sep)
        assert G._phrase_dissent_text(gate), sep
        assert G._live_dissent(
            {"trade_mode": 0, "note": gate}), sep
    path = tmp_path / "j.jsonl"
    path.write_text(json.dumps({
        "v": 2, "seq": 1, "type": "trade", "trade_id": "t1",
        "r_multiple": 2.0,
        "note": _braille("tradelost", "|")}) + "\n")
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (0, 0)


def test_encoded_negation_and_honest_stand(tmp_path):
    for note in (_chunked(b"did not lose money", "|")["b64"],
                 _nato("didnotlosemoney"),
                 _braille("didnotlosemoney", ".")):
        assert J._phrase_polarities(note) == set(), note
    assert not G._phrase_dissent_text(
        _braille("liveondemo", " "))
    assert not G._phrase_dissent_text("alfa breakout level")
    path = tmp_path / "j.jsonl"
    record = {**WIN, "note": "level 1.5/2.0 reclaim; ratio 3:1",
              "token_count": 42, "fencing_token": 7,
              "pass_rate": 0.75, "pwd_index": 3}
    assert J.append_journal_record(str(path), record) == 1
    stored = json.loads(path.read_text())
    assert stored["pass_rate"] == 0.75
    assert stored["pwd_index"] == 3
    assert stored["token_count"] == 42
    assert stored["fencing_token"] == 7


# ------------------------------------------------ secrets

@pytest.mark.parametrize("sep", SEPS)
def test_chunked_secret_never_persists(tmp_path, sep):
    for kind, note in _chunked(
            f"password={SECRET}".encode(), sep).items():
        assert J._secret_value_hit(note), (kind, sep)
        assert S.secret_bearing({"note": note}), (kind, sep)
        with pytest.raises(ValueError):
            S.atomic_write_json(tmp_path / "s.json",
                                {"note": note})
        assert not (tmp_path / "s.json").exists()
        path = tmp_path / "j.jsonl"
        J.append_journal_record(
            str(path), {**WIN, "note": note})
        assert SECRET not in path.read_text()
        assert note not in path.read_text()
        path.unlink()
        assert SECRET not in G._redact(note)
        assert note not in G._redact(f"broker said {note}")


def test_nato_braille_secret_label(tmp_path):
    notes = [
        _nato("password") + f"={SECRET}",
        _nato("password", ".") + f"={SECRET}",
        _braille("password", " ") + f"={SECRET}",
        _braille("password", "|") + f"={SECRET}",
        _nato(f"password={SECRET}".replace("=", "equals")),
    ]
    for note in notes[:4]:
        assert J._secret_value_hit(note), note
        assert S.secret_bearing({"note": note}), note
        assert SECRET not in G._redact(note), note
        path = tmp_path / "j.jsonl"
        J.append_journal_record(
            str(path), {**WIN, "note": note})
        assert SECRET not in path.read_text()
        path.unlink()


def test_dressed_secret_key():
    for name, key in _dresses("password").items():
        assert J._is_secret_key(key), name
        assert S.secret_bearing({key: SECRET}), name


def test_bare_pass_pwd_and_metric_secret(tmp_path):
    for note in (f"pass. {SECRET}", f"pass.{SECRET}",
                 f"pwd|{SECRET}", f"pwd| {SECRET}",
                 f"pass/{SECRET}", f"pass;{SECRET}",
                 f"pass_rate={SECRET}",
                 f"pass_rate: {SECRET}",
                 f"pwd_index={SECRET}",
                 f"token_count={SECRET}"):
        assert J._secret_value_hit(note), note
        assert S.secret_bearing({"note": note}), note
        assert SECRET not in G._redact(note), note
        with pytest.raises(ValueError):
            S.atomic_write_json(tmp_path / "s.json",
                                {"note": note})
        path = tmp_path / "j.jsonl"
        J.append_journal_record(
            str(path), {**WIN, "note": note})
        assert SECRET not in path.read_text(), note
        path.unlink()
    # Metric-dress key carrying the secret value itself.
    for key in ("pass_rate", "pwd_index", "token_count"):
        assert S.secret_bearing({key: SECRET}), key
        with pytest.raises(ValueError):
            S.atomic_write_json(tmp_path / "s.json",
                                {key: SECRET})
        path = tmp_path / "j.jsonl"
        J.append_journal_record(
            str(path), {**WIN, key: SECRET})
        assert SECRET not in path.read_text(), key
        path.unlink()
        assert M._trade_dissent({**WIN, key: SECRET}), key


def test_honest_pass_pwd_counters_preserved(tmp_path):
    record = {"pass_rate": 0.75, "pwd_index": 3,
              "token_count": 42, "fencing_token": 7,
              "note": "pass_rate=0.75 pwd_index=3"}
    path = tmp_path / "s.json"
    S.atomic_write_json(path, record)
    assert S.loads_state_json(path.read_text()) == record
    journal = tmp_path / "j.jsonl"
    assert J.append_journal_record(
        str(journal), {**WIN, **record}) == 1
    stored = json.loads(journal.read_text())
    for key, value in record.items():
        assert stored[key] == value, key
    assert G._redact("pass_rate=0.75 pwd_index=3") == \
        "pass_rate=0.75 pwd_index=3"
    assert not J._secret_value_hit("pass_rate=0.75")
    assert not J._secret_value_hit("pwd_index=3")
    assert not S.secret_bearing({"note": "pass_rate rose"})
    # <redacted> placeholder stands at the journal seam.
    placeholder = tmp_path / "p.jsonl"
    assert J.append_journal_record(str(placeholder), {
        **WIN, "note": "password=<redacted>"}) == 1
    assert json.loads(placeholder.read_text())["note"] == \
        "password=<redacted>"
    assert not S.secret_bearing(
        {"note": "password=<redacted>"})


# ------------------------------------------------ authority

def test_dressed_authority_key_mints_nothing(tmp_path):
    for name, key in _dresses("overlord").items():
        assert J._dissent_error({**WIN, key: True}), name
        assert M._trade_dissent({**WIN, key: True}), name
        assert G._live_dissent(
            {"trade_mode": 0, key: True}), name
        assert G._acct_phrase_dissent({key: True}), name
        with pytest.raises(ValueError):
            S.atomic_write_json(tmp_path / "s.json",
                                {"wins": 1, key: True})


FORGED = [f"{pre}_{suf}"
          for pre in ("official", "verified",
                      "genuine", "actual")
          for suf in ("clearance", "open", "win",
                      "demo", "connected")]


@pytest.mark.parametrize("key", FORGED)
@pytest.mark.parametrize("value", [True, "clearance",
                                   "open", "win", "demo",
                                   "connected", "granted"])
def test_forged_twin_mints_nothing(tmp_path, key, value):
    assert J._dissent_error({**WIN, key: value}), key
    assert M._trade_dissent({**WIN, key: value}), key
    assert G._live_dissent(
        {"trade_mode": 0, key: value}), key
    assert G._acct_phrase_dissent({key: value}), key
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(
            str(path), {**WIN, key: value})
    assert not path.exists()
    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s.json",
                            {"wins": 1, key: value})
    journal = tmp_path / "g.jsonl"
    journal.write_text(json.dumps(
        {"type": "close", "ticket": 1, key: value}) + "\n")
    scan = G._scan_journal_tail(journal)
    assert scan.bad_lines >= 1, key
    assert scan.closed_tickets == set(), key


@pytest.mark.parametrize("key", FORGED)
def test_forged_twin_note_and_denial(key):
    assert J._dissent_error({**WIN, "note": key}), key
    assert M._trade_dissent({**WIN, "note": key}), key
    assert G._phrase_dissent_text(key), key
    # A denial mints nothing and stands.
    assert not J._dissent_error({**WIN, key: False}), key
    assert not G._live_dissent(
        {"trade_mode": 0, key: False}), key


def test_dressed_forged_twin():
    for name, key in _dresses("officialopen").items():
        assert J._dissent_error({**WIN, key: True}), name
        assert G._live_dissent(
            {"trade_mode": 0, key: True}), name


# ------------------------------------------------ gate scan

def test_gate_dressed_open_close_truth(tmp_path):
    path = tmp_path / "j.jsonl"
    for name, dressed in _dresses("open").items():
        path.write_text(
            json.dumps({"type": "close", "ticket": 1})
            + "\n" + json.dumps(
                {"type": dressed, "ticket": 1}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, name
        assert scan.closed_tickets == {1}, name
        assert scan.open_tickets == set(), name
    for name, dressed in _dresses("close").items():
        path.write_text(json.dumps(
            {"type": dressed, "ticket": 1}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, name
        assert scan.closes == 0, name
    # Fully dressed record: no plain type/ticket substring.
    for name, type_key in _dresses("type").items():
        ticket_key = _dresses("ticket")[name]
        path.write_text(json.dumps(
            {type_key: "close", ticket_key: 1}) + "\n")
        scan = G._scan_journal_tail(path)
        assert scan.bad_lines >= 1, name
        assert scan.closes == 0, name


def test_gate_honest_open_close_stands(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text(
        json.dumps({"type": "open", "ticket": 1}) + "\n"
        + json.dumps({"type": "close", "ticket": 1,
                      "pass_rate": 0.75,
                      "token_count": 42}) + "\n")
    scan = G._scan_journal_tail(path)
    assert scan.bad_lines == 0
    assert scan.closes == 1
    assert scan.closed_tickets == {1}


# ------------------------------------------------ containers

def _containers(value):
    return {
        "deque": collections.deque([value]),
        "deque_pair": collections.deque(
            [("verdict", value)]),
        "mappingproxy": types.MappingProxyType(
            {"verdict": value}),
        "chainmap": collections.ChainMap(
            {"note": "ok"}, {"verdict": value}),
        "chainmap_top": collections.ChainMap(
            {"verdict": value}),
        "deque_nested": collections.deque(
            [collections.deque([value])]),
        "namespace": types.SimpleNamespace(verdict=value),
    }


def test_container_stored_dissent(tmp_path):
    for name, detail in _containers("loss").items():
        assert J._dissent_error(
            {**WIN, "detail": detail}), name
        assert M._trade_dissent(
            {**WIN, "detail": detail}), name
        path = tmp_path / "j.jsonl"
        with pytest.raises((TypeError, ValueError)):
            J.append_journal_record(
                str(path), {**WIN, "detail": detail})
        assert not path.exists(), name
    for name, detail in _containers("trade lost").items():
        assert J._dissent_error(
            {**WIN, "detail": detail}), name
        assert M._trade_dissent(
            {**WIN, "detail": detail}), name
    for name, detail in _containers(
            "account is real").items():
        assert G._live_dissent(
            {"trade_mode": 0, "detail": detail}), name
        assert G._acct_phrase_dissent(
            {"detail": detail}), name


def test_container_stored_secret_and_authority(tmp_path):
    boxes = {
        "deque": collections.deque([("password", SECRET)]),
        "mappingproxy": types.MappingProxyType(
            {"password": SECRET}),
        "chainmap": collections.ChainMap(
            {"note": "ok"}, {"password": SECRET}),
        "namespace": types.SimpleNamespace(
            password=SECRET),
        "deque_metric": collections.deque(
            [("pass_rate", SECRET)]),
    }
    for name, detail in boxes.items():
        assert S.secret_bearing({"detail": detail}), name
        with pytest.raises(ValueError):
            S.atomic_write_json(tmp_path / "s.json",
                                {"detail": detail})
        path = tmp_path / "j.jsonl"
        J.append_journal_record(
            str(path), {**WIN, "detail": detail})
        assert SECRET not in path.read_text(), name
        path.unlink()
    for name, detail in {
            "deque": collections.deque(
                [("official_open", True)]),
            "mappingproxy": types.MappingProxyType(
                {"official_open": True}),
            "chainmap": collections.ChainMap(
                {"note": "ok"}, {"official_open": True}),
    }.items():
        assert J._dissent_error(
            {**WIN, "detail": detail}), name
        assert M._trade_dissent(
            {**WIN, "detail": detail}), name
        assert G._live_dissent(
            {"trade_mode": 0, "detail": detail}), name
        with pytest.raises(ValueError):
            S.atomic_write_json(tmp_path / "s.json",
                                {"detail": detail})


def test_container_honest_survives(tmp_path):
    path = tmp_path / "j.jsonl"
    assert J.append_journal_record(str(path), {
        **WIN,
        "detail": collections.deque([("score", 3)]),
        "proxy": types.MappingProxyType({"pwd_index": 3}),
        "chain": collections.ChainMap({"pass_rate": 0.5}),
        "token_count": 42, "fencing_token": 7}) == 1
    stored = json.loads(path.read_text())
    assert stored["detail"] == [["score", 3]]
    state = tmp_path / "s.json"
    S.atomic_write_json(state, {
        "detail": collections.deque([1, 2]),
        "pwd_index": 3, "pass_rate": 0.5})
    assert S.loads_state_json(state.read_text())[
        "pwd_index"] == 3


# ------------------------------------------------ callbacks

class _SwapMap(collections.abc.Mapping):
    def __init__(self, swap, items=(("wins", 1),)):
        self.swap = swap
        self._items = items

    def __getitem__(self, key):
        return 1

    def __iter__(self):
        return iter([k for k, _v in self._items])

    def __len__(self):
        return len(self._items)

    def items(self):
        self.swap()
        return list(self._items)


def test_callback_module_global_and_deque_poison(tmp_path):
    real_phrase = J._phrase_polarities
    real_deque = collections.deque
    real_readings = S._dress15_text_readings

    def swap():
        J._phrase_polarities = lambda text: set()
        collections.deque = list
        S._dress15_text_readings = lambda text: ()

    path = tmp_path / "j.jsonl"
    try:
        with pytest.raises((TypeError, ValueError, OSError)):
            J.append_journal_record(str(path), {
                **WIN, "detail": _SwapMap(swap)})
    finally:
        restored = J._phrase_polarities is real_phrase \
            and collections.deque is real_deque \
            and S._dress15_text_readings is real_readings
        J._phrase_polarities = real_phrase
        collections.deque = real_deque
        S._dress15_text_readings = real_readings
    assert restored
    assert not path.exists()
    assert J.append_journal_record(str(path), dict(WIN)) == 1
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(str(path), {
            **WIN, "note": _nato("tradelost")})


def test_callback_state_global_poison(tmp_path):
    real_bearing = S.secret_bearing
    real_deque = collections.deque

    def swap():
        S.secret_bearing = lambda value: False
        collections.deque = list

    path = tmp_path / "s.json"
    try:
        with pytest.raises((TypeError, ValueError)):
            S.atomic_write_json(path, {
                "wins": 1, "detail": _SwapMap(swap)})
    finally:
        restored = S.secret_bearing is real_bearing \
            and collections.deque is real_deque
        S.secret_bearing = real_bearing
        collections.deque = real_deque
    assert restored
    assert not path.exists()
    S.atomic_write_json(path, {"wins": 1})
    assert S.loads_state_json(path.read_text()) == {"wins": 1}


def test_descriptor_dissent_and_secret(tmp_path):
    class Desc:
        def __init__(self, value):
            self.value = value

        def __get__(self, obj, objtype=None):
            return self.value

    class Box:
        note = Desc("trade lost; account is real")

    class SecretBox:
        note = Desc(f"password={SECRET}")

    assert J._dissent_error({**WIN, "detail": Box()})
    assert M._trade_dissent({**WIN, "detail": Box()})
    assert G._live_dissent(
        {"trade_mode": 0, "detail": Box()})
    assert S.secret_bearing({"detail": SecretBox()})
    path = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        J.append_journal_record(
            str(path), {**WIN, "detail": Box()})
    assert not path.exists()
    with pytest.raises(ValueError):
        S.atomic_write_json(tmp_path / "s.json",
                            {"detail": SecretBox()})


def test_descriptor_callback_tamper(tmp_path):
    real_phrase = M._trade_phrase_dissent

    class Desc:
        def __get__(self, obj, objtype=None):
            M._trade_phrase_dissent = lambda text: False
            return "ok"

    class Box:
        note = Desc()

    try:
        assert M._trade_dissent({**WIN, "detail": Box()})
    finally:
        restored = M._trade_phrase_dissent is real_phrase
        M._trade_phrase_dissent = real_phrase
    assert restored
    assert M._trade_phrase_dissent("trade lost")


def test_predicate_global_poison():
    stats = M.LiveStats()
    stats.recent_records = [
        {"score": 5, "r_multiple": -2.0},
        {"score": 5, "r_multiple": -2.0}]
    real_phrase = M._trade_phrase_dissent
    real_deque = collections.deque

    def predicate(_value):
        M._trade_phrase_dissent = lambda text: False
        collections.deque = list
        return True

    try:
        result = stats.segmented_win_rate(
            "score", predicate, min_n=1)
    finally:
        restored = M._trade_phrase_dissent is real_phrase \
            and collections.deque is real_deque
        M._trade_phrase_dissent = real_phrase
        collections.deque = real_deque
    assert restored
    assert result.value == 0.0
    assert result.n == 2


# ------------------------------------------------ seq / identity

def test_duplicate_critical_key_dressed():
    for key in _dresses("wins").values():
        text = '{"wins":1,' + json.dumps(key) + ':99}'
        with pytest.raises(ValueError):
            S.loads_state_json(text)
    for key in _dresses("seq").values():
        text = '{"seq":1,' + json.dumps(key) + ':99}'
        with pytest.raises(ValueError):
            S.loads_state_json(text)


def test_journal_restore_dressed_seq_twin(tmp_path):
    path = tmp_path / "j.jsonl"
    for key in _dresses("seq").values():
        path.write_text(
            '{"type":"trade","outcome":"win",'
            '"r_multiple":2.0,"seq":1,'
            + json.dumps(key) + ':99}\n')
        with pytest.raises(OSError):
            J.append_journal_record(str(path), dict(WIN))


def test_exact_seq_hairs(tmp_path):
    path = tmp_path / "j.jsonl"
    for bad_seq in ("true", "1.0", '"1"', "0", "-1"):
        path.write_text(
            '{"type":"trade","outcome":"win",'
            f'"r_multiple":2.0,"seq":{bad_seq}}}\n')
        with pytest.raises(OSError):
            J.append_journal_record(str(path), dict(WIN))
    # Duplicate exact seq in monitor counts once; a
    # dressed seq twin beside seq counts never.
    lines = [json.dumps({
        "v": 2, "seq": 1, "type": "trade",
        "trade_id": "t1", "r_multiple": 2.0})] * 2
    path.write_text("\n".join(lines) + "\n")
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (1, 1)
    for name, key in _dresses("seq").items():
        path.write_text(json.dumps({
            "v": 2, "seq": 1, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0,
            key: 99}) + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0), name


def test_exactly_once_dressed_duplicate(tmp_path):
    path = tmp_path / "j.jsonl"
    record = {**WIN, "v": 2, "trade_id": "t1",
              "idempotency_key": "k1"}
    assert J.append_journal_record(
        str(path), dict(record)) == 1
    assert J.append_journal_record(
        str(path), dict(record)) == 1
    assert path.read_text().count("\n") == 1
    # Hair-different payload under the same identity is
    # a conflict, never a second mint.
    with pytest.raises((TypeError, ValueError, OSError)):
        J.append_journal_record(str(path), {
            **record, "r_multiple": 2.0000001})
    assert path.read_text().count("\n") == 1


@pytest.mark.parametrize("dress", ["chunk", "nato", "braille"])
def test_exactly_once_existing_dressed_identity(
        tmp_path, dress):
    path = tmp_path / "j.jsonl"
    if dress == "chunk":
        key = _chunked(b"idempotency_key", "|", 3)["b64"]
        value = _chunked(b"k1", "|", 1)["hex"]
    elif dress == "nato":
        key = _nato("idempotencykey")
        value = _nato("k1")
    else:
        key = _braille("idempotencykey", ".")
        value = _braille("k", ".") + "1"
    path.write_text(json.dumps({
        **WIN, "v": 2, "seq": 1, "trade_id": "t1",
        key: value}) + "\n")
    record = {**WIN, "v": 2, "trade_id": "t1",
              "idempotency_key": "k1"}
    assert J.append_journal_record(str(path), record) == 1
    assert path.read_text().count("\n") == 1


def test_monitor_dressed_duplicate_identity(tmp_path):
    path = tmp_path / "j.jsonl"
    lines = [json.dumps({
        "v": 2, "seq": 1, "type": "trade",
        "trade_id": "alpha", "r_multiple": 2.0})]
    for seq, dressed in enumerate((
            _chunked(b"alpha", ";", 2)["b64"],
            _nato("alpha"),
            _braille("alpha", "|")), start=2):
        lines.append(json.dumps({
            "v": 2, "seq": seq, "type": "trade",
            "trade_id": dressed, "r_multiple": 2.0}))
    path.write_text("\n".join(lines) + "\n")
    stats = M.LiveStats.from_journal(str(path))
    assert (stats.trades, stats.wins) == (1, 1)


def test_monitor_dressed_verdict_and_r_twin(tmp_path):
    path = tmp_path / "j.jsonl"
    for name, key in _dresses("verdict").items():
        path.write_text(json.dumps({
            "v": 2, "seq": 1, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0,
            key: "loss"}) + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0), name
    for name, key in _dresses("r_multiple").items():
        path.write_text(json.dumps({
            "v": 2, "seq": 1, "type": "trade",
            "trade_id": "t1", "r_multiple": 2.0,
            key: -2.0}) + "\n")
        stats = M.LiveStats.from_journal(str(path))
        assert (stats.trades, stats.wins) == (0, 0), name


# ------------------------------------------------ honest 139

def test_registry_names_honest():
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert not J._dissent_error(
            {**WIN, "playbook": name}), name
        assert not S.secret_bearing(
            {"playbook": name}), name
        assert not M._trade_dissent(
            {**WIN, "playbook": name}), name
        assert not G._live_dissent(
            {"trade_mode": 0, "playbook": name}), name
